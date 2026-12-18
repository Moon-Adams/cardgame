/** Qt 本机试玩和玩家服务。旧服务名与启动握手供桥接器兼容。 */
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { compileAuthorPackage } from "./compile_bridge.mjs";
import { createRegionEventBridge } from "./region_event_bridge.mjs";
import {
  buildValidator,
  SUPPORTED_SCHEMA_VERSIONS,
  schemaDirFor,
} from "../packages/project-model/src/rules-v1/validate.ts";
/**
 * 事件订阅（`event.trigger`）能承载的版本 —— 读 B 的**共享声明**。
 *
 * 唯一来源是 `packages/contracts/schema/rules-v1/event-trigger-versions.json`；
 * Python 编译器直接读它，TS 侧是镜像 + 漂移测试。声明缺失或损坏时
 * **具名失败**（不退回硬编码，避免又出现两份不一致的清单）。
 */
let __triggerVersionsCache = null;
function eventTriggerVersions() {
  if (__triggerVersionsCache !== null) return __triggerVersionsCache;
  const file = join(import.meta.dirname, "..", "packages", "contracts", "schema",
                    "rules-v1", "event-trigger-versions.json");
  const data = JSON.parse(readFileSync(file, "utf-8"));
  const versions = data?.eventTrigger;
  if (!Array.isArray(versions) || versions.length === 0) {
    throw new Error(`${file} 里 eventTrigger 不是非空数组；共享能力声明损坏`);
  }
  __triggerVersionsCache = versions.map((one) => String(one));
  return __triggerVersionsCache;
}


const ROOT = fileURLToPath(new URL("..", import.meta.url));
const PORT = Number(process.argv[2] ?? 5180);

/**
 * C477 沙盒模式：`--sandbox-package-stdin` 时从**标准输入**读一份作者游戏包，
 * 只提供给本机实验入口（`GET /api/sandbox-package`），之后可用
 * `POST /api/sandbox-package` 换包（重置）。
 *
 * 不写进公共静态目录、不暴露 Python 路径；未带该标志时这两个端点一律 404，
 * 行为与原来完全一致。
 */
const SANDBOX_FLAG = "--sandbox-package-stdin";
const sandboxMode = process.argv.includes(SANDBOX_FLAG);
/** @type {string | null} 已解析的包 JSON 文本（原样转给页面） */
let sandboxPackageText = null;

async function readStdinPackage() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  const text = Buffer.concat(chunks).toString("utf8").trim();
  if (text === "") return null;
  JSON.parse(text); // 坏包直接抛，服务起不来比悄悄给空包更好
  return text;
}

if (sandboxMode) {
  try {
    sandboxPackageText = await readStdinPackage();
  } catch (error) {
    console.error(`沙盒包无法解析：${error.message}`);
    process.exit(2);
  }
  if (sandboxPackageText === null) {
    console.error("沙盒模式没有收到游戏包");
    process.exit(2);
  }
}

// 只发布三个自包含页面。旧地址和本地直开均提示桌面入口。
function resolve(urlPath) {
  const route = urlPath.split("?")[0];
  const pages = {
    "/": sandboxMode ? "sandbox.html" : "index.html",
    "/index.html": "index.html",
    "/packages/editor/public/index.html": "index.html",
    "/local-player.html": "local-player.html",
    "/packages/editor/public/local-player.html": "local-player.html",
  };
  if (sandboxMode) pages["/sandbox.html"] = "sandbox.html";
  return Object.hasOwn(pages, route) ? join(ROOT, "packages/editor/public", pages[route]) : null;
}

/** 服务端校验端点：用真实产品代码校验图，浏览器不复制校验逻辑。 */
async function handleValidate(request, response) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  let graph;
  let schemaVersion;
  try {
    const payload = JSON.parse(Buffer.concat(chunks).toString("utf-8"));
    graph = payload.graph;
    schemaVersion = payload.schemaVersion;
  } catch {
    response.writeHead(400, { "content-type": "application/json" });
    response.end(JSON.stringify({ problems: ["request body is not valid JSON"] }));
    return;
  }
  // 动态导入：expression.ts 依赖 fs，只允许在服务端加载
  // 用相对路径：本仓库未建立 workspace 链接，裸模块名在 Node 里解析不到
  // **PLAN 318 第 2 条**：不再从这里消费 `SUPPORTED_TOOL_VERSIONS`
  //（它保留导出是给别的调用方用的；本端单一来源是加载器的错误信息）。
  const { validateExpressionGraph, loadToolCatalog } =
    await import("../packages/project-model/src/rules-v1/expression.ts");

  // EC-NEXT-07 07-4：按**请求声明的包版本**载入工具目录。
  // 缺省仍是 0.2.0（既有调用方行为不变）；未知版本明确报错，不静默回退。
  const wanted = typeof schemaVersion === "string" && schemaVersion.length > 0
    ? schemaVersion
    : "0.2.0";
  let tools;
  try {
    tools = loadToolCatalog(wanted);
  } catch (error) {
    response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    // **PLAN 318 第 2 条**：只返回**加载器已有的准确错误**。
    //
    // 原来这里又拼了第二行 `supported: ${SUPPORTED_TOOL_VERSIONS.join(", ")}` ——
    // 那是**旧手写名单**（0.2.0…0.2.4），而加载器的错误里已经是**真实目录**的
    // 可用版本（0.2.0…0.2.11）。于是 0.2.999 的响应带着**两张互相矛盾的名单**。
    // 现在单一来源：加载器的 message 已经把"可用哪些"说全了。
    response.end(JSON.stringify({
      problems: [`unsupported schemaVersion ${wanted}: ${error.message}`],
    }));
    return;
  }
  const problems = validateExpressionGraph(graph, { tools });
  response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
  // `catalogVersion`：本次实际用的目录版本，便于自查"导入 0.2.5 后是否指向 0.2.5"。
  response.end(JSON.stringify({ problems, catalogVersion: wanted }));
}

/** 读取请求体并解析 JSON。 */
async function readJson(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  return JSON.parse(Buffer.concat(chunks).toString("utf-8"));
}

/** 编译端点：交给**真实 Python** `compile_package`，不在 JS 里复刻。 */
/** 正式方法目录（进程内缓存一次；与 `/api/method-catalog` 同源）。 */
let methodCatalogCache = null;

async function loadMethodCatalog(version) {
  const wanted = typeof version === "string" ? version : "";
  // 缓存按版本区分：换包换版本时不能命中上一次的目录。
  if (methodCatalogCache && methodCatalogCache.version === wanted) {
    return methodCatalogCache.catalog;
  }
  const { execFile } = await import("node:child_process");
  const python = process.env.CARDGAME_PYTHON || "python";
  // **R272-2**：版本由**已应用的作者包**的 `schemaVersion` 决定，经
  // `loader.schema_dir_for_version` 在**已支持表**里查（不是把参数当路径）。
  // 无版本（无包调用）时用默认钉定目录，原行为不变。
  const wantedVersion = typeof version === "string" ? version : "";
  const code = [
    "import json",
    "from rules_v1.model.loader import load_method_catalog, schema_dir_for_version",
    `wanted = ${JSON.stringify(wantedVersion)}`,
    "print(json.dumps(load_method_catalog(schema_dir_for_version(wanted)),",
    "                 ensure_ascii=False))",
  ].join("\n");
  const output = await new Promise((resolve) => {
    execFile(python, ["-c", code],
             { cwd: ROOT,
               // QA-EC06-06：子进程 stdout 必须显式 UTF-8——
               // 否则 Python 按宿主默认编码（GBK）写出，Node 按 UTF-8 解码，
               // 中文标签与失败说明会变成替换字符。
               // 放在 ...process.env 之后，父进程编码不影响内部 JSON 协议。
               env: { ...process.env, PYTHONPATH: "python",
                      PYTHONIOENCODING: "utf-8" },
               maxBuffer: 8 * 1024 * 1024, encoding: "utf8" },
             (error, stdout) => resolve({ error, stdout }));
  });
  if (output.error) {
    throw new Error(`method catalog unavailable: ${output.error.message}`);
  }
  const catalog = JSON.parse(output.stdout);
  methodCatalogCache = { version: wanted, catalog };
  return catalog;
}

async function handleCompile(request, response) {
  let payload;
  try {
    payload = await readJson(request);
  } catch {
    response.writeHead(400, { "content-type": "application/json" });
    response.end(JSON.stringify({ ok: false, stage: "parse",
                                  error: "request body is not JSON" }));
    return;
  }
  // R38-03：**必须传正式方法目录**。漏传时桥默认 `{}`，作者包里的
  // `Z.ADJUST` 之类会得到 COMPILE-001「方法不在目录」，而同一包用 Python
  // 直接编译却能通过——断点就在这一段 HTTP 接线。
  const methodCatalog = await loadMethodCatalog(
    payload.package ? payload.package.schemaVersion : "");
  const result = await compileAuthorPackage(payload.package ?? {}, {
    python: process.env.CARDGAME_PYTHON,
    methodCatalog,
    values: payload.values ?? {},
    setup: payload.setup,
    invoke: payload.invoke,
    state: payload.state,
    // R32-02：回合输入必须原样转交。漏掉它时页面发来的 turnValues 会被静默丢弃，
    // 退回单次模式并因缺字段暂停——桥级测试通过也发现不了这一段。
    turnValues: payload.turnValues,
    // R60-01：输入收集序列必须原样转交。前两处漏过 turnValues 与 maxSteps，
    // 这一处漏了 inputSequence——表现为「同 JSON 直接桥能到 s2、走 HTTP 却停 s1 且 0 回复」。
    // 三种试玩模式（inputSequence/turnValues/invoke）的互斥由驱动判断，HTTP 层只转发。
    inputSequence: payload.inputSequence,
    // maxSteps 同样要原样转交：上一处漏了 turnValues，这一处漏了 maxSteps，
    // 都是「桥支持、HTTP 层丢字段」的同一类问题（R33-01）。
    maxSteps: payload.maxSteps,
    flowId: payload.flowId,
  });
  response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
  response.end(JSON.stringify(result));
}

/**
 * 显式事件实验的本地桥（R173-72②）。
 *
 * **懒启动**：第一次真正用到才起 Python worker；进程退出时一并清掉。
 * 只连本机，**不向浏览器暴露 Python 路径**（浏览器永远只看到这个 HTTP 端点）。
 */
const REGION_EVENT_PATH = "/api/region-event-debug";
let regionEventBridge = null;

function getRegionEventBridge() {
  if (!regionEventBridge) {
    regionEventBridge = createRegionEventBridge({
      python: process.env.CARDGAME_PYTHON,
      root: ROOT,
    });
  }
  return regionEventBridge;
}

/** 停桥：服务收尾时调用，**清掉 worker**。 */
function closeRegionEventBridge() {
  if (!regionEventBridge) return;
  try {
    regionEventBridge.close();
  } catch {
    /* 已经停了 */
  }
  regionEventBridge = null;
}

/**
 * 这条请求是否来自**本服务自身**。
 *
 * 带 `Origin` 时必须**精确同源**；不带 `Origin`（同源 `fetch` 在部分场景会省略，
 * 以及本机 `curl`）视为本地调用。**不接受**任何跨源来源，也不加 CORS 头。
 */
function originIsOwn(request) {
  const origin = request.headers.origin;
  if (origin === undefined) return true;
  const host = request.headers.host;
  if (typeof host !== "string" || host === "") return false;
  return origin === `http://${host}`;
}

/**
 * `GET|POST /api/sandbox-package`（C477）：沙盒模式下把作者游戏包交给实验页。
 *
 * - `GET` 取当前包（页面首次加载时用）；
 * - `POST` 换包（重置时用：服务与端口不变，只换这份包）。
 *
 * 只在沙盒模式、且请求来自本服务自身时可用；不写公共静态目录。
 */
async function handleSandboxPackage(request, response) {
  const json = (status, body) => {
    response.writeHead(status, {
      "content-type": "application/json; charset=utf-8",
    });
    response.end(JSON.stringify(body));
  };
  if (!sandboxMode) {
    json(404, { ok: false, stage: "sandbox", error: "sandbox mode is off" });
    return;
  }
  if (!originIsOwn(request)) {
    json(403, { ok: false, stage: "origin", error: "cross-origin refused" });
    return;
  }
  if (request.method === "GET") {
    response.writeHead(200, {
      "content-type": "application/json; charset=utf-8",
    });
    response.end(sandboxPackageText ?? "null");
    return;
  }
  if (request.method !== "POST") {
    response.writeHead(405, {
      "content-type": "application/json; charset=utf-8",
      "allow": "GET, POST",
    });
    response.end(JSON.stringify({ ok: false, stage: "method" }));
    return;
  }
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  const text = Buffer.concat(chunks).toString("utf8").trim();
  if (text === "") {
    json(400, { ok: false, stage: "package", error: "empty package" });
    return;
  }
  try {
    JSON.parse(text);
  } catch (error) {
    json(400, { ok: false, stage: "package", error: String(error.message) });
    return;
  }
  sandboxPackageText = text;
  json(200, { ok: true, stage: "sandbox" });
}

/** `POST /api/region-event-debug`：把整条消息**原样转发**给 71 的桥。 */
async function handleRegionEventDebug(request, response) {
  if (request.method !== "POST") {
    // **错误方法 405**（不是把 GET 当空请求转下去）
    response.writeHead(405, {
      "content-type": "application/json; charset=utf-8",
      "allow": "POST",
    });
    response.end(JSON.stringify({ ok: false, stage: "method",
                                  error: "use POST" }));
    return;
  }
  if (!originIsOwn(request)) {
    response.writeHead(403, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({ ok: false, stage: "origin",
                                  error: "cross-origin request rejected" }));
    return;
  }
  let message;
  try {
    message = await readJson(request);
  } catch {
    // **坏 JSON 400**
    response.writeHead(400, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({ ok: false, stage: "parse",
                                  error: "request body is not JSON" }));
    return;
  }
  if (message === null || typeof message !== "object" || Array.isArray(message)) {
    response.writeHead(400, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({ ok: false, stage: "parse",
                                  error: "request body must be an object" }));
    return;
  }
  try {
    // **整条消息原样转发**：不做字段白名单，避免"桥支持、HTTP 层丢字段"。
    const reply = await getRegionEventBridge().request(message);
    // **业务诊断也是 200 带 ok:false**（与 /api/compile 同一约定）
    response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify(reply));
  } catch (error) {
    // 桥/worker 层失败：仍给结构化响应，不把进程错误伪装成业务结果
    response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({
      ok: false, stage: "bridge",
      error: String(error && error.message ? error.message : error),
    }));
  }
}

/**
 * **309**：`POST /api/local-player` —— 同设备双人试玩的**玩家路由**。
 *
 * 契约 `local-player-handoff-v1.json`：`route: POST /api/local-player`。
 *
 * 与作者路由的三点不同（都是契约要求的）：
 * 1. 请求里**没有** `sessionId`（玩家只持不透明 `playHandle`）；
 * 2. 回复里**不含**调试数据（由 Python 侧 `local_player._reply` 裁剪）；
 * 3. 不做字段白名单，与 `/api/region-event-debug` 一样原样转发给桥 ——
 *    "桥支持、HTTP 层丢字段"是更难查的那类错。
 */
async function handleLocalPlayer(request, response) {
  if (request.method !== "POST") {
    response.writeHead(405, {
      "content-type": "application/json; charset=utf-8",
      "allow": "POST",
    });
    response.end(JSON.stringify({ ok: false, stage: "method",
                                  error: "use POST" }));
    return;
  }
  if (!originIsOwn(request)) {
    response.writeHead(403, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({ ok: false, stage: "origin",
                                  error: "cross-origin request rejected" }));
    return;
  }
  let message;
  try {
    message = await readJson(request);
  } catch {
    response.writeHead(400, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({ ok: false, stage: "parse",
                                  error: "request body is not JSON" }));
    return;
  }
  if (message === null || typeof message !== "object" || Array.isArray(message)) {
    response.writeHead(400, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({ ok: false, stage: "parse",
                                  error: "request body must be an object" }));
    return;
  }
  const forwarded = {
    operation: "localPlayer",
    requestId: message.requestId,
    playHandle: message.playHandle,
    playerOperation: message.operation,
    args: message.args ?? {},
  };
  try {
    const reply = await getRegionEventBridge().request(forwarded);
    response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify(reply));
  } catch (error) {
    response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({
      ok: false, stage: "bridge",
      error: String(error && error.message ? error.message : error),
    }));
  }
}

/** 作者包根 schema 文件名（各版本目录内一致）。 */
const PACKAGE_SCHEMA_FILE = "author-package.schema.json";

/**
 * POST /api/validate-project：**服务端**作者包结构校验。
 *
 * 浏览器侧 `projectFile.readProjectFile` 只做 JSON 与版本存在性检查，
 * 结构/契约校验在这里完成——页面依赖里不能有 Node 模块（QA-EC08-FILE01）。
 *
 * 明确失败：未知/缺失 `schemaVersion`、缺 schema 文件、找不到根 schema `$id`、
 * 校验器异常——**一律返回 valid:false**，不允许"拿不到就放行"。
 */
async function handleValidateProject(request, response) {
  const fail = (diagnostics) => {
    response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    response.end(JSON.stringify({ valid: false, diagnostics }, null, 2));
  };

  let document;
  try {
    const chunks2 = [];
    for await (const chunk of request) chunks2.push(chunk);
    const payload = JSON.parse(Buffer.concat(chunks2).toString("utf-8") || "{}");
    document = payload?.document;
  } catch (error) {
    fail([{ where: "request", message: `无法解析请求：${error.message}` }]);
    return;
  }

  if (document === null || typeof document !== "object" || Array.isArray(document)) {
    fail([{ where: "document", message: "缺少 document 对象" }]);
    return;
  }

  const declared = document.schemaVersion;
  if (typeof declared !== "string" || declared.length === 0) {
    fail([{ where: "schemaVersion", message: "缺少 schemaVersion" }]);
    return;
  }
  if (!SUPPORTED_SCHEMA_VERSIONS.includes(declared)) {
    fail([{ where: "schemaVersion",
           message: `不支持的契约版本 ${declared}；支持 `
             + SUPPORTED_SCHEMA_VERSIONS.join(", ") }]);
    return;
  }

  // 根 schema 的 $id：拿不到就明确失败，不能当"无需校验"
  let schemaId;
  try {
    const directory = schemaDirFor(declared);
    const raw = await readFile(join(directory, PACKAGE_SCHEMA_FILE), "utf-8");
    schemaId = JSON.parse(raw)?.$id;
  } catch (error) {
    fail([{ where: "schema",
           message: `读取 ${declared} 的作者包 schema 失败：${error.message}` }]);
    return;
  }
  if (typeof schemaId !== "string" || schemaId.length === 0) {
    fail([{ where: "schema",
           message: `${declared} 的 ${PACKAGE_SCHEMA_FILE} 缺少 $id，无法校验` }]);
    return;
  }

  // **R212-VERSION01**：把 0.2.3 写死是根因 ——
  // ① 0.2.4 里**合法**的 `trigger` 被误拒（新版带订阅误拒）；
  // ② 旧版里的 `quota` **完全没人查**（旧版带限次误收）。
  //
  // 改成**按能力集合判定**，与 Python 编译器同一条纪律：
  // `trigger` 在 0.2.3/0.2.4 都合法；`quota` **只在 0.2.4** 合法。
  // 旧版出现新语义时给**具名升级诊断**（不靠 additionalProperties 放行）。
  // **R278**：这份集合原来**硬编码到 0.2.4**，于是 0.2.5/0.2.6/0.2.9 的工程
  // 一导入就被判"旧契约不能承载 trigger"——**同一个版本门在 Python 与 JS
  // 各写了一遍，只有一边跟着升**。这里与
  // `python/rules_v1/compiler/compile.py` 的 `_TRIGGER_VERSIONS` /
  // `_QUOTA_VERSIONS` 保持一致（同一条纪律：引入版本起一直有效）。
  // **EC-NEXT-R288-TRIGGER**：从 B 发布的**共享声明**读取（原来这里硬编码，
  // 与 Python / TS 表单 / 项目模型各写一遍；我只改一部分而反复返工）。
  const TRIGGER_VERSIONS = eventTriggerVersions();
  const QUOTA_VERSIONS = ["0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11"];
  const events = Array.isArray(document?.events) ? document.events : [];

  if (!TRIGGER_VERSIONS.includes(declared)) {
    const legacyTriggers = [];
    for (const event of events) {
      if (!event || typeof event !== "object") continue;
      if (!Object.prototype.hasOwnProperty.call(event, "trigger")) continue;
      const eventId = typeof event.id === "string" ? event.id : "";
      legacyTriggers.push({
        where: `events[${eventId || "?"}].trigger`,
        message: `事件 ${eventId}: 旧契约 ${declared} 不能承载事件发生订阅（trigger），`
          + `请显式升级到 ${TRIGGER_VERSIONS[0]}`,
      });
    }
    if (legacyTriggers.length > 0) {
      fail(legacyTriggers.slice(0, 12));
      return;
    }
  }

  if (!QUOTA_VERSIONS.includes(declared)) {
    const legacyQuotas = [];
    for (const event of events) {
      if (!event || typeof event !== "object") continue;
      if (!Object.prototype.hasOwnProperty.call(event, "quota")) continue;
      const eventId = typeof event.id === "string" ? event.id : "";
      legacyQuotas.push({
        where: `events[${eventId || "?"}].quota`,
        message: `事件 ${eventId}: 旧契约 ${declared} 不能承载限次配置（quota），`
          + `请显式升级到 ${QUOTA_VERSIONS[0]}`,
      });
    }
    if (legacyQuotas.length > 0) {
      fail(legacyQuotas.slice(0, 12));
      return;
    }
  }

  try {
    const ajv = buildValidator(declared);
    const validate = ajv.compile({ $ref: schemaId });
    if (validate(document)) {
      response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
      response.end(JSON.stringify({ valid: true, diagnostics: [] }, null, 2));
      return;
    }
    const diagnostics = (validate.errors ?? []).slice(0, 12).map((error) => ({
      where: `file${error.instancePath || ""}`,
      message: error.message ?? "不符合契约",
    }));
    fail(diagnostics.length > 0
      ? diagnostics
      : [{ where: "file", message: "不符合契约" }]);
  } catch (error) {
    fail([{ where: "schema", message: `校验器异常：${error.message}` }]);
  }
}

const server = createServer(async (request, response) => {
  if ((request.url ?? "").startsWith("/api/validate-project")) {
    await handleValidateProject(request, response);
    return;
  }
  if ((request.url ?? "").startsWith("/api/validate-expression")) {
    await handleValidate(request, response);
    return;
  }
  // 方法目录 + **运行端已接入清单**：前端不维护第二份，避免两处各改一半。
  // 登记表在 Python 的 `runtime/wiring.py`，这里如实转出。
  if ((request.url ?? "").startsWith("/api/method-catalog")) {
    const { execFile } = await import("node:child_process");
    const python = process.env.CARDGAME_PYTHON || "python";
    // **R272-2**：与编译端点用**同一个版本规则**（按已支持表查）。
    // 页面用 `?schemaVersion=` 告知当前包的版本；省略时用默认钉定目录。
    const query = (request.url ?? "").split("?")[1] ?? "";
    const wantedVersion = new URLSearchParams(query).get("schemaVersion") ?? "";
    const code = [
      "import json",
      "from rules_v1.model.loader import load_method_catalog, schema_dir_for_version",
      "from rules_v1.runtime.wiring import EXECUTABLE_METHODS, SEGMENT_PRODUCED",
      `wanted = ${JSON.stringify(wantedVersion)}`,
      "catalog = load_method_catalog(schema_dir_for_version(wanted))",
      "payload = {}",
      "payload['methods'] = catalog.get('methods', [])",
      "payload['executable'] = sorted(EXECUTABLE_METHODS)",
      // 段内产生参数：由 Python 单源转出，前端不另写一份（R41-02⑤）
      "payload['segmentProduced'] = "
      + "    {key: sorted(value) for key, value in SEGMENT_PRODUCED.items()}",
      "print(json.dumps(payload, ensure_ascii=False))",
    ].join("\n");
    const output = await new Promise((resolve) => {
      execFile(python, ["-c", code],
               { cwd: ROOT,
                 // 与 loadMethodCatalog 同一 UTF-8 协议（QA-EC06-06）
                 env: { ...process.env, PYTHONPATH: "python",
                        PYTHONIOENCODING: "utf-8" },
                 maxBuffer: 8 * 1024 * 1024, encoding: "utf8" },
               (error, stdout) => resolve({ error, stdout }));
    });
    if (output.error) {
      response.writeHead(500, { "content-type": "application/json; charset=utf-8" });
      response.end(JSON.stringify({ error: String(output.error.message || output.error) }));
      return;
    }
    response.writeHead(200, { "content-type": "application/json; charset=utf-8" });
    response.end(output.stdout || '{"methods":[],"executable":[]}');
    return;
  }
  // 精确路径判定：不能用 startsWith，否则 `/api/region-event-debug-x` 也会被吃进来。
  if ((request.url ?? "").split("?")[0] === "/api/region-event-debug") {
    await handleRegionEventDebug(request, response);
    return;
  }
  // **C477 沙盒包**：只在沙盒模式下存在；否则当作普通路径（404）。
  if ((request.url ?? "").split("?")[0] === "/api/sandbox-package") {
    await handleSandboxPackage(request, response);
    return;
  }
  // **309**：玩家路由（契约 `POST /api/local-player`）
  if ((request.url ?? "").split("?")[0] === "/api/local-player") {
    await handleLocalPlayer(request, response);
    return;
  }
  if ((request.url ?? "").startsWith("/api/compile")) {
    await handleCompile(request, response);
    return;
  }
  const path = resolve(request.url ?? "/");
  if (path === null) {
    response.writeHead(403).end("forbidden");
    return;
  }
  try {
    const body = await readFile(path);
    response.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
    response.end(body);
  } catch {
    response.writeHead(404).end("not found");
  }
});

// 服务收尾一律清 worker：不留孤儿 Python 进程（PLAN 72②）。
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    closeRegionEventBridge();
    process.exit(0);
  });
}
server.on("close", closeRegionEventBridge);

server.listen(PORT, "127.0.0.1", () => {
  console.log(`editor page: http://127.0.0.1:${PORT}/`);
  console.log(sandboxMode ? "Cardgame 沙盒试玩" : "创作请使用 Cardgame 桌面编辑器。");
});
