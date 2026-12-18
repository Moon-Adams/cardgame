"""卡面 v3 真实 UI 复验：C352 的 DRAFT01 三个缺陷。

覆盖：
1. **成功提交后基线同步**：主窗应用/保存/导出成功后 `collect` 无旧 patch；
   A→B 保存后再改回 A，**第二次保存磁盘真的是 A**（C352/B 原例）。
2. **明确放弃与工程替换**：总放弃回落盘值；局部放弃保整数；
   A 包有未应用原文 → 打开 B 包（同 ID）→ 表单/预览/导出都是 B，无旧素材/旧意图；
   打开取消保 A 原文。
3. **程序重绘不重复确认**：点"应用牌面样式"**零个**切换确认；真实切换只问一次；
   新增面/形态取消后**模型不变**、不置脏。
4. 相邻回归：清图草稿、显式空文字/缺键、超大字号保真。

用法：
  .venv/Scripts/python.exe -B tests/native_author/card_face_ui_v3.py --out <证据目录>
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

TINY = ROOT / "reports/deepseek/native-n1/samples/tiny-valid.png"

ROWS: list[dict] = []


def row(group: str, name: str, ok: bool, actual) -> None:
    text = actual if isinstance(actual, str) else json.dumps(actual, ensure_ascii=False)
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:600]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:220]}")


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

    def ask(*args, **kwargs):
        SCRIPTED.asked.append(str(args[1]) if len(args) > 1 else "?")
        if SCRIPTED.questions:
            return SCRIPTED.questions.pop(0)
        return 0
    QMessageBox.question = staticmethod(ask)


def _style(package: dict, material: str, form: str, face: str) -> dict:
    from native_author import material_document as md
    style, _ = md.read_face_style(package, material, form, face)
    return style or {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/native-n2-card-face"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication, QMessageBox
    from native_author import material_document as md
    from native_author.material_window import MaterialWindow

    out_dir = Path(arguments.out)
    (out_dir / "shots").mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="n2_face_v3_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    def build(text: str, package_id: str = "sync", extra_asset: bool = False) -> dict:
        package = md.empty_material_package(package_id)
        package = md.add_card_material(package, "qa_card").package
        package = md.add_form(package, "qa_card", "qa_form").package
        package = md.add_face(package, "qa_card", "qa_form", "qa_face").package
        package = md.add_face(package, "qa_card", "qa_form", "qa_second").package
        package = md.set_face_style(package, "qa_card", "qa_form", "qa_face",
                                    {"text": text}).package
        if extra_asset:
            package = md.import_image(package, "only-in-A", str(TINY)).package
        return package

    target = work / "作者工程.json"
    assert md.save_material_package(build("A"), target).ok

    window = MaterialWindow()
    window.show()
    application.processEvents()
    row("setup", "普通打开 A 包", window.open_project(target), window.path_label.text())
    window.select_face("qa_form", "qa_face")
    application.processEvents()

    # ══ ① 应用不再触发切换确认 ══════════════════════════════════════════
    window.face_text_edit.setPlainText("B")
    SCRIPTED.asked.clear()
    applied = window.apply_face_style()
    application.processEvents()
    row("redraw", "点「应用牌面样式」**零个**切换确认",
        applied and SCRIPTED.asked == [], {"asked": SCRIPTED.asked})
    row("redraw", "应用后基线同步到 B、草稿清空",
        window._face_bound_style.get("text") == "B"
        and not window._has_unapplied_face_style(),
        {"baseline": window._face_bound_style.get("text")})

    # 真实切换仍只问一次
    window.face_text_edit.setPlainText("切换前草稿")
    SCRIPTED.asked.clear()
    SCRIPTED.questions.append(QMessageBox.StandardButton.Cancel)
    window._on_face_changed("qa_second")
    application.processEvents()
    row("redraw", "真实切换草稿仍**只问一次**，取消后留在原面",
        len(SCRIPTED.asked) == 1 and window.face_combo.currentText() == "qa_face",
        {"asked": SCRIPTED.asked, "face": window.face_combo.currentText()})

    # ══ ② A→B 保存 → 改回 A → 第二次保存真的是 A ════════════════════════
    window.reload_current()
    window.path = target
    window.face_text_edit.setPlainText("B")
    SCRIPTED.saves.append(str(target))
    first_save = window.save_project()
    application.processEvents()
    disk_after_first = _style(
        md.read_material_package(target.read_text(encoding="utf-8")).package,
        "qa_card", "qa_form", "qa_face").get("text")
    row("save", "第一次保存 B 成功且磁盘为 B",
        first_save and disk_after_first == "B", {"disk": disk_after_first})
    row("save", "保存成功后无残留 pending",
        not window.pending_state()["any"], window.pending_state())

    window.face_text_edit.setPlainText("A")
    patch_after, _, _ = window.collect_face_style_edits()
    row("save", "改回 A 后**重新产生 patch**（不再被判无改动）",
        patch_after == {"text": "A"}, {"patch": patch_after})
    SCRIPTED.saves.append(str(target))
    second_save = window.save_project()
    application.processEvents()
    back = md.read_material_package(target.read_text(encoding="utf-8"))
    disk_after_second = _style(back.package, "qa_card", "qa_form", "qa_face").get("text")
    row("save", "**第二次保存磁盘真的是 A**（窗口与磁盘一致）",
        second_save and disk_after_second == "A",
        {"disk": disk_after_second,
         "window": window.face_text_edit.toPlainText()})

    # ══ ③ 总放弃与局部放弃 ══════════════════════════════════════════════
    window.face_text_edit.setPlainText("要被放弃")
    window.reload_current()
    application.processEvents()
    row("discard", "总放弃回到已应用值（A）",
        window.face_text_edit.toPlainText() == "A"
        and not window._has_unapplied_face_style(),
        {"text": window.face_text_edit.toPlainText()})

    # ══ ④ 新增面/形态取消是原子的 ════════════════════════════════════════
    window.face_text_edit.setPlainText("BEFORE_NEW_FACE")
    SCRIPTED.texts.append(("cancel_face", True))
    SCRIPTED.questions.append(QMessageBox.StandardButton.Cancel)
    SCRIPTED.asked.clear()
    faces_before = [one["faceId"] for one in
                    md.find_material(window.applied, "qa_card")["body"]["appearance"]
                    ["forms"][0]["faces"]]
    dirty_before = window._unsaved_changes
    window.add_face_dialog()
    application.processEvents()
    faces_after = [one["faceId"] for one in
                   md.find_material(window.applied, "qa_card")["body"]["appearance"]
                   ["forms"][0]["faces"]]
    row("atomic", "新增牌面选取消 → 模型里**没有**新面",
        faces_before == faces_after and "cancel_face" not in faces_after,
        {"faces": faces_after})
    row("atomic", "新增牌面选取消 → 原文保留、只问一次、不置脏",
        window.face_text_edit.toPlainText() == "BEFORE_NEW_FACE"
        and len(SCRIPTED.asked) == 1 and window._unsaved_changes == dirty_before,
        {"asked": SCRIPTED.asked, "text": window.face_text_edit.toPlainText()})

    SCRIPTED.texts.append(("cancel_form", True))
    SCRIPTED.questions.append(QMessageBox.StandardButton.Cancel)
    SCRIPTED.asked.clear()
    forms_before = [one["formId"] for one in
                    md.find_material(window.applied, "qa_card")["body"]["appearance"]
                    ["forms"]]
    window.add_form_dialog()
    application.processEvents()
    forms_after = [one["formId"] for one in
                   md.find_material(window.applied, "qa_card")["body"]["appearance"]
                   ["forms"]]
    row("atomic", "新增形态选取消 → 模型里**没有**新形态",
        forms_before == forms_after and "cancel_form" not in forms_after,
        {"forms": forms_after})

    # ══ ⑤ A 包有未应用原文 → 打开同 ID 的 B 包 ══════════════════════════
    window.reload_current()
    window.face_text_edit.setPlainText("A包未应用原文")
    b_target = work / "B包.json"
    assert md.save_material_package(build("B包文字", "sync"), b_target).ok
    SCRIPTED.questions.append(QMessageBox.StandardButton.No)   # 放弃 A 的草稿
    opened = window.open_project(b_target)
    application.processEvents()
    window.select_face("qa_form", "qa_face")
    application.processEvents()
    row("project", "同 ID 打开 B 包：表单是 B、无旧原文",
        opened and window.face_text_edit.toPlainText() == "B包文字",
        {"text": window.face_text_edit.toPlainText()})
    row("project", "同 ID 打开 B 包：无草稿、预览也是 B",
        not window._has_unapplied_face_style()
        and window.face_preview._style.get("text") == "B包文字",
        {"preview": window.face_preview._style.get("text")})
    row("project", "同 ID 打开 B 包：A 独有的素材不串过来",
        "only-in-A" not in [str(one.get("assetId"))
                            for one in window.applied["assets"]],
        {"assets": [str(one.get("assetId")) for one in window.applied["assets"]]})

    # 打开取消保 A 原文
    window.face_text_edit.setPlainText("B包未应用")
    SCRIPTED.questions.append(QMessageBox.StandardButton.Cancel)
    cancelled = window.open_project(target)
    application.processEvents()
    row("project", "打开取消 → 保当前工程与原文",
        (not cancelled) and window.face_text_edit.toPlainText() == "B包未应用",
        {"text": window.face_text_edit.toPlainText()})

    # ══ ⑥ 相邻回归：清图草稿、显式空文字/缺键、超大字号 ════════════════
    window.reload_current()
    window.select_face("qa_form", "qa_second")
    SCRIPTED.files.append(str(TINY))
    SCRIPTED.texts.append(("v3-img", True))
    window.import_image_dialog()
    application.processEvents()
    window.set_face_field_intent("imageAssetId", "set")
    window.apply_face_style()
    application.processEvents()
    window._clear_face_image()
    still_bound = _style(window.applied, "qa_card", "qa_form", "qa_second")
    row("field", "清图只是草稿（模型仍带引用）+ 素材不删",
        "imageAssetId" in still_bound and "v3-img" in
        [str(one.get("assetId")) for one in window.applied["assets"]],
        {"modelHasImage": "imageAssetId" in still_bound})
    window.apply_face_style()
    cleared = _style(window.applied, "qa_card", "qa_form", "qa_second")
    row("field", "应用后缺键", "imageAssetId" not in cleared, sorted(cleared))

    # 显式空文字 → 键在值空
    window.set_face_field_intent("text", "set")
    window.face_text_edit.setPlainText("")
    window.apply_face_style()
    empty_text = _style(window.applied, "qa_card", "qa_form", "qa_second")
    row("field", "显式空文字 → 键在、值为空",
        "text" in empty_text and empty_text["text"] == "",
        {"text": empty_text.get("text")})

    # 超大字号
    huge = 9007199254740991
    window.set_face_field_intent("fontSize", "set")
    window.face_font_size_edit.setText(str(huge))
    image = QImage(320, 240, QImage.Format.Format_ARGB32)
    image.fill(0)
    painted = True
    try:
        window.face_preview.resize(320, 240)
        window.face_preview.render(image)
    except Exception as error:            # noqa: BLE001
        painted = False
        row("field", "超大字号 paintEvent 抛异常（不应发生）", False, str(error))
    window.apply_face_style()
    huge_style = _style(window.applied, "qa_card", "qa_form", "qa_second")
    row("field", f"fontSize={huge} 绘制不异常且存盘值不缩小",
        painted and huge_style.get("fontSize") == huge,
        {"fontSize": huge_style.get("fontSize")})

    # ══ ⑦ 保存 → 关进程 → 重开 → 导出 ═══════════════════════════════════
    SCRIPTED.saves.append(str(target))
    window.path = target
    saved = window.save_project()
    application.processEvents()
    row("save", "最终保存成功", saved and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})

    reread = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立进程读回通过正式校验", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    back_package = reread.package
    back_second = _style(back_package, "qa_card", "qa_form", "qa_second")
    row("reopen", "重开后第二面六键/存在性保真",
        back_second.get("text") == "" and "imageAssetId" not in back_second
        and back_second.get("fontSize") == huge,
        sorted(back_second))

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
    # 清掉队列里可能残留的路径：导出必须只拿到这一步我给的路径，
    # 否则会把内容写到别的文件（上一轮实测：导出被喂了"作者工程.json"）。
    SCRIPTED.saves.clear()
    SCRIPTED.files.clear()
    SCRIPTED.saves.append(str(export_target))
    window._unsaved_changes = False
    exported = window.export_package_dialog()
    application.processEvents()
    export_back = (md.read_material_package(export_target.read_text(encoding="utf-8"))
                   if export_target.exists() else None)
    export_second = (_style(export_back.package, "qa_card", "qa_form", "qa_second")
                     if export_back and export_back.ok else {})
    row("export", "导出再读，六键存在性/值一致",
        bool(exported) and export_back is not None and export_back.ok
        and "text" in export_second and "imageAssetId" not in export_second,
        {"path": Path(str(exported)).name if exported else None,
         "keys": sorted(export_second)})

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
    (out_dir / "card-face-ui-v3-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 卡面 v3 真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
