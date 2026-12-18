"""Author transactions for the R4 collection-pipeline/1 extension."""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
import json

from .material_document import Diagnostic, EditResult
from .rules_document import validate_rules_project


PACKAGE_VERSION = "0.2.12"
KIND = "collectionPipeline"
VERSION = "collection-pipeline/1"


@dataclass(frozen=True)
class PipelineEdit:
    query_id: str
    value: Mapping | None
    create: bool = False


def supports_pipeline(project):
    doc = project.get("document") if isinstance(project, Mapping) else None
    return (isinstance(doc, Mapping)
            and doc.get("schemaVersion") == doc.get("semanticVersion") == PACKAGE_VERSION)


def pipeline_rows(project):
    return tuple(row for row in project["document"].get("queries", ())
                 if isinstance(row, Mapping)
                 and (row.get("kind") == KIND or row.get("version") == VERSION))


def pipeline_validator():
    from rules_v1.compiler.collection_batch import validator
    return validator("AuthorPipeline")


def draft_pipeline():
    return {
        "id": "",
        "kind": KIND,
        "version": VERSION,
        "basis": {"kind": "committed_state"},
        "parameters": {},
        "limits": {"sourceRows": 32, "intermediateRows": 32, "groups": 16,
                   "batchRows": 32, "operations": 4096},
        "nodes": [],
        "outputs": {},
    }


def _shape_score(value, shape):
    if "const" in shape:
        return (3 if type(value) is type(shape["const"]) and value == shape["const"] else -3)
    if "enum" in shape:
        return 3 if value in shape["enum"] else -3
    expected = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}
    kind = shape.get("type")
    return 1 if kind not in expected or type(value) is expected[kind] else -3


def resolve_shape(shape, definitions):
    while "$ref" in shape:
        shape = definitions[shape["$ref"].rsplit("/", 1)[1]]
    if "if" in shape and shape.get("else") is False:
        return shape["then"]
    return shape


def variant_score(value, shape, definitions):
    shape = resolve_shape(shape, definitions)
    if "oneOf" in shape:
        return max(variant_score(value, branch, definitions) for branch in shape["oneOf"])
    score = _shape_score(value, shape)
    if not isinstance(value, dict) or shape.get("type") != "object":
        return score
    properties = shape.get("properties", {})
    for key, field in properties.items():
        field = resolve_shape(field, definitions)
        if key in value and ("const" in field or "enum" in field):
            score += 3 * _shape_score(value[key], field)
    if properties:
        score += len(value.keys() & properties.keys()) - len(value.keys() - properties.keys())
        score -= len(set(shape.get("required", ())) - value.keys())
    return score


def _specific_errors(error, definitions):
    if error.validator == "oneOf" and error.context:
        branches = error.schema["oneOf"]
        winner = max(range(len(branches)),
                     key=lambda branch: variant_score(error.instance, branches[branch], definitions))
        for detail in error.context:
            if detail.schema_path[0] == winner:
                yield from _specific_errors(detail, definitions)
    else:
        yield error


def _issues(error):
    path = tuple(error.absolute_path)
    if "propertyNames" in error.absolute_schema_path:
        path += (error.instance,)
    if error.validator == "required":
        for key in error.validator_value:
            if key not in error.instance:
                yield path + (key,), "请填写此项。"
    elif error.validator == "additionalProperties":
        for key in error.instance.keys() - error.schema.get("properties", {}).keys():
            yield path + (key,), "此处不允许该字段。"
    else:
        messages = {
            "type": "值的类型与此项要求不符。",
            "enum": "请从允许值中选择。",
            "const": "此项使用固定值。",
            "minimum": f"数值至少为 {error.validator_value}。",
            "maximum": f"数值至多为 {error.validator_value}。",
            "minItems": f"至少添加 {error.validator_value} 项。",
            "maxItems": f"最多添加 {error.validator_value} 项。",
            "minProperties": f"至少添加 {error.validator_value} 项。",
            "maxProperties": f"最多添加 {error.validator_value} 项。",
            "maxLength": f"最多填写 {error.validator_value} 个字符。",
            "uniqueItems": "各项的值必须互不相同。",
            "pattern": "编号须为 1–80 个英文字母、数字或 _ $ . - 字符。",
            "not": "不能在批量动作中使用此方法。",
        }
        yield path, messages.get(error.validator, "配置不符合流水线契约。")


def pipeline_issues(row):
    check = pipeline_validator()
    definitions = check.schema["$defs"]
    problems = {}
    for error in check.iter_errors(row):
        for detail in _specific_errors(error, definitions):
            for path, message in _issues(detail):
                problems.setdefault(path, message)
    return list(problems.items())


def _path(base, relative):
    for part in relative:
        if isinstance(part, int):
            base += f"[{part}]"
        elif part.isidentifier():
            base += f".{part}"
        else:
            base += f"[{json.dumps(part, ensure_ascii=False)}]"
    return base


def apply_pipeline(project: Mapping, edit: PipelineEdit) -> EditResult:
    """Validate one change on an independent candidate for the author undo history."""
    if not supports_pipeline(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "集合流水线需要双 0.2.12 工程。")])
    queries = project["document"].get("queries", [])
    positions = [index for index, row in enumerate(queries)
                 if isinstance(row, Mapping) and row.get("id") == edit.query_id]
    root = "$.document.queries"
    if edit.create:
        if positions or edit.value is None:
            return EditResult(None, [Diagnostic(root, "请输入尚未占用的查询编号。")])
        index = len(queries)
    else:
        if len(positions) != 1 or queries[positions[0]] not in pipeline_rows(project):
            return EditResult(None, [Diagnostic(root, "请选择有效的集合流水线。")])
        index = positions[0]
    root += f"[{index}]"

    candidate = deepcopy(dict(project))
    updated = candidate["document"].setdefault("queries", [])
    if edit.value is None:
        updated.pop(index)
    else:
        if not isinstance(edit.value, Mapping) or edit.value.get("id") != edit.query_id:
            return EditResult(None, [Diagnostic(root + ".id", "请填写查询编号。已有流水线保留原编号。")])
        row = deepcopy(dict(edit.value))
        problems = pipeline_issues(row)
        if problems:
            return EditResult(None, [Diagnostic(_path(root, path), message) for path, message in problems],
                              {"paths": [path for path, _ in problems]})
        if edit.create:
            updated.append(row)
        else:
            updated[index] = row
    if candidate == project:
        return EditResult(candidate, detail={"changed": False})
    diagnostics = validate_rules_project(candidate)
    if diagnostics:
        return EditResult(None, diagnostics)
    return EditResult(candidate, detail={"changed": True})


def read_pipeline(text):
    """Load a single query, rejecting ambiguous keys and non-JSON numbers."""
    def named_fields(entries):
        fields = {}
        for key, value in entries:
            if key in fields:
                raise ValueError(f"文件中有重复的属性「{key}」。")
            fields[key] = value
        return fields

    def invalid_constant(value):
        raise ValueError(f"文件含非 JSON 数值 {value}。")

    row = json.loads(text, object_pairs_hook=named_fields, parse_constant=invalid_constant)
    if not isinstance(row, dict) or row.get("kind") != KIND or row.get("version") != VERSION:
        raise ValueError("请选用一个 collection-pipeline/1 查询配置文件。")
    return row

