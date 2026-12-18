"""Drive a compiled match exclusively via the ordinary seat-input commands."""
from .creation import method_catalog
from .validation import report
from ..native_author.debug_adapter import compile_and_start
from ..native_author.debug_session import DebugSession
from ..native_author.rules_assembly import assemble_project


class Match:
    def __init__(self, project, flow_id):
        from region_event_session import RegionEventSessionManager

        assembly = assemble_project(project, include_dependencies=True)
        if not assembly.ok:
            raise ValueError(str(assembly.diagnostics[0]))
        self.manager = RegionEventSessionManager()
        opened = compile_and_start(assembly.document, manager=self.manager, flow_id=flow_id,
                                   plan_source="author", entries=[], method_catalog=method_catalog(project))
        if not opened.ok:
            raise ValueError(str(opened.diagnostics[:3]))
        self.sid = opened.session["sessionId"]
        self.session = DebugSession(self.manager, self.sid)
        self.runtime = self.manager.sessions[self.sid].runtime
        self.waiting = opened.session.get("waiting") or {}
        self.policy = getattr(self.runtime, "card_cycle", None)
        if self.policy is None or self.policy.flow != flow_id:
            self.close()
            raise ValueError("当前流程未配置循环发牌")
        self.rows = []
        self.failed = False

    def close(self):
        self.session.close()

    @property
    def ended(self):
        return self.runtime.host.lifecycle.lifecycle == "ended"

    def next_round(self):
        if self.ended:
            raise ValueError("对局已经结束")
        if self.failed:
            raise ValueError("请检查上一轮诊断后重新开局")
        self.failed = True
        identity = {k:self.waiting[k] for k in ("flowId", "roundId", "roundGeneration")}
        cards = []
        round_number = len(self.rows) + 1
        for index, player in enumerate(self.waiting["players"]):
            options = self.runtime.card_choices_for(player)
            if len(options) != 1:
                raise ValueError(f"{player} 本轮应只抽到一张牌")
            card = options[0]
            cards.append({"player":player,"id":card, "values":dict(self.runtime.state.cardValues[card])})
            result = self.manager.command(self.sid, f"choose-{round_number}-{index}", "submitCardChoice",
                                          dict(identity, player=player, cardId=card))
            receipt = result.get("inputReceipt") or {}
            if not result.get("ok") or receipt.get("status") != "accepted":
                raise ValueError(str(receipt.get("reason") or result.get("error") or "提交被拒绝"))
        reply = self.manager.command(self.sid, f"settle-{round_number}", "chooseAndCompare", identity)
        outcomes = reply.get("settlement") or {}
        if not reply.get("ok") or len(self.runtime.cycle_history) != round_number:
            for record in outcomes.get("settled", {}).values():
                reason = (record.get("diagnostic") or {}).get("reason")
                if reason:
                    if "capacity exceeded" in reason:
                        reason = "区域容量不足，请检查弃牌区与牌堆的容量。"
                    raise ValueError(f"{record['eventId']} · {record['status']} · {reason}")
            raise ValueError(str(reply.get("error") or outcomes or "本轮没有提交结算"))
        fact = self.runtime.cycle_history[-1]
        row = dict(round=round_number, cards=cards, exit=reply.get("exit"),
                   scores=dict(fact["scores"]), ended=self.ended, recycled=fact["recycled"],
                   remaining=len(self.runtime.state.region(self.policy.deck).members))
        self.rows.append(row)
        self.waiting = reply.get("waiting") or {}
        self.failed = False
        return row


def play_rounds(project, flow_id, max_rounds=32, target_score=None):
    try:
        match = Match(project, flow_id)
    except (KeyError, TypeError, ValueError) as exc:
        return report("compile", [str(exc)])
    try:
        for _ in range(max_rounds):
            match.next_round()
            if match.ended:
                break
        errors = []
        if not match.ended:
            errors.append("达到试跑轮数上限，尚未结束")
        if target_score is not None and match.policy.threshold != target_score:
            errors.append("目标分数与预期不符")
        return report("rounds", errors, executed=True, ended=match.ended,
                      targetScore=match.policy.threshold, rounds=len(match.rows),
                      scores=match.rows[-1]["scores"], recycled=any(r["recycled"] for r in match.rows))
    except (KeyError, TypeError, ValueError) as exc:
        return report("rounds", [str(exc)])
    finally:
        match.close()
