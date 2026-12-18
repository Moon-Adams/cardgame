"""TASK-03 附着无环测试。"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain import attach as at


class TestAttachNoCycle(unittest.TestCase):
    def test_attach_and_chain(self):
        a = at.attach({}, "marker1", "host1")
        self.assertEqual(a["marker1"], "host1")
        self.assertEqual(at.attachment_chain(a, "marker1"), ["marker1", "host1"])

    def test_chain_depth(self):
        a = at.attach({}, "m", "h1")
        a = at.attach(a, "h1", "h2")
        self.assertEqual(at.attachment_chain(a, "m"), ["m", "h1", "h2"])

    def test_self_attach_rejected(self):
        with self.assertRaises(BusinessFailure):
            at.attach({}, "m", "m")

    def test_cycle_rejected(self):
        a = at.attach({}, "h1", "h2")
        a = at.attach(a, "h2", "h3")
        with self.assertRaises(BusinessFailure):
            at.attach(a, "h3", "h1")

    def test_reattach(self):
        a = at.attach({}, "m", "h1")
        a = at.reattach(a, "m", "h2")
        self.assertEqual(a["m"], "h2")


if __name__ == "__main__":
    unittest.main()
