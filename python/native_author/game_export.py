"""M009a ②：把规则工程导出为 0.2.9 `cardgame-project` 容器。

行文：「拟 `native/game_export.py export_sample(applied_project,target_path)`，
走 M008 的 `assemble_project(project)` 并按 `web/projectFile.ts exportContainerText`
写一份 0.2.9 `cardgame-project`，携带素材，返回路径或诊断；**失败保旧文件**。」

契约（`projectFile.ts exportContainerText`，**先读后写**）：
- **没有素材**：导出**原作者 JSON**（与以前逐字节同形）；
- **有素材**：要求 `document.assets` 与内容**一一对应且摘要/类型匹配**，
  写 `cardgame-project` 容器，**保持原 author 的 `schemaVersion`/`packageId`/`revision`
  与原图字节**；
- 内容不齐或对不上 → **返回诊断，不悄悄导出半个包**。

产物形状：`{format:"cardgame-project", formatVersion:"1.0.0", document, files}`。
本模块只做文件导出；浏览器侧的导入与 open/step 实测不在本片。
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Mapping

from . import material_document as md

CONTAINER_FORMAT = "cardgame-project"
CONTAINER_VERSION = "1.0.0"


class ExportResult:
    """导出结果：成功给路径与字节数，失败给诊断且**不碰旧文件**。"""

    def __init__(self, ok: bool, path: Path | None,
                 diagnostics: list[md.Diagnostic], size: int = 0) -> None:
        self.ok = ok
        self.path = path
        self.diagnostics = diagnostics
        self.size = size

    def __repr__(self) -> str:            # pragma: no cover - 调试用
        return f"ExportResult(ok={self.ok}, path={self.path}, size={self.size})"


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


def container_text(project: Mapping[str, Any]) -> tuple[str | None, list[md.Diagnostic]]:
    """把已装配好的规则工程转成容器文本；返回 `(文本, 诊断)`。

    素材来源：工程里每个快照的 `assets`/`files`（M008 的装配已经把它们与
    `document` 的声明对齐过）。**声明与内容必须一一对应**。
    """
    document = project.get("document")
    if not isinstance(document, Mapping):
        return None, [_diag("$.document", "工程里没有可用的 document")]
    # 汇总所有快照提供的文件字节（packagePath → 记录）
    provided: dict[str, dict] = {}
    declared: dict[str, dict] = {}
    for slot in project.get("materialImports") or []:
        if not isinstance(slot, Mapping):
            continue
        for one in slot.get("files") or []:
            if isinstance(one, Mapping) and isinstance(one.get("packagePath"), str):
                provided[one["packagePath"]] = dict(one)
        for one in slot.get("assets") or []:
            if isinstance(one, Mapping) and isinstance(one.get("assetId"), str):
                declared[one["assetId"]] = dict(one)
    for one in document.get("assets") or []:
        if isinstance(one, Mapping) and isinstance(one.get("assetId"), str):
            declared.setdefault(one["assetId"], dict(one))

    problems: list[md.Diagnostic] = []
    files: list[dict] = []
    seen_paths: set[str] = set()
    for asset_id, asset in declared.items():
        path = asset.get("packagePath")
        if not isinstance(path, str) or not path:
            problems.append(_diag(
                f"$.assets[{asset_id}].packagePath",
                f"素材 {asset_id} 缺少 packagePath"))
            continue
        entry = provided.get(path)
        if entry is None:
            problems.append(_diag(
                f"$.assets[{asset_id}].packagePath",
                f"素材 {asset_id} 的声明路径 {path} 没有任何文件提供字节"))
            continue
        for key in ("mediaType", "contentDigest"):
            if asset.get(key) is not None and entry.get(key) is not None \
                    and asset[key] != entry[key]:
                problems.append(_diag(
                    f"$.assets[{asset_id}].{key}",
                    f"声明的 {asset[key]!r} 与文件的 {entry[key]!r} 不一致"))
        payload = entry.get("dataBase64")
        if not isinstance(payload, str) or not payload:
            problems.append(_diag(
                f"$.files[{path}].dataBase64", f"{path} 没有字节"))
            continue
        # C465：多个 assetId 可以指向**同一个** packagePath——文件按路径只收集一次。
        # 声明仍按 assetId 各留一条（`declared` 不合并）；相同内容的不同路径**分别输出**。
        if path in seen_paths:
            continue
        seen_paths.add(path)
        files.append({
            "packagePath": path,
            "mediaType": entry.get("mediaType"),
            "contentDigest": entry.get("contentDigest"),
            "dataBase64": payload,
        })
    if problems:
        return None, problems

    if not declared:
        # 没有素材 → 导出**原作者 JSON**（保持逐字节同形的写法）
        body = dict(document)
        body.pop("assets", None)
        body.pop("files", None)
        return json.dumps(body, ensure_ascii=False, indent=2) + "\n", []

    container = {
        "format": CONTAINER_FORMAT,
        "formatVersion": CONTAINER_VERSION,
        "document": dict(document),
        "files": files,
    }
    return json.dumps(container, ensure_ascii=False, indent=2) + "\n", []


class CheckedExport:
    """M032：**已检查过**的那一代装配，导出时按摘要核对再用。

    `project_digest` 来自当前已应用规则与全部快照的**有序文件形状**——
    工程一变摘要就变，于是过期的检查结论不会被误用。
    `assembly` 取同一次完整装配的 `AssemblyResult`。
    """

    def __init__(self, project_digest: str, assembly) -> None:
        self.project_digest = project_digest
        self.assembly = assembly

    def __repr__(self) -> str:            # pragma: no cover - 调试用
        return (f"CheckedExport(digest={self.project_digest[:12]}…, "
                f"ok={getattr(self.assembly, 'ok', None)})")


def project_digest(project: Mapping[str, Any]) -> str:
    """当前已应用规则与全部快照的**有序内容**的摘要。

    M032 的用途是「工程有没有变」，所以必须对**内容**敏感——只取形状（类型名）
    会让改 `revision`、改某个字段值都不改变摘要，过期检测形同虚设。
    序列按原序（同一条目换顺序算不同），映射按键排序（同内容不同键序算同一代）。
    """
    import hashlib

    payload = json.dumps(_canonical(project), ensure_ascii=False,
                         sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _canonical(value: Any) -> Any:
    """把工程压成可稳定比较的结构：映射按键排序、序列保原序。"""
    if isinstance(value, Mapping):
        return {str(key): _canonical(value[key])
                for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple)):
        return [_canonical(one) for one in value]
    return value


def export_sample(applied_project: Mapping[str, Any],
                  target_path: str | Path,
                  writer=None) -> ExportResult:
    """装配 → 生成容器文本 → **原子写**。失败保旧文件。"""
    from . import rules_assembly as ra

    checked = ra.inspect_initial_state(applied_project)
    if not checked.ok:
        return ExportResult(False, None, list(checked.diagnostics)[:8])
    # C378 `QA-M009A-EXPORT-ASSEMBLY01`：必须写出**实际检查过的那份装配文档**。
    # v1 用原始 `applied_project.document`，于是导出容器里只有原文的 `table`、
    # 缺快照供给的 `token` 与素材声明；生产 reader 与 worker 随后报
    # `COMPILE-011（pawnA.definitionId=token 未声明）`。
    assembled = checked.assembled_document
    exportable = applied_project
    if isinstance(assembled, Mapping):
        exportable = dict(applied_project)
        exportable["document"] = dict(assembled)
    text, problems = container_text(exportable)
    if text is None:
        return ExportResult(False, None, problems[:8])
    target = Path(target_path)
    if writer is None:
        writer = md._qsavefile_write
    outcome = writer(target, text)
    ok, message = outcome if isinstance(outcome, tuple) else (bool(outcome), "")
    if not ok:
        return ExportResult(False, None, [_diag(
            "$file", f"写盘失败（旧文件保留）：{message or '临时文件未能换名'}")])
    return ExportResult(True, target, [], len(text.encode("utf-8")))


def export_game(applied_project: Mapping[str, Any], target_path: str | Path,
                checked_generation: "CheckedExport | None",
                writer=None) -> ExportResult:
    """M032：用**已检查过的那一代装配**导出完整游戏包。

    三步，顺序不能换：

    1. 先核当前已应用工程的摘要与 `checked_generation.project_digest` 一致——
       工程一变，上次的检查结论就作废，不导出过期内容；
    2. 用 `checked_generation.assembly.document` 与 `asset_contents`，
       而不是重新装配——检查过哪份就导出哪份；
    3. 复用 `container_text` 的容器形状与 `md._qsavefile_write` 的原子写入，
       失败**保留目标原字节**。

    `checked_generation` 为 `None` 表示还没做过完整包校验，直接拒绝。
    """
    if not isinstance(applied_project, Mapping):
        return ExportResult(False, None, [_diag("$", "规则工程必须是对象")])
    if checked_generation is None:
        return ExportResult(False, None, [_diag(
            "$checked",
            "还没有做过完整包校验：先点「完整包校验」，成功后再导出")])
    assembly = getattr(checked_generation, "assembly", None)
    if assembly is None or not getattr(assembly, "ok", False):
        return ExportResult(False, None, [_diag(
            "$checked.assembly", "上一次完整包校验没有通过，不能导出")])
    current = project_digest(applied_project)
    if current != checked_generation.project_digest:
        return ExportResult(False, None, [_diag(
            "$checked.projectDigest",
            "工程在校验之后发生了变化：请重新做完整包校验再导出")])
    assembled = getattr(assembly, "document", None)
    if not isinstance(assembled, Mapping):
        return ExportResult(False, None, [_diag(
            "$checked.assembly.document", "检查过的装配没有可用 document")])
    exportable = dict(applied_project)
    exportable["document"] = dict(assembled)
    contents = getattr(assembly, "asset_contents", None) or {}
    if contents:
        exportable = _with_assembled_contents(exportable, contents)
    text, problems = container_text(exportable)
    if text is None:
        return ExportResult(False, None, problems[:8])
    target = Path(target_path)
    if writer is None:
        writer = md._qsavefile_write
    outcome = writer(target, text)
    ok, message = outcome if isinstance(outcome, tuple) else (bool(outcome), "")
    if not ok:
        return ExportResult(False, None, [_diag(
            "$file",
            f"写盘失败（旧文件保留）：{message or '临时文件未能换名'}")])
    return ExportResult(True, target, [], len(text.encode("utf-8")))


def _with_assembled_contents(project: Mapping[str, Any],
                            contents: Mapping[str, Any]) -> dict:
    """把装配输出的素材字节并进导出用的工程副本（**不改入参**）。

    C465：`AssemblyResult.asset_contents` 实际是 **assetId → bytes**，
    不是"路径 → base64 文本"。所以键要按 **assetId** 查声明，取它声明的
    `packagePath` / `mediaType` / `contentDigest`，再把已验证字节编码成 base64。
    """
    exportable = dict(project)
    # 先把「assetId → 声明」汇总起来（快照声明优先，document 兜底）
    declared: dict[str, dict] = {}
    for slot in project.get("materialImports") or []:
        if not isinstance(slot, Mapping):
            continue
        for one in slot.get("assets") or []:
            if isinstance(one, Mapping) and isinstance(one.get("assetId"), str):
                declared[one["assetId"]] = dict(one)
    document = project.get("document")
    if isinstance(document, Mapping):
        for one in document.get("assets") or []:
            if isinstance(one, Mapping) and isinstance(one.get("assetId"), str):
                declared.setdefault(one["assetId"], dict(one))

    # assetId → 要写出的文件记录（按 packagePath 去重，同路径只出一条）
    resolved_files: dict[str, dict] = {}
    for asset_id, payload in (contents or {}).items():
        declaration = declared.get(str(asset_id))
        if declaration is None:
            continue                       # 没有声明的字节不导出
        path = declaration.get("packagePath")
        if not isinstance(path, str) or not path:
            continue
        if path in resolved_files:
            continue
        raw = payload
        if isinstance(raw, (bytes, bytearray)):
            encoded = base64.b64encode(bytes(raw)).decode("ascii")
        elif isinstance(raw, str):
            encoded = raw                  # 已是 base64 文本，原样保留
        else:
            continue
        resolved_files[path] = {
            "packagePath": path,
            "mediaType": declaration.get("mediaType"),
            "contentDigest": declaration.get("contentDigest"),
            "dataBase64": encoded,
        }

    slots: list[dict] = []
    for slot in project.get("materialImports") or []:
        if not isinstance(slot, Mapping):
            continue
        copied = dict(slot)
        merged: list[dict] = [dict(one) for one in (slot.get("files") or [])
                              if isinstance(one, Mapping)]
        seen = {one.get("packagePath") for one in merged}
        for path, record in resolved_files.items():
            if path in seen:
                continue
            merged.append(record)
        copied["files"] = merged
        slots.append(copied)
    exportable["materialImports"] = slots
    return exportable
