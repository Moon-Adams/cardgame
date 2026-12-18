"""Read the published Qt game export for formal play."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from typing import Any

from jsonschema import Draft202012Validator

from ..model import loader
from ..model.representations import Asset, AuthorPackage, Definition, Element, Presentation
from ..runtime.flow_start import START_PATH, check_flow_start

_PLAYER_RULE_VERSIONS = ("0.2.11", "0.2.12")
_CONTAINER_FIELDS = ("format", "formatVersion", "document", "files")
_IMAGE_SIGNATURES = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}


class PlayerPackageError(ValueError):
    """An import diagnostic whose path is a JSON Pointer into the uploaded file."""

    def __init__(self, code: str, path: str, message: str) -> None:
        self.code = code
        self.path = path
        self.message = message
        super().__init__(f"{code} {path or '/'}: {message}")


@dataclass(frozen=True)
class PlayerPackage:
    authorPackage: AuthorPackage
    assets: dict[str, bytes]
    presentation: Presentation | None
    packageDigest: str
    entryFlowId: str
    entryState: str
    entryEventIds: tuple[str, ...]


def _pointer(parts) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def _digest(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _unique_object(pairs) -> dict:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("JSON 对象含重复键")
    return value


def _finite_number(source: str) -> float:
    value = float(source)
    if not math.isfinite(value):
        raise ValueError("JSON 数值必须有限")
    return value


def _read_json(raw: bytes) -> dict:
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object,
                           parse_float=_finite_number, parse_constant=_finite_number)
        # Escaped surrogates can parse successfully but cannot be used in a UTF-8 author digest.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as exc:
        raise PlayerPackageError("INVALID_JSON", "", f"无法读取 UTF-8 JSON：{exc}") from exc
    if not isinstance(value, dict):
        raise PlayerPackageError("INVALID_PACKAGE", "", "包必须是 JSON 对象")
    return value


@cache
def _container_schema() -> Draft202012Validator:
    path = loader.SCHEMA_DIR.parent.parent / "editor-project-file" / "1.0.0" / "project-file.schema.json"
    return Draft202012Validator(json.loads(path.read_bytes()))


@cache
def _author_schema(version: str) -> Draft202012Validator:
    directory = loader.schema_dir_for_version(version)
    return Draft202012Validator(loader.load_schema_docs(directory)["author-package"],
                                registry=loader.build_registry(directory))


@cache
def _appearance_schema() -> Draft202012Validator:
    name = "https://cardgame.local/editor-material-appearance/1.0.0/appearance.schema.json"
    return Draft202012Validator(dict(loader.external_schemas())[name])


def _schema_check(value: Any, validator: Draft202012Validator, prefix: str = "") -> None:
    error = next(validator.iter_errors(value), None)
    if error is None:
        return
    path = list(error.absolute_path)
    message = f"字段不符合包格式约束（{error.validator}）"
    if error.validator == "required":
        missing = next(key for key in error.validator_value if key not in error.instance)
        path.append(missing)
        message = f"缺少必填字段 {missing}"
    file_entry = not prefix and len(path) > 1 and path[0] == "files"
    code = "INVALID_FILE" if file_entry else "INVALID_PACKAGE"
    raise PlayerPackageError(code, prefix + _pointer(path), message)


def _unwrap(value: dict) -> tuple[dict, list[dict], str]:
    if not any(field in value for field in _CONTAINER_FIELDS):
        return value, [], ""
    if value.get("format") != "cardgame-project":
        raise PlayerPackageError("UNSUPPORTED_VERSION", "/format", "需要 cardgame-project 格式")
    if value.get("formatVersion") != "1.0.0":
        raise PlayerPackageError("UNSUPPORTED_VERSION", "/formatVersion", "需要容器版本 1.0.0")
    _schema_check(value, _container_schema())
    return value["document"], value["files"], "/document"


def _files_by_path(files: list[dict]) -> dict[str, tuple[int, dict, bytes]]:
    found = {}
    for index, file in enumerate(files):
        path = f"/files/{index}"
        name = file["packagePath"]
        if name in found:
            raise PlayerPackageError("INVALID_FILE", path + "/packagePath", "包内路径重复")
        try:
            content = base64.b64decode(file["dataBase64"], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise PlayerPackageError("INVALID_FILE", path + "/dataBase64", "无效的 base64 内容") from exc
        if not content:
            raise PlayerPackageError("INVALID_FILE", path + "/dataBase64", "文件内容为空")
        if _digest(content) != file["contentDigest"]:
            raise PlayerPackageError("INVALID_FILE", path + "/contentDigest", "文件内容与声明摘要不符")
        signature = _IMAGE_SIGNATURES[file["mediaType"]]
        if not content.startswith(signature) or len(content) == len(signature):
            raise PlayerPackageError("INVALID_FILE", path + "/mediaType", "文件签名与声明媒体类型不符")
        found[name] = (index, file, content)
    return found


def _check_style_asset(style: Any, assets: dict[str, bytes], path: str) -> None:
    if not isinstance(style, dict) or "imageAssetId" not in style:
        return
    asset_id = style["imageAssetId"]
    if not isinstance(asset_id, str) or asset_id not in assets:
        raise PlayerPackageError("INVALID_ASSET_REFERENCE", path + "/imageAssetId",
                                 "图片引用须指向包内已声明的素材")


def _check_named_face(binding: dict, definitions: list, path: str) -> None:
    """A display element names one face of one form of one material."""
    ref = binding["appearance"]
    if not isinstance(ref, dict):
        raise PlayerPackageError("INVALID_ASSET_REFERENCE", path, "需要指定物料、形态和面")

    def resolve(rows, key, name, suffix, label):
        matches = [row for row in rows if isinstance(row, dict) and row.get(key) == name]
        if not isinstance(name, str) or not name or len(matches) != 1:
            raise PlayerPackageError("INVALID_ASSET_REFERENCE", path + suffix, label + "引用不存在或不唯一")
        return matches[0]

    definition = ref.get("definitionRef")
    identifier = definition.get("id") if isinstance(definition, dict) else None
    materials = (row for row in definitions if row["kind"] == "material")
    material = resolve(materials, "id", identifier, "/definitionRef/id", "物料")
    appearance = (material.get("body") or {}).get("appearance") or {}
    forms = appearance.get("forms") if isinstance(appearance, dict) else None
    form = resolve(forms or (), "formId", ref.get("formId"), "/formId", "形态")
    resolve(form.get("faces") or (), "faceId", ref.get("faceId"), "/faceId", "面")


def _check_asset_references(document: dict, assets: dict[str, bytes], prefix: str) -> None:
    for index, definition in enumerate(document.get("definitions", ())):
        if definition["kind"] != "material":
            continue
        body = definition.get("body", {})
        if "appearance" not in body:
            continue
        appearance = body["appearance"]
        root = f"{prefix}/definitions/{index}/body/appearance"
        _schema_check(appearance, _appearance_schema(), root)
        for form_index, form in enumerate(appearance["forms"]):
            for face_index, face in enumerate(form["faces"]):
                path = f"{root}/forms/{form_index}/faces/{face_index}/style"
                _check_style_asset(face.get("style"), assets, path)
    for index, element in enumerate(document.get("presentation", {}).get("elements", ())):
        style = element.get("style", {})
        if style.get("imageAssetId") != "":
            _check_style_asset(style, assets, f"{prefix}/presentation/elements/{index}/style")
        binding = element.get("binding")
        if isinstance(binding, dict) and "appearance" in binding:
            _check_named_face(binding, document.get("definitions", ()),
                              f"{prefix}/presentation/elements/{index}/binding/appearance")


def _asset_contents(document: dict, files: list[dict], prefix: str) -> dict[str, bytes]:
    contents = _files_by_path(files)
    assets = {}
    used_paths = set()
    for index, record in enumerate(document.get("assets", ())):
        path = f"{prefix}/assets/{index}"
        asset_id = record["assetId"]
        if asset_id in assets:
            raise PlayerPackageError("INVALID_ASSET", path + "/assetId", "素材标识重复")
        file_path = record["packagePath"]
        if file_path not in contents:
            raise PlayerPackageError("INVALID_ASSET", path + "/packagePath", "没有对应的内嵌文件")
        _, file, raw = contents[file_path]
        for key in ("mediaType", "contentDigest"):
            if record[key] != file[key]:
                raise PlayerPackageError("INVALID_ASSET", f"{path}/{key}", "素材声明与内嵌文件不一致")
        assets[asset_id] = raw
        used_paths.add(file_path)
    for file_path, (index, _, _) in contents.items():
        if file_path not in used_paths:
            raise PlayerPackageError("INVALID_FILE", f"/files/{index}/packagePath", "文件缺少素材声明")
    _check_asset_references(document, assets, prefix)
    return assets


def _start_error_pointer(path: str, config: dict) -> str:
    # Runtime diagnostics use dotted fields and bracketed indices or event ids.
    suffix = path[len(START_PATH):]
    event_path = re.fullmatch(r"(.*\.(?:startEvents|enterEvents))\[(.*)\]", suffix)
    tokens = re.findall(r"[^.\[\]]+", event_path[1] if event_path else suffix)
    if event_path:
        rows = config
        for key in tokens:
            rows = rows[int(key)] if isinstance(rows, list) else rows[key]
        event_id = event_path[2]
        tokens.append(str(rows.index(event_id)) if event_id in rows else event_id)
    return "/initialSetup/flowStart" + _pointer(tokens)


def _entry(document: dict, prefix: str) -> tuple[str, str, tuple[str, ...]]:
    setup = document.get("initialSetup", {})
    path = prefix + "/initialSetup/flowStart"
    config = setup.get("flowStart")
    if not isinstance(config, dict):
        raise PlayerPackageError("INVALID_ENTRY", path, "需要明确的流程入口")
    definitions = document.get("definitions", ())
    flows = document.get("flows", ())
    events = document.get("events", ())
    for flow_index, flow in enumerate(flows):
        if flow["id"] != config.get("flowId") or "inputRounds" not in flow:
            continue
        rounds = flow["inputRounds"]
        rounds_path = f"{prefix}/flows/{flow_index}/inputRounds"
        if not isinstance(rounds, list):
            raise PlayerPackageError("INVALID_ENTRY", rounds_path, "流程输入轮需要数组")
        for round_index, round_rule in enumerate(rounds):
            if not isinstance(round_rule, dict):
                raise PlayerPackageError("INVALID_ENTRY", f"{rounds_path}/{round_index}", "输入轮需要对象")
            refs = round_rule.get("participantRefs", [])
            if not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs):
                raise PlayerPackageError("INVALID_ENTRY", f"{rounds_path}/{round_index}/participantRefs",
                                         "参与者需要玩家标识数组")
    problems = check_flow_start(document["schemaVersion"], document["semanticVersion"],
                                setup, flows, events,
                                (row["id"] for row in definitions if row["kind"] == "player"))
    if problems:
        location, message = problems[0]
        raise PlayerPackageError("INVALID_ENTRY", prefix + _start_error_pointer(location, config), message)
    flow_id, state = config["flowId"], config["entryState"]
    flow = next(row for row in flows if row["id"] == flow_id)
    if flow["states"].count(state) != 1:
        raise PlayerPackageError("INVALID_ENTRY", path + "/entryState", "入口实状态须唯一")
    event_counts = Counter(row["id"] for row in events if isinstance(row.get("id"), str))
    entry_events = []
    for index, event in enumerate(events):
        binding = event.get("binding")
        if event.get("flowId") != flow_id or not isinstance(binding, dict) or binding.get("state") != state:
            continue
        event_id = event.get("id")
        if not isinstance(event_id, str) or not event_id.strip() or event_id != event_id.strip() \
                or event_counts[event_id] != 1:
            raise PlayerPackageError("INVALID_ENTRY", f"{prefix}/events/{index}/id", "入口绑定须指向唯一事件")
        entry_events.append(event_id)
    policy = setup.get("turnPolicy")
    has_turn = (document["schemaVersion"] == "0.2.12" and isinstance(policy, dict)
                and policy.get("version") == "turn-policy/1"
                and policy.get("flowId") == flow_id and policy.get("stateId") == state)
    if not entry_events and not has_turn:
        raise PlayerPackageError("INVALID_ENTRY", path + "/entryState", "入口实状态没有绑定同流程事件")
    return flow_id, state, tuple(entry_events)


def _author_package(document: dict) -> AuthorPackage:
    data = dict(document)
    data["definitions"] = tuple(Definition(**row) for row in data.get("definitions", ()))
    data["assets"] = tuple(Asset(**row) for row in data.get("assets", ()))
    layout = data.get("presentation")
    if layout is not None:
        data["presentation"] = Presentation(
            canvas=layout["canvas"], elements=tuple(Element(**row) for row in layout["elements"]),
            actorVisibility=tuple(layout.get("actorVisibility", ())),
            objectBindings=tuple(layout.get("objectBindings", ())),
            resultBindings=tuple(layout.get("resultBindings", ())))
    for field in ("flows", "events", "invocations", "queries", "patterns", "resultViews"):
        if field in data:
            data[field] = tuple(data[field])
    return AuthorPackage(**data)


def load_player_package(raw: bytes) -> PlayerPackage:
    """Validate a player export and resolve its opening without compiling or running it."""
    document, files, prefix = _unwrap(_read_json(raw))
    version = document.get("schemaVersion")
    if version not in _PLAYER_RULE_VERSIONS:
        raise PlayerPackageError("UNSUPPORTED_VERSION", prefix + "/schemaVersion",
                                 "需要规则版本 0.2.11 或 0.2.12")
    if document.get("semanticVersion") != version:
        raise PlayerPackageError("UNSUPPORTED_VERSION", prefix + "/semanticVersion",
                                 "语义版本必须与规则版本相同")
    _schema_check(document, _author_schema(version), prefix)
    assets = _asset_contents(document, files, prefix)
    flow_id, state, events = _entry(document, prefix)
    package = _author_package(document)
    return PlayerPackage(package, assets, package.presentation, _digest(raw), flow_id, state, events)
