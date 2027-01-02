#![cfg_attr(windows, windows_subsystem = "windows")]

mod idle_webm;
mod gpu_residency;
mod managed_mcp;
mod ollama_supervisor;
mod startup_trace;

use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet, VecDeque};
use std::env;
use std::ffi::c_void;
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::os::windows::io::AsRawHandle;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command};
use std::ptr::null_mut;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicUsize, Ordering};
use std::sync::{mpsc::Receiver, mpsc::TryRecvError, Arc, Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use windows::core::{w, GUID, PCWSTR, BOOL};
use windows::Win32::Foundation::{
    CloseHandle, GetLastError, SetLastError, ERROR_ALREADY_EXISTS, ERROR_PIPE_CONNECTED, GENERIC_WRITE, HINSTANCE,
    HWND, LPARAM, LRESULT, POINT, RECT, WPARAM,
};
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, CreateDIBSection, CreateFontW, DeleteDC, DeleteObject, DrawTextW,
    GetMonitorInfoW, MonitorFromPoint, MONITORINFO, MONITOR_DEFAULTTONEAREST,
    SelectObject, SetBkMode, SetTextColor, AC_SRC_ALPHA, BITMAPINFO, BITMAPINFOHEADER, BI_RGB,
    BLENDFUNCTION, CLIP_DEFAULT_PRECIS, DEFAULT_CHARSET, DEFAULT_PITCH, DEFAULT_QUALITY,
    DIB_RGB_COLORS, DT_CENTER, DT_CALCRECT, DT_NOPREFIX, DT_WORDBREAK,
    FF_DONTCARE, FW_NORMAL, OUT_DEFAULT_PRECIS, TRANSPARENT,
};
use windows::Win32::Storage::FileSystem::{CreateFileW, ReadFile, WriteFile, PIPE_ACCESS_INBOUND};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, IsProcessInJob, QueryInformationJobObject, SetInformationJobObject, TerminateJobObject,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    JobObjectExtendedLimitInformation,
    JobObjectBasicAccountingInformation, JOBOBJECT_BASIC_ACCOUNTING_INFORMATION,
};
use windows::Win32::System::Pipes::{
    ConnectNamedPipe, CreateNamedPipeW, DisconnectNamedPipe, PIPE_READMODE_MESSAGE,
    PIPE_TYPE_MESSAGE, PIPE_WAIT,
};
use windows::Win32::System::Threading::{AttachThreadInput, GetCurrentProcessId, GetCurrentThreadId, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION};
use windows::Win32::UI::Shell::{
    ShellExecuteW, Shell_NotifyIconW, NIF_GUID, NIF_ICON, NIF_MESSAGE, NIF_TIP, NIM_ADD,
    NIM_DELETE, NIM_SETVERSION, NOTIFYICONDATAW, NOTIFYICON_VERSION_4,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{ReleaseCapture, SetCapture, SetFocus, SetActiveWindow};
use windows::Win32::System::SystemServices::MK_LBUTTON;
use windows::Win32::UI::WindowsAndMessaging::{
    AppendMenuW, BringWindowToTop, CreatePopupMenu, CreateWindowExW, DefWindowProcW, DestroyMenu, DestroyWindow,
    DispatchMessageW, EnumWindows, GetForegroundWindow, GetCursorPos, GetMessageW, GetSystemMetrics, GetWindowLongPtrW,
    GetWindowRect, GetWindowThreadProcessId, IsIconic, IsWindow, IsWindowVisible, LoadCursorW, LoadIconW, PostMessageW,
    PostQuitMessage, RegisterClassW, RegisterWindowMessageW, SetForegroundWindow,
    SetWindowLongPtrW, SetWindowPos, ShowWindow, TrackPopupMenu, TranslateMessage,
    UpdateLayeredWindow, CS_HREDRAW, CS_VREDRAW, CW_USEDEFAULT, GWLP_USERDATA, HTCLIENT,
    HTTRANSPARENT, IDC_ARROW, IDI_APPLICATION, MA_NOACTIVATE, MF_SEPARATOR, MF_STRING,
    MSG, SWP_NOACTIVATE, SWP_NOSIZE, SW_HIDE,
    SW_SHOWNORMAL, SW_SHOWNOACTIVATE, SW_RESTORE, SWP_NOMOVE, SWP_SHOWWINDOW, HWND_TOP, TPM_RIGHTBUTTON, ULW_ALPHA, WM_APP, WM_CLOSE, WM_COMMAND,
    WM_CONTEXTMENU, WM_DESTROY, WM_LBUTTONDBLCLK, WM_LBUTTONDOWN, WM_LBUTTONUP,
    WM_MOUSEACTIVATE, WM_MOUSEMOVE, WM_NCHITTEST, WM_NULL, WM_RBUTTONUP,
    WNDCLASSW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_POPUP,
};

const PIPE_NAME: &str = r"\\.\pipe\ariadne-control";
const PIPE_NAME_W: PCWSTR = w!(r"\\.\pipe\ariadne-control");
const PIPE_MESSAGE: u32 = WM_APP + 11;
const FINAL_IDLE_MESSAGE: u32 = WM_APP + 12;
const IDLE_WEBM_FRAME_MESSAGE: u32 = WM_APP + 13;
const TRAY_OPEN_MESSAGE: u32 = WM_APP + 14;
const TRAY_MENU_MESSAGE: u32 = WM_APP + 15;
const PRESENTATION_ADVANCE_MESSAGE: u32 = WM_APP + 16;
const EXIT_READY_MESSAGE: u32 = WM_APP + 17;
const ID_OPEN: usize = 1001;
const ID_RESTART: usize = 1002;
const ID_SHOW_AVATAR: usize = 1003;
const ID_HIDE_AVATAR: usize = 1004;
const ID_EXIT: usize = 1005;
const HOST_MUTEX: PCWSTR = w!("Local\\AriadneHost");
const CREATE_NO_WINDOW_FLAGS: u32 = 0x0800_0000;
const TRAY_GUID: GUID = GUID::from_u128(0x9b1f5e23_7b83_4f39_a7c8_5e3e4f2ad6b1);
const AVATAR_MAX_HEIGHT: u32 = 300;
const AVATAR_VIEW_WIDTH: u32 = 400;
const AVATAR_VIEW_HEIGHT: u32 = 360;
const AVATAR_GROUND_Y: i32 = 340;
const AVATAR_BUBBLE_WIDTH: u32 = 180;

#[derive(Debug, PartialEq)]
struct AvatarPlacement { width: u32, height: u32, left: i32, top: i32 }

fn avatar_placement(width: u32, height: u32, geometry: AvatarGeometry) -> AvatarPlacement {
    let scale = AVATAR_MAX_HEIGHT as f32 * geometry.scale / geometry.reference_height;
    let scaled_width = (width as f32 * scale).round().max(1.0) as u32;
    let scaled_height = (height as f32 * scale).round().max(1.0) as u32;
    AvatarPlacement {
        width: scaled_width,
        height: scaled_height,
        left: AVATAR_VIEW_WIDTH as i32 / 2 - (scaled_width as f32 * geometry.ground_x).round() as i32,
        top: AVATAR_GROUND_Y - (scaled_height as f32 * geometry.ground_y).round() as i32,
    }
}

fn avatar_window_origin(ground: &AvatarPosition, bubble_height: u32) -> (i32, i32) {
    (ground.x - AVATAR_VIEW_WIDTH as i32 / 2, ground.y - AVATAR_GROUND_Y - bubble_height as i32)
}
const BUBBLE_MAX_HEIGHT: u32 = 50;
const FINAL_STATE_HOLD_SECONDS: u64 = 15;
const MAX_PENDING_PRESENTATION_STATES: usize = 3;
const AVATAR_DRAG_THRESHOLD_FALLBACK: u32 = 5;
const BUBBLE_HORIZONTAL_PADDING: u32 = 8;
const BUBBLE_CORNER_RADIUS: u32 = 6;
// Derived from configuration-avatar.css .avatar-preview-button: #13303B.
// Pixels remain alpha-bearing so the layered overlay keeps its transparency.
const BUBBLE_BACKGROUND_BGRA: [u8; 4] = [59, 48, 19, 220];
const MAX_SOURCE_DIMENSION: u32 = 4096;
const DASHBOARD_URL: &str = "https://ariadne.dia.net.au/";
const DASHBOARD_URL_W: PCWSTR = w!("https://ariadne.dia.net.au/");
const NIN_SELECT_EVENT: u32 = 0x0400;
const NIN_KEYSELECT_EVENT: u32 = 0x0401;

static LAB_RUNNER_ACTIVE: AtomicBool = AtomicBool::new(false);
static DUNGEON_ACTIVE: AtomicBool = AtomicBool::new(false);
static HOST_EXIT_REQUESTED: AtomicBool = AtomicBool::new(false);
static EXIT_OFFLINE_FRAME: OnceLock<Instant> = OnceLock::new();
static EXIT_OFFLINE_UNAVAILABLE: AtomicBool = AtomicBool::new(false);
static LOG_LOCK: OnceLock<Mutex<()>> = OnceLock::new();
static TRAY_CALLBACK_MESSAGE: AtomicU32 = AtomicU32::new(0);

#[derive(Debug, Deserialize)]
struct AvatarManifest {
    version: u32,
    states: HashMap<String, String>,
    #[serde(default)]
    animations: HashMap<String, String>,
    #[serde(default)]
    animation_variants: HashMap<String, Vec<Option<String>>>,
    #[serde(default)]
    geometry: HashMap<String, AvatarGeometry>,
}

#[derive(Debug, Deserialize, Clone, Copy)]
struct AvatarGeometry {
    reference_height: f32,
    ground_x: f32,
    ground_y: f32,
    #[serde(default = "default_avatar_scale")]
    scale: f32,
}

fn default_avatar_scale() -> f32 { 1.0 }

#[derive(Debug, Deserialize, Default)]
struct AriadneConfiguration {
    avatar: Option<AvatarConfiguration>,
}

#[derive(Debug, Deserialize, Default)]
struct AvatarConfiguration {
    enabled: Option<bool>,
    asset_directory: Option<String>,
    state_assets: Option<HashMap<String, String>>,
}

struct AvatarSettings {
    enabled: bool,
    asset_root: PathBuf,
    state_assets: HashMap<String, String>,
}

#[derive(Debug, Deserialize)]
struct HostMessage {
    v: u32,
    #[serde(rename = "type")]
    kind: String,
    state: Option<String>,
    status: Option<String>,
    text: Option<String>,
    x: Option<i32>,
    y: Option<i32>,
    run_id: Option<String>,
    launch_id: Option<String>,
    operation_id: Option<String>,
    variant_index: Option<usize>,
}

enum UiEvent {
    Pipe(HostMessage),
    CoreLaunched(String),
    CoreAvailable,
    PresenceReadiness(bool),
    CoreUnavailable(String),
    CoreExited,
    CoreStopped,
    LabRunnerClosed(bool),
    DungeonClosed,
}

#[derive(Clone)]
struct UiQueue {
    events: Arc<Mutex<VecDeque<UiEvent>>>,
    hwnd: isize,
}

impl UiQueue {
    fn push(&self, event: UiEvent) {
        if let Ok(mut events) = self.events.lock() {
            events.push_back(event);
        }
        unsafe {
            let _ = PostMessageW(
                Some(HWND(self.hwnd as *mut c_void)),
                PIPE_MESSAGE,
                WPARAM(0),
                LPARAM(0),
            );
        }
    }

    fn drain(&self) -> Vec<UiEvent> {
        self.events
            .lock()
            .map(|mut events| events.drain(..).collect())
            .unwrap_or_default()
    }
}

fn now_text() -> String {
    let elapsed = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    format!("{}.{:03}", elapsed.as_secs(), elapsed.subsec_millis())
}

// Log limits are measured in bytes, but UTF-8 strings may only be sliced at
// character boundaries. Advance to the next boundary to keep the tail bounded.
fn log_tail(content: &str, max_bytes: usize) -> &str {
    let mut start = content.len().saturating_sub(max_bytes);
    while !content.is_char_boundary(start) {
        start += 1;
    }
    &content[start..]
}

fn log_line(message: impl AsRef<str>) {
    let guard = LOG_LOCK.get_or_init(|| Mutex::new(())).lock();
    if guard.is_err() {
        return;
    }
    let path = env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
        .join("Ariadne");
    if fs::create_dir_all(&path).is_err() {
        return;
    }
    let file_path = path.join("host.log");
    if let Ok(metadata) = fs::metadata(&file_path) {
        if metadata.len() > 256 * 1024 {
            if let Ok(content) = fs::read_to_string(&file_path) {
                let _ = fs::write(&file_path, log_tail(&content, 128 * 1024));
            }
        }
    }
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(file_path) {
        let _ = writeln!(file, "[{}] {}", now_text(), message.as_ref());
    }
}

fn tray_log_line(message: impl AsRef<str>) {
    let guard = LOG_LOCK.get_or_init(|| Mutex::new(())).lock();
    if guard.is_err() {
        return;
    }
    let path = env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
        .join("Ariadne");
    if fs::create_dir_all(&path).is_err() {
        return;
    }
    let file_path = path.join("tray.log");
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(file_path) {
        let _ = writeln!(file, "[{}] {}", now_text(), message.as_ref());
    }
}

fn project_root_from(candidate: &Path) -> Option<PathBuf> {
    let mut current = if candidate.is_file() {
        candidate.parent().unwrap_or(candidate).to_path_buf()
    } else {
        candidate.to_path_buf()
    };
    for _ in 0..12 {
        if current.join("control-plane").join("server.py").is_file() {
            return Some(current);
        }
        if !current.pop() {
            break;
        }
    }
    None
}

fn find_project_root(exe: &Path) -> PathBuf {
    if let Some(configured) = env::var_os("ARIADNE_PROJECT_ROOT") {
        if let Some(root) = project_root_from(&PathBuf::from(configured)) {
            return root;
        }
    }
    if let Some(root) = project_root_from(exe) {
        return root;
    }
    if let Ok(current_dir) = env::current_dir() {
        if let Some(root) = project_root_from(&current_dir) {
            return root;
        }
    }
    if let Some(root) = project_root_from(Path::new(env!("CARGO_MANIFEST_DIR"))) {
        return root;
    }
    env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn resolve_python(project_root: &Path) -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Some(value) = env::var_os("ARIADNE_PYTHON") {
        candidates.push(PathBuf::from(value));
    }
    candidates.push(project_root.join(".venv\\Scripts\\python.exe"));
    if let Some(user_profile) = env::var_os("USERPROFILE") {
        candidates.push(PathBuf::from(user_profile).join(
            ".cache\\codex-runtimes\\codex-primary-runtime\\dependencies\\python\\python.exe",
        ));
    }
    if let Some(local_app_data) = env::var_os("LOCALAPPDATA") {
        candidates
            .push(PathBuf::from(local_app_data).join("Programs\\Python\\Python312\\python.exe"));
    }
    if let Some(path_value) = env::var_os("PATH") {
        for directory in env::split_paths(&path_value) {
            candidates.push(directory.join("python.exe"));
        }
    }
    candidates.into_iter().find(|candidate| candidate.is_file())
}

fn startup_readiness_timed_out(ever_ready: bool, reported: bool, elapsed: Duration) -> bool {
    !ever_ready && !reported && elapsed >= Duration::from_secs(30)
}

fn readiness_failure_confirmed(elapsed: Duration) -> bool {
    elapsed >= Duration::from_secs(30)
}

fn health_check() -> bool {
    let address = ("127.0.0.1", 8765)
        .to_socket_addrs()
        .ok()
        .and_then(|mut addrs| addrs.next());
    let Some(address) = address else { return false };
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(250)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
    if stream
        .write_all(b"GET /api/core/ready HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        .is_err()
    {
        return false;
    }
    let mut body = String::new();
    let _ = stream.read_to_string(&mut body);
    (body.starts_with("HTTP/1.0 200") || body.starts_with("HTTP/1.1 200"))
        && body.contains("Server: AriadneLocal/")
}

fn presence_signals_ready() -> Option<bool> {
    let address = "127.0.0.1:8765".parse().ok()?;
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(250)).ok()?;
    stream.set_read_timeout(Some(Duration::from_secs(4))).ok()?;
    stream.write_all(b"GET /api/core/presence-readiness HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n").ok()?;
    let mut response = String::new();
    stream.read_to_string(&mut response).ok()?;
    let (_, body) = response.split_once("\r\n\r\n")?;
    let payload: serde_json::Value = serde_json::from_str(body).ok()?;
    payload.get("signals_ready")?.as_bool()
}

fn request_core_shutdown() -> bool {
    let address = ("127.0.0.1", 8765)
        .to_socket_addrs()
        .ok()
        .and_then(|mut addrs| addrs.next());
    let Some(address) = address else { return false };
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(250)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(750)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(750)));
    if stream
        .write_all(
            b"POST /api/system/shutdown HTTP/1.0\r\nHost: localhost\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        )
        .is_err()
    {
        return false;
    }
    let mut response = String::new();
    let _ = stream.read_to_string(&mut response);
    (response.starts_with("HTTP/1.0 200") || response.starts_with("HTTP/1.1 200"))
        && response.contains("AriadneLocal/")
}

fn core_shutdown_status() -> Option<(String, String)> {
    let address = ("127.0.0.1", 8765)
        .to_socket_addrs()
        .ok()
        .and_then(|mut addrs| addrs.next())?;
    let mut stream = TcpStream::connect_timeout(&address, Duration::from_millis(250)).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_millis(750)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(750)));
    stream
        .write_all(
            b"GET /api/system/shutdown/status HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n",
        )
        .ok()?;
    let mut response = String::new();
    stream.read_to_string(&mut response).ok()?;
    if !(response.starts_with("HTTP/1.0 200") || response.starts_with("HTTP/1.1 200")) {
        return None;
    }
    let body = response.split_once("\r\n\r\n")?.1;
    let payload: serde_json::Value = serde_json::from_str(body.trim()).ok()?;
    let state = payload.get("state")?.as_str()?.to_owned();
    let message = payload
        .get("message")
        .and_then(serde_json::Value::as_str)
        .unwrap_or("")
        .to_owned();
    Some((state, message))
}

fn spawn_core(
    project_root: &Path,
    ui: UiQueue,
) -> Option<ProcessState> {
    let Some(python) = resolve_python(project_root) else {
        log_line("Python interpreter unavailable; core is offline");
        ui.push(UiEvent::CoreUnavailable(
            "No Python interpreter found. Set ARIADNE_PYTHON.".into(),
        ));
        return None;
    };
    let server = project_root.join("control-plane").join("server.py");
    if !server.is_file() {
        log_line(format!(
            "Python core entry point missing: {}",
            server.display()
        ));
        ui.push(UiEvent::CoreUnavailable(
            "control-plane/server.py is missing.".into(),
        ));
        return None;
    }
    let launcher = python
        .parent()
        .map(|parent| parent.join("pythonw.exe"))
        .filter(|p| p.is_file())
        .unwrap_or(python.clone());
    let command_text = format!("{} {}", launcher.display(), server.display());
    log_line(format!("launching Python core: {}", command_text));
    startup_trace::mark("core_spawn_start", "started", serde_json::json!({}));
    let mut command = Command::new(&launcher);
    command.env("ARIADNE_RUNTIME_SUPERVISOR", "1");
    if let Some(root) = managed_mcp::framework_root_override() {
        command.env("ARIADNE_VAULT_FRAMEWORK_ROOT", root);
    }
    if let Some(run_id) = startup_trace::run_id() {
        command.env("ARIADNE_STARTUP_RUN_ID", run_id);
    }
    command
        .arg(&server)
        .current_dir(project_root)
        .creation_flags(CREATE_NO_WINDOW_FLAGS);
    let Ok(mut child) = command.spawn() else {
        startup_trace::mark("core_spawn_failed", "error", serde_json::json!({}));
        log_line("Python core failed to launch; core is offline");
        ui.push(UiEvent::CoreUnavailable(
            "Python core failed to launch.".into(),
        ));
        return None;
    };
    startup_trace::mark("core_spawn_end", "ready", serde_json::json!({"pid": child.id()}));
    let core_pid = child.id();
    let core_started = Instant::now();
    let job = match create_core_job(&child) {
        Ok(job) => job,
        Err(error) => {
            log_line(format!("Python core process ownership setup failed: {}", error));
            let _ = child.kill();
            let _ = child.wait();
            ui.push(UiEvent::CoreUnavailable(
                "Python core process ownership could not be established.".into(),
            ));
            return None;
        }
    };
    log_line(format!(
        "Python core assigned to lifecycle job: pid={}, job={:?}",
        child.id(), job
    ));
    // Publish launch before either monitor can publish readiness or exit.
    ui.push(UiEvent::CoreLaunched(command_text));
    let child = Arc::new(Mutex::new(child));
    let wait_events = ui.clone();
    let wait_child = child.clone();
    let (wait_tx, wait_rx) = std::sync::mpsc::channel();
    thread::spawn(move || {
        let status = loop {
            let result = wait_child
                .lock()
                .ok()
                .and_then(|mut owned_child| owned_child.try_wait().ok());
            match result {
                Some(Some(value)) => break value.code(),
                Some(None) => thread::sleep(Duration::from_millis(100)),
                None => break None,
            }
        };
        log_line(format!("Python core exited: {:?}", status));
        wait_events.push(UiEvent::CoreExited);
        let _ = wait_tx.send(());
    });
    let readiness_ui = ui.clone();
    let readiness_stop = Arc::new(AtomicBool::new(false));
    let readiness_stop_thread = readiness_stop.clone();
    thread::spawn(move || {
        let mut available = false;
        let mut startup_failure_reported = false;
        let mut startup_ready_recorded = false;
        let mut last_presence_ready: Option<bool> = None;
        let mut unavailable_since: Option<Instant> = None;
        loop {
            if readiness_stop_thread.load(Ordering::Relaxed) {
                break;
            }
            if health_check() {
                unavailable_since = None;
                if !available {
                    log_line("core available");
                    if !startup_ready_recorded {
                        startup_trace::mark("core_ready", "ready", serde_json::json!({"pid": core_pid, "duration_ms": core_started.elapsed().as_secs_f64() * 1000.0}));
                        startup_ready_recorded = true;
                    }
                    available = true;
                    readiness_ui.push(UiEvent::CoreAvailable);
                }
                if let Some(ready) = presence_signals_ready() {
                    if last_presence_ready != Some(ready) {
                        readiness_ui.push(UiEvent::PresenceReadiness(ready));
                        last_presence_ready = Some(ready);
                    }
                }
                // Routine health checks must not overwrite real model-loading
                // or other activity cues on the companion.
                thread::sleep(Duration::from_secs(5));
                continue;
            }
            let failed_since = *unavailable_since.get_or_insert_with(Instant::now);
            last_presence_ready = None;
            if available && readiness_failure_confirmed(failed_since.elapsed()) {
                log_line("core became unavailable");
                readiness_ui.push(UiEvent::CoreUnavailable(
                    "Ariadne core health check is no longer responding.".into(),
                ));
                available = false;
            } else if startup_readiness_timed_out(
                startup_ready_recorded, startup_failure_reported, core_started.elapsed()
            ) {
                log_line("core startup readiness timed out; readiness monitor will continue");
                readiness_ui.push(UiEvent::CoreUnavailable(
                    "Python launched but the core readiness endpoint did not respond within 30 seconds.".into(),
                ));
                startup_failure_reported = true;
            }
            thread::sleep(Duration::from_secs(1));
        }
    });
    Some(ProcessState {
        child,
        job,
        wait_rx,
        readiness_stop,
        started_at: core_started,
    })
}

struct ProcessState {
    child: Arc<Mutex<Child>>,
    job: windows::Win32::Foundation::HANDLE,
    wait_rx: std::sync::mpsc::Receiver<()>,
    readiness_stop: Arc<AtomicBool>,
    started_at: Instant,
}

impl Drop for ProcessState {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.job);
        }
    }
}

enum SupervisorCommand {
    Restart,
    Stop,
}

struct CoreSupervisor {
    commands: std::sync::mpsc::Sender<SupervisorCommand>,
    join: Option<thread::JoinHandle<()>>,
}

impl CoreSupervisor {
    fn start(project_root: PathBuf, ui: UiQueue) -> Self {
        let (tx, rx) = std::sync::mpsc::channel();
        let join = thread::spawn(move || {
            let mut process = spawn_core(&project_root, ui.clone());
            let mut restart_at: Option<Instant> = process.is_none().then(|| Instant::now() + Duration::from_secs(1));
            let mut restart_attempt = 0u32;
            loop {
                if let Some(current) = process.as_ref() {
                    if current.wait_rx.try_recv().is_ok() {
                        if current.started_at.elapsed() >= Duration::from_secs(60) {
                            restart_attempt = 0;
                        }
                        restart_attempt = restart_attempt.saturating_add(1);
                        let delay = (1u64 << restart_attempt.min(5)).min(30);
                        log_line(format!("Python core exited unexpectedly; restart attempt {} is delayed {} seconds", restart_attempt, delay));
                        process = None;
                        restart_at = Some(Instant::now() + Duration::from_secs(delay));
                    }
                }
                if process.is_none() && restart_at.is_some_and(|at| Instant::now() >= at) {
                    restart_attempt = restart_attempt.saturating_add(1);
                    log_line(format!("automatic Python core restart attempt {}", restart_attempt));
                    process = spawn_core(&project_root, ui.clone());
                    let delay = 1u64 << restart_attempt.min(5);
                    restart_at = if process.is_some() {
                        None
                    } else {
                        Some(Instant::now() + Duration::from_secs(delay.min(30)))
                    };
                }
                match rx.recv_timeout(Duration::from_millis(500)) {
                    Ok(SupervisorCommand::Restart) => {
                        log_line("restart requested");
                        restart_at = None;
                        restart_attempt = 0;
                        if let Some(current) = process.as_ref() {
                            terminate_core(current);
                        }
                        if let Some(current) = process.take() {
                            let _ = current.wait_rx.recv_timeout(Duration::from_secs(10));
                        }
                        process = spawn_core(&project_root, ui.clone());
                        if process.is_none() {
                            restart_attempt = 1;
                            restart_at = Some(Instant::now() + Duration::from_secs(2));
                        }
                    }
                    Ok(SupervisorCommand::Stop)
                    | Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                        if let Some(current) = process.as_ref() {
                            terminate_core(current);
                        }
                        if let Some(current) = process.take() {
                            let _ = current.wait_rx.recv_timeout(Duration::from_secs(10));
                        }
                        log_line("Python core stopped during host shutdown");
                        ui.push(UiEvent::CoreStopped);
                        break;
                    }
                    Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
                }
            }
        });
        Self {
            commands: tx,
            join: Some(join),
        }
    }

    fn restart(&self) {
        let _ = self.commands.send(SupervisorCommand::Restart);
    }

    fn request_stop(&self) -> bool {
        self.commands.send(SupervisorCommand::Stop).is_ok()
    }

    fn stop(mut self) {
        let _ = self.commands.send(SupervisorCommand::Stop);
        if let Some(join) = self.join.take() {
            let _ = join.join();
        }
    }
}

fn terminate_core(process: &ProcessState) {
    process.readiness_stop.store(true, Ordering::Relaxed);
    if request_core_shutdown() {
        log_line("Python core graceful shutdown requested");
        let deadline = Instant::now() + Duration::from_secs(180);
        let mut completion_seen = false;
        let mut failure_seen = false;
        while Instant::now() < deadline {
            if let Some((state, message)) = core_shutdown_status() {
                match state.as_str() {
                    "complete" => {
                        log_line(format!("Python core shutdown complete: {}", message));
                        completion_seen = true;
                        break;
                    }
                    "failed" => {
                        log_line(format!("Python core shutdown reported failure: {}", message));
                        failure_seen = true;
                        break;
                    }
                    _ => {}
                }
            }
            let exited = process
                .child
                .lock()
                .ok()
                .and_then(|mut child| child.try_wait().ok())
                .flatten()
                .is_some();
            if exited {
                log_line(if completion_seen {
                    "Python core exited after positive shutdown completion"
                } else {
                    "Python core exited before positive shutdown completion"
                });
                return;
            }
            thread::sleep(Duration::from_millis(250));
        }
        if completion_seen {
            let exit_deadline = Instant::now() + Duration::from_secs(30);
            while Instant::now() < exit_deadline {
                let exited = process
                    .child
                    .lock()
                    .ok()
                    .and_then(|mut child| child.try_wait().ok())
                    .flatten()
                    .is_some();
                if exited {
                    log_line("Python core exited after positive shutdown completion");
                    return;
                }
                thread::sleep(Duration::from_millis(250));
            }
        } else if failure_seen {
            log_line("Python core shutdown did not complete; allowing a short exit window before fallback termination");
            let exit_deadline = Instant::now() + Duration::from_secs(10);
            while Instant::now() < exit_deadline {
                let exited = process
                    .child
                    .lock()
                    .ok()
                    .and_then(|mut child| child.try_wait().ok())
                    .flatten()
                    .is_some();
                if exited {
                    log_line("Python core exited after reporting shutdown failure");
                    return;
                }
                thread::sleep(Duration::from_millis(250));
            }
        } else {
            log_line("Python core shutdown completion timed out after 180 seconds");
        }
        log_line("Python core graceful shutdown fallback: terminating lifecycle job");
    }
    unsafe {
        match TerminateJobObject(process.job, 1) {
            Ok(()) => log_line("Python core lifecycle job termination requested"),
            Err(error) => {
                log_line(format!(
                    "Python core lifecycle job termination failed: {}; falling back to direct child termination",
                    error
                ));
                match process.child.lock() {
                    Ok(mut child) => match child.kill() {
                        Ok(()) => log_line("Python core direct termination requested"),
                        Err(error) => log_line(format!(
                            "Python core direct termination failed: {}",
                            error
                        )),
                    },
                    Err(_) => log_line("Python core direct termination failed: child lock poisoned"),
                }
            }
        }
    }
}

fn create_core_job(child: &Child) -> Result<windows::Win32::Foundation::HANDLE, String> {
    unsafe {
        let job = CreateJobObjectW(None, PCWSTR::null()).map_err(|error| error.to_string())?;
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if let Err(error) = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &limits as *const _ as *const c_void,
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        ) {
            let _ = CloseHandle(job);
            return Err(format!("could not configure lifecycle job: {}", error));
        }
        let process = windows::Win32::Foundation::HANDLE(child.as_raw_handle() as *mut c_void);
        if let Err(error) = AssignProcessToJobObject(job, process) {
            let _ = CloseHandle(job);
            return Err(format!("could not assign Python core to lifecycle job: {}", error));
        }
        Ok(job)
    }
}

fn canonical_state(value: &str) -> bool {
    matches!(
        value,
        "idle"
            | "listening"
            | "thinking"
            | "searching_vault"
            | "reading"
            | "cross_referencing"
            | "loading_model"
            | "working"
            | "speaking"
            | "waiting"
            | "success"
            | "warning"
            | "confused"
            | "recovering"
            | "error"
            | "offline"
    )
}

fn state_status(state: &str) -> Option<&'static str> {
    match state {
        "listening" => Some("Listening..."),
        "thinking" => Some("Thinking..."),
        "searching_vault" => Some("Searching the Vault..."),
        "reading" => Some("Reading..."),
        "cross_referencing" => Some("Cross-referencing..."),
        "loading_model" => Some("Loading model..."),
        "working" => Some("Working..."),
        "waiting" => Some("Waiting..."),
        "success" => Some("Done."),
        "warning" => Some("Warning..."),
        "confused" => Some("Checking that..."),
        "recovering" => Some("Recovering..."),
        "error" => Some("An error occurred."),
        "offline" => Some("Offline"),
        // Speaking receives its dialogue through the separate `say` event.
        "idle" | "speaking" => None,
        _ => None,
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum PresentationTiming {
    Priority,
    MinimumDwell(u64),
    BoundedCue(u64),
}

fn presentation_timing(state: &str) -> PresentationTiming {
    match state {
        // Reading is a short semantic cue. It returns to the broader request
        // state when no newer event has arrived, instead of holding for the
        // entire model operation.
        "reading" => PresentationTiming::BoundedCue(800),
        "success" | "warning" | "error" => PresentationTiming::BoundedCue(4000),
        "cross_referencing" => PresentationTiming::MinimumDwell(1_000),
        "thinking" | "working" | "searching_vault" | "loading_model" | "waiting" => {
            PresentationTiming::MinimumDwell(850)
        }
        "listening" => PresentationTiming::MinimumDwell(650),
        _ => PresentationTiming::Priority,
    }
}

fn review_event_allowed(owner: Option<&str>, id: &str, state: &str) -> bool {
    state == "working" || owner == Some(id)
}

#[cfg(test)]
fn presentation_dwell_millis(state: &str) -> Option<u64> {
    match presentation_timing(state) {
        PresentationTiming::Priority => None,
        PresentationTiming::MinimumDwell(milliseconds)
        | PresentationTiming::BoundedCue(milliseconds) => Some(milliseconds),
    }
}

fn pipe_receiver(ui: UiQueue, stop: Arc<AtomicBool>) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        log_line(format!("IPC receiver listening on {}", PIPE_NAME));
        while !stop.load(Ordering::Acquire) {
            let pipe = unsafe {
                CreateNamedPipeW(
                    PIPE_NAME_W,
                    PIPE_ACCESS_INBOUND,
                    PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT,
                    1,
                    8192,
                    8192,
                    0,
                    None,
                )
            };
            if pipe.is_invalid() {
                log_line("could not create named pipe");
                break;
            }
            let connected = unsafe {
                ConnectNamedPipe(pipe, None).is_ok() || GetLastError() == ERROR_PIPE_CONNECTED
            };
            if connected {
                let mut bytes = Vec::new();
                loop {
                    let mut buffer = [0u8; 2048];
                    let mut read = 0u32;
                    let ok = unsafe {
                        ReadFile(pipe, Some(&mut buffer), Some(&mut read as *mut u32), None).is_ok()
                    };
                    if !ok || read == 0 {
                        break;
                    }
                    bytes.extend_from_slice(&buffer[..read as usize]);
                    while let Some(index) = bytes.iter().position(|byte| *byte == b'\n') {
                        let line = bytes.drain(..=index).collect::<Vec<_>>();
                        let text = String::from_utf8_lossy(&line[..line.len().saturating_sub(1)]);
                        match serde_json::from_str::<HostMessage>(&text) {
                            Ok(message) if message.v == 1 => {
                                if message.kind == "launch_dungeon" {
                                    log_line(format!("Dungeon launch IPC received: operation_id={}", message.operation_id.as_deref().unwrap_or("missing")));
                                }
                                ui.push(UiEvent::Pipe(message));
                            }
                            Ok(_) => log_line("ignored IPC message with unsupported version"),
                            Err(_) => log_line("ignored malformed IPC message"),
                        }
                    }
                }
            }
            unsafe {
                let _ = DisconnectNamedPipe(pipe);
                let _ = CloseHandle(pipe);
            }
        }
        log_line("IPC receiver stopped");
    })
}

fn wake_pipe_receiver() {
    unsafe {
        if let Ok(handle) = CreateFileW(
            PIPE_NAME_W,
            GENERIC_WRITE.0,
            windows::Win32::Storage::FileSystem::FILE_SHARE_MODE(0),
            None,
            windows::Win32::Storage::FileSystem::OPEN_EXISTING,
            windows::Win32::Storage::FileSystem::FILE_ATTRIBUTE_NORMAL,
            None,
        ) {
            let mut written = 0u32;
            let _ = WriteFile(handle, Some(b"\n"), Some(&mut written as *mut u32), None);
            let _ = CloseHandle(handle);
        }
    }
}

fn load_manifest(asset_root: &Path) -> AvatarManifest {
    let path = asset_root.join("avatar_states.json");
    match fs::read_to_string(&path)
        .ok()
        .and_then(|text| serde_json::from_str::<AvatarManifest>(&text).ok())
    {
        Some(manifest) if manifest.version == 1 => manifest,
        _ => {
            log_line(format!(
                "avatar manifest unavailable or unsupported: {}",
                path.display()
            ));
            AvatarManifest {
                version: 1,
                states: HashMap::new(),
                animations: HashMap::new(),
                animation_variants: HashMap::new(),
                geometry: HashMap::new(),
            }
        }
    }
}

fn configuration_path() -> PathBuf {
    if let Some(explicit) = env::var_os("ARIADNE_CONFIG_PATH") {
        let path = PathBuf::from(explicit);
        if !path.as_os_str().is_empty() {
            return path;
        }
    }
    env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
        .join("Ariadne\\configuration.json")
}

fn load_avatar_settings(exe: &Path, project_root: &Path) -> AvatarSettings {
    let default_root = find_asset_root(exe, project_root);
    let saved = fs::read_to_string(configuration_path())
        .ok()
        .and_then(|text| serde_json::from_str::<AriadneConfiguration>(&text).ok());
    let Some(avatar) = saved.and_then(|configuration| configuration.avatar) else {
        return AvatarSettings {
            enabled: true,
            asset_root: default_root,
            state_assets: HashMap::new(),
        };
    };

    let asset_root = match avatar.asset_directory.as_deref() {
        Some(value) if !value.trim().is_empty() => {
            let candidate = PathBuf::from(value);
            if candidate.is_absolute() {
                candidate
            } else {
                log_line(format!(
                    "avatar asset directory is not absolute; using default: {}",
                    value
                ));
                default_root
            }
        }
        _ => default_root,
    };
    AvatarSettings {
        enabled: avatar.enabled.unwrap_or(true),
        asset_root,
        state_assets: avatar.state_assets.unwrap_or_default(),
    }
}

fn find_asset_root(exe: &Path, project_root: &Path) -> PathBuf {
    let candidates = [
        exe.parent()
            .unwrap_or_else(|| Path::new("."))
            .join("assets\\avatar"),
        project_root.join("control-plane\\host\\assets\\avatar"),
    ];
    candidates
        .iter()
        .find(|path| path.join("avatar_states.json").is_file())
        .cloned()
        .unwrap_or_else(|| candidates[0].clone())
}

#[derive(Deserialize, Serialize, Default)]
struct AvatarPosition {
    x: i32,
    y: i32,
    #[serde(default)]
    anchor_version: u32,
}

#[derive(Clone, Copy)]
enum AvatarInteractionMode {
    PotentialClick,
    Dragging,
}

struct AvatarDrag {
    start_x: i32,
    start_y: i32,
    anchor_x: i32,
    anchor_y: i32,
    mode: AvatarInteractionMode,
}

struct AvatarOverlay {
    hwnd: HWND,
    message_hwnd: HWND,
    executable: PathBuf,
    project_root: PathBuf,
    asset_root: PathBuf,
    manifest: AvatarManifest,
    position: AvatarPosition,
    position_saved: bool,
    rendered_width: u32,
    rendered_height: u32,
    hit_alpha: Vec<u8>,
    drag: Option<AvatarDrag>,
    state: String,
    status_text: Option<String>,
    activity_status: Option<String>,
    status_is_dialogue: bool,
    pending_presentation_states: VecDeque<String>,
    presentation_generation: u64,
    presentation_hold_active: bool,
    presentation_return_state: Option<String>,
    final_hold_generation: u64,
    final_hold_active: bool,
    idle_webm_rx: Option<Receiver<idle_webm::IdleWebmMessage>>,
    idle_webm_stop: Option<Arc<AtomicBool>>,
    idle_webm_pending: Option<Arc<AtomicBool>>,
    idle_webm_generation: u64,
    idle_webm_frame_ticks: u64,
    idle_webm_failed: bool,
    active_webm_asset: Option<PathBuf>,
    test_variant: Option<AvatarTestVariant>,
    terminal_cue_frames: Option<Arc<AtomicUsize>>,
    review_presentation_id: Option<String>,
    enabled: bool,
    logged_missing: HashSet<String>,
}

struct AvatarTestVariant {
    id: String,
    path: PathBuf,
    rendered_frames: Arc<AtomicUsize>,
}

fn scaled_avatar_dimensions(source_width: u32, source_height: u32) -> (u32, u32) {
    if source_height <= AVATAR_MAX_HEIGHT {
        return (source_width, source_height);
    }
    let width =
        ((source_width as u64 * AVATAR_MAX_HEIGHT as u64) / source_height as u64).max(1) as u32;
    (width, AVATAR_MAX_HEIGHT)
}

fn layout_height(avatar_height: u32, bubble_height: u32) -> u32 {
    avatar_height + bubble_height
}

unsafe fn measured_bubble_height(width: u32, status: &str) -> u32 {
    let dc = CreateCompatibleDC(None);
    if dc.is_invalid() { return BUBBLE_MAX_HEIGHT; }
    let font = CreateFontW(-16, 0, 0, 0, FW_NORMAL.0 as i32, 0, 0, 0, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, DEFAULT_QUALITY,
        DEFAULT_PITCH.0 as u32 | FF_DONTCARE.0 as u32, w!("Segoe UI"));
    if font.is_invalid() { let _ = DeleteDC(dc); return BUBBLE_MAX_HEIGHT; }
    let old = SelectObject(dc, font.into());
    let mut rect = RECT { left: 0, top: 0, right: (width as i32 - 2 * BUBBLE_HORIZONTAL_PADDING as i32).max(1), bottom: 0 };
    let mut text: Vec<u16> = status.encode_utf16().collect();
    let _ = DrawTextW(dc, &mut text, &mut rect, DT_CALCRECT | DT_WORDBREAK | DT_NOPREFIX);
    let _ = SelectObject(dc, old);
    let _ = DeleteObject(font.into());
    let _ = DeleteDC(dc);
    (rect.bottom.max(0) as u32 + 12).max(BUBBLE_MAX_HEIGHT)
}

const ALPHA_HIT_THRESHOLD: u8 = 24;

fn avatar_drag_threshold() -> (u32, u32) {
    unsafe {
        let x = GetSystemMetrics(windows::Win32::UI::WindowsAndMessaging::SM_CXDRAG);
        let y = GetSystemMetrics(windows::Win32::UI::WindowsAndMessaging::SM_CYDRAG);
        (
            if x > 0 {
                x as u32
            } else {
                AVATAR_DRAG_THRESHOLD_FALLBACK
            },
            if y > 0 {
                y as u32
            } else {
                AVATAR_DRAG_THRESHOLD_FALLBACK
            },
        )
    }
}

fn drag_threshold_crossed(
    start_x: i32,
    start_y: i32,
    current_x: i32,
    current_y: i32,
    threshold_x: u32,
    threshold_y: u32,
) -> bool {
    current_x.abs_diff(start_x) >= threshold_x || current_y.abs_diff(start_y) >= threshold_y
}

fn premultiply_channel(value: u8, alpha: u8) -> u8 {
    ((value as u16 * alpha as u16 + 127) / 255) as u8
}

fn premultiply_rgba(image: &mut image::RgbaImage) {
    for pixel in image.pixels_mut() {
        let alpha = pixel[3];
        pixel[0] = premultiply_channel(pixel[0], alpha);
        pixel[1] = premultiply_channel(pixel[1], alpha);
        pixel[2] = premultiply_channel(pixel[2], alpha);
    }
}

fn clamp_premultiplied_rgba(image: &mut image::RgbaImage) {
    for pixel in image.pixels_mut() {
        let alpha = pixel[3];
        pixel[0] = pixel[0].min(alpha);
        pixel[1] = pixel[1].min(alpha);
        pixel[2] = pixel[2].min(alpha);
    }
}

fn configured_manifest(mut manifest: AvatarManifest, state_assets: &HashMap<String, String>) -> AvatarManifest {
    for (state, filename) in state_assets {
        if canonical_state(state) {
            let relative = Path::new(filename);
            if !relative.is_absolute()
                && !relative.components().any(|component| {
                    matches!(component, std::path::Component::ParentDir)
                })
                && relative.extension().is_some_and(|extension| extension.eq_ignore_ascii_case("png"))
            {
                manifest.states.insert(state.clone(), filename.clone());
            }
        }
    }
    manifest
}

fn rounded_bubble_pixel_inside(x: u32, y: u32, width: u32, height: u32) -> bool {
    if width == 0 || height == 0 {
        return false;
    }
    let radius = BUBBLE_CORNER_RADIUS.min(width / 2).min(height / 2);
    if radius == 0 || width <= radius * 2 || height <= radius * 2 {
        return true;
    }

    let x = x as i32;
    let y = y as i32;
    let radius = radius as i32;
    let right = width as i32 - 1;
    let bottom = height as i32 - 1;
    let center_x = if x < radius {
        radius
    } else if x > right - radius {
        right - radius
    } else {
        x
    };
    let center_y = if y < radius {
        radius
    } else if y > bottom - radius {
        bottom - radius
    } else {
        y
    };
    let dx = x - center_x;
    let dy = y - center_y;
    dx * dx + dy * dy <= radius * radius
}

impl AvatarOverlay {
    unsafe fn new(
        instance: HINSTANCE,
        message_hwnd: HWND,
        executable: PathBuf,
        project_root: PathBuf,
    ) -> windows::core::Result<Self> {
        let hwnd = CreateWindowExW(
            WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE,
            w!("AriadneAvatarWindow"),
            w!("Ariadne Avatar"),
            WS_POPUP,
            0,
            0,
            1,
            1,
            None,
            None,
            Some(instance),
            None,
        )?;
        let config_started = Instant::now();
        startup_trace::mark("config_load_start", "started", serde_json::json!({"scope": "host avatar configuration"}));
        let settings = load_avatar_settings(&executable, &project_root);
        startup_trace::mark("config_load_end", "ready", serde_json::json!({"duration_ms": config_started.elapsed().as_secs_f64() * 1000.0}));
        let (position, position_saved) = load_position();
        Ok(Self {
            hwnd,
            message_hwnd,
            executable,
            project_root,
            asset_root: settings.asset_root.clone(),
            manifest: configured_manifest(load_manifest(&settings.asset_root), &settings.state_assets),
            position,
            position_saved,
            rendered_width: 1,
            rendered_height: 1,
            hit_alpha: vec![0],
            drag: None,
            state: "idle".into(),
            status_text: None,
            activity_status: None,
            status_is_dialogue: false,
            pending_presentation_states: VecDeque::new(),
            presentation_generation: 0,
            presentation_hold_active: false,
            presentation_return_state: None,
            final_hold_generation: 0,
            final_hold_active: false,
            idle_webm_rx: None,
            idle_webm_stop: None,
            idle_webm_pending: None,
            idle_webm_generation: 0,
            idle_webm_frame_ticks: 0,
            idle_webm_failed: false,
            active_webm_asset: None,
            test_variant: None,
            terminal_cue_frames: None,
            review_presentation_id: None,
            enabled: settings.enabled,
            logged_missing: HashSet::new(),
        })
    }

    fn show(&mut self) {
        if !self.enabled {
            return;
        }
        log_line(format!(
            "avatar show requested: state={}, webm_active={}, webm_failed={}",
            self.state,
            self.idle_webm_rx.is_some(),
            self.idle_webm_failed
        ));
        self.render_current_state();
        unsafe {
            let _ = ShowWindow(self.hwnd, SW_SHOWNOACTIVATE);
        }
    }
    fn hide(&mut self) {
        self.stop_idle_webm("hide");
        self.cancel_presentation("hide");
        self.cancel_final_hold("hide");
        unsafe {
            let _ = ShowWindow(self.hwnd, SW_HIDE);
        }
    }

    fn set_position(&mut self, x: i32, y: i32) {
        self.apply_position(x, y, true);
    }

    fn apply_position(&mut self, x: i32, y: i32, persist: bool) {
        let ground_y = y + self.rendered_height as i32 - (AVATAR_VIEW_HEIGHT as i32 - AVATAR_GROUND_Y);
        let ground_x = x + AVATAR_VIEW_WIDTH as i32 / 2;
        let (left, top) = clamp_position_to_work_area(ground_x - 90, ground_y - AVATAR_GROUND_Y, 180, AVATAR_GROUND_Y as u32);
        self.position = AvatarPosition {
            x: left + 90,
            y: top + AVATAR_GROUND_Y,
            anchor_version: 1,
        };
        let (x, y) = avatar_window_origin(&self.position, self.rendered_height.saturating_sub(AVATAR_VIEW_HEIGHT));
        self.position_saved = true;
        if persist {
            save_position(&self.position);
        }
        unsafe {
            let _ = SetWindowPos(
                self.hwnd,
                Some(windows::Win32::UI::WindowsAndMessaging::HWND_TOPMOST),
                x,
                y,
                0,
                0,
                SWP_NOACTIVATE | SWP_NOSIZE,
            );
        }
    }

    fn begin_drag(&mut self) {
        let mut point = POINT::default();
        unsafe {
            if GetCursorPos(&mut point).is_ok() {
                self.drag = Some(AvatarDrag {
                    start_x: point.x,
                    start_y: point.y,
                    anchor_x: point.x - avatar_window_origin(&self.position, self.rendered_height.saturating_sub(AVATAR_VIEW_HEIGHT)).0,
                    anchor_y: point.y - avatar_window_origin(&self.position, self.rendered_height.saturating_sub(AVATAR_VIEW_HEIGHT)).1,
                    mode: AvatarInteractionMode::PotentialClick,
                });
                let _ = SetCapture(self.hwnd);
                log_line(format!(
                    "avatar interaction started: mode=potential-click, position=({}, {}), cursor=({}, {})",
                    self.position.x, self.position.y, point.x, point.y
                ));
            }
        }
    }

    fn continue_drag(&mut self) {
        let mut point = POINT::default();
        unsafe {
            if GetCursorPos(&mut point).is_ok() {
                let (mode, anchor_x, anchor_y) = {
                    let Some(drag) = self.drag.as_mut() else {
                        return;
                    };
                    if matches!(drag.mode, AvatarInteractionMode::PotentialClick) {
                        let (threshold_x, threshold_y) = avatar_drag_threshold();
                        if drag_threshold_crossed(
                            drag.start_x,
                            drag.start_y,
                            point.x,
                            point.y,
                            threshold_x,
                            threshold_y,
                        ) {
                            drag.mode = AvatarInteractionMode::Dragging;
                            log_line(format!(
                                "avatar drag started: cursor=({}, {}), threshold=({}, {})",
                                point.x, point.y, threshold_x, threshold_y
                            ));
                        }
                    }
                    (drag.mode, drag.anchor_x, drag.anchor_y)
                };
                if matches!(mode, AvatarInteractionMode::Dragging) {
                    self.apply_position(point.x - anchor_x, point.y - anchor_y, false);
                }
            }
        }
    }

    fn end_drag(&mut self) {
        if let Some(drag) = self.drag.take() {
            unsafe {
                let _ = ReleaseCapture();
            }
            match drag.mode {
                AvatarInteractionMode::Dragging => {
                    save_position(&self.position);
                    log_line(format!(
                        "avatar drag ended: position=({}, {})",
                        self.position.x, self.position.y
                    ));
                }
                AvatarInteractionMode::PotentialClick => {
                    // Shell/HTTP startup can briefly block. Keep it off the
                    // host UI thread so idle WebM frame messages continue to
                    // be serviced while the dashboard opens.
                    thread::spawn(|| open_dashboard("avatar click"));
                }
            }
        }
    }

    fn hit_test(&self, screen_x: i32, screen_y: i32) -> bool {
        let mut rect = RECT::default();
        unsafe {
            if GetWindowRect(self.hwnd, &mut rect).is_err() {
                return false;
            }
        }
        let x = screen_x - rect.left;
        let y = screen_y - rect.top;
        if x < 0 || y < 0 || x >= self.rendered_width as i32 || y >= self.rendered_height as i32 {
            return false;
        }
        self.hit_alpha
            .get((y as u32 * self.rendered_width + x as u32) as usize)
            .copied()
            .unwrap_or_default()
            >= ALPHA_HIT_THRESHOLD
    }

    unsafe fn install_window_userdata(&mut self) {
        let previous = SetWindowLongPtrW(
            self.hwnd,
            GWLP_USERDATA,
            self as *mut AvatarOverlay as isize,
        );
        if previous != 0 {
            log_line(format!("avatar window userdata replaced: hwnd={}, previous={previous}", self.hwnd.0 as usize));
        }
    }

    fn cancel_final_hold(&mut self, reason: &str) {
        if !self.final_hold_active {
            return;
        }
        self.final_hold_active = false;
        self.final_hold_generation = self.final_hold_generation.wrapping_add(1);
        log_line(format!(
            "avatar final hold cancelled: reason={}, generation={}",
            reason, self.final_hold_generation
        ));
    }

    fn cancel_presentation(&mut self, reason: &str) {
        if !self.presentation_hold_active && self.pending_presentation_states.is_empty() {
            return;
        }
        self.presentation_hold_active = false;
        self.presentation_generation = self.presentation_generation.wrapping_add(1);
        self.pending_presentation_states.clear();
        self.presentation_return_state = None;
        log_line(format!(
            "avatar presentation pacing cancelled: reason={}, generation={}",
            reason, self.presentation_generation
        ));
    }

    fn queue_presentation_state(&mut self, state: &str) {
        if self
            .pending_presentation_states
            .iter()
            .any(|pending| pending == state)
        {
            return;
        }
        if self.pending_presentation_states.len() >= MAX_PENDING_PRESENTATION_STATES {
            let dropped = self.pending_presentation_states.pop_front();
            log_line(format!(
                "avatar presentation state coalesced: dropped_stale={:?}, incoming={}",
                dropped, state
            ));
        }
        self.pending_presentation_states
            .push_back(state.to_string());
        log_line(format!(
            "avatar presentation state queued: state={}, pending={}",
            state,
            self.pending_presentation_states.len()
        ));
    }

    fn start_presentation_dwell(
        &mut self,
        state: &str,
        message_hwnd: HWND,
        return_state: Option<String>,
    ) {
        let timing = presentation_timing(state);
        let milliseconds = match timing {
            PresentationTiming::Priority => {
                self.presentation_hold_active = false;
                self.presentation_return_state = None;
                return;
            }
            PresentationTiming::MinimumDwell(milliseconds)
            | PresentationTiming::BoundedCue(milliseconds) => milliseconds,
        };
        self.presentation_return_state = return_state;
        self.presentation_generation = self.presentation_generation.wrapping_add(1);
        let generation = self.presentation_generation;
        self.presentation_hold_active = true;
        log_line(format!(
            "avatar presentation pacing started: state={}, mode={:?}, dwell_ms={}, generation={}",
            state, timing, milliseconds, generation
        ));
        let message_hwnd_value = message_hwnd.0 as isize;
        thread::spawn(move || {
            thread::sleep(Duration::from_millis(milliseconds));
            unsafe {
                if PostMessageW(
                    Some(HWND(message_hwnd_value as *mut c_void)),
                    PRESENTATION_ADVANCE_MESSAGE,
                    WPARAM(generation as usize),
                    LPARAM(0),
                )
                .is_err()
                {
                    log_line(format!(
                        "avatar presentation advance post failed: generation={}",
                        generation
                    ));
                }
            }
        });
    }

    fn request_state(&mut self, state: &str, status: Option<&str>, message_hwnd: HWND) {
        if !canonical_state(state) {
            log_line(format!("ignored unknown avatar state: {}", state));
            return;
        }

        let status = status.map(str::trim).filter(|value| !value.is_empty()).map(str::to_string);
        let status_changed = self.activity_status != status;
        self.activity_status = status;
        if status_changed {
            self.status_text = self.activity_status.clone().or_else(|| state_status(&self.state).map(str::to_string));
            self.status_is_dialogue = false;
            self.render_current_state();
        }
        // Terminal feedback is a one-shot presentation even when the user has
        // configured an animation. Otherwise the ordinary animation loop never
        // returns to idle (including after navigating away from the workspace).
        if matches!(state, "success" | "warning" | "error") {
            if self.state == state && (self.terminal_cue_frames.is_some() || self.presentation_hold_active) {
                return;
            }
            self.cancel_presentation("terminal-state");
            self.stop_idle_webm("terminal-cue-start");
            self.terminal_cue_frames = Some(Arc::new(AtomicUsize::new(0)));
            self.apply_state(state);
            if self.idle_webm_rx.is_none() {
                self.terminal_cue_frames = None;
                self.start_presentation_dwell(state, message_hwnd, Some("idle".into()));
            }
            return;
        }

        if self.state == state {
            if state == "idle" && self.status_text.is_some() {
                self.status_text = None;
                self.status_is_dialogue = false;
                self.render_current_state();
            }
            return;
        }

        // Animated states remain active until a new state is requested.
        // Presentation cues must not cut a clip short or replay an older state.
        if self.manifest.animations.contains_key(state) || self.manifest.animation_variants.contains_key(state) {
            self.cancel_presentation("animated-state");
            self.apply_state(state);
            return;
        }

        // Terminal states, speaking, and idle are presentation-priority events.
        // They clear stale transient work instead of waiting behind it.
        if presentation_timing(state) == PresentationTiming::Priority {
            self.cancel_presentation("priority-state");
            self.apply_state(state);
            return;
        }
        if self.presentation_hold_active {
            self.queue_presentation_state(state);
            return;
        }
        let return_state = match presentation_timing(state) {
            PresentationTiming::BoundedCue(_) => Some(self.state.clone()),
            _ => None,
        };
        self.apply_state(state);
        self.start_presentation_dwell(state, message_hwnd, return_state);
    }

    fn presentation_advance(&mut self, generation: u64, message_hwnd: HWND) {
        if !self.presentation_hold_active || generation != self.presentation_generation {
            log_line(format!(
                "avatar presentation advance ignored: message_generation={}, active_generation={}, active={}",
                generation, self.presentation_generation, self.presentation_hold_active
            ));
            return;
        }
        self.presentation_hold_active = false;
        let Some(next_state) = self.pending_presentation_states.pop_front() else {
            let return_state = self.presentation_return_state.take();
            if let Some(return_state) = return_state {
                if return_state != self.state && canonical_state(&return_state) {
                    log_line(format!(
                        "avatar bounded cue ended: state={}, returning_to={}",
                        self.state, return_state
                    ));
                    if return_state == "idle" {
                        self.terminal_cue_frames = None;
                        self.activity_status = None;
                    }
                    self.apply_state(&return_state);
                    self.start_presentation_dwell(&return_state, message_hwnd, None);
                    return;
                }
            }
            log_line(format!(
                "avatar presentation pacing ended: generation={}",
                generation
            ));
            return;
        };
        log_line(format!(
            "avatar presentation state advanced: state={}, remaining={}",
            next_state,
            self.pending_presentation_states.len()
        ));
        let return_state = match presentation_timing(&next_state) {
            PresentationTiming::BoundedCue(_) => Some(self.state.clone()),
            _ => None,
        };
        self.apply_state(&next_state);
        self.start_presentation_dwell(&next_state, message_hwnd, return_state);
    }

    fn stop_idle_webm(&mut self, reason: &str) {
        if let Some(stop) = self.idle_webm_stop.take() {
            stop.store(true, Ordering::Release);
            self.idle_webm_rx = None;
            self.idle_webm_pending = None;
            self.active_webm_asset = None;
            log_line(format!(
                "avatar idle WebM stopped: reason={}, generation={}, frame_ticks={}",
                reason, self.idle_webm_generation, self.idle_webm_frame_ticks
            ));
        }
    }

    fn state_webm_path(&self) -> Option<PathBuf> {
        self.state_webm_paths().into_iter().next()
    }

    fn state_webm_paths(&self) -> Vec<PathBuf> {
        if let Some(test) = &self.test_variant {
            return vec![test.path.clone()];
        }
        let names: Vec<&str> = match self.manifest.animation_variants.get(&self.state) {
            Some(slots) => slots.iter().take(3).filter_map(|name| name.as_deref()).collect(),
            None => self.manifest.animations.get(&self.state).map(|s| s.as_str()).into_iter().collect(),
        };
        let mut paths = Vec::new();
        for path in names.into_iter().filter(|name| name.to_ascii_lowercase().ends_with(".webm"))
            .filter_map(|name| self.safe_asset_path(name)) {
            if path.is_file() && !paths.contains(&path) {
                paths.push(path);
            }
        }
        paths
    }

    fn begin_test_variant(&mut self, state: &str, index: usize, id: &str) {
        if !canonical_state(state) || !valid_avatar_test_id(id) { return; }
        if self.test_variant.is_some() { self.finish_test_variant("cancelled"); }
        let name = match self.manifest.animation_variants.get(state) {
            Some(slots) => slots.get(index).and_then(|slot| slot.as_deref()),
            None if index == 0 => self.manifest.animations.get(state).map(String::as_str),
            _ => None,
        };
        let path = name.filter(|name| name.to_ascii_lowercase().ends_with(".webm"))
            .and_then(|name| self.safe_asset_path(name)).filter(|path| path.is_file());
        let Some(path) = path.filter(|_| self.enabled) else {
            report_avatar_test(id.to_string(), "failed");
            return;
        };
        self.cancel_presentation("avatar-test");
        self.cancel_final_hold("avatar-test");
        self.stop_idle_webm("avatar-test");
        self.idle_webm_failed = false;
        self.test_variant = Some(AvatarTestVariant {
            id: id.to_string(), path, rendered_frames: Arc::new(AtomicUsize::new(0)),
        });
        self.activity_status = None;
        self.apply_state(state);
    }

    fn finish_test_variant(&mut self, result: &str) {
        if let Some(test) = self.test_variant.take() {
            self.stop_idle_webm("avatar-test-finished");
            report_avatar_test(test.id, result);
        }
    }

    fn playback_status(&self, mode: &str, reason: Option<&str>) {
        log_line(format!("avatar playback status: {}", serde_json::json!({
            "state": self.state, "mode": mode, "reason": reason,
            "asset": self.active_webm_asset.as_ref().and_then(|p| p.file_name()).map(|s| s.to_string_lossy().into_owned())
                .or_else(|| self.manifest.animations.get(&self.state).cloned())
        })));
    }

    fn start_idle_webm(&mut self) -> bool {
        if self.idle_webm_rx.is_some() {
            return true;
        }
        let Some(path) = self.state_webm_path() else { return false; };
        if !path.is_file() {
            self.playback_status("Static", Some("Configured WebM is missing"));
            self.log_missing_once(
                "idle-webm-missing".into(),
                format!("idle WebM is unavailable; using PNG fallback: {}", path.display()),
            );
            return false;
        }
        let playback = match idle_webm::IdleWebmPlayback::open(&path) {
            Ok(playback) => playback,
            Err(error) => {
                self.log_missing_once(
                    "idle-webm-invalid".into(),
                    format!("avatar WebM failed validation: state={}, path={}, reason={error}", self.state, path.display()),
                );
                self.playback_status("Static", Some(&error));
                self.idle_webm_failed = true;
                return false;
            }
        };
        let stop = Arc::new(AtomicBool::new(false));
        let pending = Arc::new(AtomicBool::new(false));
        self.idle_webm_generation = self.idle_webm_generation.wrapping_add(1);
        let generation = self.idle_webm_generation;
        let remaining_paths = self.state_webm_paths().into_iter().skip(1).collect();
        self.idle_webm_rx = Some(playback.spawn(
            self.message_hwnd.0 as isize,
            stop.clone(),
            generation,
            pending.clone(),
            remaining_paths,
            self.test_variant.as_ref().map(|test| test.rendered_frames.clone())
                .or_else(|| self.terminal_cue_frames.clone()),
        ));
        self.idle_webm_stop = Some(stop);
        self.idle_webm_pending = Some(pending);
        self.idle_webm_frame_ticks = 0;
        log_line(format!(
            "avatar WebM decoder started: state={}, path={}, loop=true, alpha=true, generation={}",
            self.state, path.display(), generation
        ));
        true
    }

    fn idle_webm_frame_tick(&mut self, generation: u64) {
        if generation != self.idle_webm_generation {
            log_line(format!(
                "avatar idle WebM stale frame notification ignored: message_generation={}, active_generation={}",
                generation, self.idle_webm_generation
            ));
            return;
        }
        if let Some(pending) = self.idle_webm_pending.as_ref() {
            pending.store(false, Ordering::Release);
        }
        let (latest, receiver_disconnected) = {
            let Some(receiver) = self.idle_webm_rx.as_ref() else {
                return;
            };
            let mut latest = None;
            let mut receiver_disconnected = false;
            loop {
                match receiver.try_recv() {
                    Ok(message) => latest = Some(message),
                    Err(TryRecvError::Empty) => break,
                    Err(TryRecvError::Disconnected) => {
                        receiver_disconnected = true;
                        break;
                    }
                }
            }
            (latest, receiver_disconnected)
        };
        if receiver_disconnected && latest.is_none() {
            self.stop_idle_webm("decoder-thread-ended");
            if !self.idle_webm_failed {
                log_line(format!(
                    "avatar idle WebM recovery: state=idle, restarting playback, generation={}",
                    generation
                ));
                self.render_current_state();
            }
            return;
        }
        let (latest, test_frame) = match latest {
            Some(idle_webm::IdleWebmMessage::TestFrame(image, asset, dimensions, count)) =>
                (Some(idle_webm::IdleWebmMessage::Frame(image, asset, dimensions)), Some(count)),
            other => (other, None),
        };
        match latest {
            Some(idle_webm::IdleWebmMessage::Frame(image, asset, source_dimensions)) => {
                self.idle_webm_frame_ticks = self.idle_webm_frame_ticks.wrapping_add(1);
                if self.idle_webm_frame_ticks % 30 == 0 {
                    log_line(format!(
                        "avatar idle WebM frame progress: generation={}, frame_ticks={}",
                        generation, self.idle_webm_frame_ticks
                    ));
                }
                // Filmora's WebM metadata marks this alpha stream as
                // premultiplied; do not multiply the edge colours twice.
                if let Err(error) = self.render_rgba(image, true, &asset, source_dimensions) {
                    self.log_missing_once(
                        "idle-webm-render".into(),
                        format!("idle WebM frame render failed; using PNG fallback: {error}"),
                    );
                    self.idle_webm_failed = true;
                    self.playback_status("Static", Some(&error));
                    self.stop_idle_webm("frame-render-failed");
                    if self.terminal_cue_frames.take().is_some() {
                        self.request_state("idle", None, self.message_hwnd);
                        return;
                    }
                    self.finish_test_variant("failed");
                    self.render_fallback();
                } else {
                    if self.state == "offline" && HOST_EXIT_REQUESTED.load(Ordering::Acquire) {
                        let _ = EXIT_OFFLINE_FRAME.set(Instant::now());
                    }
                    if let (Some(test), Some(count)) = (&self.test_variant, test_frame) {
                        test.rendered_frames.store(count, Ordering::Release);
                    }
                    if let (Some(frames), Some(count)) = (&self.terminal_cue_frames, test_frame) {
                        frames.store(count, Ordering::Release);
                    }
                    if self.active_webm_asset.as_ref() != Some(&asset) {
                        self.active_webm_asset = Some(asset);
                        self.playback_status("Animated", None);
                    }
                }
            }
            Some(idle_webm::IdleWebmMessage::Completed) => {
                if self.terminal_cue_frames.take().is_some() {
                    self.stop_idle_webm("terminal-cue-complete");
                    self.request_state("idle", None, self.message_hwnd);
                } else {
                    self.finish_test_variant("completed");
                }
            }
            Some(idle_webm::IdleWebmMessage::TestFrame(..)) => unreachable!(),
            Some(idle_webm::IdleWebmMessage::Failed(error)) => {
                self.playback_status("Static", Some(&error));
                self.log_missing_once(
                    "idle-webm-decode".into(),
                    format!("idle WebM playback failed; using PNG fallback: {error}"),
                );
                self.idle_webm_failed = true;
                self.stop_idle_webm("decode-failed");
                if self.terminal_cue_frames.take().is_some() {
                    self.request_state("idle", None, self.message_hwnd);
                    return;
                }
                self.finish_test_variant("failed");
                self.render_fallback();
            }
            None => {}
        }
    }

    fn begin_final_hold(&mut self, message_hwnd: HWND) {
        if self.final_hold_active {
            log_line("avatar final hold already active; duplicate speaking/say event ignored");
            return;
        }
        self.cancel_final_hold("replaced");
        self.final_hold_generation = self.final_hold_generation.wrapping_add(1);
        let generation = self.final_hold_generation;
        self.final_hold_active = true;
        log_line(format!(
            "avatar final hold started: state=speaking, seconds={}, generation={}",
            FINAL_STATE_HOLD_SECONDS, generation
        ));
        let message_hwnd_value = message_hwnd.0 as isize;
        thread::spawn(move || {
            thread::sleep(Duration::from_secs(FINAL_STATE_HOLD_SECONDS));
            unsafe {
                if PostMessageW(
                    Some(HWND(message_hwnd_value as *mut c_void)),
                    FINAL_IDLE_MESSAGE,
                    WPARAM(generation as usize),
                    LPARAM(0),
                )
                .is_err()
                {
                    log_line(format!(
                        "avatar final hold completion post failed: generation={}",
                        generation
                    ));
                }
            }
        });
    }

    fn final_hold_expired(&mut self, generation: u64) {
        if !self.final_hold_active || generation != self.final_hold_generation {
            log_line(format!(
                "avatar final hold completion ignored: generation={}, active_generation={}, active={}",
                generation, self.final_hold_generation, self.final_hold_active
            ));
            return;
        }
        self.final_hold_active = false;
        log_line(format!(
            "avatar final hold expired: seconds={}, generation={}; returning to idle",
            FINAL_STATE_HOLD_SECONDS, generation
        ));
        self.set_state("idle");
    }

    fn set_status(&mut self, text: Option<String>) {
        // A dialogue event may arrive after the speaking state. It supplies
        // the bubble text but must not cancel the response's idle timer.
        // Clearing status remains an explicit cancellation path.
        if text.is_none() || self.state != "speaking" {
            self.cancel_final_hold("say-event");
        }
        self.status_text = text.and_then(|value| {
            let normalized = value
                .chars()
                .map(|character| {
                    if character == '\r' || character == '\n' {
                        ' '
                    } else {
                        character
                    }
                })
                .collect::<String>()
                .trim()
                .chars()
                .take(500)
                .collect::<String>();
            (!normalized.is_empty()).then_some(normalized)
        });
        self.status_is_dialogue = self.status_text.is_some();
        log_line(format!(
            "avatar bubble requested: source=say, state={}, chars={}",
            self.state,
            self.status_text.as_ref().map(|value| value.chars().count()).unwrap_or(0)
        ));
        if self.enabled {
            self.render_current_state();
        } else {
            log_line(format!(
                "avatar bubble hidden: source=say, state={}, reason=avatar-disabled",
                self.state
            ));
        }
    }

    fn render_current_state(&mut self) {
        // UpdateLayeredWindow retains the last successfully presented frame.
        // Leave it visible until the new worker delivers a decoded WebM frame.
        if !self.idle_webm_failed && self.start_idle_webm() {
            return;
        }
        if self.test_variant.is_some() { self.finish_test_variant("failed"); }
        if !self.idle_webm_failed && self.state_webm_path().is_none() {
            self.playback_status("Static", Some("No animation configured"));
        }
        self.render_fallback();
    }

    fn render_fallback(&mut self) {
        let state = self.state.clone();
        if state == "offline" && HOST_EXIT_REQUESTED.load(Ordering::Acquire) {
            EXIT_OFFLINE_UNAVAILABLE.store(true, Ordering::Release);
        }
        if self.render_state_asset(&state) {
            return;
        }
        if state != "idle" && self.render_state_asset("idle") {
            self.log_missing_once(
                format!("fallback:{state}"),
                format!("avatar state {} fell back to idle", state),
            );
            return;
        }
        self.hide();
        log_line(format!(
            "avatar bubble hidden: state={}, reason=no-renderable-asset",
            state
        ));
    }

    fn reload_from_configuration(&mut self) {
        let settings = load_avatar_settings(&self.executable, &self.project_root);
        self.enabled = settings.enabled;
        self.asset_root = settings.asset_root;
        self.manifest = configured_manifest(load_manifest(&self.asset_root), &settings.state_assets);
        self.logged_missing.clear();
        self.idle_webm_failed = false;
        self.stop_idle_webm("configuration-reload");
        if !self.enabled {
            self.hide();
            log_line("avatar overlay disabled by configuration");
            return;
        }
        let state = self.state.clone();
        self.set_state(&state);
        log_line(format!(
            "avatar configuration reloaded: enabled={}, asset_root={}",
            self.enabled,
            self.asset_root.display()
        ));
    }

    fn log_missing_once(&mut self, key: String, message: String) {
        if self.logged_missing.insert(key) {
            log_line(message);
        }
    }

    fn safe_asset_path(&self, filename: &str) -> Option<PathBuf> {
        let relative = Path::new(filename);
        if relative.is_absolute()
            || relative
                .components()
                .any(|component| matches!(component, std::path::Component::ParentDir))
        {
            return None;
        }
        Some(self.asset_root.join(relative))
    }

    fn render_state_asset(&mut self, state: &str) -> bool {
        let Some(filename) = self.manifest.states.get(state).cloned() else {
            self.log_missing_once(
                format!("manifest:{state}"),
                format!("avatar state is absent from manifest: {state}"),
            );
            return false;
        };
        let Some(path) = self.safe_asset_path(&filename) else {
            self.log_missing_once(
                format!("unsafe:{state}"),
                format!("avatar asset path rejected for {state}: {filename}"),
            );
            return false;
        };
        if !path.is_file() {
            self.log_missing_once(
                format!("missing:{state}"),
                format!("missing avatar asset for {}: {}", state, path.display()),
            );
            return false;
        }
        match self.render_png(&path) {
            Ok(()) => true,
            Err(error) => {
                self.log_missing_once(
                    format!("invalid:{state}"),
                    format!("avatar asset failed for {}: {}", state, error),
                );
                false
            }
        }
    }

    fn set_state(&mut self, state: &str) {
        self.cancel_presentation("direct-state");
        self.activity_status = None;
        self.apply_state(state);
    }

    fn apply_state(&mut self, state: &str) {
        if !canonical_state(state) {
            log_line(format!("ignored unknown avatar state: {}", state));
            return;
        }
        let repeated_speaking = state == "speaking" && self.state == "speaking";
        if !repeated_speaking {
            self.cancel_final_hold("state-event");
        }
        if state != self.state {
            self.stop_idle_webm("state-change");
            self.idle_webm_failed = false;
        }
        let dialogue = if state == "speaking" && self.status_is_dialogue {
            self.status_text.clone()
        } else {
            None
        };
        let has_dialogue = dialogue.is_some();
        self.state = state.to_string();
        self.status_text = self.activity_status.clone().or(dialogue).or_else(|| state_status(state).map(str::to_string));
        self.status_is_dialogue = self.activity_status.is_none() && state == "speaking" && has_dialogue;
        log_line(format!(
            "avatar bubble requested: source=state, state={}, chars={}",
            state,
            self.status_text.as_ref().map(|value| value.chars().count()).unwrap_or(0)
        ));
        if !self.enabled {
            self.hide();
            log_line(format!(
                "avatar bubble hidden: state={}, reason=avatar-disabled",
                state
            ));
            return;
        }
        self.render_current_state();
    }

    fn render_png(&mut self, path: &Path) -> Result<(), String> {
        let image = image::open(path)
            .map_err(|error| error.to_string())?
            .to_rgba8();
        let dimensions = image.dimensions();
        self.render_rgba(image, false, path, dimensions)
    }

    fn render_rgba(&mut self, mut image: image::RgbaImage, already_premultiplied: bool, path: &Path, source_dimensions: (u32, u32)) -> Result<(), String> {
        let (source_width, source_height) = image.dimensions();
        if source_width == 0
            || source_height == 0
            || source_width > MAX_SOURCE_DIMENSION
            || source_height > MAX_SOURCE_DIMENSION
        {
            return Err("unsupported image dimensions".into());
        }
        // UpdateLayeredWindow with AC_SRC_ALPHA consumes premultiplied BGRA.
        // Premultiply before resizing so transparent RGB cannot bleed into
        // crisp edges or isolated transparent regions during filtering.
        if !already_premultiplied {
            premultiply_rgba(&mut image);
        }
        let filename = path.file_name().and_then(|name| name.to_str()).unwrap_or("");
        let geometry = self.manifest.geometry.get(filename).copied().unwrap_or(AvatarGeometry {
            reference_height: if path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("webm")) { 1344.0 } else { 1536.0 },
            ground_x: 0.5, ground_y: 1.0, scale: 1.0,
        });
        if !geometry.reference_height.is_finite() || geometry.reference_height <= 0.0
            || !geometry.scale.is_finite() || geometry.scale <= 0.0
            || !geometry.ground_x.is_finite() || !geometry.ground_y.is_finite()
            || !(0.0..=1.0).contains(&geometry.ground_x) || !(0.0..=1.0).contains(&geometry.ground_y) {
            return Err(format!("invalid avatar geometry for {filename}"));
        }
        let placement = avatar_placement(source_dimensions.0, source_dimensions.1, geometry);
        if placement.width > 2048 || placement.height > 2048 {
            return Err("avatar geometry exceeds render limit".into());
        }
        let width = AVATAR_VIEW_WIDTH;
        let height = AVATAR_VIEW_HEIGHT;
        let mut image =
            image::imageops::resize(&image, placement.width, placement.height, image::imageops::FilterType::Lanczos3);
        // Lanczos can overshoot at a hard alpha boundary. Keep the DIB in a
        // valid premultiplied representation, including fully transparent
        // pixels, before handing it to UpdateLayeredWindow.
        clamp_premultiplied_rgba(&mut image);
        if !already_premultiplied {
            log_line("avatar alpha pipeline: premultiplied-before-resize, clamped-after-resize");
        }
        let bubble_height = self.status_text.as_deref().map(|s| unsafe { measured_bubble_height(AVATAR_BUBBLE_WIDTH, s) }).unwrap_or(0);
        let total_height = layout_height(height, bubble_height);
        self.rendered_width = width;
        self.rendered_height = total_height;
        if !already_premultiplied {
            log_line(format!(
                "avatar layout: source={}x{}, rendered={}x{}, bubble={}px, total={}px, corner_radius={}px",
                source_width,
                source_height,
                width,
                height,
                bubble_height,
                total_height,
                BUBBLE_CORNER_RADIUS
            ));
        }
        let mut bgra = vec![0u8; (width * total_height * 4) as usize];
        self.hit_alpha = vec![0u8; (width * total_height) as usize];
        if bubble_height > 0 {
            let bubble_left = (width - AVATAR_BUBBLE_WIDTH) / 2;
            for y in 0..bubble_height {
                for local_x in 0..AVATAR_BUBBLE_WIDTH {
                    if !rounded_bubble_pixel_inside(local_x, y, AVATAR_BUBBLE_WIDTH, bubble_height) {
                        continue;
                    }
                    let x = local_x + bubble_left;
                    let offset = ((y * width + x) * 4) as usize;
                    bgra[offset..offset + 4].copy_from_slice(&[
                        premultiply_channel(BUBBLE_BACKGROUND_BGRA[0], BUBBLE_BACKGROUND_BGRA[3]),
                        premultiply_channel(BUBBLE_BACKGROUND_BGRA[1], BUBBLE_BACKGROUND_BGRA[3]),
                        premultiply_channel(BUBBLE_BACKGROUND_BGRA[2], BUBBLE_BACKGROUND_BGRA[3]),
                        BUBBLE_BACKGROUND_BGRA[3],
                    ]);
                    self.hit_alpha[(y * width + x) as usize] = BUBBLE_BACKGROUND_BGRA[3];
                }
            }
        }
        for (index, pixel) in image.pixels().enumerate() {
            let x = (index as u32 % placement.width) as i32 + placement.left;
            let body_y = (index as u32 / placement.width) as i32 + placement.top;
            if x < 0 || x >= width as i32 || body_y < 0 || body_y >= height as i32 { continue; }
            let x = x as u32;
            let y = body_y as u32 + bubble_height;
            let offset = ((y * width + x) * 4) as usize;
            bgra[offset..offset + 4].copy_from_slice(&[pixel[2], pixel[1], pixel[0], pixel[3]]);
            self.hit_alpha[(y * width + x) as usize] = pixel[3];
        }
        unsafe {
            let mut info = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: width as i32,
                    biHeight: -(total_height as i32),
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bits: *mut c_void = null_mut();
            let bitmap = CreateDIBSection(None, &mut info, DIB_RGB_COLORS, &mut bits, None, 0)
                .map_err(|_| "CreateDIBSection failed".to_string())?;
            if bits.is_null() {
                return Err("CreateDIBSection returned no pixels".into());
            }
            std::ptr::copy_nonoverlapping(bgra.as_ptr(), bits as *mut u8, bgra.len());
            let dc = CreateCompatibleDC(None);
            if dc.is_invalid() {
                let _ = DeleteObject(bitmap.into());
                return Err("CreateCompatibleDC failed".into());
            }
            let old = SelectObject(dc, bitmap.into());
            if let Some(status) = self.status_text.as_deref() {
                let font = CreateFontW(
                    -16,
                    0,
                    0,
                    0,
                    FW_NORMAL.0 as i32,
                    0,
                    0,
                    0,
                    DEFAULT_CHARSET,
                    OUT_DEFAULT_PRECIS,
                    CLIP_DEFAULT_PRECIS,
                    DEFAULT_QUALITY,
                    DEFAULT_PITCH.0 as u32 | FF_DONTCARE.0 as u32,
                    w!("Segoe UI"),
                );
                if !font.is_invalid() {
                    let old_font = SelectObject(dc, font.into());
                    let margin = ((width - AVATAR_BUBBLE_WIDTH) / 2 + BUBBLE_HORIZONTAL_PADDING) as i32;
                    let mut text_rect = RECT {
                        left: margin,
                        top: 6,
                        right: (width as i32 - margin).max(margin + 1),
                        bottom: bubble_height as i32 - 6,
                    };
                    let mut text: Vec<u16> = status.encode_utf16().collect();
                    let _ = SetBkMode(dc, TRANSPARENT);
                    let _ = SetTextColor(dc, windows::Win32::Foundation::COLORREF(0x00F4F4EE));
                    let _ = DrawTextW(
                        dc,
                        &mut text,
                        &mut text_rect,
                        DT_CENTER | DT_WORDBREAK | DT_NOPREFIX,
                    );
                    let _ = SelectObject(dc, old_font);
                    let _ = DeleteObject(font.into());
                }
            }
            let source = POINT { x: 0, y: 0 };
            if !self.position_saved {
                self.position = AvatarPosition {
                    x: GetSystemMetrics(windows::Win32::UI::WindowsAndMessaging::SM_CXSCREEN) - 116,
                    y: GetSystemMetrics(windows::Win32::UI::WindowsAndMessaging::SM_CYSCREEN) - 64,
                    anchor_version: 1,
                };
                self.position_saved = true;
                save_position(&self.position);
            }
            let (window_x, window_y) = avatar_window_origin(&self.position, bubble_height);
            let mut destination = POINT {
                x: window_x,
                y: window_y,
            };
            let size = windows::Win32::Foundation::SIZE {
                cx: width as i32,
                cy: total_height as i32,
            };
            let blend = BLENDFUNCTION {
                BlendOp: 0,
                BlendFlags: 0,
                SourceConstantAlpha: 255,
                AlphaFormat: AC_SRC_ALPHA as u8,
            };
            let ok = UpdateLayeredWindow(
                self.hwnd,
                None,
                Some(&mut destination),
                Some(&size),
                Some(dc),
                Some(&source),
                windows::Win32::Foundation::COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            )
            .is_ok();
            let _ = SelectObject(dc, old);
            let _ = DeleteObject(bitmap.into());
            let _ = DeleteDC(dc);
            if !ok {
                return Err("UpdateLayeredWindow failed".into());
            }
            let _ = ShowWindow(self.hwnd, SW_SHOWNOACTIVATE);
        }
        Ok(())
    }
}

fn position_path() -> PathBuf {
    env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
        .join("Ariadne\\avatar-position.json")
}

fn load_position() -> (AvatarPosition, bool) {
    let Some(mut position) = fs::read_to_string(position_path())
        .ok()
        .and_then(|text| serde_json::from_str::<AvatarPosition>(&text).ok()) else {
        return (AvatarPosition::default(), false);
    };
    if position.anchor_version == 0 {
        // Legacy coordinates were the top-left of the 168x300 idle canvas.
        position.x += 84;
        position.y += 300;
        position.anchor_version = 1;
    }
    (position, true)
}

fn clamp_position_to_work_area(x: i32, y: i32, width: u32, height: u32) -> (i32, i32) {
    unsafe {
        let point = POINT { x, y };
        let monitor = MonitorFromPoint(point, MONITOR_DEFAULTTONEAREST);
        let mut info = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        if !monitor.is_invalid() && GetMonitorInfoW(monitor, &mut info).as_bool() {
            let work = info.rcWork;
            let max_x = (work.right - width as i32).max(work.left);
            let max_y = (work.bottom - height as i32).max(work.top);
            return (x.clamp(work.left, max_x), y.clamp(work.top, max_y));
        }
    }
    (x.max(0), y.max(0))
}

fn save_position(position: &AvatarPosition) {
    let path = position_path();
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(text) = serde_json::to_string(position) {
        let _ = fs::write(path, text);
    }
}

unsafe extern "system" fn avatar_window_proc(
    hwnd: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    let overlay = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut AvatarOverlay;
    match message {
        WM_NCHITTEST if !overlay.is_null() => {
            let screen_x = (lparam.0 as i16) as i32;
            let screen_y = ((lparam.0 >> 16) as i16) as i32;
            if (*overlay).hit_test(screen_x, screen_y) {
                LRESULT(HTCLIENT as isize)
            } else {
                LRESULT(HTTRANSPARENT as isize)
            }
        }
        WM_LBUTTONDOWN if !overlay.is_null() => {
            (*overlay).begin_drag();
            LRESULT(0)
        }
        WM_MOUSEMOVE if !overlay.is_null() && (wparam.0 & MK_LBUTTON.0 as usize) != 0 => {
            (*overlay).continue_drag();
            LRESULT(0)
        }
        WM_LBUTTONUP if !overlay.is_null() => {
            (*overlay).end_drag();
            LRESULT(0)
        }
        WM_CLOSE => {
            let _ = ShowWindow(hwnd, SW_HIDE);
            LRESULT(0)
        }
        WM_MOUSEACTIVATE => LRESULT(MA_NOACTIVATE as isize),
        WM_DESTROY => LRESULT(0),
        _ => DefWindowProcW(hwnd, message, wparam, lparam),
    }
}

unsafe extern "system" fn host_window_proc(
    hwnd: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    let tray_callback_message = TRAY_CALLBACK_MESSAGE.load(Ordering::Acquire);
    if tray_callback_message != 0 && message == tray_callback_message {
        let raw_event = lparam.0 as u32;
        let event = raw_event & 0xffff;
        let callback_icon = raw_event >> 16;
        tray_log_line(format!(
            "tray callback received in host_window_proc: message=0x{:08x}, wparam=0x{:x}, lparam=0x{:08x}, event_low=0x{:04x}, event_high=0x{:04x}",
            message,
            wparam.0,
            raw_event,
            event,
            callback_icon
        ));
        match classify_tray_event(event) {
            TrayAction::Open => {
                tray_log_line(format!(
                    "tray callback decoded: event={}, action=Open, icon_id={}",
                    tray_event_name(event), callback_icon
                ));
                if let Err(error) = PostMessageW(
                    Some(hwnd),
                    TRAY_OPEN_MESSAGE,
                    WPARAM(event as usize),
                    LPARAM(raw_event as isize),
                ) {
                    tray_log_line(format!(
                        "tray internal Open command post failed: event={}, error={}",
                        tray_event_name(event), error
                    ));
                }
            }
            TrayAction::Menu => {
                tray_log_line(format!(
                    "tray callback decoded: event={}, action=ContextMenu, icon_id={}",
                    tray_event_name(event), callback_icon
                ));
                if let Err(error) = PostMessageW(
                    Some(hwnd),
                    TRAY_MENU_MESSAGE,
                    WPARAM(event as usize),
                    LPARAM(raw_event as isize),
                ) {
                    tray_log_line(format!(
                        "tray internal ContextMenu command post failed: event={}, error={}",
                        tray_event_name(event), error
                    ));
                }
            }
            TrayAction::Ignore => tray_log_line(format!(
                "tray callback decoded: event=0x{:04x}, action=Ignore, icon_id={}",
                event, callback_icon
            )),
        }
        return LRESULT(0);
    }
    DefWindowProcW(hwnd, message, wparam, lparam)
}

unsafe fn register_windows(instance: HINSTANCE) -> windows::core::Result<()> {
    let cursor = LoadCursorW(None, IDC_ARROW).unwrap_or_default();
    let class = WNDCLASSW {
        hCursor: cursor,
        hInstance: instance,
        lpszClassName: w!("AriadneHostWindow"),
        lpfnWndProc: Some(host_window_proc),
        style: CS_HREDRAW | CS_VREDRAW,
        ..Default::default()
    };
    let _ = RegisterClassW(&class);
    let avatar_class = WNDCLASSW {
        hCursor: cursor,
        hInstance: instance,
        lpszClassName: w!("AriadneAvatarWindow"),
        lpfnWndProc: Some(avatar_window_proc),
        style: CS_HREDRAW | CS_VREDRAW,
        ..Default::default()
    };
    let _ = RegisterClassW(&avatar_class);
    Ok(())
}

unsafe fn tray_add(hwnd: HWND, instance: HINSTANCE, callback_message: u32) -> NOTIFYICONDATAW {
    let icon = LoadIconW(Some(instance), w!("ARIADNE_ICON"))
        .or_else(|_| LoadIconW(None, IDI_APPLICATION))
        .unwrap_or_default();
    let mut data = NOTIFYICONDATAW {
        cbSize: std::mem::size_of::<NOTIFYICONDATAW>() as u32,
        hWnd: hwnd,
        uID: 1,
        uFlags: NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_GUID,
        uCallbackMessage: callback_message,
        hIcon: icon,
        guidItem: TRAY_GUID,
        ..Default::default()
    };
    let tip: Vec<u16> = "Ariadne — Local AI Control Plane\0"
        .encode_utf16()
        .collect();
    for (target, value) in data.szTip.iter_mut().zip(tip) {
        *target = value;
    }
    data.Anonymous.uVersion = NOTIFYICON_VERSION_4;
    let added = Shell_NotifyIconW(NIM_ADD, &data);
    if added.as_bool() {
        tray_log_line(format!(
            "tray icon registration succeeded: hwnd={}, hwnd_alive={}, uid={}, guid={:?}, callback={}, flags=0x{:x}",
            hwnd.0 as usize, IsWindow(Some(hwnd)).as_bool(), data.uID, TRAY_GUID, callback_message, data.uFlags.0
        ));
    } else {
        tray_log_line(format!(
            "tray icon registration failed: hwnd={}, hwnd_alive={}, uid={}, guid={:?}, callback={}, flags=0x{:x}, error={:?}",
            hwnd.0 as usize,
            IsWindow(Some(hwnd)).as_bool(),
            data.uID,
            TRAY_GUID,
            callback_message,
            data.uFlags.0,
            GetLastError()
        ));
    }
    let versioned = Shell_NotifyIconW(NIM_SETVERSION, &data);
    if versioned.as_bool() {
        tray_log_line(format!(
            "tray icon version set: version={}, hwnd={}",
            NOTIFYICON_VERSION_4, hwnd.0 as usize
        ));
    } else {
        tray_log_line(format!(
            "tray icon version set failed: version={}, hwnd={}, error={:?}",
            NOTIFYICON_VERSION_4,
            hwnd.0 as usize,
            GetLastError()
        ));
    }
    data
}

unsafe fn tray_remove(data: &NOTIFYICONDATAW) {
    let removed = Shell_NotifyIconW(NIM_DELETE, data);
    if removed.as_bool() {
        tray_log_line(format!("tray icon removed: uid={}", data.uID));
    } else {
        tray_log_line(format!(
            "tray icon removal failed: uid={}, error={:?}",
            data.uID,
            GetLastError()
        ));
    }
}

unsafe fn show_tray_menu(hwnd: HWND) {
    let Ok(menu) = CreatePopupMenu() else {
        tray_log_line("could not create tray menu");
        return;
    };
    let _ = AppendMenuW(menu, MF_STRING, ID_OPEN, w!("Open Ariadne dashboard"));
    let _ = AppendMenuW(menu, MF_STRING, ID_RESTART, w!("Restart Ariadne core"));
    let _ = AppendMenuW(menu, MF_SEPARATOR, 0, PCWSTR::null());
    let _ = AppendMenuW(menu, MF_STRING, ID_SHOW_AVATAR, w!("Show avatar"));
    let _ = AppendMenuW(menu, MF_STRING, ID_HIDE_AVATAR, w!("Hide avatar"));
    let _ = AppendMenuW(menu, MF_SEPARATOR, 0, PCWSTR::null());
    let _ = AppendMenuW(menu, MF_STRING, ID_EXIT, w!("Exit Ariadne"));
    let mut point = POINT::default();
    if let Err(error) = GetCursorPos(&mut point) {
        tray_log_line(format!("tray popup cursor lookup failed: {}", error));
    }
    let foreground = SetForegroundWindow(hwnd);
    tray_log_line(format!(
        "tray popup requested: hwnd={}, point=({}, {}), foreground={}, menu={}",
        hwnd.0 as usize,
        point.x,
        point.y,
        foreground.as_bool(),
        menu.0 as usize
    ));
    let popup = TrackPopupMenu(menu, TPM_RIGHTBUTTON, point.x, point.y, Some(0), hwnd, None);
    if !popup.as_bool() {
        tray_log_line(format!("tray popup display failed: error={:?}", GetLastError()));
    }
    let _ = PostMessageW(Some(hwnd), WM_NULL, WPARAM(0), LPARAM(0));
    let _ = DestroyMenu(menu);
}

#[derive(Debug, PartialEq, Eq)]
enum TrayAction {
    Open,
    Menu,
    Ignore,
}

fn classify_tray_event(event: u32) -> TrayAction {
    match event {
        WM_LBUTTONUP | WM_LBUTTONDBLCLK | NIN_SELECT_EVENT | NIN_KEYSELECT_EVENT => {
            TrayAction::Open
        }
        WM_RBUTTONUP | WM_CONTEXTMENU => TrayAction::Menu,
        _ => TrayAction::Ignore,
    }
}

fn tray_event_name(event: u32) -> &'static str {
    match event {
        WM_LBUTTONUP => "WM_LBUTTONUP",
        WM_LBUTTONDBLCLK => "WM_LBUTTONDBLCLK",
        NIN_SELECT_EVENT => "NIN_SELECT",
        NIN_KEYSELECT_EVENT => "NIN_KEYSELECT",
        WM_RBUTTONUP => "WM_RBUTTONUP",
        WM_CONTEXTMENU => "WM_CONTEXTMENU",
        _ => "unrecognized",
    }
}

fn runner_id_valid(value: &str) -> bool {
    value.len() == 32 && value.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}

fn report_runner(launch_id: &str, state: &str, message: &str) {
    let payload = serde_json::json!({"launch_id": launch_id, "state": state, "message": message}).to_string();
    let Ok(address) = "127.0.0.1:8765".parse() else { return };
    if let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_secs(2)) {
        let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
        let request = format!("POST /api/code-lab/runner/status HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", payload.len(), payload);
        let _ = stream.write_all(request.as_bytes());
    }
}

fn runner_job_processes(job: usize) -> Result<u32, String> {
    let mut info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION::default();
    unsafe {
        QueryInformationJobObject(
            Some(windows::Win32::Foundation::HANDLE(job as *mut c_void)),
            JobObjectBasicAccountingInformation,
            &mut info as *mut _ as *mut c_void,
            std::mem::size_of_val(&info) as u32, None,
        ).map_err(|error| error.to_string())?;
    }
    Ok(info.ActiveProcesses)
}

struct RunnerWindowSearch { job: usize, window: HWND }

unsafe extern "system" fn find_runner_window(hwnd: HWND, param: LPARAM) -> BOOL {
    let search = &mut *(param.0 as *mut RunnerWindowSearch);
    if !IsWindowVisible(hwnd).as_bool() {
        return BOOL(1);
    }
    let mut pid = 0;
    GetWindowThreadProcessId(hwnd, Some(&mut pid));
    if let Ok(process) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) {
        let mut owned = BOOL(0);
        let checked = IsProcessInJob(process, Some(windows::Win32::Foundation::HANDLE(search.job as *mut c_void)), &mut owned);
        let _ = CloseHandle(process);
        if checked.is_ok() && owned.as_bool() { search.window = hwnd; return BOOL(0); }
    }
    BOOL(1)
}

fn focus_runner_window(job: usize) -> bool {
    unsafe {
        let mut search = RunnerWindowSearch { job, window: HWND::default() };
        let _ = EnumWindows(Some(find_runner_window), LPARAM(&mut search as *mut _ as isize));
        let hwnd = search.window;
        if hwnd.0.is_null() { return false; }
        if IsIconic(hwnd).as_bool() { let _ = ShowWindow(hwnd, SW_RESTORE); }
        let _ = SetWindowPos(hwnd, Some(HWND_TOP), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW | SWP_NOACTIVATE);
        let _ = SetForegroundWindow(hwnd);
        if GetForegroundWindow() == hwnd { return true; }
        // Briefly share the current foreground input queue for this explicit
        // user-requested activation; detach immediately and never pin on top.
        let current = GetCurrentThreadId();
        let foreground = GetWindowThreadProcessId(GetForegroundWindow(), None);
        let target = GetWindowThreadProcessId(hwnd, None);
        let attached = foreground != 0 && foreground != current && AttachThreadInput(current, foreground, true).as_bool();
        let target_attached = target != 0 && target != current && target != foreground && AttachThreadInput(current, target, true).as_bool();
        let _ = BringWindowToTop(hwnd);
        let _ = SetForegroundWindow(hwnd);
        let _ = SetActiveWindow(hwnd);
        let _ = SetFocus(Some(hwnd));
        let focused = GetForegroundWindow() == hwnd;
        if target_attached { let _ = AttachThreadInput(current, target, false); }
        if attached { let _ = AttachThreadInput(current, foreground, false); }
        log_line(format!("Lab Runner activation: hwnd={}, attached={}, target_attached={}, confirmed={}", hwnd.0 as usize, attached, target_attached, focused));
        focused
    }
}

fn report_runner_focus(launch_id: &str, focused: bool) {
    let payload = serde_json::json!({"launch_id":launch_id,"state":"FOCUS","foreground":focused}).to_string();
    let Ok(address) = "127.0.0.1:8765".parse() else { return };
    if let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_secs(2)) {
        let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
        let request = format!("POST /api/code-lab/runner/status HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", payload.len(), payload);
        let _ = stream.write_all(request.as_bytes());
    }
}

fn report_dungeon(operation_id: &str, state: &str) -> bool {
    let payload = serde_json::json!({"operation_id":operation_id,"state":state}).to_string();
    let Ok(address) = "127.0.0.1:8765".parse() else { return false };
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_secs(2)) else { return false };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(60)));
    let request = format!("POST /api/dungeon/status HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", payload.len(), payload);
    if stream.write_all(request.as_bytes()).is_err() { return false; }
    let mut response = String::new();
    stream.read_to_string(&mut response).is_ok() && (response.starts_with("HTTP/1.0 200") || response.starts_with("HTTP/1.1 200"))
}

fn valid_avatar_test_id(id: &str) -> bool {
    id.len() == 32 && id.bytes().all(|byte| byte.is_ascii_hexdigit())
}

fn report_avatar_test(id: String, result: &str) {
    let result = result.to_string();
    thread::spawn(move || {
        if !valid_avatar_test_id(&id) { return; }
        let payload = serde_json::json!({"run_id": id, "result": result}).to_string();
        let Ok(address) = "127.0.0.1:8765" .parse() else { return; };
        let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_secs(2)) else { return; };
        let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
        let request = format!("POST /api/configuration/avatar/test-result HTTP/1.0\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", payload.len(), payload);
        if stream.write_all(request.as_bytes()).is_ok() {
            let mut response = String::new();
            let _ = stream.read_to_string(&mut response);
        }
    });
}

fn dungeon_http_ready() -> bool {
    let Ok(address) = "127.0.0.1:3000".parse() else { return false };
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(500)) else { return false };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
    if stream.write_all(b"GET /api/health HTTP/1.0\r\nHost: localhost\r\nConnection: close\r\n\r\n").is_err() { return false; }
    let mut response = String::new();
    stream.read_to_string(&mut response).is_ok() && response.starts_with("HTTP/1.") && response.contains(" 200 ")
}

fn dungeon_startup_failure(progress_file: &Path, launched_at: SystemTime) -> Option<String> {
    let metadata = fs::metadata(progress_file).ok()?;
    if metadata.modified().ok()? <= launched_at {
        return None;
    }
    let payload: serde_json::Value = serde_json::from_slice(&fs::read(progress_file).ok()?).ok()?;
    if payload.get("percent").and_then(serde_json::Value::as_u64).unwrap_or(0) < 100 {
        return None;
    }
    let message = payload.get("message").and_then(serde_json::Value::as_str)?.trim();
    if message.starts_with("Startup stopped:") || message.starts_with("Startup failed:") {
        Some(message.to_string())
    } else {
        None
    }
}

fn launch_dungeon(message: HostMessage, avatar: &mut AvatarOverlay, queue: &UiQueue,
                  runtime: &ollama_supervisor::OllamaSupervisor) {
    let operation_id = message.operation_id.unwrap_or_default();
    if !runner_id_valid(&operation_id) {
        log_line("rejected invalid Dungeon lifecycle operation ID");
        return;
    }
    if LAB_RUNNER_ACTIVE.load(Ordering::Acquire) || DUNGEON_ACTIVE.swap(true, Ordering::AcqRel) {
        log_line(format!("Dungeon launch rejected because another supervised workload is active: operation_id={}", operation_id));
        report_dungeon(&operation_id, "FAILED");
        return;
    }
    let executable = env::var_os("ARIADNE_DUNGEON_EXECUTABLE").map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(r"F:\AI\DungeonCrawler\DungeonCrawler.exe"));
    let launched = (|| -> Result<(Child, usize, PathBuf, SystemTime), String> {
        if !health_check() { return Err("Ariadne core is unavailable.".into()); }
        if !executable.is_file() { return Err(format!("Dungeon launcher was not found: {}", executable.display())); }
        let root = executable.parent().ok_or("Dungeon launcher has no installation directory.")?;
        let progress_file = root.join("logs").join("launcher-progress.json");
        let launched_at = SystemTime::now();
        let child = Command::new(&executable).current_dir(root).spawn().map_err(|error| format!("Dungeon launch failed: {error}"))?;
        let job = match create_core_job(&child) {
            Ok(job) => job,
            Err(error) => { let mut child = child; let _ = child.kill(); let _ = child.wait(); return Err(format!("Dungeon process ownership setup failed: {error}")); }
        };
        Ok((child, job.0 as usize, progress_file, launched_at))
    })();
    match launched {
        Ok((mut child, job, progress_file, launched_at)) => {
            avatar.hide();
            log_line(format!("Dungeon integrated launch accepted: operation_id={}, pid={}, executable={}", operation_id, child.id(), executable.display()));
            let ui = queue.clone();
            let op = operation_id.clone();
            let runtime = runtime.clone();
            thread::spawn(move || {
                let startup_deadline = Instant::now() + Duration::from_secs(300);
                let mut ready = false;
                let mut launcher_exit_ok: Option<bool> = None;
                loop {
                    match child.try_wait() {
                        Ok(Some(exit)) => {
                            if launcher_exit_ok.is_none() {
                                launcher_exit_ok = Some(exit.success());
                                log_line(format!("Dungeon launcher handed off or exited during startup: operation_id={}, result={:?}; waiting for service readiness", op, exit));
                            }
                        }
                        Err(error) => { log_line(format!("Dungeon launcher status failed during startup: {}", error)); break; }
                        Ok(None) => {}
                    }
                    if let Some(reason) = dungeon_startup_failure(&progress_file, launched_at) {
                        log_line(format!("Dungeon launcher reported startup failure: operation_id={}, detail={}", op, reason));
                        break;
                    }
                    if dungeon_http_ready() { ready = true; break; }
                    if Instant::now() >= startup_deadline { log_line("Dungeon web service did not become ready within five minutes."); break; }
                    thread::sleep(Duration::from_millis(500));
                }
                if ready { let _ = report_dungeon(&op, "ACTIVE"); }
                else { unsafe { let _ = TerminateJobObject(windows::Win32::Foundation::HANDLE(job as *mut c_void), 1); } }
                let mut service_healthy = ready;
                let mut service_closed_normally = false;
                let mut unhealthy_since: Option<Instant> = None;
                let mut last_gpu_sample = Instant::now();
                if ready {
                    loop {
                        if launcher_exit_ok.is_none() {
                            match child.try_wait() {
                                Ok(Some(exit)) => { launcher_exit_ok = Some(exit.success()); log_line(format!("Dungeon launcher exited after readiness: operation_id={}, result={:?}; continuing to monitor service health", op, exit)); }
                                Err(error) => { log_line(format!("Dungeon launcher wait failed: {error}")); service_healthy = false; break; }
                                Ok(None) => {}
                            }
                        }
                        match runner_job_processes(job) {
                            Ok(0) if launcher_exit_ok.is_none() => { log_line("Dungeon process Job Object became empty while its launcher was still active."); service_healthy = false; break; }
                            Ok(0) => {}
                            Ok(_) => {}
                            Err(error) => { log_line(format!("Dungeon process-tree monitoring failed: {error}")); service_healthy = false; break; }
                        }
                        if dungeon_http_ready() { unhealthy_since = None; }
                        else if unhealthy_since.is_none() { unhealthy_since = Some(Instant::now()); }
                        if unhealthy_since.is_some_and(|since| since.elapsed() >= Duration::from_secs(30)) {
                            if launcher_exit_ok == Some(true) {
                                log_line("Dungeon web service closed after launcher handoff; treating the normal tray-managed shutdown as complete.");
                                service_closed_normally = true;
                            } else {
                                log_line("Dungeon web health remained unavailable for 30 seconds; recovering the supervised process tree.");
                                service_healthy = false;
                            }
                            break;
                        }
                        if last_gpu_sample.elapsed() >= Duration::from_secs(15) {
                            match gpu_residency::sample() {
                                Ok(snapshot) => log_line(format!("Dungeon active GPU sample: used={} MiB, free={} MiB, allocations={:?}", snapshot.used_bytes / 1_048_576, snapshot.free_bytes / 1_048_576, snapshot.process_allocations)),
                                Err(error) => log_line(format!("Dungeon active GPU telemetry unavailable: {error}")),
                            }
                            last_gpu_sample = Instant::now();
                        }
                        thread::sleep(Duration::from_secs(1));
                    }
                }
                if !service_healthy { unsafe { let _ = TerminateJobObject(windows::Win32::Foundation::HANDLE(job as *mut c_void), 1); } }
                let exit = child.wait();
                log_line(format!("Dungeon launcher exited: operation_id={}, result={:?}, descendants={:?}", op, exit, runner_job_processes(job)));
                if service_healthy { unsafe { let _ = TerminateJobObject(windows::Win32::Foundation::HANDLE(job as *mut c_void), 1); } }
                let launcher_exit_ok = launcher_exit_ok.unwrap_or_else(|| exit.as_ref().is_ok_and(|status| status.success()));
                let deadline = Instant::now() + Duration::from_secs(10);
                let mut tree_clear = false;
                while Instant::now() < deadline {
                    match runner_job_processes(job) {
                        Ok(0) => { tree_clear = true; break; }
                        Ok(_) => thread::sleep(Duration::from_millis(100)),
                        Err(error) => { log_line(format!("Dungeon process-tree inspection failed: {error}")); break; }
                    }
                }
                let gpu = gpu_residency::sample();
                match &gpu {
                    Ok(snapshot) => log_line(format!("Dungeon GPU reconciliation: tree_clear={}, used={} MiB, free={} MiB, allocations={:?}", tree_clear, snapshot.used_bytes / 1_048_576, snapshot.free_bytes / 1_048_576, snapshot.process_allocations)),
                    Err(error) => log_line(format!("Dungeon GPU reconciliation telemetry failed: {error}")),
                }
                let restored = runtime.resume_external_workload();
                log_line(format!("Ariadne runtime restoration after Dungeon: ok={}, detail={}", restored.ok, restored.detail));
                let state = if ready && (service_healthy || service_closed_normally) && launcher_exit_ok && tree_clear && gpu.is_ok() && restored.ok { "CLOSED" } else { "FAILED" };
                let _ = report_dungeon(&op, state);
                DUNGEON_ACTIVE.store(false, Ordering::Release);
                unsafe { let _ = CloseHandle(windows::Win32::Foundation::HANDLE(job as *mut c_void)); }
                ui.push(UiEvent::DungeonClosed);
            });
        }
        Err(error) => {
            log_line(format!("Dungeon integrated launch failed: {}", error));
            let restored = runtime.resume_external_workload();
            log_line(format!("Ariadne runtime recovery after failed Dungeon launch: ok={}, detail={}", restored.ok, restored.detail));
            let _ = report_dungeon(&operation_id, "FAILED");
            DUNGEON_ACTIVE.store(false, Ordering::Release);
            if restored.ok { open_dashboard("Dungeon launch recovery"); }
        }
    }
}

fn launch_lab_runner(message: HostMessage, avatar: &mut AvatarOverlay, queue: &UiQueue) {
    let run_id = message.run_id.unwrap_or_default();
    let launch_id = message.launch_id.unwrap_or_default();
    if !runner_id_valid(&run_id) || !runner_id_valid(&launch_id) {
        log_line("rejected invalid Lab Runner launch identifiers");
        return;
    }
    if LAB_RUNNER_ACTIVE.swap(true, Ordering::AcqRel) {
        report_runner(&launch_id, "FAILED", "A Lab Runner is already open. Close it with Alt+F4 before launching another build.");
        return;
    }
    let edge = ["ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"].iter()
        .filter_map(|key| env::var_os(key))
        .map(|base| PathBuf::from(base).join("Microsoft/Edge/Application/msedge.exe"))
        .find(|path| path.is_file());
    let result = (|| -> Result<(Child, usize), String> {
        if !health_check() { return Err("Ariadne core is unavailable.".into()); }
        let edge = edge.ok_or("Microsoft Edge is not installed.")?;
        // Chromium delegates launches to an existing process for the same profile.
        // A per-session profile keeps this child the owner of the kiosk window.
        let profile = PathBuf::from(env::var_os("LOCALAPPDATA").ok_or("Local application storage is unavailable.")?).join("Ariadne/LabRunner/Sessions").join(&launch_id);
        let url = format!("{}lab-runner?launch_id={}", DASHBOARD_URL, launch_id);
        log_line(format!("Lab Runner start: edge={}, profile={}, launch_id={}", edge.display(), profile.display(), launch_id));
        let mut child = Command::new(edge).arg("--kiosk").arg(&url).arg("--edge-kiosk-type=fullscreen")
            .arg("--no-first-run").arg("--no-default-browser-check")
            .arg(format!("--user-data-dir={}", profile.display()))
            .spawn().map_err(|error| error.to_string())?;
        let job = match create_core_job(&child) {
            Ok(job) => job,
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("Could not own Lab Runner lifecycle: {}", error));
            }
        };
        Ok((child, job.0 as usize))
    })();
    match result {
        Ok((mut child, job)) => {
            let restore_avatar = unsafe { IsWindowVisible(avatar.hwnd).as_bool() };
            avatar.hide();
            log_line(format!("Lab Runner launched: run_id={}, pid={}", run_id, child.id()));
            report_runner(&launch_id, "LAUNCHED", "Separate full-screen Runner launched.");
            let ui = queue.clone();
            thread::spawn(move || {
                let mut focused = false;
                for _ in 0..100 {
                    if runner_job_processes(job).ok() == Some(0) { break; }
                    if focus_runner_window(job) { focused = true; break; }
                    thread::sleep(Duration::from_millis(100));
                }
                log_line(format!("Lab Runner foreground: launch_id={}, confirmed={}", launch_id, focused));
                report_runner_focus(&launch_id, focused);
                let exit = child.wait();
                log_line(format!("Lab Runner starter exit: launch_id={}, result={:?}, active={:?}", launch_id, exit, runner_job_processes(job)));
                // Edge may relaunch itself. Track its remaining owned processes.
                loop {
                    match runner_job_processes(job) {
                        Ok(0) => break,
                        Ok(_) => thread::sleep(Duration::from_millis(250)),
                        Err(error) => { log_line(format!("Lab Runner lifecycle query failed: {}", error)); break; }
                    }
                }
                // Also kills remaining Edge descendants, including on host exit.
                unsafe { let _ = CloseHandle(windows::Win32::Foundation::HANDLE(job as *mut c_void)); }
                LAB_RUNNER_ACTIVE.store(false, Ordering::Release);
                report_runner(&launch_id, "CLOSED", "Lab Runner session closed.");
                log_line(format!("Lab Runner closed: run_id={}", run_id));
                ui.push(UiEvent::LabRunnerClosed(restore_avatar));
            });
        }
        Err(error) => {
            LAB_RUNNER_ACTIVE.store(false, Ordering::Release);
            report_runner(&launch_id, "FAILED", &error);
            log_line(format!("Lab Runner launch failed: {}", error));
        }
    }
}

fn open_dashboard(trigger: &str) {
    if !health_check() {
        tray_log_line(format!(
            "dashboard-open skipped: trigger={}, url={}, Ariadne backend is not ready; no backend process was started",
            trigger, DASHBOARD_URL
        ));
        return;
    }

    unsafe {
        let result = ShellExecuteW(
            None,
            w!("open"),
            DASHBOARD_URL_W,
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOWNORMAL,
        );
        let result_code = result.0 as isize;
        let last_error = GetLastError();
        if result_code > 32 {
            tray_log_line(format!(
                "dashboard-open succeeded: trigger={}, url={}, api=ShellExecuteW, result={}, last_error={:?}",
                trigger, DASHBOARD_URL, result_code, last_error
            ));
        } else {
            tray_log_line(format!(
                "dashboard-open failed: trigger={}, url={}, api=ShellExecuteW, result={}, windows_error={:?}",
                trigger, DASHBOARD_URL, result_code, last_error
            ));
        }
    }
}

fn process_events(
    queue: &UiQueue,
    avatar: &mut AvatarOverlay,
    supervisor: &CoreSupervisor,
    runtime: &ollama_supervisor::OllamaSupervisor,
    message_hwnd: HWND,
) {
    for event in queue.drain() {
        match event {
            UiEvent::Pipe(_) | UiEvent::CoreLaunched(_) | UiEvent::CoreAvailable | UiEvent::PresenceReadiness(_)
                if HOST_EXIT_REQUESTED.load(Ordering::Acquire) => {},
            UiEvent::Pipe(message) if avatar.test_variant.is_some()
                && matches!(message.kind.as_str(), "state" | "say" | "clear_status" | "vault_terminal" | "vault_review_state") => {},
            UiEvent::Pipe(message) if LAB_RUNNER_ACTIVE.load(Ordering::Acquire)
                && matches!(message.kind.as_str(), "state" | "say" | "show" | "reload_avatar" | "vault_terminal" | "vault_review_state") => {},
            UiEvent::Pipe(message) => match message.kind.as_str() {
                "test_variant" => {
                    if let (Some(state), Some(index), Some(id)) = (message.state.as_deref(), message.variant_index, message.run_id.as_deref()) {
                        avatar.begin_test_variant(state, index, id);
                    }
                }
                "test_cancel" => {
                    if avatar.test_variant.as_ref().is_some_and(|test| Some(&test.id) == message.run_id.as_ref()) {
                        avatar.finish_test_variant("cancelled");
                        avatar.set_state("idle");
                    }
                }
                "launch_lab_runner" => launch_lab_runner(message, avatar, queue),
                "launch_dungeon" => launch_dungeon(message, avatar, queue, runtime),
                "state" => {
                    if let Some(state) = message.state.as_deref() {
                        avatar.review_presentation_id = None;
                        if avatar.terminal_cue_frames.take().is_some() {
                            avatar.stop_idle_webm("terminal-cue-replaced");
                        }
                        log_line(format!("avatar state event received: {} · {}", state, message.status.as_deref().unwrap_or("")));
                        avatar.request_state(state, message.status.as_deref(), message_hwnd);
                        if state == "speaking" {
                            avatar.begin_final_hold(message_hwnd);
                        }
                    }
                }
                "vault_terminal" => {
                    if let Some(state @ ("success" | "warning" | "error")) = message.state.as_deref() {
                        avatar.review_presentation_id = None;
                        avatar.request_state(state, message.status.as_deref(), message_hwnd);
                    }
                }
                "vault_review_state" => {
                    if let (Some(id), Some(state)) = (message.run_id.as_ref(), message.state.as_deref()) {
                        if state == "idle" {
                            if review_event_allowed(avatar.review_presentation_id.as_deref(), id, state) {
                                avatar.review_presentation_id = None;
                                if avatar.terminal_cue_frames.take().is_some() {
                                    avatar.stop_idle_webm("review-presentation-released");
                                }
                                avatar.request_state("idle", None, message_hwnd);
                            }
                        } else if canonical_state(state)
                            && review_event_allowed(avatar.review_presentation_id.as_deref(), id, state) {
                            avatar.review_presentation_id = Some(id.clone());
                            if avatar.terminal_cue_frames.take().is_some() {
                                avatar.stop_idle_webm("review-presentation-replaced");
                            }
                            avatar.request_state(state, message.status.as_deref(), message_hwnd);
                        }
                    }
                }
                "say" => {
                    if let Some(text) = message.text {
                        avatar.review_presentation_id = None;
                        log_line(format!(
                            "avatar say event received: state={}, chars={}",
                            avatar.state,
                            text.chars().count()
                        ));
                        avatar.set_status(Some(text.clone()));
                        if avatar.state == "speaking" && avatar.status_text.is_some() {
                            avatar.begin_final_hold(message_hwnd);
                        }
                        log_line(format!(
                            "IPC say event received ({} chars)",
                            text.chars().count()
                        ));
                    }
                }
                "show" => avatar.show(),
                "hide" => avatar.hide(),
                "reload_avatar" => avatar.reload_from_configuration(),
                "clear_status" => {
                    log_line(format!("avatar bubble clear requested: state={}", avatar.state));
                    avatar.set_status(None)
                }
                "move" => {
                    if let (Some(x), Some(y)) = (message.x, message.y) {
                        avatar.set_position(x, y);
                    }
                }
                _ => log_line(format!("ignored unknown IPC event type: {}", message.kind)),
            },
            UiEvent::LabRunnerClosed(restore) => {
                if restore { avatar.show(); }
            }
            UiEvent::DungeonClosed => {
                avatar.show();
                open_dashboard("Dungeon session closed");
            }
            UiEvent::CoreLaunched(command) => {
                avatar.set_state("loading_model");
                log_line(format!("core launch recorded: {}", command));
            }
            UiEvent::CoreAvailable => {
                let prior_state = avatar.state.clone();
                if matches!(prior_state.as_str(), "offline" | "loading_model") {
                    log_line(format!(
                        "core-ready avatar reconciliation: {} -> idle",
                        prior_state
                    ));
                    avatar.set_state("idle");
                }
                if avatar.state == "idle" && avatar.status_text.is_none() {
                    avatar.status_text = Some("Web Ready\nHera Checking".into());
                    avatar.status_is_dialogue = false;
                    avatar.render_current_state();
                }
            }
            UiEvent::PresenceReadiness(ready) => {
                let previous_is_presence = avatar.status_text.as_deref().is_some_and(|text|
                    text.starts_with("Web Ready")
                );
                if avatar.state == "idle" && (avatar.status_text.is_none() || previous_is_presence) {
                    avatar.status_text = Some(if ready {
                        "Web Ready\nHera Ready".into()
                    } else {
                        "Web Ready\nHera Waiting".into()
                    });
                    avatar.status_is_dialogue = false;
                    avatar.render_current_state();
                }
            }
            UiEvent::CoreUnavailable(reason) => {
                log_line(format!("core unavailable: {}", reason));
                avatar.set_state("offline");
            }
            UiEvent::CoreExited if HOST_EXIT_REQUESTED.load(Ordering::Acquire) => {},
            UiEvent::CoreExited => avatar.set_state("offline"),
            UiEvent::CoreStopped => {
                if HOST_EXIT_REQUESTED.load(Ordering::Acquire) {
                    let hwnd = message_hwnd.0 as isize;
                    thread::spawn(move || {
                        // Allow a short presentation even when the core stops immediately.
                        // Bound the wait if decoding never produces a frame.
                        let deadline = Instant::now() + Duration::from_secs(5);
                        loop {
                            if let Some(first_frame) = EXIT_OFFLINE_FRAME.get() {
                                thread::sleep(Duration::from_millis(750).saturating_sub(first_frame.elapsed()));
                                break;
                            }
                            if EXIT_OFFLINE_UNAVAILABLE.load(Ordering::Acquire) || Instant::now() >= deadline {
                                break;
                            }
                            thread::sleep(Duration::from_millis(20));
                        }
                        unsafe {
                            let _ = PostMessageW(Some(HWND(hwnd as *mut c_void)), EXIT_READY_MESSAGE, WPARAM(0), LPARAM(0));
                        }
                    });
                }
            }
        }
    }
    let _ = supervisor;
}

fn run(origin: Instant) -> Result<(), String> {
    unsafe {
        // CreateMutexW only sets last error when the named mutex already
        // exists. Clear any error left by process initialization first, or a
        // fresh host can mistake stale ERROR_ALREADY_EXISTS for a live copy.
        SetLastError(windows::Win32::Foundation::WIN32_ERROR(0));
        let mutex = windows::Win32::System::Threading::CreateMutexW(None, false, HOST_MUTEX)
            .map_err(|_| "could not create host mutex".to_string())?;
        if GetLastError() == ERROR_ALREADY_EXISTS {
            let _ = CloseHandle(mutex);
            return Ok(());
        }
        startup_trace::init(origin);
        log_line("host start");
        let exe = env::current_exe().map_err(|error| error.to_string())?;
        let project_root = find_project_root(&exe);
        log_line(format!(
            "host executable: {}; project root: {}",
            exe.display(),
            project_root.display()
        ));
        let instance = HINSTANCE(GetModuleHandleW(None).map_err(|error| error.to_string())?.0);
        register_windows(instance).map_err(|error| error.to_string())?;
        let tray_message = RegisterWindowMessageW(w!("Ariadne.TrayCallback"));
        if tray_message == 0 {
            return Err(format!("could not register tray callback message: {:?}", GetLastError()));
        }
        TRAY_CALLBACK_MESSAGE.store(tray_message, Ordering::Release);
        let taskbar_created = RegisterWindowMessageW(w!("TaskbarCreated"));
        tray_log_line(format!(
            "registered tray callback message: tray={}, taskbar_created={}, internal_open={}, internal_menu={}",
            tray_message, taskbar_created, TRAY_OPEN_MESSAGE, TRAY_MENU_MESSAGE
        ));
        let message_hwnd = CreateWindowExW(
            WS_EX_TOOLWINDOW,
            w!("AriadneHostWindow"),
            w!("Ariadne Host"),
            WS_POPUP,
            CW_USEDEFAULT,
            CW_USEDEFAULT,
            0,
            0,
            None,
            None,
            Some(instance),
            None,
        )
        .map_err(|error| error.to_string())?;
        let queue = UiQueue {
            events: Arc::new(Mutex::new(VecDeque::new())),
            hwnd: message_hwnd.0 as isize,
        };
        let mut owner_pid = 0u32;
        let owner_thread = GetWindowThreadProcessId(message_hwnd, Some(&mut owner_pid));
        log_line(format!(
            "tray HWND ownership: hwnd={}, alive={}, window_thread={}, current_thread={}, window_pid={}, current_pid={}",
            message_hwnd.0 as usize,
            IsWindow(Some(message_hwnd)).as_bool(),
            owner_thread,
            GetCurrentThreadId(),
            owner_pid,
            GetCurrentProcessId()
        ));
        let runtime_supervisor = ollama_supervisor::OllamaSupervisor::start();
        // Vault MCP and its optional outbound tunnel belong to the resident
        // Host lifecycle, not to a browser page or the Python core lifecycle.
        let mut managed_mcp = managed_mcp::ManagedMcpServices::start(project_root.clone());
        let stop_runtime_pipe = Arc::new(AtomicBool::new(false));
        let runtime_pipe_thread = ollama_supervisor::pipe_receiver(
            runtime_supervisor.clone(),
            stop_runtime_pipe.clone(),
        );
        let stop_pipe = Arc::new(AtomicBool::new(false));
        let pipe_thread = pipe_receiver(queue.clone(), stop_pipe.clone());
        let supervisor = CoreSupervisor::start(project_root.clone(), queue.clone());
        let mut avatar = AvatarOverlay::new(instance, message_hwnd, exe, project_root)
            .map_err(|error| error.to_string())?;
        avatar.install_window_userdata();
        avatar.set_state("idle");
        if avatar.enabled {
            avatar.show();
        } else {
            avatar.hide();
        }
        let mut tray = tray_add(message_hwnd, instance, tray_message);
        tray_log_line(format!("tray message pump started: hwnd={}, callback={}, taskbar_created={}, hwnd_alive={}", message_hwnd.0 as usize, tray_message, taskbar_created, IsWindow(Some(message_hwnd)).as_bool()));
        let mut message = MSG::default();
        while GetMessageW(&mut message, None, 0, 0).0 > 0 {
            if message.message == taskbar_created {
                tray_log_line("Explorer TaskbarCreated received; recreating tray icon");
                tray_remove(&tray);
                tray = tray_add(message_hwnd, instance, tray_message);
            } else if message.hwnd == message_hwnd && message.message == TRAY_OPEN_MESSAGE {
                let raw_event = message.lParam.0 as u32;
                let event = message.wParam.0 as u32;
                let callback_icon = raw_event >> 16;
                tray_log_line(format!(
                    "tray internal Open command received: event={}, icon_id={}, expected_uid={}",
                    tray_event_name(event), callback_icon, tray.uID
                ));
                if callback_icon != 0 && callback_icon != tray.uID as u32 {
                    tray_log_line("tray internal Open command rejected: icon ID does not match registered icon");
                } else {
                    open_dashboard(tray_event_name(event));
                }
            } else if message.hwnd == message_hwnd && message.message == TRAY_MENU_MESSAGE {
                let raw_event = message.lParam.0 as u32;
                let event = message.wParam.0 as u32;
                let callback_icon = raw_event >> 16;
                tray_log_line(format!(
                    "tray internal ContextMenu command received: event={}, icon_id={}, expected_uid={}",
                    tray_event_name(event), callback_icon, tray.uID
                ));
                if callback_icon != 0 && callback_icon != tray.uID as u32 {
                    tray_log_line("tray internal ContextMenu command rejected: icon ID does not match registered icon");
                } else {
                    show_tray_menu(message_hwnd);
                }
            } else if message.hwnd == message_hwnd && message.message == PIPE_MESSAGE {
                process_events(&queue, &mut avatar, &supervisor, &runtime_supervisor, message_hwnd);
            } else if message.hwnd == message_hwnd && message.message == EXIT_READY_MESSAGE {
                PostQuitMessage(0);
            } else if message.hwnd == message_hwnd && message.message == FINAL_IDLE_MESSAGE {
                avatar.final_hold_expired(message.wParam.0 as u64);
            } else if message.hwnd == message_hwnd
                && message.message == PRESENTATION_ADVANCE_MESSAGE
            {
                avatar.presentation_advance(message.wParam.0 as u64, message_hwnd);
            } else if message.hwnd == message_hwnd && message.message == IDLE_WEBM_FRAME_MESSAGE {
                avatar.idle_webm_frame_tick(message.wParam.0 as u64);
            } else if message.hwnd == message_hwnd && message.message == WM_COMMAND {
                if HOST_EXIT_REQUESTED.load(Ordering::Acquire) { continue; }
                let command_id = message.wParam.0 & 0xffff;
                tray_log_line(format!("tray menu command selected: id={}", command_id));
                match command_id {
                    ID_OPEN => {
                        tray_log_line("tray menu Open Ariadne dashboard selected");
                        open_dashboard("menu Open Ariadne dashboard");
                    }
                    ID_RESTART => {
                        tray_log_line("tray menu Restart Ariadne core selected");
                        supervisor.restart();
                    }
                    ID_SHOW_AVATAR => {
                        tray_log_line("tray menu Show avatar selected");
                        avatar.show();
                    }
                    ID_HIDE_AVATAR => {
                        tray_log_line("tray menu Hide avatar selected");
                        avatar.hide();
                    }
                    ID_EXIT => {
                        tray_log_line("tray menu Exit Ariadne selected");
                        HOST_EXIT_REQUESTED.store(true, Ordering::Release);
                        avatar.set_state("offline");
                        tray_log_line("Offline presentation started; waiting for orderly workload cleanup");
                        // Keep pumping avatar frames while the supervisor shuts down the core.
                        if !supervisor.request_stop() { PostQuitMessage(0); }
                    }
                    _ => {}
                }
            }
            let _ = TranslateMessage(&message);
            DispatchMessageW(&message);
        }
        process_events(&queue, &mut avatar, &supervisor, &runtime_supervisor, message_hwnd);
        // Stop the Python core before joining the IPC receiver. Python owns
        // the other end of the named pipe and may otherwise keep a blocking
        // read alive long enough to prevent the host from reaching orderly
        // shutdown completion.
        managed_mcp.stop();
        supervisor.stop();
        runtime_supervisor.stop();
        stop_runtime_pipe.store(true, Ordering::Release);
        ollama_supervisor::wake_pipe_receiver();
        let _ = runtime_pipe_thread.join();
        stop_pipe.store(true, Ordering::Release);
        wake_pipe_receiver();
        let _ = pipe_thread.join();
        tray_remove(&tray);
        let _ = DestroyWindow(avatar.hwnd);
        let _ = DestroyWindow(message_hwnd);
        let _ = CloseHandle(mutex);
        log_line("clean shutdown");
    }
    Ok(())
}

fn main() {
    let origin = Instant::now();
    if let Err(error) = run(origin) {
        startup_trace::mark("startup_failed", "error", serde_json::json!({"error": error}));
        log_line(format!("host fatal error: {}", error));
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn log_rotation_preserves_utf8_boundaries() {
        assert_eq!(super::log_tail("abc—def", 5), "def");
        assert_eq!(super::log_tail("abc—def", 6), "—def");
        assert_eq!(super::log_tail("abc—def", 0), "");
        assert_eq!(super::log_tail("abc—def", 100), "abc—def");
        let content = format!("{}—{}", "x".repeat(131_160), "y".repeat(131_070));
        assert!(super::log_tail(&content, 131_072).len() <= 131_072);
    }

    use super::{
        classify_tray_event, clamp_premultiplied_rgba, dungeon_startup_failure,
        drag_threshold_crossed, layout_height,
        premultiply_channel, premultiply_rgba, TrayAction, NIN_KEYSELECT_EVENT,
        NIN_SELECT_EVENT,
        presentation_dwell_millis, presentation_timing, rounded_bubble_pixel_inside,
        scaled_avatar_dimensions, state_status, PresentationTiming, AVATAR_MAX_HEIGHT,
        BUBBLE_CORNER_RADIUS, BUBBLE_MAX_HEIGHT,
    };
    use std::fs;
    use std::time::{Duration, SystemTime, UNIX_EPOCH};

    #[test]
    fn review_cues_cannot_clear_or_replace_another_activity() {
        assert!(super::review_event_allowed(None, "first", "working"));
        assert!(super::review_event_allowed(Some("first"), "first", "success"));
        assert!(super::review_event_allowed(Some("first"), "first", "idle"));
        assert!(!super::review_event_allowed(Some("second"), "first", "idle"));
        assert!(!super::review_event_allowed(None, "first", "success"));
        assert!(!super::review_event_allowed(None, "first", "idle"));
    }

    #[test]
    fn exit_requests_stop_without_waiting_and_restart_remains_distinct() {
        let (commands, received) = std::sync::mpsc::channel();
        let supervisor = super::CoreSupervisor { commands, join: None };
        supervisor.restart();
        assert!(matches!(received.try_recv(), Ok(super::SupervisorCommand::Restart)));
        assert!(supervisor.request_stop());
        assert!(matches!(received.try_recv(), Ok(super::SupervisorCommand::Stop)));
        drop(received);
        assert!(!supervisor.request_stop());
    }

    #[test]
    fn startup_readiness_does_not_report_offline_while_starting() {
        assert!(!super::startup_readiness_timed_out(false, false, Duration::from_secs(1)));
        assert!(super::startup_readiness_timed_out(false, false, Duration::from_secs(30)));
        assert!(!super::startup_readiness_timed_out(true, false, Duration::from_secs(60)));
        assert!(!super::startup_readiness_timed_out(false, true, Duration::from_secs(60)));
        assert!(!super::readiness_failure_confirmed(Duration::from_secs(5)));
        assert!(super::readiness_failure_confirmed(Duration::from_secs(30)));
    }

    #[test]
    fn runner_identifiers_reject_paths_urls_and_arguments() {
        assert!(super::runner_id_valid("0123456789abcdef0123456789abcdef"));
        for value in ["", "../index.html", "https://example.com/", "--disable-security", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "0123456789abcdef"] {
            assert!(!super::runner_id_valid(value));
        }
    }

    #[test]
    fn dungeon_startup_failure_requires_fresh_terminal_progress() {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("system clock is after the Unix epoch")
            .as_nanos();
        let root = std::env::current_dir()
            .expect("test working directory")
            .join(format!(".tmp-dungeon-progress-{stamp}"));
        fs::create_dir_all(&root).expect("create local test directory");
        let progress = root.join("launcher-progress.json");
        let launched_at = SystemTime::now() - Duration::from_secs(2);
        fs::write(
            &progress,
            r#"{"percent":100,"step":6,"steps":6,"message":"Startup stopped: Insufficient free VRAM."}"#,
        )
        .expect("write terminal startup failure");
        assert_eq!(
            dungeon_startup_failure(&progress, launched_at).as_deref(),
            Some("Startup stopped: Insufficient free VRAM.")
        );
        assert_eq!(
            dungeon_startup_failure(&progress, SystemTime::now() + Duration::from_secs(2)),
            None,
            "stale progress must not fail a new Dungeon launch"
        );
        fs::write(
            &progress,
            r#"{"percent":60,"step":4,"steps":6,"message":"Starting web service"}"#,
        )
        .expect("write in-progress state");
        assert_eq!(dungeon_startup_failure(&progress, launched_at), None);
        fs::remove_dir_all(root).expect("remove local test directory");
    }

    #[test]
    fn tray_left_activation_opens_dashboard() {
        assert_eq!(classify_tray_event(super::WM_LBUTTONUP), TrayAction::Open);
        assert_eq!(classify_tray_event(NIN_SELECT_EVENT), TrayAction::Open);
        assert_eq!(classify_tray_event(NIN_KEYSELECT_EVENT), TrayAction::Open);
        assert_eq!(
            classify_tray_event(super::WM_LBUTTONDBLCLK),
            TrayAction::Open
        );
    }

    #[test]
    fn tray_right_activation_opens_menu() {
        assert_eq!(classify_tray_event(super::WM_RBUTTONUP), TrayAction::Menu);
        assert_eq!(
            classify_tray_event(super::WM_CONTEXTMENU),
            TrayAction::Menu
        );
    }

    #[test]
    fn unrelated_tray_messages_are_ignored() {
        assert_eq!(classify_tray_event(super::WM_MOUSEMOVE), TrayAction::Ignore);
    }

    #[test]
    fn avatar_interaction_uses_movement_threshold_for_drag_classification() {
        assert!(!drag_threshold_crossed(100, 100, 104, 104, 5, 5));
        assert!(drag_threshold_crossed(100, 100, 105, 100, 5, 5));
        assert!(drag_threshold_crossed(100, 100, 100, 106, 5, 5));
    }

    #[test]
    fn tall_portrait_assets_are_scaled_to_avatar_limit() {
        assert_eq!(
            scaled_avatar_dimensions(800, 1600),
            (150, AVATAR_MAX_HEIGHT)
        );
    }

    #[test]
    fn short_assets_keep_their_natural_dimensions() {
        assert_eq!(scaled_avatar_dimensions(240, 180), (240, 180));
    }

    #[test]
    fn standing_and_crouching_share_scale_and_ground() {
        let geometry = super::AvatarGeometry { reference_height: 1344.0, ground_x: 0.5, ground_y: 1.0, scale: 1.0 };
        let standing = super::avatar_placement(768, 1344, geometry);
        let crouching = super::avatar_placement(900, 900, geometry);
        assert_eq!(standing.height, 300);
        assert!(crouching.height < standing.height);
        for pose in [standing, crouching] {
            assert!((pose.left as f32 + pose.width as f32 * 0.5 - super::AVATAR_VIEW_WIDTH as f32 * 0.5).abs() <= 0.5);
            assert_eq!(pose.top + pose.height as i32, super::AVATAR_GROUND_Y);
            assert!((pose.width as f32 / pose.height as f32 - if pose.height == 300 { 768.0 / 1344.0 } else { 1.0 }).abs() < 0.01);
        }
    }

    #[test]
    fn ground_anchor_survives_bubble_and_animation_changes() {
        let ground = super::AvatarPosition { x: -300, y: 900, anchor_version: 1 };
        for bubble in [0, 28, 50, 120] {
            let (x, y) = super::avatar_window_origin(&ground, bubble);
            assert_eq!(x + super::AVATAR_VIEW_WIDTH as i32 / 2, ground.x);
            assert_eq!(y + bubble as i32 + super::AVATAR_GROUND_Y, ground.y);
        }
        let calibrated = super::avatar_placement(768, 1344, super::AvatarGeometry {
            reference_height: 1344.0, ground_x: 0.6, ground_y: 0.97, scale: 1.04,
        });
        assert!((calibrated.top as f32 + calibrated.height as f32 * 0.97 - super::AVATAR_GROUND_Y as f32).abs() <= 0.5);
    }

    #[test]
    fn compact_layout_caps_the_combined_stack() {
        assert_eq!(layout_height(AVATAR_MAX_HEIGHT, BUBBLE_MAX_HEIGHT), 350);
        assert_eq!(layout_height(AVATAR_MAX_HEIGHT, 0), 300);
        assert_eq!(layout_height(AVATAR_MAX_HEIGHT, 120), 420);
        assert_eq!(BUBBLE_MAX_HEIGHT, 50);
    }

    #[test]
    fn state_events_supply_native_bubble_statuses() {
        assert_eq!(state_status("thinking"), Some("Thinking..."));
        assert_eq!(state_status("searching_vault"), Some("Searching the Vault..."));
        assert_eq!(state_status("cross_referencing"), Some("Cross-referencing..."));
        assert_eq!(state_status("loading_model"), Some("Loading model..."));
        assert_eq!(state_status("working"), Some("Working..."));
        assert_eq!(state_status("recovering"), Some("Recovering..."));
        assert_eq!(state_status("error"), Some("An error occurred."));
    }

    #[test]
    fn idle_and_speaking_wait_for_no_automatic_bubble() {
        assert_eq!(state_status("idle"), None);
        assert_eq!(state_status("speaking"), None);
    }

    #[test]
    fn semantic_work_states_have_human_readable_presentation_dwells() {
        assert_eq!(presentation_dwell_millis("reading"), Some(800));
        assert_eq!(presentation_dwell_millis("cross_referencing"), Some(1_000));
        assert_eq!(presentation_dwell_millis("working"), Some(850));
        assert_eq!(presentation_dwell_millis("thinking"), Some(850));
    }

    #[test]
    fn reading_is_a_bounded_cue_while_other_work_states_are_minimum_dwells() {
        assert_eq!(
            presentation_timing("reading"),
            PresentationTiming::BoundedCue(800)
        );
        assert_eq!(
            presentation_timing("thinking"),
            PresentationTiming::MinimumDwell(850)
        );
        assert_eq!(presentation_timing("speaking"), PresentationTiming::Priority);
    }

    #[test]
    fn priority_states_bypass_presentation_dwell() {
        assert_eq!(presentation_dwell_millis("speaking"), None);
        assert_eq!(presentation_timing("warning"), PresentationTiming::BoundedCue(4000));
        assert_eq!(presentation_timing("error"), PresentationTiming::BoundedCue(4000));
        assert_eq!(presentation_dwell_millis("idle"), None);
    }

    #[test]
    fn bubble_corners_are_transparent_with_a_six_pixel_radius() {
        assert_eq!(BUBBLE_CORNER_RADIUS, 6);
        assert!(!rounded_bubble_pixel_inside(0, 0, 200, BUBBLE_MAX_HEIGHT));
        assert!(!rounded_bubble_pixel_inside(5, 0, 200, BUBBLE_MAX_HEIGHT));
        assert!(rounded_bubble_pixel_inside(6, 0, 200, BUBBLE_MAX_HEIGHT));
        assert!(rounded_bubble_pixel_inside(100, 25, 200, BUBBLE_MAX_HEIGHT));
        assert!(!rounded_bubble_pixel_inside(199, 49, 200, BUBBLE_MAX_HEIGHT));
    }

    #[test]
    fn premultiply_channel_preserves_opaque_and_clears_transparent_rgb() {
        assert_eq!(premultiply_channel(231, 255), 231);
        assert_eq!(premultiply_channel(231, 0), 0);
        assert_eq!(premultiply_channel(128, 128), 64);
    }

    #[test]
    fn transparent_pixels_are_premultiplied_before_resize() {
        let mut image = image::RgbaImage::from_vec(
            2,
            1,
            vec![255, 0, 0, 0, 100, 50, 25, 128],
        )
        .expect("test image dimensions match pixel data");
        premultiply_rgba(&mut image);
        assert_eq!(image.get_pixel(0, 0).0, [0, 0, 0, 0]);
        assert_eq!(image.get_pixel(1, 0).0, [50, 25, 13, 128]);
    }

    #[test]
    fn resized_premultiplied_pixels_cannot_contain_hidden_rgb() {
        let mut image = image::RgbaImage::from_vec(2, 1, vec![200, 100, 50, 0, 100, 60, 20, 40])
            .expect("test image dimensions match pixel data");
        clamp_premultiplied_rgba(&mut image);
        assert_eq!(image.get_pixel(0, 0).0, [0, 0, 0, 0]);
        assert_eq!(image.get_pixel(1, 0).0, [40, 40, 20, 40]);
    }
}
