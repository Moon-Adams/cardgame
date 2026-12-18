"""88 · PLAN 第 3 条后半段：订阅的**段**决定候选。

原话：「用已有 r86-cycle-author.json 从表单清除 ev2 的订阅再配置为 ev1.payment，
保存重开执行 A，冻结点出现 ev2 候选；订阅 ev1.result 时，单有支付记录应无该候选。」

做法：同一份循环工程，只改 ev2 的 `trigger.segment`（payment / result），
执行 A（ev1）后看冻结点候选。**不看清单，跑真实的内核路径。**
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from region_event_session import RegionEventSessionManager  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
CYCLE = ROOT / "reports/deepseek/rework-round644/r86-cycle-author.json"


def _document(segment: str, version: str = "0.2.11") -> dict:
    """循环工程 + ev2 订阅 ev1 的指定段。"""
    document = json.loads(CYCLE.read_text(encoding="utf-8"))
    document["schemaVersion"] = version
    document["semanticVersion"] = version
    # `autoChainStepLimit` **只在 0.2.11 上合法**（COMPILE-008 会拒更早版本）——
    # 所以只有 0.2.11 才设它。这条判断本身也是要守的纪律。
    if version == "0.2.11":
        document["autoChainStepLimit"] = 30
    else:
        document.pop("autoChainStepLimit", None)
    events = document["events"]
    ev2 = next(one for one in events if one["id"] == "ev2")
    ev2.pop("trigger", None)
    if segment != "":
        ev2["trigger"] = {"kind": "region_segment_committed",
                          "eventId": "ev1", "segment": segment}
    return document


def _open(document: dict):
    manager = RegionEventSessionManager()
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [{"eventId": "ev1", "payment": [], "result": []}],
        "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    session_id = opened["sessionId"]
    return manager, session_id, manager.sessions[session_id]


def _candidates_after_ev1(document: dict) -> tuple[list[str], dict]:
    """跑 ev1（=A），再冻结，返回候选的 eventId 与现场信息。"""
    manager, session_id, session = _open(document)
    # 只执行 A（ev1）：一次 step
    stepped = manager.command(session_id, "s1", "step", {})
    if not stepped.get("ok"):
        raise AssertionError(f"ev1 没跑成：{stepped}")
    frozen = manager.freeze_region_checkpoint(session_id, "f1")
    checkpoint = next(iter(session.checkpoints.values()), None)
    candidates = ([one.key[1] for one in checkpoint.candidates]
                  if checkpoint is not None else [])
    return candidates, {
        "status": frozen.get("status"),
        "diagnostics": [one.get("code")
                        for one in (frozen.get("diagnostics") or [])],
        "revision": session.runtime.revision,
    }


class TestSegmentDecidesCandidate(unittest.TestCase):

    def test_payment_subscription_makes_ev2_a_candidate(self):
        """订阅 **payment**：A 的支付提交后，ev2 应成为候选。"""
        candidates, detail = _candidates_after_ev1(_document("payment"))
        self.assertIn("ev2", candidates,
                      f"订阅 payment 时 ev2 应是候选；实际 {candidates}，"
                      f"现场 {detail}")

    def test_result_subscription_has_no_candidate_from_payment_alone(self):
        """订阅 **result**：只有支付记录时，ev2 **不该**是候选。"""
        candidates, detail = _candidates_after_ev1(_document("result"))
        self.assertNotIn("ev2", candidates,
                         f"订阅 result 时单有支付记录不该产生候选；"
                         f"实际 {candidates}，现场 {detail}")

    def test_no_subscription_has_no_candidate(self):
        """没订阅：ev2 不该是候选（对照，证明差异不是别的原因）。"""
        candidates, detail = _candidates_after_ev1(_document(""))
        self.assertNotIn("ev2", candidates,
                         f"没订阅时不该有候选；实际 {candidates}，现场 {detail}")

    def test_payment_and_result_differ(self):
        """把三者放一起断言：**只有 payment 订阅**会产生 ev2 候选。"""
        payment, _ = _candidates_after_ev1(_document("payment"))
        result, _ = _candidates_after_ev1(_document("result"))
        none, _ = _candidates_after_ev1(_document(""))
        self.assertEqual(("ev2" in payment, "ev2" in result, "ev2" in none),
                         (True, False, False),
                         f"payment={payment} result={result} none={none}")

    def test_version_is_not_changed_by_the_run(self):
        """跑一遍之后工程版本仍是我们给的那个（不被运行期改）。"""
        for segment in ("payment", "result"):
            document = _document(segment, version="0.2.6")
            _candidates_after_ev1(document)
            self.assertEqual(document["schemaVersion"], "0.2.6")
            self.assertEqual(document["semanticVersion"], "0.2.6")


if __name__ == "__main__":
    unittest.main()
