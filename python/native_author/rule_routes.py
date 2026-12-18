"""Extra rule window routes. Snapshots belong to this window and never modify a run."""
from copy import deepcopy
import json
from PySide6.QtWidgets import QInputDialog, QPushButton

from . import rules_document as rd, rules_assembly as assembly


def samples(w):
    from .legacy_samples import choose_sample
    project = choose_sample(w)
    if project is None or not w._confirm_replace("载入规则示例"):
        return
    w.assistant.new_document()
    w.history.reset()
    w.path = w._legacy_source = None
    w._reset_debug_external_source()
    w._adopt_agent(project)
    w.navigation["运行调试"].click()
    w._set_status("示例已载入。点「编译当前工程」，再用「试跑上次编译」选择玩法。")


UPGRADES = {"0.2.2": "事件段", "0.2.3": "订阅事件", "0.2.4": "限制使用次数",
            "0.2.5": "卡牌属性", "0.2.11": "自动推进、席位与归属"}


def targets(version):
    if version == "0.2.11":
        return ["0.2.12"]
    old = ["0.2." + str(i) for i in (0, 1, 2, 3, 4, 5, 6, 9)]
    if version not in old:
        return []
    return [v for v in UPGRADES if (v == "0.2.11" and old.index(version) >= 2)
            or (v != "0.2.11" and old.index(version) < old.index(v))]


def upgrade(w):
    original = w.applied
    if not original:
        w._set_status("请先打开规则工程。")
        return
    version = original["document"]["schemaVersion"]
    if version == "0.2.11":
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog
        from .action_groups import save_upgrade_copy
        name, _ = QFileDialog.getSaveFileName(w, "另存 0.2.12 工程，启用组合动作、属性和牌型",
                                              "新版规则.json", "规则工程 (*.json)")
        if not name or w.applied is not original:
            return
        target = Path(name)
        result = save_upgrade_copy(original, w.path or w._legacy_source, target)
        if not result.ok:
            w._set_status(str(result.diagnostics[0]), error=True)
            return
        candidate = w._read_candidate(target)
        if not candidate or candidate != result.package:
            w._set_status("副本重读不一致，当前工程已保留。", error=True)
            return
        w.assistant.new_document()
        w.history.reset()
        w.path, w._legacy_source = target, None
        w._reset_debug_external_source()
        w.applied = candidate
        w._mark_clean()
        w._refresh_all()
        w._clear_assembly_result("工程已更换，请重新编译。")
        w._set_status(f"已打开 0.2.12 副本 · {target.name}")
        return
    options = {v + " · " + UPGRADES[v]: v for v in targets(version)}
    if not options:
        w._set_status(f"当前规则版本 {version} 没有可直接升级的选项。")
        return
    pick, ok = QInputDialog.getItem(w, "升级规则版本", f"当前 {version}，请选择要启用的功能",
                                   list(options), 0, False)
    if not ok or original is not w.applied:
        return
    target = options[pick]
    project = deepcopy(original)
    project["document"].update(schemaVersion=target, semanticVersion=target)
    problems = rd.validate_rules_project(project)
    if problems:
        w._set_status(f"无法升级到 {target}。{problems[0]}", error=True)
        return
    w._adopt_agent(project)
    w._set_status(f"已把规则从 {version} 升到 {target}。旧版物料可能需要补充字段，请重新编译。可撤销或另存副本。")


def remember(w, doc, methods, summary):
    w.compiled_snapshot = deepcopy((doc, methods or {}, summary))


def compile_current(w):
    if not w.applied:
        w._set_status("请先打开规则工程。")
        return False
    result = assembly.compile_project(w.applied)
    w.current_compile = None
    w.debug_diagnostics.clear()
    w._debug_located = None
    version = w.applied["document"]["schemaVersion"]
    revision = w.history.revision
    if not result.ok:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidgetItem
        problems = result.diagnostics
        for diagnostic in problems:
            field = w._source_text(diagnostic)
            message = diagnostic.get("message", "请检查规则设置")
            item = QListWidgetItem(f"{message}  ·  {field}")
            item.setToolTip(f"{diagnostic.get('code')}  {field}")
            item.setData(Qt.UserRole, dict(compileRevision=revision, diagnostic=diagnostic))
            w.debug_diagnostics.addItem(item)
        w.debug_diagnostics.setCurrentRow(0)
        w.debug_label.setText(f"规则 {version}  ·  编译未通过，选择一项后点「定位」。")
        w.debug_view.setPlainText("\n".join(f"{i}. {d['message']}" for i, d in enumerate(problems, 1)))
        suffix = "可试跑上次编译成功的版本。" if getattr(w, "compiled_snapshot", None) else ""
        w._set_status(f"编译失败。{problems[0]['message']} {suffix}", error=True)
        return False
    remember(w, result.document, result.catalog, result.summary)
    w.current_compile = dict(revision=revision, projectDigest=result.project_digest,
                             authorDigest=result.summary.get("authorDigest"),
                             schemaVersion=version, catalogVersion=result.catalog_version)
    w.debug_label.setText(f"规则 {version}  ·  方法目录 {result.catalog_version}  ·  第 {revision} 次修订")
    w.debug_view.setPlainText(json.dumps({**result.summary, **w.current_compile},
                                         ensure_ascii=False, indent=2, default=str))
    w._set_status("编译成功。点「试跑上次编译」查看这份配置的运行结果。")
    return True


def locate_compile(w, diagnostic, revision):
    """Navigate only within the document revision that produced the diagnostic."""
    if revision != w.history.revision or not w.applied:
        w._set_status("工程已改动，请重新编译。", error=True)
        return False
    source = diagnostic.get("source")
    source = source if isinstance(source, dict) else {}
    owner = source.get("definitionId")
    field = diagnostic.get("fieldPath") or source.get("fieldPath") or ""
    node = source.get("nodePath")
    w._debug_located = dict(definitionId=owner, nodePath=node, fieldPath=field,
                            revision=revision)
    if diagnostic.get("code") == "NATIVE-COMPILE-TOOL" and owner and node:
        for group in ("queries", "patterns", "events"):
            if field.startswith(f"$.document.{group}["):
                route = w.open_event_dialog if group == "events" else w.open_query_dialog
                route(location=(group, owner, node, "工具或参数"))
                return True
    if owner and any(event.get("id") == owner for event in w.applied["document"].get("events", [])):
        return w._open_event_for(owner) is not None
    lines = [diagnostic.get("message", ""), f"字段  {field or '工程'}"]
    if owner:
        lines.append(f"对象  {owner}")
    if diagnostic.get("span"):
        lines.append("位置  " + str(diagnostic["span"]))
    w.debug_view.setPlainText("\n".join(lines))
    cursor = w.debug_view.document().find("字段  " + (field or "工程"))
    w.debug_view.setTextCursor(cursor)
    w.debug_view.setFocus()
    return True


def previous(w):
    from .previous_run import PreviousDialog
    if not getattr(w, "compiled_snapshot", None):
        w._set_status("请先编译工程。")
        return
    doc, catalog, summary = deepcopy(w.compiled_snapshot)
    dialog = PreviousDialog(doc, catalog, w, expected_digest=summary.get("authorDigest"))
    dialog.exec()
    dialog.deleteLater()


def choices(w):
    from .debug_choices import ChoiceDialog
    active = getattr(w, "_debug_session", None)
    if not active or active.closed:
        w._set_status("先选含选牌轮的流程，再点「编译并开局」。")
        return
    dialog = ChoiceDialog(active, w)
    dialog.exec()
    dialog.deleteLater()
    if active.closed:
        w._debug_control.bind(None)
        w._debug_session = None
        w.debug_label.setText("调试会话已关闭，以下为最近一次运行记录。")
        w._set_status("已结束调试。点「编译并开局」可重新开始。")
    else:
        w._after_debug_command()


def receipts(w):
    from .receipt_source import ReceiptSourceDialog
    active = getattr(w, "_debug_session", None)
    result = getattr(getattr(active, "last", None), "snapshot", None)
    doc = getattr(active, "source_document", None)
    if not doc or not result:
        w._set_status("请在当前调试局单步执行，或打开「试跑上次编译」查看那次试跑的记录。")
        return
    session = active.manager.sessions.get(active.session_id) if getattr(active, "manager", None) else None
    if session and session.runtime.execution_traces:
        # The author's local journal includes failed attempts. Player projection stays separate.
        from rules_v1.runtime.region_occurrence import record_to_json
        result = {**result, "planSource": session.plan_source,
                  "executions": list(session.runtime.execution_traces.values()),
                  "regionCommitRecords": [record_to_json(r) for r in session.runtime.region_records]}
    dialog = ReceiptSourceDialog(doc, result, w)
    dialog.exec()
    dialog.deleteLater()


def experiment(w):
    from .experiment_dialog import ExperimentDialog
    package = (w._debug_pending_package if getattr(w, "_debug_use_external", False) else w.applied)
    if not package:
        w._set_status("请先选择调试工程。")
        return
    doc = w._package_document(package)
    flow_id = w.debug_flow_box.currentText()
    if not flow_id or not any(e.get("flowId")==flow_id for e in doc.get("events", [])):
        w._set_status("请选择一个已配置事件的流程。")
        return
    dialog = ExperimentDialog(doc, flow_id, lambda entries: w.run_debug_start(experiment=entries), w)
    dialog.exec()
    dialog.deleteLater()


def attach(w):
    from .exchange_files import export_document
    for key, text, action in (
            ("export_document", "导出网页作者配置…", export_document),
            ("sample_list", "更多规则示例…", samples), ("upgrade_rules", "升级规则版本…", upgrade),
            ("compile_current", "编译当前工程", compile_current), ("previous_run", "试跑上次编译…", previous),
            ("debug_choices", "代玩家选牌与比较…", choices),
            ("receipt", "查看记录来源…", receipts),
            ("experiment", "编排实验事项…", experiment)):
        button = QPushButton(text, w)
        button.clicked.connect(lambda checked=False, callback=action: callback(w))
        setattr(w, key + "_button", button)
