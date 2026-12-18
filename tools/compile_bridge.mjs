/**
 * 编译桥：把页面配置交给**真实 Python 产品代码**编译。
 *
 * 页面不能在 JS 里复刻 `compile_package`——复刻就会与产品分叉。
 * 这里起子进程调用 `tools/compile_run_driver.py`，回传真实编译产物与诊断。
 */

import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const DRIVER = "tools/compile_run_driver.py";

/**
 * 编译一个作者包。
 *
 * @param {object} authorPackage 作者包 JSON
 * @param {{python?: string, methodCatalog?: object, capabilityProfile?: object,
 *   values?: object, turnValues?: Array<object>, inputSequence?: Array<object>,
 *   setup?: object, invoke?: string[], state?: string, maxSteps?: number,
 *   flowId?: string}} options
 * @returns {Promise<{ok: boolean, compile?: object, error?: string, stage?: string}>}
 */
export function compileAuthorPackage(authorPackage, options = {}) {
  const python = options.python ?? process.env.CARDGAME_PYTHON
    ?? ".venv/Scripts/python.exe";

  return new Promise((resolve) => {
    // R38-03c：Python 在 Windows 默认按系统代码页写管道，JS 却按 UTF-8 解码，
    // 于是公开错误文字出现替代字符。强制子进程用 UTF-8 输出。
    const child = spawn(python, ["-B", DRIVER], {
      cwd: ROOT,
      env: { ...process.env, PYTHONPATH: "python;tests/rules_v1",
             PYTHONIOENCODING: "utf-8" },
    });

    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk.toString("utf-8"); });
    child.stderr.on("data", (chunk) => { stderr += chunk.toString("utf-8"); });

    child.on("error", (error) => {
      resolve({ ok: false, stage: "spawn", error: String(error) });
    });

    child.on("close", (code) => {
      if (code !== 0) {
        resolve({
          ok: false,
          stage: "python",
          error: stderr.trim() || `python exited with code ${code}`,
        });
        return;
      }
      try {
        resolve(JSON.parse(stdout));
      } catch (error) {
        resolve({
          ok: false,
          stage: "decode",
          error: `driver output is not JSON: ${error.message}`,
        });
      }
    });

    child.stdin.end(JSON.stringify({
      package: authorPackage,
      methodCatalog: options.methodCatalog ?? {},
      capabilityProfile: options.capabilityProfile ?? {},
      values: options.values ?? {},
      turnValues: options.turnValues,
    // TASK-14 S3：输入收集序列（单请求演示）。与 turnValues/invoke 三者互斥，
    // 由驱动判断并拒绝，桥只负责转发、不改语义。
    inputSequence: options.inputSequence,
      maxSteps: options.maxSteps,
      flowId: options.flowId,
      // R39-04：方法调用试玩的两个字段。漏传时 driver 收不到，
      // 会退回事件循环跑出 `settled`——端到端测试才发现"调用没执行"。
      setup: options.setup,
      invoke: options.invoke,
      state: options.state,
    }));
  });
}
