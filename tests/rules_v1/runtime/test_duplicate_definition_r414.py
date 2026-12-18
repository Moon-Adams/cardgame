"""QA-EC89-CARDREF01 · 315 补漏：**编译器侧**也要拒同名定义。

## 缺口与修法

R412 在**编辑器**（`applyCardInstances`）核了「唯一 / kind 是 material / 有声明字段」。
但编辑器只挡得住"从页面写进去"的那条路 —— 一份从别处来的工程
（旧版本导出、别人手改）**不经过编辑器**就直接编译/建局。

实测（0.2.5 原例）：

| 输入 | 编译器（修前） |
| --- | --- |
| 实例指向非 material（`table` 带 `cardAttributes`） | 拒绝（R403 加的那条） |
| **同名多定义**（复制一份 `playingCard`） | **无诊断，放行** |
| 同名多定义 + 实例引用它 | **无诊断，放行** |

于是同一份工程出现"**编辑器拒绝、试玩却能跑**"；更糟的是 `material_ids` 是 `Set`，
重复 id 直接合并成一个，**"这个 id 到底指哪条定义"取决于遍历顺序**。

已在 `_check_cards` 里加定义 id 唯一性检查（`COMPILE-011`，路径 `definitions[i].id`）。
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from rules_v1.compiler import compile_package  # noqa: E402
from compile_run_driver import build_package  # noqa: E402
from region_event_session import _method_catalog  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "reports/codex/TASK-00-15/20261201-round314/download.json"


def _clean() -> dict:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def _compile(document: dict):
    package = build_package(document)
    compiled, diagnostics = compile_package(
        package, _method_catalog(package.schemaVersion), {})
    return compiled, diagnostics


def _messages(diagnostics) -> list[str]:
    return [str(getattr(one, "message", one)) for one in diagnostics]


class TestDuplicateDefinitionIdsAreRejected(unittest.TestCase):
    """定义 id 重复必须在编译器侧被拒 —— 与编辑器的判据对齐。"""

    def setUp(self):
        if not SAMPLE.exists():
            raise unittest.SkipTest("缺 C314 原例工程")

    def test_clean_project_compiles(self):
        """先确认原例本身能编译，否则下面的拒绝说明不了任何事。"""
        _compiled, diagnostics = _compile(_clean())
        self.assertEqual(_messages(diagnostics), [], "原例应当无诊断")

    def test_duplicated_definition_id_is_rejected(self):
        """**本轮修的那格**：复制一份 `playingCard` → 必须报重复。"""
        document = _clean()
        playing = next(one for one in document["definitions"]
                       if one["id"] == "playingCard")
        document["definitions"] = [
            *document["definitions"], json.loads(json.dumps(playing))]
        _compiled, diagnostics = _compile(document)
        messages = " ".join(_messages(diagnostics))
        self.assertTrue(messages, "同名定义应当被拒绝，实际通过了")
        self.assertIn("playingCard", messages,
                      f"诊断要说清是哪个 id 重复：{messages}")
        self.assertIn("重复", messages, f"要说清是重复：{messages}")

    def test_duplicated_id_also_rejected_when_instance_references_it(self):
        """**带实例引用时同样要拒** —— 这正是"试玩却能跑"的那一格。"""
        document = _clean()
        playing = next(one for one in document["definitions"]
                       if one["id"] == "playingCard")
        document["definitions"] = [
            *document["definitions"], json.loads(json.dumps(playing))]
        cards = (document.get("initialSetup") or {}).get("cards") or []
        document["initialSetup"]["cards"] = [
            *cards, {"id": "third", "definitionId": "playingCard",
                     "values": {}}]
        _compiled, diagnostics = _compile(document)
        messages = " ".join(_messages(diagnostics))
        self.assertTrue(messages, "同名定义 + 实例引用应当被拒绝")
        self.assertIn("playingCard", messages, f"{messages}")

    def test_definition_with_conflicting_kinds_is_rejected(self):
        """**反向保险**：同一 id 既是 material 又是 region，也必须拒。

        那种输入会让 `material_ids` 的判定取决于遍历顺序 ——
        "实例能不能建"变成运气问题。
        """
        document = _clean()
        document["definitions"] = [
            *document["definitions"],
            {"id": "playingCard", "kind": "region"}]
        _compiled, diagnostics = _compile(document)
        messages = " ".join(_messages(diagnostics))
        self.assertTrue(messages, "同 id 不同 kind 应当被拒绝")
        self.assertIn("playingCard", messages, f"{messages}")

    def test_independent_definitions_still_compile(self):
        """**对照**：加一条 id 不同的定义仍能编译（别把正常情形卡住）。"""
        document = _clean()
        document["definitions"] = [
            *document["definitions"],
            {"id": "anotherCard", "kind": "material",
             "body": {"cardAttributes": {
                 "rank": {"type": "integer", "default": 3}}}}]
        _compiled, diagnostics = _compile(document)
        self.assertEqual(_messages(diagnostics), [],
                         f"新加一条独立定义不该有诊断：{_messages(diagnostics)}")


if __name__ == "__main__":
    unittest.main()
