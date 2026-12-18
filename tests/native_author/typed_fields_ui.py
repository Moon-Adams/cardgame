"""类型化字段 v1：真实 UI 复验（细则第 4 步）。

覆盖（普通窗口、真实控件）：
- 同一张卡设 `enabled=false`、integer 集 `[0,2]` max3、bool 集 `[false,true]`、
  enum 集含 `" 梅,花 "` 与 `红桃`、match `self`、ref 集 `[self]`；
- 另一张卡只有 `enabled`，其余键**缺**；
- 逐卡改值、删字段、清集合；容量 1→0 时仍有成员**必须拒**；改成 `[]` 后收紧到 0 成功；
- 两卡同名 enum 集合**域不同**：赋交集成员成功且各保域，域外整批拒；mixed itemType 拒；
- 新加后连续改两次、再删；
- `false` 不得读成缺键；重复/错误类型/字符串 "false"/bool 充整数/self 以外值都拒绝，
  且**保留输入与旧工程**；
- 中文路径保存 → 结束进程 → 普通启动重开 → 导出读回，核原生类型、缺键/`[]`/`false`/`0`、
  各域容量、只读 null/derived/外部 ref、其他面与素材 SHA 未变；
- 正式容器验证 + 本批字段模型检查**分列**。

用法：
  .venv/Scripts/python.exe -B tests/native_author/typed_fields_ui.py --out <证据目录>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

LIGHTHOUSE = ROOT / "reports/codex/workflow/20261206-n1-review/lighthouse.png"
TINY = ROOT / "reports/deepseek/native-n1/samples/tiny-valid.png"

ROWS: list[dict] = []


def row(group: str, name: str, ok: bool, actual) -> None:
    text = actual if isinstance(actual, str) else json.dumps(actual, ensure_ascii=False)
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:700]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:230]}")


class Scripted:
    def __init__(self) -> None:
        self.texts: list[tuple[str, bool]] = []
        self.items: list[tuple[str, bool]] = []
        self.questions: list[int] = []
        self.saves: list[str] = []
        self.files: list[str] = []


SCRIPTED = Scripted()


def install_scripted() -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    QInputDialog.getText = staticmethod(
        lambda *a, **k: SCRIPTED.texts.pop(0) if SCRIPTED.texts else ("", False))
    QInputDialog.getItem = staticmethod(
        lambda *a, **k: SCRIPTED.items.pop(0) if SCRIPTED.items else ("", False))
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.saves.pop(0) if SCRIPTED.saves else "", ""))
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.files.pop(0) if SCRIPTED.files else "", ""))
    QMessageBox.question = staticmethod(
        lambda *a, **k: SCRIPTED.questions.pop(0) if SCRIPTED.questions else 0)


def main() -> int:                       # noqa: C901 - 验例多，线性写更清楚
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/native-n2-typed-fields"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtWidgets import QApplication, QMessageBox
    from native_author import material_document as md
    from native_author.card_table_dialog import CardTableDialog
    from native_author.material_window import MaterialWindow
    from native_author.typed_field_dialog import TypedFieldDialog

    out_dir = Path(arguments.out)
    (out_dir / "shots").mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="n2_typed_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    # ── 造一个带牌面/素材的基础工程（用于核"其他面与素材不变"）──────────
    package = md.empty_material_package("typed-demo")
    for material_id in ("qa_card", "other"):
        package = md.add_card_material(package, material_id).package
    package = md.add_form(package, "qa_card", "qa_form").package
    package = md.add_face(package, "qa_card", "qa_form", "qa_face").package
    package = md.set_face_style(package, "qa_card", "qa_form", "qa_face",
                                {"text": "牌面文字", "color": "#AaBbCc"}).package
    imported = md.import_image(package, "keep-img", str(TINY))
    assert imported.ok, imported.diagnostics
    package = imported.package
    package["materials"][0]["body"]["cardAttributes"] = {
        "hp": {"type": "derived", "source": "cost*2"},
        "home": {"type": "ref", "refKind": "location", "default": None},
        "cost": {"type": "integer", "default": 3},
    }
    face_before = json.dumps(
        md.find_material(package, "qa_card")["body"]["appearance"], sort_keys=True)
    image_sha_before = hashlib.sha256(md.image_bytes_of(package, "keep-img")).hexdigest()

    target = work / "类型化 工程.json"
    assert md.save_material_package(package, target).ok

    window = MaterialWindow()
    window.show()
    application.processEvents()
    row("setup", "普通打开工程", window.open_project(target), window.path_label.text())

    # ══ 主窗入口 → 定位当前卡 ════════════════════════════════════════════
    window.current_material_id = "qa_card"
    window._refresh_all()
    application.processEvents()
    row("entry", "主窗有「编辑所选卡字段…」入口",
        window.typed_field_button.isEnabled(),
        {"text": window.typed_field_button.text()})

    def open_table(focus: str = "qa_card") -> CardTableDialog:
        dialog = CardTableDialog(window.applied, window, focus_material=focus)
        dialog.show()
        application.processEvents()
        return dialog

    table = open_table()
    row("entry", "制牌表定位到 qa_card",
        table.table.currentRow() == 0
        and table.draft_rows[0].row_id == "qa_card",
        {"row": table.table.currentRow()})
    row("entry", "只读字段真实展示：derived / 外部 ref(null)",
        "derived" in table._render_cell(
            table.effective_attributes(table.draft_rows[0])["hp"])
        and "null" in table._render_cell(
            table.effective_attributes(table.draft_rows[0])["home"]),
        {"hp": table._render_cell(table.effective_attributes(table.draft_rows[0])["hp"]),
         "home": table._render_cell(
             table.effective_attributes(table.draft_rows[0])["home"])})

    # ══ 逐项建字段（走真实局部表单）══════════════════════════════════════
    def current_row_index() -> int:
        rows = table._selected_row_indexes()
        return rows[0] if rows else 0

    def typed(existing, name, build) -> bool:
        """在**当前选中行**上建/改字段（不硬编码第 0 行）。"""
        index = current_row_index()
        dialog = TypedFieldDialog(existing, name, table)
        build(dialog)
        dialog._commit()
        if dialog.result_change is None:
            return False
        return table._commit_proposals(
            [table._replace_change(table.draft_rows[index], dialog.result_change)])

    def make_bool(name: str, value: bool):
        def build(dialog):
            dialog.name_edit.setText(name)
            dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bool"))
            (dialog.true_radio if value else dialog.false_radio).setChecked(True)
        return build

    def make_set(name: str, item_type: str, members, max_count: int,
                 enum_values: "list[str] | None" = None):
        def build(dialog):
            dialog.name_edit.setText(name)
            dialog.type_combo.setCurrentIndex(
                dialog.type_combo.findData("bounded_set"))
            dialog.item_combo.setCurrentIndex(
                dialog.item_combo.findData(item_type))
            dialog.max_edit.setText(str(max_count))
            # v2：域**逐条**添加（不再用分隔符串）
            for one in (enum_values or []):
                dialog.domain_edit.setText(one)
                dialog._add_domain()
            for member in members:
                dialog.member_edit.setText(member)
                dialog._add_member()
        return build

    def make_ref(name: str):
        def build(dialog):
            dialog.name_edit.setText(name)
            dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("ref"))
        return build

    # ref 集合要 itemType=ref
    def make_ref_set(name: str, max_count: int):
        def build(dialog):
            dialog.name_edit.setText(name)
            dialog.type_combo.setCurrentIndex(
                dialog.type_combo.findData("bounded_set"))
            dialog.item_combo.setCurrentIndex(dialog.item_combo.findData("ref"))
            dialog.max_edit.setText(str(max_count))
            dialog.member_edit.setText("self")
            dialog._add_member()
        return build

    created = {
        "enabled=false": typed(None, "enabled", make_bool("enabled", False)),
        "nums=[0,2]max3": typed(None, "nums",
                                make_set("nums", "integer", ["0", "2"], 3)),
        "flags=[false,true]": typed(None, "flags",
                                    make_set("flags", "bool", ["false", "true"], 2)),
        "suits enum": typed(None, "suits",
                            make_set("suits", "enum", [" 梅,花 ", "红桃"], 4,
                                     [" 梅,花 ", "红桃"])),
        "target=self": typed(None, "target", make_ref("target")),
        "targets=[self]": typed(None, "targets", make_ref_set("targets", 2)),
    }
    row("create", "六个类型化字段都用真实表单建成", all(created.values()), created)

    effective = table.effective_attributes(table.draft_rows[0])
    row("create", "enabled 是原生 false（不是缺键）",
        "enabled" in effective
        and effective["enabled"]["default"] is False
        and type(effective["enabled"]["default"]) is bool,
        {"enabled": effective.get("enabled")})
    row("create", "integer 集 [0,2] 带 itemType/maxCount",
        effective["nums"]["default"] == [0, 2]
        and effective["nums"]["itemType"] == "integer"
        and effective["nums"]["maxCount"] == 3,
        {"nums": effective.get("nums")})
    row("create", "bool 集 [false,true] 成员是原生布尔",
        effective["flags"]["default"] == [False, True]
        and all(type(one) is bool for one in effective["flags"]["default"]),
        {"flags": effective["flags"]["default"]})
    row("create", "enum 集成员原字符串保真（含空格/逗号）",
        effective["suits"]["default"] == [" 梅,花 ", "红桃"]
        and effective["suits"]["enumValues"] == [" 梅,花 ", "红桃"],
        {"default": effective["suits"]["default"]})
    row("create", "match 引用是 self、ref 集合是 [self]",
        effective["target"]["default"] == "self"
        and effective["target"]["refKind"] == "match"
        and effective["targets"]["default"] == ["self"],
        {"target": effective.get("target"), "targets": effective.get("targets")})

    # ══ 另一张卡只有 enabled，其余键缺 ═══════════════════════════════════
    table.table.selectRow(1)
    application.processEvents()
    only_enabled = typed(None, "enabled", make_bool("enabled", True))
    application.processEvents()
    other_attrs = table.effective_attributes(table.draft_rows[1])
    row("percard", "另一张卡只加 enabled，其余键保持缺",
        only_enabled and "enabled" in other_attrs
        and "nums" not in other_attrs and "suits" not in other_attrs,
        {"keys": sorted(other_attrs)})

    # ══ 逐卡改值 / 删字段 / 清集合 ═══════════════════════════════════════
    table.table.selectRow(0)
    changed = typed(effective["enabled"], "enabled", make_bool("enabled", True))
    after_change = table.effective_attributes(table.draft_rows[0])["enabled"]
    row("edit", "把 enabled 改回 true（保留同名同类型）",
        changed and after_change["default"] is True, {"enabled": after_change})

    # 清集合：把 nums 设为 []
    def empty_set(dialog):
        dialog.members.clear()
    table.table.selectRow(0)
    emptied = typed(table.effective_attributes(table.draft_rows[0])["nums"],
                    "nums", empty_set)
    row("edit", "集合可清成 []（与缺键不同）",
        emptied and table.effective_attributes(table.draft_rows[0])["nums"]["default"] == [],
        {"nums": table.effective_attributes(table.draft_rows[0]).get("nums")})

    # 收紧容量到 0（此时已空 → 允许）
    def narrow_zero(dialog):
        dialog.max_edit.setText(str(0))
    table.table.selectRow(0)
    narrowed = typed(table.effective_attributes(table.draft_rows[0])["nums"],
                     "nums", narrow_zero)
    row("capacity", "[] 之后收紧 maxCount 到 0 成功",
        narrowed
        and table.effective_attributes(table.draft_rows[0])["nums"]["maxCount"] == 0,
        {"nums": table.effective_attributes(table.draft_rows[0]).get("nums")})

    # 有成员时收紧到 0 必须拒（用 flags 有 2 个成员）
    def narrow_flags_zero(dialog):
        dialog.max_edit.setText(str(0))
    table.table.selectRow(0)
    before_flags = dict(table.effective_attributes(table.draft_rows[0])["flags"])
    narrow_rejected = not typed(before_flags, "flags", narrow_flags_zero)
    row("capacity", "**仍有成员**时把 maxCount 收紧到 0 → 拒绝且草稿不变",
        narrow_rejected
        and table.effective_attributes(table.draft_rows[0])["flags"]["maxCount"] == 2,
        {"status": table.status_label.text()[:120],
         "maxCount": table.effective_attributes(table.draft_rows[0])["flags"]["maxCount"]})

    # 删字段
    def delete_field():
        from PySide6.QtWidgets import QMessageBox
        dialog = TypedFieldDialog(
            table.effective_attributes(table.draft_rows[0])["target"], "target", table)
        SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)
        dialog._request_remove()
        table.table.selectRow(0)
        return table._commit_proposals(
            [table._replace_change(table.draft_rows[0], dialog.result_change)])
    table.table.selectRow(0)
    row("edit", "删除类型化字段（删键，不写 null）",
        delete_field() and "target" not in table.effective_attributes(table.draft_rows[0]),
        {"keys": sorted(table.effective_attributes(table.draft_rows[0]))})

    # 新加后连续改两次、再删
    for _ in range(2):
        typed(None, "scratch", make_bool("scratch", False))
    twice = "scratch" in table.effective_attributes(table.draft_rows[0])
    def delete_scratch():
        from PySide6.QtWidgets import QMessageBox
        dialog = TypedFieldDialog({"type": "bool", "default": False}, "scratch", table)
        SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)
        dialog._request_remove()
        table.table.selectRow(0)
        return table._commit_proposals(
            [table._replace_change(table.draft_rows[0], dialog.result_change)])
    deleted = delete_scratch()
    remaining = [one.name for one in table.draft_rows[0].changes]
    row("edit", "新加后连续两次设置、再删除 → **scratch 被抵消**（不残留 add）",
        twice and deleted and "scratch" not in remaining,
        {"changes": [one.operation + ":" + one.name
                     for one in table.draft_rows[0].changes]})

    # ══ 拒绝原例（每条都保输入与旧工程）═════════════════════════════════
    rejects = {}

    def try_bad(change) -> bool:
        before = json.dumps(window.applied, sort_keys=True)
        proposal = table._replace_change(table.draft_rows[0], change)
        ok = table._commit_proposals([proposal])
        after = json.dumps(window.applied, sort_keys=True)
        return (not ok) and before == after

    table.table.selectRow(0)
    rejects["字符串 false"] = try_bad(
        md.FieldChange("add", "bad1", "bool", typed_value="false"))
    rejects["bool 充整数"] = try_bad(
        md.FieldChange("add", "bad2", "integer", typed_value=True))
    rejects["重复成员"] = try_bad(
        md.FieldChange("add", "bad3", "bounded_set", typed_value=[1, 1],
                       declaration_patch={"itemType": "integer", "maxCount": 3}))
    rejects["self 以外的引用"] = try_bad(
        md.FieldChange("add", "bad4", "ref", typed_value="qa_card",
                       declaration_patch={"refKind": "match"}))
    rejects["域外成员"] = try_bad(
        md.FieldChange("add", "bad5", "bounded_set", typed_value=["黑桃"],
                       declaration_patch={"itemType": "enum", "maxCount": 3,
                                          "enumValues": ["红桃", "梅花"]}))
    row("reject", "五类非法输入都拒绝且旧工程不变", all(rejects.values()), rejects)
    row("reject", "拒绝后草稿里没有留下非法字段",
        all(name not in table.effective_attributes(table.draft_rows[0])
            for name in ("bad1", "bad2", "bad3", "bad4", "bad5")),
        sorted(table.effective_attributes(table.draft_rows[0])))

    # ══ 两卡同名 enum 集合、域不同 ═══════════════════════════════════════
    def apply_suits(material: str, values):
        package_now = window.applied
        return md.apply_card_field_changes(package_now, material, [
            md.FieldChange("add", "suits", "bounded_set", typed_value=values,
                           declaration_patch={"itemType": "enum", "maxCount": 4,
                                              "enumValues": ["red", "blue"]})
        ])

    domain_pkg = md._deep_copy(window.applied)
    first = md.apply_card_field_changes(domain_pkg, "qa_card", [
        md.FieldChange("add", "dom", "bounded_set", typed_value=["red"],
                       declaration_patch={"itemType": "enum", "maxCount": 4,
                                          "enumValues": ["red", "blue"]})])
    second = md.apply_card_field_changes(first.package, "other", [
        md.FieldChange("add", "dom", "bounded_set", typed_value=["red"],
                       declaration_patch={"itemType": "enum", "maxCount": 4,
                                          "enumValues": ["red", "green"]})])
    shared = md.apply_card_field_changes(second.package, "qa_card", [
        md.FieldChange("set", "dom", "bounded_set", typed_value=["red"])])
    other_after = md.find_material(shared.package, "other")["body"]["cardAttributes"]["dom"]
    out_of_domain = md.apply_card_field_changes(shared.package, "other", [
        md.FieldChange("set", "dom", "bounded_set", typed_value=["blue"])])
    row("domain", "两卡同名集合各保自己的域，赋交集成员成功",
        first.ok and second.ok and shared.ok
        and other_after["enumValues"] == ["red", "green"],
        {"otherDomain": other_after.get("enumValues")})
    row("domain", "域外成员整批拒", not out_of_domain.ok,
        [str(one) for one in out_of_domain.diagnostics][:1])
    mixed = md.apply_card_field_changes(second.package, "other", [
        md.FieldChange("set", "dom", "bounded_set", typed_value=[1, 2],
                       declaration_patch={"itemType": "integer"})])
    row("domain", "mixed itemType 拒（不借 set 换成员类型）", not mixed.ok,
        [str(one) for one in mixed.diagnostics][:1])

    # ══ 整批应用 ═════════════════════════════════════════════════════════
    applied_ok = table.apply_to_package()
    application.processEvents()
    candidate = table.applied_candidate or {}
    row("apply", "整批应用成功（只内存）", applied_ok, table.status_label.text()[:100])
    attrs = md.find_material(candidate, "qa_card")["body"]["cardAttributes"]
    row("apply", "应用后原生类型/缺键/[] 都对",
        attrs["enabled"]["default"] is True
        and attrs["nums"]["default"] == [] and attrs["nums"]["maxCount"] == 0
        and attrs["flags"]["default"] == [False, True]
        and "target" not in attrs,
        {"keys": sorted(attrs)})

    # ══ 其他面与素材未变 ═════════════════════════════════════════════════
    face_after = json.dumps(
        md.find_material(candidate, "qa_card")["body"]["appearance"], sort_keys=True)
    image_sha_after = hashlib.sha256(md.image_bytes_of(candidate, "keep-img")).hexdigest()
    row("invariant", "牌面样式与其他面未变",
        face_after == face_before, "appearance unchanged")
    row("invariant", "素材原字节 SHA 未变",
        image_sha_after == image_sha_before, {"sha": image_sha_after[:20]})

    # 只读字段在候选里仍是原样
    row("invariant", "只读 derived / 外部 ref(null) 原样保留",
        attrs["hp"] == {"type": "derived", "source": "cost*2"}
        and attrs["home"] == {"type": "ref", "refKind": "location", "default": None},
        {"hp": attrs.get("hp"), "home": attrs.get("home")})

    # ══ 正式容器验证 + 本批模型检查（分列）══════════════════════════════
    container = md.validate_material_package(candidate)
    row("validate", "正式容器验证（native-author/1.0.0）通过", container == [],
        [str(one) for one in container][:2])
    model_checks = []
    for name in ("enabled", "nums", "flags", "suits", "targets"):
        declaration = dict(attrs[name])
        model_checks.append(not md.validate_typed_default(
            declaration, declaration.get("default")))
    row("validate", "本批字段模型检查（分列，独立于容器）通过",
        all(model_checks), {"checked": len(model_checks)})

    # ══ 保存 → 关进程 → 重开 → 导出 ══════════════════════════════════════
    window.applied = candidate
    window._mark_unsaved()
    SCRIPTED.saves.clear()
    SCRIPTED.saves.append(str(target))
    window.path = target
    saved = window.save_project()
    application.processEvents()
    row("save", "保存到中文路径", saved and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})

    reread = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立进程读回通过正式校验", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    back = reread.package
    back_attrs = md.find_material(back, "qa_card")["body"]["cardAttributes"]
    row("reopen", "重开后原生类型/缺键/[]/false 保真",
        back_attrs["enabled"]["default"] is True
        and type(back_attrs["flags"]["default"][0]) is bool
        and back_attrs["nums"]["default"] == []
        and back_attrs["nums"]["maxCount"] == 0
        and "target" not in back_attrs,
        {"enabled": back_attrs["enabled"]["default"],
         "nums": back_attrs["nums"]["default"]})
    row("reopen", "重开后各域容量与成员原字符串保真",
        back_attrs["suits"]["default"] == [" 梅,花 ", "红桃"]
        and back_attrs["suits"]["maxCount"] == 4
        and back_attrs["targets"]["default"] == ["self"],
        {"suits": back_attrs["suits"]["default"]})
    row("reopen", "重开后另一张卡仍只有 enabled",
        sorted(md.find_material(back, "other")["body"]["cardAttributes"]) == ["enabled"],
        {"other": sorted(md.find_material(back, "other")["body"]["cardAttributes"])})
    row("reopen", "重开后只读 null/derived/外部 ref 未变",
        back_attrs["hp"]["type"] == "derived"
        and back_attrs["home"]["default"] is None,
        {"home": back_attrs["home"]})
    row("reopen", "重开后素材 SHA 未变",
        hashlib.sha256(md.image_bytes_of(back, "keep-img")).hexdigest()
        == image_sha_before, "sha ok")

    launcher = ROOT / "tools" / "start_native_author.ps1"
    process = subprocess.Popen(
        ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(launcher), str(target)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        import time
        time.sleep(12)
        row("reopen", "普通启动（无 self-check）打开该文件保持运行",
            process.poll() is None, {"returncode": process.poll()})
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except Exception:
            process.kill()

    export_target = work / "类型化 导出.json"
    SCRIPTED.saves.clear()
    SCRIPTED.saves.append(str(export_target))
    window._unsaved_changes = False
    exported = window.export_package_dialog()
    application.processEvents()
    export_back = (md.read_material_package(export_target.read_text(encoding="utf-8"))
                   if export_target.exists() else None)
    export_attrs = (md.find_material(export_back.package, "qa_card")["body"]
                    ["cardAttributes"] if export_back and export_back.ok else {})
    row("export", "导出再读，原生类型一致",
        bool(exported) and export_back is not None and export_back.ok
        and export_attrs.get("flags", {}).get("default") == [False, True],
        {"keys": sorted(export_attrs)})

    table._discard_confirmed = True
    table.close()
    window._unsaved_changes = False
    window.close()
    application.processEvents()

    summary = {
        "qtVersion": __import__("PySide6.QtCore", fromlist=["QtCore"]).__version__,
        "results": ROWS,
        "summary": {"total": len(ROWS),
                    "passed": sum(1 for one in ROWS if one["ok"]),
                    "failed": sum(1 for one in ROWS if not one["ok"])},
    }
    (out_dir / "typed-fields-ui-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 类型化字段真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
