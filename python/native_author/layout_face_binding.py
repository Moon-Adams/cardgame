"""M030 命名面绑定（独立控件，M030-FACEUI-C432）。

C432：「只写 `layout_face_binding.py` 和测试。独立控件
`LayoutFaceBinding(QWidget)` 用 `set_element(project, element_id)` 回显当前绑定。
按工程物料定义、形态、命名面提供**联动选择**，显示名供人看，保存稳定 ID。
应用时**复制元素现有 binding**，仅更新 `appearance` 下的
`definitionRef.id`、`formId`、`faceId`，**解绑只去掉 `appearance`，保留其他绑定**。
走 `layout_model.edit_element(project, element_id, "update", binding=...)`，
用 `layout_assets.resolve_face` 核引用。成功发 `edited(str, dict)` 给出元素 ID
与候选工程，失败保原件并显示原因。」

要点：

- 三级联动：物料 → 形态 → 面；每一项都带**显示名**给人看，但**存稳定 ID**；
- **只动 `appearance`**：先深复制元素现有 `binding`，再替换/删除 `appearance`，
  其他键（`regionRef` 等）原样保留；
- 引用核对交 `layout_assets.resolve_face`，本控件不自己判；
- 解绑 = 去掉 `appearance`（若 `binding` 因此变空，则给空对象——模型会处理）。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
    QWidget,
)

from . import layout_assets as la
from . import layout_model as lm
from . import material_document as md

__all__ = ["LayoutFaceBinding"]


class LayoutFaceBinding(QWidget):
    """命名面绑定：物料 → 形态 → 面，应用只改 `appearance`。"""

    edited = Signal(str, dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project: dict = {}
        self._element_id: str | None = None
        self._loading = False
        self._build_ui()

    # ── 公共接口 ────────────────────────────────────────────────────────
    def set_element(self, project: Mapping[str, Any],
                    element_id: str) -> bool:
        """按**稳定 ID** 回显当前绑定，并填三级联动。"""
        self._project = dict(project or {})
        element = self._find(element_id)
        if element is None:
            self._element_id = None
            self._say(f"工程里没有元素 {element_id}", error=True)
            return False
        self._element_id = str(element_id)
        self._fill_materials()
        current = lm.resolve_element_face(self._project, element_id)
        if current is None:
            self._say("这个元素还没有绑定命名面。")
            return True
        self._select(str(current["materialId"]), str(current["formId"]),
                     str(current["faceId"]))
        self._say(self._describe())
        return True

    def element_id(self) -> str | None:
        return self._element_id

    def hint_text(self) -> str:
        return self._hint.text()

    def current_ids(self) -> dict:
        """当前选中的三个稳定 ID（空串表示未选）。"""
        return {
            "materialId": self.material_box.currentData() or "",
            "formId": self.form_box.currentData() or "",
            "faceId": self.face_box.currentData() or "",
        }

    def bind(self) -> bool:
        """应用绑定：复制现有 `binding`，只换 `appearance`。"""
        if self._element_id is None:
            self._say("先选一个元素", error=True)
            return False
        ids = self.current_ids()
        if not all(ids.values()):
            self._say("物料、形态、面三项都要选。", error=True)
            return False
        # 引用核对交 `resolve_face`（不在本控件自己判）
        resolved = la.resolve_face(self._project, ids["materialId"],
                                   ids["formId"], ids["faceId"])
        if not isinstance(resolved, dict) or not resolved:
            self._say("这个引用在工程里解析不到："
                      f"{ids['materialId']}／{ids['formId']}／{ids['faceId']}",
                      error=True)
            return False
        binding = self._binding_with_appearance(ids)
        return self._commit(binding, f"已绑定到 {self._describe()}（草稿）")

    def unbind(self, keep_others: bool = True) -> bool:
        """解绑：**只去掉 `appearance`**，其他绑定保留。"""
        if self._element_id is None:
            self._say("先选一个元素", error=True)
            return False
        binding = self._binding_with_appearance(None)
        if not binding:
            # `binding` 因此变空时给空对象，模型会按缺失处理
            binding = {}
        note = ("已解绑命名面（其他绑定保留，草稿）" if keep_others
                else "已解绑命名面（草稿）")
        return self._commit(binding, note)

    # ── 内部 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        group = QGroupBox("命名面绑定", self)
        inner = QVBoxLayout(group)
        inner.addWidget(QLabel("物料"))
        self.material_box = QComboBox(group)
        inner.addWidget(self.material_box)
        inner.addWidget(QLabel("形态"))
        self.form_box = QComboBox(group)
        inner.addWidget(self.form_box)
        inner.addWidget(QLabel("命名面"))
        self.face_box = QComboBox(group)
        inner.addWidget(self.face_box)
        row = QHBoxLayout()
        self.bind_button = QPushButton("应用绑定", group)
        self.unbind_button = QPushButton("解绑", group)
        row.addWidget(self.bind_button)
        row.addWidget(self.unbind_button)
        row.addStretch(1)
        inner.addLayout(row)
        self._hint = QLabel("", group)
        self._hint.setWordWrap(True)
        inner.addWidget(self._hint)
        layout.addWidget(group)
        layout.addStretch(1)

        self.bind_button.clicked.connect(self.bind)
        self.unbind_button.clicked.connect(self.unbind)
        self.material_box.currentIndexChanged.connect(self._on_material)
        self.form_box.currentIndexChanged.connect(self._on_form)

    def _fill_materials(self) -> None:
        self._loading = True
        self.material_box.clear()
        for one in self._materials():
            self.material_box.addItem(
                f"{one['display']}（{one['id']}）", one["id"])
        self._loading = False
        self._on_material()

    def _materials(self) -> list[dict]:
        """有命名面的物料定义：显示名 + 稳定 ID。"""
        found: list[dict] = []
        package = self._materials_package()
        for one in package.get("materials") or []:
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("id")
            if not isinstance(identifier, str) or not identifier:
                continue
            faces = la.read_named_faces(package, identifier)
            if not faces:
                continue
            body = one.get("body") if isinstance(one.get("body"), Mapping) else {}
            label = body.get("displayName") or identifier
            found.append({"id": identifier, "display": str(label),
                          "faces": faces})
        return found

    def _materials_package(self) -> dict:
        """把工程的物料定义整理成 `read_named_faces` 要的形状。

        `read_named_faces` 读 `package["materials"]`；工程里的物料既可能在
        `document.definitions`，也可能在 `materialImports[*].materials`，
        两边都要收（这是本项目反复踩过的口径）。
        """
        document = self._project.get("document") or {}
        materials: list[dict] = []
        seen: set = set()
        for one in document.get("definitions") or []:
            if isinstance(one, Mapping) and one.get("kind") == "material":
                identifier = one.get("id")
                if identifier not in seen:
                    seen.add(identifier)
                    materials.append({"id": identifier,
                                      "body": md._deep_copy(
                                          dict(one.get("body") or {}))})
        for snapshot in self._project.get("materialImports") or []:
            if not isinstance(snapshot, Mapping):
                continue
            for one in snapshot.get("materials") or []:
                if isinstance(one, Mapping):
                    identifier = one.get("id")
                    if identifier not in seen:
                        seen.add(identifier)
                        materials.append({"id": identifier,
                                          "body": md._deep_copy(
                                              dict(one.get("body") or {}))})
        return {"materials": materials}

    def _on_material(self, *_args) -> None:
        if self._loading:
            return
        self._loading = True
        self.form_box.clear()
        material_id = self.material_box.currentData()
        entry = next((one for one in self._materials()
                      if one["id"] == material_id), None)
        # `read_named_faces` 只给 formId，不给形态的显示名——按 formId 显示
        forms: list[str] = []
        for face in (entry or {}).get("faces") or []:
            form_id = str(face.get("formId"))
            if form_id not in forms:
                forms.append(form_id)
        for form_id in forms:
            self.form_box.addItem(form_id, form_id)
        self._loading = False
        self._on_form()

    def _on_form(self, *_args) -> None:
        if self._loading:
            return
        self.face_box.clear()
        material_id = self.material_box.currentData()
        form_id = self.form_box.currentData()
        entry = next((one for one in self._materials()
                      if one["id"] == material_id), None)
        for face in (entry or {}).get("faces") or []:
            if str(face.get("formId")) != str(form_id):
                continue
            face_id = str(face.get("faceId"))
            label = str(face.get("displayName") or face_id)
            self.face_box.addItem(f"{label}（{face_id}）", face_id)

    def _select(self, material_id: str, form_id: str, face_id: str) -> None:
        """按稳定 ID 回选三级（找不到就留在第一项）。"""
        for box, wanted in ((self.material_box, material_id),
                            (self.form_box, form_id),
                            (self.face_box, face_id)):
            index = box.findData(wanted)
            if index >= 0:
                box.setCurrentIndex(index)

    def _binding_with_appearance(self, ids: Mapping[str, str] | None) -> dict:
        """复制现有 `binding`，仅替换或删除 `appearance`。

        C433 `QA-M030-FACEKEEP01`：**沿用已深复制的 `binding`**，其中 `appearance`
        与它的 `definitionRef` 也要沿用（缺失时给空对象），**只赋**三个稳定 ID。
        v1 直接 `binding["appearance"] = {…}` 整体替换，于是作者在 `appearance`
        或 `definitionRef` 上放的扩展键（`note`/`tag`）在同面重复应用时被冲掉。
        """
        element = self._find(self._element_id or "")
        current = element.get("binding") if isinstance(element, Mapping) else None
        binding = (md._deep_copy(dict(current))
                   if isinstance(current, Mapping) else {})
        if ids is None:
            # 解绑：只移除 `appearance`，其他绑定（如 `regionRef`）保留
            binding.pop("appearance", None)
            return binding
        appearance = binding.get("appearance")
        if not isinstance(appearance, dict):
            appearance = {}
        reference = appearance.get("definitionRef")
        if not isinstance(reference, dict):
            reference = {}
        reference["id"] = str(ids["materialId"])
        appearance["definitionRef"] = reference
        appearance["formId"] = str(ids["formId"])
        appearance["faceId"] = str(ids["faceId"])
        binding["appearance"] = appearance
        return binding

    def _commit(self, binding: dict, message: str) -> bool:
        result = lm.edit_element(self._project, self._element_id, "update",
                                 binding=binding)
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        self._project = result.package
        self.edited.emit(self._element_id, result.package)
        self._say(message)
        return True

    def _find(self, element_id: str) -> dict | None:
        for one in lm.read_elements(self._project):
            if one.get("id") == element_id:
                return one
        return None

    def _describe(self) -> str:
        ids = self.current_ids()
        if not all(ids.values()):
            return "当前未选满三项。"
        face = self.face_box.currentText()
        return f"当前绑定：{face}"

    def _say(self, message: str, error: bool = False) -> None:
        self._hint.setText(message)
        self._hint.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")
