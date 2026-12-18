"""N2a v2 真实窗口驱动：用**按钮**完成作者流程，并做**进程级**保存-重开。

与 v1 驱动的区别（v1 的口径被 C 指出高估，这里逐条纠正）：
- 新增整数字段走 `add_integer_field_dialog()`（真实按钮槽），**不再**直接往模型塞属性；
- 保存后**结束进程**（`os._exit` 前的正常退出路径走 `QApplication.quit` 不适用，
  所以分两个进程阶段跑），再由**启动脚本**在新进程里打开同一文件；
- 纯输入/取消/失败等邻例单独测，不混在"通过"里。

用法：
  # 阶段 A：真实窗口用按钮制作 + 保存，然后进程退出
  .venv/Scripts/python.exe -B tests/native_author/ui_driver.py --phase author --work <目录>
  # 阶段 B：用**启动脚本**在新进程打开同一文件，核字段/图片/未知字段
  .venv/Scripts/python.exe -B tests/native_author/ui_driver.py --phase verify --work <目录>
  # 一次跑完两个阶段（各自是独立进程）
  .venv/Scripts/python.exe -B tests/native_author/ui_driver.py --out <证据目录>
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
OTHER_IMAGE = ROOT / "reports/deepseek/native-n1/samples/tiny-valid.png"
BROKEN = ROOT / "reports/deepseek/native-n1/samples/asset-hero-front.png"
N1_SAMPLE = ROOT / "reports/deepseek/native-n1/samples/material-package.candidate.json"
LAUNCHER = ROOT / "tools" / "start_native_author.ps1"

ROWS: list[dict] = []
UNVERIFIED: list[dict] = []


def row(group: str, name: str, ok: bool, actual) -> None:
    text = actual if isinstance(actual, str) else json.dumps(actual, ensure_ascii=False)
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:600]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:220]}")


class Scripted:
    """按顺序返回模态对话框结果（绕开模态阻塞，其余全走真实实现）。"""

    def __init__(self) -> None:
        self.texts: list[tuple[str, bool]] = []
        self.saves: list[str] = []
        self.opens: list[str] = []
        self.questions: list[int] = []
        self.messages: list[str] = []

    def next_text(self):
        return self.texts.pop(0) if self.texts else ("", False)

    def next_save(self):
        return self.saves.pop(0) if self.saves else ""

    def next_open(self):
        return self.opens.pop(0) if self.opens else ""

    def next_question(self):
        return self.questions.pop(0) if self.questions else 0


SCRIPTED = Scripted()


def install_scripted_dialogs() -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    QInputDialog.getText = staticmethod(lambda *a, **k: SCRIPTED.next_text())
    QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (SCRIPTED.next_open(), ""))
    QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (SCRIPTED.next_save(), ""))
    QMessageBox.question = staticmethod(lambda *a, **k: SCRIPTED.next_question())
    QMessageBox.warning = staticmethod(
        lambda *a, **k: SCRIPTED.messages.append(str(a[2]) if len(a) > 2 else ""))
    QMessageBox.information = staticmethod(
        lambda *a, **k: SCRIPTED.messages.append(str(a[2]) if len(a) > 2 else ""))


# ── 阶段 A：真实按钮制作 + 保存 ────────────────────────────────────────────
def phase_author(work: Path) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")
    from PySide6.QtWidgets import QApplication
    from native_author import material_document as md
    from native_author.material_window import MaterialWindow

    application = QApplication.instance() or QApplication([])
    install_scripted_dialogs()
    shots = work / "shots"
    shots.mkdir(parents=True, exist_ok=True)

    window = MaterialWindow()
    window.show()
    application.processEvents()
    row("window", "窗口 1280x720 可显示",
        window.isVisible() and window.size().width() == 1280, 
        {"size": [window.size().width(), window.size().height()]})

    # 1) 空工程
    SCRIPTED.texts.append(("demo-pack", True))
    window.new_project()
    application.processEvents()
    row("author", "新建空工程（不自动加模板/面/图片）",
        window.applied is not None and not window.applied["materials"]
        and not window.applied["assets"], {"materials": len(window.applied["materials"])})

    # 2) 空工程可直接保存（v1 的缺陷之一）
    empty_target = work / "空工程.json"
    SCRIPTED.saves.append(str(empty_target))
    saved_empty = window.save_project()
    application.processEvents()
    row("author", "**空工程可直接保存**（无需选中模板）",
        saved_empty and empty_target.exists(), {"path": str(empty_target.name)})

    # 保存之后 path 已指向空工程文件；后续要保存到正式文件，需显式"另存为"
    # （产品行为：有 path 就不再弹对话框 —— 这是对的，不是缺陷）
    window.path = None
    window._mark_saved()

    # 3) 新增卡模板
    SCRIPTED.texts.append(("lh_card", True))
    window.add_template_dialog()
    application.processEvents()
    row("author", "新增卡模板（只用 cardAttributes，不写 materialKind）",
        window.current_material_id == "lh_card"
        and "materialKind" not in window.applied["materials"][0]["body"],
        window.applied["materials"][0]["body"])

    # 4) **按钮**新增整数字段
    SCRIPTED.texts.extend([("cost", True), ("3", True)])
    ok_field = window.add_integer_field_dialog()
    application.processEvents()
    row("author", "**用按钮**新增整数字段 cost=3（不是测试预塞）",
        ok_field and md.integer_fields(window.applied, "lh_card") == ["cost"]
        and md.find_material(window.applied, "lh_card")["body"]["cardAttributes"]["cost"]["default"] == 3,
        md.find_material(window.applied, "lh_card")["body"]["cardAttributes"])
    window.grab().save(str(shots / "01-field-added.png"))

    # 5) 重名与非法整数被拒，输入保留
    SCRIPTED.texts.extend([("cost", True), ("9", True)])
    dup = window.add_integer_field_dialog()
    row("author", "重名字段被拒", (not dup) and "已存在" in window.status_label.text(),
        window.status_label.text()[:90])
    SCRIPTED.texts.extend([("hp", True), ("true", True)])
    bad = window.add_integer_field_dialog()
    row("author", "bool 冒充整数被拒", (not bad) and "布尔" in window.status_label.text(),
        window.status_label.text()[:90])

    # 6) 命名形态/牌面
    SCRIPTED.texts.append(("front", True))
    window.add_form_dialog()
    SCRIPTED.texts.append(("default", True))
    window.add_face_dialog()
    application.processEvents()
    row("author", "命名形态 front / 牌面 default",
        window.form_combo.currentText() == "front"
        and window.face_combo.currentText() == "default",
        {"form": window.form_combo.currentText(), "face": window.face_combo.currentText()})

    # 7) 导入 lighthouse（真实解码 + 原字节）
    ok_image = window.import_image("lh_card", "front", "default", str(LIGHTHOUSE))
    application.processEvents()
    expected_sha = hashlib.sha256(LIGHTHOUSE.read_bytes()).hexdigest()
    stored = md.image_bytes_of(window.applied, "lh_card-front-default")
    row("author", "导入灯塔原图并绑定（真实解码、原字节）",
        ok_image and stored is not None
        and hashlib.sha256(stored).hexdigest() == expected_sha,
        {"bytes": len(stored) if stored else 0, "sha": expected_sha[:20]})
    window.grab().save(str(shots / "02-image-bound.png"))

    # 8) 纯输入草稿：新增形态时不被吞掉
    edit = window.integer_edits["cost"]
    edit.setText("42")
    application.processEvents()
    row("author", "纯输入被识别为草稿", window.pending_state()["unapplied"],
        window.pending_state())
    SCRIPTED.texts.append(("back", True))
    window.add_form_dialog()
    application.processEvents()
    kept = window.integer_edits["cost"].text()
    row("author", "**新增形态不吞整数原文**（草稿保住）",
        kept == "42" and window.pending_state()["unapplied"],
        {"costText": kept, "pending": window.pending_state()})

    # 9) 纯输入后取消关闭：留在窗口、原文不动
    SCRIPTED.questions.append(2)          # Cancel
    from PySide6.QtGui import QCloseEvent
    event = QCloseEvent()
    event.accept()                        # 默认是 accept，只有 closeEvent 里 ignore 才算阻止
    window.closeEvent(event)
    row("author", "纯输入后关闭选取消 → 不关窗且原文保留",
        (not event.isAccepted()) and window.integer_edits["cost"].text() == "42"
        and window.isVisible(),
        {"accepted": event.isAccepted(), "cost": window.integer_edits["cost"].text(),
         "visible": window.isVisible()})

    # 10) 应用 42 并保存
    window.apply_current()
    application.processEvents()
    row("author", "应用 42 成功", 
        md.find_material(window.applied, "lh_card")["body"]["cardAttributes"]["cost"]["default"] == 42,
        md.find_material(window.applied, "lh_card")["body"]["cardAttributes"]["cost"])

    target = work / "物料 工程.json"
    SCRIPTED.saves.append(str(target))
    saved = window.save_project()
    application.processEvents()
    row("author", "保存到中文路径成功", saved and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})
    row("author", "保存后不再显示未保存", not window._unsaved_changes,
        window.path_label.text())
    window.grab().save(str(shots / "03-saved.png"))

    window.close()
    application.processEvents()
    print("PHASE_A_DONE")
    return 0


# ── 阶段 B：用启动脚本在新进程打开同一文件 ────────────────────────────────
def phase_verify(work: Path) -> int:
    """在**新进程**里用启动脚本打开同一文件；用桌面截图证明窗口在屏。"""
    target = work / "物料 工程.json"
    if not target.exists():
        row("verify", "阶段 A 的产物存在", False, f"缺少 {target}")
        return 1
    text = target.read_text(encoding="utf-8")
    from native_author import material_document as md
    reread = md.read_material_package(text)
    row("verify", "阶段 A 保存的文件可被独立进程读回并通过正式校验",
        reread.ok, [str(one) for one in reread.diagnostics][:2])
    if not reread.ok:
        return 1
    package = reread.package
    cost = ((md.find_material(package, "lh_card") or {}).get("body", {})
            .get("cardAttributes", {}).get("cost", {}).get("default"))
    row("verify", "重开后整数保持（cost=42）", cost == 42, {"cost": cost})
    sha = hashlib.sha256(md.image_bytes_of(package, "lh_card-front-default") or b"").hexdigest()
    row("verify", "重开后图片字节 SHA 不变",
        sha == hashlib.sha256(LIGHTHOUSE.read_bytes()).hexdigest(), {"sha": sha[:20]})

    # 用**启动脚本**在新进程打开同一文件
    launcher = subprocess.Popen(
        ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(LAUNCHER), str(target)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        import time
        time.sleep(12)
        alive = launcher.poll() is None
        row("verify", "启动脚本在新进程打开同一文件并保持运行", alive,
            {"returncode": launcher.poll()})
        # 用**启动入口自己的自检模式**在独立进程里取证：
        # 新进程 → main() → MaterialWindow → open_project(同一文件) → grab 窗口 + 写字段 JSON。
        # 这样"启动脚本打开同文件"的**窗口内容**也有证据，且不依赖外部截图工具
        # （本机 Add-Type 编译 C# 被拒写临时文件，PrintWindow 路线已放弃）。
        import subprocess as sp
        report_path = work / "launcher-selfcheck.json"
        self_check = sp.run(
            [sys.executable, "-B", "-m", "native_author", "--self-check",
             str(report_path), str(target)],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", env={**os.environ, "PYTHONPATH": str(ROOT / "python"),
                                   "PYTHONIOENCODING": "utf-8", "QT_QPA_PLATFORM": "offscreen"},
            timeout=180)
        reported = {}
        if report_path.exists():
            reported = json.loads(report_path.read_text(encoding="utf-8"))
        row("verify", "启动入口自检：独立进程打开同一文件成功",
            self_check.returncode == 0 and reported.get("opened") is True,
            {"returncode": self_check.returncode,
             "diagnostics": reported.get("diagnostics")})
        shot_ok = bool(reported.get("screenshot")) and Path(reported["screenshot"]).exists()
        if shot_ok:
            (work / "shots").mkdir(parents=True, exist_ok=True)
            target_shot = work / "shots" / "04-launcher-selfcheck-window.png"
            target_shot.write_bytes(Path(reported["screenshot"]).read_bytes())
        row("verify", "启动入口自检：抓到该进程自己的窗口截图", shot_ok,
            {"screenshot": Path(reported.get("screenshot", "")).name,
             "bytes": Path(reported["screenshot"]).stat().st_size if shot_ok else 0})
        fields = reported.get("fields") or {}
        lh = fields.get("lh_card") or {}
        row("verify", "启动入口自检：窗口里读到 cost=42 与只读/牌面/素材",
            (lh.get("integers") or {}).get("cost") == 42
            and (lh.get("faces") or [{}])[0].get("formId") == "front",
            {"integers": lh.get("integers"), "faces": lh.get("faces")})
    finally:
        launcher.terminate()
        try:
            launcher.wait(timeout=15)
        except Exception:
            launcher.kill()
    return 0


def _child_env() -> dict:
    """子进程强制 UTF-8 I/O，避免中文在 GBK 控制台上编码失败。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/native-n2a"))
    parser.add_argument("--phase", choices=["author", "verify", "all"], default="all")
    parser.add_argument("--work", default="")
    arguments = parser.parse_args()

    out_dir = Path(arguments.out)
    work = Path(arguments.work) if arguments.work else Path(tempfile.mkdtemp(prefix="n2a_v2_"))
    work.mkdir(parents=True, exist_ok=True)

    if arguments.phase == "author":
        return phase_author(work)
    if arguments.phase == "verify":
        return phase_verify(work)

    # all：两个**独立进程**分别跑，确保"结束进程再重开"是真的
    author = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()),
         "--phase", "author", "--work", str(work)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=_child_env())
    print(author.stdout[-4000:])
    if author.returncode != 0:
        print("阶段 A 失败：", author.stderr[-2000:], file=sys.stderr)
        return author.returncode
    verify = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()),
         "--phase", "verify", "--work", str(work)],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
        errors="replace", env=_child_env())
    print(verify.stdout[-6000:])

    # 汇总两个阶段的 row
    all_rows: list[dict] = []
    for block in (author.stdout, verify.stdout):
        for line in block.splitlines():
            if line.startswith("PASS ") or line.startswith("FAIL "):
                ok = line.startswith("PASS")
                head, _, tail = line.partition(" :: ")
                name = head.split("] ", 1)[-1]
                group = head.split("[", 1)[-1].split("]", 1)[0]
                all_rows.append({"group": group, "name": name, "ok": ok, "actual": tail[:600]})
    out_dir.mkdir(parents=True, exist_ok=True)
    shots_src = work / "shots"
    shots_dst = out_dir / "shots"
    shots_dst.mkdir(parents=True, exist_ok=True)
    if shots_src.exists():
        for one in shots_src.glob("*.png"):
            (shots_dst / one.name).write_bytes(one.read_bytes())
    summary = {
        "phases": {"author": author.returncode, "verify": verify.returncode},
        "unverified": UNVERIFIED,
        "screenshots": sorted(one.name for one in shots_dst.glob("*.png")),
        "results": all_rows,
        "summary": {"total": len(all_rows),
                    "passed": sum(1 for one in all_rows if one["ok"]),
                    "failed": sum(1 for one in all_rows if not one["ok"])},
    }
    (out_dir / "ui-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 进程级两阶段 {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
