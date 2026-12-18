"""M030 桌面布局模型回归（B417-L 第一个交件）。

行内要点（逐条对应 B417-L）：

- 签名 **没有 `layout_id`**（0.2.9 单布局），只读写 `document.presentation`；
- `create`/`update`/`remove`；`create` 要非空 `kind`，`update` **只改给出的字段**；
- 首次创建遇 `presentation` 缺省或 `null`：默认 **960×640**、空 `elements`；
- `geometry` 新增默认 **0/0/120/60**，宽高为正；`z` 整数默认 0；
- `visibility` 写顶层 `actorVisibility`（**数组**，每条 `{elementId, actors}`）；
- **保留其他元素与 canvas 扩展键**；
- 元素 ID 非空且**同布局内唯一**；新增撞名拒绝；
- **旧件已重号**：列出 ID 与冲突下标、**保留原件**、不自动改号、不任选、不批量移动；
- 未知 `kind` **保留**；
- **几何只收整数**：小数给具名提示并**保留原值**，**禁止取整**。

契约依据：`presentation.schema.json`（`Presentation`/`Element`）、
`presentationForm.ts`（第 191 行唯一性说明、第 1148-1199 行 `actorVisibility` 口径）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_layout_model
```
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import shutil

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import layout_model as lm       # noqa: E402
from native_author import rules_assembly as ra      # noqa: E402
from native_author import rules_document as rd      # noqa: E402


def sample_project() -> dict:
    project = ra.load_sample_project()
    project["document"].pop("presentation", None)
    return project


def with_presentation(project: dict, **extra) -> dict:
    created = lm.edit_element(project, "bg", "create", kind="region")
    if not created.ok:
        raise AssertionError(created.diagnostics)
    package = created.package
    package["document"]["presentation"].update(extra)
    return package


def element_of(project: dict, element_id: str) -> dict | None:
    for one in lm.read_elements(project):
        if one.get("id") == element_id:
            return one
    return None


class SignatureTests(unittest.TestCase):
    def test_no_layout_id_in_signature(self) -> None:
        """B417-L 选方案②：签名里**没有** `layout_id`。"""
        import inspect
        params = list(inspect.signature(lm.edit_element).parameters)
        self.assertEqual(params, ["project", "element_id", "operation",
                                  "kind", "geometry", "z", "style",
                                  "binding", "visibility"])
        self.assertNotIn("layout_id", params)


class CreateTests(unittest.TestCase):
    def test_first_create_builds_default_canvas(self) -> None:
        """`presentation` 缺省 → 默认 960×640、空 elements 起。"""
        project = sample_project()
        self.assertIsNone(lm.canvas_size(project))
        result = lm.edit_element(project, "bg", "create", kind="region")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(lm.canvas_size(result.package),
                         {"width": 960, "height": 640})
        self.assertEqual(len(lm.read_elements(result.package)), 1)

    def test_default_geometry_and_depth(self) -> None:
        result = lm.edit_element(sample_project(), "bg", "create", kind="region")
        self.assertTrue(result.ok, result.diagnostics)
        one = element_of(result.package, "bg")
        self.assertEqual((one["x"], one["y"], one["width"], one["height"]),
                         (0, 0, 120, 60), "新增默认 0/0/120/60")
        self.assertEqual(one["zIndex"], 0, "z 默认 0")

    def test_explicit_geometry_and_depth(self) -> None:
        result = lm.edit_element(
            sample_project(), "bg", "create", kind="region",
            geometry={"x": 10, "y": 20, "width": 300, "height": 200}, z=5)
        self.assertTrue(result.ok, result.diagnostics)
        one = element_of(result.package, "bg")
        self.assertEqual((one["x"], one["y"], one["width"], one["height"]),
                         (10, 20, 300, 200))
        self.assertEqual(one["zIndex"], 5)

    def test_empty_kind_rejected(self) -> None:
        result = lm.edit_element(sample_project(), "bg", "create", kind="  ")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-006")

    def test_empty_id_rejected(self) -> None:
        result = lm.edit_element(sample_project(), "  ", "create", kind="region")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-001")

    def test_unknown_kind_is_preserved(self) -> None:
        """未知 kind **保留**，不拒绝。"""
        result = lm.edit_element(sample_project(), "bg", "create",
                                kind="mystery-widget")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(element_of(result.package, "bg")["kind"],
                         "mystery-widget")

    def test_create_collision_rejected(self) -> None:
        first = lm.edit_element(sample_project(), "bg", "create", kind="region")
        self.assertTrue(first.ok, first.diagnostics)
        again = lm.edit_element(first.package, "bg", "create", kind="region")
        self.assertFalse(again.ok)
        self.assertEqual(again.diagnostics[0]["code"], "LAYOUT-005")


class GeometryTests(unittest.TestCase):
    def test_decimal_is_refused_and_value_preserved(self) -> None:
        """**禁止取整**：小数给具名提示，原值保留。"""
        project = with_presentation(sample_project())
        before = json.dumps(project, sort_keys=True)
        result = lm.edit_element(project, "bg", "update",
                                 geometry={"x": 10.5})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-012")
        self.assertIn("10.5", result.diagnostics[0]["message"])
        self.assertIn("不取整", result.diagnostics[0]["message"])
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "被拒要保原工程")
        self.assertEqual(element_of(project, "bg")["x"], 0, "原值不动")

    def test_float_that_is_whole_number_still_refused(self) -> None:
        """`10.0` 也是小数写法，仍拒（严格整数口径）。"""
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "bg", "update",
                                 geometry={"x": 10.0})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-012")

    def test_bool_is_not_an_integer(self) -> None:
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "bg", "update",
                                 geometry={"x": True})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-012")

    def test_non_positive_size_rejected(self) -> None:
        project = with_presentation(sample_project())
        for bad in (0, -5):
            result = lm.edit_element(project, "bg", "update",
                                     geometry={"width": bad})
            self.assertFalse(result.ok)
            self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-013")

    def test_unknown_geometry_key_rejected(self) -> None:
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "bg", "update",
                                 geometry={"depth": 3})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-011")


class UpdateTests(unittest.TestCase):
    def test_update_changes_only_given_fields(self) -> None:
        """`update` **只改给出的字段**。"""
        project = with_presentation(
            sample_project(),
            elements=[{"id": "bg", "kind": "region", "x": 1, "y": 2,
                       "width": 30, "height": 40, "zIndex": 7,
                       "style": {"opacity": 1}}])
        result = lm.edit_element(project, "bg", "update", geometry={"x": 99})
        self.assertTrue(result.ok, result.diagnostics)
        one = element_of(result.package, "bg")
        self.assertEqual(one["x"], 99)
        self.assertEqual(one["y"], 2, "未给出的 y 保持")
        self.assertEqual(one["width"], 30)
        self.assertEqual(one["height"], 40)
        self.assertEqual(one["zIndex"], 7, "未给 z 就不动")
        self.assertEqual(one["style"], {"opacity": 1}, "未给 style 就不动")

    def test_update_missing_element_rejected(self) -> None:
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "ghost", "update", z=1)
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-007")

    def test_update_without_presentation_rejected(self) -> None:
        result = lm.edit_element(sample_project(), "bg", "update", z=1)
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-003")

    def test_update_style_and_binding_must_be_objects(self) -> None:
        project = with_presentation(sample_project())
        for kwargs, code in (({"style": [1]}, "LAYOUT-015"),
                             ({"binding": "x"}, "LAYOUT-016")):
            result = lm.edit_element(project, "bg", "update", **kwargs)
            self.assertFalse(result.ok)
            self.assertEqual(result.diagnostics[0]["code"], code)

    def test_non_integer_depth_rejected(self) -> None:
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "bg", "update", z=1.5)
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-014")


class RemoveTests(unittest.TestCase):
    def test_remove_drops_only_target(self) -> None:
        project = with_presentation(sample_project())
        added = lm.edit_element(project, "fg", "create", kind="button")
        self.assertTrue(added.ok, added.diagnostics)
        removed = lm.edit_element(added.package, "bg", "remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual([one["id"] for one in
                          lm.read_elements(removed.package)], ["fg"])

    def test_remove_missing_rejected(self) -> None:
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "ghost", "remove")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-007")


class DuplicateIdTests(unittest.TestCase):
    """**旧件已重号**：只列出、保留原件，不自动改号、不任选、不批量移动。"""

    def _duplicated(self) -> dict:
        project = sample_project()
        return with_presentation(
            project,
            elements=[
                {"id": "same", "kind": "region", "x": 0, "y": 0,
                 "width": 10, "height": 10, "zIndex": 0},
                {"id": "same", "kind": "region", "x": 50, "y": 50,
                 "width": 10, "height": 10, "zIndex": 0},
            ])

    def test_duplicate_ids_are_reported_with_indices(self) -> None:
        self.assertEqual(lm.duplicate_ids(self._duplicated()),
                         {"same": [0, 1]})

    def test_editing_duplicated_id_is_refused_and_original_kept(self) -> None:
        project = self._duplicated()
        before = json.dumps(project, sort_keys=True)
        result = lm.edit_element(project, "same", "update",
                                 geometry={"x": 7})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-004")
        message = result.diagnostics[0]["message"]
        self.assertIn("0", message)
        self.assertIn("1", message)
        self.assertIn("不改号", message)
        self.assertEqual(json.dumps(project, sort_keys=True), before)
        # 两个同名元素都还在原位、都没被移动
        self.assertEqual([one["x"] for one in
                          lm.read_elements(project)], [0, 50])


class ActorVisibilityTests(unittest.TestCase):
    """`actorVisibility` 是**数组**（`presentationForm.ts` 第 1148-1199 行）。"""

    def test_writes_entry_for_element(self) -> None:
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "bg", "update",
                                 visibility=["p1", "p2"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(
            result.package["document"]["presentation"]["actorVisibility"],
            [{"elementId": "bg", "actors": ["p1", "p2"]}])

    def test_updates_existing_entry_in_place(self) -> None:
        project = with_presentation(
            sample_project(),
            actorVisibility=[{"elementId": "bg", "actors": ["p1"]},
                             {"elementId": "other", "actors": ["p9"]}])
        result = lm.edit_element(project, "bg", "update", visibility=["p2"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(
            result.package["document"]["presentation"]["actorVisibility"],
            [{"elementId": "bg", "actors": ["p2"]},
             {"elementId": "other", "actors": ["p9"]}], "其他条目原样保留")

    def test_empty_list_removes_entry(self) -> None:
        project = with_presentation(
            sample_project(),
            actorVisibility=[{"elementId": "bg", "actors": ["p1"]}])
        result = lm.edit_element(project, "bg", "update", visibility=[])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(
            result.package["document"]["presentation"]["actorVisibility"], [],
            "空列表 = 不再按行动者过滤")

    def test_duplicate_actor_located(self) -> None:
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "bg", "update",
                                 visibility=["p1", "p1"])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-019")

    def test_dict_without_actors_rejected(self) -> None:
        """`{"p1": true}` 这种结构错正是旧页点名的误用。"""
        project = with_presentation(sample_project())
        result = lm.edit_element(project, "bg", "update",
                                 visibility={"p1": True})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-017")
        self.assertIn("actors", result.diagnostics[0]["message"])

    def test_duplicate_entries_for_element_not_auto_deduped(self) -> None:
        project = with_presentation(
            sample_project(),
            actorVisibility=[{"elementId": "bg", "actors": ["p1"]},
                             {"elementId": "bg", "actors": ["p2"]}])
        result = lm.edit_element(project, "bg", "update", visibility=["p3"])
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-021")
        self.assertIn("不自动去重", result.diagnostics[0]["message"])


class PreserveTests(unittest.TestCase):
    def test_canvas_extension_keys_survive(self) -> None:
        """**canvas 扩展键要保留**（`validatePresentationCandidate` 口径）。"""
        project = with_presentation(
            sample_project(), canvas={"width": 800, "height": 600,
                                      "grid": 16, "note": "自定义"})
        result = lm.edit_element(project, "bg", "update", z=3)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["document"]["presentation"]["canvas"],
                         {"width": 800, "height": 600, "grid": 16,
                          "note": "自定义"})

    def test_other_presentation_keys_survive(self) -> None:
        project = with_presentation(
            sample_project(),
            objectBindings=[{"objectId": "o1"}],
            resultBindings=[{"resultId": "r1"}])
        result = lm.edit_element(project, "bg", "update", z=1)
        self.assertTrue(result.ok, result.diagnostics)
        presentation = result.package["document"]["presentation"]
        self.assertEqual(presentation["objectBindings"], [{"objectId": "o1"}])
        self.assertEqual(presentation["resultBindings"], [{"resultId": "r1"}])

    def test_original_project_untouched_on_success(self) -> None:
        project = sample_project()
        before = json.dumps(project, sort_keys=True)
        lm.edit_element(project, "bg", "create", kind="region")
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "编辑只改副本")


class SaveReopenTests(unittest.TestCase):
    """B417-L 的最小自验：两个不同 ID 引用**同一命名面**，移动一个后保存重开，
    另一项与 canvas 附加键不变。

    样例工程里的物料都没有 `appearance`，所以夹具**按契约形状造一个真实命名面**
    （`definition.body.appearance.forms[] = {formId, faces:[{faceId, displayName,
    style}]}`），让 `resolve_face` 走真实解析路径，而不是跳过。
    """

    FACE_FORM = "front"
    FACE_ID = "default"

    def _project_with_two_face_elements(self) -> dict:
        from native_author import layout_assets as la
        project = sample_project()
        document = project["document"]
        document.setdefault("definitions", []).append({
            "id": "matFace", "kind": "material",
            "body": {"appearance": {"forms": [{
                "formId": self.FACE_FORM,
                "faces": [{"faceId": self.FACE_ID,
                           "displayName": "正面",
                           "style": {"fontSize": 12}}],
            }]}},
        })
        # 先确认这个面真的能解析出来，否则下面的断言就是空的
        probe = la.resolve_face(project, "matFace", self.FACE_FORM, self.FACE_ID)
        self.assertTrue(probe["ok"], probe.get("diagnostics"))
        self.assertEqual(probe["face"]["faceId"], self.FACE_ID)

        appearance = {"definitionRef": {"id": "matFace"},
                      "formId": self.FACE_FORM, "faceId": self.FACE_ID}
        made = lm.edit_element(project, "left", "create", kind="material",
                              geometry={"x": 0, "y": 0, "width": 100,
                                        "height": 140},
                              binding={"appearance": appearance})
        self.assertTrue(made.ok, made.diagnostics)
        second = lm.edit_element(made.package, "right", "create",
                                kind="material",
                                geometry={"x": 200, "y": 0, "width": 100,
                                          "height": 140},
                                binding={"appearance": dict(appearance)})
        self.assertTrue(second.ok, second.diagnostics)
        package = second.package
        package["document"]["presentation"]["canvas"] = {
            "width": 960, "height": 640, "grid": 8}
        return package

    def test_two_elements_share_the_same_face(self) -> None:
        from native_author import layout_assets as la
        project = self._project_with_two_face_elements()
        left = lm.resolve_element_face(project, "left")
        right = lm.resolve_element_face(project, "right")
        self.assertTrue(left and left["ok"], left)
        self.assertTrue(right and right["ok"], right)
        self.assertEqual((left["materialId"], left["formId"], left["faceId"]),
                         (right["materialId"], right["formId"],
                          right["faceId"]), "同一面 → 同一身份")
        refs = la.element_references(project, left["materialId"],
                                     left["formId"], left["faceId"])
        self.assertEqual(len(refs), 2, "两个元素都引用它")

    def test_move_one_then_save_reopen_keeps_other_and_canvas(self) -> None:
        project = self._project_with_two_face_elements()
        right_before = element_of(project, "right")
        moved = lm.edit_element(project, "left", "update",
                                geometry={"x": 500})
        self.assertTrue(moved.ok, moved.diagnostics)

        directory = Path(tempfile.mkdtemp(prefix="m030layout_"))
        try:
            target = directory / "布局 工程.json"
            saved = rd.save_rules_project(moved.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            reopened = back.package
            self.assertEqual(element_of(reopened, "left")["x"], 500, "移动生效")
            self.assertEqual(element_of(reopened, "right"), right_before,
                             "另一项一点没变")
            self.assertEqual(
                reopened["document"]["presentation"]["canvas"],
                {"width": 960, "height": 640, "grid": 8},
                "canvas 附加键保留")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


class C419RegressionTests(unittest.TestCase):
    """C419 DUP01 / ATOMIC01 / FACE01 三条反例。"""

    def _duplicated_with_unique(self) -> dict:
        """`qaLeft` 在 0/2 重号，`qaRight` 在下标 1 唯一。"""
        project = sample_project()
        return with_presentation(project, elements=[
            {"id": "qaLeft", "kind": "region", "x": 0, "y": 0,
             "width": 10, "height": 10, "zIndex": 0},
            {"id": "qaRight", "kind": "region", "x": 50, "y": 50,
             "width": 10, "height": 10, "zIndex": 0},
            {"id": "qaLeft", "kind": "region", "x": 100, "y": 100,
             "width": 10, "height": 10, "zIndex": 0},
        ])

    # ── DUP01 ───────────────────────────────────────────────────────
    def test_duplicates_block_editing_a_unique_element(self) -> None:
        """**改唯一项**也要被重号拦住（C419 DUP01 的原始反例）。"""
        project = self._duplicated_with_unique()
        before = json.dumps(project, sort_keys=True)
        result = lm.edit_element(project, "qaRight", "update",
                                 geometry={"x": 60})
        self.assertFalse(result.ok, "布局有重号时任何编辑都该拒")
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-004")
        message = result.diagnostics[0]["message"]
        self.assertIn("qaLeft", message)
        self.assertIn("0", message)
        self.assertIn("2", message)
        self.assertEqual(json.dumps(result.package, sort_keys=True), before,
                         "失败要返回原工程")
        self.assertEqual([one["x"] for one in
                          lm.read_elements(project)], [0, 50, 100],
                         "原件一个都不许动")

    def test_clean_layout_can_edit_only_the_target(self) -> None:
        """对照：没有重号时，改一个元素只动那一个。"""
        project = sample_project()
        clean = with_presentation(project, elements=[
            {"id": "qaLeft", "kind": "region", "x": 0, "y": 0,
             "width": 10, "height": 10, "zIndex": 0},
            {"id": "qaRight", "kind": "region", "x": 50, "y": 50,
             "width": 10, "height": 10, "zIndex": 0},
        ])
        result = lm.edit_element(clean, "qaLeft", "update",
                                 geometry={"x": -17}, z=4)
        self.assertTrue(result.ok, result.diagnostics)
        moved = {one["id"]: one for one in
                 lm.read_elements(result.package)}
        self.assertEqual(moved["qaLeft"]["x"], -17)
        self.assertEqual(moved["qaLeft"]["zIndex"], 4)
        self.assertEqual(moved["qaRight"]["x"], 50, "另一个元素不动")

    # ── ATOMIC01 ────────────────────────────────────────────────────
    def test_failed_update_does_not_carry_z(self) -> None:
        """`x=10.5` 与 `z=9` 同改被拒时，返回包**不能带入 z**。"""
        project = sample_project()
        single = with_presentation(project, elements=[
            {"id": "qaLeft", "kind": "region", "x": 0, "y": 0,
             "width": 10, "height": 10, "zIndex": 1},
        ])
        before = json.dumps(single, sort_keys=True)
        result = lm.edit_element(single, "qaLeft", "update",
                                 geometry={"x": 10.5}, z=9)
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-012")
        self.assertEqual(json.dumps(result.package, sort_keys=True), before,
                         "失败包必须逐字节等于输入")
        kept = lm.read_elements(result.package)[0]
        self.assertEqual(kept["zIndex"], 1, "z 不能被写进失败包")

    def test_failed_first_create_leaves_no_empty_layout(self) -> None:
        """从 null 布局首次创建非法几何：不能留下空布局。"""
        project = sample_project()
        project["document"].pop("presentation", None)
        before = json.dumps(project, sort_keys=True)
        result = lm.edit_element(project, "qaFirst", "create",
                                 kind="region", geometry={"x": 10.5})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-012")
        self.assertEqual(json.dumps(result.package, sort_keys=True), before,
                         "失败包不能带出 draft 的空布局")
        self.assertIsNone(result.package["document"].get("presentation"))

    def test_integer_create_still_works(self) -> None:
        """对照：整数首次创建成功。"""
        project = sample_project()
        project["document"].pop("presentation", None)
        result = lm.edit_element(project, "qaFirst", "create",
                                 kind="region", geometry={"x": 3, "y": 4})
        self.assertTrue(result.ok, result.diagnostics)
        element = lm.read_elements(result.package)[0]
        self.assertEqual((element["x"], element["y"]), (3, 4))
        self.assertEqual(result.package["document"]["presentation"]["canvas"],
                         {"width": 960, "height": 640})

    # ── FACE01 ──────────────────────────────────────────────────────
    FACE_FORM = "front"
    FACE_ID = "default"

    def _face_project(self) -> dict:
        project = sample_project()
        project["document"].setdefault("definitions", []).append({
            "id": "matFace", "kind": "material",
            "body": {"appearance": {"forms": [{
                "formId": self.FACE_FORM,
                "faces": [{"faceId": self.FACE_ID, "displayName": "正面",
                           "style": {"fontSize": 12}}],
            }]}},
        })
        return with_presentation(project, elements=[
            {"id": "qaLeft", "kind": "material", "x": 0, "y": 0,
             "width": 100, "height": 140, "zIndex": 0},
        ])

    def test_absent_face_is_refused_and_original_kept(self) -> None:
        """`qaAbsent` 指向不存在的面：具名拒绝、保留原件。"""
        project = self._face_project()
        before = json.dumps(project, sort_keys=True)
        result = lm.edit_element(
            project, "qaLeft", "update",
            binding={"appearance": {"definitionRef": {"id": "matFace"},
                                    "formId": self.FACE_FORM,
                                    "faceId": "qaAbsent"}})
        self.assertFalse(result.ok, "不存在的面不能被存进候选")
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-023")
        self.assertIn("qaAbsent", str(result.diagnostics[0]["message"]))
        self.assertEqual(json.dumps(result.package, sort_keys=True), before)
        self.assertIsNone(lm.read_elements(project)[0].get("binding"))

    def test_existing_face_is_accepted(self) -> None:
        """对照：存在的面可以绑定。"""
        project = self._face_project()
        appearance = {"definitionRef": {"id": "matFace"},
                      "formId": self.FACE_FORM, "faceId": self.FACE_ID}
        result = lm.edit_element(project, "qaLeft", "update",
                                 binding={"appearance": appearance})
        self.assertTrue(result.ok, result.diagnostics)

    def test_non_appearance_binding_keeps_old_behavior(self) -> None:
        """非外观绑定沿旧行为（只要求是对象）。"""
        project = self._face_project()
        result = lm.edit_element(project, "qaLeft", "update",
                                 binding={"regionRef": {"id": "table"}})
        self.assertTrue(result.ok, result.diagnostics)


class DecimalGeometryTests(unittest.TestCase):
    """M030-DECIMAL-C424：**1.2.0** 的四项几何接受小数，其它版本仍整数。

    两条具名：**创建和更新小数几何保存重开** 与
    **旧版、宽零与图层对照**。
    """

    SAMPLE = (ROOT / "packages" / "contracts" / "schema" / "native-author"
              / "1.2.0" / "geometry.json")

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m030dec_"))
        self.addCleanup(shutil.rmtree, self.workspace, True)

    def _project(self, version: str = "1.2.0") -> dict:
        project = json.loads(self.SAMPLE.read_text(encoding="utf-8"))
        project["formatVersion"] = version
        if version != "1.2.0":
            # 旧版不接受小数：把样例的小数换成整数，才能作为合法起点
            for element in project["document"]["presentation"]["elements"]:
                for key in ("x", "y", "width", "height"):
                    if isinstance(element[key], float):
                        element[key] = int(element[key])
        return project

    def test_update_decimal_save_and_reopen(self) -> None:
        """具名 ①：**更新**小数几何后保存重开，canvas.extra 保留。"""
        project = self._project()
        result = lm.edit_element(project, "a", "update",
                                 geometry={"x": -0.5, "width": 40.25})
        self.assertTrue(result.ok, result.diagnostics)
        element = next(one for one in lm.read_elements(result.package)
                       if one["id"] == "a")
        self.assertEqual(element["x"], -0.5, "1.2.0 接受负数坐标")
        self.assertEqual(element["width"], 40.25)

        target = self.workspace / "小数 工程.json"
        saved = rd.save_rules_project(result.package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        element = next(one for one in lm.read_elements(back.package)
                       if one["id"] == "a")
        self.assertEqual((element["x"], element["width"]), (-0.5, 40.25))
        self.assertEqual(
            back.package["document"]["presentation"]["canvas"]["extra"],
            "keep", "canvas 扩展键保留")

    def test_create_decimal_element(self) -> None:
        """具名 ①：**创建**小数元素。"""
        project = self._project()
        result = lm.edit_element(project, "newEl", "create", kind="region",
                                 geometry={"x": 0.25, "y": 1.5,
                                           "width": 10.75, "height": 20.5})
        self.assertTrue(result.ok, result.diagnostics)
        element = next(one for one in lm.read_elements(result.package)
                       if one["id"] == "newEl")
        self.assertEqual((element["x"], element["y"],
                          element["width"], element["height"]),
                         (0.25, 1.5, 10.75, 20.5))
        self.assertTrue(rd.validate_rules_project(result.package) == [])

    def test_old_versions_still_refuse_decimals(self) -> None:
        """具名 ②：**旧版**小数照旧拒绝，且原值保留。"""
        for version in ("1.0.0", "1.1.0"):
            project = self._project(version)
            before = json.loads(json.dumps(project))
            result = lm.edit_element(project, "a", "update",
                                     geometry={"x": 0.5})
            self.assertFalse(result.ok, f"{version} 不放宽几何小数")
            self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-012")
            self.assertEqual(project, before, "被拒时原工程不动")

    def test_width_zero_refused_in_both_versions(self) -> None:
        """具名 ②：**宽零**在两个口径下都拒。"""
        for version in ("1.2.0", "1.1.0"):
            result = lm.edit_element(self._project(version), "a", "update",
                                     geometry={"width": 0})
            self.assertFalse(result.ok, f"{version} 宽必须为正")
            self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-013")

    def test_decimal_zindex_refused(self) -> None:
        """具名 ②：**图层小数**在 1.2.0 仍拒（`zIndex` 永远是整数）。"""
        result = lm.edit_element(self._project(), "a", "update", z=1.5)
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-014")

    def test_bool_and_over_range_refused(self) -> None:
        """布尔不是数；超范围也拒。

        注意 **`0.1 + 0.2` 是合规值**：`float(repr(x)) == x` 对任何 Python float
        恒成立，所以"最短十进制往返"这一条对 float 输入不会失败——它是对
        `Decimal` 输入的守卫。我起初把它写进"应被拒"，是测试假设错了。
        """
        project = self._project()
        for bad in (True, False, 1e300):
            result = lm.edit_element(project, "a", "update",
                                     geometry={"x": bad})
            self.assertFalse(result.ok, f"{bad!r} 应被拒")
            self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-012")

    def test_float_sum_is_accepted_because_it_round_trips(self) -> None:
        """反证：`0.1 + 0.2` 能无损往返，所以**必须**被接受。"""
        result = lm.edit_element(self._project(), "a", "update",
                                 geometry={"x": 0.1 + 0.2})
        self.assertTrue(result.ok, result.diagnostics)
        element = next(one for one in lm.read_elements(result.package)
                       if one["id"] == "a")
        self.assertEqual(element["x"], 0.1 + 0.2)

    def test_untouched_fields_survive(self) -> None:
        """**未编辑字段**保持原值（只改给出的那一项）。"""
        project = self._project()
        before = next(one for one in lm.read_elements(project)
                      if one["id"] == "a")
        result = lm.edit_element(project, "a", "update", geometry={"x": -0.5})
        self.assertTrue(result.ok, result.diagnostics)
        after = next(one for one in lm.read_elements(result.package)
                     if one["id"] == "a")
        self.assertEqual(after["y"], before["y"])
        self.assertEqual(after["width"], before["width"])
        self.assertEqual(after["height"], before["height"])


class CanvasSizeTests(unittest.TestCase):
    """M030-CANVAS-SIZE-C438：`edit_canvas_size`。

    两条具名：**改尺寸保存重开并核对 canvas 扩展** 与 **拒绝布尔/零/非法输入**。
    """

    SAMPLE = (ROOT / "packages" / "contracts" / "schema" / "native-author"
              / "1.2.0" / "geometry.json")

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m030cs_"))
        self.addCleanup(shutil.rmtree, self.workspace, True)

    def _project(self) -> dict:
        return json.loads(self.SAMPLE.read_text(encoding="utf-8"))

    def test_resize_save_reopen_keeps_extension(self) -> None:
        """具名 ①：改尺寸 → 保存 → 重开，`canvas.extra` 与元素都在。"""
        project = self._project()
        self.assertEqual(project["document"]["presentation"]["canvas"],
                         {"width": 800, "height": 600, "extra": "keep"})
        result = lm.edit_canvas_size(project, 1200, 900)
        self.assertTrue(result.ok, result.diagnostics)
        canvas = result.package["document"]["presentation"]["canvas"]
        self.assertEqual((canvas["width"], canvas["height"]), (1200, 900))
        self.assertEqual(canvas["extra"], "keep", "其他键保留")
        self.assertEqual(
            len(result.package["document"]["presentation"]["elements"]), 1,
            "元素保留")

        target = self.workspace / "画布 工程.json"
        saved = rd.save_rules_project(result.package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        canvas = back.package["document"]["presentation"]["canvas"]
        self.assertEqual((canvas["width"], canvas["height"]), (1200, 900))
        self.assertEqual(canvas["extra"], "keep")

    def test_rejects_bool_zero_and_bad_values(self) -> None:
        """具名 ②：布尔、零、负数、非整数、超范围都拒绝且**原件不动**。"""
        project = self._project()
        before = json.dumps(project, sort_keys=True)
        cases = [
            ((0, 900), "LAYOUT-031"),
            ((1200, 0), "LAYOUT-031"),
            ((1200, -5), "LAYOUT-031"),
            ((True, 900), "LAYOUT-030"),
            ((False, False), "LAYOUT-030"),
            ((1.5, 900), "LAYOUT-030"),
            (("10", 900), "LAYOUT-030"),
            ((None, 900), "LAYOUT-030"),
            ((900, lm.SAFE_INTEGER + 1), "LAYOUT-032"),
        ]
        for (width, height), code in cases:
            result = lm.edit_canvas_size(project, width, height)
            self.assertFalse(result.ok, f"({width!r},{height!r}) 应被拒")
            self.assertEqual(result.diagnostics[0]["code"], code)
            self.assertEqual(json.dumps(result.package, sort_keys=True), before,
                             "失败不改原件")
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "原工程也不动")

    def test_canvas_size_reads_back(self) -> None:
        project = self._project()
        made = lm.edit_canvas_size(project, 640, 480)
        self.assertTrue(made.ok)
        self.assertEqual(lm.canvas_size(made.package),
                         {"width": 640, "height": 480})

    def test_missing_layout_is_refused(self) -> None:
        """C440：**没有 `presentation` 就拒绝**，不替作者建布局，原工程不变。

        修前这条用例叫 `test_missing_canvas_is_created` 并断言"自动创建"——
        C440 明确把预期改成拒绝：改尺寸是"改已有布局"的操作。
        """
        import json as _json
        project = self._project()
        project["document"].pop("presentation", None)
        before = _json.dumps(project, sort_keys=True, ensure_ascii=False)
        result = lm.edit_canvas_size(project, 300, 200)
        self.assertFalse(result.ok, "没有布局应当拒绝")
        self.assertEqual(result.diagnostics[0]["code"], "LAYOUT-033")
        self.assertEqual(result.diagnostics[0]["path"],
                         "document.presentation", "要定位到缺的那个字段")
        self.assertIn("先", result.diagnostics[0]["message"], "要提示先创建布局")
        self.assertEqual(
            _json.dumps(result.package, sort_keys=True, ensure_ascii=False),
            before, "拒绝时原工程一字不动")
        self.assertNotIn("presentation", result.package["document"],
                         "不许顺手造出 presentation")


if __name__ == "__main__":
    unittest.main()
