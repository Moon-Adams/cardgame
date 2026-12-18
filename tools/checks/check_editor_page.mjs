/**
 * 页面可达性自检：按浏览器的加载顺序抓取全部模块，检查是否可解析。
 *
 * 这是**服务器与模块图**的证据，不是浏览器点击证据——
 * 它证明"页面能被加载"，不证明"点按钮的行为符合预期"。
 * 后者由 pageState.test.ts（状态层）与人工点击步骤分别取证。
 */

import { spawn } from "node:child_process";

const PORT = 5190;
const BASE = `http://127.0.0.1:${PORT}`;

const server = spawn(process.execPath, ["--experimental-strip-types", "tools/serve_editor.mjs", String(PORT)], {
  stdio: ["ignore", "pipe", "inherit"],
});

/** 从 ESM 源码里取出相对导入路径。 */
function importsOf(source) {
  const found = [];
  const pattern = /from\s+["']([^"']+)["']/g;
  let match;
  while ((match = pattern.exec(source)) !== null) {
    found.push(match[1]);
  }
  return found;
}

/** 把相对说明符解析为站点绝对路径。 */
function toUrl(specifier, fromUrl) {
  if (specifier.startsWith("/")) return specifier;
  const base = fromUrl.slice(0, fromUrl.lastIndexOf("/") + 1);
  const parts = (base + specifier).split("/");
  const stack = [];
  for (const part of parts) {
    if (part === "" || part === ".") continue;
    if (part === "..") stack.pop();
    else stack.push(part);
  }
  return "/" + stack.join("/");
}

async function get(path) {
  const response = await fetch(BASE + path);
  return { status: response.status, type: response.headers.get("content-type") ?? "",
           body: await response.text() };
}

try {
  // 等待本次子进程确认监听，避免命中同端口上已有的服务。
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("editor startup timeout")), 15000);
    function finish(error) {
      clearTimeout(timer);
      if (error) reject(error);
      else resolve();
    }
    server.once("error", finish);
    server.once("exit", code => finish(new Error(`editor exited: ${code}`)));
    let output = "";
    server.stdout.on("data", chunk => {
      output += chunk;
      if (output.includes(`editor page: ${BASE}/`)) finish();
    });
  });

  const page = await get("/");
  if (page.status !== 200) throw new Error(`page ${page.status}`);
  if (!page.body.includes("pageState.ts")) throw new Error("page does not load pageState");

  const queue = ["/packages/editor/src/rules-v1/pageState.ts"];
  const seen = new Set();
  const failures = [];

  while (queue.length > 0) {
    const path = queue.shift();
    if (seen.has(path)) continue;
    seen.add(path);

    const result = await get(path);
    if (result.status !== 200) {
      failures.push(`${path} -> ${result.status}`);
      continue;
    }
    if (path.endsWith(".ts") && !result.type.includes("javascript")) {
      failures.push(`${path} -> wrong content-type ${result.type}`);
      continue;
    }
    // 裸模块名在浏览器里无法解析
    if (/from\s+["']@[a-z]/.test(result.body)) {
      failures.push(`${path} -> bare specifier left in output`);
    }
    for (const specifier of importsOf(result.body)) {
      if (specifier.startsWith("@")) {
        failures.push(`${path} -> imports bare ${specifier}`);
        continue;
      }
      const next = toUrl(specifier, path);
      if (!seen.has(next)) queue.push(next);
    }
  }

  console.log(`modules loaded: ${seen.size}`);
  if (failures.length > 0) {
    console.log("FAILURES:");
    for (const item of failures) console.log("  " + item);
    process.exitCode = 1;
  } else {
    console.log("all modules reachable, no bare specifiers");
  }
} catch (error) {
  console.log("page check failed: " + error.message);
  process.exitCode = 1;
} finally {
  server.kill();
}
