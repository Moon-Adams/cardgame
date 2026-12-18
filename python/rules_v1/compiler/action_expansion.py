"""Lower the executable action-expansion/1 subset into ordinary R4 calls."""

from __future__ import annotations

from copy import deepcopy
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

from rules_v1.runtime import wiring


_AUTHOR_VERSION = "0.2.12"
_ORDINARY_VERSION = "0.2.11"
_CONTRACT = Path(__file__).resolve().parents[3] / "packages" / "contracts" / "schema" / "rules-v1" / _AUTHOR_VERSION
_MAX_DEPTH = 8
_MAX_LEAVES = 128
_MAX_VISITS = 256
_ID = re.compile(r"[A-Za-z0-9_$.-]{1,80}")
_RECEIVERS = {"T.CARD_FLIP": "cardRef", "Z.FACE": "regionRef",
              "Z.TRANSFER": "regionRef", "M.END": "matchRef"}
_MEMBERS = "bounded_set<objectRef>"
_COMPATIBLE = {
    "objectRef": {"cardRef", "materialRef", "regionRef", "playerRef"},
    "materialRef": {"cardRef"},
}


class Rejected(ValueError):
    """A short rejection code and a location in the author document or expansion."""

    def __init__(self, code: str, path: str) -> None:
        self.code = code
        self.path = path
        super().__init__(f"{code}: {path}")


@cache
def _read_contract(name: str) -> dict:
    return json.loads((_CONTRACT / name).read_text(encoding="utf-8"))


@cache
def _validator(definition: str | None) -> Draft202012Validator:
    schema = _read_contract("action-expansion-v1.schema.json")
    if definition is not None:
        schema = {"$defs": schema["$defs"], "$ref": f"#/$defs/{definition}"}
    return Draft202012Validator(schema)


def _shape(value: Any, path: str, definition: str | None = None) -> None:
    error = best_match(_validator(definition).iter_errors(value))
    if error is not None:
        for part in error.absolute_path:
            path += f"[{part}]" if isinstance(part, int) else f".{part}"
        raise Rejected("SHAPE", path)


def _rows(rows: Any, path: str) -> dict[str, dict]:
    if not isinstance(rows, list):
        raise Rejected("SHAPE", path)
    indexed = {}
    for i, row in enumerate(rows):
        here = f"{path}[{i}]"
        if not isinstance(row, dict):
            raise Rejected("SHAPE", here)
        key = row.get("id")
        if not isinstance(key, str) or not key:
            raise Rejected("SHAPE", f"{here}.id")
        if key in indexed:
            raise Rejected("DUPLICATE", f"{here}.id")
        indexed[key] = row
    return indexed


def _index_id(value: str, path: str) -> None:
    if not _ID.fullmatch(value):
        raise Rejected("SHAPE", path)


def _literal(value: Any) -> dict:
    return {"source": "literal", "value": deepcopy(value)}


def _type_matches(actual: str, expected: str) -> bool:
    return actual == expected or actual in _COMPATIBLE.get(expected, ())


def _source_scope(source: dict, names: set[str], path: str) -> None:
    kind = source["source"]
    if kind != "literal" and (kind != "parameter" or source["name"] not in names):
        raise Rejected("SOURCE", path)


class _Expansion:
    def __init__(self, document: dict, invocations: dict[str, dict]) -> None:
        expansion = document.get("actionExpansion")
        _shape(expansion, "actionExpansion")
        self.actions = _rows(expansion["definitions"], "actionExpansion.definitions")
        self.definitions = _rows(document.get("definitions", []), "definitions")
        setup = document.get("initialSetup", {})
        if not isinstance(setup, dict):
            raise Rejected("SHAPE", "initialSetup")
        self.cards = _rows(setup.get("cards", []), "initialSetup.cards")
        self.materials = _rows(setup.get("materials", []), "initialSetup.materials")
        self.invocations = invocations
        self.catalog = {row["methodId"]: row for row in _read_contract("method-catalog.json")["methods"]}
        self.reserved_ids = set(invocations)
        self.generated: dict[str, list[dict]] = {}
        self._check_graph()

    def _check_graph(self) -> None:
        heights: dict[str, int] = {}

        def height(key: str, stack: tuple[str, ...], path: str) -> int:
            if key in stack:
                raise Rejected("CYCLE", path)
            if len(stack) == _MAX_DEPTH:
                raise Rejected("DEPTH", path)
            if key in heights:
                return heights[key]
            action = self.actions[key]
            base = f"actionExpansion.definitions.{key}"
            _index_id(key, f"{base}.id")
            names = set(action["parameterTypes"])
            if "receiver" in names:
                raise Rejected("ARGUMENTS", f"{base}.parameterTypes.receiver")
            if action["kind"] == "special":
                self._check_owner(action["ownerDefinitionId"], f"{base}.ownerDefinitionId")
                names.add("receiver")
            child_height = 0
            for step_id, step in _rows(action["steps"], f"{base}.steps").items():
                here = f"{base}.steps.{step_id}"
                _index_id(step_id, f"{here}.id")
                if "receiver" in step:
                    _source_scope(step["receiver"], names, f"{here}.receiver")
                for name, source in step["arguments"].items():
                    _source_scope(source, names, f"{here}.arguments.{name}")
                if step["kind"] == "method":
                    self._method(step["methodId"], f"{here}.methodId")
                    continue
                target = step["definitionId"]
                target_path = f"{here}.definitionId"
                self._target(target, step["kind"], target_path)
                child_height = max(child_height, height(target, (*stack, key), target_path))
            if child_height + 1 > _MAX_DEPTH:
                raise Rejected("DEPTH", path)
            heights[key] = child_height + 1
            return heights[key]

        for key in self.actions:
            height(key, (), f"actionExpansion.definitions.{key}")

    def _target(self, key: str, kind: str, path: str) -> dict:
        action = self.actions.get(key)
        if action is None or action["kind"] != kind:
            raise Rejected("TARGET", path)
        return action

    def _method(self, method_id: str, path: str) -> dict:
        if (method_id not in _RECEIVERS or method_id not in self.catalog
                or not wiring.is_executable(method_id)):
            raise Rejected("UNWIRED", path)
        return self.catalog[method_id]

    def _check_owner(self, owner_id: str, path: str) -> None:
        owner = self.definitions.get(owner_id, {})
        body = owner.get("body")
        if (owner.get("kind") != "material" or not isinstance(body, dict)
                or body.get("materialKind") != "card"):
            raise Rejected("OWNER", path)

    def _ref_type(self, kind: Any, key: Any, path: str) -> str:
        if isinstance(key, str):
            if kind == "material":
                if key in self.cards:
                    return "cardRef"
                if key in self.materials:
                    return "materialRef"
            if kind == "region" and self.definitions.get(key, {}).get("kind") == "region":
                return "regionRef"
            if kind == "player" and self.definitions.get(key, {}).get("kind") == "player":
                return "playerRef"
            if kind == "match" and key == "$match":
                return "matchRef"
        raise Rejected("RECEIVER", path)

    def _member(self, value: Any, path: str) -> str:
        if isinstance(value, str):
            if value in self.cards or value in self.materials:
                return value
            if self.definitions.get(value, {}).get("kind") in {"region", "player"}:
                return value
            raise Rejected("RECEIVER", path)
        if isinstance(value, dict) and set(value) == {"kind", "instanceId"}:
            if _type_matches(self._ref_type(value["kind"], value["instanceId"], path), "objectRef"):
                return value["instanceId"]
        raise Rejected("TYPE", path)

    def _literal_type(self, value: Any, expected: str, path: str) -> str:
        if isinstance(value, dict) and set(value) == {"kind", "instanceId"}:
            return self._ref_type(value["kind"], value["instanceId"], path)
        if expected == "regionRef" and isinstance(value, dict) and set(value) == {"region"}:
            return self._ref_type("region", value["region"], path)
        if expected == "objectRef":
            self._member(value, path)
            return expected
        if expected == _MEMBERS and isinstance(value, list):
            members = [self._member(item, f"{path}[{i}]") for i, item in enumerate(value)]
            if members and len(set(members)) == len(members):
                return expected
        if expected in {"enum", "string"} and isinstance(value, str):
            return expected
        raise Rejected("TYPE", path)

    def _value(self, source: dict, expected: str, params: dict, path: str) -> Any:
        _source_scope(source, set(params), path)
        if source["source"] == "literal":
            value = source["value"]
            actual = self._literal_type(value, expected, path)
        else:
            actual, value = params[source["name"]]
        if not _type_matches(actual, expected):
            raise Rejected("TYPE", path)
        return value

    def _arguments(self, args: dict, types: dict[str, str], params: dict, path: str) -> dict:
        if args.keys() != types.keys():
            raise Rejected("ARGUMENTS", f"{path}.arguments")
        return {name: self._value(args[name], expected, params, f"{path}.arguments.{name}")
                for name, expected in types.items()}

    def _leaf(self, step: dict, params: dict, event_id: str, path: str) -> tuple[dict, dict]:
        method_id = step["methodId"]
        method = self._method(method_id, f"{path}.methodId")
        receiver_path = f"{path}.receiver"
        receiver = self._value(step["receiver"], _RECEIVERS[method_id], params, receiver_path)
        # Region arguments accept the ordinary target object; receivers must be instance refs.
        if not isinstance(receiver, dict) or set(receiver) != {"kind", "instanceId"}:
            raise Rejected("RECEIVER", receiver_path)
        types = {param["name"]: param["type"] for param in wiring.author_parameters(method)
                 if (method_id, param["name"]) != ("M.END", "source")}
        arguments = self._arguments(step["arguments"], types, params, path)
        if method_id in ("T.CARD_FLIP", "Z.FACE") and not wiring.is_card_facing(arguments["facing"]):
            raise Rejected("TYPE", f"{path}.arguments.facing")
        if method_id == "Z.FACE":
            arguments["member"] = self._member(arguments["member"], f"{path}.arguments.member")
        elif method_id == "Z.TRANSFER":
            arguments["members"] = [
                self._member(item, f"{path}.arguments.members[{i}]")
                for i, item in enumerate(arguments["members"])
            ]
            target = arguments["target"]
            arguments["target"] = {"region": target.get("region", target.get("instanceId"))}
        elif method_id == "M.END":
            if not arguments["reason"].strip():
                raise Rejected("TYPE", f"{path}.arguments.reason")
            arguments["source"] = event_id
        return receiver, arguments

    def _leaf_id(self, event_id: str, segment: str, route: tuple[str, ...]) -> str:
        address = json.dumps([event_id, segment, *route], separators=(",", ":"))
        base = f"$action-{sha256(address.encode('utf-8')).hexdigest()[:40]}"
        candidate = base
        suffix = 1
        while candidate in self.reserved_ids:
            candidate = f"{base}-{suffix}"
            suffix += 1
        self.reserved_ids.add(candidate)
        return candidate

    def _terminal(self, method_id: str) -> bool:
        return "result_control" in self.catalog.get(method_id, {}).get("allowedSegments", ())

    def event(self, event: dict, slots: dict, updated: dict) -> dict:
        event_id = event["id"]
        _index_id(event_id, f"events.{event_id}.id")
        plan = {"payment": [], "result": [], "qualifications": []}
        used = set()
        visits = leaves = 0

        def leaf(method_id: str, receiver: dict, arguments: dict, route: tuple[str, ...]) -> None:
            nonlocal leaves
            here = f"{event_id}/{segment}/{'/'.join(route)}"
            leaves += 1
            if leaves > _MAX_LEAVES:
                raise Rejected("LEAF_LIMIT", here)
            terminal = self._terminal(method_id)
            if terminal and segment != "result":
                raise Rejected("CONTROL", here)
            plan[segment].append({
                "eventId": event_id, "segment": segment, "path": list(route),
                "methodId": method_id, "receiver": _literal(receiver),
                "arguments": {name: _literal(value) for name, value in arguments.items()},
                "terminal": terminal,
            })

        def visit(path: str) -> None:
            nonlocal visits
            visits += 1
            if visits > _MAX_VISITS:
                raise Rejected("VISIT_LIMIT", path)

        def walk(step: dict, outer: dict, route: tuple[str, ...]) -> None:
            here = f"{event_id}/{segment}/{'/'.join(route)}"
            visit(here)
            kind = step["kind"]
            if kind == "method":
                method_id = step["methodId"]
                receiver, arguments = self._leaf(step, outer, event_id, here)
                leaf(method_id, receiver, arguments, route)
                generated_id = self._leaf_id(event_id, segment, route)
                self.generated[route[0]].append({
                    "id": generated_id, "eventId": event_id, "flowId": event["flowId"],
                    "methodBinding": {"methodId": method_id},
                    "receiverBinding": deepcopy(receiver), "parameters": deepcopy(arguments),
                })
                expanded_ids.append(generated_id)
                return

            key = step["definitionId"]
            action = self._target(key, kind, f"{here}.definitionId")
            types = action["parameterTypes"]
            bound = self._arguments(step["arguments"], types, outer, here)
            params = {name: (types[name], value) for name, value in bound.items()}
            if kind == "special":
                receiver_path = f"{here}.receiver"
                receiver = self._value(step["receiver"], "cardRef", outer, receiver_path)
                owner = action["ownerDefinitionId"]
                if self.cards[receiver["instanceId"]].get("definitionId") != owner:
                    raise Rejected("OWNER", receiver_path)
                params["receiver"] = ("cardRef", receiver)
                plan["qualifications"].append({
                    "eventId": event_id, "segment": segment, "path": list(route),
                    "actionId": key, "ownerDefinitionId": owner, "receiver": _literal(receiver),
                })
            for child in action["steps"]:
                walk(child, params, (*route, child["id"]))

        for segment in ("payment", "result"):
            slot = f"{segment}InvocationIds"
            expanded_ids: list[str] = []
            for call_id in slots[slot]:
                here = f"{event_id}.{segment}.{call_id}"
                call = self.invocations.get(call_id)
                if (call is None or call.get("eventId") != event_id
                        or call.get("flowId") != event.get("flowId")):
                    raise Rejected("OWNERSHIP", here)
                if "expansionBinding" in call:
                    if call_id in used:
                        raise Rejected("DUPLICATE_SLOT", here)
                    used.add(call_id)
                _index_id(call_id, f"{here}.id")
                if "expansionBinding" in call:
                    self.generated[call_id] = []
                    walk(call["expansionBinding"], {}, (call_id,))
                else:
                    visit(here)
                    method_binding = call.get("methodBinding")
                    method_id = method_binding.get("methodId") if isinstance(method_binding, dict) else None
                    receiver = call.get("receiverBinding")
                    if not isinstance(method_id, str) or not isinstance(receiver, dict):
                        raise Rejected("SHAPE", here)
                    _index_id(method_id, f"{here}.methodBinding.methodId")
                    leaf(method_id, receiver, wiring.declared_parameters(call), (call_id,))
                    expanded_ids.append(call_id)
            updated["segments"][slot] = expanded_ids

        for item in plan["result"][:-1]:
            if item["terminal"]:
                raise Rejected("CONTROL", f"{event_id}.result.{'.'.join(item['path'])}")
        control = event.get("control")
        if (plan["result"] and plan["result"][-1]["methodId"] == "M.END"
                and isinstance(control, dict) and control.get("transition")):
            raise Rejected("CONTROL", f"{event_id}.control.transition")
        return plan


def lower(document: dict) -> tuple[dict, dict]:
    """Convert a JSON-shaped 0.2.12 author document to 0.2.11 and its expansion index.

    Invoke the ordinary compiler on the returned document before use. For an
    expanded event, the index describes the same slots, including ordinary calls.
    """
    if not isinstance(document, dict):
        raise Rejected("SHAPE", "document")
    for field in ("schemaVersion", "semanticVersion"):
        if document.get(field) != _AUTHOR_VERSION:
            raise Rejected("VERSION", field)
    raw_invocations = document.get("invocations", [])
    if not isinstance(raw_invocations, list):
        raise Rejected("SHAPE", "invocations")
    has_mounts = any(isinstance(row, dict) and "expansionBinding" in row for row in raw_invocations)
    if not has_mounts and "actionExpansion" not in document:
        ordinary = deepcopy(document)
        ordinary["schemaVersion"] = ordinary["semanticVersion"] = _ORDINARY_VERSION
        return ordinary, {}

    invocations = _rows(raw_invocations, "invocations")
    mounts = {key: row for key, row in invocations.items() if "expansionBinding" in row}
    for key, mount in mounts.items():
        _shape(mount, f"invocations.{key}", "expansionInvocation")
    expansion = _Expansion(document, invocations)
    events = _rows(document.get("events", []), "events")
    ordinary_events = deepcopy(events)
    index = {}
    for event_id, event in events.items():
        slots = event.get("segments")
        if not isinstance(slots, dict):
            continue
        keys = ("paymentInvocationIds", "resultInvocationIds")
        if not any(isinstance(ids, list) and any(isinstance(key, str) and key in mounts for key in ids)
                   for ids in (slots.get(name) for name in keys)):
            continue
        for name in keys:
            ids = slots.get(name)
            if not isinstance(ids, list) or any(not isinstance(key, str) or not key for key in ids):
                raise Rejected("SHAPE", f"events.{event_id}.segments.{name}")
        index[event_id] = expansion.event(event, slots, ordinary_events[event_id])
    for key in mounts:
        if key not in expansion.generated:
            raise Rejected("OWNERSHIP", f"invocations.{key}.expansionBinding")

    ordinary = {key: value for key, value in document.items()
                if key not in {"actionExpansion", "events", "invocations"}}
    ordinary["schemaVersion"] = ordinary["semanticVersion"] = _ORDINARY_VERSION
    if "events" in document:
        ordinary["events"] = list(ordinary_events.values())
    if "invocations" in document:
        ordinary["invocations"] = [
            call for key, row in invocations.items() for call in expansion.generated.get(key, [row])
        ]
    return deepcopy(ordinary), deepcopy(index)
