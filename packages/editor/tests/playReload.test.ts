/**
 * 保存重载后的试玩可用性（round39 R39-04 链条的未验段）。
 *
 * round72 只验了「初始化 → 编译 → 调用 → 显示」，链条里还有「保存重载」。
 * 这一段的真实风险是：重载会重建状态，如果调用列表或草稿标记没随之复位，
 * 作者重载后就再也点不动试玩——而检查只看单次流程时发现不了。
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import * as invocation from "../src/rules-v1/invocationForm.ts";
import * as expressionForm from "../src/rules-v1/expressionForm.ts";
import * as capacitySelection from "../src/rules-v1/capacitySelection.ts";
// 真实 pageState：替身会造出产品里不存在的状态，测试通过也说明不了产品能跑
import * as pageState from "../src/rules-v1/pageState.ts";
import * as projectAssets from "../src/rules-v1/projectAssets.ts";
import * as projectAssetView from "../src/rules-v1/projectAssetView.ts";

class FakeElement {
  tagName: string;
  children: FakeElement[];
  textContent: string;
  value: string;
  selected: boolean;
  disabled: boolean;
  style: Record<string, unknown>;
  listeners: Record<string, Array<(event: unknown) => void>>;
  dataset: Record<string, string>;
  _innerHTML: string;

  constructor(tagName: string) {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.textContent = "";
    this.value = "";
    this.selected = false;
    this.disabled = false;
    this.style = {};
    this.listeners = {};
    this.dataset = {};
    this._innerHTML = "";
  }
  get options(): FakeElement[] { return this.children.filter((c) => c.tagName === "OPTION"); }
  get innerHTML(): string { return this._innerHTML; }
  set innerHTML(v: string) { this._innerHTML = v; if (v === "") this.children = []; }
  append(child: FakeElement) { this.children.push(child); }
  addEventListener(type: string, handler: (event: unknown) => void) {
    (this.listeners[type] ??= []).push(handler);
  }
  fire(type: string) {
    for (const handler of this.listeners[type] ?? []) handler({ target: this });
  }
  click() { this.fire("click"); }
  labels() { return this.options.map((o) => o.textContent); }
  querySelectorAll(selector: string) {
    const want = /\[data-param\]/.test(selector);
    const found: FakeElement[] = [];
    const walk = (node: FakeElement) => {
      for (const child of node.children) {
        if (want && child.dataset && child.dataset.param) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
}

const html = readFileSync(new URL("../public/index.html", import.meta.url), "utf8");
const TAGS = new Map();
const DEFAULTS = new Map();
{
  const pattern = /<(select|input|button|span|pre|div|h3|p)([^>]*\bid="([^"]+)"[^>]*)>/gi;
  let m;
  while ((m = pattern.exec(html)) !== null) {
    TAGS.set(m[3]!, m[1]!.toLowerCase());
    // 真实 DOM 会应用 HTML 里的 value 属性；替身必须照做，
    // 否则「区域默认 table、成员默认 a,b,c」这些默认值全部丢失，
    // 试玩请求会变成空对象而看不出原因。
    const value = /\bvalue="([^"]*)"/.exec(m[2]!);
    if (value) DEFAULTS.set(m[3]!, value[1]!);
  }
}

function makeDocument() {
  const elements = new Map();
  const body = new FakeElement("body");
  return {
    body, documentElement: body, listeners: {},
    getElementById(id: string) {
      if (!elements.has(id)) {
        const element = new FakeElement(TAGS.get(id) ?? "div");
        const fallback = DEFAULTS.get(id);
        if (fallback !== undefined) element.value = fallback;
        elements.set(id, element);
      }
      return elements.get(id)!;
    },
    createElement(tag: string) { return new FakeElement(tag); },
    addEventListener(type: string, handler: unknown) {
    (this.listeners as Record<string, unknown>)[type] = handler;
  },
  };
}

const CATALOG = {
  methods: [{ methodId: "Z.FACE", receiverType: "region",
              parameters: [{ name: "member", type: "objectRef" },
                           { name: "facing", type: "enum" }] }],
  executable: ["Z.FACE"],
};

/** 带一条已配置调用的包。 */
const DOC = {
  schemaVersion: "0.2.0", semanticVersion: "0.2.0",
  definitions: [{ kind: "region", id: "table", fields: ["members"] }],
  flows: [{ id: "main", states: ["s1", "s2"] }],
  queries: [{ expression: {
    nodes: [{ id: "k", kind: "constant", type: { type: "bool" },
              literal: { type: "bool", value: true } }],
    exits: [{ id: "e1", flow: "main", state: "s1", condition: "k", target: "s2" }] } }],
  // R76-03：调用引用 `eventId`，作者包必须**真的有该事件**并给出 `binding.state`。
  // 真实 methodDemoPackage 同样带 `events`；缺这一段在真实编译器里也过不去。
  events: [{
    id: "ev1", priority: 1, flowId: "main",
    binding: { state: "s1" },
    control: { transition: "s2" },
  }],
  invocations: [{
    id: "flipB", flowId: "main", eventId: "ev1",
    receiverBinding: { instanceId: "table", kind: "region" },
    methodBinding: { methodId: "Z.FACE" },
    parameters: [{ member: "b" }, { facing: "face_down" }],
  }],
};

const pageStub = {
  COMPARATORS: ["lt", "ge"],
  open(): Record<string, unknown> {
    return { document: JSON.stringify(DOC), exitId: null,
             form: null, notice: null, diagnostics: [] };
  },
  // 真实实现：替身会造出产品里不存在的阈值表单，
  // 于是「重载后能发请求」通过也说明不了产品能跑（REVIEW round44）。
  selectExit: pageState.selectExit,
  edit: pageState.edit,
  reload: pageState.reload,
  currentThreshold() { return 5; },
  executableMethods() { return CATALOG.executable; },
  injectExecutableMethods() {},
};

interface PendingCall {
  url: string;
  body: Record<string, unknown> | null;
  resolve: (value: unknown) => void;
}

function boot() {
  const pending: PendingCall[] = [];
  const document = makeDocument();
  const sandbox = {
    document, window: {},
    fetch: (url: string, init?: { body?: unknown }) => {
      if (String(url).includes("/api/method-catalog")) {
        return Promise.resolve({ ok: true, json: async () => CATALOG });
      }
      if (String(url).includes("/api/")) {
        // 记录请求体：断言"发了请求"不够，还要看它带没带 setup/invoke
        const body = init?.body ? JSON.parse(String(init.body)) : null;
        return new Promise((resolve) => pending.push({ url, body, resolve }));
      }
      return Promise.resolve({ ok: true, json: async () => ({ tools: {} }) });
    },
    page: pageStub, injectFormDeps: () => {}, invocation, capacitySelection,
    expressionForm, projectAssets, projectAssetView,
    JSON, Number, String, Boolean, Array, Object, Math, console,
  };
  (sandbox as Record<string, unknown>).globalThis = sandbox;
  const body = html.match(/<script type="module">([\s\S]*?)<\/script>/)![1]!
    .replace(/^\s*import .*$/gm, "");
  vm.createContext(sandbox);
  vm.runInContext(`(async () => {\n${body}\n})()`, sandbox as unknown as object,
                 { filename: "page.js" });
  return { document, pending, sandbox };
}

const settle = async (rounds = 6) => {
  for (let i = 0; i < rounds; i += 1) await new Promise((r) => setTimeout(r, 10));
};

function drain(pending: PendingCall[]) {
  for (const item of pending.splice(0)) {
    item.resolve({ ok: true, json: async () => (
      String(item.url).includes("validate-expression")
        ? { problems: [] }
        : {
          ok: true,
          compile: { diagnostics: [], compiled: {
            authorDigest: "sha256-x", flows: {}, expressions: [] } },
          // 试玩请求也走 /api/compile，响应必须带 run，
          // 否则页面读 run.turns 会炸——真实驱动永远会带。
          run: {
            flowId: "main", before: "s1", after: "s1", changed: false,
            beforeInstance: "main#1", afterInstance: "main#1",
            stopReason: "invoked", exhausted: false, instance: "main#1",
            path: [], stepCount: 0,
            invocations: [{ invocationSpecId: "flipB", status: "accepted",
                            reason: "", revision: 1 }],
            regions: { regions: { table: { members: ["a", "b", "c"],
                                          balances: {} } },
                       placements: { a: { region: "table", facing: "face_up" },
                                     b: { region: "table", facing: "face_down" },
                                     c: { region: "table", facing: "face_up" } } },
          },
        }) });
  }
}

test("重载后试玩下拉仍列出已配置调用", async () => {
  const { document, pending } = boot();
  await settle();

  const select = document.getElementById("setupInvoke");
  assert.ok(select.labels().includes("flipB"),
    `重载前就该列出 flipB，实际 ${JSON.stringify(select.labels())}`);

  document.getElementById("reload").click();
  await settle();
  drain(pending);

  assert.ok(select.labels().includes("flipB"),
    `重载后丢了调用列表：${JSON.stringify(select.labels())}`);
});

test("重载后仍能发出带 setup 与 invoke 的试玩请求", async () => {
  const { document, pending } = boot();
  await settle();

  // 重载（本测试的主旨是 reload 之后仍能试玩，
  // 条件表单的 apply 由 form_draft_ownership 单独覆盖，不在这里重复）。
  document.getElementById("reload").click();
  await settle();
  drain(pending);

  // 重载后要重新选出口：文档可能变了
  document.getElementById("exit").value = "e1";
  document.getElementById("exit").fire("change");
  await settle();

  // 试玩输入显式给上：替身不解析 HTML 的 value 属性，
  // 真实浏览器里这三个控件有默认值（table / a,b,c）。
  document.getElementById("setupRegion").value = "table";
  document.getElementById("setupMembers").value = "a,b,c";

  // 选调用必须在所有 render 之后：render 会重建下拉，
  // 先选后 render 会把选中值刷掉（这也是作者会遇到的真实顺序）
  const select = document.getElementById("setupInvoke");
  select.value = "flipB";
  await settle();

  pending.length = 0;
  document.getElementById("run").click();
  await settle();

  const runCalls = pending.filter((item) => item.url.includes("/api/compile"));
  assert.equal(runCalls.length, 1,
    `重载后应能发 1 个试玩请求，实际 ${runCalls.length}`);

  const sent = runCalls[0]!.body as Record<string, unknown> | null;
  assert.ok(sent, "试玩请求没有发送体");
  if (!sent) return;
  const invoke = sent.invoke as string[] | undefined;
  assert.ok(invoke && invoke.includes("flipB"),
    `请求应带 invoke=[flipB]，实际 ${JSON.stringify(sent.invoke)}`);
  const setup = sent.setup as { regions?: unknown[] } | undefined;
  assert.ok(setup && setup.regions?.length === 1,
    `请求应带 1 个区域的 setup，实际 ${JSON.stringify(sent.setup)}`);

  // 必须把在飞响应放掉并等它落地：否则渲染在测试结束后才跑，
  // 会读半成品结果并抛 unhandledRejection。
  drain(pending);
  await settle();
});

test("重载清掉未应用标记，之后允许编译", async () => {
  const { document, pending } = boot();
  await settle();

  document.getElementById("exit").value = "e1";
  document.getElementById("exit").fire("change");
  await settle();

  // 制造未应用输入
  document.getElementById("thr").value = "3";
  document.getElementById("thr").fire("input");
  await settle();

  pending.length = 0;
  document.getElementById("compile").click();
  await settle();
  assert.equal(pending.length, 0, "有未应用输入时不该发编译请求");

  // 重载以源文档为准：草稿输入被丢弃，标记应复位
  document.getElementById("reload").click();
  await settle();
  drain(pending);

  pending.length = 0;
  document.getElementById("compile").click();
  await settle();
  assert.equal(pending.length, 1,
    "重载后应允许编译（未应用输入已被丢弃）");
  drain(pending);
});
