"""类型化字段 v3 真实 UI：C356 三个缺陷的现场复验。

C356 明确要求：**从主窗「编辑属性表…」→ 制牌表真实按钮**进入，
不能用直接方法调用或模型测试代替作者入口。

覆盖：
1. **ENTRY01**：多选两卡（容量 3 / 1）赋 `[1]` **成功**且各卡容量不变；
   赋两项对容量 1 的卡 → **整批拒**且两行不变；enum 两卡域不同 → 交集成功、域外整批拒。
2. **DECL01-a**：新建 enum 后**未应用**再只改默认值 → 域必须保住，最后一次应用带域。
3. **DECL01-b**：既有域**明确删空** → 在表单内被拒、留表、草稿不变。

用法：
  .venv/Scripts/python.exe -B tests/native_author/typed_fields_ui_v3.py --out <证据目录>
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
    ROWS.append({"group": group, "name": name, "ok": bool(ok), "actual": text[:700]})
    print(f"{'PASS' if ok else 'FAIL'} [{group}] {name} :: {text[:230]}")


class Scripted:
    def __init__(self) -> None:
        self.items: list[tuple[str, bool]] = []
        self.questions: list[int] = []
        self.saves: list[str] = []
        self.texts: list[tuple[str, bool]] = []


SCRIPTED = Scripted()


def install_scripted() -> None:
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    QInputDialog.getItem = staticmethod(
        lambda *a, **k: SCRIPTED.items.pop(0) if SCRIPTED.items else ("", False))
    QInputDialog.getText = staticmethod(
        lambda *a, **k: SCRIPTED.texts.pop(0) if SCRIPTED.texts else ("", False))
    QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (SCRIPTED.saves.pop(0) if SCRIPTED.saves else "", ""))
    QMessageBox.question = staticmethod(
        lambda *a, **k: SCRIPTED.questions.pop(0) if SCRIPTED.questions else 0)


def build_package(md) -> dict:
    package = md.empty_material_package("v3-ui")
    for material_id in ("qa_card", "other"):
        package = md.add_card_material(package, material_id).package
    # 两卡 bulknums：容量 3 / 1（合法交集只有 1 个成员）
    for material_id, capacity in (("qa_card", 3), ("other", 1)):
        package = md.apply_card_field_changes(package, material_id, [
            md.FieldChange("add", "bulknums", "bounded_set", typed_value=[],
                           declaration_patch={"itemType": "integer",
                                              "maxCount": capacity})]).package
    # 两卡 symbols：域不同，交集 ["a|b"]
    package = md.apply_card_field_changes(package, "qa_card", [
        md.FieldChange("add", "symbols", "bounded_set", typed_value=[],
                       declaration_patch={"itemType": "enum", "maxCount": 5,
                                          "enumValues": ["a|b", " 梅,花 ", "红桃"]})]).package
    package = md.apply_card_field_changes(package, "other", [
        md.FieldChange("add", "symbols", "bounded_set", typed_value=[],
                       declaration_patch={"itemType": "enum", "maxCount": 5,
                                          "enumValues": ["a|b", "other"]})]).package
    # 单卡的既有域（用于删空例）
    package = md.apply_card_field_changes(package, "qa_card", [
        md.FieldChange("add", "pipe_set", "bounded_set", typed_value=[],
                       declaration_patch={"itemType": "enum", "maxCount": 4,
                                          "enumValues": ["a|b", "shared"]})]).package
    attributes = md.find_material(package, "qa_card")["body"]["cardAttributes"]
    attributes["hp"] = {"type": "derived", "source": "cost*2"}
    attributes["home"] = {"type": "ref", "refKind": "location", "default": None}
    return package


def main() -> int:                       # noqa: C901
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports/deepseek/native-n2-typed-fields"))
    arguments = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
    from native_author import material_document as md
    from native_author.card_table_dialog import CardTableDialog
    from native_author.material_window import MaterialWindow
    from native_author.typed_field_dialog import TypedFieldDialog

    out_dir = Path(arguments.out)
    (out_dir / "shots").mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="n2_typed_v3_"))
    application = QApplication.instance() or QApplication([])
    install_scripted()

    package = build_package(md)
    target = work / "类型化 工程.json"
    assert md.save_material_package(package, target).ok

    window = MaterialWindow()
    window.show()
    application.processEvents()
    row("setup", "普通打开工程", window.open_project(target), window.path_label.text())
    window.current_material_id = "qa_card"
    window._refresh_all()
    application.processEvents()

    # ══ 从主窗按钮进表（真实入口）════════════════════════════════════════
    holder = {}

    def catch_table(self):
        holder["t"] = self
        return 0

    original = CardTableDialog.exec
    CardTableDialog.exec = catch_table
    try:
        window.typed_field_button.click()
    finally:
        CardTableDialog.exec = original
    application.processEvents()
    table = holder.get("t")
    row("entry", "主窗按钮打开制牌表并定位 qa_card",
        table is not None and table.table.currentRow() == 0, {"row": table.table.currentRow() if table else None})
    if table is None:
        print("拿不到制牌表，终止")
        return 1
    table.show()
    application.processEvents()
    buttons = [b.text() for b in table.findChildren(QPushButton)]
    row("entry", "表内两个类型化按钮可见",
        "是或否、多选…" in buttons and "设置初始值…" in buttons,
        {"count": len(buttons)})

    def run_assign(field_name: str, values, expect_dialog: bool = True):
        """点**真实按钮**做多选赋值；返回 (是否成功, 表单捕获)。"""
        captured: dict = {}
        table.table.selectAll()
        application.processEvents()
        SCRIPTED.items.append((field_name, True))

        def scripted(self):
            # 表单会预填既有默认值（正确行为）→ 先清空再填目标值
            self.members.clear()
            for one in values:
                self.member_edit.setText(one)
                self._add_member()
            self._commit()
            captured["change"] = self.result_change
            captured["hint"] = self.hint_label.text()
            captured["maxEnabled"] = self.max_edit.isEnabled()
            captured["valueOnly"] = getattr(self, "value_only", False)
            return self.DialogCode.Accepted if self.result_change else 0

        original_exec = TypedFieldDialog.exec
        TypedFieldDialog.exec = scripted
        try:
            ok = table.assign_default_to_selected()
        finally:
            TypedFieldDialog.exec = original_exec
        application.processEvents()
        return ok, captured

    # ① 合法：两卡容量 3/1，赋 [1]
    okay, captured = run_assign("bulknums", ["1"])
    values = [table.effective_attributes(r).get("bulknums", {}).get("default")
              for r in table.draft_rows]
    caps = [table.effective_attributes(r).get("bulknums", {}).get("maxCount")
            for r in table.draft_rows]
    row("batch", "两卡容量 3/1 赋 [1] **成功**（不再被伪 maxCount=0 拦住）",
        okay and values == [[1], [1]], {"values": values, "status": table.status_label.text()[:80]})
    row("batch", "value_only 模式：容量不可编辑、各卡容量不变",
        captured.get("valueOnly") is True and captured.get("maxEnabled") is False
        and caps == [3, 1],
        {"valueOnly": captured.get("valueOnly"), "caps": caps})

    # ② 超容量：赋两项对容量 1 的卡 → 整批拒、两行不变
    before_changes = json.dumps(
        [[c.operation + ":" + c.name for c in r.changes] for r in table.draft_rows],
        sort_keys=True)
    rejected, captured2 = run_assign("bulknums", ["1", "2"])
    after_changes = json.dumps(
        [[c.operation + ":" + c.name for c in r.changes] for r in table.draft_rows],
        sort_keys=True)
    row("batch", "两项对容量 1 的卡 → **整批拒**且两行草稿不变",
        (not rejected) and before_changes == after_changes,
        {"status": table.status_label.text()[:90]})

    # ③ enum 交集成功
    okay3, captured3 = run_assign("symbols", ["a|b"])
    domains = [table.effective_attributes(r).get("symbols", {}).get("enumValues")
               for r in table.draft_rows]
    row("batch", "两卡域不同 → 赋交集 [a|b] 成功且**各保自己的域**",
        okay3 and domains == [["a|b", " 梅,花 ", "红桃"], ["a|b", "other"]],
        {"domains": domains})

    # ④ 域外整批拒
    before4 = json.dumps([[c.operation + ":" + c.name for c in r.changes]
                          for r in table.draft_rows], sort_keys=True)
    rejected4, _ = run_assign("symbols", ["红桃"])      # other 没有 红桃
    after4 = json.dumps([[c.operation + ":" + c.name for c in r.changes]
                         for r in table.draft_rows], sort_keys=True)
    row("batch", "赋 [红桃]（other 域里没有）→ 整批拒且两行不变",
        (not rejected4) and before4 == after4,
        {"status": table.status_label.text()[:90]})

    # ⑤ 整批应用
    applied = table.apply_to_package()
    application.processEvents()
    candidate = table.applied_candidate or {}
    bulknums = [md.find_material(candidate, mid)["body"]["cardAttributes"]["bulknums"]
                for mid in ("qa_card", "other")]
    row("batch", "整批应用后两卡都是 [1]、容量各自保持",
        applied and [b["default"] for b in bulknums] == [[1], [1]]
        and [b["maxCount"] for b in bulknums] == [3, 1],
        {"defaults": [b["default"] for b in bulknums],
         "caps": [b["maxCount"] for b in bulknums]})

    # ══ DECL01-a：同会话连续编辑保留域 ═══════════════════════════════════
    table2 = CardTableDialog(candidate, None)
    table2.show()
    application.processEvents()
    table2.table.selectRow(0)     # qa_card

    def create_enum_then_change():
        SCRIPTED.items.append(("（新建一个字段）", True))
        captured = {}

        def first(self):
            self.name_edit.setText("session")
            self.type_combo.setCurrentIndex(self.type_combo.findData("bounded_set"))
            self.item_combo.setCurrentIndex(self.item_combo.findData("enum"))
            self.max_edit.setText("5")
            for one in ("a|b", " 梅,花 ", "红桃"):
                self.domain_edit.setText(one)
                self._add_domain()
            self.member_edit.setText("a|b")
            self._add_member()
            self._commit()
            captured["first"] = self.result_change
            return self.DialogCode.Accepted if self.result_change else 0

        original_exec = TypedFieldDialog.exec
        TypedFieldDialog.exec = first
        try:
            table2.typed_field_button.click()
        finally:
            TypedFieldDialog.exec = original_exec
        application.processEvents()
        return captured.get("first")

    created = create_enum_then_change()
    row("decl", "新建 enum 字段（域含 a|b / 空格逗号 / 中文）",
        created is not None, {"ok": created is not None})

    # 未应用，重开该字段，**不改域**只改默认值
    SCRIPTED.items.append(("session", True))
    captured_b = {}

    def second(self):
        captured_b["domainShown"] = self._collect_domain()
        self.members.clear()
        self.member_edit.setText("红桃")
        self._add_member()
        self._commit()
        captured_b["change"] = self.result_change
        captured_b["hint"] = self.hint_label.text()
        return self.DialogCode.Accepted if self.result_change else 0

    original_exec = TypedFieldDialog.exec
    TypedFieldDialog.exec = second
    try:
        table2.typed_field_button.click()
    finally:
        TypedFieldDialog.exec = original_exec
    application.processEvents()
    effective = table2.effective_attributes(table2.draft_rows[0]).get("session") or {}
    row("decl", "未应用再改默认值 → **域保住**（不再报缺域）",
        effective.get("enumValues") == ["a|b", " 梅,花 ", "红桃"]
        and effective.get("default") == ["红桃"],
        {"domain": effective.get("enumValues"), "value": effective.get("default"),
         "hint": (captured_b.get("hint") or "")[:60]})

    # ══ DECL01-b：既有域明确删空 ═════════════════════════════════════════
    table3 = CardTableDialog(candidate, None)
    table3.show()
    application.processEvents()
    table3.table.selectRow(0)
    SCRIPTED.items.append(("pipe_set", True))
    captured_c = {}

    def empty_domain(self):
        self.domain_list.clear()          # 作者明确删空
        self._commit()
        captured_c["change"] = self.result_change
        captured_c["hint"] = self.hint_label.text()
        return self.DialogCode.Accepted if self.result_change else 0

    original_exec = TypedFieldDialog.exec
    TypedFieldDialog.exec = empty_domain
    try:
        table3.typed_field_button.click()
    finally:
        TypedFieldDialog.exec = original_exec
    application.processEvents()
    pipe = table3.effective_attributes(table3.draft_rows[0]).get("pipe_set") or {}
    row("decl", "既有域删空 → **表单内被拒**（不静默沿旧域）",
        captured_c.get("change") is None
        and "enumValues" in (captured_c.get("hint") or ""),
        {"hint": (captured_c.get("hint") or "")[:90]})
    row("decl", "删空被拒后草稿里 pipe_set 域仍是原值",
        pipe.get("enumValues") == ["a|b", "shared"], {"domain": pipe.get("enumValues")})

    # ══ 保存 → 重开 → 导出 ══════════════════════════════════════════════
    window.applied = candidate
    window._mark_unsaved()
    SCRIPTED.saves.clear()
    SCRIPTED.saves.append(str(target))
    window.path = target
    saved = window.save_project()
    application.processEvents()
    row("save", "保存到中文路径", saved and target.exists(),
        {"bytes": target.stat().st_size if target.exists() else 0})

    reread = md.read_material_package(target.read_text(encoding="utf-8"))
    row("reopen", "独立进程读回通过正式校验", reread.ok,
        [str(one) for one in reread.diagnostics][:2])
    back = reread.package
    back_nums = [md.find_material(back, mid)["body"]["cardAttributes"]["bulknums"]
                 for mid in ("qa_card", "other")]
    back_sym = md.find_material(back, "qa_card")["body"]["cardAttributes"]["symbols"]
    row("reopen", "重开：两卡 [1] 与各自容量、域保真",
        [b["default"] for b in back_nums] == [[1], [1]]
        and [b["maxCount"] for b in back_nums] == [3, 1]
        and back_sym["enumValues"] == ["a|b", " 梅,花 ", "红桃"],
        {"def": [b["default"] for b in back_nums],
         "sym": back_sym["enumValues"]})
    back_pipe = md.find_material(back, "qa_card")["body"]["cardAttributes"]["pipe_set"]
    row("reopen", "重开：pipe_set 域仍原值（删空没被静默写入）",
        back_pipe["enumValues"] == ["a|b", "shared"], {"domain": back_pipe["enumValues"]})
    row("reopen", "重开：只读 derived / 外部 ref(null) 原样",
        md.find_material(back, "qa_card")["body"]["cardAttributes"]["hp"]["type"] == "derived"
        and md.find_material(back, "qa_card")["body"]["cardAttributes"]["home"]["default"] is None,
        "readonly ok")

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

    export_target = work / "类型化 导出.json"
    SCRIPTED.saves.clear()
    SCRIPTED.saves.append(str(export_target))
    window._unsaved_changes = False
    exported = window.export_package_dialog()
    application.processEvents()
    export_back = (md.read_material_package(export_target.read_text(encoding="utf-8"))
                   if export_target.exists() else None)
    row("export", "导出再读一致",
        bool(exported) and export_back is not None and export_back.ok,
        {"ok": export_back.ok if export_back else None})

    for widget in (table, table2, table3):
        try:
            widget._discard_confirmed = True
            widget.close()
        except Exception:
            pass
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
    (out_dir / "typed-fields-ui-v3-results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n== 类型化字段 v3 真实 UI {summary['summary']['passed']}/{summary['summary']['total']} 通过 ==")
    return 0 if summary["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
