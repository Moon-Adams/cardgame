"""契约装载与校验（Python 端）。

加载 packages/contracts/schema/rules-v1/<version>/ 的 Draft 2020-12 schema，
用 referencing.Registry 注册跨文件 $ref，并对共享夹具做判定。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from rules_v1._meta import MACHINE_VERSION, ROOT

SCHEMA_DIR = ROOT / "packages" / "contracts" / "schema" / "rules-v1" / MACHINE_VERSION
FIXTURES_DIR = ROOT / "tests" / "rules_v1" / "fixtures" / "contracts"


def load_version(schema_dir: Path = SCHEMA_DIR) -> dict[str, Any]:
    """读取版本入口 version.json。"""
    return json.loads((schema_dir / "version.json").read_text("utf-8"))



def schema_dir_for_version(version: object,
                           schema_root: Path | None = None) -> Path:
    """按包的 `schemaVersion` 选目录；**只在已支持表里查**。

    **R272-2**：版本由**已应用的作者包**决定，不是随便一个参数当路径，
    也不是让调用方各自记环境变量。规则：

    - 空/缺省 → 用**默认钉定**目录（无包调用的原默认行为不变）；
    - 在已支持表里且目录存在 → 用该版本目录；
    - 否则 → 用默认目录（旧包沿用原解释，不因为不认识就改语义）。

    已支持表只有一处来源：`compile._SUPPORTED_VERSIONS`
    （它就是编译期接受的那份名单，不另立第二份）。
    """
    from rules_v1.compiler.compile import _SUPPORTED_VERSIONS

    root = schema_root or SCHEMA_DIR.parent
    wanted = version if isinstance(version, str) else ""
    wanted = wanted.strip()
    if wanted == "" or wanted not in _SUPPORTED_VERSIONS:
        return SCHEMA_DIR
    candidate = root / wanted
    # **R272-2**：不是每个版本目录都带 `method-catalog.json`（早期版本没有）。
    # 该版本没有目录文件时**回落默认**，不能把"缺文件"变成 open 失败。
    if not candidate.is_dir():
        return SCHEMA_DIR
    if not (candidate / "method-catalog.json").is_file():
        return SCHEMA_DIR
    return candidate

def load_method_catalog(schema_dir: Path = SCHEMA_DIR) -> dict[str, Any]:
    """读取方法目录 method-catalog.json（56 对象方法 + 2 查询 + 1 组合）。"""
    return json.loads((schema_dir / "method-catalog.json").read_text("utf-8"))


def load_trace_matrix(schema_dir: Path = SCHEMA_DIR) -> dict[str, Any]:
    """读取追踪矩阵 trace-matrix.json。"""
    return json.loads((schema_dir / "trace-matrix.json").read_text("utf-8"))


def validate_catalog_data(schema_dir: Path = SCHEMA_DIR) -> list:
    """校验 method-catalog.json 符合 MethodCatalog schema，返回错误列表。"""
    catalog = load_method_catalog(schema_dir)
    docs = load_schema_docs(schema_dir)
    registry = build_registry(schema_dir)
    return validate(catalog, docs["method-catalog"], "#/$defs/MethodCatalog", registry)


def load_schema_docs(schema_dir: Path = SCHEMA_DIR) -> dict[str, dict[str, Any]]:
    """按文件名（无 .schema.json 后缀）返回所有 schema 文档。"""
    docs: dict[str, dict[str, Any]] = {}
    for path in sorted(schema_dir.glob("*.schema.json")):
        docs[path.stem.replace(".schema", "")] = json.loads(path.read_text("utf-8"))
    return docs


# 与规则版本并列发布的**外部**冻结 schema（按发布标识注册）。
# C384 `QA-M024-FORM-SCHEMA01`：`author-package.schema.json` 里有一条
# `"$ref": "https://cardgame.local/editor-material-appearance/1.0.0/appearance.schema.json"`，
# 只注册规则版本目录时这条外部引用解析不了（Unresolvable），带 `body.appearance`
# 的合法卡模板会被误判。这里按**已发布标识**补注册精确冻结文件。
EXTERNAL_SCHEMA_DIRS = (
    ("editor-material-appearance", "1.0.0", "appearance.schema.json"),
)


def _schema_root(schema_dir: Path) -> Path:
    """从 `<root>/rules-v1/<ver>` 回到 `<root>`。"""
    parent = schema_dir.parent
    return parent.parent if parent.name == "rules-v1" else parent


def external_schemas(schema_dir: Path = SCHEMA_DIR) -> list[tuple[str, dict]]:
    """仓库内已发布的**外部**冻结 schema：`(发布标识, 文档)`。"""
    root = _schema_root(schema_dir)
    found: list[tuple[str, dict]] = []
    for family, version, name in EXTERNAL_SCHEMA_DIRS:
        path = root / family / version / name
        if not path.exists():
            continue
        try:
            body = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        found.append((f"https://cardgame.local/{family}/{version}/{name}", body))
    return found


def build_registry(schema_dir: Path = SCHEMA_DIR) -> Registry:
    """按各 schema 的 $id 注册全部文档，供跨文件 $ref 解析。

    同时按发布标识注册**外部**冻结 schema（见 `EXTERNAL_SCHEMA_DIRS`）。
    """
    registry = Registry()
    for path in sorted(schema_dir.glob("*.schema.json")):
        resource = Resource.from_contents(json.loads(path.read_text("utf-8")))
        registry = registry.with_resource(resource.id(), resource)
    for uri, body in external_schemas(schema_dir):
        resource = Resource.from_contents(body,
                                         default_specification=DRAFT202012)
        registry = registry.with_resource(uri, resource)
    return registry


def resolve_subschema(schema_doc: dict[str, Any], ref: str) -> dict[str, Any]:
    """把 '#/$defs/X' 或 '#' 解析为 schema 文档内的子 schema。"""
    if ref == "#":
        return schema_doc
    node: Any = schema_doc
    for part in ref.lstrip("#/").split("/"):
        node = node[part]
    return node


def validate(fixture: Any, schema_doc: dict[str, Any], ref: str, registry: Registry) -> list:
    """返回校验错误列表；空列表表示通过。

    用「$id + ref」构造顶层 $ref，使子 schema 内部的相对 $ref（#/$defs/...）按
    schema 根 $id 正确解析，避免取子 dict 后丢失基 URI。
    """
    schema_id = schema_doc["$id"]
    target = schema_id if ref == "#" else f"{schema_id}{ref}"
    validator = Draft202012Validator({"$ref": target}, registry=registry)
    return list(validator.iter_errors(fixture))


def load_manifest() -> list[dict[str, Any]]:
    return json.loads((FIXTURES_DIR / "manifest.json").read_text("utf-8"))["cases"]


def run_contract_cases() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """遍历共享夹具，返回 (通过项, 失败项)；每项含 case id 与实际判定。"""
    schema_docs = load_schema_docs()
    registry = build_registry()
    passed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for case in load_manifest():
        fixture_path = FIXTURES_DIR / case["fixture"]
        fixture = json.loads(fixture_path.read_text("utf-8"))
        errors = validate(fixture, schema_docs[case["schema"].replace(".schema.json", "")],
                          case["ref"], registry)
        actual = "valid" if not errors else "invalid"
        record = {"id": case["id"], "expect": case["expect"], "actual": actual,
                  "error_count": len(errors)}
        if actual == case["expect"]:
            passed.append(record)
        else:
            failed.append(record)
    return passed, failed
