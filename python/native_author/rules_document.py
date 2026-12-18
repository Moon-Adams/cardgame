"""独立规则工程文件的读写与校验（N2b 第一片）。

规则工程 = `cardgame-rules-project/1.0.0` 信封：
`{format, formatVersion, document, materialImports}`。
本片**只保存文档与物料快照**，不装配、不编译、不试玩。

校验顺序（细则第 1 步，顺序不能省）：
1. 严格 JSON（拒重复键、拒 NaN/Infinity）与有界数；
2. 正式 `rules-project.schema.json`（Draft202012Validator + FormatChecker）；
3. `importId` 唯一且是 UUIDv4；每个 snapshot 过**正式物料契约**并比对身份摘要；
4. 真实 Qt 解码 snapshot 的**全部素材**；
5. `document` 按**它自己声明的版本**加载 `author-package.schema.json` 并走 registry 校验。

**不能**只拿 `contract.package()` 当全 schema 门；容器 `document: {type: object}`
也不等于游戏结构已验。
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Mapping

from jsonschema import Draft202012Validator, FormatChecker

# 各版本 schema 之间用 https://cardgame.local/rules-v1/<ver>/<file> 互相 $ref。
# 必须把**该版本目录**整体注册进 registry，否则跨文件引用解析不了。
try:
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012
except ImportError:                              # pragma: no cover
    Registry = None                             # type: ignore[assignment]
    Resource = None                             # type: ignore[assignment]
    DRAFT202012 = None                          # type: ignore[assignment]

from . import material_document as md

# ── 路径与常量 ──────────────────────────────────────────────────────────
_RULES_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ROOT = _RULES_ROOT / "packages" / "contracts" / "schema"
RULES_PROJECT_SCHEMA = (SCHEMA_ROOT / "native-author" / "1.0.0"
                        / "rules-project.schema.json")
RULES_V1_SCHEMA_ROOT = SCHEMA_ROOT / "rules-v1"

# 内置合法种子：原字节复制 tests/rules_v1/fixtures/contracts/author-package.valid.json
# （schemaVersion 0.1.0、packageId=pkg-demo、两 region、无素材）。
# 它是**结构起点**，不宣称该最小夹具能驱动完整对局。
RULES_SEED_PATH = Path(__file__).resolve().parent / "rules_seed.json"

RULES_FORMAT = "cardgame-rules-project"
RULES_FORMAT_VERSION = "1.0.0"

# `document` 允许读取的 schemaVersion 白名单。
# 与 `packages/project-model/src/rules-v1/validate.ts` 的已发布集合一致：
# 0.1.0—0.1.9、0.2.0—0.2.6、0.2.9、0.2.11、0.2.12（**不含** 0.2.7 / 0.2.8 / 0.2.10）。
SUPPORTED_SCHEMA_VERSIONS = tuple(
    [f"0.1.{index}" for index in range(10)]
    + [f"0.2.{index}" for index in range(7)]
    + ["0.2.9", "0.2.11", "0.2.12"]
)

# snapshot 必须带的键（冻结 schema 已规定，这里再做一次显式检查以便给出可读诊断）
SNAPSHOT_KEYS = ("packageId", "revision", "materials", "assets", "files",
                 "dependencies", "importId", "contentDigest")


def _schema(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _validator(path: Path) -> Draft202012Validator:
    return Draft202012Validator(_schema(path), format_checker=FormatChecker())


_REGISTRY_CACHE: dict[str, Any] = {}


# 与规则版本并列发布的**外部**冻结 schema（按发布标识注册）。
# C384 `QA-M024-FORM-SCHEMA01`：`author-package.schema.json` 里有一条
# `"$ref": "https://cardgame.local/editor-material-appearance/1.0.0/appearance.schema.json"`；
# 只注册规则版本目录时这条引用解析不了（Unresolvable），带 `body.appearance` 的
# 合法卡模板会被误判。这里按**已发布标识**补注册精确冻结文件。
EXTERNAL_SCHEMA_DIRS = (
    ("editor-material-appearance", "1.0.0", "appearance.schema.json"),
)


def _published_root(directory: Path) -> Path:
    """从 `<root>/rules-v1/<ver>` 回到 `<root>`。"""
    parent = directory.parent
    return parent.parent if parent.name == "rules-v1" else parent


def _version_registry(directory: Path) -> Any:
    """把某个 rules-v1 版本目录下的**全部** schema 注册成可解析的 registry。

    键同时接受 `https://cardgame.local/rules-v1/<ver>/<file>` 与文件名两种写法，
    这样 `#/$defs/...` 与跨文件引用都能落地。
    **外部冻结 schema**（如外观）按发布标识一并注册。
    """
    key = str(directory)
    if key in _REGISTRY_CACHE:
        return _REGISTRY_CACHE[key]
    if Registry is None:
        return None
    version = directory.name
    pairs = []
    for schema_path in sorted(directory.glob("*.schema.json")):
        try:
            body = _schema(schema_path)
        except (ValueError, OSError):
            continue
        resource = Resource.from_contents(body, default_specification=DRAFT202012)
        pairs.append((f"https://cardgame.local/rules-v1/{version}/{schema_path.name}",
                      resource))
        pairs.append((f"urn:cardgame:rules-v1:{version}:{schema_path.name}", resource))
    root = _published_root(directory)
    for family, frozen_version, name in EXTERNAL_SCHEMA_DIRS:
        path = root / family / frozen_version / name
        if not path.exists():
            continue
        try:
            body = _schema(path)
        except (ValueError, OSError):
            continue
        resource = Resource.from_contents(body, default_specification=DRAFT202012)
        pairs.append((f"https://cardgame.local/{family}/{frozen_version}/{name}",
                      resource))
        pairs.append((f"urn:cardgame:{family}:{frozen_version}:{name}",
                      resource))
    registry = Registry().with_resources(pairs) if pairs else Registry()
    _REGISTRY_CACHE[key] = registry
    return registry


def _formal_diagnostics(problems) -> list[md.Diagnostic]:
    """把 jsonschema 的错误转成我们自己的 Diagnostic（带位置）。"""
    out: list[md.Diagnostic] = []
    for problem in sorted(problems, key=lambda one: list(one.absolute_path)):
        location = "$"
        for piece in problem.absolute_path:
            location += f"[{piece}]" if isinstance(piece, int) else f".{piece}"
        out.append(md.Diagnostic(location, problem.message))
    return out


# ── 版本支持 ────────────────────────────────────────────────────────────
def is_supported_version(version: Any) -> bool:
    return isinstance(version, str) and version in SUPPORTED_SCHEMA_VERSIONS


def document_schema_dir(version: str) -> Path | None:
    """按**精确路径**取该版本的 schema 目录；不支持就返回 None。

    **不**使用 `loader.schema_dir_for_version` 的默认回落 —— 那会把不支持的版本
    悄悄当成最新版本来校验。
    """
    if not is_supported_version(version):
        return None
    directory = RULES_V1_SCHEMA_ROOT / version
    return directory if directory.is_dir() else None


# ── 校验 document ───────────────────────────────────────────────────────
def validate_document(document: Any, path: str = "$.document") -> list[md.Diagnostic]:
    """按 document **自己声明的** `schemaVersion` 校验（不自动升级、不回落）。"""
    if not isinstance(document, Mapping):
        return [md.Diagnostic(path, "document 必须是对象")]
    version = document.get("schemaVersion")
    if not isinstance(version, str):
        return [md.Diagnostic(f"{path}.schemaVersion", "缺少 schemaVersion")]
    directory = document_schema_dir(version)
    if directory is None:
        return [md.Diagnostic(
            f"{path}.schemaVersion",
            f"本片不支持 schemaVersion={version!r}"
            f"（支持 {SUPPORTED_SCHEMA_VERSIONS[0]}—{SUPPORTED_SCHEMA_VERSIONS[-1]} 的已发布子集）")]
    schema_path = directory / "author-package.schema.json"
    if not schema_path.is_file():
        return [md.Diagnostic(f"{path}.schemaVersion",
                              f"版本 {version} 的 author-package.schema.json 不存在")]
    registry = _version_registry(directory)
    if registry is None:
        return [md.Diagnostic(path, "缺少 referencing 库，无法解析跨文件 $ref")]
    validator = Draft202012Validator(
        _schema(schema_path), registry=registry, format_checker=FormatChecker())
    diagnostics = _formal_diagnostics(validator.iter_errors(dict(document)))
    if diagnostics:
        return diagnostics
    from .match_rules import setup_diagnostics
    diagnostics.extend(setup_diagnostics(document, path))
    # 再过一遍 rules_v1 的 registry 校验（语义层），拿不到就只保留 schema 结果
    try:
        from rules_v1.model import loader as rules_loader
        docs = rules_loader.load_schema_docs(directory)
        schema_doc = docs.get("author-package")
        if schema_doc is not None:
            registry = rules_loader.build_registry(directory)
            # ref 用 "#"（整份文档）；传文件名会被拼成 .../author-package.schema.json
            # 再加一次名字，解析失败（实测踩过）。
            problems = rules_loader.validate(document, schema_doc,
                                             "#", registry)
            for problem in problems or []:
                message = getattr(problem, "message", None) or str(problem)
                where = getattr(problem, "path", None)
                diagnostics.append(md.Diagnostic(
                    f"{path}" + (f".{where}" if where else ""), str(message)))
    except Exception as error:               # noqa: BLE001 - 语义层不可用不该炸
        diagnostics.append(md.Diagnostic(
            path, f"语义层校验未执行（{type(error).__name__}: {error}）"))
    return diagnostics


# ── 校验 snapshot ───────────────────────────────────────────────────────
def _snapshot_as_package(snapshot: Mapping[str, Any],
                         format_version: str = "1.0.0") -> dict[str, Any]:
    """把 snapshot 投影成**一份物料包**，好复用正式物料契约。

    C372 `QA-M029-SNAPSHOT01`：v1 把 `formatVersion` 写死成 `1.0.0`，于是 1.1.0
    工程里合法带字号 `12.5` 的快照被按旧版规则判成"不接受小数"。
    版本由**所属规则工程**决定（同一快照在不同版本工程下按各自规则核）。
    """
    return {
        "format": "cardgame-material-package",
        "formatVersion": format_version,
        "packageId": snapshot.get("packageId"),
        "revision": snapshot.get("revision"),
        "materials": md._deep_copy(snapshot.get("materials") or []),
        "assets": md._deep_copy(snapshot.get("assets") or []),
        "files": md._deep_copy(snapshot.get("files") or []),
        "dependencies": md._deep_copy(snapshot.get("dependencies") or {}),
    }


def _decode_assets(package: Mapping[str, Any], path: str) -> list[md.Diagnostic]:
    """真实 Qt 解码每个素材（复用 material_document 的既有责任）。"""
    diagnostics: list[md.Diagnostic] = []
    for asset in package.get("assets") or []:
        asset_id = str(asset.get("assetId"))
        raw = md.image_bytes_of(package, asset_id)
        if raw is None:
            diagnostics.append(md.Diagnostic(
                f"{path}.assets.{asset_id}", f"素材内容缺失或不可读：{asset_id}"))
            continue
        ok, detail = md.qt_decode(raw, str(asset.get("mediaType") or "image/png"))
        if not ok:
            diagnostics.append(md.Diagnostic(
                f"{path}.assets.{asset_id}", f"素材无法解码：{asset_id}（{detail}）"))
    return diagnostics


def _project_version(project: Mapping[str, Any]) -> str:
    """所属规则工程的信封版本（决定快照按哪套物料规则核）。"""
    if isinstance(project, Mapping):
        version = project.get("formatVersion")
        if isinstance(version, str) and version:
            return version
    return "1.0.0"


def validate_snapshot(snapshot: Any, path: str,
                      format_version: str = "1.0.0") -> list[md.Diagnostic]:
    """一个快照：键齐全 → 正式物料契约 → 身份摘要 → 素材可解码。

    `format_version` 是**所属规则工程**的版本：1.1.0 工程里的字号快照要按 1.1.0
    规则核（C372 `QA-M029-SNAPSHOT01`）。
    """
    if not isinstance(snapshot, Mapping):
        return [md.Diagnostic(path, "materialImports 的每项必须是对象")]
    missing = [key for key in SNAPSHOT_KEYS if key not in snapshot]
    if missing:
        return [md.Diagnostic(path, f"快照缺少键：{', '.join(missing)}")]
    import_id = snapshot.get("importId")
    try:
        parsed = uuid.UUID(str(import_id))
    except (ValueError, TypeError, AttributeError):
        return [md.Diagnostic(f"{path}.importId", f"importId 不是合法 UUIDv4：{import_id!r}")]
    if parsed.version != 4 or str(parsed) != str(import_id):
        return [md.Diagnostic(f"{path}.importId",
                              f"importId 必须是规范形式的 UUIDv4：{import_id!r}")]
    package = _snapshot_as_package(snapshot, format_version)
    problems = md.validate_material_package(package)
    if problems:
        return [md.Diagnostic(f"{path}", "快照内容不满足物料契约："
                              + "；".join(str(one) for one in problems[:3]))]
    digest = md.identity_of(package)
    if str(snapshot.get("contentDigest")) != digest:
        return [md.Diagnostic(
            f"{path}.contentDigest",
            f"contentDigest 与快照内容不符（记录 {snapshot.get('contentDigest')!r}，"
            f"实算 {digest!r}）")]
    return _decode_assets(package, path)


# ── 顶层校验 ────────────────────────────────────────────────────────────
def _is_new_version(project: Mapping[str, Any]) -> bool:
    """M029：只有 `1.1.0` 按十进制词法；其它版本一行不改。"""
    return isinstance(project, Mapping) and \
        project.get("formatVersion") == md.NEW_FORMAT_VERSION


# ── 1.2.0：元素几何小数（C422/C423）──────────────────────────────────
#
# C423 选①：**单独在 `rules_document` 加载冻结的 `1.2.0/validate.py`**，
# 不改 `material_document`、不扩大写域。1.2.0 校验器自己处理
# `presentation.elements[i].x/y/width/height` 的四项几何，其余字段交冻结的 1.1.0。
GEOMETRY_FORMAT_VERSION = "1.2.0"
_GEOMETRY_VALIDATOR: list = []


def _is_geometry_version(project: Mapping[str, Any]) -> bool:
    return isinstance(project, Mapping) and \
        project.get("formatVersion") == GEOMETRY_FORMAT_VERSION


def _geometry_validator():
    """加载并缓存 `packages/.../native-author/1.2.0/validate.py`（只读复用）。

    定位方式沿 `material_document._new_version_validator` 的**向上查找**，
    但路径指向 1.2.0，不动那边的代码。
    """
    if _GEOMETRY_VALIDATOR:
        return _GEOMETRY_VALIDATOR[0]
    module = None
    try:
        import importlib.util
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidate = (parent / "packages" / "contracts" / "schema"
                         / "native-author" / GEOMETRY_FORMAT_VERSION
                         / "validate.py")
            if candidate.exists():
                spec = importlib.util.spec_from_file_location(
                    "native_author_120_validator", candidate)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                break
    except Exception:                # noqa: BLE001 - 缺校验器要能被报出来
        module = None
    _GEOMETRY_VALIDATOR.append(module)
    return module


def _geometry_problem(project: Mapping[str, Any]) -> str | None:
    """1.2.0 的**共用判据**（读、写、校验三处同一口径）。

    先把候选按 `json.dumps(..., allow_nan=False)` 序列化，再由 1.2.0 校验器
    `read_json` + `validate` 读回——即"这份候选读得回来吗"。
    """
    module = _geometry_validator()
    if module is None:
        return ("找不到已发布的 1.2.0 校验器"
                f"（packages/contracts/schema/native-author/"
                f"{GEOMETRY_FORMAT_VERSION}/validate.py）")
    actual = project.get("format")
    if actual != md.RULES_PROJECT_FORMAT:
        return (f"这不是 {md.RULES_PROJECT_FORMAT}（文件声明的 format 是 "
                f"{actual!r}）；请用对应的窗口打开")
    try:
        text = json.dumps(project, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as error:
        return f"无法序列化：{error}"
    try:
        document = module.read_json(text)
    except Exception as error:       # noqa: BLE001 - 词法错误要原样报
        return str(error)
    try:
        module.validate(document)
    except Exception as error:       # noqa: BLE001 - schema/几何错误
        return str(error)
    return None


def validate_rules_project(project: Mapping[str, Any]) -> list[md.Diagnostic]:
    problems = _validate_envelope(project)
    if problems:
        return problems
    document = project["document"]
    setup = document.get("initialSetup") or {}
    version = document["schemaVersion"]
    if "matchOptions" in setup:
        from .match_options import match_options_diagnostics, match_option_definitions
        problems.extend(match_options_diagnostics(document, "$.document", match_option_definitions(project)))
    if "attachedCapacity" in setup:
        from .match_options import match_option_definitions
        from rules_v1.domain.attached_capacity import check_attached_capacity
        for path, reason in check_attached_capacity(version, setup, match_option_definitions(project),
                                                     semantic_version=document.get("semanticVersion")):
            problems.append(md.Diagnostic("$.document." + path, reason))
    if "flowStart" in setup:
        from .flow_rules import flow_rules_diagnostics
        problems.extend(flow_rules_diagnostics(document, "$.document"))
    return problems


def _validate_envelope(project: Mapping[str, Any]) -> list[md.Diagnostic]:
    """完整校验：信封 schema → importId 唯一 → 每个快照 → document。

    M029：`1.1.0` 交给**已发布**的 1.1.0 校验器（含字号往返与快照摘要），
    其它版本沿用原三层校验，语义不变。
    """
    if _is_geometry_version(project):
        # C423：1.2.0 **不**交给 1.1.0 的 `_new_version_problem`
        problem = _geometry_problem(dict(project))
        if problem is not None:
            return [md.Diagnostic("$", problem)]
        return validate_document(project.get("document"))
    if _is_new_version(project):
        # C372 `QA-M029-KIND01`：本入口只接受规则工程信封
        problem = md._new_version_problem(dict(project), md.RULES_PROJECT_FORMAT)
        if problem is not None:
            return [md.Diagnostic("$", problem)]
        # C372 `QA-M029-DOC01`：外层通过**不等于**内层合法。1.1.0 也要按内层自报的
        # 作者版本跑 `validate_document`（作者版本、flows 等语义检查），
        # 否则 `schemaVersion="bogus"`、`flows="bad"` 会被当成合法保存。
        return validate_document(project.get("document"))
    if not isinstance(project, Mapping):
        return [md.Diagnostic("$", "规则工程必须是对象")]
    diagnostics = _formal_diagnostics(
        _validator(RULES_PROJECT_SCHEMA).iter_errors(dict(project)))
    if diagnostics:
        return diagnostics
    imports = project.get("materialImports") or []
    if not isinstance(imports, list):
        return [md.Diagnostic("$.materialImports", "materialImports 必须是数组")]
    # importId 唯一
    seen: dict[str, int] = {}
    for index, snapshot in enumerate(imports):
        if not isinstance(snapshot, Mapping):
            continue
        key = str(snapshot.get("importId"))
        if key in seen:
            diagnostics.append(md.Diagnostic(
                f"$.materialImports[{index}].importId",
                f"importId 与第 {seen[key]} 项重复：{key}"))
        else:
            seen[key] = index
    if diagnostics:
        return diagnostics
    for index, snapshot in enumerate(imports):
        diagnostics.extend(validate_snapshot(
            snapshot, f"$.materialImports[{index}]", _project_version(project)))
    if diagnostics:
        return diagnostics
    diagnostics.extend(validate_document(project.get("document")))
    return diagnostics


# ── 读 / 存 ─────────────────────────────────────────────────────────────
def read_rules_project(text: str) -> md.ReadResult:
    """从**文本**读规则工程：严格 JSON → 有界数 → 完整校验。

    M029：`1.1.0` 先按十进制词法读（保留原字面值），再用已发布校验器核，
    最后转成可无损往返的 JSON 值；其它版本走原路径。
    """
    if not isinstance(text, str):
        return md.ReadResult(None, [md.Diagnostic("$", "输入必须是文本")])
    try:
        raw = json.loads(text, object_pairs_hook=md._strict_pairs,
                         parse_constant=md._reject_constant)
    except ValueError as error:
        return md.ReadResult(None, [md.Diagnostic("$", f"JSON 不合法：{error}")])
    if isinstance(raw, dict) and raw.get("formatVersion") == GEOMETRY_FORMAT_VERSION:
        return _read_geometry_version(text)
    if isinstance(raw, dict) and raw.get("formatVersion") == md.NEW_FORMAT_VERSION:
        return _read_new_version(text)
    # _check_bounded 是**抛 ValueError**、不是返回列表（C358 READ01 原例2）。
    try:
        md._check_bounded(raw)
    except ValueError as error:
        return md.ReadResult(None, [md.Diagnostic("$", str(error))])
    problems = validate_rules_project(raw)
    if problems:
        return md.ReadResult(None, problems)
    return md.ReadResult(raw, [])


def _read_new_version(text: str) -> md.ReadResult:
    """1.1.0：十进制词法 → 已发布校验器 → 转 JSON 值。"""
    from . import decimal_numbers
    try:
        document = decimal_numbers.read_json(text)
    except decimal_numbers.DecimalLexemeError as error:
        return md.ReadResult(None, [md.Diagnostic("$", str(error))])
    if not isinstance(document, dict):
        return md.ReadResult(None, [md.Diagnostic("$", "顶层必须是对象")])
    problem = md._new_version_problem(document, md.RULES_PROJECT_FORMAT)
    if problem is not None:
        return md.ReadResult(None, [md.Diagnostic("$", problem)])
    # C372 `QA-M029-DOC01`：外层通过不等于内层合法。1.1.0 也要按内层自报的
    # 作者版本跑 `validate_document`，否则 `schemaVersion="bogus"`、`flows="bad"`
    # 会被读成合法工程。
    inner = validate_document(document.get("document"))
    if inner:
        return md.ReadResult(None, inner)
    return md.ReadResult(md._to_json_values(document), [])


def _read_geometry_version(text: str) -> md.ReadResult:
    """1.2.0：校验器的 `read_json`（原始十进制词法）→ `validate` → 转 JSON 值。

    内层仍走 `validate_document(document["document"])`（C372 `QA-M029-DOC01`：
    外层通过不等于内层合法）。
    """
    module = _geometry_validator()
    if module is None:
        return md.ReadResult(None, [md.Diagnostic(
            "$", "找不到已发布的 1.2.0 校验器")])
    try:
        document = module.read_json(text)
    except Exception as error:       # noqa: BLE001 - 词法错误原样报
        return md.ReadResult(None, [md.Diagnostic("$", str(error))])
    if not isinstance(document, dict):
        return md.ReadResult(None, [md.Diagnostic("$", "顶层必须是对象")])
    actual = document.get("format")
    if actual != md.RULES_PROJECT_FORMAT:
        return md.ReadResult(None, [md.Diagnostic(
            "$", f"这不是 {md.RULES_PROJECT_FORMAT}"
                 f"（文件声明的 format 是 {actual!r}）；请用对应的窗口打开")])
    try:
        module.validate(document)
    except Exception as error:       # noqa: BLE001 - schema/几何错误
        return md.ReadResult(None, [md.Diagnostic("$", str(error))])
    inner = validate_document(document.get("document"))
    if inner:
        return md.ReadResult(None, inner)
    return md.ReadResult(md._to_json_values(document), [])


def _final_candidate_problem(project: Mapping[str, Any]) -> str | None:
    """写盘前的**有界值**检查，口径按工程自报的 `formatVersion` 与读入口对齐。

    返回 `None` 表示可以写；否则返回一句定位到出错路径的说明。

    - `1.1.0`：走 `decimal_numbers`（只放行命名面字号的小数），与 `_read_new_version` 同口径；
    - 其它版本（含 `1.0.0`）：走 `md._check_bounded`，与 `read_rules_project` 同口径。

    冻结契约不放宽——这里只是把**读**的判据前移到**写**，避免写出一个自己读不回的文件。
    """
    if not isinstance(project, Mapping):
        return None
    if project.get("formatVersion") == GEOMETRY_FORMAT_VERSION:
        # 与 `_read_geometry_version` **同一判据**（C423 第 2 点）
        return _geometry_problem(dict(project))
    if project.get("formatVersion") == md.NEW_FORMAT_VERSION:
        from . import decimal_numbers
        # 与 `_read_new_version` 同一条路：先按十进制词法过一遍（保留原字面值、
        # 只放行命名面字号），再转成 JSON 值。写盘时等价于"这份文本读得回来吗"。
        try:
            text = json.dumps(project, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as error:
            return f"无法序列化：{error}"
        try:
            document = decimal_numbers.read_json(text)
        except decimal_numbers.DecimalLexemeError as error:
            return str(error)
        if not isinstance(document, dict):
            return "顶层必须是对象"
        return md._new_version_problem(document, md.RULES_PROJECT_FORMAT)
    try:
        md._check_bounded(project)
    except ValueError as error:
        return str(error)
    return None


def save_rules_project(project: Mapping[str, Any], path: str | Path,
                       writer=None) -> md.SaveResult:
    """原子保存：**先校验 → 再写临时文件 → 成功才换**。

    失败时磁盘与内存都不变（`_qsavefile_write` 负责原子换名）。
    """
    problems = validate_rules_project(project)
    if problems:
        return md.SaveResult(False, problems)
    # B417-L `QA-M030-GEOMETRY01`：**写盘前必须用与读同一套口径**再看一遍最终候选。
    # 读入口 1.0.0 走 `md._check_bounded`（拒小数/超界整数/孤立代理项），读入口 1.1.0
    # 走 `decimal_numbers`（只放行 `body.appearance…style.fontSize` 的小数）。
    # 写入口以前只跑 `validate_rules_project`，于是 1.0.0 下 `x=10.5` 能存进磁盘、
    # 读回来却报 `不接受小数（10.5）`——写出一个自己读不回的文件，还覆盖了原目标文件。
    # 注意**按版本分流**：把 1.0.0 的口径无差别套到 1.1.0 上，会误拒合法的字号小数。
    stopped = _final_candidate_problem(project)
    if stopped is not None:
        return md.SaveResult(False, [md.Diagnostic("$", stopped)])
    try:
        text = json.dumps(project, ensure_ascii=False, indent=2, allow_nan=False)
    except (TypeError, ValueError) as error:
        return md.SaveResult(False, [md.Diagnostic("$", f"无法序列化：{error}")])
    target = Path(path)
    if writer is None:
        writer = md._qsavefile_write
    # `_qsavefile_write` 返回 **(bool, message)**，不是单个 bool。
    # 之前这里直接把元组当开关，非空元组恒真 → 写失败也报成功（实测抓到的真缺陷）。
    outcome = writer(target, text)
    if isinstance(outcome, tuple):
        ok, message = outcome
    else:                                    # 兼容只返回 bool 的注入 writer
        ok, message = bool(outcome), ""
    if not ok:
        return md.SaveResult(False, [md.Diagnostic(
            "$file", f"写盘失败（旧文件保留）：{message or '临时文件未能换名'}")])
    return md.SaveResult(True, [], target)


# ── 物料快照导入（单槽）────────────────────────────────────────────────
class ImportOutcome:
    """一次导入的结果。`status` 便于窗口层给不同提示。"""

    __slots__ = ("project", "diagnostics", "status", "snapshot")

    def __init__(self, project, diagnostics, status: str, snapshot=None) -> None:
        self.project = project
        self.diagnostics = diagnostics
        self.status = status          # "imported" / "unchanged" / "rejected"
        self.snapshot = snapshot

    @property
    def ok(self) -> bool:
        return self.status in ("imported", "updated", "unchanged")

    @property
    def changed(self) -> bool:
        return self.status in ("imported", "updated")


def save_geometry_copy(project: Mapping[str, Any],
                       source_path: str | Path | None,
                       target_path: str | Path) -> md.EditResult:
    """把 1.0.0 / 1.1.0 的**合法**工程另存成 1.2.0（只换外层 `formatVersion`）。

    C424 第 2 点：

    - 只对 `1.0.0`、`1.1.0` 的合法工程生效；已是 1.2.0 或其它版本**明确拒绝**；
    - **只换外层 `formatVersion`**，文档与快照原样；不改内层、不动冻结文件；
    - `source_path` 可为 `None`/空串（表示还没落盘）；
    - **已有源拒绝同一路径**——`source_path == target_path` 时报错，
      作者选新路径后才写（旧版文件不原地升版）；
    - 走 `save_rules_project`（原子保存 + 写前同口径检查），**失败保原件**；
    - 成功返回新包（窗口据此采用），失败只给诊断。
    """
    if not isinstance(project, Mapping):
        return md.EditResult(None, [md.Diagnostic("$", "工程必须是对象")])
    version = project.get("formatVersion")
    if version == GEOMETRY_FORMAT_VERSION:
        return md.EditResult(None, [md.Diagnostic(
            f"$.formatVersion",
            f"这已经是 {GEOMETRY_FORMAT_VERSION}，不需要另存升版")])
    if version not in ("1.0.0", "1.1.0"):
        return md.EditResult(None, [md.Diagnostic(
            f"$.formatVersion",
            f"只支持把 1.0.0 / 1.1.0 另存为 {GEOMETRY_FORMAT_VERSION}，"
            f"当前是 {version!r}")])
    # 源工程本身必须是合法的（不然升版只会把问题带过去）
    problems = validate_rules_project(project)
    if problems:
        return md.EditResult(None, problems)
    # C426 `QA-M030-UPGRADE01`：还要过**写入口径**（有界值检查）。
    # 1.0.0 的 `x=10.5` 能过结构校验，但读/写都拒绝它；v1 在这里漏了这一步，
    # 于是把一份"自己读不回"的工程升成 1.2.0 写出去。与 `save_rules_project`
    # 的失败分支同形：带 `Diagnostic` 返回、**不写目标**。
    stopped = _final_candidate_problem(project)
    if stopped is not None:
        return md.EditResult(None, [md.Diagnostic("$", stopped)])

    target = Path(target_path)
    if source_path:
        try:
            same = Path(source_path).resolve() == target.resolve()
        except OSError:
            same = False
        if same:
            return md.EditResult(None, [md.Diagnostic(
                "$.targetPath",
                "目标路径与源文件相同；旧版文件不原地升版，请选一个新路径")])

    candidate = dict(project)
    candidate["formatVersion"] = GEOMETRY_FORMAT_VERSION
    saved = save_rules_project(candidate, target)
    if not saved.ok:
        # `save_rules_project` 失败时磁盘不动，这里把诊断原样交回
        return md.EditResult(None, list(saved.diagnostics or []),
                             {"targetPath": str(target)})
    return md.EditResult(candidate, [],
                         {"targetPath": str(target),
                          "fromVersion": version,
                          "toVersion": GEOMETRY_FORMAT_VERSION})


def _dependency_lists(package: Mapping[str, Any]) -> dict[str, list]:
    dependencies = package.get("dependencies") or {}
    if not isinstance(dependencies, Mapping):
        return {}
    return {key: list(dependencies.get(key) or [])
            for key in ("methods", "markers", "events", "definitions")}


def build_snapshot(package: Mapping[str, Any],
                   import_id: str | None = None) -> dict[str, Any]:
    """把物料包投影成快照（只含冻结 schema 列出的键）。"""
    dependencies = _dependency_lists(package)
    return {
        "packageId": package.get("packageId"),
        "revision": package.get("revision"),
        "materials": md._deep_copy(package.get("materials") or []),
        "assets": md._deep_copy(package.get("assets") or []),
        "files": md._deep_copy(package.get("files") or []),
        "dependencies": {key: dependencies.get(key, [])
                         for key in ("methods", "markers", "events", "definitions")},
        "importId": import_id or str(uuid.uuid4()),
        "contentDigest": md.identity_of(package),
    }


def import_material_snapshot(project: Mapping[str, Any],
                             material_text: str) -> ImportOutcome:
    """显式导入**一个**物料包快照。**失败一律保旧工程**。

    首片只支持空槽导入一个包：
    - 同 `packageId` + `revision` + `contentDigest` 重复导入 → **无操作**，保 `importId`；
    - 同版本但内容不同 / 回退 → 拒；
    - 较新 revision → 引导到「更新物料快照」，**不假成功、不覆盖**；
    - 已有另一个不同的包 → 提示首片单槽边界，保旧。
    """
    frozen = md._deep_copy(project)

    def reject(problems, status="rejected") -> ImportOutcome:
        return ImportOutcome(frozen, list(problems), status)

    # ① 物料包自身必须完整合法（含真实素材解码）
    read = md.read_material_package(material_text)
    if not read.ok:
        return reject(read.diagnostics)
    package = read.package
    # ② 四个依赖数组非空 → 本片明确不支持（仅限制**新导入**入口）
    dependencies = _dependency_lists(package)
    filled = [key for key, values in dependencies.items() if values]
    if filled:
        return reject([md.Diagnostic(
            "$.dependencies",
            "不支持导入含未接依赖的包（非空：" + "、".join(filled) + "）")])

    snapshot = build_snapshot(package)
    problems = validate_snapshot(snapshot, "$.materialImports[0]", _project_version(frozen))
    if problems:
        return reject(problems)

    imports = list(frozen.get("materialImports") or [])
    # ③ 首片单槽：已有另一个不同的包 → 保旧
    if imports:
        existing = imports[0]
        same_package = (str(existing.get("packageId")) == str(snapshot["packageId"]))
        if not same_package:
            return reject([md.Diagnostic(
                "$.materialImports",
                f"每个工程只支持导入一个物料包。请打开原物料包「{existing.get('packageId')}」，"
                "添加物料并「另存下一版」，再回到这里选中原包，点「更新物料快照」。")])
        same_revision = existing.get("revision") == snapshot["revision"]
        same_digest = str(existing.get("contentDigest")) == str(snapshot["contentDigest"])
        if same_revision and same_digest:
            # 完全相同 → 无操作，**保 importId**
            return ImportOutcome(frozen, [], "unchanged", existing)
        if same_revision and not same_digest:
            return reject([md.Diagnostic(
                "$.materialImports[0].contentDigest",
                "同版本同 packageId 但内容不同：不做隐式替换")])
        if isinstance(snapshot["revision"], int) \
                and isinstance(existing.get("revision"), int) \
                and snapshot["revision"] > existing["revision"]:
            return reject([md.Diagnostic(
                "$.materialImports[0].revision",
                f"检测到较新版本（{existing.get('revision')} → {snapshot['revision']}）："
                "请选中原包，点「更新物料快照」并选择这个文件。")])
        return reject([md.Diagnostic(
            "$.materialImports[0].revision",
            f"版本回退（{existing.get('revision')} → {snapshot['revision']}）：不接受")])

    # ④ 空槽 → 装入
    candidate = md._deep_copy(frozen)
    candidate["materialImports"] = [snapshot]
    problems = validate_rules_project(candidate)
    if problems:
        return reject(problems)
    return ImportOutcome(candidate, [], "imported", snapshot)


def _record_signature(record: Any) -> str:
    """一条记录的完整深值签名（用于"逐项相同"的判定）。"""
    return json.dumps(record, sort_keys=True, ensure_ascii=False)


def _index_records(items: Any, key: str) -> dict[str, Any]:
    index: dict[str, Any] = {}
    for one in items or []:
        if isinstance(one, Mapping):
            index[str(one.get(key))] = one
    return index


def _ordered_keys(items: Any, key: str) -> list[str]:
    return [str(one.get(key)) for one in (items or [])
            if isinstance(one, Mapping)]


def _diff_section(old_items: Any, new_items: Any,
                  key: str) -> dict[str, Any]:
    """按 **id** 建索引，比较**完整记录**（不是只比摘要）。

    返回 added/removed/changed（key 列表）与 orderChanged。
    """
    old_index = _index_records(old_items, key)
    new_index = _index_records(new_items, key)
    added = sorted(set(new_index) - set(old_index))
    removed = sorted(set(old_index) - set(new_index))
    changed = sorted(
        one for one in set(old_index) & set(new_index)
        if _record_signature(old_index[one]) != _record_signature(new_index[one]))
    old_order = _ordered_keys(old_items, key)
    new_order = _ordered_keys(new_items, key)
    order_changed = (old_order != new_order
                     and set(old_order) == set(new_order)
                     and not added and not removed and not changed)
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "orderChanged": order_changed,
        "oldIndex": old_index,
        "newIndex": new_index,
    }


def _snapshot_diff(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    """两个快照之间的只读改动摘要（供窗口确认框显示）。

    **素材与文件都按完整记录深值比较**，不只比 `contentDigest` ——
    `packagePath`/`mediaType` 这类合法元数据变化也必须算改动
    （C361 `QA-N2B-UPDATE-PREVIEW01`：只改素材路径时摘要曾误报"没有逐项改动"）。
    """
    materials = _diff_section(old.get("materials"), new.get("materials"), "id")
    assets = _diff_section(old.get("assets"), new.get("assets"), "assetId")
    files = _diff_section(old.get("files"), new.get("files"), "packagePath")

    # 素材路径/媒体类型的具体变化（old→new），便于作者直观看"换到哪了"
    asset_moves = []
    for asset_id in assets["changed"]:
        before = assets["oldIndex"][asset_id]
        after = assets["newIndex"][asset_id]
        asset_moves.append({
            "assetId": asset_id,
            "from": before.get("packagePath"),
            "to": after.get("packagePath"),
            "mediaTypeFrom": before.get("mediaType"),
            "mediaTypeTo": after.get("mediaType"),
            "digestChanged": (str(before.get("contentDigest"))
                              != str(after.get("contentDigest"))),
        })
    summary = {
        "materialsAdded": materials["added"],
        "materialsRemoved": materials["removed"],
        "materialsChanged": materials["changed"],
        "assetsAdded": assets["added"],
        "assetsRemoved": assets["removed"],
        "assetsChanged": assets["changed"],
        "filesAdded": files["added"],
        "filesRemoved": files["removed"],
        "filesChanged": files["changed"],
        "assetMoves": asset_moves,
        "orderChanged": {
            "materials": materials["orderChanged"],
            "assets": assets["orderChanged"],
            "files": files["orderChanged"],
        },
    }
    any_item_change = any(summary[key] for key in (
        "materialsAdded", "materialsRemoved", "materialsChanged",
        "assetsAdded", "assetsRemoved", "assetsChanged",
        "filesAdded", "filesRemoved", "filesChanged"))
    any_order_change = any(summary["orderChanged"].values())
    summary["itemsChanged"] = any_item_change
    summary["orderOnly"] = any_order_change and not any_item_change
    # 逐项记录与顺序都没变 → 内容未变（可能只是 revision 抬高）
    summary["contentUnchanged"] = not any_item_change and not any_order_change
    summary["digestChanged"] = (str(old.get("contentDigest"))
                                != str(new.get("contentDigest")))
    return {**summary,
            "oldAssets": assets["oldIndex"],
            "newAssets": assets["newIndex"]}


def update_material_snapshot(project: Mapping[str, Any], import_id: str,
                             material_text: str) -> ImportOutcome:
    """按**完整 importId** 原子更新**一个**物料快照。

    与 `import_material_snapshot` 的区别：这里允许 revision **升高**（那是真版本更新），
    但只替换选中的那个槽，其他槽/顺序/`document` 原值一律不动。
    **失败一律返回原工程副本**。
    """
    frozen = md._deep_copy(project)

    def reject(problems) -> ImportOutcome:
        return ImportOutcome(frozen, list(problems), "rejected")

    # ① 旧工程自身必须合法
    problems = validate_rules_project(project)
    if problems:
        return reject([md.Diagnostic("$", "当前规则工程不合法：" + str(problems[0]))])

    # ② 按 importId 找到**且仅找到**一个槽
    imports = list(frozen.get("materialImports") or [])
    matches = [index for index, one in enumerate(imports)
               if isinstance(one, Mapping)
               and str(one.get("importId")) == str(import_id)]
    if len(matches) != 1:
        return reject([md.Diagnostic(
            "$.materialImports",
            f"没有按 importId 唯一定位到快照槽（匹配 {len(matches)} 个）：{import_id}")])
    target_index = matches[0]
    old_snapshot = imports[target_index]
    slot_path = f"$.materialImports[{target_index}]"

    # ③ 选中旧槽若还有未解析依赖 → 本批明确拒更新（保留读取/保存能力）
    old_dependencies = _dependency_lists({"dependencies":
                                         old_snapshot.get("dependencies")})
    old_filled = [key for key, values in old_dependencies.items() if values]
    if old_filled:
        return reject([md.Diagnostic(
            f"{slot_path}.dependencies",
            "选中快照含尚未解析的依赖（" + "、".join(old_filled)
            + "），本片不支持更新它；工程仍可读取与保存")])

    # ④ 候选物料包：严格解析 + 正式校验 + 真实解码
    read = md.read_material_package(material_text)
    if not read.ok:
        return reject(read.diagnostics)
    package = read.package
    candidate_dependencies = _dependency_lists(package)
    filled = [key for key, values in candidate_dependencies.items() if values]
    if filled:
        return reject([md.Diagnostic(
            "$.dependencies",
            "不支持导入含未接依赖的包（非空：" + "、".join(filled) + "）")])

    # ⑤ 构造候选快照：**沿用旧 importId**，其余取候选完整原值
    candidate = build_snapshot(package, import_id=str(old_snapshot.get("importId")))
    problems = validate_snapshot(candidate, slot_path, _project_version(project))
    if problems:
        return reject(problems)

    # ⑥ 身份门：packageId 必须与选中槽一致
    if str(candidate.get("packageId")) != str(old_snapshot.get("packageId")):
        return reject([md.Diagnostic(
            f"{slot_path}.packageId",
            f"候选包的 packageId（{candidate.get('packageId')}）与选中槽"
            f"（{old_snapshot.get('packageId')}）不一致")])

    # ⑦ 版本门
    old_revision = old_snapshot.get("revision")
    new_revision = candidate.get("revision")
    same_digest = (str(candidate.get("contentDigest"))
                   == str(old_snapshot.get("contentDigest")))
    if isinstance(old_revision, int) and isinstance(new_revision, int):
        if new_revision < old_revision:
            return reject([md.Diagnostic(
                f"{slot_path}.revision",
                f"版本回退（{old_revision} → {new_revision}）：不接受")])
        if new_revision == old_revision:
            if same_digest:
                return ImportOutcome(frozen, [], "unchanged", old_snapshot)
            return reject([md.Diagnostic(
                f"{slot_path}.contentDigest",
                "同 revision 但内容不同：不做隐式替换")])
        # 更高 revision：**即使 digest 相同也是真版本更新**，不能判成无操作

    # ⑧ 只替换选中槽
    new_imports = list(imports)
    new_imports[target_index] = candidate
    updated = md._deep_copy(frozen)
    updated["materialImports"] = new_imports
    problems = validate_rules_project(updated)
    if problems:
        return reject(problems)
    return ImportOutcome(updated, [], "updated", candidate)


# ── 信封构造 ────────────────────────────────────────────────────────────
def read_seed_document() -> dict[str, Any]:
    """读内置种子并**深拷贝**（每次新建都从干净副本开始）。"""
    return md._deep_copy(
        json.loads(RULES_SEED_PATH.read_text(encoding="utf-8")))


def new_rules_project(package_id: str | None = None) -> dict[str, Any]:
    """从内置种子新建规则工程（作者**无需手写 JSON**）。

    `package_id` 只替换 `document.packageId`，其余原文不重建；
    传 None 则保种子默认值。
    """
    document = read_seed_document()
    if package_id is not None:
        if not isinstance(package_id, str) or not package_id.strip():
            raise ValueError("packageId 必须是非空、无空白的字符串")
        document["packageId"] = package_id
    return empty_rules_project(document)


def empty_rules_project(document: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "format": RULES_FORMAT,
        "formatVersion": RULES_FORMAT_VERSION,
        "document": md._deep_copy(document),
        "materialImports": [],
    }
