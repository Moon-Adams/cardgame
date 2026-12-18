/** Standalone local player. No editor routes, debug bridge, or uploaded files on disk. */
import { spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import { resolve, join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const publicDir = join(root, "packages/player/public");
const pages = new Map([
  ["/", ["index.html", "text/html"]],
  ["/index.html", ["index.html", "text/html"]],
  ["/player.mjs", ["player.mjs", "text/javascript"]],
  ["/player.css", ["player.css", "text/css"]],
]);

async function openAuthority(python, database) {
  const child = spawn(python, ["-X", "utf8", "-B", join(root, "tools/player_worker.py"), database], {
    cwd: root, env: { ...process.env, PYTHONPATH: join(root, "python") },
    stdio: ["pipe", "pipe", "inherit"], windowsHide: true,
  });
  const lines = createInterface({ input: child.stdout, crlfDelay: Infinity });
  const replies = lines[Symbol.asyncIterator]();
  const close = () => { child.stdin.end(); lines.close(); };
  child.on("error", close);
  child.stdin.on("error", close);
  const ready = await replies.next();
  if (ready.done || !JSON.parse(ready.value).ready) {
    close();
    throw new Error("无法启动对局服务，请检查 Python 环境和存档路径。");
  }
  // Exactly one outstanding line. A failed exchange is never silently retried.
  let tail = Promise.resolve();
  function request(body) {
    const result = tail.then(async () => {
      if (!child.stdin.writable) throw new Error("对局服务已结束");
      child.stdin.write(body + "\n");
      const reply = await replies.next();
      if (reply.done) throw new Error("对局服务未响应");
      return JSON.parse(reply.value);
    });
    tail = result.catch(close);
    return result;
  }
  return { request, close };
}

function send(response, status, data, type = "text/plain") {
  response.writeHead(status, {
    "Content-Type": type + "; charset=utf-8", "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
  });
  response.end(data);
}

export async function routePlayerRequest(request, response, authority) {
  const host = "127.0.0.1:" + request.socket.localPort;
  if (request.headers.host !== host || (request.headers.origin && request.headers.origin !== "http://" + host)) {
    return send(response, 403, "请通过本机玩家入口打开。");
  }
  const pathname = request.url.split("?")[0];
  if (request.method === "GET" && pages.has(pathname)) {
    const [name, mime] = pages.get(pathname);
    return send(response, 200, await readFile(join(publicDir, name)), mime);
  }
  if (request.method !== "POST" || pathname !== "/api/player") {
    return send(response, 404, "没有这个玩家入口。");
  }
  if (request.headers["content-type"]?.split(";")[0].trim().toLowerCase() !== "application/json") {
    return send(response, 415, "请选择可玩包。");
  }
  const chunks = [];
  let size = 0;
  for await (const part of request) {
    size += part.length;
    if (size > 64 * 1024 * 1024) return send(response, 413, "请求超过 64 MiB，请缩小素材后重新导出。");
    chunks.push(part);
  }
  let body;
  try {
    // Parse before writing to the worker so a multiline message is always one request.
    body = JSON.stringify(JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(chunks))));
  } catch {
    return send(response, 400, "请发送有效的 JSON。");
  }
  const result = await authority.request(body);
  if (result === null) return send(response, 400, "玩家消息格式或版本不正确。");
  if (result.unavailable) return send(response, 503, "对局处理失败。");
  send(response, 200, JSON.stringify(result), "application/json");
}

export async function startPlayer({
  port = 8731,
  python = process.env.CARDGAME_PYTHON || join(root, ".venv/Scripts/python.exe"),
  database = join(root, ".local/player/matches.sqlite"),
} = {}) {
  const authority = await openAuthority(python, database);
  const server = createServer((request, response) => {
    routePlayerRequest(request, response, authority).catch(() => {
      if (!response.headersSent) send(response, 503, "无法连接对局服务。");
      else response.destroy();
    });
  });
  server.on("close", authority.close);
  await new Promise((ok, fail) => {
    server.once("error", error => { authority.close(); fail(error); });
    server.listen(port, "127.0.0.1", ok);
  });
  return server;
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const args = process.argv.slice(2);
  const options = {};
  if (args[0]?.startsWith("-")) {
    while (args.length) {
      const name = args.shift().toLowerCase();
      const value = args.shift();
      if (!value || !["-port", "-database"].includes(name)) throw new Error("用法：-Port 8731 -Database 存档路径");
      if (name === "-port") options.port = Number(value);
      else options.database = resolve(value);
    }
  } else if (args.length) {
    Object.assign(options, {port: Number(args[0]), database: args[1], python: args[2]});
  }
  const server = await startPlayer(options);
  console.log("Cardgame 玩家入口  http://127.0.0.1:" + server.address().port + "/");
  for (const signal of ["SIGINT", "SIGTERM"]) process.once(signal, () => server.close());
}
