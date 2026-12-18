"""Run ComfyUI with an owned-buffer loader for the Windows Wan 5B weights.

Windows mmap loading of this file has faulted in torch storage access. Install
the override after ComfyUI imports its utilities, preserving normal startup order.
"""
import importlib.abc
import importlib.machinery
import json
import os
import runpy
import struct
import sys

MODEL = 'wan2.2_ti2v_5b_fp16.safetensors'.lower()


def require_commit_headroom():
    """Leave room for the loaded weights and ComfyUI's model construction."""
    if os.name != 'nt':
        return
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [('length', wintypes.DWORD), ('load', wintypes.DWORD)] + [
            (name, ctypes.c_ulonglong) for name in ('total_phys', 'avail_phys', 'total_page',
                'avail_page', 'total_virtual', 'avail_virtual', 'avail_extended')]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise RuntimeError('Cannot verify Windows memory headroom for Wan.')
    if status.avail_page < 22 * 1024**3:
        raise RuntimeError(f'Wan 5B loading requires 22 GiB of available Windows commit capacity; '
                           f'{status.avail_page / 1024**3:.1f} GiB available.')


def install_loader(module):
    original = module.load_torch_file

    def load_torch_file(ckpt, safe_load=False, device=None, return_metadata=False):
        if os.path.basename(ckpt).lower() != MODEL:
            return original(ckpt, safe_load=safe_load, device=device, return_metadata=return_metadata)
        import torch
        require_commit_headroom()
        print('Ariadne: loading Wan 5B weights into owned CPU buffers.', flush=True)
        with open(ckpt, 'rb') as source:
            size = struct.unpack('<Q', source.read(8))[0]
            if size > 100 * 1024 * 1024:
                raise ValueError('Invalid safetensors header size.')
            header = json.loads(source.read(size))
            tensors = {}
            for name, info in header.items():
                if name == '__metadata__':
                    continue
                start, end = info['data_offsets']
                dtype = module._TYPES[info['dtype']]
                if start == end:
                    tensor = torch.empty(info['shape'], dtype=dtype)
                else:
                    source.seek(8 + size + start)
                    buffer = bytearray(end - start)
                    if source.readinto(buffer) != len(buffer):
                        raise EOFError('Incomplete safetensors tensor.')
                    # Give Torch owned storage before handing tensors to the
                    # Windows GPU backend.
                    tensor = torch.frombuffer(buffer, dtype=dtype).reshape(info['shape']).clone()
                tensors[name] = tensor.to(device) if device is not None else tensor
        return (tensors, header.get('__metadata__', {})) if return_metadata else tensors

    module.load_torch_file = load_torch_file


class UtilitiesLoader(importlib.abc.Loader):
    def __init__(self, loader, install):
        self.loader = loader
        self.install = install

    def create_module(self, spec):
        return self.loader.create_module(spec)

    def exec_module(self, module):
        self.loader.exec_module(module)
        self.install(module)


class UtilitiesFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        installers = {'comfy.utils': install_loader}
        if fullname not in installers:
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec and spec.loader:
            spec.loader = UtilitiesLoader(spec.loader, installers[fullname])
        return spec


if __name__ == '__main__':
    sys.path.insert(0, os.getcwd())
    # Older Host builds supplied this flag before the video loader was introduced.
    if '--disable-dynamic-vram' in sys.argv:
        sys.argv.remove('--disable-dynamic-vram')
    sys.meta_path.insert(0, UtilitiesFinder())
    runpy.run_path(os.path.join(os.getcwd(), 'main.py'), run_name='__main__')
