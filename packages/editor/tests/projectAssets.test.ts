/**
 * EC-NEXT-37 37-1 测试：工程图片库纯内容层。
 *
 * 覆盖：签名判定、读图入口的坏图/非图片拒绝、`addProjectAsset` 的唯一 id 与路径编码、
 * `removeProjectAsset` 的引用拒绝与「共享路径最后一个引用才删内容」、
 * 未知 style/绑定原样保持、**不改传入对象**。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import "./support/installDeps.ts";
import { AuthorSession } from "@cardgame/project-model/rules-v1";
import type { AuthorPackage } from "@cardgame/project-model/rules-v1";

import {
  addProjectAsset,
  fillProjectAssetContents,
  elementsReferencingAsset,
  mediaTypeOfBytes,
  packagePathFor,
  readLocalImage,
  removeProjectAsset,
  type ImageDecoder,
} from "../src/rules-v1/projectAssets.ts";

/** 测试用解码器：**真的解 PNG/JPEG 头**太复杂，这里只看"签名之后还有没有内容"。 */
const stubDecoder: ImageDecoder = async (bytes) => bytes.length > 8;

/** 1×1 PNG（真实可解码的最小图）。 */
const PNG_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==";

function pngBytes() {
  return Uint8Array.from(atob(PNG_BASE64), (one) => one.charCodeAt(0));
}

/** 造一个像 File 的最小对象（只要 arrayBuffer/size/name）。 */
function likeFile(bytes: Uint8Array, name = "a.png", type = "image/png") {
  return {
    name,
    type,
    size: bytes.length,
    arrayBuffer: async () => bytes.buffer.slice(
      bytes.byteOffset, bytes.byteOffset + bytes.byteLength),
  };
}

const image = {
  mediaType: "image/png" as const,
  contentDigest: "sha256:abc",
  dataBase64: PNG_BASE64,
};

// ===================== 签名 =====================

test("37-1 按签名认出 PNG 与 JPEG", () => {
  assert.equal(mediaTypeOfBytes(pngBytes()), "image/png");
  assert.equal(mediaTypeOfBytes(Uint8Array.from([0xff, 0xd8, 0xff, 0xe0])), "image/jpeg");
  assert.equal(mediaTypeOfBytes(Uint8Array.from([0x47, 0x49, 0x46])), undefined);
  assert.equal(mediaTypeOfBytes(new Uint8Array(0)), undefined);
});

// ===================== 读图入口 =====================

test("37-1 读取真实 PNG 得到摘要与 base64", async () => {
  const got = await readLocalImage(likeFile(pngBytes()), stubDecoder);
  assert.ok("image" in got, JSON.stringify(got));
  assert.equal(got.image.mediaType, "image/png");
  assert.match(got.image.contentDigest, /^sha256:[0-9a-f]{64}$/);
  // base64 往返应等于原字节
  assert.equal(got.image.dataBase64, PNG_BASE64);
});

test("37-1 非图片内容被拒绝", async () => {
  const got = await readLocalImage(
    likeFile(Uint8Array.from([0x47, 0x49, 0x46, 0x38]), "x.gif"), stubDecoder);
  assert.ok("diagnostics" in got);
  assert.match(String(got.diagnostics[0]?.message), /PNG 或 JPEG/);
});

test("37-1 签名对但无法解码被拒绝", async () => {
  // PNG 签名 + 垃圾内容
  const fake = Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3]);
  const got = await readLocalImage(likeFile(fake, "bad.png"), async () => false);
  assert.ok("diagnostics" in got, "签名对但解码失败必须拒绝");
  assert.match(String(got.diagnostics[0]?.message), /无法解码/);
});

test("37-1 空文件与非文件被拒绝", async () => {
  const empty = await readLocalImage(likeFile(new Uint8Array(0)), stubDecoder);
  assert.ok("diagnostics" in empty);
  const notFile = await readLocalImage(null, stubDecoder);
  assert.ok("diagnostics" in notFile);
});

// ===================== 路径 =====================

test("37-1 路径为 assets/<URI 编码 id>.png|.jpg", () => {
  assert.equal(packagePathFor("hero", "image/png"), "assets/hero.png");
  assert.equal(packagePathFor("hero", "image/jpeg"), "assets/hero.jpg");
  assert.equal(packagePathFor("角色 1", "image/png"), "assets/%E8%A7%92%E8%89%B2%201.png");
});

// ===================== 添加 =====================

test("37-1 添加图片写入 assets 四字段与内容", () => {
  const doc = { packageId: "p", assets: [{ assetId: "old", mediaType: "image/png",
    contentDigest: "sha256:old", packagePath: "assets/old.png" }] };
  const got = addProjectAsset(doc, {}, "hero", image);
  assert.ok("document" in got, JSON.stringify(got));
  const added = (got.document as unknown as { assets: unknown[] }).assets;
  assert.equal(added.length, 2, "原资产必须保留");
  assert.deepEqual(added[1], {
    assetId: "hero", mediaType: "image/png",
    contentDigest: "sha256:abc", packagePath: "assets/hero.png",
  });
  assert.ok(got.contents["assets/hero.png"]);
  assert.equal(got.contents["assets/hero.png"].dataBase64, PNG_BASE64);
});

test("37-1 重复 assetId 不覆盖", () => {
  const doc = { assets: [{ assetId: "hero", mediaType: "image/png",
    contentDigest: "sha256:x", packagePath: "assets/hero.png" }] };
  const got = addProjectAsset(doc, { "assets/hero.png": { packagePath: "assets/hero.png",
    mediaType: "image/png", contentDigest: "sha256:x", dataBase64: "AA==" } }, "hero", image);
  assert.ok("diagnostics" in got);
  assert.match(String(got.diagnostics[0]?.message), /已存在/);
});

test("37-1 id 为空被拒绝；trim 后判重", () => {
  assert.ok("diagnostics" in addProjectAsset({ assets: [] }, {}, "   ", image));
  const doc = { assets: [{ assetId: "hero", mediaType: "image/png",
    contentDigest: "sha256:x", packagePath: "assets/hero.png" }] };
  const trimmed = addProjectAsset(doc, {}, " hero ", image);
  assert.ok("diagnostics" in trimmed, "trim 后重名也要拒绝");
});

test("37-1 同一张图不同 id 不去重", () => {
  const first = addProjectAsset({ assets: [] }, {}, "a", image);
  assert.ok("document" in first);
  const second = addProjectAsset(first.document, first.contents, "b", image);
  assert.ok("document" in second, "同内容不同 id 应各自成条目");
  assert.equal((second.contents && Object.keys(second.contents).length), 2);
});

test("37-1 添加不修改传入对象", () => {
  const doc = { assets: [] };
  const contents = {};
  const before = JSON.stringify([doc, contents]);
  addProjectAsset(doc, contents, "hero", image);
  assert.equal(JSON.stringify([doc, contents]), before);
});

// ===================== 删除 =====================

function docWithRefs(assetId: string, elementIds: string[]) {
  return {
    assets: [{ assetId, mediaType: "image/png",
      contentDigest: "sha256:abc", packagePath: `assets/${assetId}.png` }],
    presentation: {
      canvas: { width: 960, height: 640 },
      elements: elementIds.map((id) => ({
        id, kind: "button", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
        style: { imageAssetId: assetId },
      })),
    },
  };
}

test("37-1 被引用的图片不能删除，并列出 elementId", () => {
  const doc = docWithRefs("hero", ["btnA", "matB"]);
  const got = removeProjectAsset(doc, {}, "hero");
  assert.ok("diagnostics" in got);
  assert.match(String(got.diagnostics[0]?.message), /不能删除/);
  assert.match(String(got.diagnostics[0]?.message), /btnA/);
  assert.match(String(got.diagnostics[0]?.message), /matB/);
});

test("37-1 未被引用时可以删除，内容一并移除", () => {
  const doc = docWithRefs("hero", []);
  const contents = { "assets/hero.png": { packagePath: "assets/hero.png",
    mediaType: "image/png", contentDigest: "sha256:abc", dataBase64: PNG_BASE64 } };
  const got = removeProjectAsset(doc, contents, "hero");
  assert.ok("document" in got);
  assert.equal((got.document as unknown as { assets: unknown[] }).assets.length, 0);
  assert.deepEqual(Object.keys(got.contents), [], "内容应一并删除");
});

test("37-1 共享路径：最后一个引用消失才删内容", () => {
  const sharedPath = "assets/shared.png";
  const doc = {
    assets: [
      { assetId: "a", mediaType: "image/png", contentDigest: "sha256:1",
        packagePath: sharedPath },
      { assetId: "b", mediaType: "image/png", contentDigest: "sha256:1",
        packagePath: sharedPath },
    ],
  };
  const contents = { [sharedPath]: { packagePath: sharedPath,
    mediaType: "image/png", contentDigest: "sha256:1", dataBase64: PNG_BASE64 } };

  const first = removeProjectAsset(doc, contents, "a");
  assert.ok("document" in first);
  assert.ok(first.contents[sharedPath], "还有 b 在用，内容必须保留");

  const second = removeProjectAsset(first.document, first.contents, "b");
  assert.ok("document" in second);
  assert.deepEqual(Object.keys(second.contents), [], "最后一个引用消失才删内容");
});

test("37-1 删除不存在的条目给诊断", () => {
  const got = removeProjectAsset({ assets: [] }, {}, "nope");
  assert.ok("diagnostics" in got);
  assert.match(String(got.diagnostics[0]?.message), /不存在/);
});

test("37-1 删除保留未知 style 与绑定、其他资产", () => {
  const doc = {
    assets: [
      { assetId: "hero", mediaType: "image/png", contentDigest: "sha256:abc",
        packagePath: "assets/hero.png" },
      { assetId: "keep", mediaType: "image/png", contentDigest: "sha256:k",
        packagePath: "assets/keep.png" },
    ],
    presentation: {
      canvas: { width: 960, height: 640 },
      elements: [{
        id: "btnA", kind: "button", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
        binding: { method: "m" },
        style: { color: "#111827", opacity: 0.5, imageAssetId: "" },
      }],
    },
  };
  const got = removeProjectAsset(doc, {}, "hero");
  assert.ok("document" in got);
  const kept = got.document as unknown as {
    assets: { assetId: string }[];
    presentation: { elements: { binding: unknown; style: Record<string, unknown> }[] };
  };
  assert.deepEqual(kept.assets.map((one) => one.assetId), ["keep"]);
  const only = kept.presentation.elements[0]!;
  assert.deepEqual(only.binding, { method: "m" });
  assert.equal(only.style.color, "#111827");
  assert.equal(only.style.opacity, 0.5);
});

// ===================== 引用扫描 =====================

test("37-1 引用扫描只看 imageAssetId", () => {
  const doc = {
    presentation: {
      elements: [
        { id: "a", style: { imageAssetId: "hero" } },
        { id: "b", style: { imageAssetId: "other" } },
        { id: "c", style: { otherRef: "hero" } },   // 未知字段不算引用
        { id: "d" },
      ],
    },
  };
  assert.deepEqual(elementsReferencingAsset(doc, "hero"), ["a"]);
});

// ===================== 缺内容补齐 =====================

test("37 补齐：类型与摘要都一致时只补内容", () => {
  const doc = { assets: [{ assetId: "hero", mediaType: "image/png",
    contentDigest: "sha256:abc", packagePath: "assets/hero.png" }] };
  const out = fillProjectAssetContents(doc, {}, "hero", {
    mediaType: "image/png", contentDigest: "sha256:abc", dataBase64: PNG_BASE64 });
  assert.ok("contents" in out, JSON.stringify(out));
  assert.ok(out.contents["assets/hero.png"]);
  assert.equal(out.contents["assets/hero.png"]?.dataBase64, PNG_BASE64);
});

test("37 补齐：类型不符被拒绝", () => {
  const doc = { assets: [{ assetId: "hero", mediaType: "image/png",
    contentDigest: "sha256:abc", packagePath: "assets/hero.png" }] };
  const out = fillProjectAssetContents(doc, {}, "hero", {
    mediaType: "image/jpeg", contentDigest: "sha256:abc", dataBase64: PNG_BASE64 });
  assert.ok("diagnostics" in out);
  assert.match(String(out.diagnostics[0]?.message), /声明要求/);
});

test("37 补齐：摘要不符被拒绝", () => {
  const doc = { assets: [{ assetId: "hero", mediaType: "image/png",
    contentDigest: "sha256:abc", packagePath: "assets/hero.png" }] };
  const out = fillProjectAssetContents(doc, {}, "hero", {
    mediaType: "image/png", contentDigest: "sha256:other", dataBase64: PNG_BASE64 });
  assert.ok("diagnostics" in out);
  assert.match(String(out.diagnostics[0]?.message), /摘要与声明不符/);
});

test("37 补齐：没有声明时拒绝", () => {
  const out = fillProjectAssetContents({ assets: [] }, {}, "nope", {
    mediaType: "image/png", contentDigest: "sha256:abc", dataBase64: PNG_BASE64 });
  assert.ok("diagnostics" in out);
  assert.match(String(out.diagnostics[0]?.message), /没有这个图片声明/);
});

test("37 补齐：不改声明与传入内容对象", () => {
  const doc = { assets: [{ assetId: "hero", mediaType: "image/png",
    contentDigest: "sha256:abc", packagePath: "assets/hero.png" }] };
  const bag = {};
  const before = JSON.stringify([doc, bag]);
  const out = fillProjectAssetContents(doc, bag, "hero", {
    mediaType: "image/png", contentDigest: "sha256:abc", dataBase64: PNG_BASE64 });
  assert.ok("contents" in out);
  assert.equal(JSON.stringify([doc, bag]), before, "不得改传入对象");
  assert.deepEqual(
    (doc.assets[0] as Record<string, unknown>).contentDigest, "sha256:abc");
});

test("37 补齐：已有其他内容条目被保留", () => {
  const doc = { assets: [{ assetId: "hero", mediaType: "image/png",
    contentDigest: "sha256:abc", packagePath: "assets/hero.png" }] };
  const bag = { "assets/other.png": { packagePath: "assets/other.png",
    mediaType: "image/png" as const, contentDigest: "sha256:o", dataBase64: "AA==" } };
  const out = fillProjectAssetContents(doc, bag, "hero", {
    mediaType: "image/png", contentDigest: "sha256:abc", dataBase64: PNG_BASE64 });
  assert.ok("contents" in out);
  assert.equal(Object.keys(out.contents).length, 2, "原条目必须保留");
  assert.ok(out.contents["assets/other.png"]);
});

test("R122-3 仅被牌面引用的素材：引用能查到、删除被拒", () => {
  const document = {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    assets: [{ assetId: "hero", mediaType: "image/png",
      contentDigest: "sha256:" + "a".repeat(64), packagePath: "assets/hero.png" }],
    presentation: { canvas: { width: 320, height: 200 }, elements: [] },
    definitions: [{ id: "m", kind: "material", body: { appearance: {
      version: "1.0.0",
      forms: [{ formId: "正面", faces: [{ faceId: "上", style: { imageAssetId: "hero" } }] }],
    } } }],
  };
  // 布局里没有元素引用它，只有牌面引用
  const refs = elementsReferencingAsset(document, "hero");
  assert.equal(refs.length, 1, "**牌面引用必须被查到**");
  assert.match(String(refs[0]), /m\/正面\/上/);

  const out = removeProjectAsset(document, {}, "hero");
  assert.ok("diagnostics" in out, "仅被牌面引用时**必须拒绝删除**");
  assert.match(String(out.diagnostics[0]?.message), /正被使用/);
});

// ===================== R126 40-4 定义变更的引用消费者 =====================

function docWithLayoutRef() {
  return {
    schemaVersion: "1.0.0", semanticVersion: "0.2.0", packageId: "p", revision: 1,
    definitions: [
      { id: "matA", kind: "material", body: { appearance: {
        version: "1.0.0", forms: [{ formId: "正面",
          faces: [{ faceId: "上", style: { text: "甲面" } }] }],
      } } },
      { id: "other", kind: "material", body: {} },
    ],
    presentation: {
      canvas: { width: 320, height: 200 },
      elements: [
        { id: "e1", kind: "text", x: 0, y: 0, width: 10, height: 10, zIndex: 0,
          style: { text: "直接1" },
          binding: { keep: 1, appearance: {
            definitionRef: { kind: "material", id: "matA" },
            formId: "正面", faceId: "上" } } },
        { id: "e2", kind: "text", x: 20, y: 0, width: 10, height: 10, zIndex: 0,
          style: { text: "直接2" } },
      ],
    },
  } as unknown as AuthorPackage;
}

test("R126 40-4 改名**原子维护** binding.appearance.definitionRef.id", () => {
  const doc = docWithLayoutRef();
  const session = new AuthorSession(doc);
  const next = session.apply({ type: "renameDefinition", id: "matA", newId: "matB" });
  const after = next as unknown as { presentation: { elements: unknown[] } };
  const e1 = after.presentation.elements[0] as unknown as {
    binding: { keep: number; appearance: { definitionRef: { id: string };
      formId: string; faceId: string } };
    style: { text: string } };
  assert.equal(e1.binding.appearance.definitionRef.id, "matB", "**引用必须跟着改名**");
  assert.equal(e1.binding.appearance.formId, "正面", "form 不动");
  assert.equal(e1.binding.appearance.faceId, "上", "face 不动");
  assert.equal(e1.binding.keep, 1, "**其他 binding 成员保留**");
  assert.equal(e1.style.text, "直接1", "**直接样式不动**");
});

test("R126 40-4 删除仍被布局使用的定义 → 具名拒绝", () => {
  const doc = docWithLayoutRef();
  const session = new AuthorSession(doc);
  assert.throws(
    () => session.apply({ type: "removeDefinition", id: "matA" }),
    /referenced by layout elements.*e1.*请先在布局里解除牌面引用/s,
    "**必须具名拒绝并指出元素**",
  );
});

test("R126 40-4 删除未被引用的定义仍可进行", () => {
  const doc = docWithLayoutRef();
  const session = new AuthorSession(doc);
  const next = session.apply({ type: "removeDefinition", id: "other" });
  const ids = (next.definitions ?? []).map((one) => one.id);
  assert.deepEqual(ids, ["matA"], "只删掉未被引用的那个");
});
