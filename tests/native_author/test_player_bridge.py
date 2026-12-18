"""M036 本地玩家桥接（M036-PLAYER-BRIDGE-C468）。

具名：**用 M032 导出包和已签 M033 会话到合法选牌轮，申请本地玩家句柄并打开
授权 URL；未到选牌和开局失败均不给 URL。规则窗接线另派，本片交付不签整行。**

本文件只验**模型**（`player_bridge.open_player`）。规则窗接线不在本片范围。

两层：
- **注入层**：把服务启动器换成假的，验模型自身的判定（选牌轮、句柄、URL 形状、
  两条「不给 URL」）；
- **真实层**：用真的 `sandbox_bridge.start_local_sample` 起一次回环服务，
  核 URL 真能打开玩家页面（服务起不来时如实失败，不跳过）。

具名运行（**不需要**外部 PYTHONPATH，本文件自己把 `python`/`tools` 加进
`sys.path` —— C477 指出 M035 的测试在这一点上依赖了外部环境）：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_player_bridge
```
"""
from __future__ import annotations

import json
import os
import re
import socket
import sys
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import player_bridge as pb          # noqa: E402
from native_author import rules_assembly as ra         # noqa: E402

#: 真到选牌轮的作者样例（R89 系列的既有 fixture）。
CHOICE_SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
                 / "author-example.json")
CATALOG = (ROOT / "packages" / "contracts" / "schema" / "rules-v1" / "0.2.9"
           / "method-catalog.json")


def catalog() -> dict:
    return json.loads(CATALOG.read_bytes())


def choice_package() -> dict:
    """真选牌轮包：`planSource=author` + 空事项，开在 `choose` 轮（p1/p2）。"""
    return {"document": json.loads(CHOICE_SAMPLE.read_text(encoding="utf-8"))}


def plain_package() -> dict:
    """普通样例：能开局，但**没有**选牌轮 —— 用来验「未到选牌不给 URL」。"""
    result = ra.assemble_project(ra.load_sample_project(),
                                 include_dependencies=True)
    if not result.ok:
        raise AssertionError(result.diagnostics)
    return {"document": result.document}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class FakeService:
    """假服务：只提供根地址与 stop，用来验模型而不起真进程。"""

    def __init__(self, ok: bool = True, url: str | None =
                 "http://127.0.0.1:45999/",
                 diagnostics: list[str] | None = None) -> None:
        self.ok = ok
        self.url = url
        self.diagnostics = list(diagnostics or [])
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


def service_at(url: str, ok: bool = True, diagnostics=None):
    def starter(_config, timeout=None):
        return FakeService(ok=ok, url=url, diagnostics=diagnostics)
    return starter


def local_manager():
    """C478：模型层用例显式注入**本地** manager。

    真实路径（不注入）现在会把会话建在服务 worker 里（`ServiceManager`），
    而 `FakeService` 只是个带地址的空壳、并没有真 worker，所以模型层用例
    必须注入本地 manager 才有意义 —— 它们验的是选牌轮判定、句柄形状和 URL。
    """
    from region_event_session import RegionEventSessionManager

    return RegionEventSessionManager()


class UrlShapeTests(unittest.TestCase):
    """交接链接的形状 —— 页面按 `?h=` 读句柄，拼错就打不开。"""

    def test_url_carries_handle_as_h(self) -> None:
        url = pb.player_url("http://127.0.0.1:8000/", "abc123")
        self.assertEqual(url,
                         "http://127.0.0.1:8000/local-player.html?h=abc123")

    def test_url_adds_missing_trailing_slash(self) -> None:
        self.assertEqual(pb.player_url("http://127.0.0.1:8000", "abc"),
                         "http://127.0.0.1:8000/local-player.html?h=abc")

    def test_url_rejects_empty_parts(self) -> None:
        with self.assertRaises(ValueError):
            pb.player_url("", "abc")
        with self.assertRaises(ValueError):
            pb.player_url("http://127.0.0.1:8000/", "")

    def test_player_page_name_matches_served_route(self) -> None:
        """服务只映射 `/local-player.html` 这个短名。"""
        self.assertEqual(pb.PLAYER_PAGE, "local-player.html")


class ModelTests(unittest.TestCase):
    """注入服务启动器：验选牌轮判定、句柄与两条「不给 URL」。"""

    def test_card_choice_round_gets_url_and_handle(self) -> None:
        result = pb.open_player(
            choice_package(), "", {"port": 45999}, generation="m036",
            entries=[], plan_source="author", method_catalog=catalog(),
            start_service=service_at("http://127.0.0.1:45999/"),
            manager=local_manager())
        self.addCleanup(result.stop)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.stage, "ok")
        # 句柄在场且**不透明**（不含会话/对局标识）
        self.assertTrue(result.play_handle)
        self.assertNotIn("rs-", result.play_handle)
        self.assertNotIn("rm-", result.play_handle)
        # 席位与相位来自真回包
        self.assertEqual(result.seat, "p1")
        self.assertEqual(result.phase, "handoff")
        self.assertEqual(result.progress, {"submitted": 0, "total": 2})
        self.assertEqual(result.players, ["p1", "p2"])
        # 交接链接带 ?h= 且含该句柄
        self.assertIn("?h=", result.url)
        self.assertIn(result.play_handle, result.url)
        self.assertTrue(result.url.startswith("http://127.0.0.1:45999/"))

    def test_handle_is_opaque_and_reply_has_no_session(self) -> None:
        """玩家路由的回包**不含** `sessionId`（契约要求）。"""
        from region_event_session import RegionEventSessionManager
        manager = RegionEventSessionManager()
        result = pb.open_player(
            choice_package(), "", {"port": 45999}, generation="m036",
            entries=[], plan_source="author", method_catalog=catalog(),
            manager=manager,
            start_service=service_at("http://127.0.0.1:45999/"))
        self.addCleanup(result.stop)
        self.assertTrue(result.ok, result.diagnostics)
        handle = result.play_handle
        for operation in ("view", "take"):
            reply = manager.local_player_command(handle, f"r-{operation}",
                                                  operation, {})
            self.assertTrue(reply.get("ok"), reply)
            self.assertNotIn("sessionId", reply,
                             f"{operation} 回包不该带会话标识")
            self.assertNotIn("matchId", reply)

    def test_not_at_card_choice_round_gives_no_url(self) -> None:
        """普通包能开局，但没选牌轮 → 不给 URL、不起服务、收回对局。"""
        called: list[int] = []

        def starter(_config, timeout=None):
            called.append(1)
            return FakeService()

        result = pb.open_player(
            plain_package(), "", {"port": 45998}, generation="plain",
            plan_source="author", method_catalog=catalog(),
            manager=local_manager(),
            start_service=starter)
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "round")
        self.assertIsNone(result.url, "未到选牌轮不该发 URL")
        self.assertIsNone(result.play_handle)
        self.assertIsNone(result.session_id, "对局应被收回")
        # C478 改了顺序：会话必须建在服务内 worker，所以**先起服务再开局**；
        # 「未到选牌轮」时服务已经起过，失败路径必须把它停掉（不留孤儿）。
        self.assertEqual(called, [1], "服务会先起一次")
        self.assertIsNone(result.service, "失败后不该继续持有服务")
        self.assertTrue(any("选牌" in str(one) for one in result.diagnostics))

    def test_open_failure_gives_no_url(self) -> None:
        """开局失败 → 不给 URL（坏包连编译都过不了）。"""
        result = pb.open_player(
            {"document": {"packageId": ""}}, "", {}, generation="bad",
            method_catalog=catalog(), start_service=service_at(
                "http://127.0.0.1:45997/"),
            manager=local_manager())
        self.assertFalse(result.ok)
        self.assertIsNone(result.url)
        self.assertTrue(result.diagnostics)

    def test_service_failure_gives_no_url_and_reclaims_session(self) -> None:
        """服务起不来 → 不给 URL，并把已开的对局收回。"""
        result = pb.open_player(
            choice_package(), "", {"port": 45997}, generation="busy",
            entries=[], plan_source="author", method_catalog=catalog(),
            start_service=service_at(
                None, ok=False,
                diagnostics=["端口 45997 上已经有本地服务在监听"]))
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "service")
        self.assertIsNone(result.url, "服务没起来就不该发 URL")
        self.assertIsNone(result.session_id, "对局应被收回")
        # C478 改了顺序：**先起服务再开局**（句柄必须由服务内 worker 签发）。
        # 服务起不来时还没开局，因此这里没有句柄——旧断言「句柄已申请到」
        # 属于「先开局后起服务」的旧顺序，已不适用。
        self.assertIsNone(result.play_handle,
                          "服务没起来时不该有句柄（还没开局）")
        self.assertTrue(result.diagnostics)

    def test_unknown_seat_gives_no_url(self) -> None:
        result = pb.open_player(
            choice_package(), "p9", {"port": 45996}, generation="p9",
            entries=[], plan_source="author", method_catalog=catalog(),
            start_service=service_at("http://127.0.0.1:45996/"),
            manager=local_manager())
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "round")
        self.assertIsNone(result.url)
        self.assertTrue(any("p9" in str(one) for one in result.diagnostics))

    def test_named_seat_is_honoured(self) -> None:
        """指定乙先手：席位要按传进来的算。"""
        result = pb.open_player(
            choice_package(), "p2", {"port": 45995}, generation="p2",
            entries=[], plan_source="author", method_catalog=catalog(),
            start_service=service_at("http://127.0.0.1:45995/"),
            manager=local_manager())
        self.addCleanup(result.stop)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.seat, "p2")

    def test_actual_waiting_seats_allow_second_seat(self) -> None:
        manager = local_manager()
        seen = []

        def choose(seats):
            seen.append(seats)
            return seats[1]

        result = pb.open_player(
            choice_package(), entries=[], plan_source="author", manager=manager,
            start_service=service_at("http://127.0.0.1:45995/"),
            select_first_seat=choose)
        self.addCleanup(result.stop)
        self.assertEqual(seen, [("p1", "p2")])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.seat, "p2")
        reply = manager.local_player_command(result.play_handle, "seat-view", "view", {})
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual(reply.get("seat"), "p2")
        self.assertNotIn("sessionId", reply)

    def test_cancel_or_invalid_callback_reclaims_only_candidate(self) -> None:
        for selected, stage in ((None, "cancelled"), ("outsider", "seat")):
            with self.subTest(selected=selected):
                service = FakeService()
                manager = local_manager()
                previous = pb.open_player(
                    choice_package(), entries=[], plan_source="author",
                    manager=manager, start_service=service_at("http://127.0.0.1:45994/"))
                self.addCleanup(previous.stop)
                self.assertTrue(previous.ok, previous.diagnostics)
                result = pb.open_player(
                    choice_package(), entries=[], plan_source="author", manager=manager,
                    start_service=lambda _config: service,
                    select_first_seat=lambda _seats: selected)
                self.assertFalse(result.ok)
                self.assertEqual(result.stage, stage)
                self.assertIsNone(result.url)
                self.assertIsNone(result.session_id)
                self.assertTrue(service.stopped)
                self.assertEqual(list(manager.sessions), [previous.session_id])
                reply = manager.local_player_command(previous.play_handle, "old-view", "view", {})
                self.assertTrue(reply.get("ok"), reply)

    def test_author_entries_are_event_id_only(self) -> None:
        """作者模式补的 entries 只带 `eventId` —— 带调用列表会被 open 拒。"""
        entries = pb._author_entries(plain_package())
        self.assertTrue(entries)
        for one in entries:
            self.assertEqual(list(one), ["eventId"])

    def test_default_starter_reuses_sandbox_bridge(self) -> None:
        """复用不是口头说的：默认启动器就是 M035 的 `start_local_sample`。"""
        import inspect
        source = inspect.getsource(pb.default_start_service)
        self.assertIn("sandbox_bridge", source)
        self.assertIn("start_local_sample", source)


class FirstSeatDialogTests(unittest.TestCase):
    def test_can_choose_or_cancel_in_the_qt_dialog(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QInputDialog
        from native_author.player_dialog import select_first_seat

        app = QApplication.instance() or QApplication([])
        actual_seats = ("red", "blue")
        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                current_labels = []

                def interact():
                    dialog = app.activeModalWidget()
                    if not isinstance(dialog, QInputDialog):
                        if dialog is not None:
                            dialog.reject()
                        return
                    current_labels.extend(dialog.comboBoxItems())
                    if accepted:
                        dialog.setTextValue(actual_seats[1])
                        dialog.accept()
                    else:
                        dialog.reject()

                QTimer.singleShot(0, interact)
                selected = select_first_seat(actual_seats)
                self.assertEqual(current_labels, list(actual_seats))
                self.assertEqual(selected, "blue" if accepted else None)


    def test_rules_window_cancellation_and_second_seat(self) -> None:
        import tempfile
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QInputDialog
        from native_author import rules_document as rd
        from native_author.rules_window import RulesWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "双人选牌.json"
            project = rd.empty_rules_project(choice_package()["document"])
            saved = rd.save_rules_project(project, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            window = RulesWindow()
            self.addCleanup(window.close)
            self.addCleanup(window.stop_player_service)
            self.assertTrue(window.open_project(path), window.status_label.text())
            window.show()
            app.processEvents()
            seen = []
            for accepted in (False, True):
                def interact():
                    dialog = app.activeModalWidget()
                    if not isinstance(dialog, QInputDialog):
                        if dialog is not None:
                            dialog.reject()
                        return
                    seen.append(tuple(dialog.comboBoxItems()))
                    if accepted:
                        dialog.setTextValue("p2")
                        dialog.accept()
                    else:
                        dialog.reject()

                QTimer.singleShot(0, interact)
                window.player_button.click()
                if not accepted:
                    self.assertIsNone(window._player_result)
                    self.assertEqual(window.player_link(), "")
                    self.assertIn("已取消", window.status_label.text())
            self.assertEqual(seen, [("p1", "p2"), ("p1", "p2")])
            self.assertIsNotNone(window._player_result, window.status_label.text())
            self.assertEqual(window._player_result.seat, "p2")
            self.assertEqual(window._player_result.phase, "handoff")
            self.assertIn("/local-player.html?h=", window.player_link())
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(window.player_link(), timeout=10) as response:
                self.assertEqual(response.status, 200)


class RealServiceTests(unittest.TestCase):
    """通过实际回环服务访问由真实 worker 签发的玩家页地址。"""

    def _page_status(self, url: str) -> tuple[int, str]:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(url, timeout=10) as answer:
                return answer.status, answer.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")

    def test_real_service_serves_player_page_at_handover_url(self) -> None:
        port = free_port()
        result = pb.open_player(
            choice_package(), "", {"port": port}, generation="real",
            entries=[], plan_source="author", method_catalog=catalog(),
            select_first_seat=lambda seats: seats[1])
        if not result.ok:
            self.fail("真实服务没起来："
                      f"stage={result.stage} {result.diagnostics}")
        self.addCleanup(result.stop)
        self.assertTrue(result.url)
        self.assertIn("?h=", result.url)
        # 交接链接里不该出现会话/对局标识
        self.assertIsNone(re.search(r"(rs|rm)-[0-9a-f]{8,}", result.url),
                          "交接链接不该带调试会话标识")

        self.assertEqual(result.seat, "p2")
        root_status, _ = self._page_status(f"http://127.0.0.1:{port}/")
        self.assertEqual(root_status, 200)
        status, page = self._page_status(result.url)
        self.assertEqual(status, 200)
        self.assertIn("playHandle", page,
                      "玩家页面应自己从 ?h= 读句柄并发给玩家路由")


class C478ServiceWorkerHandleTests(unittest.TestCase):
    """C478：句柄必须由**服务内 worker** 签发，页面首次 `view` 才能接手。

    旧缺陷（C478 原文）：`open_player` 先向本进程 manager 申请句柄，随后另起
    Node 服务；`serve_editor` 的玩家路由转交另一个 `region_event_worker`，
    后者没有这局 —— 作者给出的链接在浏览器里首次 `view` 就 `worker is not running`。

    这里不注入 `manager`，让 `open_player` 自己走 `ServiceManager`
    （真实服务 + 真实 worker），再用**玩家路由**做首次 `view` 与 `take`。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _post_player(self, base_url, handle, operation):
        import json
        import urllib.request

        request = urllib.request.Request(
            base_url.rstrip("/") + "/api/local-player",
            data=json.dumps({"playHandle": handle,
                             "operation": operation}).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=25) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_first_view_and_take_use_the_service_worker(self) -> None:
        from tests.native_author.test_sandbox_bridge import free_port

        port = free_port()
        result = pb.open_player(
            choice_package(), "", {"port": port}, generation="c478",
            entries=[], plan_source="author", method_catalog=catalog(),
            timeout=40)
        self.addCleanup(result.stop)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.stage, "ok")
        self.assertIsInstance(result.manager, pb.ServiceManager,
                              "真实路径必须用服务适配对象，不能用本地 manager")
        handle = result.play_handle
        self.assertTrue(handle, "要有句柄")
        # 交接链接里不得出现调试标识
        self.assertIsNone(re.search(r"(rs|rm)-[0-9a-f]{8,}", result.url or ""),
                          "交接链接不该带调试会话标识")
        base = result.url.split("/local-player.html", 1)[0]

        first = self._post_player(base, handle, "view")
        self.assertTrue(first.get("ok"), first)
        self.assertEqual(first.get("seat"), "p1")
        self.assertEqual(first.get("phase"), "handoff")
        self.assertEqual(first.get("progress"),
                         {"submitted": 0, "total": 2})
        # 玩家回执不得带作者侧的会话/对局标识
        self.assertNotIn("sessionId", first)
        self.assertNotIn("matchId", first)

        taken = self._post_player(base, handle, "take")
        self.assertTrue(taken.get("ok"), taken)
        self.assertNotIn("sessionId", taken)
        self.assertNotIn("matchId", taken)
        self.application.processEvents()


if __name__ == "__main__":
    unittest.main()
