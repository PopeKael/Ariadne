"""Best-effort Windows process-tree counters for slow media startups."""
import ctypes
from ctypes import wintypes as w
import os


def process_tree_sample(root_pid):
    if os.name != 'nt' or not root_pid:
        return {}
    try:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)

        class Entry(ctypes.Structure):
            _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD),
                        ('heap', ctypes.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                        ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD),
                        ('name', w.WCHAR * 260)]

        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in
                        ('read_ops', 'write_ops', 'other_ops', 'read_bytes', 'write_bytes', 'other_bytes')]

        kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
        kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
        kernel.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
        kernel.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
        kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        kernel.OpenProcess.restype = w.HANDLE
        kernel.CloseHandle.argtypes = [w.HANDLE]
        kernel.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
        kernel.GetProcessIoCounters.argtypes = [w.HANDLE, ctypes.POINTER(IO)]
        snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
        if snapshot == ctypes.c_void_p(-1).value:
            return {}
        parents = {}
        try:
            entry = Entry()
            entry.size = ctypes.sizeof(entry)
            more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                parents[entry.pid] = entry.parent
                more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel.CloseHandle(snapshot)
        pids = {root_pid}
        while True:
            children = {pid for pid, parent in parents.items() if parent in pids}
            if children <= pids:
                break
            pids.update(children)
        rows = []
        for pid in sorted(pids):
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                continue
            try:
                times = [w.FILETIME() for _ in range(4)]
                io = IO()
                row = {'pid': pid}
                if kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                    ticks = lambda t: (t.dwHighDateTime << 32) | t.dwLowDateTime
                    row['cpu_seconds'] = round((ticks(times[2]) + ticks(times[3])) / 10_000_000, 3)
                if kernel.GetProcessIoCounters(handle, ctypes.byref(io)):
                    row.update(read_bytes=io.read_bytes, write_bytes=io.write_bytes)
                rows.append(row)
            finally:
                kernel.CloseHandle(handle)
        return {'processes': rows}
    except (OSError, AttributeError, ValueError):
        return {}
