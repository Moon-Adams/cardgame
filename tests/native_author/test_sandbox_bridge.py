"""M009a ③ 沙箱桥回归（`sandbox_bridge`）。

行内要求：以实际应用目录运行 `node --experimental-strip-types tools/serve_editor.mjs <port>`，
**服务绑定回环地址**，返 URL 与所拥有进程身份或启动诊断。

分两层验：
- **纯函数层**（命令构造、端口校验、回环 URL、找应用目录）—— 不依赖网络；
- **真实启动层**：真起一次 node 服务、拿到回环 URL、再停掉（`RUN_SERVICE=1` 时跑，
  默认跑，因为本机能起；起不来则如实失败而不是跳过）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_sandbox_bridge
```
"""
from __future__ import annotations

import os
import shutil
import socket
import socketserver
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
# C477：本文件里的 `RecordingManager` 会 `import region_event_session`，它在 `tools/`。
# 只加 `python/` 时两项具名回归在独立导入处就失败；这里补齐 `tools/`，
# 让本文件可以**单独**跑，不依赖外部 PYTHONPATH。
sys.path.insert(0, str(ROOT / "tools"))

from native_author import sandbox_bridge as sb  # noqa: E402


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class BuildCommandTests(unittest.TestCase):
    def test_finds_app_root(self) -> None:
        root = sb.find_app_root()
        self.assertIsNotNone(root, "应能找到含 tools/serve_editor.mjs 的目录")
        self.assertTrue((root / "tools" / "serve_editor.mjs").exists())

    def test_command_has_expected_parts(self) -> None:
        root = sb.find_app_root()
        command = sb.build_command(root, 8791)
        self.assertEqual(command[0], "node")
        self.assertIn("--experimental-strip-types", command)
        self.assertTrue(command[2].endswith("serve_editor.mjs"))
        self.assertEqual(command[3], "8791")

    def test_custom_node_binary(self) -> None:
        root = sb.find_app_root()
        self.assertEqual(sb.build_command(root, 9000, "node.exe")[0], "node.exe")

    def test_port_must_be_integer(self) -> None:
        root = sb.find_app_root()
        for bad in ("8791", 8791.0, True, None):
            with self.assertRaises(ValueError):
                sb.build_command(root, bad)

    def test_port_range_enforced(self) -> None:
        root = sb.find_app_root()
        for bad in (0, -1, 65536):
            with self.assertRaises(ValueError):
                sb.build_command(root, bad)

    def test_missing_script_reported(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as blank:
            with self.assertRaises(ValueError):
                sb.build_command(Path(blank), 8791, "node")

    def test_loopback_url(self) -> None:
        self.assertEqual(sb.loopback_url(8791), "http://127.0.0.1:8791/")
        self.assertIn("127.0.0.1", sb.LOOPBACK, "必须绑回环，不能是 0.0.0.0")


class DiagnosticTests(unittest.TestCase):
    def test_missing_app_root(self) -> None:
        result = sb.start_local_sample({"port": 8791,
                                        "app_root": str(ROOT / "没有这个目录")})
        self.assertFalse(result.ok)
        self.assertTrue(result.diagnostics)
        self.assertIn("找不到服务脚本", " ".join(result.diagnostics))

    def test_bad_port_diagnosed(self) -> None:
        result = sb.start_local_sample({"port": "abc"})
        self.assertFalse(result.ok)
        self.assertIn("端口必须是整数", " ".join(result.diagnostics))

    def test_stop_without_process_is_safe(self) -> None:
        sb.ServiceStart(False).stop()          # 不应抛


class RealServiceTests(unittest.TestCase):
    """真起一次服务：这是本片的关键证据。"""

    def test_starts_and_stops_real_service(self) -> None:
        port = free_port()
        result = sb.start_local_sample({"port": port}, timeout=20)
        try:
            self.assertTrue(result.ok, result.diagnostics)
            self.assertIsNotNone(result.url)
            self.assertIn(f":{port}", result.url)
            self.assertIn("127.0.0.1", result.url, "必须是回环地址")
            self.assertIsInstance(result.pid, int)
            self.assertGreater(result.pid, 0)
        finally:
            result.stop()
        self.assertIsNone(result.process, "stop 之后不再持有进程")

    def test_reports_diagnostics_when_script_missing(self) -> None:
        result = sb.start_local_sample(
            {"port": free_port(), "app_root": str(ROOT / "tools" / "nope")})
        self.assertFalse(result.ok)
        self.assertTrue(result.diagnostics)


class ReadinessRegressionTests(unittest.TestCase):
    """C378 `QA-M009A-BRIDGE-READY01`：超时与就绪失真。"""

    def setUp(self) -> None:
        self.holder = Path(tempfile.mkdtemp(prefix="bridge_ready_"))
        (self.holder / "tools").mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.holder, ignore_errors=True)

    def _script(self, body: str) -> None:
        (self.holder / "tools" / "serve_editor.mjs").write_text(
            body, encoding="utf-8")

    def test_fake_url_is_not_ready(self) -> None:
        """打印看似 URL 却从不监听：必须按期限失败并回收。"""
        import time
        port = free_port()
        self._script(
            f'setTimeout(()=>{{console.log("http://127.0.0.1:{port}/");}},200);\n'
            "setInterval(()=>{},1000);\n")
        started = time.monotonic()
        result = sb.start_local_sample(
            {"port": port, "app_root": str(self.holder)}, timeout=0.5)
        elapsed = time.monotonic() - started
        self.assertFalse(result.ok, "只打印 URL 不算就绪")
        self.assertLess(elapsed, 5.0, "不得按 URL 假成功")
        self.assertIsNone(result.process, "失败时要回收本次进程")

    def test_silent_process_times_out(self) -> None:
        """一直不输出：期限必须真的生效（v1 阻塞在 readline 里）。"""
        import time
        port = free_port()
        self._script("setInterval(()=>{},1000);\n")
        started = time.monotonic()
        result = sb.start_local_sample(
            {"port": port, "app_root": str(self.holder)}, timeout=0.3)
        elapsed = time.monotonic() - started
        self.assertFalse(result.ok)
        self.assertLess(elapsed, 5.0, "静默子进程不能让循环卡死")
        self.assertIsNone(result.process)

    def test_non_expected_host_is_refused(self) -> None:
        """打印的不是本次请求的回环地址：拒绝。"""
        port = free_port()
        self._script(
            'setTimeout(()=>{console.log("http://10.0.0.9:1/");},100);\n'
            "setInterval(()=>{},1000);\n")
        result = sb.start_local_sample(
            {"port": port, "app_root": str(self.holder)}, timeout=0.5)
        self.assertFalse(result.ok, "非预期地址不得当成就绪")
        self.assertIsNone(result.process)

    def test_real_service_endpoint_answers(self) -> None:
        """合法对照：真实服务要真的能 GET 到（且绕过环境代理）。"""
        import urllib.request
        port = free_port()
        result = sb.start_local_sample({"port": port}, timeout=25)
        try:
            self.assertTrue(result.ok, result.diagnostics)
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}))
            with opener.open(result.url, timeout=3) as response:
                self.assertEqual(response.status, 200)
        finally:
            result.stop()


class PortOwnershipTests(unittest.TestCase):
    """C391：预占端口必须明确拒绝，且**不得动原监听者**。"""

    def setUp(self) -> None:
        self.holder = Path(tempfile.mkdtemp(prefix="bridge_port_"))
        (self.holder / "tools").mkdir()
        (self.holder / "tools" / "serve_editor.mjs").write_text(
            "setInterval(()=>{},1000);\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.holder, ignore_errors=True)

    def test_occupied_port_is_refused_and_listener_survives(self) -> None:
        port = free_port()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind((sb.LOOPBACK, port))
        listener.listen(5)
        try:
            result = sb.start_local_sample(
                {"port": port, "app_root": str(self.holder)}, timeout=1.0)
            self.assertFalse(result.ok, "端口被占时必须拒")
            self.assertIn("已经有本地服务", result.diagnostics[0])
            self.assertIsNone(result.process, "不该起进程")
            # 原监听者仍在监听（能再次 accept 即说明没被关掉）
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe.settimeout(0.5)
            try:
                self.assertEqual(probe.connect_ex((sb.LOOPBACK, port)), 0,
                                 "原监听者必须还能连上")
            finally:
                probe.close()
        finally:
            listener.close()


class BudgetTests(unittest.TestCase):
    """C391/C393：期限已过的响应不能算就绪，且总耗时要守住预算。"""

    def test_response_after_deadline_is_not_ready(self) -> None:
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class Slow(BaseHTTPRequestHandler):
            def do_GET(self):                     # noqa: N802 - HTTP 接口
                time.sleep(0.6)
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"ok")
                except Exception:                 # noqa: BLE001
                    pass

            def log_message(self, *args):         # noqa: D401 - 静音
                pass

        port = free_port()
        server = HTTPServer((sb.LOOPBACK, port), Slow)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = sb.loopback_url(port)
            ok, _why = sb._endpoint_answers(url, time.monotonic() + 0.3)
            self.assertFalse(ok, "期限之后才到的响应不算就绪")
            ok2, _why2 = sb._endpoint_answers(url, time.monotonic() + 3.0)
            self.assertTrue(ok2, "预算足够时应答就算就绪")
        finally:
            server.shutdown()
            server.server_close()

    def test_slow_body_does_not_exceed_deadline(self) -> None:
        """C393 原例：响应头 0.14 s 到达、正文再慢 0.4 s。

        v1 在拿到头之后还 `response.read(1)`，而那次读没有超时，能把调用拖过
        绝对截止（C393 实测 0.354 s 越过 0.181 s 预算）。现在就绪只看响应头。
        """
        import threading
        import time

        class SlowBody(socketserver.BaseRequestHandler):
            def handle(self):                     # noqa: N802 - 服务器接口
                self.request.recv(1024)
                time.sleep(0.14)
                self.request.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n")
                time.sleep(0.4)                   # 正文故意慢
                try:
                    self.request.sendall(b"hello")
                except Exception:                 # noqa: BLE001
                    pass

        port = free_port()
        server = socketserver.ThreadingTCPServer((sb.LOOPBACK, port), SlowBody)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = sb.loopback_url(port)
            started = time.monotonic()
            ok, _why = sb._endpoint_answers(url, time.monotonic() + 0.35)
            elapsed = time.monotonic() - started
            self.assertTrue(ok, "头在预算内到达就算就绪")
            self.assertLess(elapsed, 0.35,
                            f"总耗时必须守住预算，实际 {elapsed:.3f}s")
        finally:
            server.shutdown()
            server.server_close()


class RecordingManager:
    """记录每次 open 回包里的 sessionId，供测试核实会话确实被关掉。"""

    def __init__(self) -> None:
        from region_event_session import RegionEventSessionManager
        self.inner = RegionEventSessionManager()
        self.opened: list[str] = []

    def open(self, payload):
        reply = self.inner.open(payload)
        if isinstance(reply, dict) and reply.get("sessionId"):
            self.opened.append(reply["sessionId"])
        return reply

    def command(self, *args, **kwargs):
        return self.inner.command(*args, **kwargs)

    def alive(self, session_id: str) -> bool:
        reply = self.inner.command(session_id, f"probe-{session_id}", "status", {})
        return bool(reply.get("ok"))


def _good_package() -> dict:
    from native_author import rules_assembly as ra
    result = ra.assemble_project(ra.load_sample_project(),
                                 include_dependencies=True)
    if not result.ok:
        raise AssertionError(result.diagnostics)
    return {"document": result.document}


class OpenSandboxTests(unittest.TestCase):
    """M035：open_sandbox / reset_sandbox 的失败路径与真实路径。"""

    def setUp(self) -> None:
        self.holder = Path(tempfile.mkdtemp(prefix="sandbox_open_"))
        self._real_start = sb.start_local_sample

        def _forbidden(*_a, **_k):
            raise AssertionError("编译失败时不得起服务")

        sb.start_local_sample = _forbidden

    def tearDown(self) -> None:
        sb.start_local_sample = self._real_start
        shutil.rmtree(self.holder, ignore_errors=True)

    def test_non_object_package_rejected_before_service(self) -> None:
        result = sb.open_sandbox("不是包", {"port": 8791})
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "package")
        self.assertIsNone(result.url)

    def test_container_without_document_rejected_before_service(self) -> None:
        result = sb.open_sandbox({"format": "cardgame-project"}, {"port": 8791})
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "package")
        self.assertTrue(result.diagnostics)

    def test_uncompilable_document_reports_source_path(self) -> None:
        """缺方法目录会在编译阶段失败：带来源定位，且不起服务。"""
        result = sb.open_sandbox(_good_package(), {"port": 8791},
                                 method_catalog={})
        self.assertFalse(result.ok)
        self.assertIn(result.stage, ("compile", "package", "open"))
        self.assertTrue(result.diagnostics)
        self.assertIsNone(result.url)

    def test_service_failure_closes_opened_session(self) -> None:
        manager = RecordingManager()
        real = self._real_start
        sb.start_local_sample = lambda cfg, timeout=0: real(
            {"port": cfg.get("port"), "app_root": str(self.holder)},
            timeout=0.3)
        result = sb.open_sandbox(_good_package(), {"port": free_port()},
                                 manager=manager)
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "service")
        self.assertEqual(len(manager.opened), 1, "应先开过实验会话")
        self.assertFalse(manager.alive(manager.opened[0]),
                         "服务失败后刚开的实验会话必须关掉")

    def test_real_open_reset_and_stop(self) -> None:
        import urllib.request
        sb.start_local_sample = self._real_start
        manager = RecordingManager()
        result = sb.open_sandbox(_good_package(), {"port": free_port()},
                                 manager=manager, timeout=25)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.stage, "ok")
        self.assertTrue(result.url.startswith("http://127.0.0.1:"))
        self.assertIsNotNone(result.session_id)
        self.assertTrue(manager.alive(result.session_id))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(result.url, timeout=3) as response:
            self.assertEqual(response.status, 200)
        pid = result.service.pid

        # 坏包重置：旧会话与服务都保留
        failed = sb.reset_sandbox(result, {"document": {}})
        self.assertFalse(failed.ok)
        self.assertEqual(failed.stage, "reset")
        self.assertTrue(manager.alive(result.session_id), "重置失败不得关旧会话")

        # 好包重置：只换会话，服务与 URL 不变
        old_session = result.session_id
        fresh = sb.reset_sandbox(result, _good_package())
        self.assertTrue(fresh.ok, fresh.diagnostics)
        self.assertEqual(fresh.url, result.url)
        self.assertEqual(fresh.service.pid, pid)
        self.assertNotEqual(fresh.session_id, old_session)
        self.assertFalse(manager.alive(old_session), "旧会话应已关闭")
        self.assertTrue(manager.alive(fresh.session_id))
        self.assertIsNone(result.service, "服务所有权已转给新结果")

        fresh.stop()
        self.assertIsNone(fresh.service)
        self.assertFalse(manager.alive(fresh.session_id))


class C477SandboxPageWiringTests(unittest.TestCase):
    """C477：页面必须能用**同一份包**在自己那侧的 worker 里开局。

    旧缺陷：Qt 侧 `_open_session` 在 Python 进程的 manager 开局，页面经
    `/api/region-event-debug` 打到**另一个进程**的 worker，于是
    `worker is not running; open a session first`。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_page_gets_the_normalized_package(self) -> None:
        """服务给的包是规范化作者包载荷（带 schemaVersion 等），不是裸 document。"""
        from native_author import debug_adapter as da
        payload = da._package_payload(_good_package())
        self.assertIsNotNone(payload, "规范化载荷不该为空")
        for key in ("schemaVersion", "semanticVersion", "packageId",
                    "revision"):
            self.assertIn(key, payload, f"缺 {key} 时页面 open 会被拒")

    def test_sandbox_package_endpoint_absent_without_flag(self) -> None:
        """没带沙盒标志时该端点不存在（不把包白送出去）。"""
        self.assertNotIn("--sandbox-package-stdin", " ".join(
            sb.build_command(sb.find_app_root(), 8765)))
        self.assertIn("--sandbox-package-stdin", " ".join(
            sb.build_command(sb.find_app_root(), 8765, sandbox_stdin=True)))

    def test_package_is_served_and_page_opens_own_session(self) -> None:
        """C477 主缺陷：页面用同一份包在**自己**的 worker 里开局并能查。

        旧表现：拿 Python 侧 sessionId 去问页面，回
        `worker is not running; open a session first`。
        """
        import json as _json
        import urllib.request

        result = sb.open_sandbox(_good_package(), {"port": free_port()},
                                 timeout=30)
        try:
            self.assertTrue(result.ok, (result.stage, result.diagnostics))
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}))
            with opener.open(
                    result.url.rstrip("/") + "/api/sandbox-package",
                    timeout=8) as response:
                served = _json.loads(response.read().decode("utf-8"))
            self.assertIn("schemaVersion", served,
                          "页面收到的是规范化作者包载荷")
            events = served.get("events") or []
            request = urllib.request.Request(
                result.url.rstrip("/") + "/api/region-event-debug",
                data=_json.dumps({
                    "requestId": "wire-open", "operation": "open",
                    "sessionId": "",
                    "payload": {"package": served,
                                "entries": [{"eventId": str(one["id"])}
                                            for one in events],
                                "planSource": "author"}}).encode("utf-8"),
                headers={"Content-Type": "application/json"})
            with opener.open(request, timeout=20) as response:
                opened = _json.loads(response.read().decode("utf-8"))
            self.assertTrue(opened.get("ok"), opened)
            page_session = opened.get("sessionId") or ""
            self.assertTrue(page_session, "页面必须拿到 worker 的 sessionId")
            self.assertNotEqual(page_session, result.session_id,
                                "页面实验局与本地预检是两局")
            status = urllib.request.Request(
                result.url.rstrip("/") + "/api/region-event-debug",
                data=_json.dumps({
                    "requestId": "wire-status",
                    "operation": "status", "sessionId": page_session,
                    "args": {}}).encode("utf-8"),
                headers={"Content-Type": "application/json"})
            with opener.open(status, timeout=20) as response:
                reply = _json.loads(response.read().decode("utf-8"))
            self.assertTrue(reply.get("ok"),
                            "页面必须能用 worker 的 sessionId 查到该局")
        finally:
            result.stop()
        self.application.processEvents()

    def test_reset_sends_new_package_to_page(self) -> None:
        """重置时服务不变，但页面那侧要能换到新包并重开。"""
        import json as _json
        import urllib.request

        result = sb.open_sandbox(_good_package(), {"port": free_port()},
                                 timeout=30)
        try:
            self.assertTrue(result.ok, (result.stage, result.diagnostics))
            badge = None
            try:
                badge = sb.resend_package_marker
            except AttributeError:
                badge = None
            self.assertIsNone(badge, "不该留下临时调试出口")
            fresh = sb.reset_sandbox(result, _good_package())
            self.assertTrue(fresh.ok, fresh.diagnostics)
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}))
            with opener.open(
                    fresh.url.rstrip("/") + "/api/sandbox-package",
                    timeout=8) as response:
                served = _json.loads(response.read().decode("utf-8"))
            self.assertIn("schemaVersion", served,
                          "重置后服务这侧也换成了规范化作者包")
            result = fresh
        finally:
            result.stop()
        self.application.processEvents()


class C477LocationRoundTripTests(unittest.TestCase):
    """C477 第 3 条：用 M008 位置样例核 `LocationRef` 与**显式 null** 往返。

    `_good_package` 的 `black` 定义里 `berth` 是 `bounded_set<location>`、
    `home` 是 `location` 且 `nullable`；`initialSetup.cards` 里 `right` 把
    `berth` 覆盖成 `[{mapId, locationId}]`、把 `home` 覆盖成**显式 null**。
    沙盒会话读回来时，这两者都必须保持原样（不能被当成字符串吞掉或补默认值）。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_location_ref_and_explicit_null_survive_open(self) -> None:
        result = sb.open_sandbox(_good_package(), {"port": free_port()},
                                 timeout=30)
        try:
            self.assertTrue(result.ok, (result.stage, result.diagnostics))
            reply = result.manager.command(
                result.session_id, "c477-loc", "status", {})
            values = ((reply.get("cards") or {}).get("right") or {}) \
                .get("values") or {}
            self.assertEqual(
                values.get("berth"),
                [{"mapId": "boardB", "locationId": "camp"}],
                "LocationRef 必须是 {mapId, locationId}，不能被拍成字符串")
            self.assertIsNone(values.get("home"),
                              "显式 null 必须保持 null（不得回填默认值）")
        finally:
            result.stop()
        self.application.processEvents()

    def test_location_ref_round_trips_through_page(self) -> None:
        """页面那侧开出来的局里，位置值与显式 null 同样保持原样。"""
        import json as _json
        import urllib.request

        result = sb.open_sandbox(_good_package(), {"port": free_port()},
                                 timeout=30)
        try:
            self.assertTrue(result.ok, (result.stage, result.diagnostics))
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}))
            base = result.url.rstrip("/") + "/api/sandbox-package"
            with opener.open(base, timeout=8) as response:
                served = _json.loads(response.read().decode("utf-8"))
            events = served.get("events") or []
            payload = {
                "requestId": "loc-open", "operation": "open",
                "sessionId": "",
                "payload": {
                    "package": served,
                    "entries": [{"eventId": str(one["id"])}
                                for one in events],
                    "planSource": "author"}}
            request = urllib.request.Request(
                result.url.rstrip("/") + "/api/region-event-debug",
                data=_json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"})
            with opener.open(request, timeout=20) as response:
                opened = _json.loads(response.read().decode("utf-8"))
            self.assertTrue(opened.get("ok"), opened)
            values = ((opened.get("cards") or {}).get("right") or {}) \
                .get("values") or {}
            self.assertEqual(
                values.get("berth"),
                [{"mapId": "boardB", "locationId": "camp"}])
            self.assertIsNone(values.get("home"))
        finally:
            result.stop()
        self.application.processEvents()


class C481PackageSwapTests(unittest.TestCase):
    """C481：换工程后不能再试摆旧包；合法换包要能让服务读回**新**包。

    C481 原文：「`sandbox_dialog` 在检查当前工程前无条件取 `_sandbox_package`，
    用户无法察觉仍在试摆旧规则。」
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.addCleanup(window.close)
        return window

    def _served(self, url):
        import json
        import urllib.request

        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
        with opener.open(url.rstrip("/") + "/api/sandbox-package",
                         timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_legal_swap_makes_service_serve_the_new_package(self) -> None:
        """合法换包：服务读回新 packageId（不是旧包）。"""
        from tests.native_author.test_sandbox_bridge import free_port
        import copy
        import json

        first = _good_package()
        result = sb.open_sandbox(first, {"port": free_port()}, timeout=30)
        self.addCleanup(lambda: result.stop())
        self.assertTrue(result.ok, (result.stage, result.diagnostics))
        before = self._served(result.url)
        self.assertEqual(before.get("packageId"), "c264-local")

        # 造一份**合法但不同**的包：改 document 里的 packageId（外层键会被
        # `_package_payload` 规范化覆盖，必须改文档内的那份）。
        second = copy.deepcopy(first)
        inner = second.get("document")
        self.assertIsInstance(inner, dict)
        inner["packageId"] = "c481-swapped"
        # 直接驱动 reset（等价于 sandbox_dialog 换包成功那条分支）。
        fresh = sb.reset_sandbox(result, second)
        self.assertTrue(fresh.ok, fresh.diagnostics)
        after = self._served(fresh.url)
        self.assertEqual(after.get("packageId"), "c481-swapped",
                         "换包后服务必须读回新包，不能仍是旧包")
        self.assertEqual(fresh.url, result.url, "重置不该换端口")
        # 让 cleanup 只停一次：把服务所有权交给 fresh
        result.stop = lambda: None       # type: ignore[assignment]
        self.addCleanup(lambda: fresh.stop())
        self.application.processEvents()

    def test_digest_change_invalidates_cached_package(self) -> None:
        """工程内容变了，摘要就不同 —— 缓存必须失效（C481 第 1 条）。"""
        from native_author import game_export as ge
        import copy

        base = _good_package().get("document") or {}
        one = ge.project_digest(base)
        changed = copy.deepcopy(base)
        changed["packageId"] = "c481-changed"
        two = ge.project_digest(changed)
        self.assertNotEqual(one, two,
                            "内容变了摘要必变，否则过期检测形同虚设")
        self.assertEqual(one, ge.project_digest(copy.deepcopy(base)),
                         "同一内容摘要要稳定")
        self.application.processEvents()


class C482SendFailureTests(unittest.TestCase):
    """C482：送包失败时**不能**报成功，也**不能**提前关掉旧局。

    C482 原文：「模拟送包失败时 Qt 误报成功且提前关闭旧局。」
    旧实现 `reset_sandbox` 在送包之前就 `previous.close_session()`，
    送包失败只记一条 warning 但仍返回 `ok=True`。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_send_failure_keeps_old_session_and_reports_failure(self) -> None:
        import copy
        from unittest import mock

        from tests.native_author.test_sandbox_bridge import free_port

        first = _good_package()
        result = sb.open_sandbox(first, {"port": free_port()}, timeout=30)
        self.addCleanup(lambda: result.stop())
        self.assertTrue(result.ok, (result.stage, result.diagnostics))
        old_session = result.session_id
        old_url = result.url

        second = copy.deepcopy(first)
        second["document"]["packageId"] = "c482-retry"

        # 模拟一次送包失败（仅本进程内，不声称真实断网）。
        with mock.patch.object(sb, "send_sandbox_package",
                               return_value=(False,
                                             "C482 simulated POST failure")):
            failed = sb.reset_sandbox(result, second)

        self.assertFalse(failed.ok, "送包失败必须报失败，不能报成功")
        self.assertEqual(failed.stage, "reset")
        self.assertTrue(any("C482 simulated POST failure" in str(one)
                            for one in failed.diagnostics),
                        "原因要能看见")
        # 旧局仍在：旧结果仍持有它，服务也没被停
        alive = result.manager.command(old_session, "c482-alive", "status", {})
        self.assertTrue(alive.get("ok"), "旧局必须仍然可用")
        self.assertIsNotNone(result.service, "旧服务不能被停掉")
        self.assertEqual(result.url, old_url)

        # 恢复发送后重试应当成功
        recovered = sb.reset_sandbox(result, second)
        self.assertTrue(recovered.ok, recovered.diagnostics)
        self.assertEqual(recovered.url, old_url, "重置不该换端口")
        # 让 cleanup 只停一次
        result.stop = lambda: None       # type: ignore[assignment]
        self.addCleanup(lambda: recovered.stop())
        self.application.processEvents()


if __name__ == "__main__":
    unittest.main()
