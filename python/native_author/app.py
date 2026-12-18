"""应用装配：单个 QApplication + MaterialWindow。

启动错误不吞掉：返回非零退出码，并把诊断写到 stderr / 启动提示。
"""
from __future__ import annotations

import json
import sys


_OPEN_WINDOWS: list = []      # 强引用，防止窗口被 GC 回收


def _self_check(window, package_path: str | None, report_path: str) -> int:
    """启动自检：打开文件 → 抓一张窗口截图 → 写出关键字段 → 退出。

    存在的理由：验证"N2a 的**启动入口**真的能打开某份文件并显示它的值"。
    它走的是与人工启动**同一条**路径（`main()` → `MaterialWindow` → `open_project`），
    只是把"人看"换成"写 JSON + grab"，因此可以在**独立进程**里取证，
    不必依赖外部截图工具（那类工具在本机被限制编译 C#）。
    """
    from pathlib import Path

    report: dict = {"opened": None, "screenshot": None, "fields": {},
                    "diagnostics": [], "window": {}}
    report["window"] = {
        "title": window.windowTitle(),
        "size": [window.size().width(), window.size().height()],
        "visible": window.isVisible(),
    }
    if package_path is not None:
        report["opened"] = window.open_project(package_path)
        if not report["opened"]:
            report["diagnostics"].append(str(window.status_label.text()))
    package = window.applied or {}
    for material in package.get("materials", []) or []:
        attributes = (material.get("body") or {}).get("cardAttributes") or {}
        integers = {name: (decl or {}).get("default")
                    for name, decl in attributes.items()
                    if isinstance(decl, dict) and decl.get("type") == "integer"}
        readonly = {name: decl for name, decl in attributes.items()
                    if isinstance(decl, dict) and decl.get("type") != "integer"}
        forms = ((material.get("body") or {}).get("appearance") or {}).get("forms") or []
        faces = [{"formId": form.get("formId"),
                  "faces": [{"faceId": face.get("faceId"),
                             "imageAssetId": ((face.get("style") or {}).get("imageAssetId"))}
                            for face in form.get("faces") or []]}
                 for form in forms]
        report["fields"][str(material.get("id"))] = {
            "integers": integers, "readonly": readonly, "faces": faces,
            "unknownBodyKeys": [key for key in (material.get("body") or {})
                                if key.startswith("x-")],
        }
    report["assets"] = [{"assetId": one.get("assetId"),
                         "packagePath": one.get("packagePath"),
                         "contentDigest": one.get("contentDigest"),
                         "bytes": len(__import__("base64").b64decode(
                             next((f.get("dataBase64", "") for f in package.get("files", []) or []
                                   if f.get("packagePath") == one.get("packagePath")), "")
                             or "")),
                         }
                        for one in package.get("assets", []) or []]
    window.show()
    window.repaint()
    shot = str(Path(report_path).with_suffix(".png"))
    if window.grab().save(shot):
        report["screenshot"] = shot
    Path(report_path).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"self_check": report_path, "opened": report["opened"],
                      "screenshot": report["screenshot"]}, ensure_ascii=False))
    return 0 if report["opened"] is not False else 1


def main(argv: list[str] | None = None) -> int:
    """创建单个 QApplication 与主窗口。返回进程退出码。

    `--self-check <json>`：启动自检（打开给定文件、抓窗口截图、写字段报告后退出），
    用于在独立进程里验证启动入口，不影响人工使用。
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    # `--rules [文件]`：直接打开**规则工程窗口**（N2b 第一片）。
    # 与物料窗是同一个 QApplication 下的**两个独立窗口**，状态互不共享。
    demo = "--demo" in arguments
    if demo:
        arguments.remove("--demo")
        arguments.insert(0, "--rules")
    rules_mode = "--rules" in arguments
    if rules_mode:
        arguments.remove("--rules")
    self_check_path: str | None = None
    if "--self-check" in arguments:
        index = arguments.index("--self-check")
        if index + 1 >= len(arguments):
            print("--self-check 需要一个 JSON 输出路径", file=sys.stderr)
            return 2
        self_check_path = arguments[index + 1]
        del arguments[index:index + 2]
    package_path = arguments[0] if arguments else None

    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as error:
        print(f"无法加载 PySide6：{error}\n"
              f"请在项目 .venv 里安装 requirements-native-author.txt 指定的版本。",
              file=sys.stderr)
        return 2

    from .material_window import MaterialWindow
    from .material_roadmap import add_material_roadmap

    if rules_mode:
        from .rules_window import RulesWindow
        application = QApplication.instance()
        if application is None:
            application = QApplication(sys.argv[:1])
        application.setApplicationName("Cardgame 规则工程")
        rules_window = RulesWindow()
        rules_window.show()
        if demo:
            from pathlib import Path
            package = Path(__file__).parent / "examples" / "high-card.json"
            if not rules_window.open_project(package):
                print(rules_window.status_label.text(), file=sys.stderr)
                return 1
            rules_window.path = None
            rules_window.history.reset()
            rules_window._mark_clean()
            rules_window.navigation["规则编辑"].click()
            rules_window._set_status("点「逐轮试玩」开始对局。用「抽牌与计分」修改获胜条件，保存时请选择新文件。")
        opened = arguments[0] if arguments and not demo else None
        if opened is not None and not rules_window.open_project(opened):
            print(f"打开规则工程失败：{rules_window.status_label.text()}",
                  file=sys.stderr)
            return 1
        # **强引用必须可靠**：挂在 QApplication 实例上不保证能兜住（Shiboken 对象
        # 的属性未必持久），窗口一旦被 GC 回收，"最后一个窗口关闭"会让 exec()
        # 立刻返回 0 —— 作者看到窗口一闪就没（本轮实测抓到的真缺陷）。
        # 用模块级列表兜住，生命周期到进程结束。
        _OPEN_WINDOWS.append(rules_window)
        return application.exec()

    application = QApplication.instance()
    if application is None:
        application = QApplication(sys.argv[:1])
    application.setApplicationName("Cardgame 物料工程")

    window = MaterialWindow()
    add_material_roadmap(window)
    if self_check_path is not None:
        return _self_check(window, package_path, self_check_path)
    window.show()
    if package_path is not None:
        if not window.open_project(package_path):
            QMessageBox.warning(window, "打开失败",
                                str(window.status_label.text()))
    return int(application.exec())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
