"""I1: resolve action-expansion/1 before checking the ordinary method plan."""
from collections import defaultdict
from dataclasses import asdict, replace
from functools import cache
import json
from ..runtime.expanded_actions import plan_digest

from jsonschema import Draft202012Validator

from ..model import loader
from ..model.representations import export_compiled
from .action_expansion import Rejected, lower


@cache
def _validators():
    directory = loader.schema_dir_for_version("0.2.12")
    registry = loader.build_registry(directory)
    docs = loader.load_schema_docs(directory)
    return tuple(Draft202012Validator(docs[key], registry=registry)
                 for key in ("author-package", "compiled-package"))


def marker_catalog(catalog):
    path = loader.schema_dir_for_version("0.2.12") / "marker-methods-v1.schema.json"
    methods = json.loads(path.read_text(encoding="utf-8-sig"))["x-methods"]
    updated = {m["methodId"]: m for m in methods}
    return dict(catalog, methods=[updated.get(m["methodId"], m) for m in catalog["methods"]])


def check_marker_alternatives(doc):
    from .host_fields import FieldError
    calls = {c["id"]: c for c in doc["invocations"]}
    for index, row in enumerate(doc["initialSetup"].get("markerSelectors", ())):
        if "otherwise" not in row:
            continue
        key, alternative = row["invocationId"], row["otherwise"]
        action = calls[key]
        if (not isinstance(alternative, str)
                or calls.get(alternative, {}).get("methodBinding", {}).get("methodId") != "H.WRITE"
                or action["methodBinding"]["methodId"] != "T.MARKER_COUNT"
                or action["parameters"].get("operation", "consume") != "consume"
                or not any([key, alternative] == ids[i:i+2]
                           for event in doc["events"] for ids in (event.get("segments") or {}).values()
                           if isinstance(ids, list) for i in range(len(ids)-1))):
            raise FieldError(f"/initialSetup/markerSelectors/{index}/otherwise",
                             "请选同一段内紧跟消耗动作的属性变更")


def _document(package):
    # Omitted optional fields have None in the Python representation.
    doc = {k: v for k, v in asdict(package).items() if v is not None}
    doc["definitions"] = [{k: v for k, v in row.items() if v is not None}
                          for row in doc["definitions"]]
    return json.loads(json.dumps(doc, ensure_ascii=False, allow_nan=False))


def _check(validator, doc):
    error = next(validator.iter_errors(doc), None)
    if error is not None:
        raise Rejected("SHAPE", error.json_path)


RESULT_ORDER = "result-order/1"
RESULT_KINDS = ("vote/1", "roles/1", "trade/1", "compare/1", "penalty/1", "round-score/1")


def result_plan_event(row):
    if not isinstance(row, dict) or row.get("kind") not in RESULT_KINDS:
        return None
    if row["kind"] == "round-score/1":
        return row["placement"]["eventId"]
    return row["eventId"]


def automatic_result_control(row):
    return row["kind"] == "penalty/1" or (row["kind"] == "roles/1"
           and (row["phase"] != "assign" or row["nextState"] is not None))


def _order_results(plan, rows):
    """Order compiled declarations in their existing slots without changing their shape."""
    from .host_fields import FieldError
    from ..runtime.wiring import FLOW_RESULT_METHODS

    path = "/initialSetup/resultOrder"
    slots = defaultdict(list)
    by_event = defaultdict(dict)
    for index, row in enumerate(rows):
        event_id = result_plan_event(row)
        if event_id is None:
            continue
        kind = row["kind"]
        if kind in by_event[event_id]:
            raise FieldError(row.get("sourcePath", path), f"事件 {event_id} 重复绑定结算 {kind}")
        slots[event_id].append(index)
        by_event[event_id][kind] = row

    events = {event["id"]: event for event in plan["events"]}
    controls = {call["id"] for call in plan["invocations"]
                if call["methodBinding"]["methodId"] in FLOW_RESULT_METHODS | {"M.END"}}
    for event_id, kinds in by_event.items():
        automatic = [row for row in kinds.values() if automatic_result_control(row)]
        if len(automatic) > 1:
            raise FieldError(path, f"事件 {event_id} 有多项自动轮转结算，请拆为不同事件")
        event = events[event_id]
        segments = event.get("segments") or {}
        if automatic and (event.get("control") or segments.get("controlInvocationId")
                          or controls.intersection(segments.get("resultInvocationIds", ()))):
            raise FieldError(automatic[0].get("sourcePath", path),
                             f"事件 {event_id} 已有自动轮转，请移除末尾控制")

    setup = plan.get("initialSetup") or {}
    if "resultOrder" not in setup:
        return rows
    spec = setup["resultOrder"]
    if (not isinstance(spec, dict) or set(spec) != {"version", "events"}
            or spec["version"] != RESULT_ORDER or not isinstance(spec["events"], list)):
        raise FieldError(path, "请使用 result-order/1 的事件与结算顺序")
    ordered = list(rows)
    seen = set()
    for index, entry in enumerate(spec["events"]):
        location = f"{path}/events/{index}"
        if (not isinstance(entry, dict) or set(entry) != {"eventId", "kinds"}
                or not isinstance(entry["eventId"], str) or entry["eventId"] not in by_event
                or entry["eventId"] in seen):
            raise FieldError(location + "/eventId", "请选择有结算且未登记顺序的事件")
        event_id = entry["eventId"]
        seen.add(event_id)
        kinds, available = entry["kinds"], by_event[event_id]
        if (not isinstance(kinds, list) or not kinds
                or any(not isinstance(kind, str) or kind not in available for kind in kinds)
                or len(set(kinds)) != len(kinds)):
            raise FieldError(location + "/kinds", "请选择此事件当前绑定的结算，每种只能列出一次")
        for slot, kind in zip(slots[event_id], dict.fromkeys([*kinds, *available])):
            ordered[slot] = available[kind]
    return tuple(ordered)


def compile_expanded_package(package, catalog, profile, compiler_version):
    """Preserve the original source identity and the actual, ordered executable calls."""
    from .compile import _compile_ordinary, _author_digest, _diag
    from .argument_sources import validate_sources
    from .host_fields import KIND, FieldError, compile_fields
    from ..domain.resource_rules import ResourceError, validate_resources
    from .pattern_config import DICTIONARY_KIND, PatternConfigError, compile_dictionaries
    if package.semanticVersion != "0.2.12" or catalog.get("schemaVersion") != "0.2.12":
        return None, [_diag("COMPILE-001", "error", "请使用与规则包一致的 0.2.12 语义和方法目录",
                            field_path="semanticVersion")]
    try:
        author_validator, output_validator = _validators()
        doc = _document(package)
        _check(author_validator, doc)
        dictionaries = compile_dictionaries(doc.get("patterns", ()), doc["definitions"])
        plan, provenance = lower(doc)
        from .hand_score import compile_hand_scores
        hands = compile_hand_scores(plan, dictionaries)
        from .input_collection import compile_collections
        for i, call in enumerate(plan["invocations"]):
            args = call.get("parameters") or {}
            if call["methodBinding"]["methodId"] == "Z.TRANSFER" and "sourceEnd" in args:
                source = call["receiverBinding"]["instanceId"]
                target = args.get("target")
                if (set(args) != {"sourceEnd", "count", "target"} or args["sourceEnd"] not in ("front", "back")
                        or type(args["count"]) is not int or args["count"] != 1
                        or not isinstance(target, dict) or set(target) != {"region"}
                        or target["region"] == source or target["region"] not in
                        [d["id"] for d in doc["definitions"] if d["kind"] == "region"]):
                    raise FieldError(f"/invocations/{i}/parameters", "请从有序牌堆首尾取一张，移动到另一区域")
                call["parameters"] = {"members":{"$wallEnd":args["sourceEnd"]}, "target":target}
        collections = compile_collections(plan)
        from .response_windows import compile_responses
        responses = compile_responses(plan)
        from .observer_rules import compile_observers
        observers = compile_observers(plan)
        fields, field_calls = compile_fields(plan)
        if hands:
            ports = {f["id"]: f for f in fields}
            events = {e["id"] for e in plan["events"]}
            for hand in hands:
                if hand["winningFactPort"] not in events:
                    raise FieldError(hand["sourcePath"] + "/winningFactPort", "请选择提交和牌的实际来源事件")
                for name, fact in hand["factBindings"].items():
                    field = ports.get(fact["port"])
                    expected = {"text":"string","integer":"integer","boolean":"bool"}[fact["type"]]
                    if not field or field["type"] != expected:
                        raise FieldError(hand["sourcePath"] + "/factBindings/" + name, "请选择类型相符的宿主属性")
        from .collection_batch import compile_batches
        batches = compile_batches(plan, fields)
        from .round_score import compile_scores
        scores = compile_scores(plan, fields, batches)
        from .match_end import compile_end_rules
        ends = compile_end_rules(plan, fields)
        from .host_lifecycle import compile_lifecycle
        lifecycle, lifecycle_calls = compile_lifecycle(plan)
        from .board_movement import compile_movement
        movement, movement_calls = compile_movement(plan)
        from .branch_routes import compile_branches
        branches = compile_branches(plan, fields)
        from .vote_result import compile_votes
        votes = compile_votes(plan, fields)
        games = []
        additions = plan.get("initialSetup") or {}
        if "turnPolicy" in additions:
            from ..runtime.turn_policy import compile_policy
            games.append(compile_policy(plan))
        if "roleRules" in additions:
            from .role_rules import compile_roles
            games.extend(compile_roles(plan, fields))
        if "tradeRules" in additions:
            from .trade_rules import compile_trades
            games.extend(compile_trades(plan))
        if "compareRules" in additions:
            from .compare_rules import compile_compares
            games.extend(compile_compares(plan, fields))
        if "penaltyRules" in additions:
            from .penalty_rules import compile_penalties
            games.extend(compile_penalties(plan, fields))
        private_inputs = {(r["flowId"], r["inputId"]) for r in games
                          if r["kind"] == "roles/1" and "inputId" in r}
        if any((r["flowId"], r.get("inputId")) in private_inputs
               for r in [*votes, *games] if r["kind"] != "roles/1"):
            raise FieldError("/initialSetup/roleRules", "秘密选择轮请单独使用，不能兼作计票、比牌或拍卖")
        from .facility_dice import compile_facility_dice
        facilities, facility_calls = compile_facility_dice(plan)
        from .instance_markers import compile_markers
        markers, marker_calls = compile_markers(plan)
        if markers:
            catalog = marker_catalog(catalog)
            for call in plan["invocations"]:
                if call["methodBinding"]["methodId"] == "T.MARKER_COUNT":
                    call["parameters"].setdefault("operation", "consume")
            check_marker_alternatives(plan)
        cards = {c["id"] for c in (plan.get("initialSetup") or {}).get("cards", ())}
        for i, call in enumerate(plan["invocations"]):
            if call["methodBinding"]["methodId"] == "T.DESTROY":
                receiver = call.get("receiverBinding") or {}
                if (receiver.get("kind") != "material" or receiver.get("instanceId") not in cards
                        or call.get("parameters") or not any(call["id"] in (e.get("segments") or {}).get("resultInvocationIds", ())
                            for e in plan["events"] if e["id"] == call.get("eventId"))):
                    raise FieldError(f"/invocations/{i}", "销毁需要结果段中已有的开局卡牌实例")
                marker_calls.add(call["id"])
        recycle_calls = validate_resources(plan)
        setup = package.initialSetup
        if setup:
            setup = {k: v for k, v in setup.items() if k not in ("resourceRules", "hostLifecycle", "movementRules", "branchRules", "voteRules", "compareRules", "penaltyRules", "tradeRules", "roleRules", "resultOrder", "facilityDice", "markerRules", "markerSelectors", "responseRules", "observerRules", "endRules")}
        scopes = {}
        for event in plan["events"]:
            if "subscriptionScope" in event:
                if (not event.get("trigger") or event.get("subscriptionScope") != "match"
                        or not event.get("id")):
                    raise Rejected("SCOPE", f"events.{event.get('id')}.subscriptionScope")
                scopes[event["id"]] = event.pop("subscriptionScope")
        ordinary = replace(package, schemaVersion="0.2.11", semanticVersion="0.2.11",
                           events=plan["events"], invocations=plan["invocations"], initialSetup=setup,
                           queries=tuple(row for row in package.queries if row.get("kind") not in (KIND, "collectionPipeline", "round-score/1", "hand-score/1")),
                           patterns=tuple(row for row in package.patterns
                                          if not isinstance(row, dict) or row.get("kind") != DICTIONARY_KIND),
                           actionExpansion=None)
        source_calls = validate_sources(plan, provenance)
        compiled, problems = _compile_ordinary(ordinary, catalog, profile, compiler_version, source_calls, field_calls | recycle_calls | lifecycle_calls | movement_calls | facility_calls | marker_calls, collections)
        if not compiled or problems:
            return None, problems
        event_index = {key: {**row, "subscriptionScope": scopes[key]} if key in scopes else row
                       for key, row in compiled.eventIndex.items()}
        plans = (*compiled.readPlans, *dictionaries, *fields, *lifecycle, *movement, *branches, *votes,
                 *games, *facilities, *markers, *responses, *observers, *batches, *scores, *ends, *hands)
        product = replace(compiled, eventIndex=event_index, schemaVersion=package.schemaVersion,
                          semanticVersion=package.semanticVersion,
                          readPlans=_order_results(plan, plans),
                          authorDigest=_author_digest(package), actionExpansionIndex=provenance)
        product = replace(product, sourceMap={**(product.sourceMap or {}),
                                              "actionExpansion/1": plan_digest(product)})
        _check(output_validator, export_compiled(product))
        return product, []
    except (FieldError, ResourceError) as exc:
        return None, [_diag("COMPILE-003", "error", str(exc), field_path=exc.path)]
    except PatternConfigError as exc:
        return None, [_diag("COMPILE-003", "error", f"请检查牌型字典 · {exc}", field_path=exc.path)]
    except Rejected as exc:
        return None, [_diag("COMPILE-003", "error", f"请检查动作配置（{exc.code}） · {exc.path}",
                            field_path=exc.path)]
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        return None, [_diag("COMPILE-001", "error", f"动作配置格式有误 · {exc}",
                            field_path="actionExpansion")]
