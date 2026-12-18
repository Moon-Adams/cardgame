"""M005-RESET-CANDIDATES-C502 规则侧读取引用重置调用候选。

具名：*按 C502 仅验匹配重置调用、错宿主及脱离段的对照。*

口径照 `rules_v1/compiler/compile.py` 的 `_card_reset_matches`：

1. 调用 id 在 `invocations` 里唯一；
2. `methodBinding.methodId` 为 `H.WRITE`；
3. `receiverBinding.kind` 为 `material`，且 `instanceId` 经 `initialSetup.cards`
   唯一解析到目标定义；
4. `parameters.fieldPath` 命中、`operation` 为 `reset`；
5. 同 `eventId`+`flowId` 的事件段确实列出该调用。

**有意差别**：`_card_reset_matches` 还要求字段已授权 `reset`；C502 说授权状态要
「另行标明或由调用方判断，不能把候选当成已获授权」，所以这里按结构匹配，
另用 `alreadyAuthorized` 如实报告。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_reference_reset
```
"""
from __future__ import annotations

import copy
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra             # noqa: E402
from native_author import rules_reference_reset as rrr     # noqa: E402

CARD_DEFINITION = "black"
FIELD = "berth"
RESET_ID = "resetBerth"


def reset_invocation(*, instance: str = "left", field: str = FIELD,
                     operation: str = "reset", method: str = "H.WRITE",
                     kind: str = "material",
                     invocation_id: str = RESET_ID) -> dict:
    return {
        "id": invocation_id,
        "flowId": "main",
        "eventId": "qaFace",
        "receiverBinding": {"instanceId": instance, "kind": kind},
        "methodBinding": {"methodId": method},
        "parameters": {"fieldPath": field, "operation": operation},
    }


def build_project(*, call: dict | None = None,
                  result_ids: list | None = None,
                  payment_ids: list | None = None) -> dict:
    """在样例工程上补一个调用，并设置 qaFace 事件的两段。"""
    project = ra.load_sample_project()
    document = project["document"]
    if call is not None:
        document["invocations"] = list(document.get("invocations") or []) + [call]
    if result_ids is not None or payment_ids is not None:
        for event in document.get("events") or []:
            if event.get("id") != "qaFace":
                continue
            segments = dict(event.get("segments") or {})
            if payment_ids is not None:
                segments["paymentInvocationIds"] = payment_ids
            if result_ids is not None:
                segments["resultInvocationIds"] = result_ids
            event["segments"] = segments
    return project


class ResetCandidateTests(unittest.TestCase):
    """匹配例：真实调用、两种段、稳定标识与授权位。"""

    def test_matching_call_in_result_segment(self) -> None:
        project = build_project(call=reset_invocation(),
                                result_ids=["qaFaceOp", RESET_ID])
        found = rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD)
        self.assertEqual(len(found), 1, f"应正好一条候选，实得 {found}")
        one = found[0]
        self.assertEqual(one["invocationId"], RESET_ID)
        self.assertEqual(one["instanceId"], "left")
        self.assertEqual(one["flowId"], "main")
        self.assertEqual(one["eventId"], "qaFace")
        self.assertEqual(one["segment"], "resultInvocationIds")
        self.assertEqual(one["segmentLabel"], "结果段")

    def test_matching_call_in_payment_segment(self) -> None:
        project = build_project(call=reset_invocation(),
                                payment_ids=[RESET_ID],
                                result_ids=["qaFaceOp"])
        found = rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["segment"], "paymentInvocationIds")
        self.assertEqual(found[0]["segmentLabel"], "支付段")

    def test_candidate_is_not_a_grant(self) -> None:
        """样例字段没有 `writes`：候选存在但 `alreadyAuthorized` 为假。"""
        project = build_project(call=reset_invocation(),
                                result_ids=["qaFaceOp", RESET_ID])
        found = rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD)
        self.assertEqual(len(found), 1, "未授权也要能选到候选")
        self.assertIs(found[0]["alreadyAuthorized"], False)

    def test_already_authorized_reported_separately(self) -> None:
        """已有 reset 授权时只把该位点亮，候选不因此增删。"""
        project = build_project(call=reset_invocation(),
                                result_ids=["qaFaceOp", RESET_ID])
        granted = copy.deepcopy(project)
        material = granted["materialImports"][0]["materials"][0]
        material["body"]["cardAttributes"][FIELD]["writes"] = {
            "H.WRITE": ["reset"]}
        before = rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD)
        after = rrr.list_reset_candidates(granted, CARD_DEFINITION, FIELD)
        self.assertEqual(len(before), len(after), "授权与否不改变候选数量")
        self.assertIs(after[0]["alreadyAuthorized"], True)
        self.assertIs(before[0]["alreadyAuthorized"], False)

    def test_read_only(self) -> None:
        project = build_project(call=reset_invocation(),
                                result_ids=["qaFaceOp", RESET_ID])
        before = json.dumps(project, sort_keys=True, ensure_ascii=False)
        rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD)
        self.assertEqual(before, json.dumps(project, sort_keys=True,
                                            ensure_ascii=False))


class ResetCandidateControlTests(unittest.TestCase):
    """对照：错宿主、脱离段、`set`、错字段、错方法、重复 id。"""

    def test_wrong_host_kind_excluded(self) -> None:
        """`kind=region` 的调用不是候选（不能靠移牌冒充重置）。"""
        project = build_project(
            call=reset_invocation(kind="region", instance="table"),
            result_ids=["qaFaceOp", RESET_ID])
        self.assertEqual(
            rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD), [])

    def test_non_card_instance_excluded(self) -> None:
        """接收实例不在 `initialSetup.cards` 里 → 不是候选。"""
        project = build_project(call=reset_invocation(instance="table"),
                                result_ids=["qaFaceOp", RESET_ID])
        self.assertEqual(
            rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD), [])

    def test_instance_of_other_definition_excluded(self) -> None:
        """接收实例解析到**别的**定义 → 不是本字段的候选。"""
        project = build_project(call=reset_invocation(),
                                result_ids=["qaFaceOp", RESET_ID])
        # 把 left 改成另一个定义，接收实例就不再唯一解析到 black
        for card in project["document"]["initialSetup"]["cards"]:
            if card.get("id") == "left":
                card["definitionId"] = "white"
        self.assertEqual(
            rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD), [])

    def test_detached_call_excluded(self) -> None:
        """事件段没有列出该调用 → 不是候选。"""
        project = build_project(call=reset_invocation(),
                                result_ids=["qaFaceOp"])
        self.assertEqual(
            rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD), [])

    def test_set_operation_excluded(self) -> None:
        project = build_project(call=reset_invocation(operation="set"),
                                result_ids=["qaFaceOp", RESET_ID])
        self.assertEqual(
            rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD), [])

    def test_wrong_field_excluded(self) -> None:
        """`fieldPath` 指向别的字段 → 查本字段时不是候选。"""
        project = build_project(call=reset_invocation(field="home"),
                                result_ids=["qaFaceOp", RESET_ID])
        self.assertEqual(
            rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD), [])
        # 但查它自己的字段就是候选
        self.assertEqual(
            len(rrr.list_reset_candidates(project, CARD_DEFINITION, "home")), 1)

    def test_wrong_method_excluded(self) -> None:
        project = build_project(call=reset_invocation(method="T.FORM"),
                                result_ids=["qaFaceOp", RESET_ID])
        self.assertEqual(
            rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD), [])

    def test_duplicate_invocation_id_excluded(self) -> None:
        """同一 id 出现两次 → 不是唯一调用，排除。"""
        project = build_project(call=reset_invocation(),
                                result_ids=["qaFaceOp", RESET_ID])
        project["document"]["invocations"] = (
            list(project["document"]["invocations"]) + [reset_invocation()])
        self.assertEqual(
            rrr.list_reset_candidates(project, CARD_DEFINITION, FIELD), [])

    def test_shape_errors_return_empty(self) -> None:
        """形状不对只返回空，不抛异常（这是"读候选"不是"校验工程"）。"""
        for bad in (None, {}, {"document": {}}, {"document": []},
                    {"document": {"invocations": "x"}}):
            self.assertEqual(
                rrr.list_reset_candidates(bad, CARD_DEFINITION, FIELD), [],
                f"{bad!r} 不该抛异常")
        project = build_project(call=reset_invocation(),
                                result_ids=["qaFaceOp", RESET_ID])
        self.assertEqual(rrr.list_reset_candidates(project, "", FIELD), [])
        self.assertEqual(rrr.list_reset_candidates(project, CARD_DEFINITION, ""),
                         [])
        self.assertEqual(
            rrr.list_reset_candidates(project, "no-such-def", FIELD), [])


if __name__ == "__main__":
    unittest.main()
