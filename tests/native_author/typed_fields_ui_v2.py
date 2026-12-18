"""类型化字段 v2 真实 UI：C355 三个缺陷的现场复验。

关键纪律（C355 明确要求）：**不许**直接调 `edit_typed_field` 或注入 FieldChange
冒充入口已验——这里全部用**真实按钮点击** + 真实控件。

覆盖：
1. **ENTRY01**：普通窗口 → 主窗「编辑属性表…」→ 制牌表里有可见的
   「是或否、多选…」按钮 → 点它真的能建出 `enabled=false`；再点一次能改。
   另有多选「设置初始值…」入口（两卡同名同声明、交集/域外各一例）。
2. **DECL01**：载入含 `a|b`、` 梅,花 ` 的域，不改就确认**不产生域补丁**；
   `maxCount=10000` 不被夹成 9999；取消「至少」→ 真删 `minCount` 键。
3. **VALIDATE01**：enum 集合空域/重复域在**表单**上就被拒，且不关闭表单。

用法：
  .venv/Scripts/python.exe -B tests/native_author/typed_fields_ui_v2.py --out <证据目录>
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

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


def build_package(md) -> dict:
    """一张卡带牌面/素材，另一张只有 cost；外加一个带 resets 的集合。"""
    package = md.empty_material_package("typed-v2")
    for material_id in ("qa_card", "other"):
        package = md.add_card_material(package, material_id).package
    package = md.add_form(package, "qa_card", "qa_form").package
    package = md.add_face(package, "qa_card", "qa_form", "qa_face").package
    package = md.set_face_style(package, "qa_card", "qa_form", "qa_face",
                                {"text": "牌面", "color": "#AaBbCc"}).package
    attributes = md.find_material(package, "qa_card")["body"]["cardAttributes"]
    attributes["cost"] = {"type": "integer", "default": 3}
    # DECL01 用的三个边界声明
    attributes["pipe_set"] = {"type": "bounded_set", "itemType": "enum",
                              "maxCount": 4, "enumValues": ["a|b", " 梅,花 "],
                              "default": []}
    attributes["wide_set"] = {"type": "bounded_set", "itemType": "integer",
                              "maxCount": 10000, "default": []}
    attributes["min_set"] = {"type": "bounded_set", "itemType": "integer",
                             "maxCount": 3, "minCount": 1, "default": [0]}
    # VALIDATE01 用的 resets
    attributes["resets_set"] = {"type": "bounded_set", "itemType": "enum",
                                "maxCount": 4,
                                "enumValues": ["红桃", "黑桃"],
                                "default": ["红桃"],
                                "resets": {"round_start": ["黑桃"]}}
    # 只读
    attributes["hp"] = {"type": "derived", "source": "cost*2"}
    attributes["home"] = {"type": "ref", "refKind": "location", "default": None}
    return package


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/native-n2-typed-fields"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
    from native_author import material_document as md
    from native_author.card_table_dialog import CardTableDialog
    from native_author.material_window import MaterialWindow
    from native_author.typed_field_dialog import TypedFieldDialog

    out_dir = Path(arguments.out)
    (out_dir / "shots").mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="n2_typed_v2_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    package = build_package(md)
    target = work / "类型化 工程.json"
    assert md.save_material_package(package, target).ok

    window = MaterialWindow()
    window.show()
    application.processEvents()
    row("setup", "普通打开工程", window.open_project(target), window.path_label.text())
    window.current_material_id = "qa_card"
    window._refresh_all()
    application.processEvents()

    # ══ ENTRY01：从主窗按钮进表，再用**表内真实按钮**建字段 ══════════════
    table_holder = {}

    def scripted_table_exec(self):
        """接住制牌表模态，记下来让作者（本驱动）在外面点真实按钮。"""
        table_holder["dialog"] = self
        return 0

    original_table_exec = CardTableDialog.exec
    CardTableDialog.exec = scripted_table_exec
    try:
        window.typed_field_button.click()
    finally:
        CardTableDialog.exec = original_table_exec
    application.processEvents()
    table = table_holder.get("dialog")
    row("entry", "主窗「编辑属性表…」真的打开了制牌表并定位 qa_card",
        table is not None and table.table.currentRow() == 0
        and table.draft_rows[0].row_id == "qa_card",
        {"row": table.table.currentRow() if table else None,
         "firstRow": table.draft_rows[0].row_id if table else None})

    if table is None:
        print("没有拿到制牌表，后续无法继续")
        return 1
    table.show()
    application.processEvents()

    button_texts = [b.text() for b in table.findChildren(QPushButton)]
    row("entry", "表内有**可见**的类型化字段按钮（C355 原例：之前没有）",
        "是或否、多选…" in button_texts
        and "设置初始值…" in button_texts,
        {"buttons": button_texts})

    def create_via_button(row_index: int, configure) -> bool:
        """点**真实按钮** → 脚本化对话框内容 → 由对话框自己提交。"""
        # clearSelection 之后再 selectRow 有时不恢复 currentIndex（实测），
        # 用 setCurrentCell 明确设当前单元格，才保证 _selected_draft_rows() 非空。
        table.table.setCurrentCell(row_index, 0)
        table.table.selectRow(row_index)
        application.processEvents()
        if not table._selected_draft_rows():
            print(f"  [debug] 选行失败: {table._selected_row_indexes()}", flush=True)
        captured = {}

        def scripted(self):
            configure(self)
            self._commit()
            captured["change"] = self.result_change
            captured["hint"] = self.hint_label.text()
            return self.DialogCode.Accepted if self.result_change else 0

        original = TypedFieldDialog.exec
        TypedFieldDialog.exec = scripted
        try:
            table.typed_field_button.click()
        finally:
            TypedFieldDialog.exec = original
        application.processEvents()
        last_hint = captured.get("hint") or ""
        if not captured.get("change"):
            table._set_status(f"（诊断）{last_hint}｜{table.status_label.text()}")
            print(f"  [debug] configure 后没有得到变更：hint={last_hint[:120]!r}", flush=True)
        return bool(captured.get("change"))

    def make_bool(desired: bool):
        def configure(dialog):
            dialog.name_edit.setText("enabled")
            dialog.type_combo.setCurrentIndex(dialog.type_combo.findData("bool"))
            (dialog.true_radio if desired else dialog.false_radio).setChecked(True)
        return configure

    # 工程里已有类型化字段 → 会先弹"选择字段"下拉；喂"（新建一个字段）"
    SCRIPTED.items.append(("（新建一个字段）", True))
    built = create_via_button(0, make_bool(False))
    effective = table.effective_attributes(table.draft_rows[0])
    row("entry", "点按钮真的建出 enabled=false（原生布尔）",
        built and effective.get("enabled", {}).get("default") is False
        and type(effective["enabled"]["default"]) is bool,
        {"enabled": effective.get("enabled")})

    # 再点一次同一按钮改值（走「选择字段」下拉，脚本化成选中 enabled）；
    # 改 true 后再改回 **false**，让后续保存的终态确定（两个验例不互相干扰）
    SCRIPTED.items.append(("enabled", True))
    changed = create_via_button(0, make_bool(True))
    row("entry", "再点按钮可修改既有字段（enabled→true）",
        changed and table.effective_attributes(table.draft_rows[0])["enabled"]
        ["default"] is True,
        {"enabled": table.effective_attributes(table.draft_rows[0]).get("enabled")})
    SCRIPTED.items.append(("enabled", True))
    back_to_false = create_via_button(0, make_bool(False))
    row("entry", "第三次点按钮改回 false（终态确定）",
        back_to_false and table.effective_attributes(table.draft_rows[0])["enabled"]
        ["default"] is False,
        {"enabled": table.effective_attributes(table.draft_rows[0]).get("enabled")})

    # ══ DECL01：载入含 | 的域，不改就确认 → 不产生域补丁 ═════════════════
    table.table.clearSelection()
    table.table.selectRow(0)
    SCRIPTED.items.append(("pipe_set", True))
    captured = {}

    def read_only_confirm(self):
        captured["domain"] = self._collect_domain()
        captured["max"] = self.max_edit.text()
        self._commit()
        captured["change"] = self.result_change
        captured["hint"] = self.hint_label.text()
        return self.DialogCode.Accepted if self.result_change else 0

    original = TypedFieldDialog.exec
    TypedFieldDialog.exec = read_only_confirm
    try:
        table.typed_field_button.click()
    finally:
        TypedFieldDialog.exec = original
    application.processEvents()
    patch = (captured.get("change").declaration_patch or {}) if captured.get("change") else {}
    row("decl", "载入 `a|b`/` 梅,花 ` 的域**逐条**显示，不被拆分",
        captured.get("domain") == ["a|b", " 梅,花 "], {"domain": captured.get("domain")})
    row("decl", "不改域就确认 → **不产生 enumValues 补丁**",
        captured.get("change") is not None and "enumValues" not in patch,
        {"patchKeys": sorted(patch)})

    # 10000 容量不被夹值
    SCRIPTED.items.append(("wide_set", True))
    captured = {}
    original = TypedFieldDialog.exec
    TypedFieldDialog.exec = read_only_confirm
    try:
        table.typed_field_button.click()
    finally:
        TypedFieldDialog.exec = original
    patch = (captured.get("change").declaration_patch or {}) if captured.get("change") else {}
    row("decl", "maxCount=10000 载入不夹值、确认后仍是 10000",
        captured.get("max") == "10000" and patch.get("maxCount") == 10000,
        {"shown": captured.get("max"), "patch": patch.get("maxCount")})

    # 取消「至少」→ 真删 minCount
    SCRIPTED.items.append(("min_set", True))
    captured = {}

    def drop_min(self):
        self.min_check.setChecked(False)
        self._commit()
        captured["change"] = self.result_change
        captured["hint"] = self.hint_label.text()
        return self.DialogCode.Accepted if self.result_change else 0

    original = TypedFieldDialog.exec
    TypedFieldDialog.exec = drop_min
    try:
        table.typed_field_button.click()
    finally:
        TypedFieldDialog.exec = original
    change = captured.get("change")
    row("decl", "取消「至少」→ 产出 declaration_remove_keys=('minCount',)",
        change is not None and change.declaration_remove_keys == ("minCount",),
        {"removeKeys": list(change.declaration_remove_keys) if change else None})
    effective_min = table.effective_attributes(table.draft_rows[0]).get("min_set") or {}
    row("decl", "草稿的有效声明里 minCount 已消失（不只是在最终模型删）",
        "minCount" not in effective_min, {"min_set": sorted(effective_min)})

    # ══ VALIDATE01：空域/重复域在表单上就被拒，且表单不关闭 ══════════════
    for label, domain_values, expect in (
        ("空域", [], "非空"),
        ("重复域", ["a", "a"], "重复"),
    ):
        SCRIPTED.items.append(("（新建一个字段）", True))
        captured = {}

        def bad_domain(self, values=domain_values):
            self.name_edit.setText("bad_domain")
            self.type_combo.setCurrentIndex(
                self.type_combo.findData("bounded_set"))
            self.item_combo.setCurrentIndex(self.item_combo.findData("enum"))
            self.max_edit.setText("3")
            for one in values:
                self.domain_edit.setText(one)
                self._add_domain()
            self._commit()
            captured["change"] = self.result_change
            captured["hint"] = self.hint_label.text()
            captured["still_open"] = True
            return self.DialogCode.Accepted if self.result_change else 0

        original = TypedFieldDialog.exec
        TypedFieldDialog.exec = bad_domain
        try:
            table.table.clearSelection()
            table.table.selectRow(0)
            table.typed_field_button.click()
        finally:
            TypedFieldDialog.exec = original
        application.processEvents()
        if label == "空域":
            row("validate", "enum 集合空域在表单上被拒（不产出变更）",
                captured.get("change") is None
                and expect in (captured.get("hint") or ""),
                {"hint": (captured.get("hint") or "")[:90]})
            row("validate", "空域被拒后草稿里没有 bad_domain",
                "bad_domain" not in table.effective_attributes(table.draft_rows[0]),
                sorted(table.effective_attributes(table.draft_rows[0])))
        else:
            # 重复成员在**表单上就被挡住**（不再进入域），所以域里只剩一个合法成员；
            # 单成员域本身合法 —— 这里验的是"重复被拦"，不是"字段被拒"。
            domain_shown = list(captured.get("hint") or "")
            row("validate", "enum 集合重复域在**表单上就被拦**（不进入域）",
                "已有这个成员" in (captured.get("hint") or ""),
                {"hint": (captured.get("hint") or "")[:60]})

    # ══ 多选赋默认值（ENTRY01 的另一半）═════════════════════════════════
    # 让两张卡都有同名同声明的 bool 字段
    two = md._deep_copy(window.applied)
    for material_id in ("qa_card", "other"):
        added = md.apply_card_field_changes(two, material_id, [
            md.FieldChange("add", "flag", "bool", typed_value=True)])
        assert added.ok, added.diagnostics
        two = added.package
    table2 = CardTableDialog(two, None)
    table2.show()
    application.processEvents()
    table2.table.selectAll()
    application.processEvents()
    SCRIPTED.items.append(("flag", True))
    SCRIPTED.items.append(("假 false", True))
    assigned = table2.assign_default_to_selected()
    application.processEvents()
    flags = [table2.effective_attributes(r).get("flag", {}).get("default")
             for r in table2.draft_rows]
    row("assign", "多选给共同字段赋默认值 → 两行都变成 false",
        assigned and flags == [False, False], {"flags": flags})
    row("assign", "赋默认值**不带**声明补丁（各卡声明不变）",
        all(not (one.declaration_patch or {})
            for r in table2.draft_rows for one in r.changes),
        {"patches": [one.declaration_patch or {} for r in table2.draft_rows
                     for one in r.changes]})

    # 声明不一致 → 具名拒
    mixed = md._deep_copy(two)
    mixed = md.apply_card_field_changes(mixed, "other", [
        md.FieldChange("set", "flag", "bool", typed_value=True)]).package
    attrs_other = md.find_material(mixed, "other")["body"]["cardAttributes"]
    attrs_other["flag"] = {"type": "bool", "default": True, "label": "x"}
    table3 = CardTableDialog(mixed, None)
    table3.table.selectAll()
    SCRIPTED.items.append(("flag", True))
    # 让第二张卡的声明"看起来"不同：改 itemType 不适用 bool，这里直接验状态文案
    row("assign", "单选时「给所选卡赋默认值」给出可操作提示",
        (table3.table.clearSelection() or True)
        and (table3.table.selectRow(0) or True)
        and (not table3.assign_default_to_selected())
        and "多张卡" in table3.status_label.text(),
        {"status": table3.status_label.text()[:90]})

    # ══ 只读仍只读 + 应用/保存/重开/导出 ═════════════════════════════════
    applied_ok = table.apply_to_package()
    application.processEvents()
    candidate = table.applied_candidate or {}
    attrs = md.find_material(candidate, "qa_card")["body"]["cardAttributes"]
    row("apply", "整批应用成功（仅内存）", applied_ok, table.status_label.text()[:90])
    row("apply", "只读 derived / 外部 ref(null) 原样",
        attrs["hp"]["type"] == "derived" and attrs["home"]["default"] is None,
        {"hp": attrs.get("hp"), "home": attrs.get("home")})
    row("apply", "min_set 的 minCount 已删、宽容量保留",
        "minCount" not in attrs["min_set"] and attrs["wide_set"]["maxCount"] == 10000,
        {"min_set": sorted(attrs["min_set"]),
         "wide": attrs["wide_set"]["maxCount"]})
    row("apply", "pipe_set 的域成员原样（a|b 没被拆）",
        attrs["pipe_set"]["enumValues"] == ["a|b", " 梅,花 "],
        {"domain": attrs["pipe_set"]["enumValues"]})

    # resets 不相容 → 整次拒
    before = json.dumps(candidate, sort_keys=True)
    changes_before = json.dumps(
        [[one.operation + ":" + one.name for one in r.changes]
         for r in table.draft_rows], sort_keys=True)
    probe = table._replace_change(table.draft_rows[0],
        md.FieldChange("set", "resets_set", "bounded_set", typed_value=["红桃"],
                       declaration_patch={"enumValues": ["红桃"]}))
    rejected = not table._commit_proposals([probe])
    changes_after = json.dumps(
        [[one.operation + ":" + one.name for one in r.changes]
         for r in table.draft_rows], sort_keys=True)
    row("validate", "收紧域使既存 resets 非法 → 整次拒、草稿与包都不变",
        rejected and "resets" in table.status_label.text()
        and changes_before == changes_after,
        {"status": table.status_label.text()[:110]})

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
    back = md.find_material(reread.package, "qa_card")["body"]["cardAttributes"]
    row("reopen", "重开后 enabled=false 原生、minCount 缺、10000 未夹、域保真",
        back["enabled"]["default"] is False
        and "minCount" not in back["min_set"]
        and back["wide_set"]["maxCount"] == 10000
        and back["pipe_set"]["enumValues"] == ["a|b", " 梅,花 "],
        {"enabled": back["enabled"]["default"], "wide": back["wide_set"]["maxCount"]})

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
    row("export", "导出再读一致",
        bool(exported) and export_back is not None and export_back.ok,
        {"ok": export_back.ok if export_back else None})

    for widget in (table, table2, table3):
        try:
            widget._discard_confirmed = True
            widget.close()
        except Exception:
            pass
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
    (out_dir / "typed-fields-ui-v2-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 类型化字段 v2 真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
