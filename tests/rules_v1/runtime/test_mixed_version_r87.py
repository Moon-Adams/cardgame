"""87/C286：`schemaVersion` 与 `semanticVersion` **独立**时的文档必须仍然可用。

AUTHOR01 的改法是「0.2.9 上填合法步数 → 一次把 `schemaVersion` 写成 0.2.11，
但 **`semanticVersion` 保持原值**」。这会产出**两版本字段不一致**的文档。

这是一次有风险的决定，所以这里把它**两头都钉住**：
- 这种混合文档必须能**校验通过**（否则作者保存的文件打不开）；
- 必须能**编译**、能**开作者会话**，且预算与语义版本都按原样带过去。
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from compile_run_driver import build_package  # noqa: E402
from region_event_session import RegionEventSessionManager  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import export_compiled  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
CYCLE = ROOT / "reports/deepseek/rework-round644/r86-cycle-author.json"
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _mixed_document() -> dict:
    """模拟 `applyAutoChainStepLimit` 在 0.2.9 上一次应用后的结果。"""
    document = json.loads(CYCLE.read_text(encoding="utf-8"))
    document["schemaVersion"] = "0.2.11"      # 格式被一次写好
    document["autoChainStepLimit"] = 1
    # **semanticVersion 保持 0.2.9**（C286 要求两者独立）
    return document


class TestMixedVersionDocumentStaysUsable(unittest.TestCase):

    def test_mixed_document_compiles(self):
        compiled, diagnostics = compile_package(
            build_package(_mixed_document()),
            json.loads(CATALOG.read_text(encoding="utf-8")), {})
        self.assertEqual(
            [(getattr(d, "code", ""), str(getattr(d, "message", ""))[:60])
             for d in diagnostics], [],
            "两版本字段不一致不该让编译失败")
        self.assertIsNotNone(compiled)
        payload = export_compiled(compiled)
        self.assertEqual(payload["schemaVersion"], "0.2.11")
        self.assertEqual(payload["semanticVersion"], "0.2.9",
                         "语义版本要按原样带过去，不被格式版本覆盖")
        self.assertEqual(payload["autoChainStepLimit"], 1)

    def test_mixed_document_opens_author_session(self):
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": _mixed_document(), "planSource": "author",
            "entries": [{"eventId": "ev1", "payment": [], "result": []}],
            "selections": [],
        })
        self.assertTrue(opened.get("ok"),
                        f"混合版本文档必须能开会话：{opened.get('error')}")

    def test_scheduler_reads_budget_from_mixed_document(self):
        from rules_v1.runtime.region_scheduler import limit_of
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": _mixed_document(), "planSource": "author",
            "entries": [{"eventId": "ev1", "payment": [], "result": []}],
            "selections": [],
        })
        session = manager.sessions[opened["sessionId"]]
        self.assertEqual(limit_of(session.runtime.compiled), 1,
                         "调度上限要来自本局编译产物（=1，不是缺省 1000）")

    def test_consistent_document_is_unaffected(self):
        """两版本一致的文档行为不变（不是只有混合文档能跑）。"""
        document = json.loads(CYCLE.read_text(encoding="utf-8"))
        document["schemaVersion"] = "0.2.11"
        document["semanticVersion"] = "0.2.11"
        document["autoChainStepLimit"] = 3
        compiled, diagnostics = compile_package(
            build_package(document),
            json.loads(CATALOG.read_text(encoding="utf-8")), {})
        self.assertEqual(diagnostics, [])
        self.assertEqual(export_compiled(compiled)["semanticVersion"], "0.2.11")


if __name__ == "__main__":
    unittest.main()
