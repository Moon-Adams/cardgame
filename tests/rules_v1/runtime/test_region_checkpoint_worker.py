"""PLAN 85 第 3 步：worker 的 `freezeRegionCheckpoint` / `viewRegionCheckpoint` 门。

重点验**严格拒绝额外业务覆盖参数**（PLAN 原文：严格拒额外
candidate/values/records/definition/quota），以及 view 只取本会话检查点。

用 `handle(manager, line)` 直接走真实分派；会话用真实夹具建（author 模式）。
"""

from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from region_event_session import RegionEventSessionManager  # noqa: E402
from region_event_worker import handle  # noqa: E402

FIXTURE = pathlib.Path("reports/deepseek/_fixture_r202_batch.json")


def open_session(manager):
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return manager.open({
        "package": doc,
        "setup": {"regions": [{"id": "table", "members": ["a", "b", "c"]}]},
        "entries": [{"eventId": "ev1"}],
        "planSource": "author",
    })


def ask(manager, message):
    return handle(manager, json.dumps(message, ensure_ascii=False))


def step_once(manager, session_id, command_id="w-step-1"):
    """worker 的 operation 就是 `step` 本身（不是包一层 `command`）。"""
    return ask(manager, {"operation": "step", "sessionId": session_id,
                         "commandId": command_id, "args": {}})


class FreezeDispatchTest(unittest.TestCase):
    def setUp(self):
        self.manager = RegionEventSessionManager()
        opened = open_session(self.manager)
        self.assertTrue(opened.get("ok"), opened)
        self.session_id = opened["sessionId"]
        # 队列结清（step 一次）
        step_once(self.manager, self.session_id)

    def test_freeze_and_view_roundtrip(self):
        out = ask(self.manager, {
            "operation": "freezeRegionCheckpoint",
            "sessionId": self.session_id,
            "commandId": "w-freeze-1",
            "args": {},
        })
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out["status"], "frozen")
        checkpoint_id = out["checkpoint"]["checkpointId"]
        self.assertEqual(out["checkpoint"]["protocolVersion"],
                         "region-checkpoint/1")

        # 查看单条
        view = ask(self.manager, {
            "operation": "viewRegionCheckpoint",
            "sessionId": self.session_id,
            "args": {"checkpointId": checkpoint_id},
        })
        self.assertTrue(view.get("ok"), view)
        self.assertEqual(view["checkpoint"]["checkpointId"], checkpoint_id)

        # 查看列表（args 空）
        listing = ask(self.manager, {
            "operation": "viewRegionCheckpoint",
            "sessionId": self.session_id,
            "args": {},
        })
        self.assertTrue(listing.get("ok"), listing)
        self.assertEqual(len(listing["checkpoints"]), 1)

    def test_freeze_requires_command_id(self):
        out = ask(self.manager, {
            "operation": "freezeRegionCheckpoint",
            "sessionId": self.session_id,
            "args": {},
        })
        self.assertFalse(out.get("ok"))
        self.assertIn("commandId", json.dumps(out, ensure_ascii=False))

    def test_freeze_requires_empty_args(self):
        out = ask(self.manager, {
            "operation": "freezeRegionCheckpoint",
            "sessionId": self.session_id,
            "commandId": "w-freeze-bad",
            "args": {"keys": []},
        })
        self.assertFalse(out.get("ok"))

    def test_freeze_rejects_overrides(self):
        """**严格拒**额外业务覆盖参数。"""
        for forbidden in ("candidate", "candidates", "values", "records",
                          "definition", "quota", "keys", "entries"):
            message = {
                "operation": "freezeRegionCheckpoint",
                "sessionId": self.session_id,
                "commandId": "w-freeze-x",
                "args": {},
                forbidden: [],
            }
            out = ask(self.manager, message)
            self.assertFalse(out.get("ok"), f"{forbidden} 应被拒：{out}")

    def test_view_rejects_extra_args(self):
        for extra in ("values", "records", "candidates"):
            out = ask(self.manager, {
                "operation": "viewRegionCheckpoint",
                "sessionId": self.session_id,
                "args": {"checkpointId": "", extra: []},
            })
            self.assertFalse(out.get("ok"), f"args.{extra} 应被拒")

    def test_view_rejects_top_level_overrides(self):
        for forbidden in ("candidates", "values", "records", "definition", "quota"):
            out = ask(self.manager, {
                "operation": "viewRegionCheckpoint",
                "sessionId": self.session_id,
                "args": {},
                forbidden: [],
            })
            self.assertFalse(out.get("ok"), f"{forbidden} 应被拒")

    def test_view_unknown_checkpoint(self):
        out = ask(self.manager, {
            "operation": "viewRegionCheckpoint",
            "sessionId": self.session_id,
            "args": {"checkpointId": "ck-nope"},
        })
        self.assertFalse(out.get("ok"))

    def test_unknown_session(self):
        for operation, extra in (("freezeRegionCheckpoint", {"commandId": "c1"}),
                                 ("viewRegionCheckpoint", {})):
            out = ask(self.manager, {
                "operation": operation,
                "sessionId": "rs-nope",
                "args": {},
                **extra,
            })
            self.assertFalse(out.get("ok"), operation)


class FreezeNotDrainedTest(unittest.TestCase):
    def test_queue_not_drained_is_reported(self):
        """open 后队列未结清 → worker 透出 `queue_not_drained`，不当成成功。"""
        manager = RegionEventSessionManager()
        opened = open_session(manager)
        session_id = opened["sessionId"]
        out = ask(manager, {
            "operation": "freezeRegionCheckpoint",
            "sessionId": session_id,
            "commandId": "w-freeze-1",
            "args": {},
        })
        self.assertFalse(out.get("ok"), out)
        text = json.dumps(out, ensure_ascii=False)
        self.assertIn("queue_not_drained", text)

    def test_experiment_session_is_rejected(self):
        manager = RegionEventSessionManager()
        doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
        opened = manager.open({
            "package": doc,
            "setup": {"regions": [{"id": "table", "members": ["a", "b", "c"]}]},
            "entries": [{"eventId": "ev1", "paymentInvocationIds": ["pay1"],
                         "resultInvocationIds": []}],
            "planSource": "experiment",
        })
        session_id = opened["sessionId"]
        out = ask(manager, {
            "operation": "freezeRegionCheckpoint",
            "sessionId": session_id,
            "commandId": "w-freeze-1",
            "args": {},
        })
        self.assertFalse(out.get("ok"), out)
        self.assertIn("author_mode_required", json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
