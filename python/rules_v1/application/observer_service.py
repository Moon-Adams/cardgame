"""I6 authority for trusted local observer sessions over committed MatchRuntime state.

The host serializes calls with its runtime commands and persists observer_state with
the corresponding runtime checkpoint. Only project/submit/lock results cross I6.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hmac
import json
from secrets import token_hex, token_urlsafe
from typing import TYPE_CHECKING, Mapping

from ..compiler.observer_rules import KIND, _scalar
from ..domain.region import allows_observation
from ..runtime.host_end import SEAL_MARK
from ..domain.errors import BusinessFailure
from ..runtime.input_collection import choices, deadlines, validate as validate_input
from ..runtime.input_request import InputRequest

if TYPE_CHECKING:
    from ..runtime.match_runtime import MatchRuntime

_BINDING = ("matchId", "snapshotId", "revision", "viewGeneration")
_REQUIRED = {*_BINDING, "requestId", "invocationSpecId", "parameterId", "choice"}
_OBJECT_KINDS = {"card", "map", "pawn", "site_piece", "die", "marker", "resource"}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class ObserverPrincipal:
    match_id: str
    player_id: str | None
    epoch: int
    credential: str = field(repr=False)


def _key(player):
    return "public" if player is None else "player:" + player


def _binding_state(runtime):
    state = runtime.observer_state
    if "key" not in state:
        state.update(key=token_hex(32), subjects={}, receipts={}, selections={}, recordIds={})
    return state


def _ended(runtime):
    host = getattr(runtime, "host", None)
    return runtime.state.lifecycle == "ended" or (
        host is not None and host.lifecycle.match_id == runtime.state.match_id
        and host.lifecycle.lifecycle == "ended")


def _sealed_final(runtime):
    host = getattr(runtime, "host", None)
    return (_ended(runtime) and (host is None or host.marks.has(runtime.state.match_id, SEAL_MARK)))


def _round_basis(runtime):
    batch = runtime.input_round
    return [batch.round_id, batch.locked] if batch else None


def _snapshot(runtime, state):
    snapshot = state.get("snapshot")
    if snapshot is None or snapshot["revision"] != runtime.revision:
        snapshot = {"snapshotId": token_urlsafe(24), "revision": runtime.revision}
        state["snapshot"] = snapshot
    return snapshot


def _sync_scope(runtime, state, subject):
    snapshot = _snapshot(runtime, state)
    basis = [snapshot["snapshotId"], _round_basis(runtime)]
    if subject.get("basis") != basis:
        subject.update(basis=basis, generation=subject["generation"] + 1)
    return {"matchId": runtime.state.match_id, **snapshot, "viewGeneration": subject["generation"]}


def _location(runtime, region, member):
    placement = runtime.state.placements.get(member)
    if placement is not None and placement.region_id == region.region_id:
        return [placement.membership_revision, region.mapping_revision]
    return None


def _ref(match_id, kind, instance_id):
    return {"matchId": match_id, "kind": kind, "instanceId": instance_id}


def _rules(runtime):
    return {(plan["ruleKind"], plan["id"]): plan
            for plan in runtime.compiled.readPlans if plan.get("kind") == KIND}


def _allows(audience, player, groups):
    if not isinstance(audience, Mapping):
        return False
    kind = audience.get("kind")
    return (kind == "public" or (player is not None and (
        kind == "player" and audience.get("playerId") == player
        or kind == "group" and audience.get("groupId") in groups)))


def _filtered_fields(fields, audience, allows):
    return [{"fieldId": name, "value": value} for name, value in fields.items()
            if _scalar(value) and allows(audience.get(name))]


def _deny(request_id, reason="not-available"):
    return {"requestId": request_id, "status": "rejected", "publicReason": reason}


class ObserverService:
    """A trusted host wrapper for one runtime. Principals stay inside the host."""

    def __init__(self, runtime: MatchRuntime):
        self.runtime = runtime

    def grant(self, player_id: str | None) -> ObserverPrincipal:
        if player_id is not None and player_id not in self.runtime.state.players:
            raise PermissionError("not-available")
        state = _binding_state(self.runtime)
        subject = state["subjects"].setdefault(_key(player_id), {"epoch": 0, "generation": 0})
        credential = token_urlsafe(32)
        subject.update(epoch=subject["epoch"] + 1, generation=subject["generation"] + 1,
                       credential=credential)
        return ObserverPrincipal(self.runtime.state.match_id, player_id, subject["epoch"], credential)

    def _subject(self, principal):
        if not isinstance(principal, ObserverPrincipal) or principal.match_id != self.runtime.state.match_id:
            raise PermissionError("not-available")
        if principal.player_id is not None and principal.player_id not in self.runtime.state.players:
            raise PermissionError("not-available")
        subject = self.runtime.observer_state.get("subjects", {}).get(_key(principal.player_id))
        if (not subject or subject.get("epoch") != principal.epoch
                or subject.get("credential") != principal.credential):
            raise PermissionError("not-available")
        return subject

    def revoke(self, principal: ObserverPrincipal) -> None:
        subject = self._subject(principal)
        subject.pop("credential")
        subject["generation"] += 1

    def _mac(self, material):
        key = bytes.fromhex(self.runtime.observer_state["key"])
        return hmac.digest(key, _json(material).encode("utf-8"), "sha256").hex()

    def _region_rows(self, principal, binding, rules, allows):
        runtime = self.runtime
        state = runtime.state
        match_id, player = state.match_id, principal.player_id
        regions, objects, targets = [], [], {}
        for region_id, region in state.regions.items():
            rule = rules.get(("region", region_id))
            if (rule is not None and not allows(rule["audience"])
                    or not allows_observation(state, region, player or "", "existence")):
                continue

            def can_read(facet, name):
                return allows_observation(state, region, player or "", facet) and (
                    rule is None or allows(rule.get(name, rule["audience"])))

            region_ref = _ref(match_id, "region", region_id)
            row = {"ref": region_ref}
            if can_read("count", "countAudience"):
                row["count"] = len(region.members)
            ordered = can_read("order", "positionAudience")
            show_id = can_read("identity", "identityAudience")
            members = region.members if ordered else sorted(region.members)
            fields = rule.get("fields", {}) if rule else {}
            entries = []
            for slot, member in enumerate(members):
                kind = state.member_kinds.get(member)
                if show_id and kind in _OBJECT_KINDS and (
                        not runtime.visibility or runtime.visibility(player or "", member)):
                    ref = _ref(match_id, kind, member)
                    target = {"kind": "object", "ref": ref}
                    values = state.cardValues.get(member, {}) if allows_observation(
                        state, region, player or "", "front") else {}
                    objects.append({"ref": ref, "fields": _filtered_fields(values, fields, allows)})
                elif ordered and rule is not None:
                    target = {"kind": "position", "regionRef": region_ref, "slot": slot,
                              "handle": self._mac(["position", player, principal.epoch, binding,
                                                   region_id, slot])}
                else:
                    continue
                placement = state.placements.get(member)
                facing = placement.facing if placement else None
                display = "front" if facing == "face_up" else "back" if facing == "face_down" else None
                member_fields = []
                if (display and allows_observation(state, region, player or "", display)
                        and ("orientation" in fields and allows(fields["orientation"])
                             or rule is None and target["kind"] == "object")):
                    member_fields.append({"fieldId": "orientation", "value": display})
                entries.append({"target": target, "fields": member_fields})
                position = None
                if ordered and rule is not None:
                    position = {"kind": "position", "regionRef": region_ref, "slot": slot,
                                "handle": self._mac(["position", player, principal.epoch, binding,
                                                     region_id, slot])}
                targets[(region_id, member)] = (target, position)
            if entries:
                row["members"] = entries
            regions.append(row)
        return regions, objects, targets

    def _entry(self, principal, rules, allows, targets):
        runtime = self.runtime
        player = principal.player_id
        batch = runtime.input_round
        bound = runtime.input_binding or {}
        if not (player and batch and bound.get("flowId") and not batch.locked and not runtime.input_sealed
                and player in batch.eligible_players() and not _ended(runtime)
                and bound.get("instanceId") == runtime.flow_instance(bound.get("flowId"))
                and runtime.can_accept_flow_input(bound["flowId"], player)):
            return None, []
        declaration = runtime._input_declaration(bound["flowId"], bound["stateId"]) or {}
        rule = rules.get(("invocation", declaration.get("id")))
        if not rule or not allows(rule["audience"]):
            return None, []
        collection = declaration.get("collection") or {}
        if ((batch.is_complete() and player not in batch.responses)
                or (player in batch.responses and not collection.get("allowReplace"))
                or collection and deadlines(runtime, declaration)):
            return None, []

        from ..runtime.input_collection import role_phase
        phase = role_phase(runtime)
        if phase and player not in bound["participantRefs"]:
            return None, []
        card = runtime._card_choice_declaration()
        if card:
            region_id = card["regionByPlayer"].get(player)
            available = set(runtime.card_choices_for(player))
        elif collection.get("kind") == "piece":
            region_id = collection["regionId"]
            available = set(choices(runtime, collection, player))
        else:
            region_id, available = None, ()

        if card or collection.get("kind") == "piece":
            # Anonymous card positions must be enumerated in disclosed region order.
            options = [
                (target, member, region)
                for (region, member), pair in targets.items()
                for target in (pair[1] if rule.get("positionMode") == "position" else pair[0],)
                if target and region == region_id and member in available
                and (target["kind"] == "object" or card
                     and runtime.state.region(region_id).policy.member_kinds == ("card",))
                and (rule.get("positionMode") != "position" or target["kind"] == "position")
            ]
        else:
            options = [({"kind": "value", "value": value}, value, None)
                       for value in rule["options"]]
        # The observer channel submits exactly one field. Advertise only choices
        # that the current runtime can actually accept with that field.
        parameter = rule["parameterId"]
        valid = []
        for option in options:
            _, value, _ = option
            if card and runtime._card_choice_reason(player, {parameter: value}) is not None:
                continue
            if collection:
                if parameter != collection["field"]:
                    continue
                try:
                    validate_input(runtime, player, value)
                except BusinessFailure:
                    continue
            valid.append(option)
        if not valid:
            return None, []
        options = valid
        context = {"stateInstance": bound["instanceId"], "inputVersion": runtime.revision,
                   "batchId": bound.get("roundId") or batch.round_id,
                   "roundId": batch.round_id, "roundGeneration": batch.view_generation}
        entry = {"invocationSpecId": rule["id"], "context": context,
                 "candidateSets": [{"parameterId": rule["parameterId"],
                                    "options": [target for target, _, _ in options]}]}
        return entry, options

    def _records(self, rules, allows, supplied, binding, player):
        runtime = self.runtime
        store = runtime.observer_state["recordIds"]
        records = []
        observed = runtime.observer_state.get("lockedRounds", {})
        committed = {item["roundId"]: item for item in runtime.input_history}
        history = {**observed, **committed}
        for item in history.values():
            event = item.get("declaration")
            if any(isinstance(r, dict) and r.get("kind") == "roles/1" and r.get("inputId") == event
                   for r in getattr(runtime.compiled, "readPlans", ()) or ()):
                continue
            rule = rules.get(("record", event))
            if not rule or not allows(rule["audience"]):
                continue
            round_key = item["roundId"]
            if round_key not in store:
                store[round_key] = token_urlsafe(24)
            values = {"responseCount": item.get("responseCount", len(item.get("order", ()))),
                      "reason": item.get("reason")}
            records.append({"recordId": store[round_key], "eventCode": event,
                            "fields": _filtered_fields(values, rule.get("fields", {}), allows)})

        result = None
        from .player_results import result_fields
        if not _ended(runtime) and runtime.state.score_history and (rule := rules.get(("result", "intermediate"))):
            if allows(rule["audience"]):
                metrics = result_fields(runtime, player, "intermediate")
                visible = _filtered_fields(metrics, rule.get("fields", {}), allows)
                if visible:
                    result = {"phase": "intermediate", "fields": visible}
        if _sealed_final(runtime) and (rule := rules.get(("result", "final"))):
            if allows(rule["audience"]):
                values = {"lifecycle": "ended", **result_fields(runtime, player, "final")}
                if getattr(runtime.state, "ending", None):
                    from ..runtime.host_fields import fields
                    from ..runtime.match_end import rules as end_plans
                    data = runtime.state.ending
                    plan = next(p for p in end_plans(runtime) if p["id"] == data["id"])
                    declared = fields(runtime.compiled)
                    for key, row in zip(plan["fieldIds"], data["results"], strict=True):
                        view = declared[key]["view"]
                        if view == "public" or (view == "owner" and allows({"kind":"player", "playerId":row["playerId"]})):
                            values[key] = row["value"]
                else:
                    values.update(("score:" + player, score)
                                  for player, score in runtime.scores.scores.items())
                result = {"phase": "final", "fields": _filtered_fields(values, rule.get("fields", {}), allows)}
        if supplied is None:
            return records, result
        if any(supplied.get(name) != binding[name] for name in ("matchId", "snapshotId", "revision")):
            raise ValueError("authorized records belong to another snapshot")
        for item in supplied.get("records", ()):
            rule = rules.get(("record", item["eventCode"]))
            if rule and allows(rule["audience"]) and allows(item["audience"]):
                fields = _supplied_fields(item, rule, allows)
                records.append({"recordId": item["recordId"], "eventCode": item["eventCode"],
                                "fields": fields})
        item = supplied.get("result")
        if (item and (item["phase"] != "final" or _sealed_final(runtime))
                and (rule := rules.get(("result", item["phase"])))):
            if allows(rule["audience"]) and allows(item["audience"]):
                result = {"phase": item["phase"], "fields": _supplied_fields(item, rule, allows)}
        return records, result

    def _project(self, principal, supplied=None):
        subject = self._subject(principal)
        runtime = self.runtime
        state = runtime.observer_state
        binding = _sync_scope(runtime, state, subject)
        rules = _rules(runtime)
        player = principal.player_id
        groups = {name for (kind, name), rule in rules.items()
                  if kind == "group" and player in rule["players"]}

        def allows(audience):
            return _allows(audience, player, groups)

        regions, objects, targets = self._region_rows(principal, binding, rules, allows)
        entry, options = self._entry(principal, rules, allows, targets)
        records, result = self._records(rules, allows, supplied, binding, player)
        if runtime.state.role_data:
            from ..runtime.role_rules import visible_roles
            records.extend(visible_roles(runtime, player))
        if runtime.state.vote_history:
            from ..runtime.vote_result import visible_votes
            records.extend(visible_votes(runtime))
        if runtime.state.score_history and (not _ended(runtime) or _sealed_final(runtime)):
            from ..runtime.round_score import visible_scores
            phase = "final" if _ended(runtime) else "intermediate"
            disclosure = rules.get(("result", phase))
            for record in visible_scores(runtime, player):
                if disclosure:
                    fields = disclosure.get("fields", {})
                    subject = next(f["value"] for f in record["fields"] if f["fieldId"] == "playerId")
                    audience = disclosure["audience"]
                    def readable(name):
                        key = "roundNumber" if name == "roundNumber" else f"{name}:{subject}"
                        return key not in fields or (allows(audience) and allows(fields[key]))
                    record["fields"] = [f for f in record["fields"] if readable(f["fieldId"])]
                    if not any(f["fieldId"] not in ("playerId", "roundNumber") for f in record["fields"]):
                        continue
                records.append(record)

        def may_show_slots(key):
            region = runtime.state.regions.get(key)
            rule = rules.get(("region", key))
            return (region is not None and allows_observation(runtime.state, region, player or "", "existence")
                    and allows_observation(runtime.state, region, player or "", "order")
                    and (rule is None or (allows(rule["audience"]) and
                         allows(rule.get("positionAudience", rule["audience"])))))

        for seq, batch in enumerate(runtime.state.batch_history):
            if not all(may_show_slots(k) for k in batch["regions"]):
                continue
            for item in batch["disclosures"]:
                if item["group"] in groups:
                    key = self._mac(["batch", player, batch["itemId"], seq, item["id"]])
                    records.append({"recordId": key, "eventCode": item["id"], "fields": [
                        {"fieldId": name, "value": "、".join(map(str, value)) if isinstance(value, list) else value}
                        for name, value in item["fields"].items()]})
        receipts = state["receipts"].get(_key(player), {})
        observer = (_ref(binding["matchId"], "player", player) if player is not None
                    else {"matchId": binding["matchId"], "kind": "public"})
        phase = "result" if _ended(runtime) else (
            "input" if runtime.input_round and not runtime.input_round.locked else runtime.state.lifecycle)
        view = {"schemaVersion": "player-view/1", **binding, "observerRef": observer, "phase": phase,
                "visibleObjects": objects, "visibleRegions": regions,
                "availableInvocations": [entry] if entry else [],
                "publicReceipts": [item["reply"] for item in receipts.values()],
                "visibleRecords": records, "result": result}
        return view, options

    def project(self, principal: ObserverPrincipal, authorized_records: Mapping | None = None) -> dict:
        view, _ = self._project(principal, authorized_records)
        return deepcopy(view)

    def submit(self, principal: ObserverPrincipal, request: Mapping) -> dict:
        if not isinstance(request, Mapping):
            return _deny("invalid-request", "invalid-input")
        request_id = request.get("requestId")
        if not isinstance(request_id, str) or not request_id.strip():
            return _deny("invalid-request", "invalid-input")
        try:
            self._subject(principal)
        except PermissionError:
            return _deny(request_id)
        runtime = self.runtime
        player = principal.player_id
        if player is None or request.get("matchId") != principal.match_id:
            return _deny(request_id)
        state = runtime.observer_state
        subject_key = _key(player)
        owner = state["receipts"].setdefault(subject_key, {})
        try:
            content = _json(dict(request))
        except (ValueError, TypeError, RecursionError):
            return _deny(request_id, "invalid-input")
        if saved := owner.get(request_id):
            if saved["content"] == content:
                return deepcopy(saved["reply"])
            return {"requestId": request_id, "status": "conflict", "publicReason": "request-conflict"}
        if not _REQUIRED <= request.keys() or request.keys() - _REQUIRED - {"context"}:
            return _deny(request_id, "invalid-input")
        view, options = self._project(principal)
        if any(_json(view[field]) != _json(request[field]) for field in _BINDING):
            return _deny(request_id, "view-expired")
        batch = runtime.input_round
        if batch is None or batch.locked or runtime.input_sealed or _ended(runtime):
            return _deny(request_id, "round-closed")
        if not view["availableInvocations"]:
            return _deny(request_id)
        entry = view["availableInvocations"][0]
        group = entry["candidateSets"][0]
        if (request["invocationSpecId"] != entry["invocationSpecId"]
                or request["parameterId"] != group["parameterId"]
                or ("context" in request and _json(request["context"]) != _json(entry["context"]))):
            return _deny(request_id)
        choice = _json(request["choice"])
        selected = next(((target, member, region) for target, member, region in options
                         if _json(target) == choice), None)
        if selected is None:
            return _deny(request_id)
        target, value, region_id = selected
        round_binding = runtime.input_binding
        field_id = group["parameterId"]
        saved_position = None
        if region_id is not None:
            region = runtime.state.region(region_id)
            location = _location(runtime, region, value)
            if location is None:
                return _deny(request_id)
            rule = _rules(runtime)[("invocation", entry["invocationSpecId"])]
            saved_position = {"member": value, "region": region_id, "location": location,
                              "mode": rule.get("positionMode", "instance"),
                              "generation": view["viewGeneration"], "order": region.order_version,
                              "slot": target.get("slot")}
        reply = runtime.submit_input(InputRequest(
            "i6-" + self._mac(["request", player, request_id]), principal.match_id,
            round_binding["flowId"], round_binding["stateId"], player, {field_id: value},
            roundId=batch.round_id, roundGeneration=batch.view_generation))
        public = ({"requestId": request_id, "status": "accepted", "acceptedVersion": reply.revision}
                  if reply.status == "accepted" else _deny(request_id))
        owner[request_id] = {"content": content, "reply": public, "round": batch.round_id}
        if reply.status == "accepted":
            state["selections"][subject_key] = {
                "position": saved_position, "player": player, "requestId": request_id,
                "round": batch.round_id, "field": field_id, "value": value}
        return deepcopy(public)

    def lock(self, principal: ObserverPrincipal, request_id: str) -> dict:
        if not isinstance(request_id, str) or not request_id.strip():
            return _deny("invalid-request", "invalid-input")
        try:
            self._subject(principal)
        except PermissionError:
            return _deny(request_id)
        if principal.player_id is None:
            return _deny(request_id)
        runtime = self.runtime
        state = runtime.observer_state
        key = _key(principal.player_id)
        saved = state["receipts"].get(key, {}).get(request_id)
        if not saved or saved["reply"]["status"] != "accepted":
            return _deny(request_id)
        if saved.get("lock"):
            return deepcopy(saved["lock"])
        selection = state["selections"].get(key)
        batch = runtime.input_round
        if not selection or selection["requestId"] != request_id or not batch or selection["round"] != batch.round_id:
            return _deny(request_id, "round-closed")
        before = (runtime.input_binding or {}).get("beforeResponse")
        if before and not any(r.get("eventId") == before and r.get("sourceInstance") == runtime.input_binding["instanceId"]
                              for r in runtime.responses.get("history", ())):
            return _deny(request_id, "not-available")
        if batch.locked:
            record_observer_lock(runtime, batch)
            return deepcopy(saved.get("lock", _deny(request_id, "round-closed")))
        invalid = revalidate_observer_inputs(runtime)
        if key in invalid:
            return _deny(request_id, invalid[key])
        if invalid:
            return _deny(request_id)
        runtime.seal_input_round()
        if not batch.locked:
            return _deny(request_id)
        record_observer_lock(runtime, batch)
        return deepcopy(saved.get("lock", _deny(request_id, "round-closed")))


def _supplied_fields(item, rule, allows):
    permitted = rule.get("fields", {})
    return [{"fieldId": entry["field"]["fieldId"], "value": entry["field"]["value"]}
            for entry in item.get("fields", ())
            if allows(entry["audience"]) and allows(permitted.get(entry["field"]["fieldId"]))
            and _scalar(entry["field"]["value"])]


def invalidate_observer_grants(runtime: MatchRuntime) -> None:
    """Invalidate in-process grants when the host reopens a persisted match."""
    for subject in runtime.observer_state.get("subjects", {}).values():
        if "credential" in subject:
            subject.pop("credential")
            subject["generation"] += 1


def record_observer_lock(runtime: MatchRuntime, batch) -> None:
    """Remember an I6 lock only after the authority has actually sealed the input."""
    state = runtime.observer_state
    if not batch.locked:
        return
    binding = runtime.input_binding or {}
    if binding.get("roundId") == batch.round_id:
        declaration = runtime._input_declaration(binding["flowId"], binding["stateId"]) or {}
        state.setdefault("lockedRounds", {}).setdefault(batch.round_id, {
            "roundId": batch.round_id, "declaration": declaration.get("id"),
            "responseCount": len(batch.responses), "reason": "complete"})
    for key, selection in list(state.get("selections", {}).items()):
        if selection["round"] != batch.round_id:
            continue
        request_id = selection["requestId"]
        receipt = state["receipts"][key][request_id]
        current = batch.responses.get(selection["player"], {})
        name = selection["field"]
        if name in current and _json(current[name]) == _json(selection["value"]):
            receipt["lock"] = {"requestId": request_id, "status": "locked"}
        else:
            receipt["lock"] = _deny(request_id)
        del state["selections"][key]


def revalidate_observer_inputs(runtime: MatchRuntime) -> dict[str, str]:
    """Before sealing, withdraw stale I6 responses without disclosing another player's selection."""
    state = runtime.observer_state
    selections = state.get("selections", {})
    batch = runtime.input_round
    if not batch or batch.locked:
        return {}
    invalid = {}
    for key, selection in list(selections.items()):
        if selection["round"] != batch.round_id:
            del selections[key]
            continue
        player, name = selection["player"], selection["field"]
        current = batch.responses.get(player, {})
        if name not in current or _json(current[name]) != _json(selection["value"]):
            del selections[key]
            continue
        position = selection["position"]
        if position is None:
            continue
        member = position["member"]
        region = runtime.state.regions.get(position["region"])
        # A hand-off invalidates the old view, not the already accepted board slot.
        if position["mode"] == "position" and (
                region is None
                or position["order"] != region.order_version or position["slot"] >= len(region.members)
                or region.members[position["slot"]] != member):
            invalid[key] = "view-expired"
        elif region is None or _location(runtime, region, member) != position["location"]:
            invalid[key] = "not-available"
        if key in invalid:
            batch.withdraw(player)
            getattr(batch, "evidence", {}).pop(player, None)
            batch.view_generation += 1
            del selections[key]
            state["receipts"][key][selection["requestId"]]["lock"] = _deny(
                selection["requestId"], invalid[key])
    return invalid


def project_observer(principal: ObserverPrincipal, committed_snapshot: MatchRuntime,
                     authorized_records: Mapping | None = None) -> dict:
    """Read one committed runtime under its host's serialized command boundary."""
    return ObserverService(committed_snapshot).project(principal, authorized_records)

