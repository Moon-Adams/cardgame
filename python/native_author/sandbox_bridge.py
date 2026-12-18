"""M009a ③：以应用目录启动本地编辑器服务（沙箱桥）。

行文：「拟 `native/sandbox_bridge.py start_local_sample(service_config)` 以实际应用目录
运行 `node --experimental-strip-types tools/serve_editor.mjs <port>`（发行如已编译为
等效模块则走其入口），使用发行 Python，**服务绑定回环地址**，返 URL 和所拥有进程身份
或启动诊断。」

本模块只负责：**构造命令、绑定回环、起进程、把 URL/诊断交回、可停**。
浏览器侧的导入与 open/step 实测不在本片（属 C/E 的操作者职责）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

LOOPBACK = "127.0.0.1"
DEFAULT_TIMEOUT = 20.0
# C477：沙盒模式的命令行标志。服务只在这个模式下从标准输入读作者游戏包，
# 并把该包提供给本机实验入口（不落公共静态目录）。
SANDBOX_STDIN_FLAG = "--sandbox-package-stdin"
URL_PATTERN = re.compile(r"https?://[^\s\"']+")


class ServiceStart:
    """启动结果：成功给 URL 与进程身份，失败给诊断。"""

    def __init__(self, ok: bool, url: str | None = None,
                 pid: int | None = None, process: Any = None,
                 diagnostics: list[str] | None = None) -> None:
        self.ok = ok
        self.url = url
        self.pid = pid
        self.process = process
        self.diagnostics = diagnostics or []

    def stop(self) -> None:
        """停掉自己持有的那个进程（只停本对象起的）。"""
        process = self.process
        if process is None:
            return
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
        finally:
            # C477：`stdout=PIPE`／`stdin=PIPE` 的流必须显式关掉，否则停服务后
            # 留下 ResourceWarning（未关闭流）。统一走 close_process_streams。
            close_process_streams(process)
            self.process = None

    def __repr__(self) -> str:                 # pragma: no cover - 调试用
        return f"ServiceStart(ok={self.ok}, url={self.url}, pid={self.pid})"


def find_app_root(start: Path | None = None) -> Path | None:
    """找出含 `tools/serve_editor.mjs` 的目录（从当前文件向上找）。"""
    here = (start or Path(__file__).resolve())
    for parent in [here, *here.parents]:
        if (parent / "tools" / "serve_editor.mjs").exists():
            return parent
    return None


def build_command(app_root: Path, port: int,
                  node: str = "node",
                  sandbox_stdin: bool = False) -> list[str]:
    """构造启动命令；**端口必须显式给出且合法**（不猜、不用随机端口）。"""
    if isinstance(port, bool) or not isinstance(port, int):
        raise ValueError("端口必须是整数")
    if not 1 <= port <= 65535:
        raise ValueError(f"端口超出范围：{port}")
    script = app_root / "tools" / "serve_editor.mjs"
    if not script.exists():
        raise ValueError(f"找不到服务脚本：{script}")
    command = [node, "--experimental-strip-types", str(script), str(port)]
    # C477：沙盒模式下告诉服务「实验包从标准输入来」——服务只把这份包给
    # 本机实验入口，不写进公共静态目录，也不跨进程共享管理器。
    if sandbox_stdin:
        command.append(SANDBOX_STDIN_FLAG)
    return command


def loopback_url(port: int) -> str:
    """服务应绑回环：返回本机回环 URL。"""
    return f"http://{LOOPBACK}:{port}/"


def _diagnostics_tail(process: Any, limit: int = 6) -> list[str]:
    """把子进程最近几行输出收成诊断（进程已退出时用）。"""
    text = ""
    try:
        if process.stdout is not None:
            text = process.stdout.read() or ""
    except Exception:
        text = ""
    lines = [one.strip() for one in text.splitlines() if one.strip()]
    return lines[-limit:] if lines else ["（子进程没有输出）"]


def _stream_lines(process: Any, sink: "queue.Queue[str | None]") -> None:
    """在后台线程里把子进程输出逐行送进队列（读完放一个 None 收尾）。

    C378 `QA-M009A-BRIDGE-READY01`：主循环里直接 `readline()` 会**阻塞**，
    期限只在两次读之间检查；子进程一直不打印时主循环卡死在里面。
    用线程 + 队列把"读"和"等"分开，等待就有了真正的时间上限。
    """
    try:
        stream = process.stdout
        if stream is None:
            return
        for line in iter(stream.readline, ""):
            sink.put(line)
    except Exception:                          # noqa: BLE001 - 读失败只当输出结束
        pass
    finally:
        sink.put(None)


def _port_in_use(port: int, deadline: float | None = None) -> bool:
    """本机该端口是否已有服务在监听（C391：预占端口必须明确拒绝）。

    只做**被动探测**：连一下看通不通，绝不向对方发请求、也绝不碰它的进程。
    C393：预检也要吃**同一个单调时钟 deadline** 的剩余预算。
    """
    import socket

    budget = 0.2 if deadline is None else min(0.2, _remaining(deadline))
    if budget <= 0:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(budget)
        return probe.connect_ex((LOOPBACK, port)) == 0


def _remaining(deadline: float) -> float:
    """距截止时间还剩多少秒（单调时钟；已过期返回 0）。"""
    import time

    return max(0.0, deadline - time.monotonic())


def _read_response_within(opener: Any, url: str, deadline: float
                          ) -> tuple[bool, str]:
    """在**剩余预算内**完成一次 GET；收到响应头即算在监听（不读正文）。

    C393 `QA-M009A-BRIDGE01`：「读到响应头后，如就绪只需 HTTP 应答就结束探测」。
    v1 在 `opener.open` 成功后还 `response.read(1)`，而那次读**没有超时**——
    正文慢的服务器能把调用拖过绝对截止（C393 实测：响应头 0.140 s 到达、
    正文再慢 0.354 s，越过内部 deadline 0.174 s）。

    现在：就绪只看响应头；读完头再看一次预算，超期一律不算就绪。
    """
    import urllib.error

    budget = _remaining(deadline)
    if budget <= 0:
        return False, "期限已过"
    try:
        response = opener.open(url, timeout=budget)
        try:
            # C393：「如就绪只需 HTTP 应答就结束探测」。
            # 拿到响应头就说明服务在监听，**不读正文**——正文慢的服务器
            # 无法再把调用拖过绝对截止（urllib 的 read() 不接受超时参数，
            # 设了也用不上，所以干脆不读）。
            if _remaining(deadline) <= 0:
                return False, "期限已过（响应在期限之后到达）"
            return True, ""
        finally:
            try:
                response.close()
            except Exception:                  # noqa: BLE001
                pass
    except urllib.error.HTTPError:
        return (_remaining(deadline) > 0), "期限已过"
    except urllib.error.URLError as error:
        return False, str(getattr(error, "reason", error))
    except OSError as error:
        return False, str(error)
    except Exception as error:                 # noqa: BLE001
        return False, str(error)


def _endpoint_answers(url: str, deadline: float) -> tuple[bool, str]:
    """确认该回环地址**真的在应答**（只看打印出来的 URL 不算就绪）。

    返回 `(是否应答, 诊断)`。用 HTTP GET 取任意状态码：只要能连上并收到响应，
    就说明服务确实在监听。

    注意两点：
    1. 回环请求必须**绕过环境代理**（C378 记录过"本地 GET 经环境代理报 502"）；
    2. 每次 GET 与重试等待都只用**单调时钟的剩余预算**（C391），
       期限之后到达的响应一律不算就绪。
    """
    import time
    import urllib.request

    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}))     # 空表 = 不走任何代理
    reason = ""
    while True:
        budget = _remaining(deadline)
        if budget <= 0:
            return False, reason or "期限已过"
        ok, detail = _read_response_within(opener, url, deadline)
        if ok:
            return True, ""
        reason = detail or reason
        # 重试等待也只能用剩余预算
        time.sleep(min(0.05, _remaining(deadline)))


def close_process_streams(process: Any) -> None:
    """C477：关掉子进程的 `stdout`/`stdin` 管道。

    本模块用 `stdout=PIPE`（读服务打印的回环地址）与 `stdin=PIPE`（沙盒模式送包），
    这两条流必须显式关闭，否则停服务后会留下 `ResourceWarning: unclosed file`。
    `ServiceStart.stop` 与 `_stop_and_wait` 共用这一个入口。
    """
    if process is None:
        return
    for name in ("stdout", "stdin", "stderr"):
        stream = getattr(process, name, None)
        if stream is None:
            continue
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def send_sandbox_package(url: str, game_package: Mapping[str, Any],
                         timeout: float = 8.0) -> tuple[bool, str | None]:
    """C477：把（新的）作者包 POST 给已在运行的本机服务。

    重置时服务与端口不变，所以**换包只能走 HTTP**。返回 `(是否成功, 诊断)`；
    页面据此重新 open 一局，拿到属于该 worker 的新 sessionId。
    """
    import urllib.error
    import urllib.request

    target = url.rstrip("/") + "/api/sandbox-package"
    body = json.dumps(dict(game_package), ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        target, data=body,
        headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8") or "{}")
    except (urllib.error.URLError, OSError, ValueError) as error:
        return False, f"向服务送包失败：{error}"
    if not isinstance(payload, Mapping) or not payload.get("ok"):
        return False, f"服务拒绝了这份包：{dict(payload) if isinstance(payload, Mapping) else payload}"
    return True, None


def _stop_and_wait(process: Any, timeout: float = 5.0) -> None:
    """停掉**本次**起的子进程并等它真的走掉（不留孤儿），然后关流。"""
    try:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    pass
    except Exception:                          # noqa: BLE001
        pass
    close_process_streams(process)


def start_local_sample(service_config: Mapping[str, Any],
                       timeout: float = DEFAULT_TIMEOUT) -> ServiceStart:
    """按配置启动本地服务；返回 URL 与进程身份，或启动诊断。

    配置键：`port`（必填，整数）、`node`（默认 `node`）、
    `app_root`（默认自动查找）、`python`（记录用，不影响 node 命令）。

    就绪判定（C378 `QA-M009A-BRIDGE-READY01`）：
    1. 输出读取受**截止时间**约束（后台线程 + 队列，不阻塞主循环）；
    2. 只接受本次请求的**回环地址**（`http://127.0.0.1:<port>/`）；
    3. 必须**实际应答**才算起来（只看打印的 URL 不够）；
    4. 超时**停掉并等待**本次子进程，诊断保留最近的输出。
    """
    import queue as queue_module
    import threading
    import time

    # C393：进入启动函数**立刻**算一个单调时钟 deadline，
    # 端口预检、等子进程输出、HTTP 探测全都共用它的剩余预算。
    deadline = time.monotonic() + max(0.0, float(timeout))
    app_root = service_config.get("app_root")
    root = Path(app_root) if app_root else find_app_root()
    if root is None:
        return ServiceStart(False, diagnostics=[
            "找不到应用目录：没有任何上级目录含 tools/serve_editor.mjs"])
    port = service_config.get("port")
    node = str(service_config.get("node") or "node")
    # C477：沙盒模式下把**同一份作者包**经标准输入交给服务进程。
    # 服务再把它提供给本机实验入口；页面用它自己 open 一局，
    # 这样页面命令打到的 worker 认识那个 sessionId。
    sandbox_package = service_config.get("sandbox_package")
    sandbox_stdin = isinstance(sandbox_package, Mapping)
    try:
        command = build_command(root, port, node, sandbox_stdin=sandbox_stdin)
    except ValueError as error:
        return ServiceStart(False, diagnostics=[str(error)])
    # C391：请求端口上已经有别的本地服务时**明确拒绝**。
    # 不启动新进程、不发请求、更不停那个监听者——它不属于本次启动。
    if _port_in_use(port, deadline):
        return ServiceStart(False, diagnostics=[
            f"端口 {port} 上已经有本地服务在监听；"
            f"本次不启动也不停止它，请换一个端口"])
    try:
        process = subprocess.Popen(
            command, cwd=str(root), stdout=subprocess.PIPE,
            stdin=subprocess.PIPE if sandbox_stdin else subprocess.DEVNULL,
            stderr=subprocess.STDOUT, text=True)
    except OSError as error:
        return ServiceStart(False, diagnostics=[f"无法启动 node：{error}"])
    if sandbox_stdin:
        try:
            process.stdin.write(json.dumps(dict(sandbox_package),
                                           ensure_ascii=False))
            process.stdin.flush()
            # 写完就关：服务读完整份包后继续，不需要保持这条管道。
            process.stdin.close()
            process.stdin = None
        except (OSError, ValueError) as error:
            _stop_and_wait(process)
            return ServiceStart(False, diagnostics=[
                f"把游戏包送给服务失败：{error}"])

    expected = loopback_url(port)
    sink: "queue_module.Queue[str | None]" = queue_module.Queue()
    reader = threading.Thread(target=_stream_lines, args=(process, sink),
                              daemon=True)
    reader.start()
    announced: str | None = None
    tail: list[str] = []
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                line = sink.get(timeout=min(0.05, remaining))
            except queue_module.Empty:
                if process.poll() is not None and sink.empty():
                    break
                continue
            if line is None:
                break
            text = line.strip()
            if text:
                tail = (tail + [text])[-6:]
            found = URL_PATTERN.search(line)
            if found and announced is None:
                announced = found.group(0)
                # 只认本次请求的回环地址；打印别的地址说明它跑偏了，直接失败
                if not announced.startswith(expected):
                    tail = (tail + [f"服务打印了非预期地址：{announced}"])[-6:]
                    break
                ok, reason = _endpoint_answers(expected, deadline)
                if ok:
                    return ServiceStart(True, url=expected, pid=process.pid,
                                        process=process)
                tail = (tail + [f"地址 {expected} 未应答：{reason}"])[-6:]
                announced = None
        # 没起来
        if process.poll() is not None:
            _stop_and_wait(process)
            return ServiceStart(False, diagnostics=[
                f"服务进程已退出（退出码 {process.returncode}）",
                *(tail or ["（子进程没有输出）"])])
        _stop_and_wait(process)
        return ServiceStart(False, diagnostics=[
            f"在 {timeout:g} 秒内没有可访问的回环服务；已停止本次进程",
            *(tail or ["（子进程没有输出）"])])
    except Exception as error:            # noqa: BLE001 - 起服务不该抛出到上层
        _stop_and_wait(process)
        return ServiceStart(False, diagnostics=[f"启动过程出错：{error}"])


# ── M035 N7 网页沙盒实验入口 ─────────────────────────────────────────────
# 细则：open_sandbox(game_package, service_config) → 实验会话与 URL 或启动错误；
# 包来源校验复用 M033 的 debug_adapter.compile_and_start（只有编译通过的包才开局）；
# 回环服务启动、进程归属与失败诊断复用 start_local_sample。
# 实验会话与作者窗口的真实对局各自独立：这里用单独的 RegionEventSessionManager。
# 重置（reset_sandbox）只换实验会话，服务进程与 URL 保持不变。

DEFAULT_METHOD_CATALOG = (
    Path(__file__).resolve().parents[2] / "packages" / "contracts" / "schema"
    / "rules-v1" / "0.2.9" / "method-catalog.json")


class SandboxResult:
    """沙盒入口结果：成功给 URL、实验会话号与服务进程；失败给阶段与诊断。

    - `stage`：`package`/`compile`/`open`/`service`/`reset`/`ok`；
    - `manager`/`session_id`：本结果持有的实验会话（仅本结果关闭它）；
    - `service`：本结果持有的 `ServiceStart`（仅本结果停掉它）。
    """

    def __init__(self, ok: bool, *, stage: str = "", url: str | None = None,
                 service: ServiceStart | None = None, manager: Any = None,
                 session_id: str | None = None, identity: dict | None = None,
                 generation: str | None = None, compiled: Any = None,
                 diagnostics: list | None = None) -> None:
        self.ok = ok
        self.stage = stage
        self.url = url
        self.service = service
        self.manager = manager
        self.session_id = session_id
        self.identity = identity
        self.generation = generation
        self.compiled = compiled
        self.diagnostics = list(diagnostics or [])

    def close_session(self) -> bool:
        """关闭本结果的实验会话；返回是否成功关闭（无会话视为成功）。"""
        if self.manager is None or not self.session_id:
            self.session_id = None
            return True
        import uuid
        reply = self.manager.command(self.session_id, f"sandbox-close-{uuid.uuid4().hex}",
                                     "close", {})
        closed = isinstance(reply, Mapping) and bool(reply.get("ok"))
        if closed:
            self.session_id = None
        return closed

    def stop(self) -> None:
        """关会话并停掉本结果持有的服务（只停自己起的）。"""
        try:
            self.close_session()
        finally:
            if self.service is not None:
                self.service.stop()
                self.service = None

    def __repr__(self) -> str:                 # pragma: no cover - 调试用
        return (f"SandboxResult(ok={self.ok}, stage={self.stage!r}, "
                f"url={self.url}, session={self.session_id})")


def _load_default_catalog() -> dict:
    import json
    return json.loads(DEFAULT_METHOD_CATALOG.read_bytes())


def _open_session(game_package: Mapping[str, Any], generation: str | None,
                  setup: Mapping[str, Any] | None, manager: Any,
                  method_catalog: Mapping[str, Any] | None,
                  capability_profile: Mapping[str, Any] | None) -> tuple[Any, Any]:
    """经 M033 的 `compile_and_start` 开实验会话；返回 `(DebugResult, manager)`。"""
    from . import debug_adapter as da
    if manager is None:
        from region_event_session import RegionEventSessionManager
        manager = RegionEventSessionManager()
    result = da.compile_and_start(
        game_package, generation, setup, manager=manager,
        method_catalog=(method_catalog if method_catalog is not None
                        else _load_default_catalog()),
        capability_profile=capability_profile)
    return result, manager


def open_sandbox(game_package: Mapping[str, Any],
                 service_config: Mapping[str, Any],
                 *, generation: str | None = None,
                 setup: Mapping[str, Any] | None = None,
                 manager: Any = None,
                 method_catalog: Mapping[str, Any] | None = None,
                 capability_profile: Mapping[str, Any] | None = None,
                 timeout: float = DEFAULT_TIMEOUT) -> SandboxResult:
    """从作者游戏包建实验会话并起回环服务，返回 URL 与会话，或阶段诊断。

    顺序：先编译开局（不过则不起服务，诊断保留来源路径）→ 再起回环服务
    （失败则关掉刚开的实验会话，不留孤儿）。
    """
    if not isinstance(game_package, Mapping):
        return SandboxResult(False, stage="package", generation=generation,
                             diagnostics=["游戏包必须是 JSON 对象"])
    result, manager = _open_session(game_package, generation, setup, manager,
                                    method_catalog, capability_profile)
    if not result.ok:
        return SandboxResult(False, stage=result.stage or "compile",
                             generation=generation, identity=result.identity,
                             compiled=result.compiled,
                             diagnostics=result.diagnostics or ["编译或开局失败"])
    session_id = (result.session or {}).get("sessionId")
    if not session_id:
        return SandboxResult(False, stage="open", generation=generation,
                             diagnostics=["开局回包里没有 sessionId"])
    holder = SandboxResult(False, stage="open", manager=manager,
                           session_id=session_id)
    # C477：同一份包既用来在 Qt 侧做**本地预检**（上面的 open），也经标准输入
    # 交给服务进程，供**页面实验局**自己 open。两者是两局，编号不同。
    # 送给页面的是 `_package_payload` 规范化后的**作者包载荷**——`open` 要的
    # 正是这个形状（带 schemaVersion/semanticVersion/packageId/revision），
    # 不是外面进来的原始 `{"document": ...}`。
    service_settings = dict(service_config or {})
    from . import debug_adapter as _da

    page_payload = _da._package_payload(game_package)
    service_settings["sandbox_package"] = (
        dict(page_payload) if page_payload is not None
        else dict(game_package))
    start = start_local_sample(service_settings, timeout=timeout)
    if not start.ok:
        holder.close_session()
        return SandboxResult(False, stage="service", generation=generation,
                             diagnostics=start.diagnostics)
    return SandboxResult(True, stage="ok", url=start.url, service=start,
                         manager=manager, session_id=session_id,
                         identity=result.identity, generation=generation,
                         compiled=result.compiled)


def reset_sandbox(previous: SandboxResult,
                  game_package: Mapping[str, Any],
                  *, generation: str | None = None,
                  setup: Mapping[str, Any] | None = None,
                  method_catalog: Mapping[str, Any] | None = None,
                  capability_profile: Mapping[str, Any] | None = None
                  ) -> SandboxResult:
    """重置：只换实验会话，服务进程与 URL 不变。

    新会话开成功后才关旧会话；失败时旧结果原样保留可用（调用方继续持有它）。
    """
    if not previous.ok or previous.manager is None:
        return SandboxResult(False, stage="reset",
                             diagnostics=["没有可重置的沙盒"])
    result, _manager = _open_session(game_package, generation, setup,
                                     previous.manager, method_catalog,
                                     capability_profile)
    if not result.ok:
        return SandboxResult(False, stage="reset", generation=generation,
                             identity=result.identity,
                             diagnostics=result.diagnostics
                             or ["重置失败，旧实验会话保持不变"])
    fresh_id = (result.session or {}).get("sessionId")
    if not fresh_id:
        return SandboxResult(False, stage="reset",
                             diagnostics=["重置回包里没有 sessionId，旧会话保持不变"])
    result_url = previous.url

    # C482：**先把新包送到服务，确认成功后才动旧局**。
    # 旧实现在送包之前就 `previous.close_session()`，一旦送包失败就会
    # 「Qt 报成功、页面其实还是旧包、旧局却已被关掉」。现在顺序是：
    #   开候选局 → 送包 → 成功：关旧局并转移服务；失败：只关候选局，旧局保留。
    candidate = SandboxResult(
        False, stage="reset", manager=previous.manager,
        session_id=fresh_id, generation=generation,
        identity=result.identity, compiled=result.compiled)
    if result_url:
        # 与 open_sandbox 一致：送给页面的是**规范化后的作者包载荷**。
        from . import debug_adapter as _da

        page_payload = _da._package_payload(game_package)
        sent, problem = send_sandbox_package(
            result_url,
            dict(page_payload) if page_payload is not None
            else dict(game_package))
        if not sent:
            # 只收掉候选局；旧局、旧服务、旧缓存都保持可用。
            candidate.close_session()
            return SandboxResult(
                False, stage="reset", generation=generation,
                identity=result.identity, compiled=result.compiled,
                diagnostics=[problem or "把新包送给服务失败"])

    # 送包成功：现在才关旧局、把服务所有权转给新结果。
    previous.close_session()
    service = previous.service
    previous.service = None            # 服务所有权转给新结果，旧结果不再停它
    return SandboxResult(True, stage="ok", url=result_url, service=service,
                         manager=previous.manager, session_id=fresh_id,
                         identity=result.identity, generation=generation,
                         compiled=result.compiled)
