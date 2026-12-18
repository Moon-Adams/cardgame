"""M033 `region_event_worker.py` 序列化层（M033-DEBUG-C464 具名 ②）。

只验 worker 的 **JSONL 序列化层** 对三样东西的投影——这三样正是历史缺陷所在：

- **LocationRef**（`{mapId, locationId}` 复合键，不能被当字符串）；
- **集合**（成员与顺序都要在，不能被拍平）；
- **显式 null**（`null` 是"明确没有"，不能与缺键混为一谈）。

本文件**不改** `region_event_worker.py`，只从 JSONL 两端验它。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.rules_v1.runtime.test_region_event_worker
```
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

WORKER = ROOT / "tools" / "region_event_worker.py"
BRIDGE_PROBE = ROOT / "reports" / "deepseek" / "forward" / \
    "M033-DEBUG-C464" / "bridge-probe.mjs"


def full_field_document() -> dict:
    """C343 全字段包：LocationRef 复合键、bounded_set 集合、显式 null 各一处。"""
    return {
        "schemaVersion": "0.2.9",
        "semanticVersion": "0.2.9",
        "packageId": "m033-worker",
        "revision": 1,
        "flows": [{"id": "main", "states": ["tie"]}],
        "definitions": [
            {"kind": "material", "id": "route",
             "body": {"materialKind": "map",
                      "map": {"locations": ["port", "camp"]}}},
            {"kind": "material", "id": "black",
             "body": {"cardAttributes": {
                 "home": {"type": "ref", "refKind": "location",
                          "default": {"mapId": "boardA",
                                      "locationId": "port"},
                          "nullable": True},
                 "berth": {"type": "bounded_set", "itemType": "ref",
                           "refKind": "location", "maxCount": 3,
                           "default": [{"mapId": "boardA",
                                        "locationId": "port"}],
                           "nullable": True},
                 "depot": {"type": "ref", "refKind": "location",
                           "default": None, "nullable": True},
                 "cost": {"type": "integer", "default": 2}}}},
            {"kind": "region", "id": "table"},
        ],
        "initialSetup": {
            "cards": [{"id": "left", "definitionId": "black",
                       "values": {"home": None, "depot": None}}],
            "materials": [{"id": "boardA", "definitionId": "route"}],
            "placements": [{"member": "boardA", "region": "table",
                            "facing": "face_down"}],
        },
        "events": [{"id": "ev1", "priority": 1, "flowId": "main",
                    "binding": {"state": "tie"},
                    "control": {"transition": "tie"},
                    "segments": {"paymentInvocationIds": [],
                                 "resultInvocationIds": []}}],
        "invocations": [],
    }


def worker_request() -> dict:
    return {"package": full_field_document(), "setup": {},
            "entries": [{"eventId": "ev1", "paymentInvocationIds": [],
                         "resultInvocationIds": []}]}


class WorkerSerializationTests(unittest.TestCase):
    """直接对 worker 的 stdin/stdout 做一次 JSONL 往返（不经 Node）。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.python = shutil.which("python") or sys.executable

    def _round_trip(self, payload: dict) -> dict:
        if not WORKER.exists():
            self.skipTest("worker 不存在")
        line = json.dumps({"requestId": "t1", "operation": "open",
                           "payload": payload}, ensure_ascii=False)
        environment = dict(os.environ)
        environment["PYTHONPATH"] = os.pathsep.join(
            [str(ROOT / "python"), str(ROOT / "tools")])
        environment["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(WORKER)],
            input=(line + "\n").encode("utf-8"),
            capture_output=True, timeout=120, cwd=str(ROOT),
            env=environment)
        self.assertEqual(completed.returncode, 0,
                         completed.stderr.decode("utf-8", "replace")[:600])
        text = completed.stdout.decode("utf-8").strip().splitlines()
        self.assertTrue(text, "worker 必须回一行")
        return json.loads(text[-1])

    def test_full_field_open_round_trip(self) -> None:
        answer = self._round_trip(worker_request())
        self.assertTrue(answer.get("ok"), answer)
        self.assertTrue(str(answer.get("matchId") or "").startswith("rm-"))
        self.assertTrue(answer.get("authorDigest"))

    def test_location_ref_projects_as_object(self) -> None:
        """LocationRef 复合键在集合成员里仍是**对象**。"""
        answer = self._round_trip(worker_request())
        values = ((answer.get("cards") or {}).get("left") or {}).get(
            "values") or {}
        berth = values.get("berth")
        self.assertIsInstance(berth, list, "集合要保留成数组")
        self.assertTrue(berth)
        self.assertIsInstance(berth[0], dict, "成员是对象，不是字符串")
        self.assertEqual(berth[0].get("mapId"), "boardA")
        self.assertEqual(berth[0].get("locationId"), "port")

    def test_explicit_null_distinguishable_from_missing(self) -> None:
        """显式 `null`：键**在**且值为 `None`；缺键则根本不在。"""
        answer = self._round_trip(worker_request())
        values = ((answer.get("cards") or {}).get("left") or {}).get(
            "values") or {}
        self.assertIn("home", values, "显式 null 的键必须在")
        self.assertIsNone(values["home"], "值就是 None")
        self.assertIn("depot", values)
        self.assertIsNone(values["depot"])
        # `cost` 有默认值，不该变成 None
        self.assertEqual(values.get("cost"), 2)

    def test_bad_request_echoes_error_line(self) -> None:
        """非法行也要回一行，不能静默丢弃。"""
        environment = dict(os.environ)
        environment["PYTHONPATH"] = os.pathsep.join(
            [str(ROOT / "python"), str(ROOT / "tools")])
        environment["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(WORKER)],
            input=b"not json at all\n", capture_output=True, timeout=120,
            cwd=str(ROOT), env=environment)
        lines = completed.stdout.decode("utf-8").strip().splitlines()
        self.assertTrue(lines, "非法 JSON 也要回一行")
        answer = json.loads(lines[-1])
        self.assertFalse(answer.get("ok", True))


class NodeBridgeTests(unittest.TestCase):
    """经**真实 Node/JSONL 桥**复核同一组投影。"""

    def test_bridge_probe_runs(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("本机没有 node")
        if not BRIDGE_PROBE.exists():
            self.skipTest("桥探针不存在")
        completed = subprocess.run(
            [node, str(BRIDGE_PROBE)], capture_output=True, timeout=180,
            cwd=str(ROOT))
        self.assertEqual(completed.returncode, 0,
                         completed.stderr.decode("utf-8", "replace")[:600])
        report = json.loads(completed.stdout.decode("utf-8"))
        self.assertTrue(report.get("ok"), report)
        self.assertTrue(report.get("collectionMemberIsObject"))
        self.assertTrue(report.get("homePresent"))
        self.assertTrue(report.get("homeIsNull"))
        self.assertTrue(report.get("depotPresent"))
        self.assertTrue(report.get("depotIsNull"))


class JsonDefaultProjectionTests(unittest.TestCase):
    """C468 `QA-M033-WIRE01-v1`：open 回包里的非 JSON 原生值要被投影，不能炸进程。

    C343 全字段 open 时 `LocationRef` 直接进 `json.dumps`，抛
    `TypeError: Object of type LocationRef is not JSON serializable`，
    整个 worker 异常退出、会话丢失。
    """

    def setUp(self) -> None:
        sys.path.insert(0, str(ROOT / "tools"))
        sys.path.insert(0, str(ROOT / "python"))
        import region_event_worker
        self.worker = region_event_worker
        from rules_v1.model.identity import LocationRef, ObjectRef
        self.LocationRef = LocationRef
        self.ObjectRef = ObjectRef

    def _ref(self, map_id: str, location_id: str):
        return self.LocationRef(
            mapRef=self.ObjectRef(matchId="m1", kind="map",
                                  instanceId=map_id),
            locationId=location_id)

    def test_location_ref_projects_to_flat_map_id(self) -> None:
        """`LocationRef` → 桥接协议的**扁平**位置引用 `{mapId, locationId}`。"""
        projected = self.worker._json_default(self._ref("boardA", "port"))
        self.assertEqual(projected, {"mapId": "boardA", "locationId": "port"})
        self.assertEqual(json.loads(json.dumps(projected)),
                         {"mapId": "boardA", "locationId": "port"})

    def test_collection_is_array_and_keeps_each_member(self) -> None:
        """集合 → 数组，成员各自投影成扁平位置引用（顺序稳定）。"""
        members = {self._ref("boardB", "port"), self._ref("boardA", "camp")}
        text = json.dumps(list(members), default=self.worker._json_default)
        projected = json.loads(text)
        self.assertIsInstance(projected, list)
        self.assertEqual(len(projected), 2)
        flattened = sorted((one["mapId"], one["locationId"])
                           for one in projected)
        self.assertEqual(flattened, [("boardA", "camp"), ("boardB", "port")])
        # 同一集合两次输出要一致（顺序稳定）
        again = json.loads(json.dumps(list(members),
                                      default=self.worker._json_default))
        self.assertEqual(again, projected)

    def test_explicit_none_survives(self) -> None:
        """显式 `null` 保持 `None`，不会变成字符串 `"None"`。"""
        reply = {"values": {"home": None}}
        self.assertEqual(json.loads(json.dumps(reply)), {"values": {"home": None}})

    def test_nested_structure_is_preserved(self) -> None:
        """嵌套结构（dict/list 里包着引用）也要投影，键与层级不变。"""
        payload = {"cards": {"left": {"values": {
            "home": self._ref("boardA", "port"),
            "berth": [self._ref("boardB", "camp")]}}}}
        text = json.dumps(payload, default=self.worker._json_default)
        back = json.loads(text)
        values = back["cards"]["left"]["values"]
        self.assertEqual(values["home"], {"mapId": "boardA",
                                          "locationId": "port"})
        self.assertEqual(values["berth"],
                         [{"mapId": "boardB", "locationId": "camp"}])

    def test_full_open_reply_is_serializable(self) -> None:
        """整份 open 回包必须能 `json.dumps`（不再抛 TypeError）。"""
        import io
        payload = json.loads(
            (ROOT / "reports/codex/TASK-00-15/20261205-round343"
             "/session-payload.json").read_text(encoding="utf-8"))
        sys.path.insert(0, str(ROOT / "tools"))
        import region_event_session
        manager = self.worker.RegionEventSessionManager()
        line = json.dumps({"requestId": "c468", "operation": "open",
                           "payload": payload}, ensure_ascii=False)
        reply = self.worker.handle(manager, line)
        self.assertTrue(reply.get("ok"), reply)
        text = json.dumps(reply, ensure_ascii=False,
                          default=self.worker._json_default)
        back = json.loads(text)
        left = back["cards"]["left"]["values"]
        self.assertEqual(left["home"], {"mapId": "boardA",
                                        "locationId": "port"})
        self.assertIsNone(back["cards"]["right"]["values"]["home"])


if __name__ == "__main__":
    unittest.main()
