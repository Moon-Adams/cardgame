"""Compile the published 0.2.12 hand-score query extension."""

from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from functools import cache

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import best_match

from ..model.loader import build_registry, schema_dir_for_version
from .host_fields import FieldError
from .material_index import material_kind_of
from .pattern_config import digest, pointer

KIND = "hand-score/1"
FACT_TYPES = {"boolean": bool, "text": str, "integer": int}
URI = "https://cardgame.local/rules-v1/0.2.12/hand-score-v1.schema.json"
StrictValidator = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", lambda _, value: type(value) is int),
)


class HandScoreConfigError(FieldError):
    def __init__(self, path, message, code="INVALID-CONFIG"):
        self.message = message
        self.code = f"HAND-SCORE-{code}"
        super().__init__(path, f"{self.code} · {message}")


@cache
def _registry():
    return build_registry(schema_dir_for_version("0.2.12"))


@cache
def schema_validator(definition):
    return StrictValidator({"$ref": f"{URI}#/$defs/{definition}"}, registry=_registry())


def shape_problem(value, definition, path=""):
    error = best_match(schema_validator(definition).iter_errors(value))
    if error is None:
        return None
    for field in error.absolute_path:
        path = pointer(path, field)
    if error.validator == "required":
        missing = next(key for key in error.validator_value if key not in error.instance)
        path = pointer(path, missing)
    return path


def _require(ok, path, message):
    if not ok:
        raise HandScoreConfigError(path, message)


def _index(rows, path):
    indexed = {}
    for index, row in enumerate(rows):
        _require(row["id"] not in indexed, f"{path}/{index}/id", "标识重复")
        indexed[row["id"]] = row
    return indexed


def formula_units(terms, formulas, path):
    """Check references in declaration order and derive each node's integer unit."""
    units = {}
    for i, (node_id, node) in enumerate(_index(formulas, path).items()):
        where = f"{path}/{i}"
        op = node["op"]
        if op == "constant":
            units[node_id] = node["unit"]
        elif op == "term":
            _require(node["termId"] in terms, f"{where}/termId", "计分项不存在")
            units[node_id] = terms[node["termId"]]["unit"]
        elif op == "sum":
            for j, name in enumerate(node["inputs"]):
                _require(name in units, f"{where}/inputs/{j}", "公式仅能引用此前的节点")
            input_units = {units[name] for name in node["inputs"]}
            if len(input_units) != 1:
                raise HandScoreConfigError(f"{where}/inputs", "求和的输入单位必须一致", "UNIT-MISMATCH")
            units[node_id], = input_units
        else:
            _require(node["input"] in units, f"{where}/input", "公式仅能引用此前的节点")
            if op == "tier":
                for j, (a, b) in enumerate(zip(node["tiers"], node["tiers"][1:]), 1):
                    _require(a["min"] < b["min"], f"{where}/tiers/{j}/min", "档位下界须严格递增")
            units[node_id] = node.get("unit", units[node["input"]])
    return units


def _read_fields(roles, dictionary, path):
    orders = dictionary["fieldOrders"]
    fields = set(dictionary["readFields"])
    for i, role in enumerate(roles):
        where = f"{path}/roles/{i}"
        uses = {}
        for name in ("equalFields", "distinctFields"):
            uses.update({field: f"{where}/{name}/{j}" for j, field in enumerate(role.get(name, ()))})
        if "sequence" in role:
            uses[role["sequence"]["field"]] = f"{where}/sequence/field"
        for field, allowed in role.get("allowed", {}).items():
            prop = pointer(f"{where}/allowed", field)
            uses[field] = prop
            _require(field in orders and set(allowed).issubset(orders[field]), prop,
                     "允许值必须属于字典字段值域")
        for field, field_path in uses.items():
            values = orders.get(field, ())
            _require(values and len(set(values)) == len(values) and len({type(v) for v in values}) == 1,
                     field_path, "角色字段需要拥有唯一、同类型的字典序位")
        fields.update(uses)
    _require(fields.issubset(orders), f"{path}/dictionary", "底层读取字段缺少字典值域")
    _require(len(fields) <= 32, f"{path}/roles", "读取字段总数超过 32")
    return sorted(fields)


def _validate_materials(dictionary, definitions, read_fields, path):
    material_attributes = {
        item["id"]: item.get("body", {}).get("cardAttributes", {})
        for item in definitions
        if item.get("kind") == "material" and material_kind_of(item) == "card"
    }
    material_types = {"integer": int, "enum": str, "text": str}

    def supports(attributes):
        for field in read_fields:
            declaration = attributes.get(field, {})
            material_type = material_types.get(declaration.get("type"))
            order = dictionary["fieldOrders"][field]
            if material_type is not type(order[0]):
                return False
            if declaration.get("type") == "enum" and not set(order).issubset(declaration.get("enumValues", ())):
                return False
        return True

    allowed = dictionary.get("allowedDefinitionIds")
    ok = (all(name in material_attributes and supports(material_attributes[name]) for name in allowed)
          if allowed is not None else any(map(supports, material_attributes.values())))
    _require(ok, f"{path}/dictionary", "字典可用的卡牌物料缺少兼容读取字段")


def _check_terms(terms, layouts, roles, facts, path):
    for i, term in enumerate(terms):
        for j, predicate in enumerate(term["when"]):
            kind = predicate["kind"]
            where = f"{path}/terms/{i}/when/{j}"
            if kind == "layout":
                _require(predicate["id"] in layouts, f"{where}/id", "布局不存在")
            elif kind in ("group_count", "winning_group"):
                _require(predicate["roleId"] in roles, f"{where}/roleId", "角色不存在")
                if kind == "group_count":
                    _require(predicate["min"] <= predicate["max"], f"{where}/max", "角色组数上界低于下界")
            elif kind == "fact_equals":
                binding = facts.get(predicate["factId"])
                _require(binding is not None, f"{where}/factId", "事实未绑定端口")
                _require(type(predicate["value"]) is FACT_TYPES[binding["type"]], f"{where}/value",
                         "条件值须与绑定事实类型一致")


def compile_hand_score(author, dictionary, *, path="/queries/0", definitions=None):
    """Resolve one author row against a compiled E03c dictionary."""
    invalid = shape_problem(author, "AuthorHandScore", path)
    if invalid is not None:
        raise HandScoreConfigError(invalid, "字段不符合和牌计分契约")
    ref = author["dictionary"]
    _require(dictionary is not None and (ref["id"], ref["version"]) == (dictionary["id"], dictionary["version"]),
             f"{path}/dictionary", "找不到同包同版本的牌型字典")
    roles = _index(author["roles"], f"{path}/roles")
    layouts = _index(author["layouts"], f"{path}/layouts")
    terms = _index(author["terms"], f"{path}/terms")
    outputs = _index(author["outputs"], f"{path}/outputs")
    for i, layout in enumerate(layouts.values()):
        where = f"{path}/layouts/{i}/groups"
        for j, role in enumerate(layout["groups"]):
            _require(role in roles, f"{where}/{j}", "布局角色不存在")
        _require(sum(roles[role]["size"] for role in layout["groups"]) <= 64, where, "布局总张数超过 64")
    _check_terms(author["terms"], layouts, roles, author["factBindings"], path)
    available_tags = {term["tagId"] for term in terms.values()}
    for i, tag in enumerate(author["eligibility"].get("tags", ())):
        _require(tag in available_tags, f"{path}/eligibility/tags/{i}", "资格引用的标签未声明")
    units = formula_units(terms, author["formulas"], f"{path}/formulas")
    for i, port in enumerate(outputs.values()):
        _require(port["nodeId"] in units, f"{path}/outputs/{i}/nodeId", "输出引用的公式节点不存在")
    read_fields = _read_fields(author["roles"], dictionary, path)
    if definitions is not None:
        _validate_materials(dictionary, definitions, read_fields, path)
    row = deepcopy(author)
    row["dictionary"]["digest"] = dictionary["dictionaryDigest"]
    row["readFields"] = read_fields
    row["outputUnits"] = {name: units[port["nodeId"]] for name, port in outputs.items()}
    return dict(row, planDigest=digest(row), sourcePath=path)


def compile_hand_scores(plan, dictionaries) -> tuple[dict, ...]:
    """Collect author query rows and reject identifiers shared with another query."""
    queries = plan.get("queries", ())
    ids = Counter(row["id"] for row in queries
                  if isinstance(row, Mapping) and isinstance(row.get("id"), str))
    indexed = {(row["id"], row["version"]): row for row in dictionaries}
    rows = []
    for i, author in enumerate(queries):
        if not isinstance(author, Mapping) or author.get("kind") != KIND:
            continue
        path = f"/queries/{i}"
        if isinstance(author.get("id"), str):
            _require(ids[author["id"]] == 1, f"{path}/id", "查询标识重复")
        ref = author.get("dictionary")
        dictionary = indexed.get((ref["id"], ref["version"])) if (
            isinstance(ref, Mapping) and all(isinstance(ref.get(key), str) for key in ("id", "version"))
        ) else None
        rows.append(compile_hand_score(author, dictionary, path=path, definitions=plan.get("definitions")))
    return tuple(rows)


def validate_compiled_hand_score(row, dictionary):
    invalid = shape_problem(row, "CompiledHandScore")
    if invalid is not None:
        raise HandScoreConfigError(invalid, "编译规则字段不符合和牌计分契约")
    author = deepcopy(row)
    path = author.pop("sourcePath")
    for system_field in ("planDigest", "readFields", "outputUnits"):
        author.pop(system_field)
    author["dictionary"].pop("digest")
    _require(row == compile_hand_score(author, dictionary, path=path), path, "编译规则与摘要不符")
