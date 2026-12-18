/**
 * R173 后置 72 第 1 步：显式事件实验的本地桥（长驻 Python worker 的 Node 侧）。
 *
 * PLAN 72① 的要求：
 * - `createRegionEventBridge({python, root}) -> {request, close}`；
 * - **懒启动一个 71 Python worker**（`-X utf8 -B`、`cwd=ROOT`、
 *   `PYTHONPATH` 含 `python` 与 `tools`、`windowsHide=true`）；
 * - JSONL **按 `requestId` 关联**响应；
 * - **并发 HTTP 在桥内串行发送**；
 * - **错误/退出使所有待答明确失败**；
 * - **禁止自动重发改变状态的命令**；
 * - **启动失败不假造会话**；**退出后旧 `session` 失效**；
 *   下一次**显式 `open`** 才可新启 worker，**旧 `step` 不得被当成新局执行**。
 *
 * 这是本地工具桥：只连 127.0.0.1 的编辑器服务与本地 Python worker，
 * **不向浏览器暴露 Python 路径**（由 `serve_editor` 决定），也不做外网监听。
 */
import { spawn } from "node:child_process";
import { delimiter, join } from "node:path";
import { createInterface } from "node:readline";

/**
 * 建一个桥。
 *
 * @param {object} options
 * @param {string} [options.python] Python 解释器（默认环境变量或 `python`）
 * @param {string} options.root 仓库根目录（worker 的 cwd 与模块搜索根）
 */
export function createRegionEventBridge({ python, root }) {
  const interpreter = python || process.env.CARDGAME_PYTHON || "python";
  /** 正在跑的 worker；`null` 表示没起或已退出。 */
  let child = null;
  /** requestId → {resolve, reject} */
  const pending = new Map();
  /** 单调递增的请求号：**只用于桥内部关联**，与页面的 commandId 分开。 */
  let sequence = 0;
  /** 串行化：每个请求排队，保证**不会并发写同一个 stdin**。 */
  let tail = Promise.resolve();
  /** worker 退出过一次就置位：旧 session 一律失效，必须重新 open。 */
  let exited = false;
  /** 桥被关闭后，排队中的请求也必须拒绝（不能悄悄执行）。 */
  let closed = false;

  function failAllPendings(error) {
    const failure = error instanceof Error ? error : new Error(String(error));
    for (const { reject } of pending.values()) reject(failure);
    pending.clear();
  }

  function stopWorker(signal) {
    if (!child) return;
    const victim = child;
    child = null;
    exited = true;
    try {
      victim.kill(signal ?? "SIGTERM");
    } catch {
      /* 已经退出 */
    }
  }

  function startWorker() {
    if (child) return child;
    // **每次新起都清掉"已退出"标记**，但只有在**显式 open**时才会走到这里。
    exited = false;
    const proc = spawn(interpreter, ["-X", "utf8", "-B",
                                     join(root, "tools", "region_event_worker.py")], {
      cwd: root,
      env: {
        ...process.env,
        // **tools 与 python 都在搜索路径上**：worker 在 tools/ 下，
        // 而 `rules_v1` 在 python/ 下 —— 两边都要能 import。
        PYTHONPATH: ["python", "tools"].join(delimiter),
        PYTHONIOENCODING: "utf-8",
      },
      windowsHide: true,
      stdio: ["pipe", "pipe", "pipe"],
    });
    child = proc;

    const lines = createInterface({ input: proc.stdout });
    lines.on("line", (line) => {
      const text = line.trim();
      if (!text) return;
      let message;
      try {
        message = JSON.parse(text);
      } catch {
        // 协议行坏了：**所有待答明确失败**，不猜是哪一条
        failAllPendings(new Error("worker wrote a non-JSON line"));
        return;
      }
      const id = message.requestId;
      const waiter = pending.get(id);
      if (!waiter) return;              // 迟到的应答：丢弃，不冒充当前请求
      pending.delete(id);
      waiter.resolve(message);
    });

    // worker 的日志走 stderr，只做转发，不参与协议
    const errs = createInterface({ input: proc.stderr });
    errs.on("line", (line) => {
      if (line.trim()) console.error(`[region-event-worker] ${line}`);
    });

    proc.on("error", (error) => {
      // **先核这是不是当前 proc**：迟到的旧进程不能拒绝新 pending（PLAN 局部维护②）
      if (child !== proc) return;
      // **启动失败不假造会话**
      failAllPendings(error);
      child = null;
      exited = true;
    });
    proc.on("exit", () => {
      // 同上：**旧 proc 的迟到退出既不清新 child，也不失败新 pending**
      if (child !== proc) return;
      failAllPendings(new Error("worker exited; the session is gone"));
      child = null;
      exited = true;
    });
    return proc;
  }

  /**
   * 发一条协议消息并等它的应答。
   *
   * `operation` 只用于判断"是否需要先起 worker"：
   * **只有 `open` 与 `previewCondition` 允许启动新 worker** ——
   * 旧 `step` 绝不能在进程重启后被当成新局执行。
   * **启动 worker 只是给一个进程**：真正建立新会话的只有 `open`；
   * `previewCondition` 是**只读预览**（无 sessionId、不建会话）；
   * `previewSessionCondition`（R190-81）**不在白名单**：它必须复用**已有会话**，
     所以 worker 没起时直接拒绝，**不冷启动、不重试旧 session**。
   */
  function send(message) {
    const operation = message.operation;
    const run = async () => {
      // **到了真正执行的时候才判**：排队期间 worker 可能已经退出。
      // **只有 `open` 与 `previewCondition` 可以新启 worker** ——
      // 旧 `step` 绝不能在新进程当新局执行；**不重试状态命令**。
      const mayStart = operation === "open" || operation === "previewCondition";
      if (!child && !mayStart) {
        throw new Error(exited
          ? "worker is not running; open a new session"
          : "worker is not running; open a session first");
      }
      if (closed) {
        // **close 之后排队中的操作一律拒绝**，不偷偷执行
        throw new Error("bridge is closed");
      }
      const proc = startWorker();
      const id = `bridge-${++sequence}`;
      const wire = { ...message, requestId: id };
      // 71 的 worker 在**所有已解析请求**的返回路径上把 `requestId` 覆写成
      // **本次传输 id**（R175-CORRELATION01）；`commandId` 只用于会话内幂等。
      // 所以这里按**传输 id** 关联，两个身份各司其职。
      const answer = new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
      });
      proc.stdin.write(`${JSON.stringify(wire)}\n`);
      return answer;
    };
    // **串行**：前一条完成才发下一条（并发 HTTP 在桥内排队）
    tail = tail.then(run, run);
    return tail;
  }

  return {
    /**
     * 转发一条实验请求。
     * @param {object} message 形如 `{operation, payload|sessionId, commandId, args}`
     */
    async request(message) {
      if (!message || typeof message !== "object") {
        throw new Error("bridge request needs an object");
      }
      return send(message);
    },
    /** 停掉 worker（服务关闭时调用）。 */
    close() {
      closed = true;
      failAllPendings(new Error("bridge closed"));
      stopWorker();
    },
  };
}
