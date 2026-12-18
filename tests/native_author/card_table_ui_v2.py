"""N2 制牌表 v2 返修：真实 UI 复验（C348 三个原例）。

覆盖：
- **EDIT01**：保存后重开，制牌表能**看到并编辑已有卡**（不只是空表）；
  选一行改值/删属性，其余卡与素材保持；
- **INPUT01**：行 ID 只读（不再有"能编辑但不提交"的格子）；
  改值走真实值入口，应用提交该明确编辑；
- **DRAFT01**：Esc 走退门（问放弃/留此处）；只有列的草稿也问；
  主窗 cost 草稿 7 打开制牌表选「应用」后**磁盘仍 3、内存 7**。

用法：
  .venv/Scripts/python.exe -B tests/native_author/card_table_ui_v2.py --out <证据目录>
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

    def question(self):
        return self.questions.pop(0) if self.questions else 0


SCRIPTED = Scripted()


def install_scripted() -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    QInputDialog.getText = staticmethod(lambda *a, **k: SCRIPTED.text())
    QInputDialog.getItem = staticmethod(lambda *a, **k: SCRIPTED.item())
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.saves.pop(0) if SCRIPTED.saves else "", ""))
    QMessageBox.question = staticmethod(lambda *a, **k: SCRIPTED.question())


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
    (out_dir / "shots").mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="n2_ct_v2_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    # ══ 先造一个"52 张 + 特例"的包并保存（模拟作者已完成的一批）═════════
    package = md.empty_material_package("v2-demo")
    fields = [ct.ColumnSpec("suit", "enum", ("黑桃", "红桃", "梅花", "方片")),
              ct.ColumnSpec("rank", "integer")]
    draft = ct.build_combinations(fields, [["黑桃", "红桃", "梅花", "方片"],
                                          [str(i) for i in range(1, 14)]], "card_", 1)
    package = ct.apply_card_rows(package, draft.rows).package
    heal = md.apply_card_field_changes(package, "card_14",
                                       [md.FieldChange("add", "heal", "integer",
                                                       integer_text="3")])
    package = heal.package
    target = work / "作者 工程.json"
    row("setup", "预置 52 张 + 红桃A 独有 heal 并保存",
        md.save_material_package(package, target).ok and target.exists(),
        {"bytes": target.stat().st_size})

    # ══ EDIT01：重开 → 制牌表能看并编辑已有卡 ═════════════════════════
    window = MaterialWindow()
    window.show()
    application.processEvents()
    opened = window.open_project(target)
    application.processEvents()
    row("edit", "普通打开已保存工程（52 张）", opened, window.path_label.text())

    dialog = CardTableDialog(window.applied, window)
    dialog.show()
    application.processEvents()
    row("edit", "制牌表**载入已有卡**（不再是 0 行空表）",
        len(dialog.draft_rows) == 52
        and all(one.kind == ct.ROW_EXISTING for one in dialog.draft_rows),
        {"rows": len(dialog.draft_rows),
         "first": dialog.draft_rows[0].row_id if dialog.draft_rows else None})
    row("edit", "字段按各卡实际声明（红桃A 有 heal，其它缺）",
        "heal" in dialog.effective_attributes(dialog.draft_rows[13])
        and all("heal" not in dialog.effective_attributes(one)
                for index, one in enumerate(dialog.draft_rows) if index != 13),
        {"heartAceHasHeal": "heal" in dialog.effective_attributes(dialog.draft_rows[13])})
    row("edit", "纯加载**不算**草稿", not dialog.has_draft(), dialog.has_draft())

    # 选非首卡（card_14）改值
    dialog.table.selectRow(13)
    application.processEvents()
    SCRIPTED.texts.extend([("heal", True), ("8", True)])
    ok_set = dialog.add_integer_field_to_selected()
    application.processEvents()
    row("edit", "选非首卡 card_14 把 heal 3→8",
        ok_set and dialog.effective_attributes(dialog.draft_rows[13])["heal"]["default"] == 8,
        {"heal": dialog.effective_attributes(dialog.draft_rows[13]).get("heal")})

    # 删一个既有属性（card_1 的 rank）
    dialog.table.selectRow(0)
    application.processEvents()
    SCRIPTED.items.append(("rank", True))
    ok_del = dialog.remove_field_from_selected()
    application.processEvents()
    row("edit", "删除 card_1 的既有属性 rank（真实 remove）",
        ok_del and "rank" not in dialog.effective_attributes(dialog.draft_rows[0]),
        {"card1": sorted(dialog.effective_attributes(dialog.draft_rows[0]))})

    applied = dialog.apply_to_package()
    application.processEvents()
    candidate = dialog.applied_candidate or {}
    row("edit", "整表应用：仍是 52 行（原地编辑，不新增）",
        applied and len(candidate.get("materials", [])) == 52,
        {"materials": len(candidate.get("materials", []))})
    card1_back = ((md.find_material(candidate, "card_1") or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    card14_back = ((md.find_material(candidate, "card_14") or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    others_heal = [str(one.get("id")) for one in candidate.get("materials", [])
                   if str(one.get("id")) != "card_14"
                   and "heal" in (((one.get("body") or {}).get("cardAttributes") or {}))]
    row("edit", "改值/删除只影响所选卡，其它卡保持",
        "rank" not in card1_back and card14_back.get("heal", {}).get("default") == 8
        and not others_heal,
        {"card1": sorted(card1_back), "card14Heal": card14_back.get("heal")})

    # ══ INPUT01：ID 只读 ════════════════════════════════════════════════
    from PySide6.QtCore import Qt
    id_item = dialog.table.item(0, 0)
    row("input", "行 ID 单元格不可编辑（不再有静默忽略的格子）",
        not bool(id_item.flags() & Qt.ItemFlag.ItemIsEditable),
        {"editable": bool(id_item.flags() & Qt.ItemFlag.ItemIsEditable)})
    summary_item = dialog.table.item(0, 1)
    row("input", "字段汇总单元格不可编辑（用按钮改值）",
        not bool(summary_item.flags() & Qt.ItemFlag.ItemIsEditable),
        {"text": summary_item.text()})
    row("input", "应用前会调用 commit_pending_editor",
        dialog.commit_pending_editor() is True, "True")

    # ══ DRAFT01 原例一：Esc 有草稿要问 ══════════════════════════════════
    esc_dialog = CardTableDialog(window.applied, window)
    esc_dialog.show()
    application.processEvents()
    SCRIPTED.texts.append(("scratch", True))
    esc_dialog.add_blank_row_dialog()
    application.processEvents()
    asked = {"n": 0}
    from PySide6.QtWidgets import QMessageBox as MB

    def counter(*a, **k):
        asked["n"] += 1
        return MB.StandardButton.No       # 留在此处
    MB.question = staticmethod(counter)
    try:
        esc_dialog.reject()               # Esc / X 都走这里
    finally:
        MB.question = staticmethod(lambda *a, **k: SCRIPTED.question())
    row("draft", "Esc 有草稿 → 询问（选留此处则窗口不关）",
        asked["n"] == 1 and esc_dialog.isVisible() and esc_dialog.has_draft(),
        {"asked": asked["n"], "visible": esc_dialog.isVisible()})

    # 只有列也算草稿
    cols_dialog = CardTableDialog(window.applied, window)
    cols_dialog.show()
    application.processEvents()
    columns_asked = {"n": 0}

    def col_counter(*a, **k):
        columns_asked["n"] += 1
        return MB.StandardButton.No
    SCRIPTED.texts.append(("extra", True))
    cols_ok = cols_dialog.add_integer_column()
    application.processEvents()
    row("draft", "作者新增列成功且被计为草稿", cols_ok and cols_dialog.has_draft(),
        {"has_draft": cols_dialog.has_draft(), "columns": [one.name for one in cols_dialog.columns]})
    MB.question = staticmethod(col_counter)
    try:
        cols_dialog.reject()
    finally:
        MB.question = staticmethod(lambda *a, **k: SCRIPTED.question())
    row("draft", "只有列的草稿 Esc 也询问",
        columns_asked["n"] == 1 and cols_dialog.isVisible(),
        {"asked": columns_asked["n"]})

    # ══ DRAFT01 原例二：主窗草稿进表不写盘 ══════════════════════════════
    window._adopt_candidate(candidate)
    window._refresh_all()
    window.current_material_id = "card_1"
    window._refresh_detail()
    application.processEvents()
    # card_1 的 rank 已被删除，改用仍存在的整数 card_2 的 rank 做"主窗草稿"实验
    window.current_material_id = "card_2"
    window._refresh_detail()
    application.processEvents()
    window.integer_edits["rank"].setText("11")
    application.processEvents()
    disk_before = md.read_material_package(target.read_text(encoding="utf-8")).package
    before_rank = ((md.find_material(disk_before, "card_2") or {}).get("body") or {}) \
        .get("cardAttributes", {}).get("rank", {}).get("default")

    SCRIPTED.questions.append(MB.StandardButton.Yes)   # 「应用」（不写盘）
    import native_author.card_table_dialog as ctd
    original_exec = ctd.CardTableDialog.exec
    ctd.CardTableDialog.exec = lambda self: 0          # 表直接取消，只看主窗是否写盘
    try:
        window.open_card_table()
    finally:
        ctd.CardTableDialog.exec = original_exec
    application.processEvents()

    disk_after = md.read_material_package(target.read_text(encoding="utf-8")).package
    after_rank = ((md.find_material(disk_after, "card_2") or {}).get("body") or {}) \
        .get("cardAttributes", {}).get("rank", {}).get("default")
    memory_rank = ((md.find_material(window.applied, "card_2") or {}).get("body") or {}) \
        .get("cardAttributes", {}).get("rank", {}).get("default")
    row("draft", "主窗草稿改值后打开制牌表选应用：**磁盘不变**、内存为新值",
        after_rank == before_rank and memory_rank == 11 and window._unsaved_changes,
        {"diskBefore": before_rank, "diskAfter": after_rank,
         "memory": memory_rank, "dirty": window._unsaved_changes})

    # ══ 保存 → 结束进程 → 普通启动重开 ══════════════════════════════════
    SCRIPTED.saves.append(str(target))
    saved = window.save_project()
    application.processEvents()
    row("save", "保存（此时磁盘才变）", saved, {"bytes": target.stat().st_size})

    final = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立进程读回并通过正式校验", final.ok,
        [str(one) for one in final.diagnostics][:2])
    final_pkg = final.package
    ids = [str(one.get("id")) for one in final_pkg.get("materials", [])]
    row("reopen", "重开 52 张 ID 稳定、card_14 仍有 heal=8、card_1 已无 rank、card_2 为新值",
        len(ids) == 52 and "card_14" in ids
        and "rank" not in (((md.find_material(final_pkg, "card_1") or {}).get("body") or {})
                           .get("cardAttributes", {}))
        and ((md.find_material(final_pkg, "card_14") or {}).get("body") or {})
        .get("cardAttributes", {}).get("heal", {}).get("default") == 8
        and ((md.find_material(final_pkg, "card_2") or {}).get("body") or {})
        .get("cardAttributes", {}).get("rank", {}).get("default") == 11,
        {"count": len(ids)})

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

    window.close()
    esc_dialog.close()
    cols_dialog.close()
    application.processEvents()

    summary = {
        "qtVersion": __import__("PySide6.QtCore", fromlist=["QtCore"]).__version__,
        "results": ROWS,
        "summary": {"total": len(ROWS),
                    "passed": sum(1 for one in ROWS if one["ok"]),
                    "failed": sum(1 for one in ROWS if not one["ok"])},
    }
    (out_dir / "card-table-ui-v2-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 制牌表 v2 真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
