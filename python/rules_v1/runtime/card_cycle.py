"""Versioned, opt-in round policy for flows with a card-choice input.

The event graph selects an exit and its result methods determine all changes in
score. This policy only deals, collects and chooses between repeat and finish.
"""
from copy import deepcopy
from dataclasses import dataclass, replace

from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.match import transfer_members
from rules_v1.domain.region import reorder
from rules_v1.runtime.draw_atomic import draw_top


@dataclass(frozen=True)
class CardCycle:
    flow: str
    entry: str
    hands: tuple[str, ...]
    deck: str
    discard: str
    scores: tuple[str, ...]
    threshold: int
    end_ids: frozenset[str]
    shuffle_first: bool

    @classmethod
    def from_flow(cls, flow, events):
        rule = flow["cardCycle"]
        row = next(r for r in flow["inputRounds"] if r["id"] == rule["inputRound"])
        hands = tuple(row["cardChoice"]["regionByPlayer"][p] for p in row["participantRefs"])
        ends = frozenset(events[name]["segments"]["resultInvocationIds"][-1]
                         for name in rule["endEvents"])
        return cls(flow["id"], row["stateId"], hands, rule["deck"], rule["discard"],
                   tuple(rule["scoreRegions"]), rule["targetScore"], ends, rule["shuffleFirst"])

    def deal(self, state, rng, *, first=False):
        draw = state.region(self.deck)
        if any(state.region(hand).members for hand in self.hands):
            raise BusinessFailure("BUSINESS-001", "发牌前每个选牌区须为空")
        recycled = len(draw.members) < len(self.hands)
        if recycled:
            pile = state.region(self.discard).members
            if len(draw.members) + len(pile) < len(self.hands):
                raise BusinessFailure("BUSINESS-001", "回收弃牌后仍不足以发给所有玩家")
            state = transfer_members(state, self.discard, self.deck, tuple(pile))
        original = tuple(state.region(self.deck).members)
        if recycled or (first and self.shuffle_first):
            order = list(original)
            rng.shuffle(order)
            region = reorder(state.region(self.deck), order)
            state = replace(state, regions={**state.regions, self.deck: region})
        for hand in self.hands:
            state, _ = draw_top(state, self.deck, hand, 1)
        return state, recycled

    def finish_round(self, state, rng):
        for hand in self.hands:
            played = state.region(hand).members
            if len(played) != 1:
                raise BusinessFailure("BUSINESS-001", "结算时选牌区应各有一张牌")
            state = transfer_members(state, hand, self.discard, tuple(played))
        points = {r: state.region(r).balances.get("score", 0) for r in self.scores}
        final = any(value >= self.threshold for value in points.values())
        recycled = False
        if not final:
            state, recycled = self.deal(state, rng)
        return state, {"kind": "card_cycle", "scores": points, "ended": final, "recycled": recycled}


def start_cycle(runtime, flow_id):
    flows = runtime.compiled.flowIndex
    configured = [flow for flow in flows.values() if "cardCycle" in flow]
    if not configured:
        return
    flow = next((f for f in configured if f["id"] == flow_id), None)
    if flow is None and not flow_id and len(flows) == 1:
        flow = configured[0]
    if flow is None:
        return
    policy = CardCycle.from_flow(flow, runtime.compiled.eventIndex)
    rng = deepcopy(runtime.rng)
    state, _ = policy.deal(runtime.state, rng, first=True)
    runtime.rng.setstate(rng.getstate())
    runtime.state = state
    runtime.card_cycle = policy
    runtime.cycle_history = ()
