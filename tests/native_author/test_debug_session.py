"""M034 调试控制（M034-DEBUG-CONTROL-C467）。

具名：**用 M033 编译会话与 M023 的输入完成单步、继续、断点、重开和关闭；
只读查看保留状态，命令失败保留原会话。**

本文件验**控制层**（`debug_session.DebugSession` 对真实
`RegionEventSessionManager`）。窗口与面板在 `test_debug_window.py`。

为什么用**两事件**包：样例只有一件，单步一次队列就空了，
断点与"继续"根本不会被打断 —— 那样的测试只证明"函数没抛异常"。
两件事才能验到 `paused-at-breakpoint` 与清断点后继续。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_debug_session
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
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import debug_adapter as da                 # noqa: E402
from native_author import debug_session as ds                 # noqa: E402
from native_author import rules_assembly as ra                # noqa: E402
from region_event_session import RegionEventSessionManager    # noqa: E402

CATALOG = ROOT / "packages" / "contracts" / "schema" / "rules-v1" / \
    "0.2.9" / "method-catalog.json"

#: 两件事的事件 id，按优先级顺序。
FIRST = "qaFace"
SECOND = "qaFace2"
#: 第二件的调用 id（朝向翻面，用来证明它真的执行了）
SECOND_CALL = "qaFaceOp2"


def catalog() -> dict:
    return json.loads(CATALOG.read_bytes())


def two_event_document() -> dict:
    """样例文档 + 第二件事（同状态 `tie`、按序可执行）。

    只加**同形**的一件：同 flow/state/binding/control，换 id、priority 和
    调用（`face_up`）。不改样例的任何既有字段。
    """
    assembly = ra.assemble_project(ra.load_sample_project(),
                                   include_dependencies=True)
    if not assembly.ok:
        raise AssertionError(assembly.diagnostics)
    document = copy.deepcopy(assembly.document)
    first_event = next(one for one in document["events"]
                       if one.get("id") == FIRST)
    first_call = next(one for one in document["invocations"]
                      if one.get("id") == "qaFaceOp")

    second_event = copy.deepcopy(first_event)
    second_event["id"] = SECOND
    second_event["priority"] = int(first_event.get("priority") or 1) + 1
    second_event["segments"] = {"paymentInvocationIds": [],
                                "resultInvocationIds": [SECOND_CALL]}
    document["events"].append(second_event)

    second_call = copy.deepcopy(first_call)
    second_call["id"] = SECOND_CALL
    second_call["eventId"] = SECOND
    second_call["parameters"] = [{"member": "pawnA"}, {"facing": "face_up"}]
    document["invocations"].append(second_call)
    return document


def two_event_package() -> dict:
    return {"document": two_event_document()}


def started_session(package=None, generation="m034"):
    """开局并回 `(manager, DebugSession, DebugResult)`。"""
    manager = RegionEventSessionManager()
    package = package or two_event_package()
    catalog_data = catalog()

    def opener():
        return da.compile_and_start(package, generation=generation,
                                     method_catalog=catalog_data,
                                     manager=manager)

    result = opener()
    if not result.ok:
        raise AssertionError(result.diagnostics)
    opened = result.session or {}
    control = ds.DebugSession(manager, opened["sessionId"], opener=opener,
                               label="测试", generation=generation,
                               identity=result.identity)
    return manager, control, result


class SessionBasicsTests(unittest.TestCase):
    """构造与基础投影。"""

    def test_rejects_empty_session_id(self) -> None:
        manager = RegionEventSessionManager()
        with self.assertRaises(ValueError):
            ds.DebugSession(manager, "")

    def test_command_ids_are_unique_per_command(self) -> None:
        """同 id 同内容会命中缓存，所以每次发命令都要新 id。"""
        _, control, _ = started_session()
        first = control.status().command_id
        second = control.status().command_id
        self.assertNotEqual(first, second)
        self.assertTrue(first and second)

    def test_unknown_operation_rejected_locally(self) -> None:
        _, control, _ = started_session()
        result = control.send("preview", {})
        self.assertFalse(result.ok)
        self.assertIn("不支持", result.error or "")
        # 本地拒绝不该把会话弄坏
        self.assertTrue(control.status().ok)


class AuthorActionTests(unittest.TestCase):
    """作者动作链：只读 → 单步 → 断点 → 继续 → 清断点 → 重开 → 关闭。"""

    def test_readonly_view_does_not_execute_or_change_state(self) -> None:
        """只读查看保留状态：两次查，待执行与 revision 都不动。"""
        _, control, _ = started_session()
        first = control.status()
        second = control.status()
        self.assertTrue(first.ok)
        self.assertEqual(first.executed(), [], "只读不该执行任何事项")
        self.assertEqual(first.pending(), [FIRST, SECOND])
        # 第二次查到的待执行队列与第一次一致（说明第一次没动它）
        self.assertEqual(second.pending(), first.pending())
        self.assertEqual(second.value("revision"), first.value("revision"))
        self.assertEqual(second.status(), "idle")

    def test_step_executes_exactly_one_item(self) -> None:
        _, control, _ = started_session()
        result = control.step()
        self.assertTrue(result.ok, result.error)
        self.assertEqual([one.get("eventId") for one in result.executed()],
                         [FIRST])
        self.assertEqual(result.pending(), [SECOND], "第二件应仍待执行")

    def test_breakpoint_really_pauses_and_continue_resumes(self) -> None:
        """断点命中时**不执行**该项；清断点后继续才执行。"""
        _, control, _ = started_session()
        control.step()                       # 先走掉第一件
        mark = control.set_breakpoints([SECOND])
        self.assertTrue(mark.ok, mark.error)
        self.assertEqual(control.breakpoints, (SECOND,))

        paused = control.run()
        self.assertTrue(paused.ok, paused.error)
        self.assertEqual(paused.status(), "paused-at-breakpoint")
        self.assertEqual(paused.executed(), [],
                         "命中断点的那一项不该被执行")
        self.assertEqual(paused.pending(), [SECOND], "目标仍应待执行")

        # 再继续一次仍停在同一断点（不是偶然）
        again = control.run()
        self.assertEqual(again.status(), "paused-at-breakpoint")
        self.assertEqual(again.pending(), [SECOND])

        cleared = control.set_breakpoints([])
        self.assertTrue(cleared.ok)
        self.assertEqual(control.breakpoints, ())
        resumed = control.run()
        self.assertTrue(resumed.ok, resumed.error)
        self.assertEqual([one.get("eventId") for one in resumed.executed()],
                         [SECOND], "清断点后应把目标执行完")
        self.assertEqual(resumed.pending(), [])
        self.assertEqual(resumed.status(), "completed")

    def test_breakpoints_without_list_rejected_and_session_survives(self) -> None:
        """命令失败保留原会话：缺 `breakpoints` 列表被拒，会话仍可用。"""
        _, control, _ = started_session()
        before = control.set_breakpoints([SECOND])
        self.assertTrue(before.ok)
        rejected = control.send("breakpoints", {})
        self.assertFalse(rejected.ok)
        self.assertIn("breakpoints", rejected.error or "")
        self.assertFalse(control.closed, "被拒不该关闭会话")
        # 原断点保持，且还能继续用
        self.assertEqual(control.breakpoints, (SECOND,))
        after = control.status()
        self.assertTrue(after.ok)
        self.assertEqual(after.pending(), [FIRST, SECOND])

    def test_restart_reopens_with_fresh_queue(self) -> None:
        """重开：换会话 id、回到待执行两件；旧会话被关掉。"""
        manager, control, _ = started_session()
        control.step()
        old_id = control.session_id
        result = control.restart()
        self.assertTrue(result.ok, result.error)
        self.assertNotEqual(control.session_id, old_id)
        self.assertEqual(result.extra.get("previousSessionId"), old_id)
        self.assertNotIn(old_id, manager.sessions, "旧会话应被关掉")
        fresh = control.status()
        self.assertEqual(fresh.status(), "idle")
        self.assertEqual(fresh.pending(), [FIRST, SECOND])

    def test_restart_without_opener_reports_and_keeps_session(self) -> None:
        """没有开局入口时重开如实失败，**不**丢掉当前会话。"""
        manager, control, _ = started_session()
        control.opener = None
        before = control.session_id
        result = control.restart()
        self.assertFalse(result.ok)
        self.assertIn("重开", result.error or "")
        self.assertEqual(control.session_id, before, "失败不该换掉会话")
        self.assertIn(before, manager.sessions)

    def test_real_compile_rejection_keeps_old_session_queue_and_breakpoints(self) -> None:
        """真实编译拒绝：旧 sessionId、待办、断点保留；清断点后可继续执行完。"""
        manager, control, _ = started_session()
        self.assertTrue(control.step().ok)
        self.assertTrue(control.set_breakpoints([SECOND]).ok)
        previous = control.session_id
        control.opener = lambda: da.compile_and_start(
            {"document": {}}, generation="rejected",
            method_catalog=catalog(), manager=manager)
        rejected = control.restart()
        self.assertFalse(rejected.ok)
        self.assertTrue(rejected.session_alive)
        self.assertEqual(control.session_id, previous, "失败不该换掉 sessionId")
        self.assertFalse(control.closed)
        self.assertIn(previous, manager.sessions, "旧会话不该被关掉")
        self.assertEqual(control.breakpoints, (SECOND,))
        status = control.status()
        self.assertTrue(status.ok, status.error)
        self.assertEqual(status.pending(), [SECOND])
        paused = control.run()
        self.assertEqual(paused.status(), "paused-at-breakpoint")
        self.assertEqual(paused.executed(), [])
        self.assertTrue(control.set_breakpoints([]).ok)
        resumed = control.run()
        self.assertTrue(resumed.ok, resumed.error)
        self.assertEqual([one.get("eventId") for one in resumed.executed()],
                         [SECOND])
        self.assertEqual(resumed.status(), "completed")

    def test_close_then_commands_refused(self) -> None:
        manager, control, _ = started_session()
        before = control.session_id
        result = control.close()
        self.assertTrue(result.ok, result.error)
        self.assertTrue(control.closed)
        self.assertNotIn(before, manager.sessions)
        for action in (control.step, control.run, control.status):
            blocked = action()
            self.assertFalse(blocked.ok)
            self.assertFalse(blocked.session_alive)
            self.assertIn("关闭", blocked.error or "")

    def test_restart_after_close_works(self) -> None:
        """关掉之后还能重开（作者点「关闭会话」不该把窗口卡死）。"""
        _, control, _ = started_session()
        control.close()
        self.assertTrue(control.closed)
        result = control.restart()
        self.assertTrue(result.ok, result.error)
        self.assertFalse(control.closed)
        self.assertTrue(control.status().ok)

    def test_two_steps_drain_the_queue(self) -> None:
        """两件事都走完 → `completed`，回包里区域与牌都有实际值。"""
        _, control, _ = started_session()
        first = control.step()
        second = control.step()
        self.assertEqual([one.get("eventId") for one in first.executed()],
                         [FIRST])
        self.assertEqual([one.get("eventId") for one in second.executed()],
                         [SECOND])
        self.assertEqual(second.status(), "completed")
        self.assertEqual(second.pending(), [])
        # 不是只看 status：区域/牌的实际值要在回包里
        self.assertTrue(second.cards(), "回包应带牌的实际值")
        self.assertIn("regions", second.regions())


class SingleEventSampleTests(unittest.TestCase):
    """样例本身（单事件）也要能走：单步即完成。"""

    def test_sample_single_event(self) -> None:
        assembly = ra.assemble_project(ra.load_sample_project(),
                                       include_dependencies=True)
        self.assertTrue(assembly.ok)
        _, control, result = started_session(
            {"document": assembly.document}, generation="单件")
        self.assertEqual((result.session or {}).get("status"), "idle")
        step = control.step()
        self.assertTrue(step.ok, step.error)
        self.assertEqual(step.pending(), [])
        self.assertEqual(step.status(), "completed")


if __name__ == "__main__":
    unittest.main()
