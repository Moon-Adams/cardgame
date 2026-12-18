"""M005-REF-START-C500 已签引用值进入开局的一条贯通例。

具名：*按 C500 只跑保存重开、快照导入、真实编译和开局实例读值的一条贯通例。*

链条（每一步都用真实入口，不用作者包读回或"编译成功"代替初态）：

1. 用已签 `material_refs.edit_reference` 在**内嵌物料包副本**上配置
   `home = boardB/port`、`berth = [boardA/port, boardB/port]`；
2. 原生 `save_material_package` 真落盘，`read_material_package` 重开核对；
3. `rules_document.import_material_snapshot` 把这份物料导入规则工程；
4. `rules_assembly.inspect_initial_state` 走真实
   `build_package → compile_package(0.2.9) → initialize_match`；
5. 用**已放进开局的卡牌实例** `left`（`definitionId=black`）核对
   `summary["cards"]` 里的 `home` 双键与 `berth` 集合顺序。

`sys.path` 必须含**工程根**：`inspect_initial_state` 内部
`from tools.compile_run_driver import build_package`，只加 `python/` 与
`tools/` 解析不到 `tools.compile_run_driver`（命名空间包按根目录找）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_ref_assembly
```
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# **必须**含 ROOT：inspect_initial_state 要 `from tools.compile_run_driver import ...`
sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md          # noqa: E402
from native_author import material_refs as mr              # noqa: E402
from native_author import rules_assembly as ra             # noqa: E402
from native_author import rules_document as rd             # noqa: E402

CARD_DEFINITION = "black"
CARD_INSTANCE = "left"      # `right` 有实例覆盖，`left` 用定义默认


def location(map_id: str, location_id: str) -> dict:
    return {"mapId": map_id, "locationId": location_id}


def embedded_material_package(project: dict) -> dict:
    """取出工程内嵌的物料**快照**并转成可保存的物料包。

    `materialImports[0]` 是**快照片段**（只有 packageId/revision/materials…，
    没有 `format`），直接交给 `save_material_package` 会被判"未知格式"。
    用既有 `rules_document._snapshot_as_package` 补出正式包外壳。

    内容变了必须**提升 revision**：同 revision 内容不同时，
    快照导入/更新都会如实拒绝「不做隐式替换」。
    """
    imports = project.get("materialImports") or []
    if not imports:
        raise AssertionError("样例工程没有 materialImports")
    package = rd._snapshot_as_package(copy.deepcopy(imports[0]), "1.1.0")
    package["revision"] = int(package.get("revision") or 0) + 1
    return package


def embedded_import_id(project: dict) -> str:
    imports = project.get("materialImports") or [{}]
    return str(imports[0].get("importId") or "")


def card_entry(summary: dict, card_id: str) -> dict:
    for one in summary.get("cards") or []:
        if one.get("id") == card_id:
            return one
    raise AssertionError(f"初态里没有卡 {card_id}：{[o.get('id') for o in summary.get('cards') or []]}")


def map_of(reference: dict) -> str:
    """初态里的地点引用是 `{mapRef: {instanceId}, locationId}`。"""
    return str((reference.get("mapRef") or {}).get("instanceId"))


class ReferenceIntoInitialStateTests(unittest.TestCase):
    """一条贯通：配置引用 → 存盘重开 → 快照导入 → 真实编译开局 → 读初态。"""

    def test_reference_values_reach_initial_state(self) -> None:
        project = ra.load_sample_project()
        package = embedded_material_package(project)
        index = mr.reference_index(project)

        # ---- ① 用已签接口配置引用 ----
        home = mr.edit_reference(
            package, CARD_DEFINITION, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, index)
        self.assertTrue(home.ok, [d.message for d in home.diagnostics])
        berth = mr.edit_reference(
            home.package, CARD_DEFINITION, "berth",
            {"type": "bounded_set", "refKind": "location", "itemType": "ref",
             "maxCount": 3,
             "default": [location("boardA", "port"),
                         location("boardB", "port")]}, index)
        self.assertTrue(berth.ok, [d.message for d in berth.diagnostics])
        configured = berth.package

        # ---- ② 原生保存 + 重开 ----
        with tempfile.TemporaryDirectory(prefix="m005-start_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(configured, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            material_text = target.read_text(encoding="utf-8")
            reopened = md.read_material_package(material_text)
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])

        # ---- ③ 快照更新规则工程 ----
        # 工程里已有同一 `packageId` 的快照；**内容变了必须走 update**，
        # `import_material_snapshot` 会如实拒绝「同版本同 packageId 但内容不同」
        # （不做隐式替换）——这是产品行为，不是测试障碍。
        import_id = str((project.get("materialImports") or [{}])[0]
                        .get("importId") or "")
        self.assertTrue(import_id, "样例快照应带 importId")
        outcome = rd.update_material_snapshot(project, import_id, material_text)
        self.assertTrue(outcome.ok,
                        [d.message for d in outcome.diagnostics])
        self.assertIsNotNone(outcome.project, "更新应给出新工程")
        updated = outcome.project

        # ---- ④ 真实装配 → 编译 → 开局 ----
        checked = ra.inspect_initial_state(updated)
        self.assertTrue(checked.ok,
                        [f"{d.path} {d.message}" for d in checked.diagnostics])
        self.assertEqual(checked.stage, "done")
        summary = checked.summary

        # ---- ⑤ 用开局里的卡实例核对实际初态 ----
        card = card_entry(summary, CARD_INSTANCE)
        fields = card.get("fields") or {}

        home_value = fields.get("home")
        self.assertIsInstance(home_value, dict, f"初态 home 形状异常：{home_value!r}")
        self.assertEqual(map_of(home_value), "boardB",
                         "home 的地图实例要是 boardB")
        self.assertEqual(home_value.get("locationId"), "port",
                         "home 的地点要是 port")

        berth_value = fields.get("berth")
        self.assertIsInstance(berth_value, list, f"初态 berth 形状异常：{berth_value!r}")
        self.assertEqual([map_of(one) for one in berth_value],
                         ["boardA", "boardB"],
                         "集合要按输入顺序进入初态")
        self.assertEqual([one.get("locationId") for one in berth_value],
                         ["port", "port"])

        # 未改的字段仍按定义默认进入初态
        self.assertEqual(fields.get("cost"), 3, "cost 不该被引用编辑影响")
        depot = fields.get("depot") or {}
        self.assertEqual(map_of(depot), "boardB")
        self.assertEqual(depot.get("locationId"), "camp")

        # 有实例覆盖的 `right` 仍按覆盖走（不是被定义默认覆盖掉）
        right = card_entry(summary, "right")
        right_fields = right.get("fields") or {}
        self.assertIsNone(right_fields.get("home"),
                          "实例覆盖的显式 null 要保留")
        self.assertEqual([map_of(one) for one in right_fields.get("berth") or []],
                         ["boardB"])

    def test_initial_state_reports_real_placement(self) -> None:
        """同一条链上确认初态真的把卡放进了局（不是只编译通过）。"""
        project = ra.load_sample_project()
        package = embedded_material_package(project)
        index = mr.reference_index(project)
        home = mr.edit_reference(
            package, CARD_DEFINITION, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, index)
        self.assertTrue(home.ok)
        with tempfile.TemporaryDirectory(prefix="m005-start2_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(home.package, target)
            self.assertTrue(saved.ok)
            material_text = target.read_text(encoding="utf-8")
        import_id = embedded_import_id(project)
        self.assertTrue(import_id, "样例快照应带 importId")
        outcome = rd.update_material_snapshot(project, import_id, material_text)
        self.assertTrue(outcome.ok, [d.message for d in outcome.diagnostics])
        checked = ra.inspect_initial_state(outcome.project)
        self.assertTrue(checked.ok,
                        [f"{d.path} {d.message}" for d in checked.diagnostics])
        summary = checked.summary
        placements = summary.get("placements") or []
        self.assertIn(CARD_INSTANCE, placements,
                      f"卡实例应真的在开局里：{placements}")
        regions = summary.get("regions") or {}
        self.assertIn(CARD_INSTANCE,
                      [one for group in regions.values() for one in group],
                      "卡实例应落在某个地区里")


if __name__ == "__main__":
    unittest.main()
