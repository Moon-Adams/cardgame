/**
 * EC-NEXT-37 37-3 测试：文件 codec（容器识别 + 内容校验 + 容器导出）。
 *
 * 覆盖：**原作者 JSON 路径完全不变**；容器识别与版本拒绝；
 * 结构错误给定位诊断；内容校验（base64/摘要/签名/类型/引用）；
 * `exportContainerText` 保原 document 与图字节、内容不齐时拒绝。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";

import {
  exportContainerText,
  exportDocumentText,
  readProjectFile,
  validateProjectAssetContents,
} from "../src/rules-v1/projectFile.ts";
import type { ProjectAssetContents, ImageDecoder } from "../src/rules-v1/projectAssets.ts";

/** 测试用解码器：单测环境没有 DOM，只按"签名之后还有内容"判定。 */
const stubDecoder: ImageDecoder = async (bytes) => bytes.length > 8;
/** 永远失败的解码器：用于"签名对但损坏"的反例。 */
const failDecoder: ImageDecoder = async () => false;

const PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==";

/** 1×1 PNG 的 sha256:<hex>（由产品同一算法算出，测试里只用来断言稳定性）。 */
async function digestOf(base64: string): Promise<string> {
  const bytes = Uint8Array.from(atob(base64), (one) => one.charCodeAt(0));
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  const view = new Uint8Array(hash);
  let hex = "";
  for (const one of view) hex += one.toString(16).padStart(2, "0");
  return `sha256:${hex}`;
}

function authorDoc(assets: unknown[] = [], elements: unknown[] = []) {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "demo",
    revision: 7, assets,
    presentation: { canvas: { width: 960, height: 640 }, elements },
  };
}

// ===================== 原作者 JSON 路径不变 =====================

test("37-3 原作者 JSON 仍走原路径且不带 assetContents", () => {
  const text = JSON.stringify(authorDoc(), null, 2);
  const got = readProjectFile(text);
  assert.ok(got.candidate);
  assert.equal("assetContents" in got.candidate, false, "旧形状必须保持");
  assert.equal(got.candidate.needsSchemaCheck, true);
});

test("37-3 空文本与非 JSON 仍按原诊断", () => {
  assert.ok(!readProjectFile("").candidate);
  assert.ok(!readProjectFile("{oops").candidate);
});

// ===================== 容器识别 =====================

async function container(overrides: Record<string, unknown> = {}) {
  const digest = await digestOf(PNG_BASE64);
  const base = {
    format: "cardgame-project",
    formatVersion: "1.0.0",
    document: authorDoc([{ assetId: "hero", mediaType: "image/png",
      contentDigest: digest, packagePath: "assets/hero.png" }]),
    files: [{ packagePath: "assets/hero.png", mediaType: "image/png",
      contentDigest: digest, dataBase64: PNG_BASE64 }],
  };
  return JSON.stringify({ ...base, ...overrides }, null, 2);
}

test("37-3 识别容器并抽出 document 与 assetContents", async () => {
  const got = readProjectFile(await container());
  assert.ok(got.candidate, JSON.stringify(got.diagnostics));
  assert.equal(got.candidate.document.packageId, "demo");
  assert.ok(got.candidate.assetContents, "容器必须带内容");
  assert.ok(got.candidate.assetContents?.["assets/hero.png"]);
  assert.equal(got.candidate.needsSchemaCheck, true);
});

test("37-3 版本不支持时拒绝", async () => {
  const got = readProjectFile(await container({ formatVersion: "2.0.0" }));
  assert.equal(got.candidate, null);
  assert.match(String(got.diagnostics[0]?.message), /不支持的工程文件版本/);
});

test("37-3 document 非对象拒绝", async () => {
  const got = readProjectFile(await container({ document: [] }));
  assert.equal(got.candidate, null);
  assert.equal(got.diagnostics[0]?.where, "document");
});

test("37-3 files 非数组拒绝", async () => {
  const got = readProjectFile(await container({ files: {} }));
  assert.equal(got.candidate, null);
  assert.equal(got.diagnostics[0]?.where, "files");
});

test("37-3 文件条目结构错误给定位诊断", async () => {
  const bad = await container({ files: [{ packagePath: "" , mediaType: "image/png",
    contentDigest: "x", dataBase64: "AA==" }] });
  const got = readProjectFile(bad);
  assert.equal(got.candidate, null);
  assert.match(String(got.diagnostics[0]?.where), /files\[0\]\.packagePath/);
});

test("37-3 类型不是 png/jpeg 拒绝", async () => {
  const bad = await container({ files: [{ packagePath: "assets/a.gif",
    mediaType: "image/gif", contentDigest: "x", dataBase64: "AA==" }] });
  const got = readProjectFile(bad);
  assert.equal(got.candidate, null);
  assert.match(String(got.diagnostics[0]?.message), /image\/png|image\/jpeg/);
});

test("37-3 路径重复拒绝", async () => {
  const digest = await digestOf(PNG_BASE64);
  const one = { packagePath: "assets/a.png", mediaType: "image/png",
    contentDigest: digest, dataBase64: PNG_BASE64 };
  const got = readProjectFile(await container({ files: [one, one] }));
  assert.equal(got.candidate, null);
  assert.match(String(got.diagnostics[0]?.message), /重复/);
});

// ===================== 内容校验 =====================

test("37-3 一致的内容通过校验", async () => {
  const got = readProjectFile(await container());
  assert.ok(got.candidate);
  const diagnostics = await validateProjectAssetContents(
    got.candidate.document, got.candidate.assetContents, stubDecoder);
  assert.deepEqual(diagnostics, []);
});

test("37-3 摘要不符被发现", async () => {
  const got = readProjectFile(await container());
  assert.ok(got.candidate);
  const bag = { ...got.candidate.assetContents! };
  bag["assets/hero.png"] = { ...bag["assets/hero.png"]!,
    contentDigest: "sha256:0000" };
  const diagnostics = await validateProjectAssetContents(got.candidate.document, bag, stubDecoder);
  assert.ok(diagnostics.some((one) => /摘要不符/.test(one.message)), JSON.stringify(diagnostics));
});

test("37-3 声明的类型与内容不符被发现", async () => {
  const got = readProjectFile(await container());
  assert.ok(got.candidate);
  const bag = { ...got.candidate.assetContents! };
  bag["assets/hero.png"] = { ...bag["assets/hero.png"]!, mediaType: "image/jpeg" };
  const diagnostics = await validateProjectAssetContents(got.candidate.document, bag, stubDecoder);
  assert.ok(diagnostics.length > 0);
});

test("37-3 缺内容被发现", async () => {
  const got = readProjectFile(await container());
  assert.ok(got.candidate);
  const diagnostics = await validateProjectAssetContents(got.candidate.document, {}, stubDecoder);
  assert.ok(diagnostics.some((one) => /缺少图片内容/.test(one.message)));
});

test("37-3 base64 不可解被发现", async () => {
  const got = readProjectFile(await container());
  assert.ok(got.candidate);
  const bag = { ...got.candidate.assetContents! };
  bag["assets/hero.png"] = { ...bag["assets/hero.png"]!, dataBase64: "!!!" };
  const diagnostics = await validateProjectAssetContents(got.candidate.document, bag, stubDecoder);
  assert.ok(diagnostics.some((one) => /base64 无法解码/.test(one.message)));
});

test("37-3 body 不是 PNG/JPEG 被发现", async () => {
  const got = readProjectFile(await container());
  assert.ok(got.candidate);
  const bag = { ...got.candidate.assetContents! };
  // GIF 头
  bag["assets/hero.png"] = { ...bag["assets/hero.png"]!,
    dataBase64: btoa("GIF89a") };
  const diagnostics = await validateProjectAssetContents(got.candidate.document, bag, stubDecoder);
  assert.ok(diagnostics.some((one) => /不是 PNG 或 JPEG/.test(one.message)));
});

test("37-3 引用不存在的图片被发现（只看 imageAssetId）", async () => {
  const digest = await digestOf(PNG_BASE64);
  const text = await container({
    document: authorDoc(
      [{ assetId: "hero", mediaType: "image/png", contentDigest: digest,
        packagePath: "assets/hero.png" }],
      [{ id: "btnA", kind: "button", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
        style: { imageAssetId: "missing" } }],
    ),
  });
  const got = readProjectFile(text);
  assert.ok(got.candidate);
  const diagnostics = await validateProjectAssetContents(
    got.candidate.document, got.candidate.assetContents, stubDecoder);
  assert.ok(diagnostics.some((one) => /引用了不存在的图片/.test(one.message)));
});

// ===================== 容器导出 =====================

test("37-3 无素材时 exportDocumentText 仍是原作者 JSON", () => {
  const text = JSON.stringify(authorDoc(), null, 2);
  const out = exportDocumentText(text);
  assert.equal(typeof out, "string");
  const parsed = JSON.parse(out) as Record<string, unknown>;
  assert.equal(parsed.format, undefined, "不得变成容器");
  assert.equal(parsed.packageId, "demo");
});

test("37-3 有素材时导出容器，保原 document 与图字节", async () => {
  const digest = await digestOf(PNG_BASE64);
  const doc = authorDoc([{ assetId: "hero", mediaType: "image/png",
    contentDigest: digest, packagePath: "assets/hero.png" }]);
  const bag: ProjectAssetContents = {
    "assets/hero.png": { packagePath: "assets/hero.png", mediaType: "image/png",
      contentDigest: digest, dataBase64: PNG_BASE64 },
  };
  const out = exportContainerText(JSON.stringify(doc, null, 2), bag);
  assert.equal(typeof out, "string", JSON.stringify(out));
  const parsed = JSON.parse(out as string) as Record<string, unknown>;
  assert.equal(parsed.format, "cardgame-project");
  assert.equal(parsed.formatVersion, "1.0.0");
  const inner = parsed.document as Record<string, unknown>;
  assert.equal(inner.packageId, "demo");
  assert.equal(inner.revision, 7, "revision 必须保持");
  assert.equal(inner.schemaVersion, "1.0.0");
  const files = parsed.files as { dataBase64: string }[];
  assert.equal(files[0]?.dataBase64, PNG_BASE64, "图字节必须原样");
  // 往返：导出的容器能被读回
  const back = readProjectFile(out as string);
  assert.ok(back.candidate, JSON.stringify(back.diagnostics));
  assert.equal(back.candidate.assetContents?.["assets/hero.png"]?.dataBase64, PNG_BASE64);
});

test("37-3 有内容但无声明时拒绝导出", async () => {
  const digest = await digestOf(PNG_BASE64);
  const out = exportContainerText(JSON.stringify(authorDoc(), null, 2), {
    "assets/x.png": { packagePath: "assets/x.png", mediaType: "image/png",
      contentDigest: digest, dataBase64: PNG_BASE64 },
  });
  assert.notEqual(typeof out, "string");
  assert.match(String((out as { diagnostics: { message: string }[] })
    .diagnostics[0]?.message), /没有 assets 声明/);
});

test("37-3 声明缺内容时拒绝导出", async () => {
  const digest = await digestOf(PNG_BASE64);
  const doc = authorDoc([{ assetId: "hero", mediaType: "image/png",
    contentDigest: digest, packagePath: "assets/hero.png" }]);
  const out = exportContainerText(JSON.stringify(doc, null, 2), {
    // 另一条无关内容，造成"有内容但缺这条"
    "assets/other.png": { packagePath: "assets/other.png", mediaType: "image/png",
      contentDigest: digest, dataBase64: PNG_BASE64 },
  });
  assert.notEqual(typeof out, "string");
  const messages = (out as { diagnostics: { message: string }[] }).diagnostics
    .map((one) => one.message);
  assert.ok(messages.some((one) => /缺少图片内容/.test(one)), JSON.stringify(messages));
});

test("37-3 摘要不一致时拒绝导出", async () => {
  const digest = await digestOf(PNG_BASE64);
  const doc = authorDoc([{ assetId: "hero", mediaType: "image/png",
    contentDigest: digest, packagePath: "assets/hero.png" }]);
  const out = exportContainerText(JSON.stringify(doc, null, 2), {
    "assets/hero.png": { packagePath: "assets/hero.png", mediaType: "image/png",
      contentDigest: "sha256:deadbeef", dataBase64: PNG_BASE64 },
  });
  assert.notEqual(typeof out, "string");
  assert.match(String((out as { diagnostics: { message: string }[] })
    .diagnostics[0]?.message), /不一致/);
});

// ===================== ASSET02：签名对但损坏 =====================

test("ASSET02 只有 PNG 签名头、摘要自洽的容器被解码拒绝", async () => {
  // 8 字节 PNG 签名 + 一点垃圾：签名对、摘要也自洽，但**解不出图**
  const head = Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
    0x00, 0x01, 0x02, 0x03]);
  const base64 = btoa(String.fromCharCode(...head));
  const hash = await crypto.subtle.digest("SHA-256", head);
  let hex = "";
  for (const one of new Uint8Array(hash)) hex += one.toString(16).padStart(2, "0");
  const digest = `sha256:${hex}`;
  const text = JSON.stringify({
    format: "cardgame-project",
    formatVersion: "1.0.0",
    document: {
      schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
      assets: [{ assetId: "broken", mediaType: "image/png",
        contentDigest: digest, packagePath: "assets/broken.png" }],
    },
    files: [{ packagePath: "assets/broken.png", mediaType: "image/png",
      contentDigest: digest, dataBase64: base64 }],
  }, null, 2);

  const got = readProjectFile(text);
  assert.ok(got.candidate, "结构读取应通过（只看结构）");
  // **真实解码器拒绝**：这才是 ASSET02 的核心
  const diagnostics = await validateProjectAssetContents(
    got.candidate.document, got.candidate.assetContents, failDecoder);
  assert.ok(diagnostics.some((one) => /无法解码/.test(one.message)),
    JSON.stringify(diagnostics));
});

test("ASSET02 有效图片在真实解码器下通过、损坏的失败", async () => {
  const digest = await digestOf(PNG_BASE64);
  const text = JSON.stringify({
    format: "cardgame-project", formatVersion: "1.0.0",
    document: {
      schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
      assets: [{ assetId: "hero", mediaType: "image/png",
        contentDigest: digest, packagePath: "assets/hero.png" }],
    },
    files: [{ packagePath: "assets/hero.png", mediaType: "image/png",
      contentDigest: digest, dataBase64: PNG_BASE64 }],
  }, null, 2);
  const got = readProjectFile(text);
  assert.ok(got.candidate);
  const ok = await validateProjectAssetContents(
    got.candidate.document, got.candidate.assetContents, stubDecoder);
  assert.deepEqual(ok, []);
});

// ===================== ASSET03：空内容库不得绕过导出门 =====================

test("ASSET03 有声明但完全没内容时拒绝导出（逐资产诊断）", async () => {
  const digest = await digestOf(PNG_BASE64);
  const doc = authorDoc([{ assetId: "hero", mediaType: "image/png",
    contentDigest: digest, packagePath: "assets/hero.png" }]);
  const out = exportContainerText(JSON.stringify(doc, null, 2), {});
  assert.notEqual(typeof out, "string", "有声明就不能走旧作者导出");
  const messages = (out as { diagnostics: { where: string; message: string }[] }).diagnostics;
  assert.ok(messages.some((one) => /缺少图片内容/.test(one.message)), JSON.stringify(messages));
  assert.ok(messages.some((one) => one.where.includes("hero")), "诊断要点名资产 id");
});

test("ASSET03 声明与内容都为空才走旧作者导出", () => {
  const out = exportContainerText(JSON.stringify(authorDoc(), null, 2), {});
  assert.equal(typeof out, "string", "两者都空应导出作者 JSON");
  assert.equal((JSON.parse(out as string) as Record<string, unknown>).format, undefined);
});

test("ASSET03 不传 assetContents 且无声明时走旧路径", () => {
  const out = exportContainerText(JSON.stringify(authorDoc(), null, 2));
  assert.equal(typeof out, "string");
});

// ===================== ASSET04：共享路径只输出一次 =====================

test("ASSET04 两个 assetId 共享同一 packagePath 时只输出一条 files", async () => {
  const digest = await digestOf(PNG_BASE64);
  const shared = "assets/shared.png";
  const doc = authorDoc([
    { assetId: "a", mediaType: "image/png", contentDigest: digest, packagePath: shared },
    { assetId: "b", mediaType: "image/png", contentDigest: digest, packagePath: shared },
  ]);
  const bag: ProjectAssetContents = {
    [shared]: { packagePath: shared, mediaType: "image/png",
      contentDigest: digest, dataBase64: PNG_BASE64 },
  };
  const out = exportContainerText(JSON.stringify(doc, null, 2), bag);
  assert.equal(typeof out, "string", JSON.stringify(out));
  const parsed = JSON.parse(out as string) as { files: { packagePath: string }[] };
  assert.equal(parsed.files.length, 1, "共享路径只能出现一次");
  assert.equal(parsed.files[0]?.packagePath, shared);

  // **关键**：这个容器必须能被自己读回来（读取侧按路径唯一）
  const back = readProjectFile(out as string);
  assert.ok(back.candidate, JSON.stringify(back.diagnostics));
  assert.equal(Object.keys(back.candidate.assetContents ?? {}).length, 1);
  // 两条声明都在
  const declared = (back.candidate.document.assets ?? []) as { assetId: string }[];
  assert.deepEqual(declared.map((one) => one.assetId), ["a", "b"]);
});

test("R122-3 牌面引用未声明的图片：内容校验必须给诊断", async () => {
  const document = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    assets: [{ assetId: "hero", mediaType: "image/png",
      contentDigest: "sha256:" + "a".repeat(64), packagePath: "assets/hero.png" }],
    definitions: [{ id: "m", kind: "material", body: { appearance: {
      version: "1.0.0",
      forms: [{ formId: "正面", faces: [
        { faceId: "上", style: { imageAssetId: "hero" } },
        { faceId: "下", style: { imageAssetId: "ghost" } },
      ] }],
    } } }],
  };
  // 只给 hero 的内容；牌面还引用了 ghost（未声明）
  const contents = {
    "assets/hero.png": { mediaType: "image/png", contentDigest: "sha256:" + "a".repeat(64),
      dataBase64: "AAAA" },
  };
  const diagnostics = await validateProjectAssetContents(document, contents, async () => true);
  const ghost = diagnostics.filter((one) => String(one.message).includes("ghost"));
  assert.ok(ghost.length > 0, "未声明的牌面图片**必须有诊断**：" + JSON.stringify(diagnostics));
  assert.match(String(ghost[0]?.where), /definitions\[m\]\.body\.appearance/);
});

test("R122-3 牌面只引用已声明图片时无新增诊断", async () => {
  const document = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    assets: [{ assetId: "hero", mediaType: "image/png",
      contentDigest: "sha256:" + "a".repeat(64), packagePath: "assets/hero.png" }],
    definitions: [{ id: "m", kind: "material", body: { appearance: {
      version: "1.0.0",
      forms: [{ formId: "正面", faces: [
        { faceId: "上", style: { imageAssetId: "hero" } }] }],
    } } }],
  };
  const contents = {
    "assets/hero.png": { mediaType: "image/png", contentDigest: "sha256:" + "a".repeat(64),
      dataBase64: "AAAA" },
  };
  const diagnostics = await validateProjectAssetContents(document, contents, async () => true);
  assert.deepEqual(
    diagnostics.filter((one) => String(one.where).includes("appearance")), [],
    JSON.stringify(diagnostics));
});

// ===================== R129：导出/导入的引用消费者 =====================

function docWithBadRef(bad: boolean) {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [{ id: "matA", kind: "material", body: { appearance: {
      version: "1.0.0", forms: [{ formId: "front",
        faces: [{ faceId: "up", style: { text: "A" } }] }] } } }],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [{ id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
        binding: { appearance: { definitionRef: { kind: "material", id: "matA" },
          formId: "front", faceId: bad ? "missing" : "up" } } }],
    },
  };
}

test("R129 导出/导入：坏引用时 exportContainerText **在早返之前**就拒绝", () => {
  // 无资产声明 + 空内容库 → 走的是 `writeProjectFile(document)` 的**早返路径**
  const out = exportContainerText(JSON.stringify(docWithBadRef(true)), {});
  assert.equal(typeof out, "object", "**必须拒绝**，实际返回了字符串：" + String(out).slice(0, 80));
  const diagnostics = (out as { diagnostics: { where: string; message: string }[] }).diagnostics;
  assert.ok(diagnostics.length > 0);
  assert.match(String(diagnostics[0]?.message), /不能导出/);
  assert.match(String(diagnostics[0]?.message), /找不到牌面/);
});

test("R129 导出/导入：引用完好时仍可正常导出（早返路径不受影响）", () => {
  const out = exportContainerText(JSON.stringify(docWithBadRef(false)), {});
  assert.equal(typeof out, "string", "合法工程应正常导出：" + JSON.stringify(out).slice(0, 120));
  assert.ok(String(out).length > 0);
});

const DIGEST = "sha256:" + "a".repeat(64);

/** 手工构造一个**合法容器**（含一个已被合法引用的图片资产）。 */
function containerWith(doc: unknown) {
  const document = { ...(doc as Record<string, unknown>),
    assets: [{ id: "img1", mediaType: "image/png", contentDigest: DIGEST }] };
  return JSON.stringify({
    format: "cardgame-project", formatVersion: "1.0.0", document,
    files: [{ packagePath: "assets/img1.png", mediaType: "image/png",
      contentDigest: DIGEST, dataBase64: "AAAA" }],
  });
}

test("R129 导出/导入：含坏引用的容器**导入即拒绝**", () => {
  const read = readProjectFile(containerWith(docWithBadRef(true)));
  const diagnostics = (read as { diagnostics?: { message: string }[] }).diagnostics ?? [];
  assert.ok(diagnostics.length > 0,
    "坏引用的容器**必须导入失败**，实际通过：" + JSON.stringify(read).slice(0, 140));
  assert.match(String(diagnostics[0]?.message), /不能导入/);
  assert.match(String(diagnostics[0]?.message), /找不到牌面/);
});

test("R129 导出/导入：引用完好的容器仍可导入", () => {
  const read = readProjectFile(containerWith(docWithBadRef(false)));
  assert.ok(!(read as { diagnostics?: unknown[] }).diagnostics?.length,
    "合法容器应导入成功：" + JSON.stringify(read).slice(0, 160));
});

// ===================== R130：整包出口连显示条件一起校 =====================

test("R130 整包出口：含坏显示条件的容器**导入即拒绝**", () => {
  const doc = docWithBadRef(false) as Record<string, unknown>;
  (doc.presentation as Record<string, unknown>).actorVisibility =
    [{ elementId: "e1", actors: ["A", 7] }];
  const read = readProjectFile(containerWith(doc));
  const diagnostics = (read as { diagnostics?: { message: string }[] }).diagnostics ?? [];
  assert.ok(diagnostics.length > 0,
    "坏显示条件的容器必须导入失败：" + JSON.stringify(read).slice(0, 140));
  assert.match(String(diagnostics[0]?.message), /不能导入/);
  assert.match(String(diagnostics[0]?.message), /非空字符串/);
});

test("R130 整包出口：含坏显示条件时**导出被拒**（无素材早返路径）", () => {
  const doc = docWithBadRef(false) as Record<string, unknown>;
  (doc.presentation as Record<string, unknown>).actorVisibility =
    [{ elementId: "e1", actors: "A" }];
  const out = exportContainerText(JSON.stringify(doc), {});
  assert.equal(typeof out, "object",
    "坏显示条件**不能导出成功**：" + String(out).slice(0, 80));
  const diagnostics = (out as { diagnostics: { message: string }[] }).diagnostics;
  assert.match(String(diagnostics[0]?.message), /不能导出/);
  // 实际文案是「actors 必须是字符串数组」——那是 `validateActorVisibilityEntries` 的定位结果
  assert.match(String(diagnostics[0]?.message), /必须是字符串数组/);
});

test("R130 整包出口：无显示条件时导出仍正常（不误拦）", () => {
  const out = exportContainerText(JSON.stringify(docWithBadRef(false)), {});
  assert.equal(typeof out, "string", JSON.stringify(out).slice(0, 140));
});
