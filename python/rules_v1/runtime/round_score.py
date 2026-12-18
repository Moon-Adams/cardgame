"""Plan round scores and project committed rows.

The result segment owns score writes and the history record. Source queries read
the segment-start or committed board once, before any player's total is updated.
"""

from collections.abc import Mapping
from dataclasses import replace
from uuid import uuid4

from ..compiler.collection_batch import KIND as COLLECTION, digest
from ..compiler.round_score import KIND
from ..domain.errors import BusinessFailure
from ..model.instance import MatchState
from . import collection_batch, host_fields
from .region_occurrence import RegionRecordContext
from .region_segment_execution import RegionMethodCall
from .scoring import ScoreBoard

MAX_INTEGER = 2**53 - 1
METRICS = ("roundDelta", "total", "rank")


def _reject(reason):
    raise BusinessFailure("BUSINESS-001", reason)


def _integer(value, label):
    if type(value) is not int or abs(value) > MAX_INTEGER:
        _reject(f"{label}需要精确范围内的整数")
    return value


def _sources(runtime, board, plan, segment_id, players):
    queries = {query["id"]: query for query in runtime.compiled.readPlans
               if isinstance(query, dict) and query.get("kind") == COLLECTION}
    evaluated = {}
    reads = []
    terms = {player: [] for player in players}
    for term in plan["terms"]:
        source = term["source"]
        query_id, output = source["queryId"], source["output"]
        query = queries.get(query_id)
        if query is None:
            _reject(f"找不到积分来源 {query_id}")
        if query_id not in evaluated:
            basis = query["basis"]
            basis_kind = basis["kind"]
            if basis == {"kind": "plan_state", "segment": "result", "at": "start"}:
                read_board = board
                basis_id = digest([basis_kind, board.match_id, segment_id, runtime.revision])
            elif basis == {"kind": "committed_state"}:
                read_board = runtime.state
                basis_id = digest([basis_kind, board.match_id, runtime.revision])
            else:
                _reject(f"积分来源 {query_id} 需要已提交状态或结果段起点")
            try:
                results = collection_batch.evaluate_graph(runtime, read_board, query, {}, {}, set())
            except (ValueError, LookupError) as error:
                _reject(f"积分来源 {query_id} 读取失败 · {error}")
            evaluated[query_id] = results, basis_kind, basis_id

        results, basis_kind, basis_id = evaluated[query_id]
        rows = results.get(output)
        if not isinstance(rows, list):
            _reject(f"积分来源 {query_id}/{output} 需要逐人列表")
        found = set()
        for row in rows:
            ref = row.get("playerRef") if isinstance(row, Mapping) else None
            if not isinstance(ref, Mapping) or ref.get("matchId") != board.match_id or ref.get("kind") != "player":
                _reject("积分来源需要本局玩家引用")
            player = ref.get("instanceId")
            if not isinstance(player, str) or player not in terms or player in found:
                _reject("积分来源需要为每位参局玩家提供唯一一行")
            found.add(player)
            observed = _integer(row.get("value"), "积分来源")
            delta = _integer(observed * term["weight"], "积分项")
            terms[player].append(dict(termId=term["id"], observed=observed, delta=delta))
        if len(found) != len(players):
            _reject("积分来源缺少参局玩家")
        reads.append(dict(termId=term["id"], source=dict(source),
                          readId=digest([basis_id, query_id]), basisKind=basis_kind, basisId=basis_id))
    return reads, terms


def _previous(board, context, plan, round_ref):
    matches = [row for row in board.score_history
               if row["round"]["matchId"] == board.match_id and row["rule"]["id"] == plan["id"]]
    replay = None
    for row in matches:
        if row["rule"]["planDigest"] != plan["compiled"]["planDigest"]:
            _reject("积分历史需要本局原结算规则")
        if row["commit"]["occurrenceId"] == context.item_id and row["round"] != round_ref:
            _reject("同一结算事项不能改用另一轮次")
        if row["round"]["id"] == round_ref["id"]:
            if row["round"] != round_ref:
                _reject("积分轮次身份冲突")
            replay = row
    if replay is not None:
        return True, replay
    latest = matches[-1] if matches else None
    if latest and round_ref["number"] <= latest["round"]["number"]:
        _reject("积分轮次必须晚于最近一次结算")
    return False, latest


def plan_round_score(runtime, board: MatchState, context: RegionRecordContext, plan: Mapping, number: int
                     ) -> tuple[MatchState, list[tuple[RegionMethodCall, MatchState, MatchState]]]:
    """Return the result candidate and per-player H.WRITE steps without installing either."""
    if _integer(number, "轮次") < 1:
        _reject("轮次必须大于零")
    placement = plan["placement"]
    if (context is None or board.match_id != context.match_id or runtime.state.match_id != board.match_id
            or placement != dict(settlementFlowId=context.flow_id, eventId=context.event_id,
                                 segment="result", at="start")):
        _reject("轮次积分须在本局声明的结算结果段起点执行")
    round_ref = dict(matchId=board.match_id, id=digest([board.match_id, number]), number=number)
    replay, previous = _previous(board, context, plan, round_ref)
    if replay:
        return board, []

    players = sorted(board.participating_players)
    declarations = host_fields.fields(runtime.compiled)
    score_fields = {declarations[key]["target"]["instanceId"]: key
                    for key in plan["compiled"]["scoreFieldIds"] if key in declarations}
    if not players or not score_fields.keys() >= set(players):
        _reject("参局玩家缺少已声明的积分字段")
    before = {player: _integer(host_fields.read_field(runtime, score_fields[player], state=board, internal=True),
                               "原积分") for player in players}
    if previous and before != {score["playerId"]: score["total"] for score in previous["scores"]}:
        _reject("当前积分或参局玩家与上一轮已提交积分不一致")

    segment_id = f"{context.item_id}:result"
    revision = runtime.revision
    reads, terms = _sources(runtime, board, plan, segment_id, players)
    deltas = {player: _integer(sum(term["delta"] for term in items), "轮次积分增量")
              for player, items in terms.items()}
    totals = ScoreBoard(before).add_many(deltas)
    ranks = {player: rank for rank, player, _ in
             totals.rank(descending=plan["ranking"]["direction"] == "desc")}
    limits = plan["totalRange"]
    scores, steps = [], []
    candidate = board
    for player in players:
        total = _integer(totals.get(player), "累计积分")
        if not limits["min"] <= total <= limits["max"]:
            _reject(f"{player} 的累计积分超出结算范围")
        call = RegionMethodCall(
            method_id="H.WRITE", receiver_id=player, receiver_kind="player",
            invocation_id=f"{context.item_id}/result/round-score/{plan['id']}/{player}",
            params=dict(fieldPath=plan["scoreField"], operation="add", value=deltas[player]),
        )
        updated = host_fields.plan_write(runtime, candidate, call, context, "result")
        steps.append((call, candidate, updated))
        candidate = updated
        scores.append(dict(playerId=player, viewRecordId=uuid4().hex, before=before[player],
                           roundDelta=deltas[player], total=total, rank=ranks[player], terms=terms[player]))

    record = dict(
        kind="round-score-record/1", recordId=digest([round_ref["id"], plan["id"]]),
        round=round_ref, reads=reads, scores=scores,
        rule=dict(id=plan["id"], ruleVersion=plan["ruleVersion"], **{
            key: plan["compiled"][key] for key in ("authorDigest", "planDigest")
        }),
        commit=dict(eventId=context.event_id, occurrenceId=context.item_id, segment="result",
                    segmentId=segment_id, attemptId=f"{segment_id}:{revision}",
                    receiptId=segment_id, basisRevision=revision, revision=revision + 1),
    )
    return replace(candidate, score_history=(*board.score_history, record)), steps


def visible_scores(runtime, player: str | None) -> list[dict]:
    """Return the round metrics granted by the original plan to this observer."""
    board = runtime.state
    if player is not None and player not in board.players:
        return []
    by_plan = {(plan["id"], plan["compiled"]["planDigest"]): plan["view"]
               for plan in runtime.compiled.readPlans if isinstance(plan, dict) and plan.get("kind") == KIND}
    visible = []
    for record in board.score_history:
        if record["round"]["matchId"] != board.match_id:
            continue
        rule = record["rule"]
        view = by_plan.get((rule["id"], rule["planDigest"]), ())
        for score in sorted(record["scores"], key=lambda score: score["playerId"]):
            subject = score["playerId"]
            if subject not in board.players:
                continue
            values = {key: score[key] for key in METRICS}
            values.update({f"term.{term['termId']}": term["delta"] for term in score["terms"]})
            metrics = [dict(fieldId=entry["field"], value=values[entry["field"]]) for entry in view
                       if entry["audience"] == "public" or (entry["audience"] == "self" and player == subject)]
            if metrics:
                visible.append(dict(
                    recordId=score["viewRecordId"], eventCode=KIND,
                    fields=[dict(fieldId="playerId", value=subject),
                            dict(fieldId="roundNumber", value=record["round"]["number"]), *metrics],
                ))
    return visible
