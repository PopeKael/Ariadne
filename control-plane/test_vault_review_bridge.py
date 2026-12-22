import unittest
from unittest.mock import patch

import vault_review_bridge as bridge


class ReviewBridgeTests(unittest.TestCase):
    def test_rejects_invalid_input(self):
        for key, action in [("../source", "archive"), ("a" * 64, "delete")]:
            with self.assertRaises(ValueError):
                bridge.start((), key, action)

    def test_list_cache_and_invalidation(self):
        bridge.invalidate()
        with patch.object(bridge, "read", return_value=[{"key": "a"}]) as read:
            self.assertEqual(bridge.listing(()), [{"key": "a"}])
            bridge.listing(())
            self.assertEqual(read.call_count, 1)
            bridge.invalidate()
            bridge.listing(())
            self.assertEqual(read.call_count, 2)
        bridge.invalidate()


if __name__ == "__main__":
    unittest.main()
