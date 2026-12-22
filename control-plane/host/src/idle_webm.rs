use std::fs::File;
use std::io::Read;
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::mpsc::{self, Receiver, SyncSender, TrySendError};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use image::RgbaImage;
use oxideav_core::{Demuxer, Error as OxideError, ExecutionContext, NullCodecResolver};
use oxideav_mkv::demux::{open_typed, AlphaMode};
use oxideav_vp9::Vp9SequenceDecoder;

const WEBM_ALPHA_BLOCK_ID: u64 = 1;
const DEFAULT_FRAME_INTERVAL: Duration = Duration::from_nanos(33_333_333);

pub enum IdleWebmMessage {
    Frame(RgbaImage, PathBuf, (u32, u32)),
    TestFrame(RgbaImage, PathBuf, (u32, u32), usize),
    Completed,
    Failed(String),
}

pub struct IdleWebmPlayback {
    decoder: IdleWebmDecoder,
    frame_times: Vec<Duration>,
    duration: Duration,
    path: PathBuf,
}

impl IdleWebmPlayback {
    pub fn open(path: &std::path::Path) -> Result<Self, String> {
        let file = File::open(path).map_err(|error| error.to_string())?;
        let mut demuxer = open_typed(Box::new(file), &NullCodecResolver)
            .map_err(|error| format_oxide_error(error))?;
        let video_stream = demuxer
            .streams()
            .iter()
            .find(|stream| stream.params.codec_id.as_str() == "vp9")
            .map(|stream| stream.index)
            .ok_or_else(|| "WebM has no VP9 video stream".to_string())?;
        if demuxer.video_alpha_mode(video_stream) != Some(AlphaMode::Present) {
            return Err("WebM VP9 video does not declare an alpha side-stream".into());
        }

        let stream_info = demuxer
            .streams()
            .iter()
            .find(|stream| stream.index == video_stream)
            .ok_or_else(|| "WebM video stream metadata is unavailable".to_string())?;
        let width = stream_info
            .params
            .width
            .ok_or_else(|| "WebM video width is unavailable".to_string())?;
        let height = stream_info
            .params
            .height
            .ok_or_else(|| "WebM video height is unavailable".to_string())?;
        if width == 0 || height == 0 || width > 4096 || height > 4096 {
            return Err(format!("unsupported WebM dimensions: {width}x{height}"));
        }

        let frame_interval = demuxer
            .track_timing(video_stream)
            .and_then(|timing| timing.default_duration())
            .map(Duration::from_nanos)
            .filter(|duration| !duration.is_zero())
            .unwrap_or(DEFAULT_FRAME_INTERVAL);
        let mut frames = Vec::new();
        let mut timestamps = Vec::new();
        loop {
            match demuxer.next_packet() {
                Ok(packet) if packet.stream_index == video_stream => {
                    let pts = packet
                        .pts
                        .filter(|_| packet.time_base.is_valid())
                        .map(|value| packet.time_base.seconds_of(value));
                    let duration = packet
                        .duration
                        .filter(|value| *value > 0 && packet.time_base.is_valid())
                        .map(|value| packet.time_base.seconds_of(value));
                    timestamps.push((pts, duration));
                    let alpha = demuxer
                        .block_additions()
                        .iter()
                        .find(|addition| addition.block_add_id() == WEBM_ALPHA_BLOCK_ID)
                        .map(|addition| addition.data().to_vec())
                        .ok_or_else(|| {
                            format!(
                                "WebM VP9 frame {} has no alpha BlockAdditional",
                                frames.len()
                            )
                        })?;
                    frames.push((packet.data, alpha));
                }
                Ok(_) => {}
                Err(error) if error.is_eof() => break,
                Err(error) => return Err(format_oxide_error(error)),
            }
        }
        if frames.is_empty() {
            return Err("WebM contains no video frames".into());
        }
        let (frame_times, duration) = frame_timeline(&timestamps, frame_interval)?;

        Ok(Self {
            decoder: IdleWebmDecoder {
                frames,
                width,
                height,
                color: new_vp9_decoder(),
                alpha: new_vp9_decoder(),
                next_frame: 0,
            },
            frame_times,
            duration,
            path: path.to_owned(),
        })
    }

    pub fn spawn(
        self,
        host_hwnd: isize,
        stop: Arc<AtomicBool>,
        generation: u64,
        pending: Arc<AtomicBool>,
        remaining_paths: Vec<PathBuf>,
        rendered_frames: Option<Arc<AtomicUsize>>,
    ) -> Receiver<IdleWebmMessage> {
        let (sender, receiver) = mpsc::sync_channel(2);
        thread::spawn(move || {
            let result = if let Some(rendered) = rendered_frames {
                self.run_once(&sender, host_hwnd, &stop, generation, &pending, &rendered)
            } else {
                self.run_sequence(&sender, host_hwnd, &stop, generation, &pending, remaining_paths)
            };
            if let Err(error) = result {
                let _ = sender.try_send(IdleWebmMessage::Failed(error));
                notify_frame_message(host_hwnd, generation, &pending);
            }
        });
        receiver
    }

    fn run_once(mut self, sender: &SyncSender<IdleWebmMessage>, host_hwnd: isize,
        stop: &AtomicBool, generation: u64, pending: &Arc<AtomicBool>, rendered: &AtomicUsize) -> Result<(), String> {
        let cache = self.prepare_cache(stop)?;
        let dimensions = (self.decoder.width, self.decoder.height);
        let mut frame_at = |index: usize| -> Result<RgbaImage, String> {
            match &cache {
                Some(frames) => Ok(frames[index].clone()),
                None => self.decoder.next_frame(),
            }
        };
        let times = self.frame_times.clone();
        let duration = self.duration;
        let mut presented_at = Instant::now();
        let mut started_at = presented_at;
        for index in 0..times.len() {
            if index > 0 {
                let deadline = started_at + times[index];
                while let Some(remaining) = deadline.checked_duration_since(Instant::now()) {
                    if stop.load(Ordering::Acquire) { return Ok(()); }
                    thread::sleep(remaining.min(Duration::from_millis(5)));
                }
            }
            if stop.load(Ordering::Acquire) { return Ok(()); }
            let frame = frame_at(index)?;
            if sender.send(IdleWebmMessage::TestFrame(frame, self.path.clone(), dimensions, index + 1)).is_err() { return Ok(()); }
            notify_frame_message(host_hwnd, generation, pending);
            while rendered.load(Ordering::Acquire) < index + 1 {
                if stop.load(Ordering::Acquire) { return Ok(()); }
                thread::sleep(Duration::from_millis(2));
            }
            presented_at = Instant::now();
            if index == 0 { started_at = presented_at; }
        }
        let end = presented_at + (duration - *times.last().unwrap_or(&Duration::ZERO));
        while let Some(remaining) = end.checked_duration_since(Instant::now()) {
            if stop.load(Ordering::Acquire) { return Ok(()); }
            thread::sleep(remaining.min(Duration::from_millis(5)));
        }
        if !stop.load(Ordering::Acquire) && sender.send(IdleWebmMessage::Completed).is_ok() {
            notify_frame_message(host_hwnd, generation, pending);
        }
        Ok(())
    }

    fn run_sequence(
        self,
        sender: &SyncSender<IdleWebmMessage>,
        host_hwnd: isize,
        stop: &AtomicBool,
        generation: u64,
        pending: &Arc<AtomicBool>,
        remaining_paths: Vec<PathBuf>,
    ) -> Result<(), String> {
        let mut clips = vec![self];
        for path in remaining_paths.into_iter().take(2) {
            if stop.load(Ordering::Acquire) {
                return Ok(());
            }
            match Self::open(&path) {
                Ok(clip) => clips.push(clip),
                Err(error) => crate::log_line(format!(
                    "avatar variant skipped: {}: {error}",
                    path.display()
                )),
            }
        }
        // Prepare clips within one shared budget. Clips that do not fit use
        // the existing streaming decoder, avoiding a full decode at each switch.
        let mut budget = 256 * 1024 * 1024;
        let mut caches: Vec<Option<Vec<RgbaImage>>> = (0..clips.len()).map(|_| None).collect();
        for index in 0..clips.len() {
            if stop.load(Ordering::Acquire) {
                return Ok(());
            }
            let bytes = clips[index].cache_bytes();
            if bytes <= budget {
                caches[index] = clips[index].prepare_cache(stop)?;
                budget -= bytes;
            }
        }
        let mut current = 0usize;
        let mut frame_index = 0usize;
        let mut cycle_start = Instant::now();
        let mut loops = 0u64;
        let mut random = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos() as u64
            | 1;
        loop {
            if stop.load(Ordering::Acquire) {
                return Ok(());
            }
            let clip = &mut clips[current];
            let target = cycle_start + clip.frame_times[frame_index];
            let next = if frame_index + 1 < clip.frame_times.len() {
                cycle_start + clip.frame_times[frame_index + 1]
            } else {
                cycle_start + clip.duration
            };
            let frame = match &caches[current] {
                Some(frames) => frames[frame_index].clone(),
                None => clip.decoder.next_frame()?,
            };
            while let Some(remaining) = target.checked_duration_since(Instant::now()) {
                if stop.load(Ordering::Acquire) {
                    return Ok(());
                }
                thread::sleep(remaining.min(Duration::from_millis(10)));
            }
            if stop.load(Ordering::Acquire) {
                return Ok(());
            }
            if Instant::now() < next {
                match sender.try_send(IdleWebmMessage::Frame(frame, clip.path.clone(), (clip.decoder.width, clip.decoder.height))) {
                    Ok(()) | Err(TrySendError::Full(_)) => {
                        notify_frame_message(host_hwnd, generation, pending)
                    }
                    Err(TrySendError::Disconnected(_)) => return Ok(()),
                }
            }
            frame_index += 1;
            if frame_index == clip.frame_times.len() {
                cycle_start += clip.duration;
                loops += 1;
                crate::log_line(format!("avatar WebM timeline: generation={generation}, loop={loops}, asset={}, duration_ms={}, lateness_ms={}",
                    clip.path.display(), clip.duration.as_millis(),
                    Instant::now().saturating_duration_since(cycle_start).as_millis()));
                let following = next_variant(clips.len(), current, &mut random);
                current = following;
                frame_index = 0;
                if caches[current].is_none() {
                    clips[current].reset_decoder();
                }
            }
        }
    }

    fn cache_bytes(&self) -> usize {
        let (w, h) = crate::scaled_avatar_dimensions(self.decoder.width, self.decoder.height);
        (w as usize)
            .checked_mul(h as usize)
            .and_then(|n| n.checked_mul(4))
            .and_then(|n| n.checked_mul(self.frame_times.len()))
            .unwrap_or(usize::MAX)
    }

    fn reset_decoder(&mut self) {
        self.decoder.next_frame = 0;
        self.decoder.color = new_vp9_decoder();
        self.decoder.alpha = new_vp9_decoder();
    }

    fn prepare_cache(&mut self, stop: &AtomicBool) -> Result<Option<Vec<RgbaImage>>, String> {
        if self.cache_bytes() > 256 * 1024 * 1024 {
            return Ok(None);
        }
        let frames = match self.decode_display_cache(stop) {
            Ok(frames) => frames,
            Err(error) => {
                crate::log_line(format!("avatar software VP9 cache unavailable: {error}"));
                self.decode_native_display_cache(stop)?
            }
        };
        crate::log_line(format!(
            "avatar WebM cache: asset={}, frames={}",
            self.path.display(),
            frames.len()
        ));
        Ok(Some(frames))
    }

    fn decode_display_cache(&self, stop: &AtomicBool) -> Result<Vec<RgbaImage>, String> {
        let (width, height) =
            crate::scaled_avatar_dimensions(self.decoder.width, self.decoder.height);
        let frame_bytes = (width as usize)
            .checked_mul(height as usize)
            .and_then(|n| n.checked_mul(4))
            .ok_or("Invalid frame size")?;
        if frame_bytes
            .checked_mul(self.frame_times.len())
            .unwrap_or(usize::MAX)
            > 256 * 1024 * 1024
        {
            return Err("Display cache exceeds limit".into());
        }
        let filter = format!("scale={width}:{height}:flags=lanczos,format=rgba");
        let mut child = Command::new("ffmpeg")
            .args([
                "-v",
                "error",
                "-nostdin",
                "-hwaccel",
                "none",
                "-threads",
                "2",
                "-c:v",
                "libvpx-vp9",
                "-i",
            ])
            .arg(&self.path)
            .args([
                "-an",
                "-sn",
                "-dn",
                "-vf",
                &filter,
                "-fps_mode",
                "passthrough",
                "-pix_fmt",
                "rgba",
                "-f",
                "rawvideo",
                "pipe:1",
            ])
            .creation_flags(0x08000000) // CREATE_NO_WINDOW
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| e.to_string())?;
        let result = (|| {
            let mut output = child.stdout.take().ok_or("Missing decoder output")?;
            let mut frames = Vec::with_capacity(self.frame_times.len());
            for _ in 0..self.frame_times.len() {
                if stop.load(Ordering::Acquire) {
                    return Err("Playback stopped".into());
                }
                let mut bytes = vec![0; frame_bytes];
                output.read_exact(&mut bytes).map_err(|e| e.to_string())?;
                frames.push(RgbaImage::from_raw(width, height, bytes).ok_or("Invalid frame")?);
            }
            let mut extra = [0u8; 1];
            if output.read(&mut extra).map_err(|e| e.to_string())? != 0 {
                return Err("Decoder frame count differs from WebM timestamps".into());
            }
            Ok(frames)
        })();
        if result.is_err() {
            let _ = child.kill();
        }
        let exit = child.wait().map_err(|e| e.to_string())?;
        if !exit.success() {
            return Err("Software VP9 decoder failed".into());
        }
        result
    }

    fn decode_native_display_cache(&mut self, stop: &AtomicBool) -> Result<Vec<RgbaImage>, String> {
        let (width, height) =
            crate::scaled_avatar_dimensions(self.decoder.width, self.decoder.height);
        let bytes = (width as usize)
            .checked_mul(height as usize)
            .and_then(|n| n.checked_mul(4))
            .and_then(|n| n.checked_mul(self.frame_times.len()))
            .ok_or("Invalid cache size")?;
        if bytes > 256 * 1024 * 1024 {
            return Err("Display cache exceeds limit".into());
        }
        let mut frames = Vec::with_capacity(self.frame_times.len());
        for _ in 0..self.frame_times.len() {
            if stop.load(Ordering::Acquire) {
                return Err("Playback stopped".into());
            }
            let frame = self.decoder.next_frame()?;
            frames.push(image::imageops::resize(
                &frame,
                width,
                height,
                image::imageops::FilterType::Lanczos3,
            ));
        }
        self.decoder.next_frame = 0;
        self.decoder.color = new_vp9_decoder();
        self.decoder.alpha = new_vp9_decoder();
        Ok(frames)
    }
}

fn next_variant(count: usize, current: usize, random: &mut u64) -> usize {
    if count <= 1 {
        return 0;
    }
    if count == 2 {
        return 1 - current;
    }
    *random ^= *random << 13;
    *random ^= *random >> 7;
    *random ^= *random << 17;
    (current + 1 + (*random as usize % (count - 1))) % count
}

fn frame_timeline(
    timestamps: &[(Option<f64>, Option<f64>)],
    fallback: Duration,
) -> Result<(Vec<Duration>, Duration), String> {
    let fallback = fallback.as_secs_f64();
    let origin = timestamps.first().and_then(|entry| entry.0).unwrap_or(0.0);
    let mut times = Vec::with_capacity(timestamps.len());
    let mut previous = 0.0;
    for (index, (pts, _)) in timestamps.iter().enumerate() {
        let time = pts.map(|value| value - origin).unwrap_or(if index == 0 {
            0.0
        } else {
            previous + fallback
        });
        if !time.is_finite() || time < 0.0 || (index > 0 && time <= previous) || time > 86400.0 {
            return Err("WebM has invalid or non-increasing presentation timestamps".into());
        }
        times.push(Duration::from_secs_f64(time));
        previous = time;
    }
    let last_duration = timestamps
        .last()
        .and_then(|entry| entry.1)
        .filter(|value| value.is_finite() && *value > 0.0)
        .unwrap_or_else(|| {
            if times.len() > 1 {
                (times[times.len() - 1] - times[times.len() - 2]).as_secs_f64()
            } else {
                fallback
            }
        });
    let duration = Duration::from_secs_f64(previous + last_duration);
    Ok((times, duration))
}

struct IdleWebmDecoder {
    frames: Vec<(Vec<u8>, Vec<u8>)>,
    width: u32,
    height: u32,
    color: Vp9SequenceDecoder,
    alpha: Vp9SequenceDecoder,
    next_frame: usize,
}

impl IdleWebmDecoder {
    fn next_frame(&mut self) -> Result<RgbaImage, String> {
        if self.next_frame == self.frames.len() {
            self.color = new_vp9_decoder();
            self.alpha = new_vp9_decoder();
            self.next_frame = 0;
        }
        let (color_packet, alpha_packet) = &self.frames[self.next_frame];
        self.next_frame += 1;
        let color = self
            .color
            .push_frame(color_packet)
            .map_err(|error| {
                format!(
                    "VP9 colour decode failed at frame {}: {error:?}",
                    self.next_frame - 1
                )
            })?
            .ok_or_else(|| format!("VP9 colour frame {} is hidden", self.next_frame - 1))?;
        let alpha = self
            .alpha
            .push_frame(alpha_packet)
            .map_err(|error| {
                format!(
                    "VP9 alpha decode failed at frame {}: {error:?}",
                    self.next_frame - 1
                )
            })?
            .ok_or_else(|| format!("VP9 alpha frame {} is hidden", self.next_frame - 1))?;
        if color.width != self.width || color.height != self.height {
            return Err(format!(
                "VP9 colour dimensions changed to {}x{}",
                color.width, color.height
            ));
        }
        if alpha.width != self.width || alpha.height != self.height {
            return Err(format!(
                "VP9 alpha dimensions changed to {}x{}",
                alpha.width, alpha.height
            ));
        }
        Ok(yuv420_with_alpha(&color, &alpha))
    }
}

fn yuv420_with_alpha(
    color: &oxideav_vp9::Vp9DecodedFrame,
    alpha: &oxideav_vp9::Vp9DecodedFrame,
) -> RgbaImage {
    let width = color.width as usize;
    let height = color.height as usize;
    let chroma_width =
        (width + usize::from(color.subsampling_x)) >> usize::from(color.subsampling_x);
    let mut pixels = vec![0u8; width * height * 4];
    for y in 0..height {
        for x in 0..width {
            let luma_index = y * width + x;
            let chroma_index = (y >> usize::from(color.subsampling_y)) * chroma_width
                + (x >> usize::from(color.subsampling_x));
            let y_sample = sample_u8(color.y[luma_index], color.bit_depth);
            let u_sample = sample_u8(
                color.u[chroma_index.min(color.u.len() - 1)],
                color.bit_depth,
            );
            let v_sample = sample_u8(
                color.v[chroma_index.min(color.v.len() - 1)],
                color.bit_depth,
            );
            let alpha_sample = sample_u8(alpha.y[luma_index], alpha.bit_depth);
            let c = i32::from(y_sample) - 16;
            let d = i32::from(u_sample) - 128;
            let e = i32::from(v_sample) - 128;
            let red = ((298 * c + 459 * e + 128) >> 8).clamp(0, 255) as u8;
            let green = ((298 * c - 55 * d - 136 * e + 128) >> 8).clamp(0, 255) as u8;
            let blue = ((298 * c + 541 * d + 128) >> 8).clamp(0, 255) as u8;
            let offset = (y * width + x) * 4;
            pixels[offset..offset + 4].copy_from_slice(&[red, green, blue, alpha_sample]);
        }
    }
    RgbaImage::from_raw(color.width, color.height, pixels)
        .expect("validated VP9 dimensions must match RGBA buffer")
}

fn sample_u8(sample: u16, bit_depth: u8) -> u8 {
    if bit_depth <= 8 {
        sample.min(255) as u8
    } else {
        let max = (1u32 << bit_depth) - 1;
        ((u32::from(sample) * 255 + max / 2) / max).min(255) as u8
    }
}

fn new_vp9_decoder() -> Vp9SequenceDecoder {
    let mut decoder = Vp9SequenceDecoder::new();
    let execution = ExecutionContext::auto();
    decoder.set_execution_context(&execution);
    decoder
}

fn format_oxide_error(error: OxideError) -> String {
    error.to_string()
}

fn notify_frame_message(host_hwnd: isize, generation: u64, pending: &Arc<AtomicBool>) {
    #[cfg(test)]
    if host_hwnd == 0 { return; }
    if pending.swap(true, Ordering::AcqRel) {
        return;
    }
    unsafe {
        if let Err(error) = windows::Win32::UI::WindowsAndMessaging::PostMessageW(
            Some(windows::Win32::Foundation::HWND(
                host_hwnd as *mut std::ffi::c_void,
            )),
            crate::IDLE_WEBM_FRAME_MESSAGE,
            windows::Win32::Foundation::WPARAM(generation as usize),
            windows::Win32::Foundation::LPARAM(0),
        ) {
            pending.store(false, Ordering::Release);
            crate::log_line(format!(
                "avatar idle WebM frame notification post failed: generation={}, error={}",
                generation, error
            ));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[ignore = "Runs every configured WebM for its full native duration; requires FFmpeg"]
    fn avatar_test_all_native_timelines() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("assets/avatar");
        let manifest: crate::AvatarManifest = serde_json::from_slice(
            &std::fs::read(root.join("avatar_states.json")).unwrap(),
        ).unwrap();
        let states = ["idle", "listening", "thinking", "searching_vault", "reading", "cross_referencing",
            "loading_model", "working", "speaking", "waiting", "success", "warning", "confused", "recovering", "error", "offline"];
        for state in states {
            let names: Vec<&str> = match manifest.animation_variants.get(state) {
                Some(slots) => slots.iter().take(3).filter_map(|name| name.as_deref()).collect(),
                None => manifest.animations.get(state).map(String::as_str).into_iter().collect(),
            };
            assert!(!names.is_empty(), "{state} has no variants");
            for name in names {
                let playback = IdleWebmPlayback::open(&root.join(name)).unwrap();
                let duration = playback.duration;
                let expected_frames = playback.frame_times.len();
                let rendered = Arc::new(AtomicUsize::new(0));
                let ack = rendered.clone();
                let (sender, receiver) = mpsc::sync_channel(2);
                let worker = thread::spawn(move || playback.run_once(&sender, 0, &AtomicBool::new(false), 1,
                    &Arc::new(AtomicBool::new(false)), &ack));
                let mut first = None;
                let mut count = 0;
                loop {
                    match receiver.recv_timeout(duration + Duration::from_secs(60)).unwrap() {
                        IdleWebmMessage::TestFrame(_, _, _, frame_number) => {
                            count += 1;
                            assert_eq!(count, frame_number);
                            if first.is_none() {
                                // Simulate a slow first presentation. The clock must wait for it.
                                thread::sleep(Duration::from_millis(30));
                                first = Some(Instant::now());
                            }
                            rendered.store(frame_number, Ordering::Release);
                        }
                        IdleWebmMessage::Frame(..) => panic!("unexpected runtime frame"),
                        IdleWebmMessage::Completed => break,
                        IdleWebmMessage::Failed(error) => panic!("{state}/{name}: {error}"),
                    }
                }
                let elapsed = first.unwrap().elapsed();
                assert_eq!(count, expected_frames, "{state}/{name} frame count");
                assert!(elapsed >= duration, "{state}/{name} completed early: {elapsed:?} < {duration:?}");
                worker.join().unwrap().unwrap();
                eprintln!("{state}/{name}: {count} frames, native={duration:?}, elapsed={elapsed:?}");
            }
        }
    }

    #[test]
    fn variants_loop_alternate_and_never_repeat() {
        let mut random = 12345;
        assert_eq!(next_variant(1, 0, &mut random), 0);
        assert_eq!(next_variant(2, 0, &mut random), 1);
        assert_eq!(next_variant(2, 1, &mut random), 0);
        let mut current = 0;
        let mut seen = [false; 3];
        for _ in 0..1000 {
            let next = next_variant(3, current, &mut random);
            assert_ne!(next, current);
            seen[next] = true;
            current = next;
        }
        assert!(seen.iter().all(|value| *value));
    }

    #[test]
    fn timeline_uses_pts_and_preserves_final_frame_duration() {
        let (times, duration) = frame_timeline(
            &[
                (Some(2.0), None),
                (Some(2.04), None),
                (Some(2.1), Some(0.05)),
            ],
            Duration::from_millis(40),
        )
        .unwrap();
        assert_eq!(times[0], Duration::ZERO);
        assert!((times[2].as_secs_f64() - 0.1).abs() < 0.000001);
        assert!((duration.as_secs_f64() - 0.15).abs() < 0.000001);
        assert!(frame_timeline(
            &[(Some(1.0), None), (Some(0.5), None)],
            Duration::from_millis(40)
        )
        .is_err());
    }

    #[test]
    fn mixed_native_durations_are_not_fixed_dwell_times() {
        let total: Duration = [5.0, 15.0, 10.0].into_iter().map(|seconds| {
            let (_, duration) = frame_timeline(&[(Some(0.0), Some(seconds - 0.25)),
                (Some(seconds - 0.25), Some(0.25))], Duration::from_millis(40)).unwrap();
            duration
        }).sum();
        assert_eq!(total, Duration::from_secs(30));
    }

    #[test]
    #[ignore = "Production asset acceptance benchmark"]
    fn saved_animations_decode_two_complete_loops() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("assets/avatar");
        for name in [
            "ariadne_loading_model_34e906094d9998bc.webm",
            "ariadne_reading_22f0167c177218d8.webm",
        ] {
            let mut playback = IdleWebmPlayback::open(&root.join(name)).unwrap();
            eprintln!(
                "{name}: frames={}, duration={:?}",
                playback.frame_times.len(),
                playback.duration
            );
            assert!((4.9..5.3).contains(&playback.duration.as_secs_f64()));
            let start = Instant::now();
            for _ in 0..2 {
                for _ in 0..playback.frame_times.len() {
                    playback.decoder.next_frame().unwrap();
                }
            }
            eprintln!("{name}: two loops decoded in {:?}", start.elapsed());
        }
    }

    #[test]
    #[ignore = "Production asset acceptance benchmark; requires software FFmpeg VP9"]
    fn saved_animations_cache_complete_transparent_sequences() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("assets/avatar");
        for name in [
            "ariadne_loading_model_34e906094d9998bc.webm",
            "ariadne_reading_22f0167c177218d8.webm",
        ] {
            let playback = IdleWebmPlayback::open(&root.join(name)).unwrap();
            let start = Instant::now();
            let frames = playback
                .decode_display_cache(&AtomicBool::new(false))
                .unwrap();
            assert_eq!(frames.len(), playback.frame_times.len());
            assert!((4.9..5.3).contains(&playback.duration.as_secs_f64()));
            assert!(frames[0].pixels().any(|pixel| pixel[3] == 0));
            assert!(frames[0].pixels().any(|pixel| pixel[3] > 0));
            eprintln!(
                "{name}: {} frames, {:?} timeline, cache ready in {:?}",
                frames.len(),
                playback.duration,
                start.elapsed()
            );
        }
    }

    #[test]
    #[ignore = "Headless transition benchmark; run through scripts/benchmark-avatar-transitions.py"]
    fn avatar_transition_benchmark() {
        let state = std::env::var("ARIADNE_BENCH_STATE").expect("benchmark state");
        let baseline = std::env::var("ARIADNE_BENCH_MODE").as_deref() == Ok("baseline");
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("assets/avatar");
        let manifest: crate::AvatarManifest = serde_json::from_slice(
            &std::fs::read(root.join("avatar_states.json")).expect("manifest"),
        ).expect("valid manifest");
        let names: Vec<&str> = match manifest.animation_variants.get(&state) {
            Some(slots) => slots.iter().take(3).filter_map(|name| name.as_deref()).collect(),
            None => manifest.animations.get(&state).map(String::as_str).into_iter().collect(),
        };
        assert!(!names.is_empty());
        for pass in 1..=2 {
            let start = Instant::now();
            if baseline {
                // The former transition synchronously loaded and resized a PNG
                // before starting WebM preparation. Windows presentation is excluded.
                let png = image::open(root.join(&manifest.states[&state])).expect("fallback PNG").to_rgba8();
                let mut png = png;
                crate::premultiply_rgba(&mut png);
                let (w, h) = crate::scaled_avatar_dimensions(png.width(), png.height());
                std::hint::black_box(image::imageops::resize(&png, w, h, image::imageops::FilterType::Lanczos3));
            }
            let stop = AtomicBool::new(false);
            let mut clips: Vec<_> = names.iter().map(|name| IdleWebmPlayback::open(&root.join(name)).expect("valid WebM")).collect();
            let mut budget = 256 * 1024 * 1024;
            let mut caches = Vec::new();
            for clip in &mut clips {
                let bytes = clip.cache_bytes();
                if bytes <= budget {
                    caches.push(clip.prepare_cache(&stop).expect("decode cache"));
                    budget -= bytes;
                } else {
                    caches.push(None);
                }
            }
            let frame = match &caches[0] {
                Some(frames) => frames[0].clone(),
                None => clips[0].decoder.next_frame().expect("first streaming frame"),
            };
            assert!(frame.pixels().any(|pixel| pixel[3] > 0));
            assert!(frame.pixels().any(|pixel| pixel[3] == 0));
            println!("AVATAR_BENCH {{\"state\":\"{state}\",\"pass\":{pass},\"first_frame_ms\":{:.3},\"cache_mib\":{:.2}}}",
                start.elapsed().as_secs_f64() * 1000.0, (256 * 1024 * 1024 - budget) as f64 / 1048576.0);
            std::hint::black_box((&frame, &caches));
        }
    }

    #[test]
    fn idle_webm_decodes_a_real_alpha_frame() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("assets/avatar/ariadne_idle_small.webm");
        let playback = IdleWebmPlayback::open(&path).expect("idle WebM should validate");
        assert_eq!(playback.decoder.width, 168);
        assert_eq!(playback.decoder.height, 300);
        assert_eq!(playback.decoder.frames.len(), 450);
        let mut decoder = playback.decoder;
        for index in 0..450 {
            let frame = decoder
                .next_frame()
                .unwrap_or_else(|error| panic!("frame {index} should decode: {error}"));
            assert_eq!(frame.dimensions(), (168, 300));
            if index == 0 || index == 449 {
                let transparent = frame.pixels().filter(|pixel| pixel[3] == 0).count();
                let opaque = frame.pixels().filter(|pixel| pixel[3] == 255).count();
                assert!(transparent > 0);
                assert!(opaque > 0);
            }
        }
        let loop_frame = decoder.next_frame().expect("WebM should loop cleanly");
        assert_eq!(loop_frame.dimensions(), (168, 300));
    }
}
