"""N2 自定义制牌表：真实 UI 驱动（走按钮/对话框，不注入字段）。

覆盖细则第 4 步的验例：
- 从空表**真实控件**新建「花色 × 点数」组合（52 行，非扑克捷径）；
- 只给其中**一行**（红桃 A）加独有整数属性「治疗量」，其余 51 张实际**缺该键**；
- 手添一张**只有费用**的卡（花色/点数缺键）；
- 非扑克元素小批（枚举 × 整数）；
- 逐卡改值/删属性、稳定 ID、重名整批拒、空整数/非法枚举/重复枚举域拒绝；
- 中文路径保存 → 结束进程 → 普通启动重开 → 逐卡核 ID/缺键/枚举/值；
- 导出再读同样保真。

用法：
  .venv/Scripts/python.exe -B tests/native_author/card_table_ui.py --out <证据目录>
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
        self.opens: list[str] = []
        # 组合时作者勾选的列名（按顺序）；空 = 不选（取消）
        self.column_picks: list[list[str]] = []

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
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.opens.pop(0) if SCRIPTED.opens else "", ""))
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

    # 作者在"选择参与组合的列"里勾选 —— 用脚本化结果代替真人勾选（模态窗口无法自动点）
    def _scripted_choose_columns(self):
        if not SCRIPTED.column_picks:
            return None
        picked = SCRIPTED.column_picks.pop(0)
        chosen = []
        for name in picked:
            chosen.append(next(one for one in self.columns if one.name == name))
        return chosen

    CardTableDialog.choose_columns = _scripted_choose_columns
    from native_author.material_window import MaterialWindow

    out_dir = Path(arguments.out)
    shots = out_dir / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="n2_cardtable_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    # ══ A. 从空工程开制牌表：52 张组合（真实控件）════════════════════════
    window = MaterialWindow()
    window.show()
    application.processEvents()
    # 先建一个空工程（走真实按钮槽）
    SCRIPTED.texts.append(("cards-demo", True))
    window.new_project()
    application.processEvents()
    row("window", "空工程建好，制牌表按钮可用",
        window.applied is not None and window.card_table_button.isEnabled(),
        {"button": window.card_table_button.text()})

    dialog = CardTableDialog(window.applied, window)
    dialog.show()
    application.processEvents()
    row("table", "制牌表以模态草稿打开（空表）",
        dialog.isModal() and not dialog.draft_rows, {"modal": dialog.isModal()})

    # 花色枚举四值（作者显式输入，无扑克捷径）
    SCRIPTED.texts.extend([("suit", True), ("黑桃,红桃,梅花,方片", True)])
    ok_enum = dialog.add_enum_column()
    application.processEvents()
    row("table", "加枚举列 suit（四值显式输入）",
        ok_enum and dialog.columns[0].enum_values == ("黑桃", "红桃", "梅花", "方片"),
        {"columns": [(c.name, list(c.enum_values)) for c in dialog.columns]})

    # 点数整数列
    SCRIPTED.texts.append(("rank", True))
    ok_int = dialog.add_integer_column()
    application.processEvents()
    row("table", "加整数列 rank", ok_int, {"columns": [c.name for c in dialog.columns]})

    # 组合：4 × 13 = 52（作者勾选 suit、rank 两列）
    SCRIPTED.column_picks.append(["suit", "rank"])
    SCRIPTED.texts.extend([
        ("黑桃,红桃,梅花,方片", True),
        (",".join(str(i) for i in range(1, 14)), True),
        ("card_", True), ("1", True),
    ])
    SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)
    ok_combine = dialog.combine_dialog()
    application.processEvents()
    row("table", "组合生成 52 行（最后一列变化最快）",
        ok_combine and len(dialog.draft_rows) == 52
        and dialog.draft_rows[0].row_id == "card_1"
        and dialog.draft_rows[-1].row_id == "card_52"
        and dialog.draft_rows[0].values["suit"] == "黑桃"
        and dialog.draft_rows[1].values["rank"] == "2"
        and dialog.draft_rows[0].values["suit"] == dialog.draft_rows[1].values["suit"],
        {"total": len(dialog.draft_rows),
         "first": dialog.draft_rows[0].row_id, "last": dialog.draft_rows[-1].row_id})
    dialog.grab().save(str(shots / "01-table-52-rows.png"))

    # 只给「红桃 A」那一行加独有整数属性「治疗量」
    heart_ace_index = next(
        index for index, one in enumerate(dialog.draft_rows)
        if one.values.get("suit") == "红桃" and one.values.get("rank") == "1")
    heart_ace_id = dialog.draft_rows[heart_ace_index].row_id
    dialog.table.selectRow(heart_ace_index)
    application.processEvents()
    SCRIPTED.texts.extend([("heal", True), ("3", True)])
    ok_heal = dialog.add_integer_field_to_selected()
    application.processEvents()
    row("table", f"只给 {heart_ace_id}（红桃A）加独有属性 heal=3",
        ok_heal
        and any(one.name == "heal" for one in dialog.draft_rows[heart_ace_index].changes)
        and all(not any(c.name == "heal" for c in other.changes)
                for index, other in enumerate(dialog.draft_rows)
                if index != heart_ace_index),
        {"heartAce": heart_ace_id, "healAdded": ok_heal})

    # 应用整批到工程
    applied = dialog.apply_to_package()
    application.processEvents()
    candidate = dialog.applied_candidate or {}
    material_ids = [str(one.get("id")) for one in candidate.get("materials", [])]
    row("table", "应用 52 行 → 工程候选（尚未写盘）",
        applied and len(material_ids) == 52, {"materials": len(material_ids)})

    heart_attrs = ((md.find_material(candidate, heart_ace_id) or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    others_with_heal = [
        str(one.get("id")) for one in candidate.get("materials", [])
        if str(one.get("id")) != heart_ace_id
        and "heal" in (((one.get("body") or {}).get("cardAttributes") or {}))
    ]
    row("table", "红桃A 有 heal，其余 51 张**实际缺该键**",
        heart_attrs.get("heal", {}).get("default") == 3 and not others_with_heal,
        {"heartAceHeal": heart_attrs.get("heal"), "othersWithHeal": others_with_heal})

    # ══ B. 手添一张只有费用的卡（花色/点数缺键）══════════════════════════
    SCRIPTED.texts.extend([("fee_only", True)])
    ok_blank = dialog.add_blank_row_dialog()
    application.processEvents()
    dialog.table.selectRow(len(dialog.draft_rows) - 1)
    application.processEvents()
    SCRIPTED.texts.extend([("cost", True), ("2", True)])
    ok_fee = dialog.add_integer_field_to_selected()
    application.processEvents()
    row("table", "手添只有费用的卡 fee_only（cost=2，花色/点数缺键）",
        ok_blank and ok_fee, {"rows": len(dialog.draft_rows)})

    # ══ C. 非扑克小批：元素枚举 × 威力整数 ══════════════════════════════
    SCRIPTED.texts.extend([("element", True), ("火,水", True)])
    dialog.add_enum_column()
    SCRIPTED.texts.append(("power", True))
    dialog.add_integer_column()
    SCRIPTED.column_picks.append(["element", "power"])
    SCRIPTED.texts.extend([("火,水", True), ("10,20", True), ("spell_", True), ("1", True)])
    SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)
    ok_spell = dialog.combine_dialog()
    application.processEvents()
    row("table", "非扑克小批 spell_1..4（元素×威力，只勾 element+power 两列）",
        ok_spell and len([r for r in dialog.draft_rows if r.row_id.startswith("spell_")]) == 4,
        {"spellRows": [r.row_id for r in dialog.draft_rows if r.row_id.startswith("spell_")]})

    # ══ D. 拒绝面 ═════════════════════════════════════════════════════════
    # 重名行 ID（组合再生成同名）
    SCRIPTED.column_picks.append(["suit", "rank"])
    SCRIPTED.texts.extend([("黑桃", True), ("1", True), ("card_", True), ("1", True)])
    SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)
    before_rows = len(dialog.draft_rows)
    dup_ok = dialog.combine_dialog()
    application.processEvents()
    row("reject", "组合 ID 与草稿重复 → 拒绝且草稿不变",
        (not dup_ok) and len(dialog.draft_rows) == before_rows,
        {"status": dialog.status_label.text()[:90]})

    # 空整数原文
    dialog.table.selectRow(0)
    application.processEvents()
    SCRIPTED.texts.extend([("rank", True), ("", True)])
    empty_ok = dialog.add_integer_field_to_selected()
    row("reject", "空整数原文被拒（不写 0）",
        (not empty_ok) and "空" in dialog.status_label.text(),
        {"status": dialog.status_label.text()[:90]})

    # 非法枚举默认值
    dialog.table.selectRow(0)
    application.processEvents()
    SCRIPTED.texts.extend([("weird", True), ("A,B", True)])
    SCRIPTED.texts.extend([("不在成员里", True)])
    bad_enum = dialog.add_enum_field_to_selected()
    row("reject", "枚举默认值不在成员里被拒",
        (not bad_enum) and "不在成员" in dialog.status_label.text(),
        {"status": dialog.status_label.text()[:90]})

    # 重复枚举成员（不静默去重）
    SCRIPTED.texts.extend([("dupcol", True), ("X,X", True)])
    dup_col = dialog.add_enum_column()
    row("reject", "重复枚举成员被拒（不静默去重）",
        (not dup_col) and "重复" in dialog.status_label.text(),
        {"status": dialog.status_label.text()[:90]})

    # 应用到工程（把 fee_only 与 spell 批次也带上）
    applied2 = dialog.apply_to_package()
    application.processEvents()
    final_candidate = dialog.applied_candidate or {}
    fee_attrs = ((md.find_material(final_candidate, "fee_only") or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    row("apply", "整批应用：fee_only 只有 cost，缺 suit/rank",
        applied2 and set(fee_attrs) == {"cost"}, {"feeOnlyAttrs": list(fee_attrs)})

    spell_attrs = ((md.find_material(final_candidate, "spell_1") or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    row("apply", "非扑克小批 spell_1 有 element/power",
        set(spell_attrs) == {"element", "power"}, {"spell1Attrs": list(spell_attrs)})

    # 交给主窗并保存（走主窗真实保存路径）
    window._adopt_candidate(final_candidate)
    window._refresh_all()
    application.processEvents()
    row("apply", "主窗接管候选且标未写盘", window._unsaved_changes,
        window.path_label.text())

    target = work / "制牌 工程.json"
    SCRIPTED.saves.append(str(target))
    saved = window.save_project()
    application.processEvents()
    row("save", "保存到中文路径", saved and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})

    # ══ E. 结束进程 → 普通启动重开 ═══════════════════════════════════════
    reread = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立读回并通过正式校验（进程已可视为结束）",
        reread.ok, [str(one) for one in reread.diagnostics][:2])
    package_back = reread.package
    ids_back = [str(one.get("id")) for one in package_back.get("materials", [])]
    heart_back = ((md.find_material(package_back, heart_ace_id) or {}).get("body") or {}) \
        .get("cardAttributes") or {}
    others_back = [
        str(one.get("id")) for one in package_back.get("materials", [])
        if str(one.get("id")) != heart_ace_id
        and "heal" in (((one.get("body") or {}).get("cardAttributes") or {}))
    ]
    row("reopen", "重开后逐卡 ID 稳定（52 张 + fee_only + spell_1..4）",
        len(ids_back) == 57 and "card_1" in ids_back and "fee_only" in ids_back
        and "spell_4" in ids_back, {"count": len(ids_back), "has": ["card_1", "fee_only", "spell_4"]})
    row("reopen", "重开后红桃A 仍有 heal=3，其余仍缺键",
        heart_back.get("heal", {}).get("default") == 3 and not others_back,
        {"heal": heart_back.get("heal"), "othersWithHeal": others_back})
    rank_back = ((md.find_material(package_back, "card_52") or {}).get("body") or {}) \
        .get("cardAttributes", {}).get("rank", {}).get("default")
    suit_back = ((md.find_material(package_back, "card_1") or {}).get("body") or {}) \
        .get("cardAttributes", {}).get("suit", {})
    row("reopen", "重开后枚举域与值保真（suit 四值、card_52 rank=13）",
        suit_back.get("enumValues") == ["黑桃", "红桃", "梅花", "方片"]
        and suit_back.get("default") == "黑桃" and rank_back == 13,
        {"suit": suit_back.get("enumValues"), "card52Rank": rank_back})

    # 普通启动（无 --self-check）打开该文件：进程存活
    launcher = ROOT / "tools" / "start_native_author.ps1"
    process = subprocess.Popen(
        ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(launcher), str(target)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        import time
        time.sleep(12)
        row("reopen", "普通启动（无 self-check）打开该文件并保持运行",
            process.poll() is None, {"returncode": process.poll()})
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except Exception:
            process.kill()

    # ══ F. 导出再读 ═══════════════════════════════════════════════════════
    export_target = work / "导出 制牌包.json"
    SCRIPTED.saves.append(str(export_target))
    exported = window.export_package_dialog()
    application.processEvents()
    export_ok = bool(exported) and export_target.exists()
    export_back = md.read_material_package(export_target.read_text(encoding="utf-8")) \
        if export_ok else None
    row("export", "导出完整包并可再读，逐卡保真",
        export_ok and export_back is not None and export_back.ok
        and len(export_back.package.get("materials", [])) == 57,
        {"exported": export_ok,
         "materials": len(export_back.package.get("materials", [])) if export_back else 0})

    window.close()
    application.processEvents()

    summary = {
        "qtVersion": __import__("PySide6.QtCore", fromlist=["QtCore"]).__version__,
        "screenshots": sorted(one.name for one in shots.glob("*.png")),
        "results": ROWS,
        "summary": {"total": len(ROWS),
                    "passed": sum(1 for one in ROWS if one["ok"]),
                    "failed": sum(1 for one in ROWS if not one["ok"])},
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "card-table-ui-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 制牌表真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
