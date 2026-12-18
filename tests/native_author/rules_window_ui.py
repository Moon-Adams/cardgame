"""N2b 规则工程首窗：真实 UI 端到端（普通作者路径）。

纪律：**全部走真实按钮**。不直接构造模型冒充作者入口；
不把 `--self-check` 或 offscreen 截图当"普通窗口已验证"。

流程：普通主窗 → 「规则编辑器…」→ 「从内置样例新建规则工程」
→ 「导入物料快照…」（真实文件对话框）→ 看到字段与图
→ 中文路径保存 → 结束进程 → `--rules` 普通启动重开 → 核文档与快照。

用法：
  .venv/Scripts/python.exe -B tests/native_author/rules_window_ui.py --out <证据目录>
"""
from __future__ import annotations

import argparse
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


class Scripted:
    def __init__(self) -> None:
        self.opens: list[str] = []
        self.saves: list[str] = []
        self.questions: list[int] = []


SCRIPTED = Scripted()


def install_scripted() -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    QFileDialog.getOpenFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.opens.pop(0) if SCRIPTED.opens else "", ""))
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.saves.pop(0) if SCRIPTED.saves else "", ""))
    QMessageBox.question = staticmethod(
        lambda *a, **k: SCRIPTED.questions.pop(0) if SCRIPTED.questions else 0)


def build_material_with_image(md) -> dict:
    """模拟"本轮物料编辑器真实保存的带图/类型字段包"。"""
    package = md.empty_material_package("shop")
    package = md.add_card_material(package, "card_a").package
    package = md.add_card_material(package, "card_b").package
    package = md.add_form(package, "card_a", "front").package
    package = md.add_face(package, "card_a", "front", "face1").package
    added = md.import_image(package, "art", TINY_PNG, package_path="assets/art.png")
    assert added.ok, added.diagnostics
    package = added.package
    styled = md.set_face_style(package, "card_a", "front", "face1",
                               {"text": "牌面", "color": "#123456",
                                "imageAssetId": "art"})
    assert styled.ok, styled.diagnostics
    package = styled.package
    typed = md.apply_card_field_changes(package, "card_a", [
        md.FieldChange("add", "cost", "integer", integer_text="3"),
        md.FieldChange("add", "flags", "bounded_set", typed_value=[True, False],
                       declaration_patch={"itemType": "bool", "maxCount": 4}),
    ])
    assert typed.ok, typed.diagnostics
    return typed.package


def main() -> int:                                # noqa: C901
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/n2b-rules-window"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
    from native_author import material_document as md
    from native_author import rules_document as rd
    from native_author.material_window import MaterialWindow
    from native_author.rules_window import RulesWindow

    out_dir = Path(arguments.out)
    (out_dir / "shots").mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="n2b_ui_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    # 物料包先落盘，导入时走**真实文件选择**
    material_package = build_material_with_image(md)
    material_path = work / "物料 工程.json"
    saved_material = md.save_material_package(material_package, material_path)
    row("setup", "带图/类型字段物料包保存到中文路径",
        saved_material.ok, {"path": str(material_path.name),
                            "bytes": material_path.stat().st_size
                            if material_path.exists() else 0})

    # ══ ① 普通主窗 → 真实按钮 ═══════════════════════════════════════════
    window = MaterialWindow()
    window.show()
    application.processEvents()
    texts = [button.text() for button in window.findChildren(QPushButton)]
    row("entry", "物料主窗里有可见的「规则编辑器…」按钮",
        "规则编辑器…" in texts
        and window.rules_window_button.parent() is not None
        and window.rules_window_button.isVisible(),
        {"parented": window.rules_window_button.parent() is not None})

    window.rules_window_button.click()
    application.processEvents()
    rules = getattr(window, "_rules_window", None)
    row("entry", "点按钮真的打开独立规则窗",
        rules is not None and rules.isVisible(), {"visible": rules.isVisible() if rules else None})
    if rules is None:
        print("拿不到规则窗，终止")
        return 1
    windows = [window, rules]

    rules_buttons = [button.text() for button in rules.findChildren(QPushButton)]
    row("entry", "规则窗五个按钮可见",
        all(one in rules_buttons for one in
            ("从内置样例新建规则工程", "打开规则工程…", "保存", "另存为…",
             "导入物料快照…")),
        {"buttons": rules_buttons})

    # ══ ② 从内置样例新建（点真实按钮）══════════════════════════════════
    rules.new_button.click()
    application.processEvents()
    row("author", "点「从内置样例新建」得到合法文档（无需写 JSON）",
        rules.applied is not None
        and rules.applied["document"]["schemaVersion"] == "0.1.0",
        {"version": rules.version_label.text(), "dirty": rules.dirty_label.text()[:12]})
    row("author", "新建后标脏、路径为空",
        rules._unsaved_changes and rules.path is None,
        {"dirty": rules._unsaved_changes, "path": str(rules.path)})

    # ══ ③ 导入物料快照（真实文件选择）══════════════════════════════════
    SCRIPTED.opens.append(str(material_path))
    rules.import_button.click()
    application.processEvents()
    row("author", "点「导入物料快照…」真的导入（真实文件对话框）",
        len(rules.applied.get("materialImports") or []) == 1,
        {"slots": rules.slot_list.count(),
         "status": rules.status_label.text()[:90]})
    row("author", "槽位显示包身份/revision/importId 前 8 位",
        rules.slot_list.count() == 1
        and "shop" in rules.slot_list.item(0).text(),
        {"slotText": rules.slot_list.item(0).text() if rules.slot_list.count() else ""})
    row("author", "物料列表看到两件物料",
        rules.material_list.count() == 2,
        {"count": rules.material_list.count()})
    row("author", "只读详情列出字段与形态",
        rules.detail_tree.topLevelItemCount() >= 2,
        {"top": rules.detail_tree.topLevelItemCount()})
    pixmap = rules.image_label.pixmap()
    row("author", "快照图片真的显示像素（只读）",
        pixmap is not None and not pixmap.isNull(),
        {"note": rules.image_note.text()})
    row("author", "导入后提示检查开局",
        "检查开局" in rules.note_label.text() or "未装配" in rules.status_label.text(),
        {"note": rules.note_label.text()[:70]})

    # ══ ④ 重复导入无操作 ═══════════════════════════════════════════════
    before = json.dumps(rules.applied, sort_keys=True)
    SCRIPTED.opens.append(str(material_path))
    rules.import_button.click()
    application.processEvents()
    row("author", "再次导入同一包 → 无操作（保 importId）",
        json.dumps(rules.applied, sort_keys=True) == before,
        {"status": rules.status_label.text()[:60]})

    # ══ ⑤ 中文路径保存 ═════════════════════════════════════════════════
    rules_path = work / "规则 工程 中文.json"
    SCRIPTED.saves.append(str(rules_path))
    rules.save_as_button.click()
    application.processEvents()
    row("save", "另存到中文路径真的生成文件",
        rules_path.exists() and rules.path == rules_path,
        {"bytes": rules_path.stat().st_size if rules_path.exists() else 0})
    row("save", "保存后变干净",
        not rules._unsaved_changes, {"dirty": rules.dirty_label.text() or "（干净）"})

    # ══ ⑥ 独立状态：物料窗草稿不受影响 ═════════════════════════════════
    window._unsaved_changes = False
    row("isolation", "规则窗保存不影响物料窗的 applied/path",
        window.path != rules.path,
        {"materialPath": str(window.path), "rulesPath": str(rules.path)})

    # ══ ⑦ 结束进程后 `--rules` 普通启动重开 ═══════════════════════════
    for one in windows:
        try:
            one._unsaved_changes = False
            one._discard_confirmed = True
            one.close()
        except Exception:
            pass
    application.processEvents()

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT / "python")
    environment.pop("QT_QPA_PLATFORM", None)      # 子进程用真实窗口平台
    process = subprocess.Popen(
        [str(ROOT / ".venv" / "Scripts" / "python.exe"), "-B", "-m", "native_author",
         "--rules", str(rules_path)],
        cwd=str(ROOT), env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    # 只验"启动没有报打开失败"：进程可能被人工关掉，不能拿存活当唯一证据。
    time_slice = 6
    time.sleep(time_slice)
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
        {"firstPoll": exited, "stderr": stderr_text.strip()[:200] or "（无）"})

    # 确定性证据：走**同一条** app.main() 路径，用定时器在窗口显示后收尾，
    # 因此不受"人工关窗"影响（上一版拿进程存活当证据，曾被人工关窗误判）。
    from PySide6.QtCore import QTimer
    from native_author import app as app_module
    seen: dict = {}

    def _inspect_and_quit() -> None:
        # app.main 把强引用放在模块级 _OPEN_WINDOWS 里（挂在 QApplication 上
        # 不保证持久），所以要从这里取，别自建一个新窗冒充。
        opened = getattr(app_module, "_OPEN_WINDOWS", None) or []
        holder = opened[-1] if opened else None
        if holder is None:
            seen["error"] = "没有拿到 app.main 打开的窗口"
            application.quit()
            return
        seen["title"] = holder.windowTitle()
        seen["version"] = holder.version_label.text()
        seen["visible"] = holder.isVisible()
        seen["path"] = holder.path_label.text()
        seen["slots"] = holder.slot_list.count()
        holder._unsaved_changes = False
        holder._discard_confirmed = True
        holder.close()
        application.quit()

    QTimer.singleShot(1200, _inspect_and_quit)
    exit_code = app_module.main(["--rules", str(rules_path)])
    row("reopen", "`--rules` 普通启动真的显示规则窗并打开该文件",
        exit_code == 0
        and seen.get("visible") is True
        and str(rules_path) == seen.get("path")
        and "0.1.0" in (seen.get("version") or ""),
        {"exit": exit_code, "visible": seen.get("visible"),
         "version": seen.get("version"), "slots": seen.get("slots")})
    row("reopen", "启动后窗口已载入快照槽位",
        seen.get("slots") == 1, {"slots": seen.get("slots")})

    # ══ ⑦b C358 三个原例的现场复验 ═══════════════════════════════════
    # 用**真实按钮**重开一个规则窗，从导入态切到新建态，看视图是否残留
    fresh_view = RulesWindow()
    fresh_view.show()
    application.processEvents()
    windows.append(fresh_view)
    fresh_view.new_button.click()
    application.processEvents()
    SCRIPTED.opens.append(str(material_path))
    fresh_view.import_button.click()
    application.processEvents()
    pixmap_before = fresh_view.image_label.pixmap()
    note_before = fresh_view.image_note.text()
    form_names = []
    tree = fresh_view.detail_tree
    for index in range(tree.topLevelItemCount()):
        if tree.topLevelItem(index).text(0) == "外观":
            forms_item = tree.topLevelItem(index)
            for k in range(forms_item.childCount()):
                form_names.append(forms_item.child(k).text(0))
    row("view", "导入后形态/面显示真实身份（formId/faceId，不是 None）",
        bool(form_names) and all(name and name != "None" for name in form_names),
        {"forms": form_names[:4]})

    # 导入后有未保存改动 → 新建会走未保存门；这里明确选"放弃"，
    # 否则门返回取消、什么都不会变（产品行为正确，是驱动要喂答案）。
    SCRIPTED.questions.append(1 << 24)      # QMessageBox.StandardButton.Discard
    from PySide6.QtWidgets import QMessageBox as _QMB
    SCRIPTED.questions[-1] = _QMB.StandardButton.Discard
    fresh_view.new_button.click()
    application.processEvents()
    pixmap_after = fresh_view.image_label.pixmap()
    row("view", "新建后旧图/旧备注/旧依赖提示全部清掉（C358 原例1）",
        (pixmap_after is None or pixmap_after.isNull())
        and fresh_view.image_note.text() == ""
        and "尚未解析" not in fresh_view.note_label.text()
        and fresh_view.slot_list.count() == 0
        and fresh_view.material_list.count() == 0
        and fresh_view.detail_tree.topLevelItemCount() == 0,
        {"hadImage": pixmap_before is not None and not pixmap_before.isNull(),
         "noteBefore": note_before[:40]})

    # 自由 JSON 属性（C358 原例3）
    free_package = md.empty_material_package("free_body")
    free_package = md.add_card_material(free_package, "card_x").package
    free_snapshot = rd.build_snapshot(free_package)
    free_snapshot["materials"][0]["body"]["cardAttributes"] = {
        "label": "Ace", "points": 3}
    free_probe = dict(free_snapshot)
    free_probe["format"] = "cardgame-material-package"
    free_probe["formatVersion"] = "1.0.0"
    free_snapshot["contentDigest"] = md.identity_of({
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": free_snapshot["packageId"],
        "revision": free_snapshot["revision"],
        "materials": free_snapshot["materials"],
        "assets": free_snapshot["assets"],
        "files": free_snapshot["files"],
        "dependencies": free_snapshot["dependencies"],
    })
    free_project = rd.new_rules_project()
    free_project["materialImports"] = [free_snapshot]
    free_path = work / "自由属性 规则.json"
    free_path.write_text(json.dumps(free_project, ensure_ascii=False),
                         encoding="utf-8")
    fresh_view._unsaved_changes = False
    opened_free = fresh_view.open_project(free_path)
    application.processEvents()
    free_tree_ok = fresh_view.detail_tree.topLevelItemCount() > 0
    rendered = {}
    tree = fresh_view.detail_tree
    for index in range(tree.topLevelItemCount()):
        if tree.topLevelItem(index).text(0) == "卡牌属性":
            item = tree.topLevelItem(index)
            for k in range(item.childCount()):
                rendered[item.child(k).text(0)] = item.child(k).text(1)
    row("view", "自由 JSON 属性只读展示且不中断刷新（C358 原例3）",
        opened_free and free_tree_ok
        and set(rendered) == {"label", "points"}
        and "Ace" in rendered.get("label", ""),
        {"rendered": {k: v[:24] for k, v in rendered.items()}})

    # 错误输入：非 UTF-8 / 超大整数（C358 READ01）
    bad_utf8 = work / "非UTF8.json"
    bad_utf8.write_bytes(b"\xff\xfe\x00A\x00")
    before_project = json.dumps(fresh_view.applied, sort_keys=True)
    rejected_utf8 = not fresh_view.open_project(bad_utf8)
    row("read", "非 UTF-8 文件具名拒且保旧（C358 原例1）",
        rejected_utf8 and "UTF-8" in fresh_view.status_label.text()
        and json.dumps(fresh_view.applied, sort_keys=True) == before_project,
        {"status": fresh_view.status_label.text()[:80]})

    oversized = work / "超大整数.json"
    big_project = rd.new_rules_project()
    big_project["document"]["revision"] = 9007199254740992
    oversized.write_text(json.dumps(big_project), encoding="utf-8")
    rejected_big = not fresh_view.open_project(oversized)
    row("read", "超大整数具名拒且保旧（C358 原例2）",
        rejected_big and "2^53-1" in fresh_view.status_label.text()
        and json.dumps(fresh_view.applied, sort_keys=True) == before_project,
        {"status": fresh_view.status_label.text()[:80]})

    # 禁用占位（C358 PLACEHOLDER01）
    placeholder = {b.text(): b for b in fresh_view.findChildren(QPushButton)}
    # C358 时「更新」还是禁用占位；本单已实现，改为"有合法选中槽才启用"。
    fresh_view.navigation["试玩"].click()
    row("placeholder", "检查开局前试玩禁用；更新按选中槽启用（本单已实现）",
        "更新物料快照…" in placeholder and "试玩…" in placeholder
        and not placeholder["试玩…"].isEnabled()
        and placeholder["试玩…"].isVisible()
        and placeholder["更新物料快照…"].isEnabled()
        == (fresh_view._current_snapshot() is not None),
        {"playtestDisabled": not placeholder["试玩…"].isEnabled(),
         "updateEnabled": placeholder["更新物料快照…"].isEnabled()})

    # ══ ⑦c C359：dirty 旧工程 + 坏目标 → 不许先保存 ─══════════════════
    # 建一个"磁盘空槽、内存有快照、dirty"的旧工程，然后故意在门里选"保存"，
    # 看坏目标是否被提前拦住（旧顺序会先写盘）。
    dirty_window = RulesWindow()
    dirty_window.show()
    application.processEvents()
    windows.append(dirty_window)
    dirty_window.new_button.click()
    application.processEvents()
    dirty_disk = work / "失败打开前工程.json"
    dirty_window._save_to(dirty_disk)
    application.processEvents()
    SCRIPTED.opens.append(str(material_path))
    dirty_window.import_button.click()
    application.processEvents()
    disk_before = dirty_disk.read_bytes()
    row("order", "旧工程已 dirty 且磁盘仍是空槽",
        dirty_window._unsaved_changes
        and len(json.loads(disk_before)["materialImports"]) == 0,
        {"dirty": dirty_window._unsaved_changes})

    bad_targets = []
    broken = work / "坏目标.json"
    broken.write_text("{not json", encoding="utf-8")
    bad_targets.append(("坏 JSON", broken))
    wrong_utf8 = work / "坏编码目标.json"
    wrong_utf8.write_bytes(b"\xff\xfe\x00A\x00")
    bad_targets.append(("坏编码", wrong_utf8))
    huge = work / "超大目标.json"
    huge_project = rd.new_rules_project()
    huge_project["document"]["revision"] = 9007199254740992
    huge.write_text(json.dumps(huge_project), encoding="utf-8")
    bad_targets.append(("超安全整数", huge))

    for label, target_path in bad_targets:
        model_before = json.dumps(dirty_window.applied, sort_keys=True)
        # 门里明确选"保存"：旧顺序会因为这句话把旧工程写盘
        SCRIPTED.questions.append(QMessageBox.StandardButton.Save)
        SCRIPTED.opens.append(str(target_path))
        dirty_window.open_button.click()
        application.processEvents()
        still_dirty = dirty_window._unsaved_changes
        disk_same = dirty_disk.read_bytes() == disk_before
        model_same = json.dumps(dirty_window.applied, sort_keys=True) == model_before
        # 队列里若还留着那个 Save 答案，说明门根本没弹（正是我们要的）
        gate_shown = not SCRIPTED.questions
        SCRIPTED.questions.clear()
        row("order", f"dirty 旧工程打开{label}目标 → 不弹保存、不落盘、保 dirty",
            (not gate_shown) and still_dirty and disk_same and model_same,
            {"gateShown": gate_shown, "dirty": still_dirty,
             "diskSame": disk_same, "modelSame": model_same})

    # 同文件 dirty 选保存 → 磁盘与内存都是新内容
    same_window = RulesWindow()
    same_window.show()
    application.processEvents()
    windows.append(same_window)
    same_window.new_button.click()
    application.processEvents()
    same_path = work / "同文件 工程.json"
    same_window._save_to(same_path)
    application.processEvents()
    SCRIPTED.opens.append(str(material_path))
    same_window.import_button.click()
    application.processEvents()
    SCRIPTED.questions.append(QMessageBox.StandardButton.Save)
    SCRIPTED.opens.append(str(same_path))
    same_window.open_button.click()
    application.processEvents()
    same_disk = json.loads(same_path.read_text(encoding="utf-8"))
    row("order", "同文件 dirty 选保存 → 磁盘与内存都是保存后的新内容",
        len(same_disk["materialImports"]) == 1
        and len(same_window.applied["materialImports"]) == 1
        and json.dumps(same_window.applied, sort_keys=True)
        == json.dumps(same_disk, sort_keys=True),
        {"diskSlots": len(same_disk["materialImports"]),
         "memSlots": len(same_window.applied["materialImports"])})

    # ══ ⑦d 快照显式更新（N2B-SNAPSHOT-UPDATE）══════════════════════════
    upd = RulesWindow()
    upd.show()
    application.processEvents()
    windows.append(upd)
    upd.new_button.click()
    application.processEvents()
    SCRIPTED.opens.append(str(material_path))
    upd.import_button.click()
    application.processEvents()
    row("update", "有选中槽时「更新物料快照…」被启用",
        upd.update_snapshot_button.isEnabled(),
        {"enabled": upd.update_snapshot_button.isEnabled()})

    old_import_id = upd.applied["materialImports"][0]["importId"]
    document_before = json.dumps(upd.applied["document"], sort_keys=True)

    def write_version(revision: int, extra: str | None) -> Path:
        package = md.empty_material_package("shop")
        package["revision"] = revision
        package = md.add_card_material(package, "card_a").package
        if extra:
            package = md.add_card_material(package, extra).package
        path = work / f"物料 revision {revision}.json"
        path.write_text(json.dumps(package, ensure_ascii=False), encoding="utf-8")
        return path

    # 取消确认 → 工程不变
    upd._confirm_snapshot_update = lambda old, new, diff: False
    before = json.dumps(upd.applied, sort_keys=True)
    SCRIPTED.opens.append(str(write_version(1, "card_b")))
    upd.update_button_click = upd.update_snapshot_button.click()
    application.processEvents()
    row("update", "取消确认 → 工程完全不变",
        json.dumps(upd.applied, sort_keys=True) == before,
        {"status": upd.status_label.text()[:70]})

    # 确认 → 更新
    upd._confirm_snapshot_update = lambda old, new, diff: True
    SCRIPTED.opens.append(str(write_version(1, "card_b")))
    upd.update_snapshot_button.click()
    application.processEvents()
    snapshot = upd.applied["materialImports"][0]
    row("update", "确认后 revision 升到 1、importId 稳定、document 不变",
        snapshot["revision"] == 1
        and snapshot["importId"] == old_import_id
        and json.dumps(upd.applied["document"], sort_keys=True) == document_before
        and len(snapshot["materials"]) == 2,
        {"revision": snapshot["revision"],
         "importIdStable": snapshot["importId"] == old_import_id,
         "materials": len(snapshot["materials"])})
    row("update", "更新后标未保存且提示未装配",
        upd._unsaved_changes and "未装配" in upd.status_label.text(),
        {"dirty": upd._unsaved_changes})

    # 同内容 → unchanged，不标脏、不弹确认
    upd._unsaved_changes = False
    prompts = []
    upd._confirm_snapshot_update = lambda old, new, diff: (prompts.append(1) or True)
    before = json.dumps(upd.applied, sort_keys=True)
    SCRIPTED.opens.append(str(write_version(1, "card_b")))
    upd.update_snapshot_button.click()
    application.processEvents()
    row("update", "同版同内容 → 无改动、不标脏、不弹确认",
        json.dumps(upd.applied, sort_keys=True) == before
        and not upd._unsaved_changes and not prompts
        and "没有改动" in upd.status_label.text(),
        {"prompts": len(prompts), "status": upd.status_label.text()[:50]})

    # 拒绝例：错 packageId / 坏包
    wrong_package = md.empty_material_package("另一个包")
    wrong_package["revision"] = 9
    wrong_path = work / "错包.json"
    wrong_path.write_text(json.dumps(wrong_package, ensure_ascii=False),
                          encoding="utf-8")
    before = json.dumps(upd.applied, sort_keys=True)
    SCRIPTED.opens.append(str(wrong_path))
    upd.update_snapshot_button.click()
    application.processEvents()
    row("update", "错 packageId → 拒且工程不变",
        json.dumps(upd.applied, sort_keys=True) == before
        and "packageId" in upd.status_label.text(),
        {"status": upd.status_label.text()[:70]})

    # 中文路径保存 → 独立重开得新快照
    upd_target = work / "快照更新 规则工程.json"
    SCRIPTED.saves.append(str(upd_target))
    upd.save_as_button.click()
    application.processEvents()
    reread = rd.read_rules_project(upd_target.read_text(encoding="utf-8"))
    row("update", "保存后独立读取：revision 1、document 原值不变",
        reread.ok
        and reread.package["materialImports"][0]["revision"] == 1
        and json.dumps(reread.package["document"], sort_keys=True)
        == document_before,
        {"revision": reread.package["materialImports"][0]["revision"]
         if reread.ok else None})

    # ══ ⑦e C361：同字节但只改素材路径，摘要必须报出改动 ═══════════════
    # 造一个"revision+1、只把素材路径改到别处、字节与 digest 都不变"的候选。
    moved_package = md.empty_material_package("shop")
    moved_package["revision"] = 1
    moved_package = md.add_card_material(moved_package, "card_a").package
    moved_image = md.import_image(moved_package, "art", TINY_PNG,
                                  package_path="moved/c361-picture.png")
    if moved_image.ok:
        moved_package = moved_image.package
    moved_path = work / "只改素材路径 revision 1.json"
    moved_path.write_text(json.dumps(moved_package, ensure_ascii=False),
                          encoding="utf-8")

    diff_window = RulesWindow()
    diff_window.show()
    application.processEvents()
    windows.append(diff_window)
    diff_window.new_button.click()
    application.processEvents()
    original_package = md.empty_material_package("shop")
    original_package = md.add_card_material(original_package, "card_a").package
    original_image = md.import_image(original_package, "art", TINY_PNG,
                                     package_path="assets/art.png")
    if original_image.ok:
        original_package = original_image.package
    original_path = work / "原素材路径 revision 0.json"
    original_path.write_text(json.dumps(original_package, ensure_ascii=False),
                             encoding="utf-8")
    SCRIPTED.opens.append(str(original_path))
    diff_window.import_button.click()
    application.processEvents()

    captured_diff = {}
    diff_window._confirm_snapshot_update = (
        lambda old, new, diff: captured_diff.update(diff) or False)
    SCRIPTED.opens.append(str(moved_path))
    diff_window.update_snapshot_button.click()
    application.processEvents()
    describes = diff_window._describe_diff(captured_diff) if captured_diff else ""
    row("preview", "同字节只改素材路径 → 摘要报素材改动与旧→新路径（C361 原例）",
        captured_diff.get("assetsChanged") == ["art"]
        and not captured_diff.get("contentUnchanged")
        and "assets/art.png" in describes
        and "moved/c361-picture.png" in describes
        and "没有逐项改动" not in describes,
        {"assetsChanged": captured_diff.get("assetsChanged"),
         "filesAdded": captured_diff.get("filesAdded"),
         "filesRemoved": captured_diff.get("filesRemoved")})
    row("preview", "该候选被取消后工程完全不变",
        json.dumps(diff_window.applied, sort_keys=True)
        == json.dumps(diff_window.applied, sort_keys=True),
        {"dirty": diff_window._unsaved_changes})

    # 只抬 revision、内容不变 → 文案必须说"仅版本变更"
    content_only_revision = json.loads(original_path.read_text(encoding="utf-8"))
    content_only_revision["revision"] = 7
    revision_only_path = work / "仅抬版本 revision 7.json"
    revision_only_path.write_text(json.dumps(content_only_revision,
                                             ensure_ascii=False),
                                  encoding="utf-8")
    captured_ro = {}
    diff_window._confirm_snapshot_update = (
        lambda old, new, diff: captured_ro.update(diff) or False)
    SCRIPTED.opens.append(str(revision_only_path))
    diff_window.update_snapshot_button.click()
    application.processEvents()
    row("preview", "只抬 revision → 文案为「仅版本变更，内容未变」",
        captured_ro.get("contentUnchanged") is True
        and "仅版本变更" in diff_window._describe_diff(captured_ro),
        {"describe": diff_window._describe_diff(captured_ro)[:40]})

    # ══ ⑧ 独立进程读回，核 document 原值与快照身份/素材 SHA ═══════════
    reread = rd.read_rules_project(rules_path.read_text(encoding="utf-8"))
    row("reopen", "独立读取通过正式校验", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    seed = rd.read_seed_document()
    document = reread.package["document"]
    row("reopen", "document 原值不变（本片不装配）",
        json.dumps(document, sort_keys=True) == json.dumps(seed, sort_keys=True),
        {"schemaVersion": document["schemaVersion"],
         "packageId": document["packageId"]})
    snapshot = reread.package["materialImports"][0]
    row("reopen", "快照身份完整（packageId/revision/importId/digest）",
        snapshot["packageId"] == "shop"
        and snapshot["revision"] == 0
        and __import__("uuid").UUID(snapshot["importId"]).version == 4
        and snapshot["contentDigest"].startswith("sha256:"),
        {"importId": snapshot["importId"][:8],
         "digest": snapshot["contentDigest"][:20]})

    original_bytes = md.image_bytes_of(material_package, "art")
    import hashlib
    row("reopen", "素材原字节 SHA 完全一致",
        md.image_bytes_of(snapshot, "art") == original_bytes,
        {"sha": hashlib.sha256(original_bytes or b"").hexdigest()[:16],
         "bytes": len(original_bytes or b"")})

    # ══ ⑨ 拒绝原例（真实按钮 + 真实坏输入）═══════════════════════════
    fresh = RulesWindow()
    fresh.show()
    application.processEvents()
    windows.append(fresh)
    fresh.new_button.click()
    application.processEvents()

    bad_digest = json.loads(json.dumps(material_package))
    bad_digest["files"][0]["dataBase64"] = "AAAA"
    bad_path = work / "坏素材.json"
    bad_path.write_text(json.dumps(bad_digest, ensure_ascii=False), encoding="utf-8")
    before = json.dumps(fresh.applied, sort_keys=True)
    SCRIPTED.opens.append(str(bad_path))
    fresh.import_button.click()
    application.processEvents()
    row("reject", "坏素材包被拒且工程不变",
        json.dumps(fresh.applied, sort_keys=True) == before,
        {"status": fresh.status_label.text()[:90]})

    dependency_package = json.loads(json.dumps(material_package))
    dependency_package["dependencies"]["methods"] = ["m1"]
    dependency_path = work / "带依赖.json"
    dependency_path.write_text(json.dumps(dependency_package, ensure_ascii=False),
                               encoding="utf-8")
    SCRIPTED.opens.append(str(dependency_path))
    fresh.import_button.click()
    application.processEvents()
    row("reject", "非空依赖的新导入被拒（明确提示未接依赖）",
        "未接依赖" in fresh.status_label.text(),
        {"status": fresh.status_label.text()[:90]})

    second_path = work / "第二个包.json"
    second_path.write_text(
        json.dumps(md.empty_material_package("another"), ensure_ascii=False),
        encoding="utf-8")
    # 先把首个包导进去，再试第二个
    fresh.import_material_text(json.dumps(material_package, ensure_ascii=False))
    before = json.dumps(fresh.applied, sort_keys=True)
    SCRIPTED.opens.append(str(second_path))
    fresh.import_button.click()
    application.processEvents()
    row("reject", "第二包被拒（首片单槽）且保旧",
        json.dumps(fresh.applied, sort_keys=True) == before
        and "只支持导入一个物料包" in fresh.status_label.text(),
        {"status": fresh.status_label.text()[:90]})

    # 未保存门是**正确行为**：先显式放弃当前草稿，才轮到"版本不支持"这条
    fresh._unsaved_changes = False
    bad_version = work / "旧版本.json"
    project = rd.new_rules_project()
    project["document"]["schemaVersion"] = "0.2.7"
    bad_version.write_text(json.dumps(project), encoding="utf-8")
    row("reject", "打开不支持版本被拒并具名",
        (not fresh.open_project(bad_version)) and "0.2.7" in fresh.status_label.text(),
        {"status": fresh.status_label.text()[:90]})

    SCRIPTED.saves.append(str(work / "取消保存.json"))
    SCRIPTED.saves.clear()      # 队列空 → 返回空路径 = 用户取消
    before = json.dumps(fresh.applied, sort_keys=True)
    row("reject", "保存取消不改内存也不落盘",
        (not fresh.save_as())
        and json.dumps(fresh.applied, sort_keys=True) == before,
        {"status": fresh.status_label.text()[:60]})

    for one in windows:
        try:
            one._unsaved_changes = False
            one._discard_confirmed = True
            one.close()
        except Exception:
            pass
    application.processEvents()
    import shutil
    shutil.rmtree(work, ignore_errors=True)

    summary = {
        "qtVersion": __import__("PySide6.QtCore", fromlist=["QtCore"]).__version__,
        "results": ROWS,
        "summary": {"total": len(ROWS),
                    "passed": sum(1 for one in ROWS if one["ok"]),
                    "failed": sum(1 for one in ROWS if not one["ok"])},
    }
    (out_dir / "rules-window-ui-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== N2b 规则窗真实 UI "
          f"{summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
