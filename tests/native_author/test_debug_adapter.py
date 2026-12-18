"""M033 作者编译与开局（M033-DEBUG-C464）。

两条具名：

1. **从已验的 M032 游戏包经 Qt 装配/调试入口编译并开局，读取会话和身份；
   坏字段定位且保留最近成功身份**；
2. **通过真实 Node/JSONL 桥复核 C343 全字段 open，验证 LocationRef、集合及
   显式 null 的投影**。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_debug_adapter
```
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import debug_adapter as da       # noqa: E402
from native_author import game_export as ge         # noqa: E402
from native_author import rules_assembly as ra       # noqa: E402

CATALOG = ROOT / "packages" / "contracts" / "schema" / "rules-v1" / \
    "0.2.9" / "method-catalog.json"


def catalog() -> dict:
    return json.loads(CATALOG.read_bytes())


def assembled() -> dict:
    """M032 已验的那份完整装配文档。"""
    result = ra.assemble_project(ra.load_sample_project(),
                                 include_dependencies=True)
    if not result.ok:
        raise AssertionError(result.diagnostics)
    return result.document


def exported_game_package() -> dict:
    """按 M032 的导出路径生成**已校验**的游戏包（无素材 → 原作者 JSON）。"""
    project = ra.load_sample_project()
    assembly = ra.assemble_project(project, include_dependencies=True)
    checked = ge.CheckedExport(ge.project_digest(project), assembly)
    directory = Path(os.environ.get("TEMP", ".")) / "m033exp"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "游戏包.json"
    result = ge.export_game(project, target, checked)
    if not result.ok:
        raise AssertionError(result.diagnostics)
    return json.loads(target.read_text(encoding="utf-8"))


class AdapterTests(unittest.TestCase):
    """模型层：编译 + 真实开局 + 坏字段定位。"""

    def test_compiles_and_opens_real_session(self) -> None:
        result = da.compile_and_start({"document": assembled()},
                                      generation="g1",
                                      method_catalog=catalog())
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.stage, "open")
        self.assertEqual(result.generation, "g1")
        session = result.session or {}
        self.assertTrue(session.get("ok"))
        self.assertIn("matchId", session, "真实会话要有 matchId")
        self.assertIn("flowStates", session)
        self.assertIsNotNone(result.compiled)
        self.assertIn("flows", result.compiled)

    def test_reads_identity(self) -> None:
        result = da.compile_and_start({"document": assembled()},
                                      method_catalog=catalog())
        identity = result.identity or {}
        self.assertEqual(identity.get("flowId"), "main")
        self.assertIn("main", identity.get("flows") or [])

    def test_accepts_exported_container_shape(self) -> None:
        """`cardgame-project` 容器（带 document）也能读。"""
        container = {"format": "cardgame-project", "formatVersion": "1.0.0",
                     "document": assembled(), "files": []}
        result = da.compile_and_start(container, method_catalog=catalog())
        self.assertTrue(result.ok, result.diagnostics)

    def test_bad_field_reports_author_source(self) -> None:
        """缺方法目录 → 编译诊断带来源定位，不开局。

        `serialize_diagnostic` 把定位放在**嵌套的 `source`** 里
        （`definitionId` / `fieldPath` / `nodePath`），不是顶层键。
        """
        result = da.compile_and_start({"document": assembled()})
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "compile")
        self.assertIsNone(result.session, "失败不开局")
        first = result.diagnostics[0]
        self.assertIn("source", first)
        source = first["source"]
        self.assertIsInstance(source, dict)
        self.assertIn("fieldPath", source, "定位在 source 里")
        self.assertTrue(source.get("fieldPath"), "fieldPath 要有值")
        self.assertTrue(result.first_source())

    def test_missing_document_reports(self) -> None:
        result = da.compile_and_start({"format": "cardgame-project"})
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "package")
        self.assertIn("$.document", str(result.diagnostics[0].get("source")))

    def test_keep_last_success_on_failure(self) -> None:
        """失败时**保留上一成功身份**（不清空）。"""
        good = da.compile_and_start({"document": assembled()},
                                    generation="g-good",
                                    method_catalog=catalog())
        self.assertTrue(good.ok)
        bad = da.compile_and_start({"document": assembled()},
                                   generation="g-bad")
        self.assertFalse(bad.ok)
        kept = da.keep_last_success(good, bad)
        self.assertFalse(kept.ok, "本次仍然失败")
        self.assertEqual(kept.identity, good.identity, "身份沿用上一次")
        # C469：代次保留**本次**的——失败后页面要显示本次选的包，
        # 不能被 keep_last_success 盖成旧代次；上次成功另挂 last_success。
        self.assertEqual(kept.generation, "g-bad")
        self.assertIs(getattr(kept, "last_success", None), good)
        self.assertEqual((kept.last_success or good).generation, "g-good")

    def test_keep_last_success_passes_through_on_success(self) -> None:
        first = da.compile_and_start({"document": assembled()},
                                     generation="g1",
                                     method_catalog=catalog())
        second = da.compile_and_start({"document": assembled()},
                                      generation="g2",
                                      method_catalog=catalog())
        kept = da.keep_last_success(first, second)
        self.assertTrue(kept.ok)
        self.assertEqual(kept.generation, "g2", "成功就用新的")




# 窗口入口与 worker/桥的验证分别在 `test_rules_window_debug.py` 与
# `tests/rules_v1/runtime/test_region_event_worker.py`；
# 本文件只保留**模型层**（`debug_adapter` 本身），避免同一能力测两遍。


if __name__ == "__main__":
    unittest.main()
