"""M036：本地玩家桥接（同设备试玩的授权交接入口）。

从作者游戏包建一条**独立对局**，停在合法选牌轮，向 M033 的
`RegionEventSessionManager` 申请一个**不透明玩家句柄**，再返回**授权交接
URL**（`/local-player.html?h=<playHandle>`）与所拥有的服务进程；失败给阶段诊断。

契约：`packages/contracts/schema/rules-v1/local-player-handoff-v1.1.json`
（`status: frozen-for-implementation`）。

三条来自契约与 `local_player.py` 的硬约束：

- **句柄不透明**：`playHandle` 是随机串，不含 `sessionId` / `matchId` / 玩家名；
- **玩家回包不含调试数据**：`local_player_command` 只回 `replyFields`
  （`phase`/`seat`/`progress`/`roundId`/`roundGeneration`/`choices`/
  `resultRows`/`nextHandle`），**没有** `sessionId`；
- **页面从句柄读 `?h=`**：`local-player.html` 用
  `new URLSearchParams(location.search).get("h")`，所以交接链接必须带这个参数。

**不给 URL 的两种情况**（本单具名）：
1. **未到选牌轮** —— `start_local_play` 拒绝（`当前不是选牌阶段…`）；
2. **开局失败** —— 编译或 `open` 不过。

服务启动/停止复用 `sandbox_bridge` 的既有实现（回环绑定、进程身份、
输出流显式关闭），本模块不另写一份。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

__all__ = ["PlayerResult", "open_player", "player_url", "PLAYER_PAGE",
           "default_start_service"]

#: 玩家页面的**短地址**（`serve_editor.mjs` 只映射这个名字）。
PLAYER_PAGE = "local-player.html"

#: 交接链接里句柄的参数名 —— 页面按 `?h=` 读。
HANDLE_PARAM = "h"

DEFAULT_METHOD_CATALOG = (
    Path(__file__).resolve().parents[2] / "packages" / "contracts" / "schema"
    / "rules-v1" / "0.2.9" / "method-catalog.json")


def default_start_service(service_config: Mapping[str, Any],
                          timeout: float | None = None):
    """默认的服务启动器：**复用** `sandbox_bridge.start_local_sample`。

    这里**延迟导入**并且允许外部注入，有两个原因：

    - 服务启动是 M035 的既有实现，本单不另写一份（复用回环绑定、进程身份、
      输出流关闭、端口占用拒绝等既有行为）；
    - M035 的 `sandbox_bridge.py` 可能与本单并行返修。本单只要求
      「拿到一个能用的服务根地址」，把启动器做成可注入的，本单模型就能
      在不受对方文件影响的前提下验证；生产路径仍走它。
    """
    from . import sandbox_bridge as sb
    if timeout is None:
        return sb.start_local_sample(dict(service_config or {}))
    return sb.start_local_sample(dict(service_config or {}), timeout=timeout)


def _author_entries(game_package: Mapping[str, Any]) -> list[dict] | None:
    """按包内声明的事件补 `entries`，**只带 `eventId`**。

    作者模式（`planSource='author'`）下段一律取包里保存的 `segments`，
    所以 `entries` **不许**带 `paymentInvocationIds`/`resultInvocationIds`
    —— 带上就被 `open` 拒（实测报
    `entries[i].paymentInvocationIds is not allowed when planSource is 'author'`）。
    拿不到 document 时返回 `None`，交给调用方仍按缺省处理。
    """
    from . import debug_adapter as da
    payload = da._package_payload(game_package)
    if not isinstance(payload, Mapping):
        return None
    entries: list[dict] = []
    for one in payload.get("events") or []:
        if isinstance(one, Mapping) and one.get("id"):
            entries.append({"eventId": str(one["id"])})
    return entries


def player_url(base_url: str, play_handle: str) -> str:
    """把服务根地址与句柄拼成交接链接。

    `base_url` 形如 `http://127.0.0.1:<port>/`；结果一定带 `?h=`，
    因为玩家页面只从那里读句柄。
    """
    if not isinstance(base_url, str) or base_url == "":
        raise ValueError("player_url 需要非空服务地址")
    if not isinstance(play_handle, str) or play_handle == "":
        raise ValueError("player_url 需要非空句柄")
    root = base_url if base_url.endswith("/") else base_url + "/"
    return f"{root}{PLAYER_PAGE}?{HANDLE_PARAM}={play_handle}"


class PlayerResult:
    """玩家桥接结果。

    - `stage`：`package`/`compile`/`open`/`round`/`seat`/`cancelled`/`service`/`url`/`ok`；
    - `url`：**只在真到选牌轮且服务起来后**才有值；
    - `play_handle`/`seat`/`phase`/`progress`/`players`：句柄与席位投影；
    - `manager`/`session_id`：本结果持有的独立对局（仅本结果关闭它）；
    - `service`：本结果持有的 `ServiceStart`（仅本结果停掉它）。
    """

    def __init__(self, ok: bool, *, stage: str = "", url: str | None = None,
                 play_handle: str | None = None, seat: str | None = None,
                 phase: str | None = None,
                 progress: Mapping[str, Any] | None = None,
                 players: list[str] | None = None,
                 service: Any = None, manager: Any = None,
                 session_id: str | None = None, identity: dict | None = None,
                 generation: str | None = None, compiled: Any = None,
                 diagnostics: list | None = None) -> None:
        self.ok = ok
        self.stage = stage
        self.url = url
        self.play_handle = play_handle
        self.seat = seat
        self.phase = phase
        self.progress = dict(progress or {})
        self.players = list(players or [])
        self.service = service
        self.manager = manager
        self.session_id = session_id
        self.identity = identity
        self.generation = generation
        self.compiled = compiled
        self.diagnostics = list(diagnostics or [])

    def close_session(self) -> bool:
        """关闭本结果的独立对局；无会话视为成功。"""
        if self.manager is None or not self.session_id:
            self.session_id = None
            return True
        import uuid
        reply = self.manager.command(
            self.session_id, f"player-close-{uuid.uuid4().hex}", "close", {})
        closed = isinstance(reply, Mapping) and bool(reply.get("ok"))
        if closed:
            self.session_id = None
        return closed

    def stop(self) -> None:
        """关对局并停掉本结果持有的服务（只停自己起的）。"""
        try:
            self.close_session()
        finally:
            if self.service is not None:
                self.service.stop()
                self.service = None

    def __repr__(self) -> str:                 # pragma: no cover - 调试用
        return (f"PlayerResult(ok={self.ok}, stage={self.stage!r}, "
                f"seat={self.seat!r}, url={self.url}, "
                f"session={self.session_id})")


def _load_default_catalog() -> dict:
    import json
    return json.loads(DEFAULT_METHOD_CATALOG.read_bytes())


class ServiceManager:
    """C478：把「管理器」接到**本机服务内的 worker** 上。

    根因（C478 原文）：「`player_bridge.open_player` 先向本进程 manager 申请句柄，
    随后另起 Node 服务。`serve_editor` 的玩家路由转交另一个 `region_event_worker`，
    后者没有这局。」于是作者给出的链接在浏览器里首次 `view` 就被判交接失效。

    这个对象的 `open` / `command` / `start_local_play` 全部转成对
    `POST /api/region-event-debug` 的请求，因此会话和句柄都由**同一个 worker**签发，
    网页侧直接可用。
    """

    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        self.base_url = str(base_url or "").rstrip("/")
        self.timeout = float(timeout)
        self._seq = 0

    def _endpoint(self) -> str:
        return f"{self.base_url}/api/region-event-debug"

    def _post(self, message: dict) -> dict:
        """直连本次服务（不走环境代理），把回包原样返回。"""
        import json
        import urllib.error
        import urllib.request

        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._endpoint(), data=body,
            headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=self.timeout) as response:
                text = response.read().decode("utf-8")
        except urllib.error.URLError as error:
            return {"ok": False, "stage": "bridge",
                    "error": f"worker 不可达：{error}"}
        except OSError as error:
            return {"ok": False, "stage": "bridge",
                    "error": f"worker 请求失败：{error}"}
        try:
            reply = json.loads(text or "{}")
        except ValueError as error:
            return {"ok": False, "stage": "bridge",
                    "error": f"worker 回包不是 JSON：{error}"}
        return reply if isinstance(reply, dict) else {
            "ok": False, "stage": "bridge", "error": "worker 回包不是对象"}

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    def open(self, payload: Mapping[str, Any]) -> dict:
        """与 `RegionEventSessionManager.open(payload)` 同形，但打到服务。"""
        return self._post({
            "requestId": self._next_id("player-open"),
            "operation": "open",
            "sessionId": "",
            "payload": dict(payload),
        })

    def command(self, session_id: str, command_id: str,
                operation: str, args: Mapping[str, Any] | None = None
                ) -> dict:
        """与本地 manager 的 `command` 同形。"""
        return self._post({
            "requestId": self._next_id("player-cmd"),
            "operation": operation,
            "sessionId": str(session_id or ""),
            "commandId": command_id,
            "args": dict(args or {}),
        })

    def start_local_play(self, session_id: str,
                         first_seat: str = "") -> dict:
        """C478：调服务的 `startLocalPlay`，传 `sessionId` 与 `args.firstSeat`。"""
        return self._post({
            "requestId": self._next_id("player-play"),
            "operation": "startLocalPlay",
            "sessionId": str(session_id or ""),
            "args": {"firstSeat": str(first_seat or "")},
        })


def open_player(game_package: Mapping[str, Any],
                first_seat: str = "",
                service_config: Mapping[str, Any] | None = None,
                *, generation: str | None = None,
                setup: Mapping[str, Any] | None = None,
                entries: list | None = None,
                plan_source: str | None = None,
                manager: Any = None,
                method_catalog: Mapping[str, Any] | None = None,
                capability_profile: Mapping[str, Any] | None = None,
                timeout: float | None = None,
                start_service: Callable[..., Any] | None = None,
                select_first_seat: Callable[[tuple[str, ...]], str | None] | None = None
                ) -> PlayerResult:
    """从作者游戏包建独立对局、申请玩家句柄并返回交接 URL。

    在回环服务的同一 worker 中真实开局，选定首席后申请不透明句柄。
    若传入选择回调，仅提供正在等待的席位。回调取消时关闭候选局并停止其服务。
    显式传入首席的既有调用继续由会话验证席位。
    """
    if not isinstance(game_package, Mapping):
        return PlayerResult(False, stage="package", generation=generation,
                            diagnostics=["游戏包必须是 JSON 对象"])

    from . import debug_adapter as da

    document = da._package_payload(game_package) or {}
    opening = document.get("initialSetup")
    options = opening.get("matchOptions") if isinstance(opening, Mapping) else None
    policies = options.get("regions") if isinstance(options, Mapping) else None
    if isinstance(policies, Mapping):
        for identifier, policy in policies.items():
            visibility = policy.get("visibility") if isinstance(policy, Mapping) else None
            if isinstance(visibility, Mapping) and any(
                    audience != "public" for audience in visibility.values()):
                return PlayerResult(
                    False, stage="package", generation=generation,
                    diagnostics=[f"区域 {identifier} 设置了受限可见性。"
                                 "当前同设备玩家页尚未接入该规则，无法生成交接链接。"])

    # 作者模式下 `entries` 只许带 `eventId`：没显式给就按包里的事件表。
    if entries is None and plan_source == "author":
        entries = _author_entries(game_package)

    # ① 先起服务 —— 会话必须建在**这个服务**的 worker 里。
    starter = start_service if start_service is not None else \
        default_start_service
    if timeout is None:
        service = starter(dict(service_config or {}))
    else:
        service = starter(dict(service_config or {}), timeout=timeout)
    if not getattr(service, "ok", False):
        return PlayerResult(
            False, stage="service", generation=generation,
            service=service,
            diagnostics=list(getattr(service, "diagnostics", None)
                             or ["服务启动失败"]))

    service_url = str(getattr(service, "url", "") or "")

    def _stop_service(result: PlayerResult) -> PlayerResult:
        """失败收尾：关掉本次对局，并停掉**本次起的**服务（不留孤儿）。"""
        try:
            result.close_session()
        finally:
            if result.service is not None:
                try:
                    result.service.stop()
                finally:
                    result.service = None
        return result

    # ② 用服务适配对象开局；显式注入的 `manager` 仍然优先（测试可控）。
    # 服务没给出回环地址时（例如注入了不带 URL 的假服务）退回本进程 manager，
    # 这样既保留既有的可控测试路径，也在真实路径上把会话建在服务 worker 里。
    if manager is not None:
        runner = manager
    elif service_url:
        runner = ServiceManager(service_url)
    else:
        from region_event_session import RegionEventSessionManager

        runner = RegionEventSessionManager()
    started = da.compile_and_start(
        game_package, generation,
        setup,
        # `entries=None` 表示「按包里声明的事件补全」——交给
        # `compile_and_start` 自己的缺省逻辑，本模块**不**把它压成空列表，
        # 否则普通包会被 `entries must be a non-empty list` 挡在开局，
        # 看起来像「开局失败」，实际是「这个包没有选牌轮」。
        entries=(list(entries) if entries is not None else None),
        flow_id=None,
        plan_source=plan_source,
        method_catalog=(method_catalog if method_catalog is not None
                        else _load_default_catalog()),
        capability_profile=capability_profile,
        manager=runner)
    if not started.ok:
        return _stop_service(PlayerResult(
            False, stage=started.stage or "compile", generation=generation,
            identity=started.identity, compiled=started.compiled,
            manager=runner, service=service,
            diagnostics=list(started.diagnostics)))

    opened = started.session or {}
    session_id = opened.get("sessionId")
    if not isinstance(session_id, str) or session_id == "":
        return _stop_service(PlayerResult(
            False, stage="open", generation=generation,
            identity=started.identity, manager=runner, service=service,
            diagnostics=["开局回包里没有 sessionId"]))

    def _give_up(stage: str, message: str) -> PlayerResult:
        """失败收尾：关掉刚开的对局与本次服务，**不**留孤儿，**不**给 URL。"""
        return _stop_service(PlayerResult(
            False, stage=stage, generation=generation,
            identity=started.identity, compiled=started.compiled,
            manager=runner, session_id=session_id, service=service,
            diagnostics=[message]))

    # 使用真实选牌轮的待提交席位。工程中的玩家定义还可能包括旁观者，
    # 已开对局的玩家列表也不足以说明谁参加了本轮。
    if select_first_seat is not None:
        waiting = opened.get("waiting") or {}
        seats = tuple(waiting.get("waitingFor") or ())
        if not seats:
            return _give_up("round", "当前没有等待提交的选牌席位")
        try:
            selected = select_first_seat(seats)
        except Exception as error:
            return _give_up("seat", f"首席选择失败：{error}")
        if selected is None:
            return _give_up("cancelled", "已取消选择首席")
        if selected not in seats:
            return _give_up("seat", f"席位 {selected!r} 不在当前选牌轮中")
        first_seat = selected

    play = runner.start_local_play(session_id, str(first_seat or ""))
    if not isinstance(play, Mapping) or not play.get("ok"):
        reason = (play or {}).get("error") if isinstance(play, Mapping) else play
        return _give_up("round", f"未到合法选牌轮：{reason}")
    handle = play.get("playHandle")
    if not isinstance(handle, str) or handle == "":
        return _give_up("round", "申请到句柄但回包里没有 playHandle")

    # ④ 交接链接
    try:
        url = player_url(service_url, handle)
    except ValueError as error:
        return _give_up("url", str(error))

    return PlayerResult(
        True, stage="ok", url=url, service=service, manager=runner,
        session_id=session_id, play_handle=handle, seat=play.get("seat"),
        phase=play.get("phase"), progress=play.get("progress"),
        players=[str(one) for one in (play.get("players") or ())],
        identity=started.identity, generation=generation,
        compiled=started.compiled)
