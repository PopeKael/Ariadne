import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import native_comfy_entry


class LoaderTests(unittest.TestCase):
    def test_wan_filename_is_matched_case_insensitively(self):
        tensor = Mock()
        tensor.dtype = 'float32'
        tensor.reshape.return_value = tensor
        tensor.clone.return_value = tensor
        torch = SimpleNamespace(frombuffer=Mock(return_value=tensor), float16='float16', bfloat16='bfloat16')
        original = Mock(return_value='original')
        module = SimpleNamespace(load_torch_file=original, _TYPES={'F16': 'float16'})
        native_comfy_entry.install_loader(module)
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, {'torch': torch}), patch.object(native_comfy_entry, 'require_commit_headroom'):
            path = Path(directory) / 'wan2.2_ti2v_5B_fp16.safetensors'
            header = json.dumps({'weight': {'dtype': 'F16', 'shape': [2], 'data_offsets': [0, 4]}}).encode()
            path.write_bytes(struct.pack('<Q', len(header)) + header + b'1234')
            weights = module.load_torch_file(str(path))
            self.assertIs(weights['weight'], tensor)
            torch.frombuffer.assert_called_once()
            original.assert_not_called()
            self.assertEqual(module.load_torch_file('other.safetensors'), 'original')


if __name__ == '__main__':
    unittest.main()
