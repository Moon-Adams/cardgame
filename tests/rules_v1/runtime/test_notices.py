"""TASK-11 后续验收：实例通知邮箱与跨进程投递状态。

覆盖：登记→待投→确认的顺序与下标稳定；重复确认/未知下标拒绝；载荷往返与非法载荷拒绝；
随 `HostState` 同事务提交并在重开后保留“待投递”状态；挂起/恢复通知的投递与旧实例通知。
未覆盖：真正的进程间传输（套接字/队列）与前端提示。
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.host_runtime import HostLifecycle, HostState, InstanceNotice
from rules_v1.runtime.notices import NoticeMailbox
from rules_v1.runtime.recovery import commit_host, recover_host
from rules_v1.runtime.store import SQLiteStore


def _state() -> MatchState:
    return MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")


def _notice(kind: str = "suspended", instance: str = "inst-1") -> InstanceNotice:
    return InstanceNotice(instance, kind, "test")


class TestMailbox(unittest.TestCase):
    def test_post_then_pending_keeps_order(self):
        box = NoticeMailbox().post(_notice("suspended")).post(_notice("superseded", "inst-2"))
        pending = box.pending()
        self.assertEqual([index for index, _ in pending], [0, 1])
        self.assertEqual([n.kind for _, n in pending], ["suspended", "superseded"])
        self.assertEqual(box.pending_count, 2)

    def test_deliver_removes_from_pending(self):
        box = NoticeMailbox().post(_notice()).deliver(0)
        self.assertEqual(box.pending(), ())
        self.assertEqual(box.delivered_count, 1)
        self.assertEqual(len(box.notices), 1)  # 通知本身保留

    def test_deliver_twice_rejected(self):
        box = NoticeMailbox().post(_notice()).deliver(0)
        with self.assertRaises(BusinessFailure):
            box.deliver(0)

    def test_unknown_index_rejected(self):
        box = NoticeMailbox().post(_notice())
        for index in (-1, 5):
            with self.assertRaises(BusinessFailure):
                box.deliver(index)

    def test_payload_roundtrip_and_invalid(self):
        box = NoticeMailbox().post(_notice()).post(_notice("superseded")).deliver(0)
        self.assertEqual(NoticeMailbox.from_payload(box.to_payload()), box)
        self.assertEqual(NoticeMailbox.from_payload(None), NoticeMailbox())
        with self.assertRaises(ValueError):
            NoticeMailbox.from_payload({"notices": [{"instanceId": "i"}], "delivered": []})
        with self.assertRaises(ValueError):
            NoticeMailbox.from_payload({"notices": [], "delivered": [3]})


class TestHostNotifications(unittest.TestCase):
    def test_notify_and_deliver_through_host_state(self):
        host = HostState(lifecycle=HostLifecycle("m1")).notify(_notice())
        self.assertEqual(host.pending_notices()[0][0], 0)
        host = host.deliver_notice(0)
        self.assertEqual(host.pending_notices(), ())

    def test_mailbox_persists_pending_state_across_restart(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = str(Path(tmp) / "m.db")
        host = HostState(lifecycle=HostLifecycle("m1").suspend("wait"))
        host = host.notify(InstanceNotice("inst-1", "suspended", "wait"))
        store = SQLiteStore(path)
        try:
            commit_host(store, "m1", 1, _state(), host)
        finally:
            store.close()
        reopened = SQLiteStore(path)
        try:
            recovered = recover_host(reopened, "m1")
        finally:
            reopened.close()
        self.assertEqual(recovered.mailbox.pending_count, 1)   # 重开后仍未投递
        self.assertEqual(recovered.pending_notices()[0][1].kind, "suspended")
        case = recovered.deliver_notice(0)
        self.assertEqual(case.mailbox.pending_count, 0)

    def test_host_state_roundtrip_keeps_mailbox(self):
        host = HostState(lifecycle=HostLifecycle("m1")).notify(_notice("superseded", "inst-2"))
        self.assertEqual(HostState.from_payload(host.to_payload()), host)


if __name__ == "__main__":
    unittest.main()
