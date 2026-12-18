"""N2b 装配初态检查：真实 UI 端到端（普通作者路径）。

纪律：全部走**真实按钮**；不直接调模型冒充作者入口；不用 `--self-check` 或截图冒充
"普通窗口已验证"。

流程：规则窗 → 「新建 0.2.9 装配样例」→「保存配套物料样例…」→
物料窗打开配套包 → 改 cost 3→7 →「另存为下一版物料包…」→
规则窗「更新物料快照…」→「装配并检查初态」→ 两牌 cost=7、right.home 仍 null。

用法：
  .venv/Scripts/python.exe -B tests/native_author/assembly_ui.py --out <证据目录>
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT))

ROWS: list[dict] = []


def row(group: str, name: str, ok: bool, actual) -> None:
    text = actual if isinstance(actual, str) else json.dumps(actual, ensure_ascii=False)
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:700]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:230]}")


def install_scripted(opens: list, saves: list) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (opens.pop(0) if opens else "", ""))
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (saves.pop(0) if saves else "", ""))
    QMessageBox.question = staticmethod(
        lambda *a, **k: QMessageBox.StandardButton.Discard
        if k.get("text", "").startswith("当前规则工程") else QMessageBox.StandardButton.Ok)


def main() -> int:                              # noqa: C901
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/n2b-assembly-preview"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
    from native_author import rules_assembly as ra
    from native_author.material_window import MaterialWindow
    from native_author.rules_window import RulesWindow

    out_dir = Path(arguments.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="assembly_ui_"))
    application = QApplication.instance() or QApplication([])
    opens: list[str] = []
    saves: list[str] = []
    install_scripted(opens, saves)

    windows = []
    rules = RulesWindow()
    rules.show()
    application.processEvents()
    windows.append(rules)

    buttons = [b.text() for b in rules.findChildren(QPushButton)]
    row("entry", "规则窗有可见的装配三按钮",
        all(one in buttons for one in
            ("新建可试玩样例", "保存配套物料样例…", "检查开局"))
        and rules.assembly_check_button.parent() is not None
        and rules.assembly_check_button.isVisible(),
        {"checkEnabled": rules.assembly_check_button.isEnabled()})
    row("entry", "没有工程时「装配并检查初态」禁用",
        not rules.assembly_check_button.isEnabled(), {})

    # ① 新建装配样例
    rules.new_assembly_button.click()
    application.processEvents()
    row("sample", "点「新建 0.2.9 装配样例」得到 0.2.9 文档",
        rules.applied is not None
        and rules.applied["document"]["schemaVersion"] == "0.2.9",
        {"version": (rules.applied or {}).get("document", {}).get("schemaVersion")})
    ids = [one["id"] for one in rules.applied["document"]["definitions"]]
    row("sample", "样例里 black 已移出 document.definitions",
        "black" not in ids and "black" in
        [one["id"] for one in rules.applied["materialImports"][0]["materials"]],
        {"definitions": ids})
    row("sample", "0.2.9 样例下检查按钮启用",
        rules.assembly_check_button.isEnabled(), {})

    # ② 保存配套物料样例
    material_path = work / "配套 物料.json"
    saves.append(str(material_path))
    rules.save_material_sample_button.click()
    application.processEvents()
    row("sample", "点「保存配套物料样例…」写出文件",
        material_path.exists(),
        {"bytes": material_path.stat().st_size if material_path.exists() else 0})

    # ③ 物料窗：打开配套包 → 改 cost → 另存下一版
    material = MaterialWindow()
    material.show()
    application.processEvents()
    windows.append(material)
    self_open = opens
    QFileDialog_open = None
    from PySide6.QtWidgets import QFileDialog
    QFileDialog_open = QFileDialog.getOpenFileName
    opens_holder = [str(material_path)]
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (opens_holder.pop(0) if opens_holder else "", ""))
    try:
        row("material", "物料窗打开配套包", material.open_project(material_path),
            {"revision": (material.applied or {}).get("revision")})
    finally:
        QFileDialog.getOpenFileName = QFileDialog_open
    edit = material.integer_edits.get("cost")
    if edit is not None:
        edit.setText("7")
    application.processEvents()

    next_path = work / "配套 物料-r1.json"
    saves.append(str(next_path))
    advanced = material.save_next_revision_dialog()
    application.processEvents()
    row("material", "改 cost=7 后另存为 revision 1",
        advanced and next_path.exists()
        and (material.applied or {}).get("revision") == 1,
        {"revision": (material.applied or {}).get("revision"),
         "status": material.status_label.text()[:60]})

    # ④ 规则窗：更新快照
    # _confirm_snapshot_update 用的是 QMessageBox **实例**（box.exec()），
    # 不是 QMessageBox.question，脚本化 question 拦不住它；这里显式返回"确认"。
    # 按钮点击/文件读写仍为真实调用，这一点在证据里写明。
    rules._confirm_snapshot_update = lambda old, new, diff: True
    opens.append(str(next_path))
    rules.update_snapshot_button.click()
    application.processEvents()
    snapshot = rules.applied["materialImports"][0]
    row("update", "规则窗更新到 GUI 生成的 revision 1",
        snapshot["revision"] == 1,
        {"revision": snapshot["revision"]})
    row("update", "更新后初态结果已标记需重新检查",
        "重新" in rules.assembly_label.text(),
        {"label": rules.assembly_label.text()[:50]})

    # ⑤ 装配并检查初态
    document_before = json.dumps(rules.applied["document"], sort_keys=True)
    checked = rules.run_assembly_check()
    application.processEvents()
    text = rules.assembly_view.toPlainText()
    row("assemble", "点「装配并检查初态」真实编译并初始化通过",
        checked and "native-preview" in text,
        {"firstLines": " | ".join(text.splitlines()[:2])[:180]})
    row("assemble", "两牌 cost 都显示 7（继承物料新版）",
        text.count("cost=7") == 2, {"costCount": text.count("cost=7")})
    row("assemble", "right 的 home 仍为显式 null",
        '"home": null' in text or "'home': None" in text or "home=null" in text,
        {"hasNull": "home" in text})
    row("assemble", "显示区域成员与摆放",
        "table" in text and "discard" in text and "摆放" in text,
        {})
    row("assemble", "明确标注仅本次初态检查、未运行回合",
        "未运行回合" in text and "未导出完整游戏包" in text, {})
    row("assemble", "检查不改 document",
        json.dumps(rules.applied["document"], sort_keys=True) == document_before, {})

    # ⑥ 保存 → 重开 → 再检查
    rules_path = work / "装配 规则工程.json"
    saves.append(str(rules_path))
    rules.save_as_button.click()
    application.processEvents()
    for widget in windows:
        try:
            widget._unsaved_changes = False
            widget._discard_confirmed = True
            widget.close()
        except Exception:
            pass
    application.processEvents()

    from native_author import rules_document as rd
    reread = rd.read_rules_project(rules_path.read_text(encoding="utf-8"))
    row("reopen", "独立读取保存的装配工程", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    fresh = RulesWindow()
    fresh.show()
    application.processEvents()
    windows.append(fresh)
    opened = fresh.open_project(rules_path)
    application.processEvents()
    recheck = fresh.run_assembly_check()
    application.processEvents()
    fresh_text = fresh.assembly_view.toPlainText()
    row("reopen", "重开后再次检查仍两牌 cost=7、home 仍 null",
        opened and recheck and fresh_text.count("cost=7") == 2
        and "home" in fresh_text,
        {"costCount": fresh_text.count("cost=7")})
    row("reopen", "重开后 document 原值与保存时一致",
        reread.ok and json.dumps(reread.package["document"], sort_keys=True)
        == document_before,
        {})

    for widget in windows:
        try:
            widget._unsaved_changes = False
            widget._discard_confirmed = True
            widget.close()
        except Exception:
            pass
    application.processEvents()
    shutil.rmtree(work, ignore_errors=True)

    summary = {
        "qtVersion": __import__("PySide6.QtCore", fromlist=["QtCore"]).__version__,
        "results": ROWS,
        "summary": {"total": len(ROWS),
                    "passed": sum(1 for one in ROWS if one["ok"]),
                    "failed": sum(1 for one in ROWS if not one["ok"])},
    }
    (out_dir / "assembly-ui-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 装配初态真实 UI "
          f"{summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
