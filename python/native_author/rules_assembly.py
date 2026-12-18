"""作者规则装配与编译（E01a），以及 0.2.9 样例初态检查。

入口：
1. `assemble_project(project)` —— 纯候选：把物料快照的定义**按精确 id** 合并进
   `document.definitions`，把素材按精确 `assetId`/`packagePath` 合并，**不改盘、不改入参**。
2. `inspect_initial_state(project)` —— 用**真实**编译与初始化读初态：
   `build_package → compile_package(0.2.9 目录) → initialize_match(两索引)`，
   `summary` 从真实 `MatchState` / `card_field` 读，**不伪造 state**。
3. `compile_project(project, profile=None)` —— 完整装配、选择实际方法目录，
   返回 I1 编译摘要、工程内容摘要及作者诊断。

严格边界：
- 样例初态只支持 `document.schemaVersion == 0.2.9`；其他版本提示选装配样例，
  **不自动升级**。
- `materialImports` / `format` 等作者元数据**不得注入**游戏 document。
- 冲突一律**拒并指位**，不覆盖、不做全字符串替换。
- 只读候选与初态：不执行回合、不写盘、不改当前工程。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from . import material_document as md
from . import rules_document as rd

ASSEMBLY_VERSION = "0.2.9"
ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "packages" / "contracts" / "schema" / "rules-v1" / ASSEMBLY_VERSION
EXAMPLES_DIR = Path(__file__).resolve().parent / "examples"
ASSEMBLY_EXAMPLE = EXAMPLES_DIR / "assembly-0.2.9.json"
MATERIAL_EXAMPLE = EXAMPLES_DIR / "material-0.2.9.json"
_STRING_DELEGATION_VERSIONS = frozenset(f"0.1.{index}" for index in range(6))
_SHARED_METHOD_VERSIONS = frozenset(f"0.2.{index}" for index in range(7))


@dataclass
class AssemblyResult:
    """装配候选。`ok=False` 时 `document` 必为 `None`（**不留半成品**）。"""

    ok: bool
    document: dict[str, Any] | None = None
    asset_contents: dict[str, bytes] = field(default_factory=dict)
    diagnostics: list[md.Diagnostic] = field(default_factory=list)


@dataclass
class AssemblyCheckResult:
    """初态检查结果。`stage` 说明失败发生在哪一层。"""

    ok: bool
    stage: str = "assemble"          # assemble / compile / setup
    diagnostics: list[md.Diagnostic] = field(default_factory=list)
    assembled_document: dict[str, Any] | None = None
    summary: dict[str, Any] = field(default_factory=dict)


@dataclass
class CompiledProjectResult:
    """本次候选编译；成功时提供装配文档、实际目录和 I1 摘要。"""

    ok: bool
    document: dict[str, Any] = field(default_factory=dict)
    catalog: dict[str, Any] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    project_digest: str = ""
    catalog_version: str = ""


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


def _decode_file_bytes(entry: Mapping[str, Any]) -> bytes | None:
    """把快照/文档 `files[]` 里的 `dataBase64` 解成原始字节（非法即 None）。"""
    import base64
    payload = entry.get("dataBase64")
    if not isinstance(payload, str) or not payload:
        return None
    try:
        return base64.b64decode(payload, validate=True)
    except (ValueError, TypeError):
        return None


def _digest_of(raw: bytes) -> str:
    import hashlib
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _asset_signature(record: Mapping[str, Any]) -> str:
    """素材声明的身份：路径 + 媒体类型 + 摘要（用于判断"同一份声明"）。"""
    return (f"{record.get('packagePath')!r}/{record.get('mediaType')!r}/"
            f"{record.get('contentDigest')!r}")


def _file_matches_declaration(entry: Mapping[str, Any],
                              record: Mapping[str, Any]) -> bool:
    """文件字节记录是否满足该声明：路径、媒体类型、摘要都要对上。"""
    if entry.get("packagePath") != record.get("packagePath"):
        return False
    declared_media = record.get("mediaType")
    entry_media = entry.get("mediaType")
    if declared_media is not None and entry_media is not None \
            and entry_media != declared_media:
        return False
    declared_digest = record.get("contentDigest")
    entry_digest = entry.get("contentDigest")
    if declared_digest is not None and entry_digest is not None \
            and entry_digest != declared_digest:
        return False
    return True


def _source_path(one: Any) -> str:
    """把编译器诊断的 `SourceRef` 转成**能指回作者输入**的诊断路径。

    C364 `QA-N2B-ASSEMBLY-SOURCE01`：v1 把整批编译错误压成一条根路径 `$`，
    原字段位置丢了。这里保留定义 ID、字段路径与节点路径。
    """
    source = getattr(one, "source", None)
    if source is None:
        return "$"
    definition_id = getattr(source, "definitionId", None)
    field_path = getattr(source, "fieldPath", None)
    node_path = getattr(source, "nodePath", None)
    parts: list[str] = []
    if isinstance(definition_id, str) and definition_id:
        parts.append(str(definition_id))
    if isinstance(field_path, str) and field_path:
        parts.append(field_path)
    if isinstance(node_path, str) and node_path:
        parts.append(node_path)
    if not parts:
        return "$"
    return "$." + ".".join(parts)



def _index_by(items: Any, key: str, where: str) -> tuple[dict[str, Any], list]:
    index: dict[str, Any] = {}
    problems: list[md.Diagnostic] = []
    for position, one in enumerate(items or []):
        if not isinstance(one, Mapping):
            problems.append(_diag(f"{where}[{position}]", "必须是对象"))
            continue
        identifier = one.get(key)
        if not isinstance(identifier, str) or not identifier:
            problems.append(_diag(f"{where}[{position}].{key}", f"{key} 必须是非空字符串"))
            continue
        if identifier in index:
            problems.append(_diag(f"{where}[{position}].{key}",
                                  f"{key} 重复：{identifier}"))
            continue
        index[identifier] = one
    return index, problems


def _resolve_all_slots(project: Mapping[str, Any]
                       ) -> tuple[dict | None, list[md.Diagnostic]]:
    """对**每个**保留槽跑 `resolve_dependencies`，返回解析后的工程。

    按槽顺序逐个解析：每次解析拿到的 `project` 作为下一次的输入，这样第二个槽
    解析时已经能看到第一个槽补齐的定义（与 `assemble_project` 的合并口径一致）。
    失败时按**来源路径**给诊断，并保留原工程不返回。
    """
    problems: list[md.Diagnostic] = []
    current = md._deep_copy(dict(project))
    imports = current.get("materialImports") or []
    for index, snapshot in enumerate(imports):
        if not isinstance(snapshot, Mapping):
            continue
        import_id = snapshot.get("importId")
        if not isinstance(import_id, str) or not import_id:
            problems.append(_diag(
                f"$.materialImports[{index}].importId",
                "槽缺少 importId，无法解析依赖"))
            continue
        # C465: dependencies 数组是**快照声明**，非空并不表示"未解析"。
        # 是否能解析一律交给 resolve_dependencies 判（它已查明 route 等依赖的来源）；
        # 解析成功就继续合并，失败才按原始依赖项路径返回诊断。
        result = resolve_dependencies(current, import_id)
        if not result.ok or result.project is None:
            for one in result.diagnostics:
                problems.append(_diag(
                    one.path, f"槽 {import_id} 的依赖解析失败：{one.message}"))
            continue
        current = result.project
    if problems:
        return None, problems
    return current, []


def _validate_document_by_version(document: Mapping[str, Any],
                                  version: Any) -> list:
    """按**实际** `document.schemaVersion` 走正式文档校验（C465 完整模式）。

    不把合法可读的其它版本（例如 0.1.0 新建工程）强制升级或拒之门外；
    版本本身仍要是个非空字符串，否则按缺字段处理。
    """
    if not isinstance(version, str) or not version.strip():
        return [_diag("$.document.schemaVersion", "schemaVersion 必须是非空字符串")]
    return rd.validate_document(document)


def _document_path(path: str) -> str:
    if path == "$.document" or path.startswith("$.document."):
        return path
    return "$.document" + path.removeprefix("$")


def assemble_project(project: Mapping[str, Any], *,
                    include_dependencies: bool = False
                    ) -> AssemblyResult:      # noqa: C901
    """把物料快照装配成一份可编译的 `document` 候选。

    `include_dependencies`（M032-EXPORT-C444 第 1 点）：

    - `False`（**默认**）：保持 M008 已签的 0.2.9 初态样例入口及其非空依赖
      原行为——含未解析依赖的槽**拒绝装配**；
    - `True`（完整导出用）：先对每个保留槽调 `resolve_dependencies` 解析四类
      依赖，取解析后的槽再走同一套等值合并与正式文档校验；解析失败就按
      **来源路径**给诊断，不导出半个包。
    """
    if not isinstance(project, Mapping):
        return AssemblyResult(False, None, {}, [_diag("$", "规则工程必须是对象")])
    problems = rd.validate_rules_project(project)
    if problems:
        if include_dependencies:
            document = project.get("document")
            if isinstance(document, Mapping):
                # 规则文档正式校验的路径可能以 document 为根，补回工程路径。
                problems = [
                    _diag(_document_path(one.path), one.message)
                    if one.path.startswith("$.") and
                    one.path[2:].split(".", 1)[0].split("[", 1)[0] in document
                    and not one.path.startswith(("$.document", "$.materialImports"))
                    else one for one in problems
                ]
            return AssemblyResult(False, diagnostics=problems)
        return AssemblyResult(False, None, {}, [
            _diag("$", "当前规则工程不合法：" + str(problems[0]))])

    document = project.get("document")
    if not isinstance(document, Mapping):
        return AssemblyResult(False, None, {}, [_diag("$.document", "document 必须是对象")])
    version = document.get("schemaVersion")
    # C465：完整模式（完整导出用）不把工程**强制升级或限制**到 0.2.9，
    # 而是按**实际** `document.schemaVersion` 走正式校验；默认样例模式维持原约定。
    if not include_dependencies:
        if version != ASSEMBLY_VERSION:
            return AssemblyResult(False, None, {}, [_diag(
                "$.document.schemaVersion",
                f"本次初态检查仅支持 {ASSEMBLY_VERSION}，请选择装配样例；未改版本"
                f"（当前 {version!r}）")])
    else:
        document_problems = _validate_document_by_version(document, version)
        if document_problems:
            return AssemblyResult(False, diagnostics=[
                _diag(_document_path(one.path), one.message) for one in document_problems])

    # 深拷贝：装配只在副本上做，入参与盘上文件都不动
    assembled = md._deep_copy(dict(document))

    definitions, problems = _index_by(assembled.get("definitions"),
                                      "id", "$.document.definitions")
    if problems:
        return AssemblyResult(False, None, {}, problems)
    assembled["definitions"] = list(assembled.get("definitions") or [])

    assets, problems = _index_by(assembled.get("assets"), "assetId",
                                 "$.document.assets")
    if problems:
        return AssemblyResult(False, None, {}, problems)
    # **游戏 document 不允许顶层 `files`**：0.2.9 契约禁止这个键。
    # v1 曾把快照 files 塞进游戏文档，导致合法带图工程直接失败（C364 实证）。
    # 素材字节只走 `asset_contents` 输出，绝不进游戏 document。
    if assembled.get("files"):
        return AssemblyResult(False, None, {}, [_diag(
            "$.document.files",
            "游戏 document 不允许顶层 files；素材字节属于装配输出，不进游戏文档")])

    imports = project.get("materialImports") or []
    if not imports and not include_dependencies:
        # 默认样例模式：没有快照就没有可装配的东西，维持原约定。
        return AssemblyResult(False, None, {}, [_diag(
            "$.materialImports", "没有物料快照可装配：请先导入或选择装配样例")])
    # C465：完整模式下**新建的空槽工程**也要能完整校验、导出并重新读取——
    # 没有槽时装配结果就是 document 本身（不追加任何定义/素材）。

    # 完整模式：先把各槽的未解析依赖解析掉（只改**副本**，不动入参）
    working = project
    if include_dependencies:
        resolved_project, dependency_problems = _resolve_all_slots(project)
        if dependency_problems:
            return AssemblyResult(False, None, {}, dependency_problems)
        if resolved_project is not None:
            working = resolved_project
            imports = working.get("materialImports") or []
            # C465：解析成功后 `dependencies` 数组**依旧保留原声明**，
            # 所以"数组非空"不能当作"未解析"再拒一次——是否解析过已由
            # `_resolve_all_slots` 的返回值判定。

    conflicts: list[md.Diagnostic] = []
    for index, snapshot in enumerate(imports):
        where = f"$.materialImports[{index}]"
        # C465：完整模式下 `dependencies` 是快照**声明**，非空不代表未解析（已由
        # `_resolve_all_slots` 判过），不再据此拒绝；**默认样例模式维持原约定**。
        if not include_dependencies:
            dependencies = snapshot.get("dependencies") or {}
            pending = [key for key, values in dependencies.items()
                       if isinstance(values, (list, tuple)) and values]
            if pending:
                conflicts.append(_diag(
                    f"{where}.dependencies",
                    "快照含尚未解析的依赖（" + "、".join(pending)
                    + "），本片不能装配"))
                continue

        # materials → definitions：按**精确 id** 追加
        for position, material in enumerate(snapshot.get("materials") or []):
            if not isinstance(material, Mapping):
                conflicts.append(_diag(f"{where}.materials[{position}]", "必须是对象"))
                continue
            identifier = material.get("id")
            if not isinstance(identifier, str) or not identifier:
                conflicts.append(
                    _diag(f"{where}.materials[{position}].id", "id 必须是非空字符串"))
                continue
            incoming = {"kind": "material", "id": identifier,
                        "body": md._deep_copy(material.get("body") or {})}
            existing = definitions.get(identifier)
            if existing is None:
                assembled["definitions"].append(incoming)
                definitions[identifier] = incoming
                continue
            # 同 id：整条深值相同可共用，否则拒（**不覆盖、不做字符串替换**）
            if (json.dumps(existing, sort_keys=True, ensure_ascii=False)
                    == json.dumps(incoming, sort_keys=True, ensure_ascii=False)):
                continue
            conflicts.append(_diag(
                f"{where}.materials[{position}]",
                f"定义 {identifier} 与 document 中同 id 定义内容不同（"
                f"来自快照槽 {snapshot.get('importId')}）：不改写原定义"))

    # ── 素材：**先把所有来源收集齐，再判断每个声明有没有字节** ────────────
    # C364 `QA-N2B-ASSEMBLY-ASSET01`：v1 只从游戏文档取字节，于是在读快照之前
    # 就判定"缺字节"；又把 files 塞进游戏文档触发 0.2.9 顶层禁键。
    # 现在：字节按精确路径收集（含文档与各槽），声明按完整 assetId 收集，
    # 配对要求 packagePath + mediaType + 摘要都一致。
    sources: list[tuple[str, Mapping]] = [("$.document", assembled)]
    for index, snapshot in enumerate(imports):
        sources.append((f"$.materialImports[{index}]", snapshot))

    file_bytes: dict[str, list[tuple[str, dict, bytes]]] = {}
    # 包内路径 → 第一条来源（位置、媒体类型、实算摘要）。同路径后来的文件必须与之
    # 同媒体类型、同摘要才可共用；否则在后出现的那条上报冲突（v3：C365 ASSET01）。
    first_source: dict[str, tuple[str, Any, str]] = {}
    for label, container in sources:
        for position, entry in enumerate(container.get("files") or []):
            where = f"{label}.files[{position}]"
            if not isinstance(entry, Mapping):
                conflicts.append(_diag(where, "必须是对象"))
                continue
            path = entry.get("packagePath")
            if not isinstance(path, str) or not path:
                conflicts.append(_diag(f"{where}.packagePath",
                                       "packagePath 必须是非空字符串"))
                continue
            raw = _decode_file_bytes(entry)
            if raw is None:
                conflicts.append(_diag(f"{where}.dataBase64",
                                       f"文件内容不是合法 base64（来源 {label}，"
                                       f"路径 {path}）"))
                continue
            declared = entry.get("contentDigest")
            actual = _digest_of(raw)
            if isinstance(declared, str) and declared and actual != declared:
                conflicts.append(_diag(
                    f"{where}.contentDigest",
                    f"文件字节与声明摘要不符（声明 {declared}，实算 {actual}；"
                    f"来源 {label}，路径 {path}）"))
                continue
            media = entry.get("mediaType")
            if isinstance(media, str) and media:
                decoded, detail = md.qt_decode(raw, media)
                if not decoded:
                    conflicts.append(_diag(
                        where, f"文件字节无法按 {media} 解码：{detail}"
                               f"（来源 {label}，路径 {path}）"))
                    continue
            seen = first_source.get(path)
            if seen is None:
                first_source[path] = (where, media, actual)
            else:
                first_where, first_media, first_digest = seen
                if media != first_media or actual != first_digest:
                    conflicts.append(_diag(
                        f"{where}.packagePath",
                        f"包内路径 {path} 被两份不同文件占用：首个来源 {first_where}"
                        f"（媒体类型 {first_media}，实算摘要 {first_digest}），"
                        f"这里 {where}（媒体类型 {media}，实算摘要 {actual}）。"
                        "请为其中一张图片换一个包内路径，再重新导入或更新物料快照"))
                    continue
            file_bytes.setdefault(path, []).append((where, dict(entry), raw))

    declared_assets: dict[str, list[tuple[str, dict]]] = {}
    for label, container in sources:
        for position, record in enumerate(container.get("assets") or []):
            where = f"{label}.assets[{position}]"
            if not isinstance(record, Mapping):
                conflicts.append(_diag(where, "必须是对象"))
                continue
            asset_id = record.get("assetId")
            if not isinstance(asset_id, str) or not asset_id:
                conflicts.append(_diag(f"{where}.assetId",
                                       "assetId 必须是非空字符串"))
                continue
            declared_assets.setdefault(asset_id, []).append((where, dict(record)))

    if conflicts:
        return AssemblyResult(False, None, {}, conflicts)

    asset_contents: dict[str, bytes] = {}
    canonical: dict[str, dict] = {}
    for asset_id in sorted(declared_assets):
        records = declared_assets[asset_id]
        first_where, first = records[0]
        signature = _asset_signature(first)
        for where, other in records[1:]:
            if _asset_signature(other) != signature:
                conflicts.append(_diag(
                    f"{where}.assetId",
                    f"素材 {asset_id} 的声明与其他来源冲突：{first_where} 是 "
                    f"{signature}，这里是 {_asset_signature(other)}"))
        path = first.get("packagePath")
        candidates = file_bytes.get(str(path)) if isinstance(path, str) else None
        if not candidates:
            conflicts.append(_diag(
                f"{first_where}.packagePath",
                f"素材 {asset_id} 声明的路径 {path!r} 没有任何来源提供字节"
                f"（声明来自 {first_where}）"))
            continue
        matched = None
        for _where, entry, raw in candidates:
            if _file_matches_declaration(entry, first):
                matched = raw
                break
        if matched is None:
            conflicts.append(_diag(
                f"{first_where}.contentDigest",
                f"素材 {asset_id} 的字节与声明不匹配（路径 {path}；可用来源 "
                + "、".join(one[0] for one in candidates) + "）"))
            continue
        asset_contents[asset_id] = matched
        canonical[asset_id] = first

    if conflicts:
        return AssemblyResult(False, None, {}, conflicts)

    # 游戏 document 只保留**声明**（0.2.9 允许 assets，不允许 files）
    if canonical:
        assembled["assets"] = [md._deep_copy(canonical[asset_id])
                               for asset_id in sorted(canonical)]
    elif "assets" in assembled and not assembled["assets"]:
        assembled["assets"] = []

        # 装配结果必须过正式 document 校验，否则**不留半成品**
    problems = rd.validate_document(assembled)
    if problems:
        if include_dependencies:
            return AssemblyResult(False, diagnostics=[
                _diag(_document_path(one.path), one.message) for one in problems])
        return AssemblyResult(False, None, {}, [
            _diag("$.document", "装配后的 document 未通过校验：" + str(problems[0]))])

    # 作者元数据不得注入游戏 document
    for forbidden in ("materialImports", "format", "formatVersion"):
        if forbidden in assembled:
            return AssemblyResult(False, None, {}, [_diag(
                f"$.document.{forbidden}", "作者元数据不得注入游戏 document")])

    return AssemblyResult(True, assembled, asset_contents, [])


def catalog_for_version(version: object) -> tuple[dict[str, Any], str]:
    """读取实际方法目录，返回目录内容和发布路径的版本。

    0.1.x 的目录自身保留原发布的 schemaVersion 字段。0.2.0–0.2.6
    共用网页编译默认的 0.1.9 方法目录；作者包版本仍按原值校验。
    """
    from . import debug_adapter  # 直接从作者包导入时，初始化内核与工具的模块路径
    from rules_v1.model import loader

    if not isinstance(version, str) or version not in rd.SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(f"不支持的规则包 schemaVersion {version!r}")
    directory = loader.schema_dir_for_version(version)
    exact_catalog = rd.RULES_V1_SCHEMA_ROOT / version / "method-catalog.json"
    expected = version
    if version in _SHARED_METHOD_VERSIONS and not exact_catalog.is_file():
        expected = "0.1.9"
    if directory.name != expected:
        raise ValueError(f"规则包 {version} 的方法目录应来自 {expected}，"
                         f"实际路由到 {directory.name}")
    if loader.load_version(directory).get("schemaVersion") != directory.name:
        raise ValueError(f"方法目录 {directory.name} 的 version.json 与路径不一致")
    catalog = loader.load_method_catalog(directory)
    if directory.name in _STRING_DELEGATION_VERSIONS:
        # 冻结旧目录的委托是目标 ID；I1 使用对象形状。
        for method in catalog["methods"]:
            if "delegatedCalls" in method:
                method["delegatedCalls"] = [
                    {"methodId": target} if isinstance(target, str) else target
                    for target in method["delegatedCalls"]
                ]
    return catalog, directory.name


def _compile_error(code: str, path: str, message: str) -> dict[str, Any]:
    return {
        "severity": "error", "code": code, "message": message,
        "fieldPath": path, "source": {"fieldPath": path},
    }


def _expression_graphs(document: Mapping[str, Any]):
    for collection in ("queries", "patterns", "events"):
        for index, entry in enumerate(document.get(collection) or []):
            if not isinstance(entry, Mapping):
                continue
            path = f"$.document.{collection}[{index}]"
            if collection == "events":
                condition = entry.get("condition")
                graph = condition.get("graph") if isinstance(condition, Mapping) else None
                path += ".condition.graph"
            else:
                graph = entry.get("expression")
                path += ".expression"
            if isinstance(graph, Mapping) and isinstance(graph.get("nodes"), list):
                yield entry.get("id"), path, graph["nodes"]


def _tool_diagnostics(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """补充 I1 表达式失败的工具路径和作者坐标，供窗口跳转。"""
    from rules_v1.compiler.compile import _tools_for

    version = document["schemaVersion"]
    tools = _tools_for(version, document.get("initialSetup"))
    problems = []
    for definition_id, path, nodes in _expression_graphs(document):
        for index, node in enumerate(nodes):
            if not isinstance(node, Mapping) or node.get("kind") != "tool":
                continue
            tool = node.get("tool")
            if not isinstance(tool, str):
                continue
            entry = tools.get(tool)
            if entry is None:
                message = f"规则包 {version} 的编译工具目录没有 {tool!r}"
            elif entry["status"] != "implemented":
                message = f"规则包 {version} 声明了工具 {tool!r}，运行端尚未接入"
            else:
                continue
            problem = _compile_error("NATIVE-COMPILE-TOOL", f"{path}.nodes[{index}].tool",
                                     message)
            problem["source"].update(definitionId=definition_id, nodePath=node.get("id"))
            span = node.get("source")
            if isinstance(span, Mapping) and span:
                problem["span"] = dict(span)
            problems.append(problem)
    return problems


def compile_project(project: Mapping[str, Any],
                    profile: Mapping[str, Any] | None = None) -> CompiledProjectResult:
    """完整装配并调用真实 I1 编译；工程摘要覆盖快照与素材内容。"""
    from .debug_adapter import diagnostics_of
    from .game_export import project_digest
    from compile_run_driver import build_package, describe_compiled
    from rules_v1.compiler import compile_package

    digest = project_digest(project) if isinstance(project, Mapping) else ""
    assembly = assemble_project(project, include_dependencies=True)
    if not assembly.ok or assembly.document is None:
        return CompiledProjectResult(
            False, project_digest=digest, diagnostics=[
                _compile_error("NATIVE-COMPILE-ASSEMBLY", one.path, one.message)
                for one in assembly.diagnostics])

    document = assembly.document
    try:
        catalog, version = catalog_for_version(document["schemaVersion"])
    except (OSError, ValueError) as error:
        return CompiledProjectResult(
            False, project_digest=digest, diagnostics=[
                _compile_error("NATIVE-COMPILE-CATALOG", "$.document.schemaVersion", str(error))])

    result = CompiledProjectResult(False, project_digest=digest, catalog_version=version)
    try:
        package = build_package(document)
        compiled, problems = compile_package(
            package, catalog, profile if profile is not None else {})
    except (TypeError, ValueError, KeyError, OSError) as error:
        result.diagnostics = [_compile_error(
            "NATIVE-COMPILE-ERROR", "$.document",
            f"编译失败（{type(error).__name__}）：{error}")]
        return result
    if not package.flows:
        result.diagnostics.append(_compile_error(
            "NATIVE-COMPILE-FLOW-ENTRY", "$.document.flows",
            "缺少开局流程，请先添加带入口状态的流程。"))
    if problems or compiled is None or result.diagnostics:
        if problems:
            result.diagnostics.extend(_tool_diagnostics(document))
            result.diagnostics.extend(diagnostics_of(problems))
        if not result.diagnostics:
            result.diagnostics = [_compile_error(
                "NATIVE-COMPILE-ERROR", "$.document", "编译器未返回产物")]
        return result
    return CompiledProjectResult(
        True, document, catalog, describe_compiled(compiled),
        project_digest=digest, catalog_version=version)


def _load_catalog() -> Mapping[str, Any]:
    from rules_v1.model import loader as rules_loader
    return rules_loader.load_method_catalog(SCHEMA_DIR)


def _read_value(value: Any) -> Any:
    """把初态里的值转成**只读可显示**形状。

    - `null` **显式保留**（不能丢成"没有这个值"）；
    - dict/list 递归；
    - `LocationRef`/`ObjectRef` 这类类型化值按**其真实字段**只读展开，
      **不**用 `str()` 假装原 JSON（那会丢掉 mapId/locationId 结构）。
    """
    if value is None:
        return None
    if isinstance(value, Mapping):
        return {str(key): _read_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_read_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)):
        return value
    # dataclass / 具名类型：按其真实字段展开
    data = getattr(value, "__dict__", None)
    if isinstance(data, dict) and data:
        return {key: _read_value(item) for key, item in data.items()
                if not key.startswith("_")}
    fields_of = getattr(value, "__dataclass_fields__", None)
    if isinstance(fields_of, dict):
        return {key: _read_value(getattr(value, key, None)) for key in fields_of}
    slots = getattr(value, "__slots__", None)
    if isinstance(slots, (list, tuple)):
        return {key: _read_value(getattr(value, key, None)) for key in slots}
    return str(value)


def inspect_initial_state(project: Mapping[str, Any]) -> AssemblyCheckResult:   # noqa: C901
    """真实装配 → 编译 → 初始化，并读初态。"""
    assembly = assemble_project(project)
    if not assembly.ok or assembly.document is None:
        return AssemblyCheckResult(False, "assemble", list(assembly.diagnostics), None, {})

    # ── 编译 ──────────────────────────────────────────────────────────
    try:
        from tools.compile_run_driver import build_package
        from rules_v1 import compiler
    except ImportError as error:
        return AssemblyCheckResult(
            False, "compile",
            [_diag("$", f"编译依赖不可用：{error}")], assembly.document, {})
    try:
        author_package = build_package(assembly.document)
    except Exception as error:                      # noqa: BLE001
        return AssemblyCheckResult(
            False, "compile",
            [_diag("$", f"build_package 失败（{type(error).__name__}: {error}）")],
            assembly.document, {})
    try:
        compiled, problems = compiler.compile_package(
            author_package, _load_catalog(), {}, "0.1.2")
    except Exception as error:                      # noqa: BLE001
        return AssemblyCheckResult(
            False, "compile",
            [_diag("$", f"compile_package 抛错（{type(error).__name__}: {error}）")],
            assembly.document, {})
    if compiled is None:
        # 按**原顺序**逐条转换真实诊断，保留 code/message 与来源位置
        # （C364 `QA-N2B-ASSEMBLY-SOURCE01`：v1 压成一条根路径，原字段位置丢了）。
        converted: list[md.Diagnostic] = []
        for one in problems or []:
            code = str(getattr(one, "code", "") or "")
            message = str(getattr(one, "message", "") or one)
            text = f"{code} {message}".strip() if code else message
            converted.append(md.Diagnostic(_source_path(one), text))
        if not converted:
            converted = [_diag("$", "编译未产出结果")]
        return AssemblyCheckResult(
            False, "compile", converted, assembly.document, {})

    # ── 初始化（**必须传两个索引**）────────────────────────────────────
    try:
        from rules_v1.runtime.init import card_field, initialize_match
        # BusinessFailure 实际住在 rules_v1.domain.errors（不是 runtime.errors）
        from rules_v1.domain.errors import BusinessFailure
    except ImportError as error:
        return AssemblyCheckResult(
            False, "setup",
            [_diag("$", f"初始化依赖不可用：{error}")], assembly.document, {})
    try:
        initialized = initialize_match(
            author_package, match_id="native-preview",
            card_index=compiled.cardIndex, material_index=compiled.materialIndex)
    except BusinessFailure as error:
        return AssemblyCheckResult(
            False, "setup",
            [_diag("$", f"{getattr(error, 'code', 'BUSINESS')} "
                        f"{getattr(error, 'message', error)}")],
            assembly.document, {})
    except Exception as error:                      # noqa: BLE001
        return AssemblyCheckResult(
            False, "setup",
            [_diag("$", f"initialize_match 抛错（{type(error).__name__}: {error}）")],
            assembly.document, {})
    state = initialized.state

    # ── 从**真实 state** 读摘要 ───────────────────────────────────────
    # card_field 的 definitions 期望 **definitionId -> 字段声明 dict**
    # （即 body.cardAttributes），不是 Definition 对象；传错会报
    # "定义里没有声明字段"（实测踩过）。
    definitions: dict[str, Any] = {}
    for one in getattr(author_package, "definitions", []):
        identifier = str(getattr(one, "id", ""))
        body = getattr(one, "body", None)
        attributes = None
        if isinstance(body, Mapping):
            attributes = body.get("cardAttributes")
        elif body is not None:
            attributes = getattr(body, "cardAttributes", None)
        if identifier and isinstance(attributes, Mapping):
            definitions[identifier] = attributes
    cards: list[dict[str, Any]] = []
    card_values = getattr(state, "cardValues", {}) or {}
    for card_id in sorted(card_values):
        values = card_values[card_id] or {}
        fields: dict[str, Any] = {}
        for name in sorted(values):
            try:
                fields[name] = _read_value(card_field(
                    state, card_id, name, definitions, compiled.cardIndex))
            except Exception:                       # noqa: BLE001
                # 读不出来就如实标出，不静默当成 None
                fields[name] = "<读取失败>"
        cards.append({"id": card_id, "fields": fields})
    regions = {}
    for name, region in (getattr(state, "regions", {}) or {}).items():
        members = getattr(region, "members", None)
        # C396 `QA-M019-INITVIEW01`：保留**实际区域成员次序**。v1 用 `sorted()`，
        # 把作者看到的顺序变成字典序（discard 里的 pawnA、right、left 会被排成
        # left、pawnA、right），与真实初态对不上。
        regions[name] = list(members) if members is not None else None
    # 朝向从**实际状态**补：真实 placements 里记的才算数
    facings: dict[str, Any] = {}
    for member, placement in (getattr(state, "placements", {}) or {}).items():
        facing = getattr(placement, "facing", None)
        facings[member] = (facing if isinstance(facing, str)
                           else getattr(facing, "value", None))
    return AssemblyCheckResult(True, "done", [], assembly.document, {
        "matchId": getattr(state, "match_id", None),
        "semanticVersion": getattr(state, "semantic_version", None),
        "cards": cards,
        "regions": regions,
        "placements": sorted((getattr(state, "placements", {}) or {}).keys()),
        "facings": facings,
        "note": "仅本次初态检查，未运行回合/未导出完整游戏包",
    })


# ── M009：显式换包前的开局消费者预检 ─────────────────────────────────
def _slot_of(project: Mapping[str, Any], import_id: str) -> dict | None:
    for one in project.get("materialImports") or []:
        if isinstance(one, Mapping) and one.get("importId") == import_id:
            return dict(one)
    return None


def _material_definitions(document: Mapping[str, Any],
                          slot: Mapping[str, Any] | None) -> dict[str, dict]:
    """该槽能提供的 material 定义：**文档里 + 槽里**按精确 id 合并。

    同一 id 两处都在时，槽里的声明优先（它才是这次换包实际供给的那份）。
    """
    found: dict[str, dict] = {}
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and one.get("kind") == "material":
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                found[identifier] = dict(one)
    for one in (slot or {}).get("materials") or []:
        if isinstance(one, Mapping):
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                found[identifier] = {"kind": "material", "id": identifier,
                                     "body": dict(one.get("body") or {})}
    return found


def _attributes(definition: Mapping[str, Any] | None) -> dict:
    if not isinstance(definition, Mapping):
        return {}
    body = definition.get("body")
    if not isinstance(body, Mapping):
        return {}
    attributes = body.get("cardAttributes")
    return dict(attributes) if isinstance(attributes, Mapping) else {}


def _instance_list(document: Mapping[str, Any], key: str) -> list[dict]:
    setup = document.get("initialSetup")
    if not isinstance(setup, Mapping):
        return []
    raw = setup.get(key)
    return [dict(one) for one in raw or [] if isinstance(one, Mapping)]


def _type_signature(declaration: Any) -> tuple:
    """字段声明里**影响值形状**的那部分（类型 / 引用种类 / 集合项形状）。

    C370 `QA-M009-VALUE01`：v1 把 `nullable` 也算进签名，于是「收紧可空性」一律
    报不兼容、连合法继承也拒。可空性要按**实际值**逐例判断，见 `_value_problems`。
    """
    if not isinstance(declaration, Mapping):
        return ()
    return (declaration.get("type"), declaration.get("refKind"),
            declaration.get("itemType"))


def _consumed_at_setup(declaration: Any) -> bool:
    """这个字段会不会在建局时被**实际读取**（决定删字段要不要拦）。

    C370 `QA-M009-CONSUMER01`：v1 把旧声明的每个字段都当成被消费，于是删除
    根本没人读的 `derived` 字段也误报。按编译/初始化真实口径：
    - `source == "derived"`：**不建值**，读时现算 → 建局不消费；
    - `source == "fixed"`：不进 `initialValues`，但建局会从定义 `default` 补标量值
      （容器型默认被跳过）→ 只有标量默认才算消费；
    - 其余（`instance`）：有 `default` 才进 `initialValues`。
    """
    if not isinstance(declaration, Mapping):
        return False
    source = str(declaration.get("source") or "instance")
    if source == "derived":
        return False
    if "default" not in declaration:
        return False
    if source == "fixed":
        return not isinstance(declaration.get("default"), (Mapping, list, tuple))
    return True


def _material_index_for(project: Mapping[str, Any],
                        suppliers: Mapping[str, list[tuple[str, dict]]]) -> dict:
    """按编译产物 `materialIndex` 的形状给出引用目标索引（供 `ValueRules` 用）。

    只取本预检需要的那部分：`definitions[id] = {kind, map.locations}` 与
    `instances[id] = definitionId`。来源与装配一致（原文 + 各槽的精确 ID 解析）。
    """
    definitions: dict[str, dict] = {}
    for identifier, group in suppliers.items():
        body = group[0][1].get("body")
        entry: dict = {}
        if isinstance(body, Mapping):
            material_kind = body.get("materialKind")
            if isinstance(material_kind, str):
                entry["kind"] = material_kind
            block = body.get("map")
            if isinstance(block, Mapping) and isinstance(block.get("locations"), list):
                entry["map"] = {"locations": [_one for _one in block["locations"]]}
        definitions[identifier] = entry
    instances: dict[str, str] = {}
    setup = project.get("document")
    setup_materials = (setup.get("initialSetup") if isinstance(setup, Mapping) else None)
    if isinstance(setup_materials, Mapping):
        for one in setup_materials.get("materials") or []:
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("id")
            template = one.get("definitionId")
            if isinstance(identifier, str) and isinstance(template, str):
                instances[identifier] = template
    return {"definitions": definitions, "instances": instances}


def _value_problems(value: Any, declaration: Mapping[str, Any],
                    material_index: Mapping[str, Any],
                    *, override: bool = True) -> list[str]:
    """一个开局值是否仍满足**新声明**（复用 0.2.9 的值语义）。

    C370 `QA-M009-VALUE01`：v1 用写死的整数下限 0 和三个局部类型分支，既误拒合法
    负整数，又漏掉整数上下限、枚举域、集合上下界、引用目标不存在。这里改走
    编译器的 `card_values.ValueRules`，并补上它不覆盖的集合数量上下界。

    `override=False` 表示校验的是**声明自己的默认值**（继承方拿到的值）：此时
    `fixed`/`derived` 的"不接受开局覆盖"规则不适用，只有 `derived` 的默认值本身
    不合法（编译期就禁）。
    """
    from rules_v1.compiler.card_values import ValueRules

    source = str(declaration.get("source") or "instance")
    if override and source in ("fixed", "derived"):
        # 编译期明确拒绝开局覆盖 fixed/derived 字段
        return [f"新声明的 source 是 {source}，不接受开局覆盖值"]
    nullable = declaration.get("nullable") is True
    if value is None:
        return [] if nullable else ["新声明不可空，但这里是显式 null"]
    rules = ValueRules(material_index=material_index)
    kind = declaration.get("type")
    if kind == "bounded_set":
        if not isinstance(value, (list, tuple)):
            return [f"必须是集合（数组），收到 {value!r}"]
        found: list[str] = []
        max_count = declaration.get("maxCount")
        min_count = declaration.get("minCount")
        if isinstance(min_count, int) and not isinstance(min_count, bool) \
                and len(value) < min_count:
            found.append(f"只有 {len(value)} 项，少于新声明的 minCount {min_count}")
        if isinstance(max_count, int) and not isinstance(max_count, bool) \
                and len(value) > max_count:
            found.append(f"有 {len(value)} 项，超过新声明的 maxCount {max_count}")
        if rules.has_duplicate(list(value)):
            found.append("集合里有重复成员")
        for one in value:
            problem = rules.member_problem(declaration, one, null_allowed=nullable)
            if problem:
                found.append(f"成员 {one!r}：{problem}")
        return found
    problem = rules.field_problem(declaration, value, null_allowed=nullable)
    return [problem] if problem else []


def check_snapshot_update(project_before: Mapping[str, Any], import_id: str,
                          candidate_project: Mapping[str, Any]) -> list[md.Diagnostic]:
    """显式换包**写盘前**的开局消费者预检。返回诊断列表（空 = 可继续）。

    只看**这一次换包实际改动的那个槽**造成的差异；不把整局编译错误、其他版本
    或全工程依赖引进来。三处口径见 C370 返修单：
    - 供给者：按**全来源**精确 ID 解析（与 `assemble_project` 同口径），
      仍有等值供应即可，同 ID 多份不同内容才算冲突；
    - 消费者：显式覆盖按**键存在性**，继承按建局**实际读取**的字段；
    - 值：按 0.2.9 的来源/类型/引用目标/枚举/整数区间/集合上下界判定。
    """
    diagnostics: list[md.Diagnostic] = []
    if not isinstance(project_before, Mapping) or \
            not isinstance(candidate_project, Mapping):
        return [_diag("$", "预检需要更新前后的两个工程")]

    before_slot = _slot_of(project_before, import_id)
    after_slot = _slot_of(candidate_project, import_id)
    if before_slot is None or after_slot is None:
        # 槽本身增删不属本片；交给 update_material_snapshot 的既有拒绝
        return []

    before_doc = project_before.get("document") or {}
    cards_before = _instance_list(before_doc, "cards")

    before_suppliers = _definition_suppliers(project_before)
    after_suppliers = _definition_suppliers(candidate_project)
    after_index = _material_index_for(candidate_project, after_suppliers)

    for identifier in _changed_material_ids(before_slot, after_slot):
        consumers = [(position, one) for position, one in enumerate(cards_before)
                     if one.get("definitionId") == identifier]
        if not consumers:
            continue                      # 没有开局消费者 → 不锁这个定义
        new_group = _distinct(after_suppliers.get(identifier, []))
        old_group = _distinct(before_suppliers.get(identifier, []))

        # ① 供给者：没有等价供应 / 同一 ID 多份不同内容
        if not new_group:
            for position, card in consumers:
                diagnostics.append(_diag(
                    f"$.document.initialSetup.cards[{position}].definitionId",
                    f"卡牌实例 {card.get('id')} 使用的定义 {identifier} 在本次换包后"
                    f"没有任何来源提供（含等值供应）"))
            continue
        if len(new_group) > 1:
            labels = "、".join(label for label, _one in new_group)
            for position, card in consumers:
                diagnostics.append(_diag(
                    f"$.document.initialSetup.cards[{position}].definitionId",
                    f"定义 {identifier} 在本次换包后由 {labels} 给出**不同内容**；"
                    f"卡牌实例 {card.get('id')} 无法确定用哪一份"))
            continue
        if len(old_group) != 1:
            continue                      # 原先就有冲突，不是本次引入
        old_definition = old_group[0][1]
        new_definition = new_group[0][1]
        diagnostics.extend(_field_diagnostics(
            identifier, old_definition, new_definition, consumers, after_index))
    return diagnostics


def _field_diagnostics(identifier: str, old_definition: Mapping[str, Any],
                       new_definition: Mapping[str, Any], consumers, material_index) -> list[md.Diagnostic]:
    """逐字段比较：只对**该实例实际消费**的字段报问题。"""
    found: list[md.Diagnostic] = []
    old_attributes = _attributes(old_definition)
    new_attributes = _attributes(new_definition)
    for field in sorted(old_attributes):
        declaration = old_attributes[field]
        explicit = []
        inherited = []
        for position, card in consumers:
            values = card.get("values")
            if isinstance(values, Mapping) and field in values:
                explicit.append((position, str(card.get("id")), values.get(field)))
            elif _consumed_at_setup(declaration):
                inherited.append((position, str(card.get("id"))))
        if not explicit and not inherited:
            continue                      # 建局不读这个字段 → 删改都不拦
        if field not in new_attributes:
            for position, card_id, _value in explicit:
                found.append(_diag(
                    f"$.document.initialSetup.cards[{position}].values.{field}",
                    f"卡牌实例 {card_id} 显式覆盖的字段 {identifier}.{field} "
                    f"在本次换包后被移除"))
            for position, card_id in inherited:
                found.append(_diag(
                    f"$.document.initialSetup.cards[{position}].definitionId",
                    f"卡牌实例 {card_id} 建局时继承的字段 {identifier}.{field} "
                    f"在本次换包后被移除"))
            continue
        new_declaration = new_attributes[field]
        if _type_signature(declaration) != _type_signature(new_declaration):
            for position, card_id, _value in explicit:
                found.append(_diag(
                    f"$.document.initialSetup.cards[{position}].values.{field}",
                    f"卡牌实例 {card_id} 使用的字段 {identifier}.{field} "
                    f"类型/引用种类/集合项形状发生不兼容变化"))
            for position, card_id in inherited:
                found.append(_diag(
                    f"$.document.initialSetup.cards[{position}].definitionId",
                    f"卡牌实例 {card_id} 继承的字段 {identifier}.{field} "
                    f"类型/引用种类/集合项形状发生不兼容变化"))
            continue
        for position, card_id, value in explicit:
            for problem in _value_problems(value, new_declaration, material_index):
                found.append(_diag(
                    f"$.document.initialSetup.cards[{position}].values.{field}",
                    f"卡牌实例 {card_id} 的 {identifier}.{field} 覆盖值不适用："
                    f"{problem}"))
        # 继承方：新**默认值**必须自己合法，否则该实例建局就拿不到可用值
        if inherited and _consumed_at_setup(new_declaration) \
                and "default" in new_declaration:
            default_value = new_declaration.get("default")
            for problem in _value_problems(default_value, new_declaration,
                                           material_index, override=False):
                for position, card_id in inherited:
                    found.append(_diag(
                        f"$.document.initialSetup.cards[{position}].definitionId",
                        f"卡牌实例 {card_id} 继承的字段 {identifier}.{field} "
                        f"新默认值不可用：{problem}"))
    return found

    """整条定义深值相等（装配按这个口径判断能否共用）。"""
    return (json.dumps(one, sort_keys=True, ensure_ascii=False)
            == json.dumps(other, sort_keys=True, ensure_ascii=False))


def _definitions_equal(one: Any, other: Any) -> bool:
    """整条定义深值相等（装配按这个口径判断能否共用）。"""
    return (json.dumps(one, sort_keys=True, ensure_ascii=False)
            == json.dumps(other, sort_keys=True, ensure_ascii=False))


def _definition_suppliers(project: Mapping[str, Any]) -> dict[str, list[tuple[str, dict]]]:
    """**全来源**收集 material 定义：原文 + 每个物料槽，按精确 ID 分组。

    C370 `QA-M009-SUPPLIER01`：v1 只看原文与所选槽，且用槽声明覆盖原文，
    于是「另一槽仍供等值定义」被误报缺失、「原文与槽同 ID 不等值」被掩盖。
    这里与 `assemble_project` 的全来源精确 ID 口径一致：每个来源各记一条。
    """
    found: dict[str, list[tuple[str, dict]]] = {}
    document = project.get("document") or {}
    if isinstance(document, Mapping):
        for one in document.get("definitions") or []:
            if not isinstance(one, Mapping) or one.get("kind") != "material":
                continue
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                found.setdefault(identifier, []).append(("$.document", dict(one)))
    for index, snapshot in enumerate(project.get("materialImports") or []):
        if not isinstance(snapshot, Mapping):
            continue
        label = f"$.materialImports[{index}]"
        for one in snapshot.get("materials") or []:
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                found.setdefault(identifier, []).append((
                    label, {"kind": "material", "id": identifier,
                            "body": md._deep_copy(dict(one.get("body") or {}))}))
    return found


def _changed_asset_ids(before_slot: Mapping[str, Any],
                       after_slot: Mapping[str, Any]) -> list[str]:
    """所选槽里真正变化的**图片素材** assetId（增、删、改内容）。

    C459 `QA-M031-CANDIDATE01-v2`：图片在槽的 `assets` 里、不在 `materials` 里，
    所以素材变化必须单独算，否则布局 `style.imageAssetId` 的消费看不见。
    """
    def index_of(slot: Mapping[str, Any]) -> dict[str, dict]:
        found: dict[str, dict] = {}
        for one in slot.get("assets") or []:
            if isinstance(one, Mapping) and isinstance(one.get("assetId"), str):
                found[str(one["assetId"])] = dict(one)
        return found

    before = index_of(before_slot)
    after = index_of(after_slot)
    changed: list[str] = []
    for identifier in sorted(set(before) | set(after)):
        if identifier not in before or identifier not in after:
            changed.append(identifier)
        elif not _definitions_equal(before[identifier], after[identifier]):
            changed.append(identifier)
    return changed


def _asset_suppliers(project: Mapping[str, Any]
                     ) -> dict[str, list[tuple[str, dict]]]:
    """**全来源**收集图片声明：`document.assets` + 每个物料槽的 `assets`。

    与 `_definition_suppliers` 同一口径：另一处仍提供**等值**图片就不算断供；
    没有任何来源提供（失供）或只提供**不同内容**（异值冲突）才报。
    """
    found: dict[str, list[tuple[str, dict]]] = {}
    document = project.get("document") or {}
    if isinstance(document, Mapping):
        for one in document.get("assets") or []:
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("assetId")
            if isinstance(identifier, str) and identifier:
                found.setdefault(identifier, []).append(
                    ("$.document.assets", md._deep_copy(dict(one))))
    for index, snapshot in enumerate(project.get("materialImports") or []):
        if not isinstance(snapshot, Mapping):
            continue
        label = f"$.materialImports[{index}].assets"
        for one in snapshot.get("assets") or []:
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("assetId")
            if isinstance(identifier, str) and identifier:
                found.setdefault(identifier, []).append(
                    (label, md._deep_copy(dict(one))))
    return found


def _file_path_conflicts(project: Mapping[str, Any]) -> list:
    """跨来源的**包内路径**冲突检查（C383 `QA-M031-ASSET01`）。

    与 `assemble_project` 的素材组合同一条判据（同路径必须同媒体类型 + 同实算摘要），
    但抽出来供**依赖接口的候选视图**调用——候选与其它槽各自合法，却可能共用
    `images/a.png` 而字节不同；那种情况下 `resolve_dependencies` 不能返回 `ok=True`。

    同字节出现在**不同路径**时不算冲突（两个路径身份都保留）。
    """
    sources: list[tuple[str, Mapping]] = [("$.document", project.get("document") or {})]
    for index, snapshot in enumerate(project.get("materialImports") or []):
        if isinstance(snapshot, Mapping):
            sources.append((f"$.materialImports[{index}]", snapshot))
    first_source: dict[str, tuple[str, str, str]] = {}
    problems: list = []
    for label, container in sources:
        for position, entry in enumerate(container.get("files") or []):
            if not isinstance(entry, Mapping):
                continue
            path = entry.get("packagePath")
            if not isinstance(path, str) or not path:
                continue
            raw = _decode_file_bytes(entry)
            if raw is None:
                continue
            where = f"{label}.files[{position}]"
            digest = _digest_of(raw)
            media = entry.get("mediaType")
            seen = first_source.get(path)
            if seen is None:
                first_source[path] = (where, str(media), digest)
                continue
            first_where, first_media, first_digest = seen
            if str(media) != first_media or digest != first_digest:
                problems.append(_diag(
                    f"{where}.packagePath",
                    f"包内路径 {path} 被两份不同文件占用：首个来源 {first_where}"
                    f"（媒体类型 {first_media}，实算摘要 {first_digest}），"
                    f"这里 {where}（媒体类型 {media}，实算摘要 {digest}）。"
                    "请为其中一张图片换一个包内路径"))
    # C404 `QA-M031-ASSET01`：还要按 **assetId** 收集 `assets[i]` 声明，
    # 用装配的 `_asset_signature` 比**整条声明**。同 assetId + 同字节但
    # packagePath 不同，是声明冲突（M008 的实际装配也这么判）。
    declared: dict[str, list[tuple[str, dict]]] = {}
    for label, container in sources:
        for position, record in enumerate(container.get("assets") or []):
            if not isinstance(record, Mapping):
                continue
            asset_id = record.get("assetId")
            if isinstance(asset_id, str) and asset_id:
                declared.setdefault(asset_id, []).append(
                    (f"{label}.assets[{position}]", dict(record)))
    for asset_id, records in declared.items():
        first_where, first = records[0]
        signature = _asset_signature(first)
        for where, other in records[1:]:
            other_signature = _asset_signature(other)
            if other_signature != signature:
                problems.append(_diag(
                    f"{where}.assetId",
                    f"素材 {asset_id} 的声明与其他来源冲突：{first_where} 是 "
                    f"{signature}，这里是 {other_signature}"))
    return problems


def _dependency_sources(project: Mapping[str, Any],
                        slot_index: int | None = None
                        ) -> dict[str, list[tuple[str, dict]]]:
    """依赖解析用的**全命名空间**来源表（C383 `QA-M031-SOURCE01`）。

    与 `_definition_suppliers` 的区别：那份只收 `kind == "material"`（装配用），
    这里**收全部已声明的定义**——`table` 这种区域定义同样是合法的注入定义，
    v1 因为只看 material 把它报成「找不到来源」。

    路径要能追到**实际条目**，不只到槽根：
    - 原文定义：`$.document.definitions[i]`
    - 快照物料：`$.materialImports[s].materials[i]`

    `slot_index` 用于"只收集某一槽"的场合（替换前来源表）：给定时槽位标签用
    这个**原工程下标**，而不是 `materialImports` 数组里的相对位置。
    """
    found: dict[str, list[tuple[str, dict]]] = {}
    document = project.get("document") or {}
    if isinstance(document, Mapping):
        for position, one in enumerate(document.get("definitions") or []):
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                found.setdefault(identifier, []).append(
                    (f"$.document.definitions[{position}]", dict(one)))
    for index, snapshot in enumerate(project.get("materialImports") or []):
        if not isinstance(snapshot, Mapping):
            continue
        label_index = slot_index if slot_index is not None else index
        for position, one in enumerate(snapshot.get("materials") or []):
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                found.setdefault(identifier, []).append((
                    f"$.materialImports[{label_index}].materials[{position}]",
                    {"kind": "material", "id": identifier,
                     "body": md._deep_copy(dict(one.get("body") or {}))}))
    return found


def _distinct(definitions: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """按整条定义去重，保留**首次出现**的来源标签。"""
    kept: list[tuple[str, dict]] = []
    for label, one in definitions:
        if not any(_definitions_equal(one, other) for _label, other in kept):
            kept.append((label, one))
    return kept


def _changed_material_ids(before_slot: Mapping[str, Any],
                          after_slot: Mapping[str, Any]) -> list[str]:
    """所选槽在本次更新里真正变化的 material ID（增、删、改内容）。"""
    def index_of(slot: Mapping[str, Any]) -> dict[str, dict]:
        found: dict[str, dict] = {}
        for one in slot.get("materials") or []:
            if isinstance(one, Mapping) and isinstance(one.get("id"), str):
                found[str(one["id"])] = {"kind": "material", "id": one["id"],
                                         "body": dict(one.get("body") or {})}
        return found

    before = index_of(before_slot)
    after = index_of(after_slot)
    changed = []
    for identifier in sorted(set(before) | set(after)):
        if identifier not in before or identifier not in after:
            changed.append(identifier)
        elif not _definitions_equal(before[identifier], after[identifier]):
            changed.append(identifier)
    return changed


def collect_uses(project_before: Mapping[str, Any], import_id: str,
                 candidate_project: Mapping[str, Any]
                 ) -> list[md.Diagnostic]:
    """换包前汇总**所有**会读到这个槽的消费者（M031-PREFLIGHT-C444）。

    与 `check_snapshot_update` 的分工（C444 第 2 点）：

    - `check_snapshot_update` 管**开局**那一刻实际读取的字段；
    - 本函数**复用它**，再补三类：**事件订阅与结算**、**布局**、
      **已有原生文档中实际读取的路径**；
    - 按「旧提供 / 新提供 / 是否真的在用」判断，诊断指向**具体消费者**与
      **失效来源**；**未使用项可删**（没有被任何人读的定义不产生诊断）。

    两个工程参数都是规则工程映射，`candidate_project` 应是前一步已校验的合法候选。
    返回空列表 = 没有人被这次换包打断。
    """
    diagnostics: list[md.Diagnostic] = []
    if not isinstance(project_before, Mapping) or \
            not isinstance(candidate_project, Mapping):
        return [_diag("$", "换包预检需要更新前后的两个工程")]

    # ① 开局：直接复用已签的检查，**不重写**它的口径
    diagnostics.extend(
        check_snapshot_update(project_before, import_id, candidate_project))

    before_slot = _slot_of(project_before, import_id)
    after_slot = _slot_of(candidate_project, import_id)
    if before_slot is None or after_slot is None:
        return diagnostics           # 槽的增删不属本片

    before_suppliers = _definition_suppliers(project_before)
    after_suppliers = _definition_suppliers(candidate_project)
    before_doc = project_before.get("document") or {}
    after_doc = candidate_project.get("document") or {}

    for identifier in _changed_material_ids(before_slot, after_slot):
        old_group = _distinct(before_suppliers.get(identifier, []))
        new_group = _distinct(after_suppliers.get(identifier, []))
        # 只在**旧有新无**（真断供）或**新有多份不同内容**时报，
        # 其余变化交给开局检查与编译期
        gone = not new_group
        conflicted = len(new_group) > 1 and len(old_group) <= 1
        if not gone and not conflicted:
            continue
        problem = ("没有任何来源提供（含等值供应）" if gone
                   else "由 " + "、".join(label for label, _one in new_group)
                   + " 给出**不同内容**，无法确定用哪一份")

        # ② 事件：订阅与结算段里引用的调用，以及事件自身的物料引用
        diagnostics.extend(_event_uses(
            project_before, candidate_project, identifier, problem))
        # ③ 布局：元素绑定到命名面/形态，以及图片素材声明
        diagnostics.extend(_layout_uses(
            before_doc, after_doc, identifier, problem))

    # C459：图片素材单独走一遍。按全来源供应判定——仍有等值供应就允许，
    # 失供或异值冲突才报，并定位到具体元素与槽。
    before_assets = _asset_suppliers(project_before)
    after_assets = _asset_suppliers(candidate_project)
    for identifier in _changed_asset_ids(before_slot, after_slot):
        old_group = _distinct(before_assets.get(identifier, []))
        new_group = _distinct(after_assets.get(identifier, []))
        gone = not new_group
        conflicted = len(new_group) > 1 and len(old_group) <= 1
        if not gone and not conflicted:
            continue                   # 仍有等值供应：不算断供
        problem = ("没有任何来源提供这张图片" if gone
                   else "由 " + "、".join(label for label, _one in new_group)
                   + " 给出**不同内容**，无法确定用哪一份")
        diagnostics.extend(_layout_uses(
            before_doc, after_doc, identifier, problem))

    # C460 `QA-M031-CANDIDATE01-v3`：按布局**实际读法**再核一遍绑定面。
    # 上面的循环按 material ID 驱动；面被**改名**时驱动 ID 是材料 ID、
    # `faceId` 不等于它，字符串比对永远不命中。这里直接调布局自己的解析函数。
    diagnostics.extend(_broken_face_bindings(project_before, candidate_project))

    return diagnostics


def _broken_face_bindings(project_before: Mapping[str, Any],
                          candidate_project: Mapping[str, Any]
                          ) -> list[md.Diagnostic]:
    """换包后**新出现**的"命名面解析不了"元素。

    只看 before 可解析、after 不可解析的元素——换包前就解析不了的不算本次责任。
    """
    from . import layout_model as lm      # 布局的实际读法，不另写一套判定
    found: list[md.Diagnostic] = []
    document = project_before.get("document") or {}
    elements = ((document.get("presentation") or {}).get("elements") or [])
    for position, element in enumerate(elements):
        if not isinstance(element, Mapping):
            continue
        element_id = element.get("id")
        if not isinstance(element_id, str) or not element_id:
            continue
        before = lm.resolve_element_face(project_before, element_id)
        if not isinstance(before, Mapping) or not before.get("ok"):
            continue                   # 换包前就没有可解析的面：不属本次
        after = lm.resolve_element_face(candidate_project, element_id)
        if isinstance(after, Mapping) and after.get("ok"):
            continue                   # 仍能解析
        binding = element.get("binding") or {}
        appearance = (binding.get("appearance")
                      if isinstance(binding, Mapping) else None) or {}
        if isinstance(appearance, Mapping):
            ref = appearance.get("definitionRef") or {}
            detail = (f"定义 {ref.get('id') if isinstance(ref, Mapping) else None}"
                      f"／形态 {appearance.get('formId')}"
                      f"／面 {appearance.get('faceId')}")
        else:
            detail = "（无面引用）"
        reason = ""
        if isinstance(after, Mapping):
            reason = str(after.get("message") or after.get("detail") or "")[:120]
        found.append(_diag(
            f"$.document.presentation.elements[{position}]"
            f".binding.appearance",
            f"布局元素 {element_id} 绑定的命名面（{detail}）在本次换包后无法解析"
            + (f"：{reason}" if reason else "")))
    return found


def _instance_definitions(project: Mapping[str, Any]) -> dict[str, str]:
    """实例 ID → 定义 ID。用于把"调用引用了某个实例"解析到它所属的定义。

    C463：`Z.FACE.member=shieldPawn` 里的 `shieldPawn` 是**实例**，
    它由 `shield` 定义实例化；判定"删掉 shield 会不会打断这条调用"必须走这一步。
    """
    found: dict[str, str] = {}
    document = project.get("document") or {}
    initial = document.get("initialSetup") or {}
    for one in initial.get("cards") or []:
        if not isinstance(one, Mapping):
            continue
        instance_id = one.get("id")
        definition_id = one.get("definitionId")
        if isinstance(instance_id, str) and instance_id \
                and isinstance(definition_id, str) and definition_id:
            found[instance_id] = definition_id
    for key in ("instances", "materials", "placements"):
        for one in initial.get(key) or []:
            if not isinstance(one, Mapping):
                continue
            for id_key in ("id", "instanceId"):
                instance_id = one.get(id_key)
                definition_id = one.get("definitionId")
                if isinstance(instance_id, str) and instance_id \
                        and isinstance(definition_id, str) and definition_id:
                    found[instance_id] = definition_id
    return found


def _event_uses(project_before: Mapping[str, Any],
                candidate_project: Mapping[str, Any],
                identifier: str, problem: str) -> list[md.Diagnostic]:
    """事件里**真的用到** `identifier` 的地方：调用参数、绑定与事件自身引用。

    C463：必须把当前工程可解析的**实例→定义**映射传进判定，否则
    "调用引用某实例、该实例的定义被移除"这条断供查不出来。
    """
    found: list[md.Diagnostic] = []
    before_doc = project_before.get("document") or {}
    after_doc = candidate_project.get("document") or {}
    before_map = _instance_definitions(project_before)
    after_map = _instance_definitions(candidate_project)
    events = [one for one in before_doc.get("events") or []
              if isinstance(one, Mapping)]
    invocations = {str(one.get("id")): one
                   for one in before_doc.get("invocations") or []
                   if isinstance(one, Mapping)
                   and isinstance(one.get("id"), str)}
    for position, event in enumerate(events):
        event_id = event.get("id")
        segments = event.get("segments") or {}
        for key in ("paymentInvocationIds", "resultInvocationIds"):
            for invocation_id in segments.get(key) or []:
                invocation = invocations.get(str(invocation_id))
                if invocation is None:
                    continue
                if not _invocation_uses(invocation, identifier,
                                        before_map, after_map):
                    continue
                found.append(_diag(
                    f"$.document.events[{position}].segments.{key}",
                    f"事件 {event_id} 的 {key} 引用调用 {invocation_id}，"
                    f"该调用用到的定义 {identifier} 在本次换包后 {problem}"))
        for key in ("capabilityId", "templateId"):
            if event.get(key) == identifier:
                found.append(_diag(
                    f"$.document.events[{position}].{key}",
                    f"事件 {event_id} 的 {key} 指向 {identifier}，"
                    f"该定义在本次换包后 {problem}"))
    return found


#: 方法目录里**可能指向物料定义**的引用类型。
#: - materialDefRef：直接就是物料定义引用；
#: - objectRef 及其集合：**对象**引用，可能指向物料对象实例。
#:   C463：这类要"逐项按引用类型和真实对象来源查找"——物料对象经实例 ID 解析到
#:   definitionId 再比（Z.FACE.member=shieldPawn 的 shieldPawn 属 shield）。
_MATERIAL_REF_TYPES = frozenset({
    "materialDefRef", "objectRef",
    "array<objectRef>", "bounded_set<objectRef>",
})

#: 方法 id → {参数名: 类型}；空 dict 表示"查过但没有"。
_PARAM_TYPE_CACHE: dict[str, dict[str, str]] = {}


def _declared_param_types(method_id: str) -> dict[str, str] | None:
    """查方法目录里该方法的参数类型表；查不到返回 `None`。"""
    key = str(method_id or "")
    if not key:
        return None
    if key in _PARAM_TYPE_CACHE:
        return _PARAM_TYPE_CACHE[key] or None
    try:
        catalog = _load_catalog()
    except Exception:                # noqa: BLE001 - 无目录时按未声明处理
        _PARAM_TYPE_CACHE[key] = {}
        return None
    found: dict[str, str] = {}
    for one in catalog.get("methods") or []:
        if not isinstance(one, Mapping) or one.get("methodId") != key:
            continue
        for parameter in one.get("parameters") or []:
            if not isinstance(parameter, Mapping):
                continue
            name = parameter.get("name")
            if isinstance(name, str) and name:
                found[name] = str(parameter.get("type") or "")
        break
    _PARAM_TYPE_CACHE[key] = found
    return found or None


#: 绑定**种类**里表示"物料/卡对象"的取值。只有这些指向物料定义。
_MATERIAL_BINDING_KINDS = frozenset({
    "material", "card", "object", "instance", "piece", "deck",
})


def _is_material_kind(kind: Any) -> bool:
    """绑定的种类是否属于"物料/卡对象"（→ 可解析到物料定义）。

    C463：T.CARD_FLIP 的接收者是 material/left，经开局牌实例指向 lack，要查；
    而 Z.FACE 的接收者是 
egion/table，	able 是区域名，不能当成物料定义。
    """
    return isinstance(kind, str) and kind.strip().lower() in _MATERIAL_BINDING_KINDS


def _resolve_to_definition(value: str, mapping: Mapping[str, str]
                           ) -> str | None:
    """把一个值解析成**定义 ID**：本身就是定义就返回它，是实例就经映射解析。"""
    if not isinstance(value, str) or not value:
        return None
    if value in mapping:
        return mapping[value]
    return value


def _invocation_uses(invocation: Mapping[str, Any], identifier: str,
                     before_map: Mapping[str, str] | None = None,
                     after_map: Mapping[str, str] | None = None) -> bool:
    """调用是否**真的消费物料定义** `identifier`。

    C463 口径：
    - `methodBinding.methodId` 是**方法 ID**，不是定义引用——不参与本判定
      （原实现把它当定义，导致"同名方法拦住合法换包"）；
    - `receiverBinding` 按绑定**种类与来源**解析到定义；
    - `parameters` 只按目录**声明类型**判，`materialDefRef` 才算；
      实际引用某个**实例**时，经实例→定义映射解析到定义再比；
      未声明类型的参数**不猜**（C463 要求移除自造参数名回退）。
    """
    mapping: dict[str, str] = {}
    if before_map:
        mapping.update(before_map)
    if after_map:
        mapping.update(after_map)

    # receiverBinding：按绑定**种类**与来源。只有物料/卡类绑定才指向物料定义；
    # kind=region/player/... 的实例 ID 不是物料定义引用（C463 的 region-receiver 例）。
    receiver = invocation.get("receiverBinding")
    if isinstance(receiver, Mapping) and \
            _is_material_kind(receiver.get("kind")):
        for key in ("instanceId", "definitionId", "id"):
            value = receiver.get(key)
            if isinstance(value, str) and \
                    _resolve_to_definition(value, mapping) == identifier:
                return True

    # parameters：只认声明为物料定义引用的参数
    method = invocation.get("methodBinding")
    method_id = (method.get("methodId")
                 if isinstance(method, Mapping) else None)
    types = _declared_param_types(str(method_id or ""))
    if types is None:
        return False                 # 无声明不猜（C463 明确要求）
    return _mentions_param(invocation.get("parameters"), identifier,
                           types=types, mapping=mapping)


def _mentions_param(value: Any, identifier: str, *,
                    key: str | None = None,
                    types: Mapping[str, str] | None = None,
                    mapping: Mapping[str, str] | None = None) -> bool:
    """`parameters` 里的引用判定：只按目录声明类型，`materialDefRef` 才算。

    参数值可能是**定义 ID**，也可能是**实例 ID**——后者经 `mapping` 解析到定义。
    """
    if isinstance(value, str):
        if key is None or types is None or key not in types:
            return False                     # 未声明不猜
        if types[key] not in _MATERIAL_REF_TYPES:
            return False
        resolved = _resolve_to_definition(value, mapping or {})
        return resolved == identifier
    if isinstance(value, Mapping):
        return any(_mentions_param(one, identifier, key=str(name),
                                   types=types, mapping=mapping)
                   for name, one in value.items())
    if isinstance(value, (list, tuple)):
        return any(_mentions_param(one, identifier, key=key, types=types,
                                   mapping=mapping)
                   for one in value)
    return False


def _layout_uses(before_doc: Mapping[str, Any], after_doc: Mapping[str, Any],
                 identifier: str, problem: str) -> list[md.Diagnostic]:
    """布局里**真的画到**的地方：元素绑定与图片素材声明。

    读原生布局的稳定 ID 时核**定义、形态、面**三层；图片核**素材声明**。
    """
    found: list[md.Diagnostic] = []
    presentation = before_doc.get("presentation") or {}
    elements = presentation.get("elements") or []
    for position, element in enumerate(elements):
        if not isinstance(element, Mapping):
            continue
        element_id = element.get("id")
        binding = element.get("binding") or {}
        # 命名面 / 形态 / 定义 三层稳定 ID
        appearance = binding.get("appearance") or {}
        for key in ("definitionId", "formId", "faceId"):
            if appearance.get(key) == identifier:
                found.append(_diag(
                    f"$.document.presentation.elements[{position}]"
                    f".binding.appearance.{key}",
                    f"布局元素 {element_id} 绑定到 {key}={identifier}，"
                    f"该定义在本次换包后 {problem}"))
        if binding.get("regionRef") and \
                binding["regionRef"].get("id") == identifier:
            found.append(_diag(
                f"$.document.presentation.elements[{position}]"
                f".binding.regionRef.id",
                f"布局元素 {element_id} 绑定到区域 {identifier}，"
                f"该定义在本次换包后 {problem}"))
        # 图片：素材声明（`style.imageAssetId` 指向已声明素材）
        style = element.get("style") or {}
        asset_id = style.get("imageAssetId")
        if isinstance(asset_id, str) and asset_id == identifier:
            found.append(_diag(
                f"$.document.presentation.elements[{position}]"
                f".style.imageAssetId",
                f"布局元素 {element_id} 使用图片素材 {identifier}，"
                f"该素材在本次换包后 {problem}"))
    # 行动者可见性表里也可能引用物料 ID
    visibility = presentation.get("actorVisibility")
    if isinstance(visibility, Mapping):
        for element_id, actors in visibility.items():
            if _mentions(actors, identifier):
                found.append(_diag(
                    f"$.document.presentation.actorVisibility[{element_id!r}]",
                    f"布局元素 {element_id} 的可见性表引用 {identifier}，"
                    f"该定义在本次换包后 {problem}"))
    return found


def load_sample_project() -> dict[str, Any]:
    """读**随产品分发**的 0.2.9 装配样例（不从 reports 运行期加载）。"""
    return json.loads(ASSEMBLY_EXAMPLE.read_text(encoding="utf-8"))


def load_sample_material_text() -> str:
    return MATERIAL_EXAMPLE.read_text(encoding="utf-8")


# ── M031-接口：四类依赖的来源、身份与诊断 ─────────────────────────────────
#
# 契约见 reports/codex/TASK-00-15/20261208-round366/dependencies.md（B 的工程决定）
# 与 C382 派工。要点：
# - 四个字符串数组 `materialImports[i].dependencies.{definitions,markers,events,methods}`
#   **内容与顺序都计入快照摘要**，所以本函数只读不改。
# - 来源表必须在**合并前**就记下"文件 + 数组下标"，不能从合并后的序号猜回原槽。
# - `definitions`：精确查 `document.definitions` 与各槽 `materials` 合成的 ID；
#   不同来源的同 ID **整条深值相等**可共用并保留各自来源，异值须**指出双方**。
# - `markers`：走同一身份表，再核 `kind=material` 且 `body.materialKind=marker`；
#   地图、棋子、某局的标记实例、显示名称都不满足标记定义引用。
# - `events`：查 `document.events[].id`。
# - `methods`：查**当前 `document.schemaVersion`** 发布目录的唯一 `methodId`；
#   **不沿 `schema_dir_for_version` 的默认版本回退**——两版都有 `M.INIT` 也要报版本不匹配。
# - 数组内重复按"第二处下标 + 首次来源"拒绝。
# - 诊断一律指到 `materialImports[i].dependencies.<kind>[j]`。

DEPENDENCY_KINDS = ("definitions", "markers", "events", "methods")


class DependencyEntry:
    """一条解析成功的依赖引用。"""

    __slots__ = ("where", "kind", "stable_id", "source", "sources")

    def __init__(self, where: str, kind: str, stable_id: str,
                 source: str, sources: list[str] | None = None) -> None:
        self.where = where
        self.kind = kind
        self.stable_id = stable_id
        self.source = source
        # C404 `QA-M031-SOURCE01`：等值跨来源共用**逻辑身份**，
        # 但每个实际路径都要报出来（`source` 仍是首条，便于既有调用方）。
        self.sources = list(sources) if sources else [source]

    def as_dict(self) -> dict:
        return {"where": self.where, "kind": self.kind,
                "stableId": self.stable_id, "source": self.source,
                "sources": list(self.sources)}

    def __repr__(self) -> str:                       # pragma: no cover - 调试用
        return (f"DependencyEntry({self.kind}, {self.stable_id}, "
                f"{self.where} <- {self.source})")


class DependencyResult:
    """`resolve_dependencies` 的结果：引用 + 诊断（有诊断就保留原工程）。"""

    def __init__(self, ok: bool, project: dict | None,
                 entries: list | None = None,
                 diagnostics: list | None = None) -> None:
        self.ok = ok
        self.project = project
        self.entries = entries or []
        self.diagnostics = diagnostics or []

    def as_dicts(self) -> list:
        return [one.as_dict() for one in self.entries]

    def __repr__(self) -> str:                       # pragma: no cover - 调试用
        return (f"DependencyResult(ok={self.ok}, entries={len(self.entries)}, "
                f"diagnostics={len(self.diagnostics)})")


def _dependency_catalog(project: Mapping[str, Any]) -> tuple[dict | None, str]:
    """按 `document.schemaVersion` 载入**准确版本**的方法目录。

    **不**走 `schema_dir_for_version` 的默认回退：版本目录缺失或目录自报版本
    与工程版本不一致都返回 `(None, 原因)`。
    """
    from . import rules_document as rd

    document = project.get("document") if isinstance(project, Mapping) else None
    version = (document or {}).get("schemaVersion") \
        if isinstance(document, Mapping) else None
    if not isinstance(version, str) or not version:
        return None, "工程没有 document.schemaVersion，无法定位方法目录"
    try:
        directory = rd.document_schema_dir(version)
    except Exception as error:                       # noqa: BLE001 - 缺目录如实报
        return None, f"没有 {version} 的 schema 目录：{error}"
    if directory is None:
        return None, f"没有 {version} 的 schema 目录"
    catalog_path = Path(directory) / "method-catalog.json"
    if not catalog_path.exists():
        return None, f"{version} 目录里没有 method-catalog.json"
    try:
        cargo = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return None, f"{version} 的方法目录无法解析：{error}"
    declared = cargo.get("schemaVersion")
    if declared != version:
        return None, (f"方法目录自报版本 {declared!r} 与工程版本 {version!r} 不一致"
                      "（不按默认版本回退）")
    return cargo, ""


def _method_ids(catalog: Mapping[str, Any]) -> dict[str, int]:
    """目录里 `methods[].methodId` → 出现次数（用于判唯一）。"""
    counts: dict[str, int] = {}
    for one in catalog.get("methods") or []:
        if isinstance(one, Mapping):
            name = one.get("methodId")
            if isinstance(name, str):
                counts[name] = counts.get(name, 0) + 1
    return counts


def _method_positions(catalog: Mapping[str, Any]) -> dict[str, int]:
    """`methodId` → **实际下标**（C404：来源要能追到 `methods[i]`）。"""
    positions: dict[str, int] = {}
    for position, one in enumerate(catalog.get("methods") or []):
        if isinstance(one, Mapping):
            name = one.get("methodId")
            if isinstance(name, str) and name not in positions:
                positions[name] = position
    return positions


def _method_location(document: Mapping[str, Any]) -> str:
    """方法目录在**当前项目版本**下的位置标识。

    C405 `QA-M031-SOURCE01`：实际读取的是 `<版本>/method-catalog.json`
    （见 `_dependency_catalog`），不是 `tool-catalog.json`——后者只有 tools 等键，
    沿它找不回方法声明。返回的路径要能直接打开并按下标读回方法 ID。
    """
    version = document.get("schemaVersion")
    if isinstance(version, str) and version:
        return f"{version}/method-catalog.json"
    return "method-catalog.json"


def _container_of(label: str) -> str:
    """来源标签的**容器**部分（去掉末尾的条目下标）。

    `$.document.definitions[2]` -> `$.document.definitions`
    `$.materialImports[0].materials[1]` -> `$.materialImports[0].materials`
    """
    return label.rsplit("[", 1)[0] if label.endswith("]") else label


def _duplicate_in_same_list(sources: list[tuple[str, dict]]) -> str | None:
    """同一容器里同 ID 出现多次 -> 返回诊断文本（C404 `QA-M031-SOURCE01`）。

    "是否来自同一个数组"必须先判：复制一份**等值**定义到同一个
    `document.definitions` 里，跨来源看是"等值"，但同一数组内重复本身就该拒。
    """
    seen: dict[str, str] = {}
    for label, _one in sources:
        container = _container_of(label)
        if container in seen:
            return (f"同一列表内重复：{label} 与 {seen[container]} 在 {container} "
                    "里声明了同一个 ID（同一数组内重复拒绝）")
        seen[container] = label
    return None


def _missing_message(kind: str, stable_id: str,
                     previous_sources: Mapping[str, list[tuple[str, dict]]]
                     | None) -> str:
    """依赖找不到来源时的诊断（C404 `QA-M031-DIAG01`）。

    换包之后若某条依赖缺失，附上**替换前**它原来的提供路径——
    否则作者只看到 B 的消费位置，不知道刚换掉的包原本提供了什么。
    """
    if kind == "markers":
        base = (f"标记依赖 {stable_id!r} 找不到标记定义"
                "（地图、棋子、局内标记实例、显示名称都不满足标记定义引用）")
    else:
        base = f"定义依赖 {stable_id!r} 在原文与所有快照里都找不到来源"
    if not previous_sources:
        return base
    previous = previous_sources.get(stable_id) or []
    if not previous:
        return base
    places = "、".join(label for label, _one in previous)
    return f"{base}；换包前它由 {places} 提供"


def _resolve_one(kind: str, stable_id: str, where: str,
                 suppliers: Mapping[str, list[tuple[str, dict]]],
                 document: Mapping[str, Any],
                 methods: Mapping[str, int] | None,
                 problems: list,
                 catalog_reason: str | None = None,
                 method_positions: Mapping[str, int] | None = None,
                 method_location: str | None = None,
                 previous_sources: Mapping[str, list[tuple[str, dict]]]
                 | None = None) -> DependencyEntry | None:
    """解析**一条**依赖；失败时把具名诊断追加到 `problems`。"""
    if kind in ("definitions", "markers"):
        all_sources = list(suppliers.get(stable_id) or [])
        if not all_sources:
            problems.append(_diag(
                where, _missing_message(kind, stable_id, previous_sources)))
            return None
        # C404 `QA-M031-SOURCE01`：**先判"是否来自同一个数组"**——同一数组里
        # 同 ID 出现两次本身就是错（复制等值 table 也被这么漏过）。
        duplicate = _duplicate_in_same_list(all_sources)
        if duplicate is not None:
            problems.append(_diag(where, duplicate))
            return None
        found = _distinct(all_sources)
        if len(found) > 1:
            places = "、".join(label for label, _one in all_sources)
            problems.append(_diag(
                where,
                f"定义依赖 {stable_id!r} 有多个**异值**来源：{places}"
                "（同 ID 必须整条深值相等才能共用）"))
            return None
        # 等值共用逻辑身份，但**每个实际路径都要报**（C404）
        labels = [label for label, _one in all_sources]
        if kind == "markers":
            _label, first = found[0]
            body = first.get("body") if isinstance(first, Mapping) else None
            kind_value = (body.get("materialKind")
                          if isinstance(body, Mapping) else None)
            if first.get("kind") != "material" or kind_value != "marker":
                # C383 `QA-M031-DIAG01`：除了"是什么"，还要给出**在哪里**。
                problems.append(_diag(
                    where,
                    f"定义 {stable_id!r} 不是标记：kind={first.get('kind')!r}、"
                    f"materialKind={kind_value!r}"
                    f"（来源 {labels[0]}；必须是 kind=material 且 "
                    "body.materialKind=marker）"))
                return None
        return DependencyEntry(where, kind, stable_id, labels[0], labels)

    if kind == "markers":
        all_sources = list(suppliers.get(stable_id) or [])
        if not all_sources:
            problems.append(_diag(
                where, _missing_message(kind, stable_id, previous_sources)))
            return None
        duplicate = _duplicate_in_same_list(all_sources)
        if duplicate is not None:
            problems.append(_diag(where, duplicate))
            return None
        found = _distinct(all_sources)
        if len(found) > 1:
            places = "、".join(label for label, _one in all_sources)
            problems.append(_diag(
                where,
                f"标记依赖 {stable_id!r} 有多个**异值**来源：{places}"))
            return None
        label, one = found[0]
        body = one.get("body") if isinstance(one, Mapping) else None
        kind_value = body.get("materialKind") if isinstance(body, Mapping) else None
        if one.get("kind") != "material" or kind_value != "marker":
            # C383 `QA-M031-DIAG01`：除了"是什么"，还要给出**在哪里**——
            # 否则删掉/改类 A 槽的 shield 时，作者只看到 B 的消费位置，
            # 不知道是哪个来源的那个定义出了问题。
            problems.append(_diag(
                where,
                f"定义 {stable_id!r} 不是标记：kind={one.get('kind')!r}、"
                f"materialKind={kind_value!r}"
                f"（来源 {label}；必须是 kind=material 且 body.materialKind=marker）"))
            return None
        labels = [label for label, _one in found]
        return DependencyEntry(where, kind, stable_id, labels[0], labels)

    if kind == "events":
        # C383 `QA-M031-SOURCE01`：来源要追到**实际下标**，且同一数组内重复要拒
        positions = [position
                     for position, one in enumerate(document.get("events") or [])
                     if isinstance(one, Mapping) and one.get("id") == stable_id]
        if not positions:
            problems.append(_diag(
                where,
                f"事件依赖 {stable_id!r} 不在 document.events 里"
                "（调用 ID 不能充当事件 ID）"))
            return None
        if len(positions) > 1:
            problems.append(_diag(
                where,
                f"事件依赖 {stable_id!r} 在 document.events 里出现 "
                f"{len(positions)} 次（下标 {positions}），无法确定唯一来源"))
            return None
        return DependencyEntry(where, kind, stable_id,
                               f"document.events[{positions[0]}]")

    if kind == "methods":
        if methods is None:
            # 目录不可用/版本不符：**这一条**给出具体原因（DIAG01），
            # 而不是让整次解析只留一句 `$.methods`
            problems.append(_diag(
                where,
                f"方法依赖 {stable_id!r} 无法解析："
                f"{catalog_reason or '方法目录不可用'}"))
            return None
        count = methods.get(stable_id, 0)
        if count == 0:
            problems.append(_diag(
                where, f"方法依赖 {stable_id!r} 不在本版方法目录里"))
            return None
        if count > 1:
            problems.append(_diag(
                where, f"方法依赖 {stable_id!r} 在本版方法目录里出现 {count} 次，"
                       "无法确定唯一来源"))
            return None
        # C404：来源要给到**实际目录文件 + 条目下标**
        position = (method_positions or {}).get(stable_id, 0)
        source = f"{method_location or 'method-catalog.json'}.methods[{position}]"
        return DependencyEntry(where, kind, stable_id, source)

    problems.append(_diag(where, f"未知的依赖分类 {kind!r}"))
    return None


def _replacement_for(existing: Mapping[str, Any],
                     candidate_package: Mapping[str, Any],
                     import_id: str) -> tuple[dict | None, md.Diagnostic | None]:
    """换包资格判定 + 冻结格式投影（C383 `QA-M031-SLOT01`）。

    复用 `rules_document.import_material_snapshot` 的同一套判断：
    **同 packageId** 才谈得上换包；同修订同摘要 = 无变化；同修订异摘要 = 拒；
    修订回退 = 拒。通过后按 `rules_document.build_snapshot` 投影，
    并**保留槽位自己的 importId**（那是工程侧身份，不由候选决定）。
    """
    from . import rules_document as rd

    if not isinstance(candidate_package, Mapping):
        return None, _diag("$.candidate", "候选物料必须是对象")
    package_id = candidate_package.get("packageId")
    existing_id = existing.get("packageId")
    if str(package_id) != str(existing_id):
        return None, _diag(
            "$.candidate.packageId",
            f"候选的 packageId {package_id!r} 与被换的槽 {existing_id!r} 不同；"
            f"换包只能同源升版")
    snapshot = rd.build_snapshot(candidate_package,
                                 str(existing.get("importId") or import_id))
    revision = candidate_package.get("revision")
    existing_revision = existing.get("revision")
    digest = snapshot.get("contentDigest")
    existing_digest = existing.get("contentDigest")
    if revision == existing_revision:
        if str(digest) != str(existing_digest):
            return None, _diag(
                "$.candidate.contentDigest",
                "同 packageId 同修订但内容不同：不做隐式替换")
        # 完全相同 -> 仍是合法候选（无变化），照常投影
        return snapshot, None
    if isinstance(revision, int) and isinstance(existing_revision, int) \
            and revision < existing_revision:
        return None, _diag(
            "$.candidate.revision",
            f"候选修订 {revision} 低于槽里的 {existing_revision}：不支持回退")
    if not isinstance(revision, int) or not isinstance(existing_revision, int):
        return None, _diag(
            "$.candidate.revision",
            "修订号必须都是整数才能比较升版")
    return snapshot, None


def resolve_dependencies(project: Mapping[str, Any], import_id: str,
                         candidate_package: Mapping[str, Any] | None = None,
                         method_catalog: Mapping[str, Any] | None = None
                         ) -> DependencyResult:
    """解析四类依赖，返回引用条目与诊断；**有诊断就保留原工程**。

    `candidate_package` 给出时，先在**内存**里把该槽替换成候选（同源且修订合法），
    再依次扫描所有保留槽——这正是 M031 显式换包预检要问的问题。

    `method_catalog` 不传时按 `document.schemaVersion` 载入准确版本目录。
    """
    if not isinstance(project, Mapping):
        return DependencyResult(False, None,
                                diagnostics=[_diag("$", "规则工程必须是对象")])
    document = project.get("document")
    if not isinstance(document, Mapping):
        return DependencyResult(
            False, None,
            diagnostics=[_diag("$.document", "工程里没有可用的 document")])
    slots = project.get("materialImports")
    if not isinstance(slots, list):
        return DependencyResult(
            False, None,
            diagnostics=[_diag("$.materialImports", "materialImports 不是数组")])

    candidate = md._deep_copy(dict(project))
    previous_sources: dict[str, list[tuple[str, dict]]] | None = None
    # ① 换槽：只在内存里替换，且必须找得到那一槽
    if candidate_package is not None:
        target = _slot_of(candidate, import_id)
        if target is None:
            return DependencyResult(
                False, None,
                diagnostics=[_diag(
                    "$.materialImports",
                    f"没有 importId 为 {import_id!r} 的槽")])
        if not isinstance(candidate_package, Mapping):
            return DependencyResult(
                False, None,
                diagnostics=[_diag("$.candidate", "候选物料必须是对象")])
        index = candidate["materialImports"].index(target)
        # C404/C405 `QA-M031-DIAG01`：替换**之前**把目标槽的来源索引留一份。
        # 换包之后原路径就不在工程里了，缺失诊断要能指出"原来是哪个路径提供的"。
        # C405：必须保留**完整原工程里的槽位下标**——只把 target 单独包成
        # 0 号槽会让倒序工程的原提供方错标成 `[0]`（真实是 `[1]`）。
        previous_sources = _dependency_sources(
            {"document": candidate.get("document"),
             "materialImports": [target]}, slot_index=index)
        # C383 `QA-M031-SLOT01`：候选要先过**换包资格**，再按冻结格式**投影**成快照。
        # v1 直接把候选包原文塞进槽里，于是成功结果带着 format/formatVersion、
        # 缺 contentDigest，`validate_rules_project` 立刻拒绝；
        # 而且不同 packageId、同修订不同内容也照样"成功"。
        replaced, problem = _replacement_for(target, candidate_package, import_id)
        if problem is not None:
            return DependencyResult(False, None, diagnostics=[problem])
        candidate["materialImports"][index] = replaced

    # ② 方法目录：显式传入优先，否则按版本精确加载
    catalog_reason: str | None = None
    if method_catalog is not None:
        declared = method_catalog.get("schemaVersion")
        wanted = document.get("schemaVersion")
        if declared != wanted:
            # 同样不提前返回：把版本不一致带到每条方法依赖上（DIAG01）
            catalog = None
            catalog_reason = (
                f"传入的方法目录自报版本 {declared!r} 与工程版本 {wanted!r} "
                "不一致（不按默认版本回退）")
        else:
            catalog = method_catalog
    else:
        catalog, reason = _dependency_catalog(candidate)
        if catalog is None:
            # C383 `QA-M031-DIAG01`：目录不可用**不要提前返回**——
            # 那样其余三类依赖一条都不核了，作者只能看到 `$.methods` 这一句。
            # 改为把这个原因带到每一条方法依赖上逐项报错。
            catalog_reason = reason
    methods = _method_ids(catalog) if catalog is not None else None
    method_positions = _method_positions(catalog) if catalog is not None else None
    method_location = _method_location(document)

    # ③ 来源表（**合并前**建立，带来源标签）
    suppliers = _dependency_sources(candidate)
    problems: list = []
    entries: list = []
    for slot_index, slot in enumerate(candidate["materialImports"]):
        if not isinstance(slot, Mapping):
            continue
        dependencies = slot.get("dependencies")
        if not isinstance(dependencies, Mapping):
            continue
        for kind in DEPENDENCY_KINDS:
            values = dependencies.get(kind)
            if values is None:
                continue
            if not isinstance(values, list):
                problems.append(_diag(
                    f"$.materialImports[{slot_index}].dependencies.{kind}",
                    f"{kind} 必须是数组"))
                continue
            seen: dict[str, int] = {}
            for position, raw in enumerate(values):
                where = (f"$.materialImports[{slot_index}]"
                         f".dependencies.{kind}[{position}]")
                if not isinstance(raw, str) or not raw:
                    problems.append(_diag(where, "依赖项必须是非空字符串"))
                    continue
                if raw in seen:
                    problems.append(_diag(
                        where,
                        f"{kind} 数组内重复：{raw!r} 首次出现在下标 "
                        f"{seen[raw]}（同一数组内重复拒绝）"))
                    continue
                seen[raw] = position
                entry = _resolve_one(kind, raw, where, suppliers, document,
                                     methods if kind == "methods" else None,
                                     problems,
                                     catalog_reason if kind == "methods" else None,
                                     method_positions,
                                     method_location,
                                     previous_sources)
                if entry is not None:
                    entries.append(entry)

    # C383 `QA-M031-ASSET01`：候选与其它槽各自合法，也可能共用同一个包内路径
    # 而字节不同——依赖接口的候选视图要拦下这种组合（与 M008 同一条判据）。
    problems.extend(_file_path_conflicts(candidate))

    if problems:
        return DependencyResult(False, None, entries, problems)
    return DependencyResult(True, candidate, entries, [])
