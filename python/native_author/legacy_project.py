"""旧网页工程导入与工程说明（M010）。

行文：「拟 `native/legacy_project.py import_legacy(text)` → 作者工程候选、资产来源与诊断；
拟 `edit_metadata(project,name,description,tags)` → `EditResult`。按文件自报版本复用
`rules_document.py validate_document(document)`、`empty_rules_project(document)`。
对照 `web/projectFile.ts readProjectFile`、`web/projectMetadataForm.ts parseProjectMetadataForm`。」

契约（读网页端与真实旧样例后确认）：

- 旧网页工程信封：`{format: "cardgame-project", formatVersion: "1.0.0",
  document: {...}, files: [...]}`。**`files` 在信封层**，不在 `document` 里
  （与 0.2.9 禁止 `document.files` 一致）；`document.assets` 是声明。
- 说明字段：`document.metadata` 可缺省；`name`/`description`/`author`/`rulesVersion`
  是字符串，`tags` 是字符串数组。**本片只改 name/description/tags**，
  `author`/`rulesVersion` **原样保留**；`packageId`/`revision`/`schemaVersion`/
  `semanticVersion` **只读**，不因说明编辑而变。
- `tags` 只接受**字符串数组**（成员原样保留：空串合法、不 trim、不做 `String()` 强转）。
- **小数专项属 M029**：本模块遇到字号小数不解释、不换算，交由 M029 的版本约定；
  这里只按现有 `validate_document` 的结论拒绝并给原字段路径。

本模块只做模型：不改盘、不弹窗。规则窗的打开菜单与项目说明接线须该文件写权，
本轮不越界改 `rules_window.py`。失败一律 `EditResult(package=None)` 且**不改传入的工程**。
"""
from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, Mapping

from . import material_document as md
from . import rules_document as rd

LEGACY_FORMAT = "cardgame-project"
LEGACY_VERSION = "1.0.0"
METADATA_KEYS = ("name", "description", "tags")
# 说明编辑**不许**碰的身份与版本键
READONLY_KEYS = ("packageId", "revision", "schemaVersion", "semanticVersion")


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


# ── 说明（metadata）────────────────────────────────────────────────────
def read_metadata(project: Mapping[str, Any]) -> dict[str, Any]:
    """读出说明表单；**只读不写回**，缺省就返回空串 / `[]`，不顺手补属性。"""
    document = project.get("document")
    metadata = document.get("metadata") if isinstance(document, Mapping) else None
    if not isinstance(metadata, Mapping):
        return {"name": "", "description": "", "tags": []}
    tags = metadata.get("tags")
    return {
        "name": metadata.get("name") if isinstance(metadata.get("name"), str) else "",
        "description": (metadata.get("description")
                        if isinstance(metadata.get("description"), str) else ""),
        "tags": [one for one in tags if isinstance(one, str)]
        if isinstance(tags, (list, tuple)) else [],
    }


def _check_tags(tags: Any) -> list[md.Diagnostic]:
    if tags is None:
        return []
    if not isinstance(tags, (list, tuple)):
        return [_diag("$.tags", "标签必须是 JSON 字符串数组")]
    problems: list[md.Diagnostic] = []
    for position, one in enumerate(tags):
        if not isinstance(one, str):
            problems.append(_diag(
                f"$.tags[{position}]",
                f"标签只接受字符串，收到 {type(one).__name__}（不做强制转换）"))
    return problems


def edit_metadata(project: Mapping[str, Any], name: str | None = None,
                  description: str | None = None,
                  tags: Any = None) -> md.EditResult:
    """改 `name` / `description` / `tags`；`author`/`rulesVersion` 与身份版本**原样保留**。

    传 `None` 表示**这一项不动**（与"设成空串"不同）。
    """
    document = project.get("document")
    if not isinstance(document, Mapping):
        return md.EditResult(None, [_diag("$.document", "工程里没有可用的 document")])
    problems = _check_tags(tags)
    if problems:
        return md.EditResult(None, problems)
    for label, value in (("name", name), ("description", description)):
        if value is not None and not isinstance(value, str):
            return md.EditResult(None, [_diag(f"$.{label}",
                                              f"{label} 必须是字符串")])

    candidate = md._deep_copy(dict(project))
    metadata = candidate["document"].get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
        candidate["document"]["metadata"] = metadata
    if name is not None:
        metadata["name"] = name
    if description is not None:
        metadata["description"] = description
    if tags is not None:
        metadata["tags"] = [one for one in tags]
    # 身份与版本**不许**因说明编辑而改变
    for key in READONLY_KEYS:
        before = document.get(key)
        if candidate["document"].get(key) != before:
            return md.EditResult(None, [_diag(
                f"$.document.{key}", "说明编辑不得改动身份或版本")])
    problems = rd.validate_rules_project(candidate)
    if problems:
        return md.EditResult(None, list(problems)[:8])
    return md.EditResult(candidate, [])


# ── 旧工程导入 ─────────────────────────────────────────────────────────
def _decode(record: Mapping[str, Any]) -> bytes | None:
    payload = record.get("dataBase64")
    if not isinstance(payload, str) or not payload:
        return None
    try:
        return base64.b64decode(payload, validate=True)
    except (ValueError, TypeError):
        return None


def _digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def import_legacy(text: str) -> dict[str, Any]:
    """把旧网页 `cardgame-project/1.0.0` 转成 `cardgame-rules-project` 候选。

    返回 `{"ok", "project", "assetIds", "diagnostics"}`：

    - `document` **原样保留**（含它的 `assets` 声明）；
    - 信封层的 `files` 字节装进**一个只带素材的物料快照**（`materials` 为空）——
      这正是 `assemble_project` 认得的"仅快照供图"形状；
    - 无法无损保留的（未知 format/版本、坏 base64、摘要不符、不能解码、
      `document` 未过现有校验）**按原字段路径拒绝**，`project` 为 `None`。
    """
    diagnostics: list[md.Diagnostic] = []

    if not isinstance(text, str) or not text.strip():
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": [_diag("$", "旧工程内容为空")]}
    try:
        legacy = json.loads(text, object_pairs_hook=md._strict_pairs, parse_constant=md._reject_constant)
    except ValueError as error:
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": [_diag("$", f"不是合法 JSON：{error}")]}
    if not isinstance(legacy, Mapping):
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": [_diag("$", "旧工程必须是对象")]}

    # 旧网页在没有附件时只导出作者文档。沿同一条文档校验与原生重读路径处理。
    if ("schemaVersion" in legacy and not legacy.get("assets")
            and not any(k in legacy for k in ("format", "formatVersion", "document", "files"))):
        legacy = {"format": LEGACY_FORMAT, "formatVersion": LEGACY_VERSION,
                  "document": legacy, "files": []}
    fmt = legacy.get("format")
    version = legacy.get("formatVersion")
    if fmt != LEGACY_FORMAT:
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": [_diag(
                    "$.format",
                    f"只支持旧网页 {LEGACY_FORMAT}，收到 {fmt!r}；不会自动改写")]}
    if version != LEGACY_VERSION:
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": [_diag(
                    "$.formatVersion",
                    f"只支持旧网页 {LEGACY_VERSION}，收到 {version!r}；"
                    f"不自动升级（小数专项见 M029）")]}

    document = legacy.get("document")
    if not isinstance(document, Mapping):
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": [_diag("$.document", "旧工程缺少 document 对象")]}
    # 旧信封**不该**把 files 放进 document（0.2.9 也禁止）
    if document.get("files"):
        diagnostics.append(_diag(
            "$.document.files",
            "document 内出现 files；旧格式的文件字节应在信封层 files"))
    problems = rd.validate_document(document)
    if problems:
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": list(problems)[:8]}

    files: list[dict[str, Any]] = []
    asset_ids: list[str] = []
    declarations = document.get("assets")
    declared_by_path: dict[str, Mapping[str, Any]] = {}
    if isinstance(declarations, (list, tuple)):
        for one in declarations:
            if isinstance(one, Mapping) and isinstance(one.get("packagePath"), str):
                declared_by_path[one["packagePath"]] = one

    for position, entry in enumerate(legacy.get("files") or []):
        where = f"$.files[{position}]"
        if not isinstance(entry, Mapping):
            diagnostics.append(_diag(where, "必须是对象"))
            continue
        path = entry.get("packagePath")
        if not isinstance(path, str) or not path:
            diagnostics.append(_diag(f"{where}.packagePath",
                                     "packagePath 必须是非空字符串"))
            continue
        raw = _decode(entry)
        if raw is None:
            diagnostics.append(_diag(f"{where}.dataBase64",
                                     "文件内容不是合法 base64"))
            continue
        declared_digest = entry.get("contentDigest")
        actual = _digest(raw)
        if isinstance(declared_digest, str) and declared_digest and \
                declared_digest != actual:
            diagnostics.append(_diag(
                f"{where}.contentDigest",
                f"文件字节与声明摘要不符（声明 {declared_digest}，实算 {actual}）"))
            continue
        media = entry.get("mediaType")
        if isinstance(media, str) and media:
            decoded, detail = md.qt_decode(raw, media)
            if not decoded:
                diagnostics.append(_diag(
                    where, f"文件字节无法按 {media} 解码：{detail}"))
                continue
        files.append(md._deep_copy(dict(entry)))
        matching = declared_by_path.get(path)
        if matching is not None:
            asset_id = matching.get("assetId")
            if isinstance(asset_id, str) and asset_id:
                asset_ids.append(asset_id)

    if diagnostics:
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": diagnostics}

    # QA-M010-ASSET01：**声明必须逐条配到字节**，`files` 为空也要核。
    # 只校验"给了字节的那些"会放过"声明了却没图"的旧包（C369 实测）。
    provided = {str(one.get("packagePath")): one for one in files}
    for position, declared in enumerate(declarations
                                        if isinstance(declarations, (list, tuple))
                                        else []):
        if not isinstance(declared, Mapping):
            continue
        path = declared.get("packagePath")
        where = f"$.document.assets[{position}].packagePath"
        if not isinstance(path, str) or not path:
            diagnostics.append(_diag(
                where, "素材声明缺少 packagePath，无法与文件配对"))
            continue
        entry = provided.get(path)
        if entry is None:
            diagnostics.append(_diag(
                where,
                f"声明了素材 {declared.get('assetId')!r}（路径 {path}），"
                f"但旧工程没有任何文件提供它的字节"))
            continue
        for key in ("mediaType", "contentDigest"):
            declared_value = declared.get(key)
            file_value = entry.get(key)
            if declared_value is not None and file_value is not None and \
                    declared_value != file_value:
                diagnostics.append(_diag(
                    f"$.document.assets[{position}].{key}",
                    f"声明 {declared_value!r} 与提供文件的 {file_value!r} 不一致"))
    if diagnostics:
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": diagnostics}

    project: dict[str, Any] = {
        "format": "cardgame-rules-project",
        "formatVersion": "1.0.0",
        "document": md._deep_copy(dict(document)),
        "materialImports": [],
    }
    if files:
        # 只带素材的快照：materials 为空，字节与声明都来自旧信封/文档
        package = {
            "format": "cardgame-material-package",
            "formatVersion": "1.0.0",
            "packageId": f"legacy-{document.get('packageId') or 'project'}",
            "revision": 0,
            "materials": [],
            "assets": [md._deep_copy(one) for one in
                       (declarations if isinstance(declarations, (list, tuple))
                        else []) if isinstance(one, Mapping)],
            "files": files,
            "dependencies": {"methods": [], "markers": [], "events": [],
                             "definitions": []},
        }
        problems = md.validate_material_package(package)
        if problems:
            return {"ok": False, "project": None, "assetIds": [],
                    "diagnostics": list(problems)[:8]}
        project["materialImports"] = [
            rd.build_snapshot(package, import_id=None)]
    problems = rd.validate_rules_project(project)
    if problems:
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": list(problems)[:8]}
    # **不把作者打不开的文件交出去**：还要确认它能被原生入口重新读回。
    # 例如带 `fontSize: 12.5` 的旧工程：`validate_rules_project` 会过，但
    # `read_rules_project` 按 1.0.0 的数值边界拒（小数属 M029 的版本约定）。
    reread = rd.read_rules_project(json.dumps(project, ensure_ascii=False))
    if not reread.ok:
        return {"ok": False, "project": None, "assetIds": [],
                "diagnostics": list(reread.diagnostics)[:8] + [_diag(
                    "$.document",
                    "该旧工程含本版读不回来的值（小数见 M029）；"
                    "导入后无法在原生入口重新打开，故不产出候选")]}
    return {"ok": True, "project": project,
            "assetIds": asset_ids, "diagnostics": []}
