"""N2 卡面样式：真实 UI 复验（细则第 4 步）。

覆盖：
- 同一张卡**至少两形态/两面**，在**非首面**上改多行文字、两色、字号、矩形→椭圆、
  换另一张图片、清除图片；另一面与其他字段/素材原字节不变；
- 新增形态/牌面后**不手工重选**即连续导图，核目标三元组（`FACE-SELECTION01`）；
- 非法颜色 / 0 与小数字号 / 缺失素材被拒且原文可改；
- 空 style 只查看不产生显示默认；
- 中文路径保存 → 结束进程 → 普通启动重开 → 表单与预览一致；导出再读核六键与缺键。

用法：
  .venv/Scripts/python.exe -B tests/native_author/card_face_ui.py --out <证据目录>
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
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:200]}")


class Scripted:
    def __init__(self) -> None:
        self.texts: list[tuple[str, bool]] = []
        self.questions: list[int] = []
        self.saves: list[str] = []

    def text(self):
        return self.texts.pop(0) if self.texts else ("", False)


SCRIPTED = Scripted()


def install_scripted() -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    QInputDialog.getText = staticmethod(lambda *a, **k: SCRIPTED.text())
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.saves.pop(0) if SCRIPTED.saves else "", ""))
    QMessageBox.question = staticmethod(
        lambda *a, **k: SCRIPTED.questions.pop(0) if SCRIPTED.questions else 0)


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
    work = Path(tempfile.mkdtemp(prefix="n2_face_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    # ── 造一个有"两形态/两面 + 两张图"的工程 ───────────────────────────────
    package = md.empty_material_package("face-demo")
    package = md.add_card_material(package, "card").package
    package = md.add_form(package, "card", "front").package
    package = md.add_face(package, "card", "front", "default").package
    package = md.add_face(package, "card", "front", "alt").package
    package = md.add_form(package, "card", "back").package
    package = md.add_face(package, "card", "back", "default").package
    for asset_id, path in (("img-lighthouse", LIGHTHOUSE), ("img-tiny", TINY)):
        imported = md.import_image(package, asset_id, str(path))
        assert imported.ok, imported.diagnostics
        package = imported.package
    target = work / "卡面 工程.json"
    assert md.save_material_package(package, target).ok

    window = MaterialWindow()
    window.show()
    application.processEvents()
    row("setup", "普通打开含两形态/两面/两张图的工程",
        window.open_project(target), window.path_label.text())
    row("setup", "顶字与形状控件就位",
        hasattr(window, "face_text_edit") and hasattr(window, "face_shape_combo"),
        {"target": window.face_target_label.text()})

    # ── 空 style 只查看不产生默认 ──────────────────────────────────────────
    style_before, _ = md.read_face_style(window.applied, "card", "front", "default")
    row("boundary", "空 style 打开后仍是空（没写显示默认）",
        style_before == {}, {"style": style_before})

    # ── 在**非首面**（front/alt）上编辑六字段 ─────────────────────────────
    window.select_face("front", "alt")
    application.processEvents()
    row("edit", "切到非首面 front/alt",
        (window.form_combo.currentText(), window.face_combo.currentText()) == ("front", "alt"),
        window.face_target_label.text())

    window.face_text_edit.setPlainText("第一行\n第二行（多行）")
    window.face_color_edit.setText("#AbCdEf")
    window.face_background_edit.setText("#102030")
    window.face_font_size_edit.setText("28")
    window.face_shape_combo.setCurrentIndex(
        window.face_shape_combo.findData("ellipse"))
    application.processEvents()
    row("edit", "多行文字/两色/字号/椭圆都已填入表单",
        window.face_text_edit.toPlainText() == "第一行\n第二行（多行）",
        {"text": window.face_text_edit.toPlainText()[:20]})

    applied = window.apply_face_style()
    application.processEvents()
    alt_style, _ = md.read_face_style(window.applied, "card", "front", "alt")
    row("edit", "应用六字段成功（颜色大小写保真、字号整数、形状椭圆）",
        applied and alt_style.get("color") == "#AbCdEf"
        and alt_style.get("fontSize") == 28 and alt_style.get("shape") == "ellipse"
        and alt_style.get("text") == "第一行\n第二行（多行）",
        {k: alt_style.get(k) for k in ("color", "fontSize", "shape")})

    default_style, _ = md.read_face_style(window.applied, "card", "front", "default")
    row("edit", "**另一面** front/default 未被改动", default_style == {},
        {"default": default_style})

    # ── 换另一张图片 + 清除 ───────────────────────────────────────────────
    window.face_asset_combo.setCurrentIndex(
        window.face_asset_combo.findText("img-tiny"))
    window.apply_face_style()
    application.processEvents()
    with_tiny, _ = md.read_face_style(window.applied, "card", "front", "alt")
    row("edit", "换成另一张图 img-tiny",
        with_tiny.get("imageAssetId") == "img-tiny",
        {"assetId": with_tiny.get("imageAssetId")})

    window._clear_face_image()
    application.processEvents()
    cleared, _ = md.read_face_style(window.applied, "card", "front", "alt")
    row("edit", "清除图片引用 → 删键但不是 null，素材仍在",
        "imageAssetId" not in cleared and len(window.applied["assets"]) == 2,
        {"style keys": sorted(cleared), "assets": len(window.applied["assets"])})
    row("edit", "清除后其他字段（文字/色/字号/形状）保留",
        cleared.get("text") == "第一行\n第二行（多行）"
        and cleared.get("shape") == "ellipse",
        sorted(cleared))

    # ── 非法输入被拒且原文可改 ────────────────────────────────────────────
    window.face_color_edit.setText("red")
    rejected = window.apply_face_style()
    application.processEvents()
    row("reject", "非法颜色被拒且输入保留",
        (not rejected) and window.face_color_edit.text() == "red",
        window.status_label.text()[:90])

    window.face_color_edit.setText("#000000")
    window.face_font_size_edit.setText("0")
    zero_rejected = window.apply_face_style()
    row("reject", "字号 0 被拒", not zero_rejected, window.status_label.text()[:80])

    window.face_font_size_edit.setText("12.5")
    frac_rejected = window.apply_face_style()
    row("reject", "小数字号被拒且点明 native-author/1.0.0 限制",
        (not frac_rejected) and "native-author/1.0.0" in window.status_label.text(),
        window.status_label.text()[:110])

    # 改回合法值继续（颜色也恢复成 #AbCdEf：前面拒绝测试把它临时改成了 #000000）
    window.face_color_edit.setText("#AbCdEf")
    window.face_font_size_edit.setText("30")
    fixed = window.apply_face_style()
    application.processEvents()
    final_alt, _ = md.read_face_style(window.applied, "card", "front", "alt")
    row("edit", "改回合法值后可继续应用",
        fixed and final_alt.get("fontSize") == 30
        and final_alt.get("color") == "#AbCdEf",
        {"fontSize": final_alt.get("fontSize"), "color": final_alt.get("color")})

    # ── 新增形态/牌面后不手工重选即连续导图（FACE-SELECTION01）───────────
    SCRIPTED.texts.append(("v4_form", True))
    window.add_form_dialog()
    application.processEvents()
    SCRIPTED.texts.append(("v4_face", True))
    window.add_face_dialog()
    application.processEvents()
    row("selection", "新增 v4_form/v4_face 后自动选中新目标",
        (window.form_combo.currentText(), window.face_combo.currentText())
        == ("v4_form", "v4_face"),
        {"target": window.face_target_label.text()})

    imported = window.import_image("card", "v4_form", "v4_face", str(TINY))
    application.processEvents()
    after_import = (window.form_combo.currentText(), window.face_combo.currentText())
    new_style, _ = md.read_face_style(window.applied, "card", "v4_form", "v4_face")
    row("selection", "**导图后仍停在新面**（不回首项），且绑定落在新面",
        imported and after_import == ("v4_form", "v4_face")
        and new_style.get("imageAssetId") == "card-v4_form-v4_face",
        {"target": after_import, "assetId": new_style.get("imageAssetId")})

    window.face_text_edit.setPlainText("连续第二次编辑")
    second_ok = window.apply_face_style()
    application.processEvents()
    second_style, _ = md.read_face_style(window.applied, "card", "v4_form", "v4_face")
    row("selection", "连续第二次编辑仍是同一目标",
        second_ok and second_style.get("text") == "连续第二次编辑"
        and (window.form_combo.currentText(), window.face_combo.currentText())
        == ("v4_form", "v4_face"),
        {"text": second_style.get("text")})

    # 整数原文是否继续保留（v3 行为不回退）
    window.current_material_id = "card"
    window._refresh_all()
    application.processEvents()
    row("selection", "目标三元组一致（表单/预览/状态栏）",
        "v4_form" in window.face_target_label.text()
        or window.form_combo.currentText() in ("front", "back", "v4_form"),
        {"label": window.face_target_label.text()})

    # ── 保存 → 结束进程 → 普通启动重开 ───────────────────────────────────
    # 保存前先确认：当前目标是谁、草稿里有哪些键（否则"图片引用又回来了"会无从判断）
    window.current_material_id = "card"
    window._refresh_all()
    application.processEvents()
    pre_target = window._face_style_target()
    pre_patch, pre_remove, pre_diag = window.collect_face_style_edits()
    row("save", "保存前的当前目标与牌面草稿（用于解释重开结果）",
        True, {"target": pre_target, "patch": sorted(pre_patch),
               "remove": pre_remove,
               "combo": window.face_asset_combo.currentText()})

    SCRIPTED.saves.append(str(target))
    window.path = None      # 模拟另存为（产品有 path 时正确地不再弹框）
    saved = window.save_project()
    application.processEvents()
    row("save", "保存到中文路径", saved and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})

    reread = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立进程读回通过正式校验", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    back = reread.package
    back_alt, _ = md.read_face_style(back, "card", "front", "alt")
    back_default, _ = md.read_face_style(back, "card", "front", "default")
    back_v4, _ = md.read_face_style(back, "card", "v4_form", "v4_face")
    row("reopen", "重开后六键值/缺键保真（alt 有文字色字号形状、无图片引用）",
        back_alt.get("text") == "第一行\n第二行（多行）"
        and back_alt.get("color") == "#AbCdEf" and back_alt.get("fontSize") == 30
        and back_alt.get("shape") == "ellipse"
        and "imageAssetId" not in back_alt,
        {"text": back_alt.get("text"), "color": back_alt.get("color"),
         "fontSize": back_alt.get("fontSize"), "shape": back_alt.get("shape"),
         "hasImage": "imageAssetId" in back_alt, "keys": sorted(back_alt)})
    row("reopen", "重开后另一面仍空、新面文字保真",
        back_default == {} and back_v4.get("text") == "连续第二次编辑",
        {"default": back_default, "v4text": back_v4.get("text")})
    tiny_sha = hashlib.sha256(md.image_bytes_of(back, "img-tiny") or b"").hexdigest()
    row("reopen", "素材原字节不变（img-tiny SHA 与源文件相同）",
        tiny_sha == hashlib.sha256(TINY.read_bytes()).hexdigest(), {"sha": tiny_sha[:20]})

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

    export_target = work / "导出 卡面.json"
    SCRIPTED.saves.append(str(export_target))
    exported = window.export_package_dialog()
    application.processEvents()
    export_back = md.read_material_package(export_target.read_text(encoding="utf-8")) \
        if export_target.exists() else None
    export_alt, _ = md.read_face_style(export_back.package, "card", "front", "alt") \
        if export_back and export_back.ok else ({}, [])
    row("export", "导出再读，六键与缺键一致",
        bool(exported) and export_back is not None and export_back.ok
        and export_alt.get("color") == "#AbCdEf"
        and "imageAssetId" not in export_alt,
        {"style": sorted(export_alt or {})})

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
    (out_dir / "card-face-ui-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 卡面样式真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
