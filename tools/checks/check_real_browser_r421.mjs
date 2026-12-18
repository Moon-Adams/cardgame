/**
 * R219 / PLAN 89：**卡牌属性与开局实例的页面链**（0.2.5）。
 *
 * C 在 221 说「页面与对局待接」。本轮接的是**页面入口**（作者配置）。
 *
 * 判据（用一份 0.2.5 空壳包：有一个 card 定义、没有任何属性/实例）：
 * 1) 卡牌区可用、定义下拉有 `playingCard`、升级按钮**禁用**且提示已启用；
 * 2) **声明属性** `rank` 默认 `5` → 文档里出现
 *    `definitions[playingCard].body.cardAttributes.rank = {type,default:5}`；
 * 3) **加实例** `left` 覆盖 `8` → `initialSetup.cards` 里有它、`values.rank = 8`；
 * 4) **加实例** `right` 不填覆盖 → **没有 `values` 键**（省略 = 默认值）；
 * 5) 解析区显示 `left: rank=8（覆盖）` 与 `right: rank=5（默认）`；
 * 6) **保存再导入**（下载同一份文本）→ 属性与两个实例都还在；
 * 7) 页面异常 0。
 */
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { resolve } from "node:path";

const CHROME = process.env.CARDGAME_CHROME || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
if (!existsSync(CHROME)) throw new Error("请将 CARDGAME_CHROME 设为浏览器可执行文件的完整路径");
const PORT = 45700 + Math.floor(Math.random() * 200);
const BASE = process.argv[2] ?? "http://127.0.0.1:8805";
const DOC = JSON.stringify(process.env.CARDGAME_DOC ??
  readFileSync("reports/deepseek/_fixture_r219_card025.json", "utf8"));
mkdirSync(".local/tmp/browser", { recursive: true });
const userDir = mkdtempSync(resolve(".local/tmp/browser", "cardpage-"));
const problems = [];
const pageErrors = [];

const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--no-first-run",
  "--no-default-browser-check", "--user-data-dir=" + userDir,
  "--remote-debugging-port=" + PORT, "--window-size=1400,6000", "about:blank"],
  { stdio: ["ignore", "ignore", "pipe"] });
let wsUrl = null;
chrome.stderr.on("data", (c) => {
  const m = String(c).match(/DevTools listening on (ws:\/\/[^\s]+)/);
  if (m) wsUrl = m[1];
});
let launchError;
chrome.once("error", error => { launchError = error; });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let ws; let nextId = 1; let SID; const pending = new Map();
function send(method, params, sid) {
  const id = nextId++;
  const payload = { id, method, params: params || {} };
  if (sid) payload.sessionId = sid;
  ws.send(JSON.stringify(payload));
  return new Promise((res, rej) => {
    pending.set(id, { res, rej });
    setTimeout(() => { if (pending.has(id)) { pending.delete(id); rej(new Error(method)); } }, 600000).unref();
  });
}
async function evaluate(expression) {
  const r = await send("Runtime.evaluate",
    { expression, awaitPromise: true, returnByValue: true, userGesture: true }, SID);
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? "?");
  return r.result?.value;
}

const BODY = `
(async () => {
  const $ = (id) => document.getElementById(id);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const txt = (id) => String((($(id)||{}).textContent)||'');
  const docOf = () => { const b = $('doc'); return String(b ? b.textContent : ''); };
  const parsed = () => { try { return JSON.parse(docOf()); } catch(e) { return null; } };
  const attrsOf = (defId) => { const d = parsed(); if (!d) return null;
    const def = (d.definitions||[]).find((x)=>x.id===defId);
    return def && def.body ? (def.body.cardAttributes || null) : null; };
  const cardsOf = () => { const d = parsed(); if (!d) return null;
    return d.initialSetup ? (d.initialSetup.cards || []) : []; };
  const importDoc = async (raw) => {
    const input = $('projectImport');
    const file = new File([raw], 'c.json', { type: 'application/json' });
    const tr = new DataTransfer(); tr.items.add(file); input.files = tr.files;
    input.dispatchEvent(new Event('change', { bubbles: true }));
    await wait(7000);
  };
  const pickInto = async (selectId, want) => {
    const el = $(selectId); if (!el) return false;
    for (let i=0;i<el.options.length;i+=1) {
      if (String(el.options[i].value) === want) { el.value = want;
        el.dispatchEvent(new Event('change',{bubbles:true})); await wait(700); return true; } }
    return false;
  };
  const out = {};

  await importDoc(${DOC});
  out.defOptions = Array.from(($('cardDefPick')||{options:[]}).options).map((o)=>String(o.value));
  out.version = (parsed()||{}).schemaVersion;
  out.upgradeDisabled = ($('cardEnable025')||{}).disabled;
  out.enableNotice = txt('cardEnableNotice');
  out.picked = await pickInto('cardDefPick', 'playingCard');
  out.statusAfterPick = txt('cardStatus');

  // ---- 2) 声明属性 rank=5 ----
  $('cardFieldName').value = 'rank';
  $('cardFieldDefault').value = '5';
  $('cardFieldAdd').click(); await wait(1600);
  out.fieldNotice = txt('cardFieldNotice');
  out.attrs = attrsOf('playingCard');

  // ---- 3) 加实例 left 覆盖 8 ----
  $('cardInstanceId').value = 'left';
  $('cardInstanceRank').value = '8';
  $('cardInstanceAdd').click(); await wait(1600);
  out.instanceNotice1 = txt('cardInstanceNotice');

  // ---- 4) 加实例 right 不填覆盖 ----
  $('cardInstanceId').value = 'right';
  $('cardInstanceRank').value = '';
  $('cardInstanceAdd').click(); await wait(1600);
  out.instanceNotice2 = txt('cardInstanceNotice');
  out.cards = cardsOf();
  out.resolveText = txt('cardResolve');

  // ---- 6) 保存再导入 ----
  const saved = docOf();
  await importDoc(saved);
  out.cardsAfterReopen = cardsOf();
  out.attrsAfterReopen = attrsOf('playingCard');
  out.versionAfterReopen = (parsed()||{}).schemaVersion;
  return out;
})()
`;

try {
  let url = null;
  for (let i = 0; i < 80; i += 1) {
    if (wsUrl) { url = wsUrl; break; }
    if (launchError) throw launchError;
    if (chrome.exitCode !== null) throw new Error("Chrome exited: " + chrome.exitCode);
    await sleep(250);
  }
  if (!url) throw new Error("Chrome not ready");
  ws = new WebSocket(url);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      const { res, rej } = pending.get(m.id); pending.delete(m.id);
      m.error ? rej(new Error(m.error.message)) : res(m.result);
      return;
    }
    if (m.method === "Runtime.exceptionThrown") {
      pageErrors.push(m.params.exceptionDetails.exception?.description ?? "?");
    }
  };
  const t = await send("Target.getTargets", {});
  const page = t.targetInfos.find((x) => x.type === "page");
  SID = (await send("Target.attachToTarget", { targetId: page.targetId, flatten: true })).sessionId;
  for (const d of ["Runtime", "Page"]) await send(d + ".enable", {}, SID);
  await send("Page.navigate", { url: BASE + "/" }, SID).then(() => sleep(4500));

  const out = await evaluate(BODY);
  console.log(`1) 卡片定义下拉: ${JSON.stringify(out.defOptions)} | 版本 ${out.version}`);
  console.log(`   升级按钮禁用: ${out.upgradeDisabled} | 提示: ${out.enableNotice}`);
  console.log(`   选中 playingCard: ${out.picked} | 状态: ${out.statusAfterPick}`);
  console.log(`2) 声明属性: 提示=${JSON.stringify(out.fieldNotice)}`);
  console.log(`   文档属性: ${JSON.stringify(out.attrs)}`);
  console.log(`3) 加 left:   ${JSON.stringify(out.instanceNotice1)}`);
  console.log(`4) 加 right:  ${JSON.stringify(out.instanceNotice2)}`);
  console.log(`   文档实例: ${JSON.stringify(out.cards)}`);
  console.log(`5) 解析区: ${JSON.stringify(out.resolveText)}`);
  console.log(`6) 往返后实例: ${JSON.stringify(out.cardsAfterReopen)}`);
  console.log(`   往返后属性: ${JSON.stringify(out.attrsAfterReopen)} | 版本 ${out.versionAfterReopen}`);
  if (pageErrors.length > 0) {
    problems.push("页面异常 " + pageErrors.length + " 条：" + pageErrors[0]?.slice(0, 200));
  } else {
    console.log("页面异常: 0");
  }

  if (!out.defOptions.includes("playingCard")) {
    problems.push("卡片定义下拉里没有 playingCard：" + JSON.stringify(out.defOptions));
  }
  if (out.upgradeDisabled !== true) problems.push("0.2.5 下升级按钮应禁用");
  // 2) 属性写入
  const rank = out.attrs && out.attrs.rank;
  if (!rank || rank.type !== "integer" || rank.default !== 5) {
    problems.push("属性没写进文档：" + JSON.stringify(out.attrs));
  }
  // 3) left 覆盖 8
  const left = (out.cards || []).find((one) => one.id === "left");
  if (!left) problems.push("left 实例没写进文档");
  else if (!left.values || left.values.rank !== 8) {
    problems.push("left 的覆盖值不是 8：" + JSON.stringify(left));
  }
  // 4) right 无 values 键
  const right = (out.cards || []).find((one) => one.id === "right");
  if (!right) problems.push("right 实例没写进文档");
  else if (Object.prototype.hasOwnProperty.call(right, "values")) {
    problems.push("right 省略覆盖时不该有 values 键：" + JSON.stringify(right));
  }
  // 5) 解析展示
  if (!/left:.*rank=8/.test(out.resolveText)) {
    problems.push("解析区没显示 left: rank=8：" + out.resolveText);
  }
  if (!/right:.*rank=5/.test(out.resolveText)) {
    problems.push("解析区没显示 right: rank=5（默认）：" + out.resolveText);
  }
  // 6) 往返
  if (JSON.stringify(out.cardsAfterReopen) !== JSON.stringify(out.cards)) {
    problems.push("往返后实例变了：" + JSON.stringify(out.cardsAfterReopen));
  }
  if (JSON.stringify(out.attrsAfterReopen) !== JSON.stringify(out.attrs)) {
    problems.push("往返后属性变了：" + JSON.stringify(out.attrsAfterReopen));
  }

  if (problems.length > 0) {
    console.log("");
    console.log("FAIL:");
    for (const p of problems) console.log("  - " + p);
    process.exitCode = 1;
  } else {
    console.log("");
    console.log("PASS: 页面能声明属性、加覆盖/默认实例、解析展示并往返不丢");
  }
} catch (error) {
  console.error("探针失败:", error.message);
  process.exitCode = 1;
} finally {
  try { ws?.close(); } catch { /* ignore */ }
  chrome.kill();
  rmSync(userDir, { recursive: true, force: true, maxRetries: 8, retryDelay: 150 });
}
