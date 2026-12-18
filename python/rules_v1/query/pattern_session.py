"""One match's authorized Q.PATTERN queries, scope records and table baselines."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
import json
from math import comb
from typing import TYPE_CHECKING
from uuid import uuid4

from rules_v1.compiler.pattern_config import (
    DICTIONARY_KIND, PatternConfigError, check_shape, digest, projected, to_engine_dictionary,
    validate_compiled_dictionary,
)
from rules_v1.domain.attach import attachment_chain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.region import allows_observation
from rules_v1.query.pattern_dictionary import PatternMatch, compare, recognize
from rules_v1.runtime.init import card_field

if TYPE_CHECKING:
    from rules_v1.model.instance import MatchState
    from rules_v1.runtime.match_runtime import MatchRuntime


_INVALID = "PATTERN-INVALID-INPUT"
_BASIS = "PATTERN-BASIS-STALE"
_DICTIONARY = "PATTERN-DICTIONARY-STALE"
_CHOICE = "PATTERN-NOT-A-CANDIDATE"
_FACETS = ("existence", "identity", "front")


class PatternQueryError(BusinessFailure):
    def __init__(self, code: str, path: str, message: str) -> None:
        self.path = path
        super().__init__(code, message)

    def as_result(self) -> dict:
        return {"status": "error", "code": self.code, "path": self.path, "message": self.message}


@dataclass(frozen=True)
class _Access:
    actor_id: str | None
    flow_id: str | None
    rule_internal: bool


@dataclass(frozen=True)
class _Locked:
    basis: dict
    flow_id: str
    flow_instance: str
    cards_by_player: dict[str, tuple[str, ...]]
    state: MatchState


@dataclass
class _Run:
    result: dict
    access: _Access
    flow_instance: str | None
    facts: dict
    matches: dict[str, PatternMatch]
    allowances: tuple[str, ...]
    table_context: str | None
    context_revision: int
    selected: str | None = None


@dataclass(frozen=True)
class _Table:
    ref: dict
    run: _Run
    match: PatternMatch
    public: bool


def _work(row: dict, member_count: int) -> int:
    work = len(row["definitions"])
    limit = row["maxWork"]
    for pattern in row["definitions"]:
        if work > limit:
            break
        if member_count != pattern["memberCount"]:
            continue
        if "sequence" in pattern:
            work += 1
            continue
        paths = 1
        remaining = member_count
        for group in pattern["groups"]:
            count = group["count"]
            paths *= comb(remaining, count)
            work += paths
            if work > limit:
                return work
            remaining -= count
    return work


def _definition_live(state: MatchState, card_id: str, card_index: Mapping) -> str | None:
    if card_id not in state.cardValues or state.member_kinds.get(card_id, "card") != "card":
        return None
    if card_id in state.material_instances:
        return state.material_instances[card_id]
    entry = (card_index.get("instances") or {}).get(card_id)
    return entry.get("definitionId") if isinstance(entry, Mapping) else None


def _valid_value(value: object) -> bool:
    return ((isinstance(value, str) and bool(value))
            or (type(value) is int and abs(value) <= 9007199254740991))


class PatternSession:
    """Hold Q.PATTERN records across queries for one runtime and its authorized callers.

    Called at the runtime's synchronous boundary. Actor, flow and internal authority
    come from the trusted caller. These options are not fields of the wire request.
    """

    def __init__(self, runtime: MatchRuntime) -> None:
        self.runtime = runtime
        self._match = runtime.state.match_id
        self._runs: dict[str, _Run] = {}
        self._locked: _Locked | None = None
        self._tables: dict[str, _Table] = {}
        self._context_versions: dict[str, int] = {}

    def committed_basis(self) -> dict:
        return {"kind": "committed_state", "matchId": self._match,
                "snapshotId": f"committed:{self.runtime.revision}"}

    def _sealed_cards(self) -> tuple[str, str, str, dict[str, tuple[str, ...]]]:
        runtime = self.runtime
        round_ = runtime.input_round
        binding = runtime.input_binding or {}
        flow_id, instance = binding.get("flowId"), binding.get("instanceId")
        if (round_ is None or not round_.locked or not round_.is_complete() or not runtime.input_sealed
                or not isinstance(flow_id, str) or not isinstance(instance, str)
                or not runtime.is_active_flow(flow_id)
                or runtime.flow_instance(flow_id) != instance
                or binding.get("stateId") != runtime.flow_states.get(flow_id)
                or binding.get("roundId") != round_.round_id):
            raise PatternQueryError(_BASIS, "/basis", "需要当前实状态已封口的选牌输入")
        declaration = runtime._input_declaration(flow_id, runtime.flow_states[flow_id]) or {}
        choice = declaration.get("cardChoice") or {}
        spec = declaration.get("collection") or {}
        multiple = spec.get("kind") == "pattern"
        field = spec.get("field") if multiple else choice.get("inputField")
        if not isinstance(field, str):
            raise PatternQueryError(_BASIS, "/basis", "当前封口没有选牌声明")
        selected = {}
        responses = round_.result()["responses"]
        for player, bucket in runtime.locked_snapshot(flow_id).items():
            card_id = bucket.get(field)
            if card_id and isinstance(card_id, dict if multiple else str):
                response = responses.get(player)
                if not isinstance(response, Mapping) or response.get(field) != card_id:
                    raise PatternQueryError(_BASIS, "/basis", "封口内容与锁定输入不一致")
                selected[player] = tuple(card_id["members"]) if multiple else (card_id,)
        if not selected:
            raise PatternQueryError(_BASIS, "/basis", "当前封口没有已选牌")
        return flow_id, instance, round_.round_id, selected

    def freeze_locked_input(self) -> dict:
        """Capture real sealed input and card state at the caller's seal boundary."""
        self._check_match()
        flow_id, instance, round_id, selected = self._sealed_cards()
        if self._locked is not None and self._locked.basis["inputId"] == round_id:
            if (self._locked.flow_id != flow_id or self._locked.flow_instance != instance
                    or self._locked.cards_by_player != selected):
                raise PatternQueryError(_BASIS, "/basis", "封口选牌依据已经变化")
            return deepcopy(self._locked.basis)
        state = self.runtime.state
        decl = self.runtime._input_declaration(flow_id, self.runtime.flow_states[flow_id]) or {}
        sources = decl.get("cardChoice", {}).get("regionByPlayer", {})
        spec = decl.get("collection") or {}
        card_index = self.runtime.compiled.cardIndex or {}
        for player, cards in selected.items():
            if spec.get("kind") == "pattern":
                locked = self.runtime.sealed_values[player][spec["field"]]
                if locked["cards"] != {k: state.cardValues.get(k) for k in cards}:
                    raise PatternQueryError(_BASIS, "/basis", "牌面在封口后已改变")
            for card_id in cards:
                placement = state.placements.get(card_id)
                if (placement is None or placement.region_id != spec.get("regionId", sources.get(player))
                        or _definition_live(state, card_id, card_index) is None):
                    raise PatternQueryError(_BASIS, "/basis", "封口选牌已脱离有效来源区")
        basis = {"kind": "locked_input", "matchId": self._match, "inputId": round_id,
                 "snapshotId": f"locked:{uuid4().hex}"}
        self._locked = _Locked(basis, flow_id, instance, selected, deepcopy(state))
        return deepcopy(basis)

    def _check_match(self) -> None:
        if self.runtime.state.match_id != self._match:
            raise PatternQueryError(_BASIS, "/basis/matchId", "会话不再对应当前对局")

    def _flow_instance(self, flow_id: str | None) -> str | None:
        if flow_id is None:
            return None
        instance = self.runtime.flow_instance(flow_id)
        if not instance or not self.runtime.is_active_flow(flow_id):
            raise PatternQueryError(_BASIS, "/basis", "选用解释所依据的实状态已经关闭")
        return instance

    def _dictionary(self, reference: Mapping) -> dict:
        if (self.runtime.compiled.schemaVersion, self.runtime.compiled.semanticVersion) != ("0.2.12", "0.2.12"):
            raise PatternQueryError(_DICTIONARY, "/dictionary", "本局未装配牌型字典接口")
        rows = [row for row in self.runtime.compiled.readPlans
                if isinstance(row, dict) and row.get("kind") == DICTIONARY_KIND
                and row.get("id") == reference["id"]]
        if len(rows) != 1 or rows[0].get("version") != reference["version"]:
            raise PatternQueryError(_DICTIONARY, "/dictionary", "字典或字典版本已失效")
        try:
            validate_compiled_dictionary(rows[0])
        except PatternConfigError as error:
            raise PatternQueryError(_DICTIONARY, "/dictionary", "编译字典无法验证") from error
        return rows[0]

    def _live_basis(self, basis: dict, access: _Access) -> MatchState:
        if basis["kind"] == "committed_state":
            if basis != self.committed_basis():
                raise PatternQueryError(_BASIS, "/basis", "已提交状态版本已经变化")
            return self.runtime.state
        locked = self._locked
        if locked is None or basis != locked.basis:
            raise PatternQueryError(_BASIS, "/basis", "选牌输入未封口或依据失效")
        flow, instance, round_id, cards = self._sealed_cards()
        if (flow, instance, round_id, cards) != (
                locked.flow_id, locked.flow_instance, locked.basis["inputId"], locked.cards_by_player):
            raise PatternQueryError(_BASIS, "/basis", "选牌轮或实状态已经变化")
        if access.flow_id is not None and access.flow_id != flow:
            raise PatternQueryError(_BASIS, "/basis", "选牌轮与调用实状态不一致")
        return locked.state

    def _visible(self, state: MatchState, member: str, actor: str | None,
                 chain: tuple[str, ...]) -> bool:
        policy = self.runtime.visibility
        if policy is not None:
            if actor is None and (not state.players or not all(policy(player, member) for player in state.players)):
                return False
            if actor is not None and not policy(actor, member):
                return False
        for item in (member, *chain):
            placement = state.placements.get(item)
            if placement is None:
                continue
            if placement.facing != "face_up":
                return False
            if placement.region_id is None:
                continue
            region = state.regions.get(placement.region_id)
            if region is None or region.match_id != self._match:
                return False
            if actor is None:
                if any(region.policy.visibility.get(facet, "public") != "public" for facet in _FACETS):
                    return False
            elif not all(allows_observation(state, region, actor, facet) for facet in _FACETS):
                return False
            return True
        return not chain  # A known standalone card has no zone policy.

    def _facts(self, state: MatchState, members: tuple[str, ...], row: dict,
               access: _Access, locked: bool) -> dict:
        card_index = self.runtime.compiled.cardIndex or {}
        definitions = card_index.get("definitions") or {}
        allowed = row.get("allowedDefinitionIds")
        facts = {}
        for member in members:
            definition = _definition_live(state, member, card_index)
            if definition is None or (allowed is not None and definition not in allowed):
                raise PatternQueryError(_INVALID, "/members", "包含不可用的本局卡牌")
            try:
                chain = tuple(attachment_chain(state.attachments, member)[1:])
            except BusinessFailure as error:
                raise PatternQueryError(_INVALID, "/members", "卡牌位置无法验证") from error
            if not locked or not access.rule_internal:
                if not self._visible(state, member, access.actor_id, chain):
                    raise PatternQueryError(_INVALID, "/members", "包含不可读取的本局卡牌")
            fields = {}
            for field in row["readFields"]:
                try:
                    value = card_field(state, member, field, definitions, card_index)
                except (BusinessFailure, KeyError) as error:
                    raise PatternQueryError(_INVALID, "/members", "卡牌缺少可读判定字段") from error
                order = row["fieldOrders"].get(field)
                if not _valid_value(value) or (order is not None and value not in order):
                    raise PatternQueryError(_INVALID, "/members", "卡牌字段不符合字典类型或次序")
                fields[field] = value
            stamps = tuple(state.position_stamp(item) for item in (member, *chain))
            facts[member] = (definition, fields, stamps)
        return facts

    def _members(self, request: dict, access: _Access) -> tuple[str, ...]:
        cards = request["members"]
        if any(card["matchId"] != self._match for card in cards):
            raise PatternQueryError(_INVALID, "/members", "需要本局卡牌")
        members = tuple(sorted(card["instanceId"] for card in cards))
        if len(set(members)) != len(members):
            raise PatternQueryError(_INVALID, "/members", "卡牌实例不得重复")
        if request["basis"]["kind"] == "locked_input":
            selected = self._locked.cards_by_player
            authorized = ({m for group in selected.values() for m in group} if access.rule_internal
                          else set(selected.get(access.actor_id, ())))
            if not set(members).issubset(authorized):
                raise PatternQueryError(_INVALID, "/members", "只可读取获授权的本轮封口选牌")
        return members

    def _read_table(self, reference: dict, access: _Access) -> _Table:
        table = self._tables.get(reference["contextId"])
        if table is None or table.ref != reference or not (table.public or self._record_allows(table.run, access)):
            raise PatternQueryError(_BASIS, "/table", "桌面比较记录不可用或已过期")
        return table

    @staticmethod
    def _record_allows(run: _Run, access: _Access) -> bool:
        if run.access.rule_internal:
            return access.rule_internal and access.actor_id == run.access.actor_id
        return run.access.actor_id is None or run.access.actor_id == access.actor_id

    def _card_ref(self, member: str) -> dict:
        return {"matchId": self._match, "kind": "card", "instanceId": member}

    def _explanation(self, scope_id: str, explanation_id: str, match: PatternMatch) -> dict:
        return {
            "ref": {"scopeId": scope_id, "explanationId": explanation_id},
            "patternId": match.pattern_id,
            "members": [self._card_ref(member) for member in match.members],
            "groups": [[self._card_ref(member) for member in group] for group in match.groups],
            "compareKeys": [{"field": field, "value": json.loads(token)[1]}
                            for field, token in match.compare_keys],
            "note": match.note,
        }

    def _history(self, request: dict, access: _Access) -> dict:
        run = self._runs.get(request["basis"]["recordId"])
        if run is None or not self._record_allows(run, access):
            raise PatternQueryError(_BASIS, "/basis/recordId", "历史牌型记录不可用")
        dictionary = run.result["context"]["dictionary"]
        if any(dictionary[key] != request["dictionary"][key] for key in ("id", "version")):
            raise PatternQueryError(_DICTIONARY, "/dictionary", "历史记录的字典或版本不一致")
        return deepcopy(run.result)

    def query(self, request: dict, *, actor_id: str | None = None, flow_id: str | None = None,
              rule_internal: bool = False, table_context_id: str | None = None) -> dict:
        """Evaluate a schema-shaped request and return a success or public error."""
        try:
            self._check_match()
            check_shape(request, "QueryInput")
            access = _Access(actor_id, flow_id, rule_internal)
            if actor_id is not None and actor_id not in self.runtime.state.players:
                raise PatternQueryError(_INVALID, "/basis", "观察者不属于本局")
            if request["basis"]["matchId"] != self._match:
                raise PatternQueryError(_BASIS, "/basis/matchId", "读取依据不属于本局")
            if "primaryPurpose" in request and not rule_internal:
                raise PatternQueryError(_INVALID, "/primaryPurpose", "自动主项仅供明确的内部计算")
            if request["mode"] == "history":
                return self._history(request, access)
            return self._query_live(request, access, table_context_id)
        except PatternConfigError as error:
            return PatternQueryError(_INVALID, error.path, error.message).as_result()
        except PatternQueryError as error:
            return error.as_result()

    def _query_live(self, request: dict, access: _Access, table_context: str | None) -> dict:
        row = self._dictionary(request["dictionary"])
        state = self._live_basis(request["basis"], access)
        members = self._members(request, access)
        work = _work(row, len(members))
        if work > row["maxWork"]:
            raise PatternQueryError("PATTERN-BUDGET-EXCEEDED", "/members", "牌型枚举上界超过预算")
        locked = request["basis"]["kind"] == "locked_input"
        facts = self._facts(state, members, row, access, locked)
        table_ref = request.get("table")
        table = None
        if table_ref is not None:
            if table_context is not None and table_context != table_ref["contextId"]:
                raise PatternQueryError(_BASIS, "/table", "桌面基准与当前上下文不一致")
            table_context = table_ref["contextId"]
            table = self._read_table(table_ref, access)
            table_dictionary = table.run.result["context"]["dictionary"]
            if (table_dictionary["id"], table_dictionary["version"], table_dictionary["digest"]) != (
                    row["id"], row["version"], row["dictionaryDigest"]):
                raise PatternQueryError(_DICTIONARY, "/dictionary", "桌面记录来自其他字典或版本")
        if table_ref is None and table_context in self._tables:
            raise PatternQueryError(_BASIS, "/table", "该上下文已有桌面记录，需要明确比较")
        scope = f"pattern:{uuid4().hex}"
        dictionary = to_engine_dictionary(row)
        index = {member: {field: projected(field, value) for field, value in fields.items()}
                 for member, (_, fields, _) in facts.items()}
        context = {"mode": request["mode"], "basis": deepcopy(request["basis"]),
                   "dictionary": {"id": row["id"], "version": row["version"],
                                  "digest": row["dictionaryDigest"]}, "scopeId": scope,
                   "maxWork": row["maxWork"], "requiredWork": work}
        if table_ref is not None:
            context["table"] = deepcopy(table_ref)
        if "primaryPurpose" in request:
            context["primaryPurpose"] = request["primaryPurpose"]
        allowances = tuple(request.get("acceptedRelations", ()))
        candidates, legal = [], []
        by_id = {}
        try:
            matches = sorted(recognize(dictionary, index, members),
                             key=lambda match: (match.order, match.pattern_id, match.groups))
            for match in matches:
                explanation_id = digest([match.pattern_id, match.groups])
                candidate = self._explanation(scope, explanation_id, match)
                if table is not None:
                    candidate["relation"] = compare(dictionary, match, table.match)
                if table is None or candidate["relation"] in allowances:
                    legal.append(explanation_id)
                by_id[explanation_id] = match
                candidates.append(candidate)
        except BusinessFailure as error:
            raise PatternQueryError(_INVALID, "/members", "无法按字典比较该组卡牌") from error
        result = {"status": "matched" if candidates else "unmatched", "context": context,
                  "candidates": candidates, "legalExplanationIds": legal}
        if "primaryPurpose" in request and legal:
            result["primaryExplanationId"] = legal[0]
        flow_instance = self._flow_instance(access.flow_id)
        if locked and flow_instance is None:
            flow_instance = self._locked.flow_instance
        self._runs[scope] = _Run(result, access, flow_instance, facts, by_id, allowances, table_context,
                                 self._context_versions.get(table_context, 0))
        return deepcopy(result)

    def _resolve(self, reference: dict, access: _Access) -> tuple[_Run, str]:
        self._check_match()
        if self.runtime.state.lifecycle == "ended":
            raise PatternQueryError(_BASIS, "/basis", "本局已结束")
        try:
            check_shape(reference, "ExplanationRef", "/ref")
        except PatternConfigError as error:
            raise PatternQueryError(_CHOICE, error.path, error.message) from error
        run = self._runs.get(reference["scopeId"])
        explanation_id = reference["explanationId"]
        if (run is None or run.access != access or explanation_id not in run.result["legalExplanationIds"]
                or (run.selected is not None and run.selected != explanation_id)):
            raise PatternQueryError(_CHOICE, "/ref", "解释不属于当前调用的合法候选")
        if access.actor_id is not None and access.actor_id not in self.runtime.state.participating_players:
            raise PatternQueryError(_CHOICE, "/ref", "玩家已无选用解释资格")
        context = run.result["context"]
        row = self._dictionary(context["dictionary"])
        if (row["dictionaryDigest"], row["maxWork"]) != (
                context["dictionary"]["digest"], context["maxWork"]):
            raise PatternQueryError(_DICTIONARY, "/dictionary", "解释所用字典或预算已经变化")
        table_ref = context.get("table")
        if run.context_revision != self._context_versions.get(run.table_context, 0):
            raise PatternQueryError(_BASIS, "/table", "桌面上下文版本已变")
        if table_ref is not None:
            self._read_table(table_ref, access)
        locked = context["basis"]["kind"] == "locked_input"
        if locked:
            self._live_basis(context["basis"], access)
        if access.flow_id is not None and self._flow_instance(access.flow_id) != run.flow_instance:
            raise PatternQueryError(_BASIS, "/basis", "实状态实例已经变化")
        try:
            current = self._facts(self.runtime.state, tuple(run.facts), row, access, locked)
        except PatternQueryError as error:
            raise PatternQueryError(_BASIS, "/members", "候选卡牌已失去原读取资格") from error
        if current != run.facts:
            raise PatternQueryError(_BASIS, "/members", "候选卡牌的牌面或位置已经变化")
        return run, explanation_id

    def select(self, reference: dict, *, actor_id: str | None = None, flow_id: str | None = None,
               rule_internal: bool = False) -> dict:
        """Bind a legal explanation after checking current authority and evidence."""
        run, chosen = self._resolve(reference, _Access(actor_id, flow_id, rule_internal))
        run.selected = chosen
        return deepcopy(next(candidate for candidate in run.result["candidates"]
                             if candidate["ref"]["explanationId"] == chosen))

    def set_table(self, context_id: str, reference: dict, *, actor_id: str | None = None,
                  flow_id: str | None = None, rule_internal: bool = False) -> dict:
        """Install a rule-accepted explanation as the next baseline of its context."""
        run, chosen = self._resolve(reference, _Access(actor_id, flow_id, rule_internal))
        if run.table_context != context_id:
            raise PatternQueryError(_BASIS, "/table", "候选缺少这个桌面上下文的依据")
        version = self._context_versions.get(context_id, 0) + 1
        baseline = {"contextId": context_id, "contextRevision": version,
                    "recordId": f"table:{uuid4().hex}", "recordRevision": version}
        state = self.runtime.state
        public = all(self._visible(state, member, None, tuple(stamp.instance_id for stamp in stamps[1:]))
                     for member, (_, _, stamps) in run.facts.items())
        run.selected = chosen
        self._context_versions[context_id] = version
        self._tables[context_id] = _Table(baseline, run, run.matches[chosen], public)
        return deepcopy(baseline)

    def clear_table(self, context_id: str) -> None:
        """Advance the rule's table context even when it starts empty."""
        self._check_match()
        self._context_versions[context_id] = self._context_versions.get(context_id, 0) + 1
        self._tables.pop(context_id, None)

