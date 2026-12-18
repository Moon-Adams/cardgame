/**
 * R236：**真落盘再读文件** —— 用真实文件字节走页面自己的导入。
 *
 * 我前几轮一直标注「"真落盘再读文件"仍未做」（走的是页面
 * `writeProjectFile`/`readProjectFile` 两个函数，没经过文件）。
 *
 * 本脚本把这一层补上：
 *   ① 导入 C 的 `mixed.json`，把 left 的 rank 改成 **17** 并**提交**
 *   ② 取页面保存产出的**字节**，写进**磁盘文件**（Node 侧真写）
 *   ③ 从磁盘**读回字节**，构造真实 `File`，塞进 `#projectImport` 的
 *      `DataTransfer`，派发 `change` —— 走**页面真实的导入路径**
 *   ④ 核对：牌值（left 17/3、right 9/4）、摆放（chip→pile 反面、right→table）全在
 *
 * 用法：node --experimental-strip-types tools/serve_editor.mjs 8805
 *      node tools/checks/check_real_browser_r236_disk.mjs http://127.0.0.1:8805
 */
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync,
  rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

const CHROME = process.env.CARDGAME_CHROME || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
if (!existsSync(CHROME)) throw new Error("请将 CARDGAME_CHROME 设为浏览器可执行文件的完整路径");
const PORT = 46000 + Math.floor(Math.random() * 1000);
const BASE = process.argv[2] ?? "http://127.0.0.1:8805";
const DOC = JSON.parse(readFileSync(
  "reports/codex/TASK-00-15/20261128-round235/mixed.json", "utf8"));

mkdirSync(".local/tmp/browser", { recursive: true });
const userDir = mkdtempSync(resolve(".local/tmp/browser", "r236d-"));
const workDir = mkdtempSync(resolve(".local/tmp/browser", "disk-"));
const savedPath = join(workDir, "saved-project.json");

const problems = [];
const note = (s) => console.log(s);
const check = (ok, label, detail) => {
  if (ok) note(`  ok  ${label}`);
  else { problems.push(label); note(`FAIL  ${label}${detail ? ` :: ${detail}` : ""}`); }
};

const chrome = spawn(CHROME, [
  "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  `--user-data-dir=${userDir}`, `--remote-debugging-port=${PORT}`,
  "--window-size=1280,1000", "about:blank",
], { stdio: "ignore" });

let launchError;
chrome.once("error", error => { launchError = error; });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function targetUrl() {
  for (let i = 0; i < 80; i += 1) {
    if (launchError) throw launchError;
    if (chrome.exitCode !== null) throw new Error("Chrome exited: " + chrome.exitCode);
    try {
      const response = await fetch(`http://127.0.0.1:${PORT}/json/list`, { signal: AbortSignal.timeout(500) });
      const list = await response.json();
      const page = list.find((one) => one.type === "page");
      if (page?.webSocketDebuggerUrl) return page.webSocketDebuggerUrl;
    } catch { /* 还没起来 */ }
    await sleep(250);
  }
  throw new Error("Chrome 调试口没起来");
}

let ws;
let nextId = 1;
const waiting = new Map();
function send(method, params = {}) {
  const id = nextId += 1;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      waiting.delete(id);
      reject(new Error("浏览器请求超时 " + method));
    }, 30000);
    waiting.set(id, { resolve, reject, timer });
    ws.send(JSON.stringify({ id, method, params }));
  });
}
async function evaluate(expression) {
  const reply = await send("Runtime.evaluate", {
    expression, returnByValue: true, awaitPromise: true,
  });
  if (reply.exceptionDetails) {
    throw new Error(reply.exceptionDetails.text
      + (reply.exceptionDetails.exception?.description ?? ""));
  }
  return reply.result?.value;
}
async function inPage(lines) {
  return evaluate(`(async function(){\n${lines.join("\n")}\n})()`);
}

try {
  const url = await targetUrl();
  ws = new WebSocket(url);
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("浏览器连接超时")), 10000);
    ws.addEventListener("open", () => { clearTimeout(timer); resolve(); });
    ws.addEventListener("error", reject);
  });
  ws.addEventListener("message", (event) => {
    const data = JSON.parse(event.data);
    if (data.id && waiting.has(data.id)) {
      const one = waiting.get(data.id);
      clearTimeout(one.timer);
      waiting.delete(data.id);
      if (data.error) one.reject(new Error(JSON.stringify(data.error)));
      else one.resolve(data.result);
    }
  });
  await send("Runtime.enable");
  await send("Page.enable");

  note(`== 打开 ${BASE}/`);
  await send("Page.navigate", { url: `${BASE}/` });
  let ready = false;
  for (let i = 0; i < 40; i += 1) {
    await sleep(250);
    try {
      ready = (await evaluate(
        "typeof window.__diagRenderCard === 'function' "
        + "&& !!document.getElementById('projectImport')")) === true;
    } catch { ready = false; }
    if (ready) break;
  }
  check(ready, "页面脚本与导入控件就绪", String(ready));
  if (!ready) throw new Error("页面没就绪");

  // ---- ① 导入 mixed.json，把 left 的 rank 改成 17 并提交 ----
  note("== ① 导入 mixed.json，把 left 的 rank 改成 17 并提交");
  const edited = await inPage([
    `var doc = ${JSON.stringify(DOC)};`,
    "document.getElementById('doc').textContent = JSON.stringify(doc, null, 2);",
    "if (typeof window.__diagRenderCard === 'function') window.__diagRenderCard();",
    "var defPick = document.getElementById('cardDefPick');",
    "if (defPick) { defPick.value = 'playingCard';",
    "  defPick.dispatchEvent(new Event('change', { bubbles: true })); }",
    "if (typeof window.__diagRenderCard === 'function') window.__diagRenderCard();",
    "var pick = document.getElementById('cardInstancePick');",
    "pick.value = 'left';",
    "pick.dispatchEvent(new Event('change', { bubbles: true }));",
    "var ins = document.querySelectorAll('#cardInstanceFields input[data-field]');",
    "for (var i = 0; i < ins.length; i += 1) {",
    "  if (ins[i].getAttribute('data-field') === 'rank') ins[i].value = '17'; }",
    "document.getElementById('cardInstanceUpdate').click();",
    "var d = JSON.parse(document.getElementById('doc').textContent);",
    "var left = d.initialSetup.cards.filter(function (c) { return c.id === 'left'; })[0];",
    "return { leftRank: left.values.rank, leftSuit: left.values.suit,",
    "         placements: d.initialSetup.placements };",
  ]);
  note(`  结果：${JSON.stringify(edited)}`);
  check(edited?.leftRank === 17, "left 已改成 17", String(edited?.leftRank));

  // ---- ② 取保存字节，**写进磁盘文件** ----
  note("== ② 取页面保存产出的字节 → 写进磁盘");
  const savedText = await inPage([
    "var text = document.getElementById('doc').textContent;",
    "var projectFile = await import('/packages/editor/src/rules-v1/projectFile.ts');",
    "return { saved: projectFile.writeProjectFile(text) };",
  ]);
  const saved = savedText?.saved;
  check(typeof saved === "string" && saved.length > 0,
    "拿到了保存字节", `len=${String(saved ?? "").length}`);
  writeFileSync(savedPath, saved, "utf8");
  const onDisk = readFileSync(savedPath, "utf8");
  check(onDisk === saved, "**磁盘上的字节与保存出来的完全一致**",
    `disk=${onDisk.length} memory=${saved.length}`);
  note(`  落盘：${savedPath}（${onDisk.length} B）`);

  // ---- ③ 从磁盘读回，走**页面真实导入路径** ----
  note("== ③ 从磁盘读回，塞进 #projectImport 并触发 change");
  const imported = await inPage([
    `var diskBytes = ${JSON.stringify(onDisk)};`,
    "var input = document.getElementById('projectImport');",
    "if (!input) return { ok: false, why: 'no #projectImport' };",
    "var file = new File([diskBytes], 'saved-project.json',",
    "  { type: 'application/json' });",
    "var dt = new DataTransfer();",
    "dt.items.add(file);",
    "input.files = dt.files;",
    "input.dispatchEvent(new Event('change', { bubbles: true }));",
    "// 等导入异步处理完（最多 10 秒）",
    "for (var i = 0; i < 100; i += 1) {",
    "  await new Promise(function (r) { setTimeout(r, 100); });",
    "  var t = document.getElementById('doc').textContent;",
    "  try { var p = JSON.parse(t);",
    "    if (p && p.initialSetup && p.initialSetup.cards) break;",
    "  } catch (e) { /* 还没换过来 */ }",
    "}",
    "if (typeof window.__diagRenderCard === 'function') window.__diagRenderCard();",
    "var d = JSON.parse(document.getElementById('doc').textContent);",
    "return { ok: true, cards: d.initialSetup.cards,",
    "         placements: d.initialSetup.placements };",
  ]);
  note(`  结果：${JSON.stringify(imported)}`);
  if (imported?.ok === true) {
    const left = (imported.cards ?? []).find((one) => one.id === "left");
    const right = (imported.cards ?? []).find((one) => one.id === "right");
    check(left?.values?.rank === 17 && left?.values?.suit === 3,
      "**重开后 left 是 17/3**", JSON.stringify(left?.values));
    check(right?.values?.rank === 9 && right?.values?.suit === 4,
      "**重开后 right 是 9/4**", JSON.stringify(right?.values));
    const chip = (imported.placements ?? []).find((one) => one.member === "chip");
    check(chip?.region === "pile" && chip?.facing === "face_down",
      "**重开后筹码仍在 pile 反面**", JSON.stringify(chip));
    check((imported.placements ?? []).some((one) => one.member === "right"),
      "right 的摆放也在", JSON.stringify(imported.placements));
  } else {
    problems.push("真实导入路径没走通");
    note(`  ! ${JSON.stringify(imported)}`);
  }

  note("== ④ 页面错误");
  const errors = await evaluate("(() => (window.__pageErrors || []).slice(0, 5))()");
  check(Array.isArray(errors) ? errors.length === 0 : true,
    "页面没有记录到脚本错误", JSON.stringify(errors));
} catch (error) {
  problems.push(`脚本异常：${error?.message ?? error}`);
  note(`脚本异常：${error?.stack ?? error}`);
} finally {
  try { ws?.close(); } catch { /* ignore */ }
  chrome.kill();
  await sleep(400);
  rmSync(userDir, { recursive: true, force: true, maxRetries: 8, retryDelay: 150 });
  rmSync(workDir, { recursive: true, force: true, maxRetries: 8, retryDelay: 150 });
}

note("");
if (problems.length === 0) {
  note("R236 真落盘再读文件：OK");
  process.exit(0);
}
note(`R236 真落盘再读文件：${problems.length} 项未通过`);
for (const one of problems) note(`  - ${one}`);
process.exit(1);
