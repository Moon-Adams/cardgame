"""Cross-references of argument-sources/1 for ordinary 0.2.12 player actions."""
from collections.abc import Mapping
from functools import cache
import json

from jsonschema import Draft202012Validator

from ..model.loader import schema_dir_for_version
from .action_expansion import Rejected


@cache
def _validator():
    path = schema_dir_for_version("0.2.12") / "action-expansion-v1.schema.json"
    return Draft202012Validator(json.loads(path.read_text(encoding="utf-8"))["$defs"]["source"])


def _row(rows, key):
    found = [row for row in rows or () if isinstance(row, Mapping) and row.get("id") == key]
    return found[0] if len(found) == 1 else {}


def _method(row):
    return (row.get("methodBinding") or {}).get("methodId")


def _allowed_source(doc, call, event, prior, name, source):
    method = _method(call)
    origin = source["source"]
    receiver = (call.get("receiverBinding") or {}).get("instanceId")
    if (method, name) == ("O.OWNER", "owner"):
        return origin == "actor"
    if (method, name) == ("Z.FACE", "member") and origin == "lockedInput":
        flow = _row(doc["flows"], event["flowId"])
        row = _row(flow.get("inputRounds"), source["roundId"])
        choice = row.get("cardChoice") or {}
        return (row.get("stateId") == event["binding"]["state"]
                and choice.get("inputField") == source["field"]
                and receiver in (choice.get("regionByPlayer") or {}).values())
    if (method, name) != ("Z.TRANSFER", "members"):
        return False
    if origin == "stepResult":
        producer = _row(prior, source["stepId"])
        params = producer.get("parameters")
        return (source["output"] == "movedMembers" and _method(producer) == "Z.TRANSFER"
                and isinstance(params, dict) and params.get("target") == {"region": receiver})
    if origin == "query":
        graph = _row(doc.get("queries"), source["queryId"]).get("expression") or {}
        nodes = graph.get("nodes") or ()
        if graph.get("basis") != "committed_state" or graph.get("exits") or len(nodes) != 1:
            return False
        node = nodes[0]
        decl = node.get("type") or {}
        options = (doc["initialSetup"].get("matchOptions") or {}).get("regions") or {}
        visibility = (options.get(receiver) or {}).get("visibility") or {}
        return (node.get("kind") == "read" and node.get("readFrom") == receiver
                and node.get("readField") == "members" and decl.get("type") == "bounded_set"
                and decl.get("itemType") == "text" and all(visibility.get(key, "public") == "public"
                                                           for key in ("existence", "identity", "order")))
    return False


def validate_sources(doc, expansion):
    """Return the validated call IDs. The concrete values remain unbound until use."""
    from ..runtime.wiring import declared_parameters
    bound = set()
    for call in doc.get("invocations") or ():
        for name, value in declared_parameters(call).items():
            if not isinstance(value, dict) or "$source" not in value:
                continue
            path = f"invocations.{call['id']}.parameters.{name}"
            source = value["$source"]
            if (not isinstance(call.get("parameters"), dict) or set(value) != {"$source"}
                    or not _validator().is_valid(source)):
                raise Rejected("SOURCE", path)
            event = _row(doc["events"], call.get("eventId"))
            segments = event.get("segments") or {}
            ids = segments.get("resultInvocationIds") or []
            flow = event.get("flowId")
            start = (doc.get("initialSetup") or {}).get("flowStart") or {}
            state = _row(start.get("states"), (event.get("binding") or {}).get("state"))
            if (not flow or flow != start.get("flowId") or event["id"] in expansion
                    or state.get("input") != "open" or not state.get("actors")
                    or event["id"] in (start.get("startEvents") or ())
                    or any(event["id"] in (row.get("enterEvents") or ()) for row in start["states"])
                    or any(k in event for k in ("trigger", "condition", "conditionGraph"))
                    or segments.get("paymentInvocationIds") != [] or ids.count(call["id"]) != 1
                    or call["id"] not in ids):
                raise Rejected("PLAYER_ENTRY", path)
            calls = [_row(doc["invocations"], key) for key in ids]
            for index, row in enumerate(calls):
                if (row.get("flowId") != flow or row.get("eventId") != event["id"]
                        or (_method(row) not in ("Z.TRANSFER", "Z.FACE", "O.OWNER", "T.CARD_FLIP")
                            and not (_method(row) == "F.TRANSITION" and index == len(ids) - 1))):
                    raise Rejected("SEGMENT", path)
            if not _allowed_source(doc, call, event, calls[:ids.index(call["id"])], name, source):
                raise Rejected("SOURCE", path)
            bound.add(call["id"])
    return bound
