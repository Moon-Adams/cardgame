"""N2A 第 3 步：真实 UI 端到端——物料窗另存下一版 → 规则窗更新 → 保存 → 重开。

全部走真实按钮；不手改 JSON。

用法：
  .venv/Scripts/python.exe -B tests/native_author/next_revision_ui.py --out <证据目录>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

TINY_PNG = ROOT / "reports" / "deepseek" / "native-n1" / "samples" / "tiny-valid.png"
ROWS: list[dict] = []


def row(group: str, name: str, ok: bool, actual) -> None:
    text = actual if isinstance(actual, str) else json.dumps(actual, ensure_ascii=False)
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:700]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:230]}")


def install_scripted(opens: list, saves: list, answers: dict) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (opens.pop(0) if opens else "", ""))
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (saves.pop(0) if saves else "", ""))
    QMessageBox.question = staticmethod(
        lambda *a, **k: answers.get("value", QMessageBox.StandardButton.Ok))


def main() -> int:                              # noqa: C901
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/n2a-next-revision"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
    from native_author import material_document as md
    from native_author import rules_document as rd
    from native_author.material_window import MaterialWindow
    from native_author.rules_window import RulesWindow

    out_dir = Path(arguments.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="nextrev_ui_"))
    application = QApplication.instance() or QApplication([])
    opens: list[str] = []
    saves: list[str] = []
    answers = {"value": QMessageBox.StandardButton.Ok}
    install_scripted(opens, saves, answers)

    # ── 造原始包（revision 0），带图与整数字段 ───────────────────────────
    package = md.empty_material_package("shop")
    package = md.add_card_material(package, "card_a").package
    package = md.add_form(package, "card_a", "front").package
    package = md.add_face(package, "card_a", "front", "default").package
    added = md.import_image(package, "art", TINY_PNG,
                            package_path="assets/art.png")
    package = added.package
    package = md.set_face_style(package, "card_a", "front", "default",
                                {"text": "旧牌面", "imageAssetId": "art"}).package
    package = md.apply_card_field_changes(package, "card_a", [
        md.FieldChange("add", "cost", "integer", integer_text="3")]).package
    source = work / "物料 工程.json"
    assert md.save_material_package(package, source).ok
    source_bytes = source.read_bytes()
    source_sha = hashlib.sha256(source_bytes).hexdigest()

    windows = []
    material_window = MaterialWindow()
    material_window.show()
    application.processEvents()
    windows.append(material_window)
    row("setup", "打开原始物料工程 (revision 0)",
        material_window.open_project(source), {"revision": material_window.applied["revision"]})

    material_window.sections.setCurrentIndex(2)
    application.processEvents()
    buttons = [b.text() for b in material_window.findChildren(QPushButton)]
    row("entry", "物料窗有可见的「另存下一版…」按钮",
        "另存下一版…" in buttons
        and material_window.next_revision_button.parent() is not None
        and material_window.next_revision_button.isVisible(),
        {"visible": material_window.next_revision_button.isVisible()})

    # ── 改草稿：整数与牌面文字 ───────────────────────────────────────────
    material_window.sections.setCurrentIndex(0)
    edit = material_window.integer_edits.get("cost")
    edit.setText("321")
    application.processEvents()
    row("draft", "在当前控件里改整数草稿（未应用）", edit.text() == "321",
        {"cost": edit.text()})

    # ── 取消一次：草稿/基线/旧文件都不许变 ──────────────────────────────
    answers["value"] = QMessageBox.StandardButton.Cancel
    before_applied = json.dumps(material_window.applied, sort_keys=True)
    cancelled = material_window.save_next_revision_dialog()
    row("cancel", "取消增版 → 草稿/模型/旧文件全部不变",
        (not cancelled)
        and json.dumps(material_window.applied, sort_keys=True) == before_applied
        and material_window.path == source
        and source.read_bytes() == source_bytes
        and material_window.integer_edits["cost"].text() == "321",
        {"status": material_window.status_label.text()[:60]})

    # ── 成功另存下一版 ──────────────────────────────────────────────────
    answers["value"] = QMessageBox.StandardButton.Ok
    next_path = work / "物料 工程-r1.json"
    saves.append(str(next_path))
    advanced = material_window.save_next_revision_dialog()
    row("produce", "成功另存为 revision 1（新文件、原文件不动）",
        advanced and next_path.exists()
        and material_window.applied["revision"] == 1
        and material_window.path == next_path
        and source.read_bytes() == source_bytes,
        {"revision": material_window.applied["revision"],
         "sourceUntouched": source.read_bytes() == source_bytes})
    on_disk = json.loads(next_path.read_text(encoding="utf-8"))
    row("produce", "新文件含当前草稿值且 packageId/formatVersion 不变",
        on_disk["materials"][0]["body"]["cardAttributes"]["cost"]["default"] == 321
        and on_disk["packageId"] == "shop"
        and on_disk["formatVersion"] == package["formatVersion"],
        {"cost": on_disk["materials"][0]["body"]["cardAttributes"]["cost"]["default"],
         "packageId": on_disk["packageId"]})

    # ── 普通保存不再增版 ────────────────────────────────────────────────
    material_window.save_project()
    again = json.loads(next_path.read_text(encoding="utf-8"))
    row("produce", "普通保存不再次增版", again["revision"] == 1,
        {"revision": again["revision"]})

    # ── 同路径拒（不借另存覆盖源文件）──────────────────────────────────
    row("reject", "另存目标与当前文件相同 → 拒绝且源文件不变",
        (lambda: (
            saves.append(str(next_path)),
            (not material_window.save_next_revision_dialog())
            and "同一个文件" in material_window.status_label.text()
            and next_path.exists()))()[-1],
        {"status": material_window.status_label.text()[:60]})

    # ── 规则窗：导入旧包 → 更新到 GUI 生成的新版 ────────────────────────
    rules_window = RulesWindow()
    rules_window.show()
    application.processEvents()
    windows.append(rules_window)
    rules_window.new_button.click()
    application.processEvents()
    opens.append(str(source))
    rules_window.import_button.click()
    application.processEvents()
    old_import_id = rules_window.applied["materialImports"][0]["importId"]
    document_before = json.dumps(rules_window.applied["document"], sort_keys=True)
    row("consume", "规则窗先导入**旧包**（revision 0）",
        len(rules_window.applied["materialImports"]) == 1
        and rules_window.applied["materialImports"][0]["revision"] == 0,
        {"revision": rules_window.applied["materialImports"][0]["revision"]})

    captured: dict = {}
    rules_window._confirm_snapshot_update = (
        lambda old, new, diff: captured.update(diff) or True)
    opens.append(str(next_path))
    rules_window.update_snapshot_button.click()
    application.processEvents()
    snapshot = rules_window.applied["materialImports"][0]
    row("consume", "用 GUI 生成的新版更新成功（不手改 JSON）",
        snapshot["revision"] == 1
        and snapshot["importId"] == old_import_id
        and json.dumps(rules_window.applied["document"], sort_keys=True)
        == document_before,
        {"revision": snapshot["revision"],
         "importIdStable": snapshot["importId"] == old_import_id})
    row("consume", "更新后规则里能看到草稿值 321",
        snapshot["materials"][0]["body"]["cardAttributes"]["cost"]["default"] == 321,
        {"cost": snapshot["materials"][0]["body"]["cardAttributes"]["cost"]["default"]})

    # ── 保存 → 结束进程 → 重开 ──────────────────────────────────────────
    rules_target = work / "规则工程 中文.json"
    saves.append(str(rules_target))
    rules_window.save_as_button.click()
    application.processEvents()

    for widget in windows:
        try:
            widget._unsaved_changes = False
            widget._discard_confirmed = True
            widget.close()
        except Exception:
            pass
    application.processEvents()

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT / "python")
    environment.pop("QT_QPA_PLATFORM", None)
    process = subprocess.Popen(
        [str(ROOT / ".venv" / "Scripts" / "python.exe"), "-B", "-m", "native_author",
         "--rules", str(rules_target)],
        cwd=str(ROOT), env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(7)
    exited = process.poll()
    if exited is None:
        process.terminate()
        try:
            process.wait(timeout=15)
        except Exception:
            process.kill()
    stderr_text = ""
    try:
        stderr_text = process.stderr.read().decode("utf-8", "replace")
    except Exception:
        pass
    row("reopen", "`--rules` 子进程启动不报打开失败",
        "打开规则工程失败" not in stderr_text,
        {"stderr": stderr_text.strip()[:150] or "（无）"})

    reread = rd.read_rules_project(rules_target.read_text(encoding="utf-8"))
    row("reopen", "独立读回：revision 1、cost 321、importId 与 document 保原值",
        reread.ok
        and reread.package["materialImports"][0]["revision"] == 1
        and reread.package["materialImports"][0]["materials"][0]["body"]
        ["cardAttributes"]["cost"]["default"] == 321
        and reread.package["materialImports"][0]["importId"] == old_import_id
        and json.dumps(reread.package["document"], sort_keys=True) == document_before,
        {"ok": reread.ok,
         "revision": reread.package["materialImports"][0]["revision"]
         if reread.ok else None})

    # ── 素材字节与来源文件未变 ──────────────────────────────────────────
    new_snapshot = reread.package["materialImports"][0]
    original_bytes = md.image_bytes_of(package, "art")
    row("reopen", "素材原字节一致、来源物料文件 SHA 未变",
        md.image_bytes_of(new_snapshot, "art") == original_bytes
        and hashlib.sha256(source.read_bytes()).hexdigest() == source_sha,
        {"imageBytes": len(original_bytes or b""),
         "sourceSha": source_sha[:16]})

    import shutil
    shutil.rmtree(work, ignore_errors=True)

    summary = {
        "qtVersion": __import__("PySide6.QtCore", fromlist=["QtCore"]).__version__,
        "results": ROWS,
        "summary": {"total": len(ROWS),
                    "passed": sum(1 for one in ROWS if one["ok"]),
                    "failed": sum(1 for one in ROWS if not one["ok"])},
    }
    (out_dir / "next-revision-ui-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 下一版物料包真实 UI "
          f"{summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
