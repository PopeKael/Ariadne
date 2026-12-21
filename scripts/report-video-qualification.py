"""Render a Markdown report from a DEV Video Studio qualification record."""
import argparse
import json
from pathlib import Path

GIB = 1024 ** 3


def gib(value):
    return f"{value / GIB:.2f}" if value is not None else "—"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("record", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = json.loads(args.record.read_text(encoding="utf-8"))
    lines = [
        "# Video Studio hardware qualification",
        "",
        f"Started {data['started_utc']}. Finished {data.get('finished_utc', 'still running')}.",
        "",
        "RX 7800 XT, DEV Wan 2.2 A14B Q4_K_M / LightX2V. Hardware verified means the",
        "specific generated configuration completed, its output matched the requested",
        "dimensions, frames and FPS, and FFmpeg decoded it. It does not establish",
        "visual acceptance or compatibility at other frame counts.",
        "",
        "Dedicated and shared peaks are sampled system-wide WDDM adapter totals in GiB.",
        "Times include the request, generation, output processing and decode verification.",
        "A cancellation has no output. Its verification covers stop, release and restart.",
        "",
        "| Case | Generation | Output | Frames / fps | Status | Dedicated | Shared | Seconds | Notes |",
        "|---|---|---|---|---|---:|---:|---:|---|",
    ]
    for case in data["cases"]:
        plan = case["plan"]
        notes = case["conditioning"]
        if case["status"] == "Not tested":
            notes += "; not reached before qualification stopped"
        if case.get("cancelled"):
            notes += "; cancelled, restart " + ("verified" if case.get("restart_verified") else "unverified")
        if case.get("failure"):
            notes += "; " + case["failure"].replace("|", "/").replace("\n", " ")
        output = f"{plan['output_width']}×{plan['output_height']}"
        if case.get("cancelled"):
            output = "none"
        lines.append(f"| {case['name']} | {plan['width']}×{plan['height']} | {output} | "
                     f"{case['frames']} / {case['fps']} | {case['status']} | "
                     f"{gib(case.get('peak_dedicated_bytes'))} | {gib(case.get('peak_shared_bytes'))} | "
                     f"{case.get('seconds', '—')} | {notes} |")
    lines += [
        "",
        "## Lifecycle and limitations",
        "",
        f"- Host process stopped: {data.get('process_stopped', False)}.",
        f"- GPU lease released: {data.get('lease_released', False)}.",
        f"- Final unload verification: {'passed' if data.get('unload_verification') else 'not recorded'}.",
        f"- Retained models between cases in final batch: {data.get('retain_between_cases', False)}.",
        f"- Stop reason: {data.get('stop_reason', 'none')}.",
        f"- Cleanup error: {data.get('cleanup_error') or data.get('unload_error') or 'none'}.",
        "- The initial restart raced with listener teardown. The resumed run verified recovery.",
        "- Runtime samples and generated files remain in the ignored qualification directory.",
        "- No RUN deployment or GPU testing of unlisted configurations was performed.",
        "",
    ]
    args.output.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
