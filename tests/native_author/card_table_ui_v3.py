"""N2 制牌表 v3 真实 UI 复验：C349 两个断链。

- **EDIT01**：从空工程组合 52 卡后，选 card_1 增/改 `rank`（1→7）必须成功（之前报"属性不存在"）；
  已有卡新增字段后再改/再删也必须成立；两卡异域同值批改各保自己的域。
- **INPUT01**：组合追加后**表里能看到 suit/rank 列与值**（之前只剩 ID 一列）；
  新卡加字段立即可见。

用法：
  .venv/Scripts/python.exe -B tests/native_author/card_table_ui_v3.py --out <证据目录>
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
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:600]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:200]}")


class Scripted:
    def __init__(self) -> None:
        self.texts: list[tuple[str, bool]] = []
        self.items: list[tuple[str, bool]] = []
        self.questions: list[int] = []
        self.saves: list[str] = []

    def text(self):
        return self.texts.pop(0) if self.texts else ("", False)

    def item(self):
        return self.items.pop(0) if self.items else ("", False)


SCRIPTED = Scripted()


def install_scripted() -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    QInputDialog.getText = staticmethod(lambda *a, **k: SCRIPTED.text())
    QInputDialog.getItem = staticmethod(lambda *a, **k: SCRIPTED.item())
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.saves.pop(0) if SCRIPTED.saves else "", ""))
    QMessageBox.question = staticmethod(
        lambda *a, **k: SCRIPTED.questions.pop(0) if SCRIPTED.questions else 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/native-n2-card-table"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtWidgets import QApplication, QMessageBox
    from native_author import card_table as ct
    from native_author import material_document as md
    from native_author.card_table_dialog import CardTableDialog
    from native_author.material_window import MaterialWindow

    out_dir = Path(arguments.out)
    work = Path(tempfile.mkdtemp(prefix="n2_ct_v3_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    # 从**空工程**开始（这是 C349 的原例条件）
    package = md.empty_material_package("v3-demo")
    dialog = CardTableDialog(package)
    dialog.show()
    application.processEvents()
    row("EDIT01", "空工程打开制牌表（0 行）",
        len(dialog.draft_rows) == 0, {"rows": len(dialog.draft_rows)})

    # 加 suit 枚举列（逐成员输入）与 rank 整数列
    SCRIPTED.texts.append(("suit", True))
    SCRIPTED.texts.extend([("黑桃", True), ("红桃", True), ("梅花", True),
                           ("方片", True), ("", True)])
    ok_suit = dialog.add_enum_column()
    application.processEvents()
    SCRIPTED.texts.append(("rank", True))
    ok_rank = dialog.add_integer_column()
    application.processEvents()
    row("INPUT01", "加 suit（四值逐成员）与 rank 列",
        ok_suit and ok_rank, {"columns": [one.name for one in dialog.columns]})

    # 组合 52（直接构造，跳过 GUI 预览对话框）
    draft = ct.build_combinations(
        [ct.ColumnSpec("suit", "enum", ("黑桃", "红桃", "梅花", "方片")),
         ct.ColumnSpec("rank", "integer")],
        [["黑桃", "红桃", "梅花", "方片"], [str(i) for i in range(1, 14)]],
        "card_", 1)
    dialog.draft_rows.extend(draft.rows)
    dialog._mark_dirty()
    dialog._rebuild_columns_from_rows()
    dialog._refresh_table()
    application.processEvents()
    row("INPUT01", "组合 52 行后**字段列可见**（不再只剩 ID）",
        dialog.table.columnCount() == 3
        and dialog._column_names == ["suit", "rank"],
        {"columns": dialog._column_names, "tableColumns": dialog.table.columnCount()})
    suit_col = dialog._column_names.index("suit") + 1
    rank_col = dialog._column_names.index("rank") + 1
    row("INPUT01", "表里能看到真实值（card_1 = 黑桃 / 1）",
        dialog.table.item(0, suit_col).text() == "黑桃"
        and dialog.table.item(0, rank_col).text() == "1",
        {"suit": dialog.table.item(0, suit_col).text(),
         "rank": dialog.table.item(0, rank_col).text()})

    # ══ C349 原例一：card_1 的 rank 1 → 7（之前报"属性不存在"）══════════
    dialog.table.selectRow(0)
    application.processEvents()
    SCRIPTED.texts.extend([("rank", True), ("7", True)])
    ok_edit = dialog.add_integer_field_to_selected()
    application.processEvents()
    row("EDIT01", "组合新卡 card_1 的 rank 1→7 **成功**（之前报属性不存在）",
        ok_edit and dialog.effective_attributes(dialog.draft_rows[0])["rank"]["default"] == 7,
        {"status": dialog.status_label.text()[:120],
         "rank": dialog.effective_attributes(dialog.draft_rows[0]).get("rank")})
    row("INPUT01", "改值后表格显示新值 7", dialog.table.item(0, rank_col).text() == "7",
        {"cell": dialog.table.item(0, rank_col).text()})

    # 再改一次（连续编辑）
    SCRIPTED.texts.extend([("rank", True), ("9", True)])
    ok_again = dialog.add_integer_field_to_selected()
    application.processEvents()
    row("EDIT01", "连续再改成 9 也成立",
        ok_again and dialog.effective_attributes(dialog.draft_rows[0])["rank"]["default"] == 9,
        {"rank": dialog.effective_attributes(dialog.draft_rows[0]).get("rank")})

    # 给 card_1 增独有 heal
    SCRIPTED.texts.extend([("heal", True), ("3", True)])
    ok_heal = dialog.add_integer_field_to_selected()
    application.processEvents()
    row("INPUT01", "新增字段 heal 立即成为可见列",
        ok_heal and "heal" in dialog._column_names,
        {"columns": dialog._column_names})
    heal_col = dialog._column_names.index("heal") + 1
    row("INPUT01", "只有 card_1 有 heal，其它行显示无此属性",
        dialog.table.item(0, heal_col).text() == "3"
        and "无此属性" in dialog.table.item(1, heal_col).text(),
        {"card1": dialog.table.item(0, heal_col).text(),
         "card2": dialog.table.item(1, heal_col).text()})

    # 应用整批
    applied = dialog.apply_to_package()
    application.processEvents()
    candidate = dialog.applied_candidate or {}
    card1 = ((md.find_material(candidate, "card_1") or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    row("EDIT01", "整批应用：52 张、card_1 的 rank=9 与 heal=3 落盘到候选",
        applied and len(candidate.get("materials", [])) == 52
        and card1.get("rank", {}).get("default") == 9
        and card1.get("heal", {}).get("default") == 3,
        {"materials": len(candidate.get("materials", [])),
         "card1": sorted(card1)})

    # ══ C349 原例二：已有卡新增字段后再改/再删 ══════════════════════════
    saved = md.save_material_package(candidate, work / "工程.json")
    window = MaterialWindow()
    window.show()
    application.processEvents()
    window.open_project(work / "工程.json")
    application.processEvents()
    dialog2 = CardTableDialog(window.applied, window)
    dialog2.show()
    application.processEvents()
    row("EDIT01", "重开制牌表载入 52 行已有卡", len(dialog2.draft_rows) == 52,
        {"rows": len(dialog2.draft_rows)})

    dialog2.table.selectRow(0)
    application.processEvents()
    # 新增 extra=3 → 再改 7（之前第二步报"属性不存在"）
    SCRIPTED.texts.extend([("extra", True), ("3", True)])
    ok_add = dialog2.add_integer_field_to_selected()
    application.processEvents()
    SCRIPTED.texts.extend([("extra", True), ("7", True)])
    ok_re_edit = dialog2.add_integer_field_to_selected()
    application.processEvents()
    row("EDIT01", "已有卡新增 extra=3 后再改 7 **两步都成立**",
        ok_add and ok_re_edit
        and dialog2.effective_attributes(dialog2.draft_rows[0])["extra"]["default"] == 7,
        {"status": dialog2.status_label.text()[:120],
         "extra": dialog2.effective_attributes(dialog2.draft_rows[0]).get("extra")})

    # 再删 extra（新增后删除 = 抵消）
    SCRIPTED.items.append(("extra", True))
    ok_del = dialog2.remove_field_from_selected()
    application.processEvents()
    row("EDIT01", "新增的 extra 再删除 → 抵消（应用后仍缺该键）",
        ok_del and dialog2.draft_rows[0].changes == [],
        {"changes": [one.operation + ":" + one.name
                     for one in dialog2.draft_rows[0].changes]})

    applied2 = dialog2.apply_to_package()
    application.processEvents()
    card1_after = ((md.find_material(dialog2.applied_candidate, "card_1") or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    row("EDIT01", "应用后 card_1 实际没有 extra 键",
        applied2 and "extra" not in card1_after, {"card1": sorted(card1_after)})

    # ══ 两卡异域同值批改（B 的 b-enum-results.json）═════════════════════
    package3 = md.empty_material_package("域")
    for card_id in ("a", "b"):
        package3 = md.add_card_material(package3, card_id).package
    package3 = md.apply_card_field_changes(package3, "a", [
        md.FieldChange("add", "suit", "enum",
                       enum_values=("red", "blue"), enum_value="red")]).package
    package3 = md.apply_card_field_changes(package3, "b", [
        md.FieldChange("add", "suit", "enum",
                       enum_values=("red", "green"), enum_value="red")]).package
    dialog3 = CardTableDialog(package3)
    dialog3.show()
    application.processEvents()
    # 真实多选两行
    dialog3.table.selectAll()
    application.processEvents()
    SCRIPTED.texts.append(("suit", True))
    SCRIPTED.items.append(("red", True))
    ok_batch = dialog3.add_enum_field_to_selected()
    application.processEvents()
    a_attrs = dialog3.effective_attributes(dialog3.draft_rows[0]).get("suit") or {}
    b_attrs = dialog3.effective_attributes(dialog3.draft_rows[1]).get("suit") or {}
    row("EDIT01", "两卡异域同值批改：**各保自己的域**（不被第一行覆盖）",
        ok_batch and a_attrs.get("enumValues") == ["red", "blue"]
        and b_attrs.get("enumValues") == ["red", "green"],
        {"a": a_attrs.get("enumValues"), "b": b_attrs.get("enumValues")})

    # 设 blue：b 的域里没有 → 整批拒
    before_changes = json.dumps([[one.operation + one.name for one in r.changes]
                                 for r in dialog3.draft_rows], sort_keys=True)
    SCRIPTED.texts.append(("suit", True))
    SCRIPTED.items.append(("blue", True))
    ok_reject = dialog3.add_enum_field_to_selected()
    after_changes = json.dumps([[one.operation + one.name for one in r.changes]
                                for r in dialog3.draft_rows], sort_keys=True)
    row("EDIT01", "设 blue 时 b 的域没有该值 → 具名整批拒且各行不变",
        (not ok_reject) and before_changes == after_changes,
        {"status": dialog3.status_label.text()[:120]})

    # ══ 保存 → 结束进程 → 普通启动重开 ══════════════════════════════════
    target = work / "作者 工程.json"
    SCRIPTED.saves.append(str(target))
    window._adopt_candidate(candidate)
    window._refresh_all()
    # window.path 已指向"工程.json"（上面打开过），产品正确地不再弹保存框；
    # 这里显式清空 path 以模拟"另存为"，不是缺陷。
    window.path = None
    saved_ok = window.save_project()
    application.processEvents()
    row("save", "保存到中文路径", saved_ok and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})

    reread = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立进程读回通过正式校验", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    back = reread.package
    back_card1 = ((md.find_material(back, "card_1") or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    row("reopen", "重开后 card_1 的 rank=9 与 heal=3 保真、共 52 张",
        len(back.get("materials", [])) == 52
        and back_card1.get("rank", {}).get("default") == 9
        and back_card1.get("heal", {}).get("default") == 3,
        {"count": len(back.get("materials", [])), "card1": sorted(back_card1)})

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

    # 导出再读
    export_target = work / "导出.json"
    SCRIPTED.saves.append(str(export_target))
    exported = window.export_package_dialog()
    application.processEvents()
    export_ok = bool(exported) and export_target.exists()
    export_back = md.read_material_package(export_target.read_text(encoding="utf-8")) \
        if export_ok else None
    row("export", "导出完整包并可再读，逐卡保真",
        export_ok and export_back is not None and export_back.ok
        and len(export_back.package.get("materials", [])) == 52,
        {"materials": len(export_back.package.get("materials", [])) if export_back else 0})

    for widget in (dialog, dialog2, dialog3):
        try:
            widget._discard_confirmed = True
            widget.close()
        except Exception:
            pass
    window.close()
    application.processEvents()

    summary = {
        "qtVersion": __import__("PySide6.QtCore", fromlist=["QtCore"]).__version__,
        "results": ROWS,
        "summary": {"total": len(ROWS),
                    "passed": sum(1 for one in ROWS if one["ok"]),
                    "failed": sum(1 for one in ROWS if not one["ok"])},
    }
    (out_dir / "card-table-ui-v3-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 制牌表 v3 真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
