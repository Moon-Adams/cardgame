"""Compile and validate pattern-dictionary/1 sidecar rows."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from copy import deepcopy
from functools import cache
from hashlib import sha256
import json

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import best_match

from rules_v1._meta import ROOT
from rules_v1.compiler.material_index import material_kind_of
from rules_v1.domain.errors import BusinessFailure
from rules_v1.query.pattern_dictionary import (
    GroupSpec, PatternDefinition, PatternDictionary, SequenceSpec,
)

DICTIONARY_KIND = "pattern-dictionary/1"
CONTRACT = (ROOT / "packages" / "contracts" / "schema" / "rules-v1" / "0.2.12"
            / "pattern-dictionary-v1.schema.json")


_PATTERN_VALIDATOR = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
        "integer", lambda _, value: type(value) is int),
)


class PatternConfigError(ValueError):
    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


def pointer(path: str, part: object) -> str:
    return path + "/" + str(part).replace("~", "~0").replace("/", "~1")


@cache
def pattern_validator(definition: str) -> Draft202012Validator:
    schema = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return _PATTERN_VALIDATOR({"$defs": schema["$defs"], "$ref": f"#/$defs/{definition}"})


def check_shape(value: object, definition: str, path: str = "") -> None:
    validator = pattern_validator(definition)
    errors = list(validator.iter_errors(value))
    if errors and definition == "QueryInput" and isinstance(value, dict):
        # Diagnose the requested mode. Other oneOf branches expect different kinds of basis.
        branches = validator.schema["$defs"][definition]["oneOf"]
        index = next((i for i, branch in enumerate(branches)
                      if branch["properties"]["mode"]["const"] == value.get("mode")), None)
        if index is None:
            raise PatternConfigError(pointer(path, "mode"), "请选择识别、桌面比较或历史记录")
        errors = [e for e in errors[0].context if e.schema_path[0] == index] or errors
        if any(e.validator == "uniqueItems" and list(e.absolute_path) == ["members"] for e in errors):
            raise PatternConfigError(pointer(path, "members"), "卡牌实例不得重复")
    error = best_match(errors)
    if error is not None:
        for part in error.absolute_path:
            path = pointer(path, part)
        raise PatternConfigError(path, "字段不符合牌型契约")


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def digest(value: object) -> str:
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def projected(field: str, value: object) -> str:
    return canonical([field, value])


def _allowed(spec: Mapping) -> tuple[str, ...]:
    return tuple(projected(spec["field"], value) for value in spec["allowed"])


def to_engine_dictionary(row: Mapping) -> PatternDictionary:
    definitions = []
    for pattern in row["definitions"]:
        groups = tuple(
            GroupSpec(group["count"], group["field"], group["sameValue"], _allowed(group))
            for group in pattern.get("groups", ())
        )
        sequence = pattern.get("sequence")
        definitions.append(PatternDefinition(
            pattern_id=pattern["id"], order=pattern["order"], tier=pattern["tier"],
            groups=groups, sequence=SequenceSpec(
                sequence["length"], sequence["field"], sequence["step"], _allowed(sequence)
            ) if sequence is not None else None,
            distinct_groups=pattern["distinctGroups"],
            group_keys_consecutive=pattern["groupKeysConsecutive"],
            compare_fields=tuple(pattern["compareFields"]), key_rule=pattern["keyRule"],
        ))
    fields = sorted(row["fieldOrders"])
    return PatternDictionary(
        row["id"], row["version"],
        tuple(projected(field, value) for field in fields for value in row["fieldOrders"][field]),
        tuple(definitions),
        suppressions=frozenset((edge["winner"], edge["loser"]) for edge in row["suppressions"]),
        cross_tier_compare=row["crossTierCompare"], rank_fields=tuple(fields),
    )


def _normalize_spec(spec: dict, orders: Mapping, path: str) -> None:
    field = spec.setdefault("field", "rank")
    allowed = spec.setdefault("allowed", [])
    if field in orders and not set(allowed).issubset(orders[field]):
        raise PatternConfigError(pointer(path, "allowed"), "允许值超出字段次序")
    allowed.sort(key=canonical)


def _normalize_definition(pattern: dict, orders: Mapping, path: str) -> set[str]:
    pattern.setdefault("order", 0)
    pattern.setdefault("tier", 0)
    pattern.setdefault("distinctGroups", False)
    pattern.setdefault("groupKeysConsecutive", False)
    compare_fields = pattern.setdefault("compareFields", ["rank"])
    pattern.setdefault("keyRule", "dominant")
    if not set(compare_fields).issubset(orders):
        raise PatternConfigError(pointer(path, "compareFields"), "比较字段缺少次序")
    read_fields = set(compare_fields)
    if "groups" in pattern:
        groups = pattern["groups"]
        for index, group in enumerate(groups):
            _normalize_spec(group, orders, f"{path}/groups/{index}")
            group.setdefault("sameValue", True)
            read_fields.add(group["field"])
        pattern["memberCount"] = sum(group["count"] for group in groups)
        if pattern["memberCount"] > 64:
            raise PatternConfigError(f"{path}/groups", "牌型合计张数超过 64")
        if pattern["distinctGroups"] or pattern["groupKeysConsecutive"]:
            fields = {group["field"] for group in groups}
            if len(fields) != 1 or any(group["count"] > 1 and not group["sameValue"] for group in groups):
                raise PatternConfigError(f"{path}/groups", "组键约束需要同一字段和唯一组值")
            if pattern["groupKeysConsecutive"] and not fields.issubset(orders):
                raise PatternConfigError(f"{path}/groupKeysConsecutive", "连续组键字段缺少次序")
    else:
        sequence = pattern["sequence"]
        _normalize_spec(sequence, orders, f"{path}/sequence")
        sequence.setdefault("step", 1)
        if sequence["field"] not in orders:
            raise PatternConfigError(f"{path}/sequence/field", "序列字段缺少次序")
        read_fields.add(sequence["field"])
        pattern["memberCount"] = sequence["length"]
    return read_fields


def _normalize_dictionary(author: dict, path: str) -> dict:
    check_shape(author, "AuthorDictionary", path)
    row = deepcopy(author)
    orders = row["fieldOrders"]
    for field, order in orders.items():
        if len({type(value) for value in order}) != 1:
            raise PatternConfigError(pointer(f"{path}/fieldOrders", field), "字段次序值必须同类型")
    read_fields: set[str] = set()
    ids: set[str] = set()
    for index, pattern in enumerate(row["definitions"]):
        pattern_path = f"{path}/definitions/{index}"
        if pattern["id"] in ids:
            raise PatternConfigError(f"{pattern_path}/id", "牌型标识重复")
        ids.add(pattern["id"])
        read_fields.update(_normalize_definition(pattern, orders, pattern_path))
    edges: set[tuple[str, str]] = set()
    for index, edge in enumerate(row.setdefault("suppressions", [])):
        winner, loser = edge["winner"], edge["loser"]
        if winner == loser or winner not in ids or loser not in ids or (loser, winner) in edges:
            raise PatternConfigError(f"{path}/suppressions/{index}", "压制边引用无效或方向冲突")
        edges.add((winner, loser))
    row.setdefault("crossTierCompare", False)
    row["definitions"].sort(key=lambda pattern: (pattern["order"], pattern["id"]))
    row["suppressions"].sort(key=lambda edge: (edge["winner"], edge["loser"]))
    if "allowedDefinitionIds" in row:
        row["allowedDefinitionIds"].sort()
    row["readFields"] = sorted(read_fields)
    row["dictionaryDigest"] = digest(row)
    row["sourcePath"] = path
    try:
        to_engine_dictionary(row)
    except BusinessFailure as error:
        raise PatternConfigError(path, error.message) from error
    return row


def _attribute_type(declaration: object) -> type | None:
    if not isinstance(declaration, Mapping):
        return None
    return {"integer": int, "enum": str, "text": str}.get(declaration.get("type"))


def _material_fields(definitions: Sequence) -> dict[str, Mapping]:
    fields = {}
    for definition in definitions:
        if not isinstance(definition, Mapping) or definition.get("kind") != "material":
            continue
        name = definition.get("id")
        body = definition.get("body")
        if isinstance(name, str) and isinstance(body, Mapping) and material_kind_of(definition) == "card":
            attributes = body.get("cardAttributes")
            if isinstance(attributes, Mapping):
                fields[name] = attributes
    return fields


def _allowed_values(row: Mapping) -> dict[str, set]:
    values = {field: set(order) for field, order in row["fieldOrders"].items()}
    for pattern in row["definitions"]:
        specs = pattern["groups"] if "groups" in pattern else [pattern["sequence"]]
        for spec in specs:
            values.setdefault(spec["field"], set()).update(spec["allowed"])
    return values


def _check_materials(row: Mapping, fields_by_id: Mapping) -> None:
    path = row["sourcePath"]
    allowed = row.get("allowedDefinitionIds")
    expected_values = _allowed_values(row)

    def accepts(fields: Mapping) -> bool:
        for field in row["readFields"]:
            declaration = fields.get(field)
            expected_type = _attribute_type(declaration)
            if expected_type is None:
                return False
            if any(type(value) is not expected_type for value in expected_values.get(field, ())):
                return False
        return True

    if allowed is not None:
        for name in allowed:
            if name not in fields_by_id or not accepts(fields_by_id[name]):
                raise PatternConfigError(f"{path}/allowedDefinitionIds",
                                         f"物料 {name} 缺少兼容的卡牌字段声明")
    elif not any(accepts(fields) for fields in fields_by_id.values()):
        raise PatternConfigError(path, "没有与字典读取字段类型兼容的卡牌物料定义")


def compile_dictionaries(patterns: Sequence, definitions: Sequence) -> list[dict]:
    """Collect normalized rows and reject dictionary/legacy identifier collisions."""
    counts = Counter(row["id"] for row in patterns
                     if isinstance(row, Mapping) and isinstance(row.get("id"), str))
    fields_by_id = _material_fields(definitions)
    rows = []
    for index, author in enumerate(patterns):
        if not isinstance(author, dict) or author.get("kind") != DICTIONARY_KIND:
            continue
        path = f"/patterns/{index}"
        row = _normalize_dictionary(author, path)
        if counts[row["id"]] != 1:
            raise PatternConfigError(f"{path}/id", "字典与同集合另一条目同名")
        _check_materials(row, fields_by_id)
        rows.append(row)
    return rows


def validate_compiled_dictionary(row: dict) -> None:
    """The loaded compiled extension must be normalized and retain its content digest."""
    check_shape(row, "CompiledDictionary")
    author = deepcopy(row)
    path = author.pop("sourcePath")
    author.pop("dictionaryDigest")
    author.pop("readFields")
    for pattern in author["definitions"]:
        pattern.pop("memberCount")
    expected = _normalize_dictionary(author, path)
    if canonical(expected) != canonical(row):
        raise PatternConfigError(path, "编译字典的字段、顺序或摘要与规范化配置不符")

