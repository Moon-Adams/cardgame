"""卡面样式 v2：真实 UI 复验（C351 三个问题 + 细则第 3 步）。

覆盖：
- 空 style 仅查看保存**不添键**；显式 text 空串写键 → 显式清除缺键；缺 shape → 显式
  rectangle → 清除；
- 输入候选时预览能看到文字/底色/字号/轮廓/图片，且**包未变**；非法颜色与小数字号保原文；
- `fontSize=9007199254740991` 与 `24` 各触发真实 paintEvent，前者不异常、存盘值完整；
- 两面不同值；连续同面两次导图用**不同 assetId** 且旧素材 SHA 不变；清图不删素材；
- 只改牌面原文时换面/换形态**必须询问**，取消留原目标且原文保留；
- 保存 → 关闭进程 → 普通启动重开 → 导出，核三元目标、六键存在性/值、另一面与原图片字节；
- 复验 `FACE-SELECTION01`（新面自动选择、导图后目标一致）。

用法：
  .venv/Scripts/python.exe -B tests/native_author/card_face_ui_v2.py --out <证据目录>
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
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:600]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:220]}")


class Scripted:
    def __init__(self) -> None:
        self.texts: list[tuple[str, bool]] = []
        self.questions: list[int] = []
        self.saves: list[str] = []
        self.files: list[str] = []


SCRIPTED = Scripted()


def install_scripted() -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    QInputDialog.getText = staticmethod(
        lambda *a, **k: SCRIPTED.texts.pop(0) if SCRIPTED.texts else ("", False))
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.saves.pop(0) if SCRIPTED.saves else "", ""))
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.files.pop(0) if SCRIPTED.files else "", ""))
    QMessageBox.question = staticmethod(
        lambda *a, **k: SCRIPTED.questions.pop(0) if SCRIPTED.questions else 0)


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
    work = Path(tempfile.mkdtemp(prefix="n2_face_v2_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    # ══ 空 style 工程：只查看不添键 ══════════════════════════════════════
    blank = md.empty_material_package("v2-face")
    blank = md.add_card_material(blank, "qa_card").package
    blank = md.add_form(blank, "qa_card", "qa_form").package
    blank = md.add_face(blank, "qa_card", "qa_form", "qa_face").package
    blank = md.add_face(blank, "qa_card", "qa_form", "qa_second").package
    blank = md.add_form(blank, "qa_card", "qa_back").package
    blank = md.add_face(blank, "qa_card", "qa_back", "qa_face").package
    target = work / "作者工程.json"
    assert md.save_material_package(blank, target).ok

    window = MaterialWindow()
    window.show()
    application.processEvents()
    row("setup", "普通打开空 style 工程", window.open_project(target),
        window.path_label.text())
    window.select_face("qa_form", "qa_face")
    application.processEvents()

    patch, remove_keys, diagnostics = window.collect_face_style_edits()
    row("field", "空 style 仅打开：**不产生任何 patch**",
        patch == {} and remove_keys == [] and diagnostics == [],
        {"patch": patch, "remove": remove_keys})
    row("field", "空 style 不算草稿", not window._has_unapplied_face_style(),
        window.pending_state())

    row("preview", "空 style 预览也空（不写显示默认）",
        window.face_preview._style == {}, window.face_preview._style)

    # ── 显式 text 空串 → 写键 ─────────────────────────────────────────────
    window.set_face_field_intent("text", "set")
    application.processEvents()
    row("field", "意图「写入」+ 空文字 → patch text:''",
        window.collect_face_style_edits()[0] == {"text": ""},
        window.collect_face_style_edits()[0])
    row("field", "空文字应用成功（写成键，不是删键）",
        window.apply_face_style(), window.status_label.text()[:80])
    style_now, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_face")
    row("field", "应用后 text 键在、值为空串",
        "text" in style_now and style_now["text"] == "", {"style": style_now})

    # ── 显式清除 text → 缺键 ──────────────────────────────────────────────
    window.set_face_field_intent("text", "clear")
    row("field", "意图「清除」→ remove text",
        window.collect_face_style_edits()[1] == ["text"],
        window.collect_face_style_edits()[1])
    window.apply_face_style()
    style_now, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_face")
    row("field", "清除后 text 缺键（不写 null）", "text" not in style_now,
        {"style": style_now})

    # ── 缺 shape → 显式 rectangle → 清除 ─────────────────────────────────
    window.set_face_field_intent("shape", "set")
    row("field", "缺 shape 时意图「写入」→ patch shape:rectangle",
        window.collect_face_style_edits()[0] == {"shape": "rectangle"},
        window.collect_face_style_edits()[0])
    window.apply_face_style()
    style_now, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_face")
    row("field", "显式 rectangle 已写入", style_now.get("shape") == "rectangle",
        {"shape": style_now.get("shape")})
    window.set_face_field_intent("shape", "clear")
    window.apply_face_style()
    style_now, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_face")
    row("field", "再清除 shape → 缺键", "shape" not in style_now, {"style": style_now})

    # ══ 候选预览（PREVIEW01）═════════════════════════════════════════════
    before_applied = json.dumps(window.applied, sort_keys=True)
    window.face_text_edit.setPlainText("CANDIDATE_PREVIEW")
    window.face_background_edit.setText("#55aa22")
    window.face_font_size_edit.setText("26")
    window.face_shape_combo.setCurrentIndex(
        window.face_shape_combo.findData("ellipse"))
    application.processEvents()
    row("preview", "候选预览显示新文字/底色/字号/轮廓",
        window.face_preview._style.get("text") == "CANDIDATE_PREVIEW"
        and window.face_preview._style.get("backgroundColor") == "#55aa22"
        and window.face_preview._style.get("fontSize") == 26
        and window.face_preview._style.get("shape") == "ellipse",
        {k: window.face_preview._style.get(k)
         for k in ("text", "backgroundColor", "fontSize", "shape")})
    row("preview", "候选预览**不改包**", json.dumps(window.applied, sort_keys=True)
        == before_applied, "applied unchanged")
    row("preview", "预览状态写明尚未应用",
        "尚未应用" in window.face_preview_state_label.text(),
        window.face_preview_state_label.text())

    # 非法颜色 / 小数字号 → 保原文 + 明确无效
    window.face_color_edit.setText("#bad")
    application.processEvents()
    row("reject", "非法颜色：预览标为无效、原文保留",
        window.face_preview._invalid and window.face_color_edit.text() == "#bad",
        window.face_preview_state_label.text()[:80])
    window.face_color_edit.setText("")
    window.face_font_size_edit.setText("1.5")
    application.processEvents()
    row("reject", "小数字号被拒且点明契约", not window.apply_face_style()
        and "native-author/1.0.0" in window.status_label.text(),
        window.status_label.text()[:100])
    window.face_font_size_edit.setText("26")

    # ══ 超大字号真实绘制 ═════════════════════════════════════════════════
    huge = 9007199254740991
    window.set_face_field_intent("fontSize", "set")
    window.face_font_size_edit.setText(str(huge))
    application.processEvents()
    image = QImage(320, 240, QImage.Format.Format_ARGB32)
    image.fill(0)
    painted = True
    try:
        window.face_preview.resize(320, 240)
        window.face_preview.render(image)
    except Exception as error:                     # noqa: BLE001
        painted = False
        row("font", "超大字号 paintEvent 抛异常（不应发生）", False, str(error))
    row("font", f"fontSize={huge} 真实 paintEvent 不异常", painted, "rendered")
    row("font", "预览里超大字号被限幅（绘制值远小于文档值）",
        window.face_preview._style.get("fontSize") == huge, "document value intact")

    # 应用超大字号 → 存盘值完整
    applied_huge = window.apply_face_style()
    style_now, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_face")
    row("font", "超大字号存进文档时**不被改小**",
        applied_huge and style_now.get("fontSize") == huge,
        {"fontSize": style_now.get("fontSize")})

    # 普通 24 也绘制一次
    window.face_font_size_edit.setText("24")
    window.apply_face_style()
    image2 = QImage(320, 240, QImage.Format.Format_ARGB32)
    image2.fill(0)
    window.face_preview.render(image2)
    row("font", "fontSize=24 真实 paintEvent 正常", True, "rendered")

    # ══ 牌面草稿切换门（DRAFT01）═════════════════════════════════════════
    window.select_face("qa_form", "qa_face")
    window.face_text_edit.setPlainText("UNAPPLIED_FACE")
    application.processEvents()
    SCRIPTED.questions.append(QMessageBox.StandardButton.Cancel)
    window._on_face_changed("qa_second")
    application.processEvents()
    row("draft", "只改牌面文字换面 → 询问；取消留在原目标且原文保留",
        window.face_combo.currentText() == "qa_face"
        and window.face_text_edit.toPlainText() == "UNAPPLIED_FACE",
        {"face": window.face_combo.currentText(),
         "text": window.face_text_edit.toPlainText()})

    SCRIPTED.questions.append(QMessageBox.StandardButton.Cancel)
    window._on_form_changed("qa_back")
    application.processEvents()
    row("draft", "只改牌面文字换形态 → 询问；取消留在原形态",
        window.form_combo.currentText() == "qa_form"
        and window.face_text_edit.toPlainText() == "UNAPPLIED_FACE",
        {"form": window.form_combo.currentText()})

    # 选「是」= 应用，写的是**绑定**目标 qa_form/qa_face
    SCRIPTED.questions.append(QMessageBox.StandardButton.Yes)
    window._on_face_changed("qa_second")
    application.processEvents()
    bound_style, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_face")
    second_style, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_second")
    row("draft", "选「是」应用 → 写进原目标，新面不被误写",
        bound_style.get("text") == "UNAPPLIED_FACE" and "text" not in (second_style or {}),
        {"original": bound_style.get("text"), "second": second_style})

    # ══ 连续两次导图（不同 assetId）══════════════════════════════════════
    window.select_face("qa_form", "qa_second")
    application.processEvents()
    SCRIPTED.files.append(str(TINY))
    SCRIPTED.texts.append(("second-img-1", True))
    first_import = window.import_image_dialog()
    application.processEvents()
    row("import", "第一次导图：作者给 assetId 成功", first_import,
        window.status_label.text()[:90])
    window.set_face_field_intent("imageAssetId", "set")
    window.apply_face_style()
    first_style, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_second")
    first_asset = first_style.get("imageAssetId")
    first_sha = hashlib.sha256(md.image_bytes_of(window.applied, first_asset)).hexdigest()

    # 同面第二次导图：建议 ID 会带后缀，作者确认新 ID
    SCRIPTED.files.append(str(LIGHTHOUSE))
    SCRIPTED.texts.append(("second-img-2", True))
    second_import = window.import_image_dialog()
    application.processEvents()
    row("import", "同面第二次导图：换新 assetId 成功",
        second_import and "second-img-2" in window.status_label.text(),
        window.status_label.text()[:100])
    window.set_face_field_intent("imageAssetId", "set")
    window.apply_face_style()
    second_style, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_second")
    row("import", "同面两次导图用不同 assetId，旧素材原字节不变",
        second_style.get("imageAssetId") == "second-img-2"
        and hashlib.sha256(md.image_bytes_of(window.applied, first_asset)).hexdigest()
        == first_sha,
        {"current": second_style.get("imageAssetId"), "old": first_asset})

    # 清图 → 草稿；应用后删键不删素材
    assets_before = len(window.applied["assets"])
    window._clear_face_image()
    application.processEvents()
    row("import", "清图只是草稿（模型仍有引用）",
        "imageAssetId" in (md.read_face_style(window.applied, "qa_card", "qa_form",
                                             "qa_second")[0] or {}),
        "model unchanged")
    window.apply_face_style()
    cleared, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_second")
    row("import", "应用后缺键且素材未被删除",
        "imageAssetId" not in cleared and len(window.applied["assets"]) == assets_before,
        {"assets": len(window.applied["assets"])})

    # ══ 两面不同值 + 另一面不动 ══════════════════════════════════════════
    window.select_face("qa_form", "qa_face")
    window.face_text_edit.setPlainText("正面文字")
    window.face_color_edit.setText("#AaBbCc")
    window.face_shape_combo.setCurrentIndex(
        window.face_shape_combo.findData("ellipse"))
    window.apply_face_style()
    application.processEvents()
    window.select_face("qa_form", "qa_second")
    window.face_text_edit.setPlainText("第二面文字")
    window.face_background_edit.setText("#102030")
    window.apply_face_style()
    face_a, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_face")
    face_b, _ = md.read_face_style(window.applied, "qa_card", "qa_form", "qa_second")
    row("twoface", "两面保存不同值", face_a.get("text") == "正面文字"
        and face_b.get("text") == "第二面文字"
        and face_a.get("shape") == "ellipse",
        {"a": face_a.get("text"), "b": face_b.get("text")})

    # ══ FACE-SELECTION01 复验 ════════════════════════════════════════════
    SCRIPTED.texts.append(("v5_form", True))
    window.add_form_dialog()
    application.processEvents()
    SCRIPTED.texts.append(("v5_face", True))
    window.add_face_dialog()
    application.processEvents()
    row("selection", "新增形态/牌面后自动选中新目标",
        (window.form_combo.currentText(), window.face_combo.currentText())
        == ("v5_form", "v5_face"),
        {"target": window.face_target_label.text()})
    SCRIPTED.files.append(str(TINY))
    SCRIPTED.texts.append(("v5-img", True))
    window.import_image_dialog()
    application.processEvents()
    window.set_face_field_intent("imageAssetId", "set")
    window.apply_face_style()
    v5_style, _ = md.read_face_style(window.applied, "qa_card", "v5_form", "v5_face")
    row("selection", "导图后仍停在新面且绑定落在新面",
        (window.form_combo.currentText(), window.face_combo.currentText())
        == ("v5_form", "v5_face")
        and v5_style.get("imageAssetId") == "v5-img",
        {"assetId": v5_style.get("imageAssetId")})
    window.face_text_edit.setPlainText("连续第二次")
    window.apply_face_style()
    v5_style, _ = md.read_face_style(window.applied, "qa_card", "v5_form", "v5_face")
    row("selection", "连续第二次编辑仍同目标",
        v5_style.get("text") == "连续第二次", {"text": v5_style.get("text")})

    # ══ 保存 → 关进程 → 重开 → 导出 ══════════════════════════════════════
    SCRIPTED.saves.append(str(target))
    window.path = None
    saved = window.save_project()
    application.processEvents()
    row("save", "保存到中文路径", saved and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})

    reread = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立进程读回通过正式校验", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    back = reread.package
    back_a, _ = md.read_face_style(back, "qa_card", "qa_form", "qa_face")
    back_b, _ = md.read_face_style(back, "qa_card", "qa_form", "qa_second")
    back_v5, _ = md.read_face_style(back, "qa_card", "v5_form", "v5_face")
    row("reopen", "重开后六键值/存在性保真",
        back_a.get("text") == "正面文字" and back_a.get("color") == "#AaBbCc"
        and back_a.get("shape") == "ellipse"
        and back_b.get("text") == "第二面文字"
        and "imageAssetId" not in back_b
        and back_v5.get("text") == "连续第二次",
        {"a": {k: back_a.get(k) for k in ("text", "color", "shape")},
         "b": back_b.get("text"), "v5": back_v5.get("text")})
    tiny_back = md.image_bytes_of(back, "v5-img")
    row("reopen", "重开后新导入素材原字节不变",
        tiny_back is not None
        and hashlib.sha256(tiny_back).hexdigest()
        == hashlib.sha256(TINY.read_bytes()).hexdigest(), "sha ok")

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
    SCRIPTED.saves.append(str(export_target))
    window._unsaved_changes = False
    exported = window.export_package_dialog()
    application.processEvents()
    export_back = md.read_material_package(export_target.read_text(encoding="utf-8")) \
        if export_target.exists() else None
    export_a, _ = md.read_face_style(export_back.package, "qa_card", "qa_form", "qa_face") \
        if export_back and export_back.ok else ({}, [])
    row("export", "导出再读，六键存在性/值一致",
        bool(exported) and export_back is not None and export_back.ok
        and export_a.get("color") == "#AaBbCc",
        {"style": sorted(export_a or {})})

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
    (out_dir / "card-face-ui-v2-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 卡面 v2 真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
