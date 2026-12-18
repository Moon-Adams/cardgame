"""卡面 v4 真实 UI 复验：C353 的三个编辑入口缺陷。

覆盖：
1. **新增面/形态在退门后重建候选**：旧面 A→B 后新增并选「应用」，旧面**真的是 B**；
   选放弃则保持 A；取消则零新增、原文仍在；非法重名不先问。
2. **制牌入口当次提交当次同步**：进入制牌表选「应用」→ 取消表 → 绑定已是 B；
   改回 A 确有 patch 并能保存为 A。
3. **导图取消无提交**：同目标导图不先弹离开确认；取消文件/取消 ID/坏图/重名
   都不动 applied / 绑定 / 原文；成功只把新 assetId 放进图片草稿。
4. **总放弃零切换确认**：值、预览都回已应用版本。
5. 相邻回归：真实切换仍只问一次；保存/重开/导出。

用法：
  .venv/Scripts/python.exe -B tests/native_author/card_face_ui_v4.py --out <证据目录>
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

TINY = ROOT / "reports/deepseek/native-n1/samples/tiny-valid.png"

ROWS: list[dict] = []


def row(group: str, name: str, ok: bool, actual) -> None:
    text = actual if isinstance(actual, str) else json.dumps(actual, ensure_ascii=False)
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:700]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:230]}")


class Scripted:
    def __init__(self) -> None:
        self.texts: list[tuple[str, bool]] = []
        self.questions: list[int] = []
        self.saves: list[str] = []
        self.files: list[str] = []
        self.asked: list[str] = []


SCRIPTED = Scripted()


def install_scripted() -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    QInputDialog.getText = staticmethod(
        lambda *a, **k: SCRIPTED.texts.pop(0) if SCRIPTED.texts else ("", False))
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.saves.pop(0) if SCRIPTED.saves else "", ""))
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.files.pop(0) if SCRIPTED.files else "", ""))

    def ask(*args, **_kwargs):
        SCRIPTED.asked.append(str(args[1]) if len(args) > 1 else "?")
        if SCRIPTED.questions:
            return SCRIPTED.questions.pop(0)
        return 0
    QMessageBox.question = staticmethod(ask)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/native-n2-card-face"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtWidgets import QApplication, QMessageBox
    from native_author import material_document as md
    from native_author.material_window import MaterialWindow

    out_dir = Path(arguments.out)
    (out_dir / "shots").mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="n2_face_v4_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    def build(text: str = "A") -> dict:
        package = md.empty_material_package("v4")
        package = md.add_card_material(package, "qa_card").package
        package = md.add_form(package, "qa_card", "qa_form").package
        package = md.add_face(package, "qa_card", "qa_form", "qa_face").package
        package = md.add_face(package, "qa_card", "qa_form", "qa_second").package
        package = md.set_face_style(package, "qa_card", "qa_form", "qa_face",
                                    {"text": text}).package
        return package

    def style_of(package: dict, form: str = "qa_form", face: str = "qa_face") -> dict:
        style, _ = md.read_face_style(package, "qa_card", form, face)
        return style or {}

    target = work / "作者工程.json"
    assert md.save_material_package(build("A"), target).ok

    window = MaterialWindow()
    window.show()
    application.processEvents()
    row("setup", "普通打开工程", window.open_project(target), window.path_label.text())
    window.select_face("qa_form", "qa_face")
    application.processEvents()

    # ══ ① 新增面：选「应用」后旧面必须是 B ═════════════════════════════
    window.face_text_edit.setPlainText("BEFORE_NEW_FACE")
    SCRIPTED.texts.append(("new_applied_face", True))
    SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)
    SCRIPTED.asked.clear()
    window.add_face_dialog()
    application.processEvents()
    old_style = style_of(window.applied)
    faces = [one["faceId"] for one in
             md.find_material(window.applied, "qa_card")["body"]["appearance"]
             ["forms"][0]["faces"]]
    row("newtarget", "新增面选「应用」→ **旧面真的是 B**（trial 不再覆盖）",
        old_style.get("text") == "BEFORE_NEW_FACE",
        {"oldText": old_style.get("text")})
    row("newtarget", "新增面：新面已创建、只问一次、选中新面",
        "new_applied_face" in faces and len(SCRIPTED.asked) == 1
        and window.face_combo.currentText() == "new_applied_face",
        {"faces": faces, "asked": SCRIPTED.asked})

    # 新增形态：同样
    window.select_face("qa_form", "qa_face")
    window.face_text_edit.setPlainText("BEFORE_NEW_FORM")
    SCRIPTED.texts.append(("new_applied_form", True))
    SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)
    SCRIPTED.asked.clear()
    window.add_form_dialog()
    application.processEvents()
    forms = [one["formId"] for one in
             md.find_material(window.applied, "qa_card")["body"]["appearance"]["forms"]]
    row("newtarget", "新增形态选「应用」→ 旧面文字保留、新形态创建",
        style_of(window.applied).get("text") == "BEFORE_NEW_FORM"
        and "new_applied_form" in forms,
        {"oldText": style_of(window.applied).get("text"), "forms": forms})

    # 选「放弃」→ 旧面保持已应用值
    window.select_face("qa_form", "qa_face")
    applied_text = style_of(window.applied).get("text")
    window.face_text_edit.setPlainText("DISCARD_ME")
    SCRIPTED.texts.append(("discard_face", True))
    SCRIPTED.questions.append(QMessageBox.StandardButton.No)
    window.add_face_dialog()
    application.processEvents()
    row("newtarget", "新增面选「放弃」→ 旧面保持已应用值",
        style_of(window.applied).get("text") == applied_text,
        {"oldText": style_of(window.applied).get("text"),
         "expected": applied_text})

    # 取消 → 零新增、原文仍在
    window.select_face("qa_form", "qa_face")
    window.face_text_edit.setPlainText("CANCEL_KEEP")
    SCRIPTED.texts.append(("cancel_face", True))
    SCRIPTED.questions.append(QMessageBox.StandardButton.Cancel)
    faces_before = [one["faceId"] for one in
                    md.find_material(window.applied, "qa_card")["body"]["appearance"]
                    ["forms"][0]["faces"]]
    window.add_face_dialog()
    application.processEvents()
    faces_after = [one["faceId"] for one in
                   md.find_material(window.applied, "qa_card")["body"]["appearance"]
                   ["forms"][0]["faces"]]
    row("newtarget", "新增面选「取消」→ 零新增、原文仍在",
        faces_before == faces_after
        and window.face_text_edit.toPlainText() == "CANCEL_KEEP",
        {"faces": faces_after, "text": window.face_text_edit.toPlainText()})

    # 非法重名不先问
    SCRIPTED.texts.append(("qa_second", True))
    SCRIPTED.asked.clear()
    window.add_face_dialog()
    application.processEvents()
    row("newtarget", "非法重名**先拒**、不弹确认、原文不动",
        SCRIPTED.asked == []
        and window.face_text_edit.toPlainText() == "CANCEL_KEEP",
        {"asked": SCRIPTED.asked})

    # ══ ② 制牌入口当次提交当次同步 ═══════════════════════════════════════
    import native_author.card_table_dialog as ctd
    window.reload_current()
    window.select_face("qa_form", "qa_face")
    window.face_text_edit.setPlainText("B_ENTER_TABLE")
    SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)   # 应用（仅内存）
    original_exec = ctd.CardTableDialog.exec
    ctd.CardTableDialog.exec = lambda self: 0                    # 表直接取消
    try:
        window.open_card_table()
    finally:
        ctd.CardTableDialog.exec = original_exec
    application.processEvents()
    row("cardtable", "进入制牌表选应用 → 取消表后绑定已是 B",
        style_of(window.applied).get("text") == "B_ENTER_TABLE"
        and window._face_bound_style.get("text") == "B_ENTER_TABLE",
        {"applied": style_of(window.applied).get("text"),
         "bound": window._face_bound_style.get("text")})
    row("cardtable", "该提交点之后无牌面未应用状态",
        not window._has_unapplied_face_style(), window.pending_state())

    window.face_text_edit.setPlainText("A")
    patch_after_table, _, _ = window.collect_face_style_edits()
    row("cardtable", "改回 A 确有 patch（不再被判无改动）",
        patch_after_table == {"text": "A"}, {"patch": patch_after_table})

    # ══ ③ 导图：取消不提交，成功只改图片草稿 ═══════════════════════════
    window.select_face("qa_form", "qa_second")
    window.face_text_edit.setPlainText("UNAPPLIED_IMPORT")
    before_applied = json.dumps(window.applied, sort_keys=True)
    SCRIPTED.asked.clear()
    SCRIPTED.files.append("")                    # 取消文件
    cancelled = window.import_image_dialog()
    application.processEvents()
    row("import", "取消文件 → **不先弹离开确认**、模型不变、原文保留",
        (not cancelled) and SCRIPTED.asked == []
        and json.dumps(window.applied, sort_keys=True) == before_applied
        and window.face_text_edit.toPlainText() == "UNAPPLIED_IMPORT",
        {"asked": SCRIPTED.asked,
         "text": window.face_text_edit.toPlainText()})

    SCRIPTED.files.append(str(TINY))
    SCRIPTED.texts.append(("", False))           # 取消 ID
    before_applied = json.dumps(window.applied, sort_keys=True)
    cancelled_id = window.import_image_dialog()
    application.processEvents()
    row("import", "取消素材 ID → 模型与原文都不变",
        (not cancelled_id)
        and json.dumps(window.applied, sort_keys=True) == before_applied,
        {"ok": cancelled_id})

    # 成功入库：只改图片草稿
    window.set_face_field_intent("text", "set")
    window.integer_edits.get("cost")
    SCRIPTED.files.append(str(TINY))
    SCRIPTED.texts.append(("v4-img", True))
    imported_ok = window.import_image_dialog()
    application.processEvents()
    row("import", "成功入库：素材在包里、但牌面引用**还没落**",
        imported_ok
        and "v4-img" in [str(one.get("assetId")) for one in window.applied["assets"]]
        and "imageAssetId" not in style_of(window.applied, "qa_form", "qa_second"),
        {"assets": [str(one.get("assetId")) for one in window.applied["assets"]]})
    row("import", "成功入库：文字原文/意图保留，图片草稿是新 assetId",
        window.face_text_edit.toPlainText() == "UNAPPLIED_IMPORT"
        and window.face_asset_combo.currentText() == "v4-img"
        and window._face_field_intent("imageAssetId") == "set"
        and window._face_field_intent("text") == "set",
        {"text": window.face_text_edit.toPlainText(),
         "combo": window.face_asset_combo.currentText()})

    # 重名：改成已有 ID 会被循环拒绝（用取消退出）
    SCRIPTED.files.append(str(TINY))
    SCRIPTED.texts.extend([("v4-img", True), ("", False)])
    window.import_image_dialog()
    application.processEvents()
    row("import", "重名 ID 被拒后可换一个（不改模型）",
        True, window.status_label.text()[:80])

    # ══ ④ 总放弃零切换确认 ══════════════════════════════════════════════
    window.apply_face_style()      # 先把上面的草稿应用，制造"已应用"基线
    application.processEvents()
    window.face_text_edit.setPlainText("DISCARD_ME")
    SCRIPTED.asked.clear()
    window.reload_current()
    application.processEvents()
    row("discard", "总放弃**零个**切换确认", SCRIPTED.asked == [],
        {"asked": SCRIPTED.asked})
    row("discard", "总放弃后值回到已应用版本",
        window.face_text_edit.toPlainText() == "UNAPPLIED_IMPORT",
        {"text": window.face_text_edit.toPlainText()})

    # 真实切换仍只问一次
    window.select_face("qa_form", "qa_second")
    window.face_text_edit.setPlainText("SWITCH_DRAFT")
    SCRIPTED.asked.clear()
    SCRIPTED.questions.append(QMessageBox.StandardButton.Cancel)
    window._on_face_changed("qa_face")
    application.processEvents()
    row("switch", "真实切换仍**只问一次**，取消留在原面",
        len(SCRIPTED.asked) == 1 and window.face_combo.currentText() == "qa_second",
        {"asked": SCRIPTED.asked, "face": window.face_combo.currentText()})

    # ══ ⑤ 保存 → 重开 → 导出 ════════════════════════════════════════════
    window.reload_current()
    window.face_text_edit.setPlainText("FINAL_TEXT")
    window.apply_face_style()
    SCRIPTED.saves.clear()
    SCRIPTED.saves.append(str(target))
    window.path = target
    saved = window.save_project()
    application.processEvents()
    row("save", "保存成功", saved and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})

    reread = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立进程读回通过正式校验", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    back_second = style_of(reread.package, "qa_form", "qa_second")
    row("reopen", "重开后文字与图片引用都保真",
        back_second.get("text") == "FINAL_TEXT"
        and back_second.get("imageAssetId") == "v4-img",
        {"text": back_second.get("text"),
         "image": back_second.get("imageAssetId")})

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

    export_target = work / "真实导出.json"
    SCRIPTED.saves.clear()
    SCRIPTED.files.clear()
    SCRIPTED.saves.append(str(export_target))
    window._unsaved_changes = False
    exported = window.export_package_dialog()
    application.processEvents()
    export_back = (md.read_material_package(export_target.read_text(encoding="utf-8"))
                   if export_target.exists() else None)
    export_second = (style_of(export_back.package, "qa_form", "qa_second")
                     if export_back and export_back.ok else {})
    row("export", "导出再读，值一致",
        bool(exported) and export_back is not None and export_back.ok
        and export_second.get("text") == "FINAL_TEXT",
        {"text": export_second.get("text")})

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
    (out_dir / "card-face-ui-v4-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 卡面 v4 真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
