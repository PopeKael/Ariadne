"""Read local Ariadne traces and report the most recent core restart."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import time


def rows(path):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    result = []
    for line in lines:
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                result.append(value)
        except ValueError:
            pass  # A writer may still be appending its last line.
    return result


def wall_ms(row):
    if isinstance(row.get("wall_time_unix_ms"), (int, float)):
        return row["wall_time_unix_ms"]
    try:
        return datetime.fromisoformat(row["timestamp"]).timestamp() * 1000
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def restart_report(base):
    candidates = []
    for path in (base / "startup").glob("*/host.jsonl"):
        for row in rows(path):
            if row.get("phase") == "core_spawn_end" and wall_ms(row) is not None:
                candidates.append((wall_ms(row), path.parent, row))
    if not candidates:
        return ["No Host core-spawn trace found."]
    candidates.sort(key=lambda entry: entry[0])
    spawn_time, folder, spawned = candidates[-1]
    pid = spawned.get("detail", {}).get("pid")
    host = rows(folder / "host.jsonl")
    ready = next((r for r in host if r.get("phase") == "core_ready"
                  and r.get("detail", {}).get("pid") == pid
                  and (wall_ms(r) or 0) >= spawn_time), None)
    previous = next((entry for entry in reversed(candidates[:-1])
                     if entry[1] == folder), None)
    request = None
    try:
        for line in (base / "host.log").read_text(encoding="utf-8").splitlines():
            match = re.match(r"\[(\d+\.\d+)\] restart requested\s*$", line)
            if match:
                stamp = float(match[1]) * 1000
                if (previous is None or stamp > previous[0]) and stamp <= spawn_time:
                    request = stamp
    except OSError:
        pass
    result = [f"Run {folder.name}; new core PID {pid}"]
    if request is not None:
        result.append(f"Host restart request to new spawn: {(spawn_time-request)/1000:.3f} s")
    else:
        result.append("Host restart request unavailable; this may be an initial start or an older log.")
    if ready and request is not None:
        result.append(f"Host restart request to core ready: {(wall_ms(ready)-request)/1000:.3f} s")
    elif not ready:
        result.append("Core readiness not yet recorded.")
    core_rows = {}
    for path in folder.glob("core-*.jsonl"):
        data = rows(path)
        if data:
            core_rows[data[0].get("pid")] = data
    if previous:
        old_pid = previous[2].get("detail", {}).get("pid")
        old = core_rows.get(old_pid, [])
        finished = next((r for r in reversed(old) if r.get("phase") == "shutdown_finished"), None)
        if finished:
            detail = finished.get("detail", {})
            result.append(f"Previous core shutdown: {detail.get('duration_ms', 0)/1000:.3f} s; state {detail.get('state')}")
            requested = next((r for r in reversed(old) if r.get("phase") == "shutdown_requested"), None)
            if requested and wall_ms(requested) is not None and ready:
                result.append(f"Core shutdown request to new core ready: {(wall_ms(ready)-wall_ms(requested))/1000:.3f} s")
            if wall_ms(finished) is not None:
                result.append(f"Shutdown finished to new spawn: {(spawn_time-wall_ms(finished))/1000:.3f} s")
            stages = [r for r in old if r.get("phase", "").startswith("shutdown_")
                      and r.get("phase", "").endswith("_end")]
            for row in sorted(stages, key=lambda r: r.get("detail", {}).get("duration_ms", 0), reverse=True):
                result.append(f"  {row['phase']}: {row.get('detail', {}).get('duration_ms', 0):.1f} ms ({row.get('status')})")
        else:
            result.append("Previous core has no completed shutdown trace; shutdown duration is unverified.")
    current = core_rows.get(pid, [])
    for row in current:
        phase = row.get("phase", "")
        if phase.startswith("startup_") and phase.endswith("_end"):
            result.append(f"  {phase}: {row.get('detail', {}).get('duration_ms', 0):.1f} ms ({row.get('status')})")
    if not current:
        result.append("New core trace unavailable.")
    else:
        stopping = next((r for r in reversed(current) if r.get("phase") == "shutdown_requested"), None)
        stopped = any(r.get("phase") == "shutdown_finished" for r in current)
        if stopping and not stopped and wall_ms(stopping) is not None:
            result.append(f"Current core shutdown in progress or incomplete for {(time.time()*1000-wall_ms(stopping))/1000:.1f} s.")
        rendered = next((r for r in current if r.get("phase") == "ui_rendered"), None)
        if rendered and request is not None and wall_ms(rendered) is not None:
            result.append(f"Host restart request to browser render: {(wall_ms(rendered)-request)/1000:.3f} s")
        elif not rendered:
            result.append("Browser render not recorded for this core.")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Ariadne")
    args = parser.parse_args()
    print("\n".join(restart_report(args.base)))
