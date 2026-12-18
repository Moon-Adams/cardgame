"""纯物料文件模型：读取 / 校验 / 写回 / 导入图片 / 原子保存。

设计约束（来自 `packages/contracts/schema/native-author/1.0.0/README.md`）：

- **复用** B 发布的 `validate.py`（schema + 语义 + 内容摘要），不复制成更宽松的校验器；
- JSON 重复键、非有限值、分数、超出 ±(2^53−1) 的整数、孤立代理项**一律拒绝**；
- 路径必须是相对正斜杠路径（禁空段/点段/反斜杠/冒号/绝对路径）；
- base64 严格标准字母表与补位，且重编码必须相同；
- `assets` 与 `files` 按**完整路径**精确关联，媒体类型与 SHA-256 必须一致；
- 图片**必须真实解码**（QImageReader），签名检查**不等于**可解码；
- 未知 `body` 字段以 JSON 原值保留；顶层/固定结构的未知键拒绝；
- 保存走 `QSaveFile`：验证失败 / 解码失败 / 替换失败**都保旧文件**。

本模块不导入 QtWidgets，可在无界面环境（模型测试）单独使用；
只有 `import_image` 需要 QtGui（为了真实解码）。
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

# ── 定位并加载 B 发布的正式校验器（只读复用，不修改）──────────────────────
_CONTRACT_DIR = (
    Path(__file__).resolve().parents[2]
    / "packages" / "contracts" / "schema" / "native-author" / "1.0.0"
)

MEDIA_TYPES = ("image/png", "image/jpeg")
SAFE_INTEGER = 9007199254740991

MATERIAL_PACKAGE_FORMAT = "cardgame-material-package"
MATERIAL_PACKAGE_VERSION = "1.0.0"
RULES_PROJECT_FORMAT = "cardgame-rules-project"
SUPPORTED_FORMATS = (MATERIAL_PACKAGE_FORMAT, RULES_PROJECT_FORMAT)
# M029：只有这一个版本按十进制词法读字号；其它版本一行不改。
NEW_FORMAT_VERSION = "1.1.0"


class ContractUnavailable(RuntimeError):
    """正式契约（validate.py / schema）不可用。"""


def _load_contract_validator():
    """按路径加载 B 的 validate.py，返回其模块对象。"""
    path = _CONTRACT_DIR / "validate.py"
    if not path.exists():
        raise ContractUnavailable(f"找不到正式校验器：{path}")
    spec = importlib.util.spec_from_file_location("native_author_contract_validate", path)
    if spec is None or spec.loader is None:
        raise ContractUnavailable(f"无法加载正式校验器：{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_CONTRACT = None


def contract():
    """惰性加载并缓存正式校验器。"""
    global _CONTRACT
    if _CONTRACT is None:
        _CONTRACT = _load_contract_validator()
    return _CONTRACT


# ── 诊断 ───────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Diagnostic:
    path: str
    message: str

    def __str__(self) -> str:  # 便于窗口直接显示
        return f"{self.path}: {self.message}" if self.path else self.message


@dataclass
class ReadResult:
    package: dict[str, Any] | None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    text: str = ""

    @property
    def ok(self) -> bool:
        return self.package is not None and not self.diagnostics


@dataclass
class EditResult:
    package: dict[str, Any] | None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.package is not None and not self.diagnostics


@dataclass
class SaveResult:
    ok: bool
    diagnostics: list[Diagnostic] = field(default_factory=list)
    path: Path | None = None


# ── 严格 JSON 解析（重复键 / 非有限 / 分数 / 有界整数）────────────────────
def _strict_pairs(pairs):
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError(f"duplicate JSON key: {key}")
        seen[key] = value
    return seen


def _reject_constant(token: str):
    raise ValueError(f"nonfinite number: {token}")


def _check_bounded(value: Any, path: str = "$") -> None:
    """有界 JSON：拒分数、超界整数、孤立代理项、非 JSON 值。"""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, str):
        try:
            value.encode("utf-8", "strict")
        except UnicodeEncodeError as error:
            raise ValueError(f"{path}: 字符串含孤立代理项（{error}）") from error
        return
    if isinstance(value, int):
        if abs(value) > SAFE_INTEGER:
            raise ValueError(f"{path}: 整数超出 ±(2^53-1)")
        return
    if isinstance(value, float):
        # 契约：N2a 边界内**拒绝**小数，连 1.0 也不静默转成整数
        raise ValueError(f"{path}: 不接受小数（{value!r}）")
    if isinstance(value, (list, tuple)):
        for index, one in enumerate(value):
            _check_bounded(one, f"{path}[{index}]")
        return
    if isinstance(value, Mapping):
        for key, one in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{path}: 对象键必须是字符串")
            _check_bounded(key, f"{path}.<key>")
            _check_bounded(one, f"{path}.{key}")
        return
    raise ValueError(f"{path}: 非 JSON 值（{type(value).__name__}）")


# ── 读取 / 校验 / 写回 ────────────────────────────────────────────────────
def validate_material_package(package: Any) -> list[Diagnostic]:
    """对**已解析对象**做结构与语义校验（复用正式契约 + 有界 JSON）。

    C372 `QA-M029-SNAPSHOT01`：v1 无条件走 1.0.0 契约，于是 1.1.0 工程里合法带
    字号 `12.5` 的快照在导入时被判"不接受小数"。现在按 `formatVersion` 分派：
    1.1.0 用**已发布**的 1.1.0 校验器，其余仍走原契约。
    """
    diagnostics: list[Diagnostic] = []
    # 1.1.0 的字号是**合法小数**：`_check_bounded` 的有界规则会拒它，所以版本分支
    # 必须先走（已发布 1.1.0 校验器自带十进制词法与结构检查）。
    if isinstance(package, Mapping) and \
            package.get("formatVersion") == NEW_FORMAT_VERSION:
        problem = _new_version_problem(package, MATERIAL_PACKAGE_FORMAT)
        if problem is not None:
            diagnostics.append(Diagnostic("$", problem))
        return diagnostics
    try:
        _check_bounded(package)
    except ValueError as error:
        diagnostics.append(Diagnostic("$", str(error)))
        return diagnostics
    module = contract()
    try:
        module.package(package)
    except Exception as error:  # 契约内部用 ValueError 报错
        message = str(error)
        diagnostics.append(Diagnostic("$", message))
        return diagnostics
    # 契约未覆盖、但 README 明确要求的一项：base64 必须"重编码相同"
    # （正式 package() 已查 `validate=True` + 重编码相等，这里只补提示位）
    return diagnostics


def validate_against_schema(obj: Any) -> list[Diagnostic]:
    """按 format 选择 schema 做结构校验（官方 schema，不改动）。"""
    diagnostics: list[Diagnostic] = []
    if not isinstance(obj, Mapping):
        return [Diagnostic("$", "顶层必须是对象")]
    fmt = obj.get("format")
    schema_names = {
        MATERIAL_PACKAGE_FORMAT: "material-package.schema.json",
        RULES_PROJECT_FORMAT: "rules-project.schema.json",
    }
    schema_name = schema_names.get(fmt)
    if schema_name is None:
        return [Diagnostic("$.format", f"未知格式：{fmt!r}（支持 "
                           f"{'、'.join(SUPPORTED_FORMATS)}）")]
    try:
        from jsonschema import Draft202012Validator, FormatChecker
    except ImportError as error:  # pragma: no cover
        return [Diagnostic("$", f"缺少 jsonschema：{error}")]
    schema_path = _CONTRACT_DIR / schema_name
    if not schema_path.exists():
        return [Diagnostic("$", f"缺少 schema 文件：{schema_path}")]
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    for error in validator.iter_errors(obj):
        location = "$." + ".".join(str(one) for one in error.absolute_path) if error.absolute_path else "$"
        diagnostics.append(Diagnostic(location, error.message))
        if len(diagnostics) >= 20:
            break
    return diagnostics


def identity_of(package: Mapping[str, Any]) -> str:
    """内容摘要（完全用 B 的 `identity()`，不自己实现第二套）。

    M029：**1.1.0 走新数值约定**（字号按无指数十进制、去尾零写进摘要），
    1.0.0 保持原摘要算法不变。
    """
    if package.get("formatVersion") == NEW_FORMAT_VERSION:
        from . import decimal_numbers
        try:
            return decimal_numbers.material_content_digest(dict(package))
        except decimal_numbers.DecimalLexemeError as error:
            raise ValueError(str(error)) from error
    return contract().identity(package)


def read_material_package(text: str) -> ReadResult:
    """解析 + schema + 语义三层校验；任一层失败都**不返回半成品**。

    M029：按 `formatVersion` 分派——
    - `1.1.0`：先按**十进制词法**读（保留原字面值），用**已发布**的
      `1.1.0/validate.py` 校验（含字号往返与快照摘要），再转成可无损往返的
      JSON 值（字号由 `Decimal` 转 `float`；往返已由校验保证）。
    - 其它（含 `1.0.0`）：沿用原路径，语义与摘要都不变。
    """
    diagnostics: list[Diagnostic] = []
    if not isinstance(text, str) or text.strip() == "":
        return ReadResult(None, [Diagnostic("$", "文件是空的")])
    try:
        obj = json.loads(text, object_pairs_hook=_strict_pairs,
                         parse_constant=_reject_constant)
    except ValueError as error:
        return ReadResult(None, [Diagnostic("$", f"JSON 不合法：{error}")])
    if not isinstance(obj, dict):
        return ReadResult(None, [Diagnostic("$", "顶层必须是对象")])
    if obj.get("format") == "cardgame-rules-project":
        return ReadResult(None, [Diagnostic("$.format",
            "选中的是规则工程。请在规则编辑器中打开它，或选择由物料编辑器保存的物料包。")])
    if obj.get("formatVersion") == NEW_FORMAT_VERSION:
        return _read_new_version(text)
    try:
        _check_bounded(obj)
    except ValueError as error:
        return ReadResult(None, [Diagnostic("$", str(error))])
    diagnostics.extend(validate_against_schema(obj))
    if not diagnostics:
        diagnostics.extend(validate_material_package(obj))
    if diagnostics:
        return ReadResult(None, diagnostics)
    return ReadResult(obj, [], text)


def _read_new_version(text: str) -> ReadResult:
    """1.1.0：十进制词法校验 → 已发布校验器 → 转成 JSON 值。"""
    from . import decimal_numbers
    try:
        document = decimal_numbers.read_json(text)
    except decimal_numbers.DecimalLexemeError as error:
        return ReadResult(None, [Diagnostic("$", str(error))])
    if not isinstance(document, dict):
        return ReadResult(None, [Diagnostic("$", "顶层必须是对象")])
    problem = _new_version_problem(document, MATERIAL_PACKAGE_FORMAT)
    if problem is not None:
        return ReadResult(None, [Diagnostic("$", problem)])
    return ReadResult(_to_json_values(document), [], text)


def _new_version_problem(document: Mapping[str, Any],
                         expected_format: str | None = None) -> str | None:
    """用**已发布**的 1.1.0 校验器核一遍；返回错误文本或 None。

    先跑一遍本项目的字号检查，好让作者看到**点号路径**；
    已发布校验器负责其余结构、摘要与图片约定。

    C372 `QA-M029-KIND01`：共享校验器"支持两种文件"只说明文件能被**某个**入口接受。
    各入口要自己核**期望的信封类型**，否则规则窗口能打开物料包、物料窗口能打开
    规则工程，保存时还会覆盖对方的原文件。
    """
    from . import decimal_numbers
    if expected_format is not None:
        actual = document.get("format")
        if actual != expected_format:
            return (f"这不是 {expected_format}（文件声明的 format 是 {actual!r}）；"
                    f"请用对应的窗口打开")
    try:
        decimal_numbers.check_fonts(dict(document))
    except decimal_numbers.DecimalLexemeError as error:
        return str(error)
    module = _new_version_validator()
    if module is None:
        return "找不到已发布的 1.1.0 校验器"
    try:
        module.validate(document)
    except ValueError as error:
        return str(error)
    except TypeError as error:          # schema 校验对 Decimal 的类型判断
        return f"1.1.0 校验器拒绝该值：{error}"
    return None


_NEW_VALIDATOR: list = []


def _new_version_validator():
    """加载 `packages/contracts/schema/native-author/1.1.0/validate.py`（只读复用）。"""
    if _NEW_VALIDATOR:
        return _NEW_VALIDATOR[0]
    module = None
    try:
        import importlib.util
        here = Path(__file__).resolve()
        for parent in here.parents:
            candidate = (parent / "packages" / "contracts" / "schema"
                         / "native-author" / "1.1.0" / "validate.py")
            if candidate.exists():
                spec = importlib.util.spec_from_file_location(
                    "native_author_110_validator", candidate)
                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                break
    except Exception:
        module = None
    _NEW_VALIDATOR.append(module)
    return module


def _to_json_values(node):
    """把 `Decimal` 转成可无损往返的 JSON 值（校验已保证往返相等）。"""
    from decimal import Decimal
    if isinstance(node, Decimal):
        return float(node)
    if isinstance(node, dict):
        return {key: _to_json_values(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_to_json_values(one) for one in node]
    return node


def write_material_package(package: Mapping[str, Any]) -> str:
    """序列化前**先验证**；验证不过就抛错（调用方据此保旧文件）。

    M029：`1.1.0` 用**已发布**的 1.1.0 校验器（含字号往返与快照摘要），
    其它版本沿用原校验，输出字节与语义都不变。
    """
    if package.get("formatVersion") == NEW_FORMAT_VERSION:
        problem = _new_version_problem(package, MATERIAL_PACKAGE_FORMAT)
        if problem is not None:
            raise ValueError(problem)
        return json.dumps(package, ensure_ascii=False, indent=2,
                          sort_keys=False) + "\n"
    problems = validate_against_schema(package)
    if not problems:
        problems = validate_material_package(package)
    if problems:
        raise ValueError("；".join(str(one) for one in problems))
    return json.dumps(package, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


# ── 图片导入（真实解码；原字节；精确 assetId/路径/类型/SHA）───────────────
_ASSET_PATH_RE = re.compile(r"^[^\\/:]+(?:/[^\\/:]+)*$")


def suggest_package_path(asset_id: str, media_type: str) -> str:
    """给出默认包内路径：`assets/<assetId>.<png|jpg>`（相对正斜杠）。"""
    extension = "png" if media_type == "image/png" else "jpg"
    safe = re.sub(r"[^A-Za-z0-9._-]", "-", asset_id).strip("-") or "asset"
    return f"assets/{safe}.{extension}"


def read_image_bytes(path: str | Path, decode=None) -> tuple[bytes, str] | tuple[None, list[Diagnostic]]:
    """读取图片**原字节**并用**真实解码器**确认可解码。

    `decode` 可注入（测试用）；默认用 PySide6 的 QImageReader。
    返回 `(bytes, media_type)` 或 `(None, diagnostics)`。
    """
    file_path = Path(path)
    try:
        raw = file_path.read_bytes()
    except OSError as error:
        return None, [Diagnostic("$image", f"读不到文件：{error}")]
    media_type = None
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        media_type = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        media_type = "image/jpeg"
    else:
        return None, [Diagnostic("$image", "不是 PNG 或 JPEG（魔数不符）")]
    if decode is None:
        decode = qt_decode
    ok, detail = decode(raw, media_type)
    if not ok:
        return None, [Diagnostic("$image", f"图片无法解码：{detail}")]
    return raw, media_type


def qt_decode(raw: bytes, media_type: str) -> tuple[bool, str]:
    """用 QImageReader 做**真实解码**（不是签名检查）。"""
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtGui import QImageReader
    except ImportError as error:  # pragma: no cover
        return False, f"Qt 不可用：{error}"
    payload = QByteArray(raw)
    buffer = QBuffer(payload)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.setDecideFormatFromContent(True)
    image = reader.read()
    if image.isNull():
        return False, reader.errorString() or "无法读取图像数据"
    if image.width() <= 0 or image.height() <= 0:
        return False, "图像尺寸非法"
    return True, f"{image.width()}x{image.height()}"


def import_image(package: Mapping[str, Any], asset_id: str,
                 path: str | Path, package_path: str | None = None,
                 decode=None) -> EditResult:
    """把本地图片加入物料包：**原字节**写入，声明 assetId/path/mediaType/SHA。

    失败时**不**改动传入的包（返回 `package=None`，调用方保留旧模型）。
    """
    diagnostics: list[Diagnostic] = []
    asset_key = (asset_id or "").strip()
    if asset_key == "":
        return EditResult(None, [Diagnostic("$.assets.assetId", "assetId 必填")])
    existing_ids = {one.get("assetId") for one in package.get("assets", []) or []}
    if asset_key in existing_ids:
        return EditResult(None, [Diagnostic("$.assets.assetId",
                                           f"assetId 已存在：{asset_key}")])
    got = read_image_bytes(path, decode=decode)
    if got[0] is None:
        return EditResult(None, got[1])  # type: ignore[arg-type]
    raw, media_type = got  # type: ignore[misc]
    target = package_path or suggest_package_path(asset_key, media_type)
    if not _ASSET_PATH_RE.match(target):
        return EditResult(None, [Diagnostic("$.files.packagePath",
                                           f"包内路径不合法：{target}（相对正斜杠）")])
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    candidate = json.loads(json.dumps(package))  # 深拷贝，避免污染旧模型
    files = candidate.setdefault("files", [])
    if any(one.get("packagePath") == target for one in files):
        return EditResult(None, [Diagnostic("$.files.packagePath",
                                           f"包内路径已存在：{target}")])
    files.append({
        "packagePath": target,
        "mediaType": media_type,
        "contentDigest": digest,
        "dataBase64": base64.b64encode(raw).decode("ascii"),
    })
    candidate.setdefault("assets", []).append({
        "assetId": asset_key,
        "packagePath": target,
        "mediaType": media_type,
        "contentDigest": digest,
    })
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {"assetId": asset_key, "packagePath": target,
                                      "mediaType": media_type, "contentDigest": digest,
                                      "bytes": len(raw)})


# ── 原子保存 ───────────────────────────────────────────────────────────────
def save_material_package(package: Mapping[str, Any], path: str | Path,
                          writer=None) -> SaveResult:
    """先完整验证 + 序列化，再用 QSaveFile 原子替换。

    任一环节失败都**保旧文件**；`writer` 可注入（测试用）。
    """
    try:
        text = write_material_package(package)
    except ValueError as error:
        return SaveResult(False, [Diagnostic("$", f"未通过校验，未写盘：{error}")])
    target = Path(path)
    if writer is None:
        writer = _qsavefile_write
    ok, message = writer(target, text)
    if not ok:
        return SaveResult(False, [Diagnostic("$file", f"写盘失败（旧文件保留）：{message}")])
    return SaveResult(True, [], target)


def _qsavefile_write(target: Path, text: str) -> tuple[bool, str]:
    """QSaveFile：写临时文件后 commit；失败不动原文件。"""
    try:
        from PySide6.QtCore import QSaveFile, QIODevice
    except ImportError as error:  # pragma: no cover
        return False, f"Qt 不可用：{error}"
    save_file = QSaveFile(str(target))
    if not save_file.open(QIODevice.OpenModeFlag.WriteOnly):
        return False, save_file.errorString()
    payload = text.encode("utf-8")
    written = save_file.write(payload)
    if written != len(payload):
        save_file.cancelWriting()
        return False, save_file.errorString() or "写入不完整"
    if not save_file.commit():
        return False, save_file.errorString() or "commit 失败"
    return True, "ok"


# ── 编辑辅助（窗口用；都要"改前深拷贝、失败不改原对象"）───────────────────
def _deep_copy(package: Mapping[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(package))


def find_material(package: Mapping[str, Any], material_id: str) -> dict[str, Any] | None:
    for one in package.get("materials", []) or []:
        if one.get("id") == material_id:
            return one
    return None


def add_card_material(package: Mapping[str, Any], material_id: str) -> EditResult:
    """新增一个**卡牌**物料（只用 `cardAttributes`，不写 materialKind）。"""
    material_key = (material_id or "").strip()
    if material_key == "":
        return EditResult(None, [Diagnostic("$.materials.id", "物料 ID 必填")])
    if find_material(package, material_key) is not None:
        return EditResult(None, [Diagnostic("$.materials.id",
                                           f"物料 ID 已存在：{material_key}")])
    candidate = _deep_copy(package)
    candidate.setdefault("materials", []).append({
        "id": material_key,
        "kind": "material",
        "body": {"cardAttributes": {}},
    })
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {"materialId": material_key})


def _editable_number(declaration):
    """快捷编辑只处理已有初值的普通整数。派生和空值声明原样展示。"""
    return (isinstance(declaration, Mapping) and declaration.get("type") == "integer"
            and declaration.get("source") != "derived" and type(declaration.get("default")) is int)


def integer_fields(package: Mapping[str, Any], material_id: str) -> list[str]:
    """列出该物料下**整数字段**（本片唯一可编辑类型）。"""
    material = find_material(package, material_id)
    if material is None:
        return []
    attributes = (material.get("body") or {}).get("cardAttributes") or {}
    return sorted(name for name, decl in attributes.items()
                  if _editable_number(decl))


def readonly_fields(package: Mapping[str, Any], material_id: str) -> list[tuple[str, str]]:
    """其余类型：返回 (字段名, 类型) 供窗口**只读展示**。"""
    material = find_material(package, material_id)
    if material is None:
        return []
    attributes = (material.get("body") or {}).get("cardAttributes") or {}
    out: list[tuple[str, str]] = []
    for name in sorted(attributes):
        decl = attributes[name]
        kind = str(decl.get("type") or "?") if isinstance(decl, Mapping) else "?"
        if not _editable_number(decl):
            out.append((name, kind))
    return out


def parse_integer_text(text: str, path: str = "$") -> tuple[int | None, list[Diagnostic]]:
    """把作者输入的文本严格解析成整数（**新建**与**改值**共用同一套规则）。

    拒绝：空/空白、`true`/`false`、小数、科学计数、非数字、超出 ±(2^53-1)。
    """
    raw = "" if text is None else str(text).strip()
    if raw == "":
        return None, [Diagnostic(path, "不能为空")]
    if raw.lower() in ("true", "false"):
        return None, [Diagnostic(path, "布尔值不能当整数")]
    if not re.fullmatch(r"[+-]?\d+", raw):
        return None, [Diagnostic(path, f"不是整数：{raw!r}")]
    value = int(raw)
    if abs(value) > SAFE_INTEGER:
        return None, [Diagnostic(path, "整数超出 ±(2^53-1)")]
    return value, []


def add_integer_field(package: Mapping[str, Any], material_id: str,
                      field_name: str, text: str) -> EditResult:
    """在一个**卡模板**上新增整数字段。

    纪律：
    - 只新增 `{type: "integer", default: <int>}`，**不触碰**其他声明（含 `source`/`null`）；
    - 字段名非空、不与该模板已有字段重名；
    - 失败**原子**：返回 `package=None`，调用方保留旧模型与输入。
    """
    name = (field_name or "").strip()
    if name == "":
        return EditResult(None, [Diagnostic("$.cardAttributes", "字段名必填")])
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return EditResult(None, [Diagnostic("$.cardAttributes",
                                           f"字段名只能用字母/数字/下划线且不以数字开头：{name!r}")])
    material = find_material(package, material_id)
    if material is None:
        return EditResult(None, [Diagnostic("$.materials", f"没有物料 {material_id}")])
    body = material.get("body") or {}
    attributes = body.get("cardAttributes")
    if attributes is None:
        attributes = {}
    if not isinstance(attributes, Mapping):
        return EditResult(None, [Diagnostic(f"$.materials.{material_id}.cardAttributes",
                                           "cardAttributes 不是对象")])
    if name in attributes:
        return EditResult(None, [Diagnostic(f"$.materials.{material_id}.cardAttributes.{name}",
                                           f"字段已存在：{name}（改值请用编辑，不要新建）")])
    value, problems = parse_integer_text(
        text, f"$.materials.{material_id}.cardAttributes.{name}.default")
    if problems:
        return EditResult(None, problems)
    candidate = _deep_copy(package)
    target = find_material(candidate, material_id)
    target_body = target.setdefault("body", {})
    target_attributes = target_body.setdefault("cardAttributes", {})
    target_attributes[name] = {"type": "integer", "default": value}
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {"field": name, "value": value})


def set_integer_default(package: Mapping[str, Any], material_id: str,
                        field_name: str, text: str) -> EditResult:
    """设置**已有**整数字段的默认值（新建走 `add_integer_field`）。

    与新建共用 `parse_integer_text`：同一个"什么算合法整数"只写一处。
    """
    material = find_material(package, material_id)
    if material is None:
        return EditResult(None, [Diagnostic("$.materials", f"没有物料 {material_id}")])
    attributes = (material.get("body") or {}).get("cardAttributes") or {}
    declaration = attributes.get(field_name)
    if not isinstance(declaration, Mapping) or declaration.get("type") != "integer":
        return EditResult(None, [Diagnostic(f"$.materials.{material_id}.{field_name}",
                                           "不是整数字段（本片只允许改整数）")])
    if not _editable_number(declaration):
        return EditResult(None, [Diagnostic(f"$.materials.{material_id}.{field_name}",
                                            "自动计算或未设初值的属性只读")])
    value, problems = parse_integer_text(
        text, f"$.materials.{material_id}.{field_name}.default")
    if problems:
        return EditResult(None, problems)
    candidate = _deep_copy(package)
    target = find_material(candidate, material_id)
    target["body"]["cardAttributes"][field_name] = {**declaration, "default": value}
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {"field": field_name, "value": value})


# ── 枚举字段与「一次多项字段变更」（自定义制牌表复用）────────────────────
# 契约：枚举写 {"type": "enum", "enumValues": [非空不重复字符串], "default": 成员}。
# 决定（B 已批准，见 batch-ready.md）：保枚举次序与原字符串；不 trim、不去重；
# 空字符串禁止；单卡与批量**共用**同一校验。

def parse_enum_field(choices: list[str], value: str,
                     path: str = "$") -> tuple[dict[str, Any] | None, list[Diagnostic]]:
    """校验一组枚举值与选中的成员，返回可写入的声明片段。

    拒绝：成员（choices）为空 / 含空串 / 含重复 / value 不在成员里。
    **不**静默去重、**不** trim、**不**替作者选首项。
    """
    problems: list[Diagnostic] = []
    if not isinstance(choices, (list, tuple)) or len(choices) == 0:
        return None, [Diagnostic(f"{path}.enumValues", "枚举成员不能为空")]
    cleaned: list[str] = []
    seen: set[str] = set()
    for index, one in enumerate(choices):
        if not isinstance(one, str):
            problems.append(Diagnostic(f"{path}.enumValues[{index}]", "枚举成员必须是字符串"))
            continue
        if one == "":
            problems.append(Diagnostic(f"{path}.enumValues[{index}]", "枚举成员不能是空字符串"))
            continue
        if one in seen:
            problems.append(Diagnostic(f"{path}.enumValues[{index}]",
                                       f"枚举成员重复：{one}（不自动去重）"))
            continue
        seen.add(one)
        cleaned.append(one)          # 保原序、保原字符串
    if problems:
        return None, problems
    if not isinstance(value, str) or value == "":
        return None, [Diagnostic(f"{path}.default", "枚举默认值必填（不会自动选首项）")]
    if value not in seen:
        return None, [Diagnostic(f"{path}.default",
                                 f"枚举默认值 {value!r} 不在成员 {cleaned!r} 中")]
    return {"type": "enum", "enumValues": cleaned, "default": value}, []


# ── 类型化字段（bool / 有限集合 / match self 引用）────────────────────────
# 契约来源：rules-v1/0.2.6 的 CardField/CardValue；本批文件仍是 native-author/1.0.0。
#
# 本批**可写**：bool 原生 true/false；bounded_set 的 integer/bool/enum 成员；
#             refKind=match 的 ref（唯一非空合法值 `self`）及对应 ref 集合。
# 本批**只读保真**：其余 refKind（player/region/flow/card/map/pawn/site_piece/
#             die/marker/resource/location/real_state）、显式 null、source=derived、
#             未知声明 —— 一律不改不删，也不因"没有规则/开局上下文"拒其文件。
#
# 纪律：bool 用 `type(value) is bool`（不能用 True==1）；整数明确排 bool；
#       集合按"类型 + 值"判唯一（1 与 True 不算同一个），并保持输入顺序；
#       `[]` 与缺字段不同，`false` 与 `0` 不同。

class _Unset:
    """区分"没传参"与"传了 None"（None 在本片是只读旧值，不是编辑入口）。"""

    def __repr__(self) -> str:                     # pragma: no cover - 调试用
        return "<unset>"


_UNSET_VALUE = _Unset()

TYPED_SET_ITEM_TYPES = ("integer", "bool", "enum")
WRITABLE_REF_KINDS = ("match",)
MATCH_SELF = "self"


def _is_bool(value: Any) -> bool:
    return type(value) is bool


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not _is_bool(value)


def _typed_value_key(value: Any) -> tuple[str, Any]:
    """唯一性判据：按**类型+值**，避免 True 与 1 互相冒充。"""
    if _is_bool(value):
        return ("bool", value)
    if _is_int(value):
        return ("integer", value)
    if isinstance(value, str):
        return ("string", value)
    if value is None:
        return ("null", None)
    if isinstance(value, list):
        return ("list", json.dumps(value, sort_keys=True, ensure_ascii=False))
    if isinstance(value, Mapping):
        return ("object", json.dumps(dict(value), sort_keys=True, ensure_ascii=False))
    return (type(value).__name__, repr(value))


def validate_typed_default(declaration: Mapping[str, Any], value: Any,
                           path: str = "$") -> list[Diagnostic]:
    """校验"声明 + 值"是否自洽（本批允许的类型 + 已有整数/枚举）。

    只判本批语义；容器结构仍由 `validate_material_package` 负责。
    """
    diagnostics: list[Diagnostic] = []
    if not isinstance(declaration, Mapping):
        return [Diagnostic(path, "声明不是对象")]
    field_type = str(declaration.get("type") or "")

    if field_type == "bool":
        if not _is_bool(value):
            diagnostics.append(Diagnostic(
                path, f"bool 字段的值必须是原生 true/false（收到 {type(value).__name__}）"))
        return diagnostics

    if field_type == "integer":
        if not _is_int(value):
            diagnostics.append(Diagnostic(path, "integer 字段的值必须是整数（bool 不算整数）"))
            return diagnostics
        low = declaration.get("integerMin")
        high = declaration.get("integerMax")
        if _is_int(low) and value < low:
            diagnostics.append(Diagnostic(path, f"低于 integerMin {low}"))
        if _is_int(high) and value > high:
            diagnostics.append(Diagnostic(path, f"高于 integerMax {high}"))
        return diagnostics

    if field_type == "enum":
        members = declaration.get("enumValues")
        if not isinstance(members, list) or not members:
            return [Diagnostic(path, "enum 字段缺少 enumValues")]
        if not isinstance(value, str):
            diagnostics.append(Diagnostic(path, "enum 字段的值必须是字符串"))
        elif value not in members:
            diagnostics.append(Diagnostic(path, f"值 {value!r} 不在 enumValues 里"))
        return diagnostics

    if field_type == "ref":
        ref_kind = str(declaration.get("refKind") or "")
        if ref_kind in WRITABLE_REF_KINDS:
            if value != MATCH_SELF:
                diagnostics.append(Diagnostic(
                    path, f"match 引用本片只接受 {MATCH_SELF!r}（不接受任意 materialId）"))
            return diagnostics
        diagnostics.append(Diagnostic(
            path, f"refKind={ref_kind!r} 本片只读（等上游生产者接入）"))
        return diagnostics

    if field_type == "bounded_set":
        diagnostics.extend(_validate_set(declaration, value, path))
        return diagnostics

    if field_type == "derived":
        return [Diagnostic(path, "derived 字段只读")]
    return [Diagnostic(path, f"本片不认识/不开放的字段类型：{field_type!r}")]


def _validate_set(declaration: Mapping[str, Any], value: Any,
                  path: str) -> list[Diagnostic]:
    """bounded_set：原生数组、成员类型、容量、唯一性。"""
    diagnostics: list[Diagnostic] = []
    item_type = str(declaration.get("itemType") or "")
    if not isinstance(value, list):
        return [Diagnostic(path, "bounded_set 的值必须是原生数组（[] 表示空集合）")]
    if item_type not in TYPED_SET_ITEM_TYPES:
        if item_type == "ref":
            ref_kind = str(declaration.get("refKind") or "")
            if ref_kind not in WRITABLE_REF_KINDS:
                return [Diagnostic(
                    path, f"refKind={ref_kind!r} 的引用集合本片只读")]
        else:
            return [Diagnostic(path, f"本片不开放 itemType={item_type!r} 的集合")]

    # enum 集合：**先核域本身**，再看默认值。
    # default=[] 不能跳过域合法性（C355 原例：空域/重复域都无诊断）。
    if item_type == "enum":
        domain = declaration.get("enumValues")
        if not isinstance(domain, list) or not domain:
            return [Diagnostic(path, "enum 集合必须给出非空 enumValues")]
        seen_members: set[str] = set()
        for index, member in enumerate(domain):
            if not isinstance(member, str) or member == "":
                return [Diagnostic(f"{path}.enumValues[{index}]",
                                   "enumValues 的每项必须是非空字符串")]
            if member in seen_members:
                return [Diagnostic(f"{path}.enumValues[{index}]",
                                   f"enumValues 有重复成员：{member!r}")]
            seen_members.add(member)

    max_count = declaration.get("maxCount")
    min_count = declaration.get("minCount")
    if not _is_int(max_count):
        return [Diagnostic(path, "集合缺少明确 maxCount（本片要求必填）")]
    if max_count < 0:
        diagnostics.append(Diagnostic(path, "maxCount 不能为负"))
    if min_count is not None:
        if not _is_int(min_count) or min_count < 0:
            diagnostics.append(Diagnostic(path, "minCount 必须是非负整数"))
        elif min_count > max_count:
            diagnostics.append(Diagnostic(
                path, f"minCount {min_count} 大于 maxCount {max_count}"))
    if len(value) > max_count:
        diagnostics.append(Diagnostic(
            path, f"成员数 {len(value)} 超过 maxCount {max_count}"))
    if _is_int(min_count) and len(value) < min_count:
        diagnostics.append(Diagnostic(
            path, f"成员数 {len(value)} 少于 minCount {min_count}"))
    if diagnostics:
        return diagnostics

    members = declaration.get("enumValues")
    seen: dict[tuple[str, Any], int] = {}
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if item_type == "bool":
            if not _is_bool(item):
                diagnostics.append(Diagnostic(item_path, "成员必须是原生 true/false"))
                continue
        elif item_type == "integer":
            if not _is_int(item):
                diagnostics.append(Diagnostic(item_path, "成员必须是整数（bool 不算）"))
                continue
        elif item_type == "enum":
            if not isinstance(item, str):
                diagnostics.append(Diagnostic(item_path, "成员必须是字符串"))
                continue
            if isinstance(members, list) and members and item not in members:
                diagnostics.append(Diagnostic(item_path, f"成员 {item!r} 不在 enumValues 里"))
                continue
        elif item_type == "ref":
            if item != MATCH_SELF:
                diagnostics.append(Diagnostic(
                    item_path, f"match 引用集合本片只接受 {MATCH_SELF!r}"))
                continue
        key = _typed_value_key(item)
        if key in seen:
            diagnostics.append(Diagnostic(
                item_path, f"成员重复（与第 {seen[key]} 项相同，按类型+值判重）"))
            continue
        seen[key] = index
    return diagnostics


def typed_declaration_for(field_type: str, *, item_type: str | None = None,
                          enum_values: Sequence[str] | None = None,
                          min_count: int | None = None,
                          max_count: int | None = None,
                          ref_kind: str | None = None) -> dict[str, Any]:
    """按本批规则**构造**一份新声明（不含 default）。"""
    declaration: dict[str, Any] = {"type": field_type}
    if field_type == "bounded_set":
        if item_type is not None:
            declaration["itemType"] = item_type
        if max_count is not None:
            declaration["maxCount"] = max_count
        if min_count is not None:
            declaration["minCount"] = min_count
        if item_type == "enum" and enum_values:
            declaration["enumValues"] = [str(one) for one in enum_values]
        if item_type == "ref" and ref_kind:
            declaration["refKind"] = ref_kind
    elif field_type == "ref" and ref_kind:
        declaration["refKind"] = ref_kind
    elif field_type == "enum" and enum_values:
        declaration["enumValues"] = [str(one) for one in enum_values]
    return declaration


@dataclass(frozen=True)
class FieldChange:
    """一次字段变更：add / set / remove。

    - add：新增属性，拒重名；integer 用 integer_text，enum 用 enum_values + enum_value。
    - set：改**已有**属性的值，核类型一致，保留其它元数据；不借它改类型。
    - remove：明确删除该属性（**不写 null**）。
    """
    operation: str                 # "add" | "set" | "remove"
    name: str
    type: str = ""                 # integer/enum/bool/ref/bounded_set（remove 时忽略）
    integer_text: str = ""         # add/set 且 type=integer
    enum_values: tuple[str, ...] = ()
    enum_value: str = ""
    # 本批新增：原生类型值（bool / 集合 / match ref 用），
    # 用哨兵区分"没传"与"传了 None"（None 在本片是合法的只读旧值，不是编辑入口）
    typed_value: Any = _UNSET_VALUE
    # 明确要改的**声明**项（集合容量/枚举域/itemType 等）；只做本片开放的几项
    declaration_patch: Mapping[str, Any] | None = None
    # 明确要**删除**的声明键（本片只允许 minCount）。
    # 只省略 patch 键并不等于删除 —— 合并后旧键还在（C355 实证）。
    declaration_remove_keys: tuple[str, ...] = ()


def _apply_one_change(candidate: dict[str, Any], material_id: str,
                      change: FieldChange) -> list[Diagnostic]:
    """在**副本**上落地一条变更；返回诊断（空 = 成功）。

    可编辑范围（本批）：`integer` / `enum` / `bool` / `bounded_set`（integer/bool/enum
    成员，或 refKind=match 的 self 集合）/ `ref`（只限 refKind=match，值只能是 self）。
    `derived`、`source=derived`、其余 `refKind`、显式 null、未知声明：**只读**
    —— 改值/删除都拒（保留原声明与元数据）。
    """
    material = find_material(candidate, material_id)
    if material is None:
        return [Diagnostic("$.materials", f"没有物料 {material_id}")]
    body = material.setdefault("body", {})
    attributes = body.get("cardAttributes")
    if attributes is None:
        attributes = {}
        body["cardAttributes"] = attributes
    if not isinstance(attributes, dict):
        return [Diagnostic(f"$.materials.{material_id}.cardAttributes",
                           "cardAttributes 不是对象")]
    path = f"$.materials.{material_id}.cardAttributes.{change.name}"
    name = change.name
    existing = attributes.get(name)

    # ── 只读门：derived / source=derived / 未开放 refKind / 未知类型 ──────
    if isinstance(existing, Mapping):
        existing_type = str(existing.get("type") or "")
        existing_source = str(existing.get("source") or "")
        if existing_type == "derived" or existing_source == "derived":
            return [Diagnostic(path, "derived 属性只读（本片不改派生来源）")]
        if existing_type == "ref":
            ref_kind = str(existing.get("refKind") or "")
            if ref_kind not in WRITABLE_REF_KINDS:
                return [Diagnostic(
                    path, f"refKind={ref_kind!r} 本片只读（等上游生产者接入）")]
        elif existing_type == "bounded_set" and str(existing.get("itemType") or "") == "ref":
            ref_kind = str(existing.get("refKind") or "")
            if ref_kind not in WRITABLE_REF_KINDS:
                return [Diagnostic(
                    path, f"refKind={ref_kind!r} 的引用集合本片只读")]
        elif existing_type not in ("integer", "enum", "bool", "bounded_set"):
            return [Diagnostic(
                path, f"{existing_type!r} 属性本片只读（只开放 integer/enum/bool/"
                       "bounded_set/match 引用）")]
        # 既有显式 null：本片**整字段只读**（改值和删除都拒）。
        # nullable 能力要按 refKind 单列，不能在这里顺手放开。
        if "default" in existing and existing.get("default") is None:
            return [Diagnostic(path,
                               "该字段当前是显式 null，本片只读（nullable 后续按 refKind 单列）")]

    if change.operation == "remove":
        if name not in attributes:
            return [Diagnostic(path, f"没有该属性可删除：{name}")]
        if isinstance(existing, Mapping):
            existing_type = str(existing.get("type") or "")
            existing_source = str(existing.get("source") or "")
            if existing_type == "derived" or existing_source == "derived":
                return [Diagnostic(path, "derived 属性只读，不能删除")]
            if existing_type == "ref" and str(existing.get("refKind") or "")                     not in WRITABLE_REF_KINDS:
                return [Diagnostic(path, f"refKind={existing.get('refKind')!r} 本片只读，不能删除")]
            if existing_type == "bounded_set"                     and str(existing.get("itemType") or "") == "ref"                     and str(existing.get("refKind") or "") not in WRITABLE_REF_KINDS:
                return [Diagnostic(path, f"refKind={existing.get('refKind')!r} 的引用集合本片只读")]
        del attributes[name]
        return []

    if change.operation not in ("add", "set"):
        return [Diagnostic(path, f"未知操作：{change.operation!r}")]
    if change.operation == "add" and existing is not None:
        return [Diagnostic(path, f"属性已存在：{name}（改值请用 set）")]
    if change.operation == "set" and existing is None:
        return [Diagnostic(path, f"属性不存在：{name}（新增请用 add）")]

    base = dict(existing) if isinstance(existing, Mapping) else {}
    if change.operation == "set":
        if str(base.get("type") or "") != change.type:
            return [Diagnostic(
                path, f"类型不符：已有 {base.get('type')!r}，本次 {change.type!r}"
                      "（类型变更不借 set 实现）")]

    # ── 合并声明补丁（只允许本片开放的几项） ─────────────────────────────
    declaration = dict(base)
    if change.operation == "add":
        declaration = {"type": change.type}
        if change.type == "ref" and change.declaration_patch:
            declaration.update({k: v for k, v in change.declaration_patch.items()
                                if k == "refKind"})
    patch = change.declaration_patch or {}
    # set 只能改**容量/枚举域**这类可编辑项；itemType/refKind 属于身份，
    # 不许借 declaration_patch 悄悄换掉（细则第 1 步明确要求核其不变）。
    immutable = ("itemType", "refKind") if change.operation == "set" else ()
    for key, value in patch.items():
        if key not in ("itemType", "maxCount", "minCount", "enumValues", "refKind"):
            return [Diagnostic(f"{path}.{key}", f"本片不开放修改声明项：{key!r}")]
        if key in immutable and key in base and base.get(key) != value:
            return [Diagnostic(
                f"{path}.{key}",
                f"{key} 不随 set 变更（已有 {base.get(key)!r}，本次 {value!r}）")]
        declaration[key] = value

    # ── 解析值 ───────────────────────────────────────────────────────────
    value: Any = _UNSET_VALUE
    if change.typed_value is not _UNSET_VALUE:
        value = change.typed_value
    elif change.type == "integer":
        parsed, problems = parse_integer_text(change.integer_text, f"{path}.default")
        if problems:
            return problems
        value = parsed
    elif change.type == "enum":
        # 只要作者**明确给了**成员列表（add 或 set 都算），就按它收窄/设定域；
        # 没给才沿用基线域。以前 set 传了 enum_values 会被忽略，
        # 于是'缩域到不含默认值'也被放过（既有回归抓到）。
        explicit = patch.get("enumValues")
        if explicit is None and change.enum_values:
            explicit = list(change.enum_values)
        if explicit is not None:
            declaration["enumValues"] = [str(one) for one in explicit]
        resolved, problems = parse_enum_field(
            list(declaration.get("enumValues") or []), change.enum_value, path)
        if problems:
            return problems
        declaration.update(resolved)
        value = resolved.get("default")

    if value is _UNSET_VALUE:
        return [Diagnostic(f"{path}.default",
                           f"{change.type} 字段需要明确的值（本片不从空输入推 null）")]

    # 明确的声明键删除（本片只允许 minCount）
    for key in (change.declaration_remove_keys or ()):
        if key != "minCount":
            return [Diagnostic(f"{path}.{key}",
                               f"本片只允许显式删除 minCount（收到 {key!r}）")]
        declaration.pop("minCount", None)

    declaration.pop("default", None)
    problems = validate_typed_default({**declaration, "default": value},
                                      value, f"{path}.default")
    if problems:
        return problems

    # 收紧域/容量后，**既存 resets** 必须仍合法：不相容整次拒并定位，
    # 不静默删除或改写作者的 resets（C355 第 1 步）。
    resets = declaration.get("resets")
    if isinstance(resets, Mapping):
        for reset_key, reset_value in resets.items():
            reset_problems = validate_typed_default(
                declaration, reset_value, f"{path}.resets.{reset_key}")
            if reset_problems:
                return [Diagnostic(
                    f"{path}.resets.{reset_key}",
                    f"resets[{reset_key!r}] 与收紧后的声明不相容：明细见同批诊断")]
                + reset_problems

    attributes[name] = {**declaration, "default": value}
    return []


def apply_card_field_changes(package: Mapping[str, Any], material_id: str,
                             changes: list[FieldChange]) -> EditResult:
    """**原子**落地一组字段变更（add/set/remove 任意组合）。

    全部检查通过才返回候选；任一失败返回 `package=None`，
    调用方保留旧模型与作者输入。未触碰的 source/null/derived/扩展字段原样保留。
    """
    if not changes:
        return EditResult(_deep_copy(package), [], {"changes": 0})
    names = [one.name for one in changes]
    duplicated = sorted({one for one in names if names.count(one) > 1})
    if duplicated:
        return EditResult(None, [Diagnostic("$", f"同一批里重复出现字段：{duplicated!r}")])
    candidate = _deep_copy(package)
    diagnostics: list[Diagnostic] = []
    for change in changes:
        if not isinstance(change.name, str) or change.name.strip() == "":
            diagnostics.append(Diagnostic("$.cardAttributes", "字段名必填"))
            continue
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", change.name):
            diagnostics.append(Diagnostic(f"$.cardAttributes.{change.name}",
                                          "字段名只能用字母/数字/下划线且不以数字开头"))
            continue
        diagnostics.extend(_apply_one_change(candidate, material_id, change))
    if diagnostics:
        return EditResult(None, diagnostics)
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {"changes": len(changes)})


def add_form(package: Mapping[str, Any], material_id: str, form_id: str) -> EditResult:
    """给物料新增一个**具名**牌面形态（formId 稳定、唯一）。"""
    key = (form_id or "").strip()
    if key == "":
        return EditResult(None, [Diagnostic("$.appearance.forms.formId", "formId 必填")])
    material = find_material(package, material_id)
    if material is None:
        return EditResult(None, [Diagnostic("$.materials", f"没有物料 {material_id}")])
    body = material.get("body") or {}
    appearance = body.get("appearance") or {}
    forms = appearance.get("forms", [])
    if any(one.get("formId") == key for one in forms):
        return EditResult(None, [Diagnostic("$.appearance.forms.formId",
                                           f"formId 已存在：{key}")])
    candidate = _deep_copy(package)
    target = find_material(candidate, material_id)
    target_body = target.setdefault("body", {})
    target_appearance = target_body.setdefault("appearance",
                                               {"version": "1.0.0", "forms": []})
    target_appearance.setdefault("forms", []).append({"formId": key, "faces": []})
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {"formId": key})


def add_face(package: Mapping[str, Any], material_id: str, form_id: str,
             face_id: str) -> EditResult:
    """在同一 formId 下新增**具名**牌面（faceId 在该 form 内唯一）。"""
    key = (face_id or "").strip()
    if key == "":
        return EditResult(None, [Diagnostic("$.appearance.faces.faceId", "faceId 必填")])
    material = find_material(package, material_id)
    if material is None:
        return EditResult(None, [Diagnostic("$.materials", f"没有物料 {material_id}")])
    forms = ((material.get("body") or {}).get("appearance") or {}).get("forms") or []
    form = next((one for one in forms if one.get("formId") == form_id), None)
    if form is None:
        return EditResult(None, [Diagnostic("$.appearance.forms",
                                           f"没有 formId={form_id}")])
    if any(one.get("faceId") == key for one in form.get("faces") or []):
        return EditResult(None, [Diagnostic("$.appearance.faces.faceId",
                                           f"faceId 已存在：{key}")])
    candidate = _deep_copy(package)
    target = find_material(candidate, material_id)
    target_form = next(one for one in target["body"]["appearance"]["forms"]
                       if one.get("formId") == form_id)
    target_form.setdefault("faces", []).append({"faceId": key, "style": {}})
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {"formId": form_id, "faceId": key})


def bind_face_image(package: Mapping[str, Any], material_id: str, form_id: str,
                    face_id: str, asset_id: str) -> EditResult:
    """把**已声明**的 assetId 绑到指定牌面（身份 formId/faceId 不变）。"""
    material = find_material(package, material_id)
    if material is None:
        return EditResult(None, [Diagnostic("$.materials", f"没有物料 {material_id}")])
    declared = {one.get("assetId") for one in package.get("assets", []) or []}
    if asset_id not in declared:
        return EditResult(None, [Diagnostic("$.appearance",
                                           f"assetId 未声明：{asset_id}")])
    forms = ((material.get("body") or {}).get("appearance") or {}).get("forms") or []
    form = next((one for one in forms if one.get("formId") == form_id), None)
    if form is None:
        return EditResult(None, [Diagnostic("$.appearance.forms", f"没有 formId={form_id}")])
    if not any(one.get("faceId") == face_id for one in form.get("faces") or []):
        return EditResult(None, [Diagnostic("$.appearance.faces", f"没有 faceId={face_id}")])
    candidate = _deep_copy(package)
    target = find_material(candidate, material_id)
    target_form = next(one for one in target["body"]["appearance"]["forms"]
                       if one.get("formId") == form_id)
    target_face = next(one for one in target_form["faces"] if one.get("faceId") == face_id)
    target_face.setdefault("style", {})["imageAssetId"] = asset_id
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {"formId": form_id, "faceId": face_id,
                                      "assetId": asset_id})


# ── 命名牌面样式（六字段，精确目标 + 显式字段补丁）──────────────────────
# 契约：`editor-material-appearance/1.0.0` 的 `style` 对象，载体是
#       `material.body.appearance.forms[].faces[].style`。
# 六字段：text / color / backgroundColor / fontSize / shape / imageAssetId。
#
# 本片边界（B 已批准）：
# - `text` 允许**多行**与**空字符串**，原样不 trim；"清除文字"是另一个明确动作（删键）。
# - `color` / `backgroundColor` 必须是 `#RRGGBB`，**原样保大小写**。
# - `fontSize` 只接受**正安全整数**逻辑像素：零/负/小数/非有限值**具名拒绝**，
#   **不取整、不改契约**（native-author/1.0.0 的 validate.py 拒全部 float）。
# - `shape` 只能是 rectangle / ellipse。
# - `imageAssetId` 必须指向本包 `assets` 里已存在、且 `files` 里**可解码**的素材。
# - 未知 style 字段、其他 face/form、body 扩展一律**原样保留**；
#   绝不用"显示默认值"重建整个 style。

FACE_STYLE_KEYS = ("text", "color", "backgroundColor", "fontSize", "shape",
                   "imageAssetId")
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
SHAPES = ("rectangle", "ellipse")


def _face_target(package: Mapping[str, Any], material_id: str, form_id: str,
                 face_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None,
                                        list[Diagnostic]]:
    """定位 `(face对象, style对象)`；失败返回诊断。"""
    material = find_material(package, material_id)
    if material is None:
        return None, None, [Diagnostic("$.materials", f"没有物料 {material_id}")]
    body = material.get("body") or {}
    appearance = body.get("appearance")
    if not isinstance(appearance, Mapping):
        return None, None, [Diagnostic(
            f"$.materials.{material_id}.body.appearance", "该物料还没有 appearance")]
    forms = appearance.get("forms")
    if not isinstance(forms, list):
        return None, None, [Diagnostic(
            f"$.materials.{material_id}.body.appearance.forms", "forms 不是数组")]
    form = next((one for one in forms
                 if isinstance(one, Mapping) and str(one.get("formId")) == form_id), None)
    if form is None:
        return None, None, [Diagnostic(
            f"$.materials.{material_id}.body.appearance.forms",
            f"没有 formId={form_id}")]
    faces = form.get("faces")
    if not isinstance(faces, list):
        return None, None, [Diagnostic(
            f"$.materials.{material_id}.body.appearance.forms.{form_id}.faces",
            "faces 不是数组")]
    face = next((one for one in faces
                 if isinstance(one, Mapping) and str(one.get("faceId")) == face_id), None)
    if face is None:
        return None, None, [Diagnostic(
            f"$.materials.{material_id}.body.appearance.forms.{form_id}.faces",
            f"没有 faceId={face_id}")]
    style = face.get("style")
    if not isinstance(style, Mapping):
        return None, None, [Diagnostic(
            f"$.materials.{material_id}.body.appearance.forms.{form_id}"
            f".faces.{face_id}.style", "style 不是对象")]
    return dict(face), dict(style), []


def read_face_style(package: Mapping[str, Any], material_id: str, form_id: str,
                    face_id: str) -> tuple[dict[str, Any] | None, list[Diagnostic]]:
    """读取某个命名牌面的 `style`（返回**副本**，调用方改它不影响包）。"""
    _face, style, problems = _face_target(package, material_id, form_id, face_id)
    if problems:
        return None, problems
    return dict(style or {}), []


def validate_face_style_value(key: str, value: Any,
                              path: str = "$",
                              format_version: str = "1.0.0") -> list[Diagnostic]:
    """校验单个字段值（供窗口侧在提交前就地提示）。

    C373 `QA-M029-FONT01`：字号规则按**实际 formatVersion** 分派——
    1.1.0 允许正的有限小数（如 `12.5`），1.0.0 仍只接受正安全整数。
    """
    if key == "text":
        if not isinstance(value, str):
            return [Diagnostic(path, "文字必须是字符串（可为空串/多行）")]
        return []
    if key in ("color", "backgroundColor"):
        if not isinstance(value, str) or not COLOR_RE.fullmatch(value):
            return [Diagnostic(path, f"{key} 必须是 #RRGGBB 六位十六进制（大小写原样保留）")]
        return []
    if key == "fontSize":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return [Diagnostic(path, "字号必须是正数")]
        if isinstance(value, float):
            if format_version != NEW_FORMAT_VERSION:
                return [Diagnostic(
                    path,
                    "native-author/1.0.0 暂不支持小数字号（只接受正安全整数，不取整）")]
            if value != value or value in (float("inf"), float("-inf")):
                return [Diagnostic(path, "字号必须是有限的十进制数")]
        if value <= 0:
            return [Diagnostic(path, "字号必须大于 0")]
        if format_version != NEW_FORMAT_VERSION and value > SAFE_INTEGER:
            return [Diagnostic(path, "字号超出安全整数范围")]
        return []
    if key == "shape":
        if value not in SHAPES:
            return [Diagnostic(path, f"shape 只能是 {' / '.join(SHAPES)}")]
        return []
    if key == "imageAssetId":
        if not isinstance(value, str) or value.strip() == "":
            return [Diagnostic(path, "imageAssetId 必须是非空字符串")]
        if re.search(r"\s", value):
            return [Diagnostic(path, "imageAssetId 不能包含空白")]
        return []
    return [Diagnostic(path, f"本片不认识的牌面字段：{key}")]


def _asset_decodable(package: Mapping[str, Any], asset_id: str) -> tuple[bool, str]:
    """素材必须已声明、且在 files 里存在并可**真实解码**。"""
    asset = next((one for one in package.get("assets", []) or []
                  if isinstance(one, Mapping) and str(one.get("assetId")) == asset_id),
                 None)
    if asset is None:
        return False, f"素材未声明：{asset_id}"
    path = asset.get("packagePath")
    file_entry = next((one for one in package.get("files", []) or []
                       if isinstance(one, Mapping)
                       and str(one.get("packagePath")) == str(path)), None)
    if file_entry is None:
        return False, f"素材内容缺失：{asset_id}（{path}）"
    try:
        raw = base64.b64decode(str(file_entry.get("dataBase64") or ""), validate=True)
    except Exception:
        return False, f"素材 base64 不合法：{asset_id}"
    ok, detail = qt_decode(raw, str(file_entry.get("mediaType") or "image/png"))
    if not ok:
        return False, f"素材无法解码：{asset_id}（{detail}）"
    return True, ""


def set_face_style(package: Mapping[str, Any], material_id: str, form_id: str,
                   face_id: str, patch: Mapping[str, Any],
                   remove_keys: Sequence[str] = ()) -> EditResult:
    """对**精确目标**牌面应用显式字段补丁（`patch`）+ 明确清除（`remove_keys`）。

    - 只改 `patch` 里出现的键与 `remove_keys` 指定的键，**其他 style 键原样保留**；
    - `text` 空串是"空文字"（合法值），与"清除文字"（remove_keys 含 text）**不是同一件事**；
    - `imageAssetId` 必须指向已声明且**可解码**的素材；
    - 失败返回 `package=None` 并具名诊断，**旧包与旧原文不变**。
    """
    diagnostics: list[Diagnostic] = []
    target_face, style, problems = _face_target(package, material_id, form_id, face_id)
    if problems:
        return EditResult(None, problems)
    if not isinstance(patch, Mapping):
        return EditResult(None, [Diagnostic("$patch", "patch 必须是对象")])
    if isinstance(remove_keys, str):
        return EditResult(None, [Diagnostic("$removeKeys", "remove_keys 必须是列表")])

    for key in list(patch.keys()):
        if key not in FACE_STYLE_KEYS:
            diagnostics.append(Diagnostic(
                f"$.style.{key}", f"本片只编辑六个字段：{', '.join(FACE_STYLE_KEYS)}"))
    for key in list(remove_keys):
        if key not in FACE_STYLE_KEYS:
            diagnostics.append(Diagnostic(
                f"$.style.{key}", f"本片只编辑六个字段：{', '.join(FACE_STYLE_KEYS)}"))
    if set(patch.keys()) & set(remove_keys):
        diagnostics.append(Diagnostic(
            "$.style", "同一字段不能既设置又清除"))
    if diagnostics:
        return EditResult(None, diagnostics)

    merged = dict(style)
    package_version = str(package.get("formatVersion") or "1.0.0")
    for key, value in patch.items():
        problems = validate_face_style_value(key, value, f"$.style.{key}",
                                             package_version)
        if problems:
            diagnostics.extend(problems)
            continue
        if key == "imageAssetId":
            ok, detail = _asset_decodable(package, str(value))
            if not ok:
                diagnostics.append(Diagnostic(f"$.style.{key}", detail))
                continue
        merged[key] = value            # text 空串照写；颜色保原大小写
    if diagnostics:
        return EditResult(None, diagnostics)

    for key in remove_keys:
        merged.pop(key, None)          # 明确清除 = 删键，**不写 null**

    candidate = _deep_copy(package)
    new_face, _new_style, problems = _face_target(candidate, material_id, form_id, face_id)
    if problems:
        return EditResult(None, problems)
    material = find_material(candidate, material_id)
    forms = material["body"]["appearance"]["forms"]
    form = next(one for one in forms if str(one.get("formId")) == form_id)
    faces = form["faces"]
    index = next(i for i, one in enumerate(faces) if str(one.get("faceId")) == face_id)
    faces[index] = {**faces[index], "style": merged}
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, problems)
    return EditResult(candidate, [], {
        "materialId": material_id, "formId": form_id, "faceId": face_id,
        "style": merged,
    })


def prepare_next_revision(package: Mapping[str, Any]) -> EditResult:
    """产出 revision+1 的**候选包**（不写盘、不改传入对象）。

    只增加 `revision` 一个字段，其余（packageId、未知 body、四个依赖数组、
    物料/形态/面/素材原字节）一律保原值。内容摘要算法不变 ——
    `revision` 不参与 `identity()`，所以 content identity 也不变。

    边界：`revision` 必须是非负安全整数；已等于 `SAFE_INTEGER` 时明确拒绝，
    **不溢出、不夹值**；`bool` 不当整数接受。
    """
    if not isinstance(package, Mapping):
        return EditResult(None, [Diagnostic("$", "候选必须是对象")])
    # 先过完整校验：输入本身不合法就不该产出候选
    problems = validate_material_package(dict(package))
    if problems:
        return EditResult(None, list(problems))
    revision = package.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int):
        return EditResult(None, [Diagnostic(
            "$.revision", f"revision 必须是非负整数（当前 {revision!r}）")])
    if revision < 0:
        return EditResult(None, [Diagnostic(
            "$.revision", f"revision 不能为负（当前 {revision}）")])
    if revision >= SAFE_INTEGER:
        return EditResult(None, [Diagnostic(
            "$.revision",
            f"revision 已达安全整数上限 {SAFE_INTEGER}，无法再增版")])
    candidate = _deep_copy(dict(package))
    candidate["revision"] = revision + 1
    problems = validate_material_package(candidate)
    if problems:
        return EditResult(None, list(problems))
    return EditResult(candidate, [])


def empty_material_package(package_id: str, revision: int = 0) -> dict[str, Any]:
    """新建一个**空**物料工程（合法但没有任何模板/面/图片）。"""
    key = (package_id or "").strip()
    if key == "":
        raise ValueError("packageId 必填")
    return {
        "format": MATERIAL_PACKAGE_FORMAT,
        "formatVersion": MATERIAL_PACKAGE_VERSION,
        "packageId": key,
        "revision": revision,
        "materials": [],
        "assets": [],
        "files": [],
        "dependencies": {"methods": [], "markers": [], "events": [], "definitions": []},
    }


def image_bytes_of(package: Mapping[str, Any], asset_id: str) -> bytes | None:
    """取某个 assetId 的**原字节**（用于窗口显示；不做任何转码）。"""
    asset = next((one for one in package.get("assets", []) or []
                  if one.get("assetId") == asset_id), None)
    if asset is None:
        return None
    path = asset.get("packagePath")
    file_entry = next((one for one in package.get("files", []) or []
                       if one.get("packagePath") == path), None)
    if file_entry is None:
        return None
    try:
        return base64.b64decode(file_entry.get("dataBase64", ""), validate=True)
    except Exception:
        return None
