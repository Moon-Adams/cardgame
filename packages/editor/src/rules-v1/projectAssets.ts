/**
 * EC-NEXT-37 37-1：**工程图片库的纯内容层**。
 *
 * 边界（照 EC-ASSET-FILE-20261124-v1 与 05-本地图片与工程素材）：
 * - `ProjectAssetContents` 以 **packagePath** 为键，值是文件契约的**四个字段**
 *   （`packagePath` / `mediaType` / `contentDigest` / `dataBase64`）；
 * - **不含 ObjectURL**、不含 File 句柄；
 * - `readLocalImage` 用**浏览器字节读取**（`arrayBuffer` + Web Crypto SHA-256 +
 *   签名与实际解码），**不引入 Node `fs`/`crypto`**，**不把图片发到后端**；
 * - 合并/删除是**纯函数**：不访问页面或服务，不改传入对象。
 *
 * 本模块**不**做转码、压缩、按哈希去重这类框架。
 */
import type { AuthorPackage } from "@cardgame/project-model/rules-v1";
import { collectMaterialAssetReferences } from "./materialAppearanceForm.ts";

/** 文件契约里的单个文件（四字段，**无 ObjectURL**）。 */
export interface ProjectAssetFile {
  packagePath: string;
  mediaType: "image/png" | "image/jpeg";
  contentDigest: string;
  dataBase64: string;
}

/** 内容集合：**键是 packagePath**。 */
export type ProjectAssetContents = Record<string, ProjectAssetFile>;

/** 读图结果里的图片主体（还没决定 assetId 与 packagePath）。 */
export interface LocalImage {
  mediaType: "image/png" | "image/jpeg";
  contentDigest: string;
  dataBase64: string;
}

/** 诊断（与既有表单诊断同形）。 */
export interface AssetDiagnostic {
  where: string;
  message: string;
}

type Loose = Record<string, unknown>;

function asRecord(value: unknown): Loose | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Loose)
    : undefined;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** PNG 签名：`89 50 4E 47 0D 0A 1A 0A`。 */
const PNG_SIGNATURE = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
/** JPEG 签名：`FF D8 FF`。 */
const JPEG_SIGNATURE = [0xff, 0xd8, 0xff];

function matches(bytes: Uint8Array, signature: number[]): boolean {
  if (bytes.length < signature.length) return false;
  return signature.every((one, index) => bytes[index] === one);
}

/** 按**签名**判断类型；不认识就返回 undefined。 */
export function mediaTypeOfBytes(
  bytes: Uint8Array,
): "image/png" | "image/jpeg" | undefined {
  if (matches(bytes, PNG_SIGNATURE)) return "image/png";
  if (matches(bytes, JPEG_SIGNATURE)) return "image/jpeg";
  return undefined;
}

/** 字节 → base64（浏览器与 Node 都有 `btoa`）。 */
function toBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;                    // 分块，避免超长参数
  for (let index = 0; index < bytes.length; index += chunk) {
    const slice = bytes.subarray(index, Math.min(index + chunk, bytes.length));
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary);
}

/** 字节 → `sha256:<hex>`（与工程里既有的摘要写法一致）。 */
async function digestOf(bytes: Uint8Array): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  const view = new Uint8Array(hash);
  let hex = "";
  for (const one of view) hex += one.toString(16).padStart(2, "0");
  return `sha256:${hex}`;
}

/**
 * 解码校验器：**能不能真的解出尺寸**（不是只看签名）。
 *
 * 默认用浏览器能力；测试可注入，避免单测环境缺少 DOM 解码器时误判。
 */
export type ImageDecoder = (
  bytes: Uint8Array, mediaType: string,
) => Promise<boolean>;

/** 默认解码器：`createImageBitmap` → `Image` 兜底。 */
export const browserImageDecoder: ImageDecoder = async (bytes, mediaType) => {
  const blob = new Blob([bytes], { type: mediaType });

  // ① 首选 `createImageBitmap`
  // **注意**：真实浏览器里它对某些合法 PNG 会抛
  // "The source image could not be decoded."，所以**失败不能直接否决**，
  // 必须继续试 `Image`（两条路径是"任一成功即可"，不是"第一条说了算"）。
  if (typeof createImageBitmap === "function") {
    try {
      const bitmap = await createImageBitmap(blob);
      const ok = bitmap.width > 0 && bitmap.height > 0;
      bitmap.close?.();
      if (ok) return true;
    } catch { /* 走到下面的 Image 兜底 */ }
  }

  // ② 兜底：用 `Image` + data URL 解码（同样只看"能不能真的解出尺寸"）
  const ImageCtor = (globalThis as { Image?: new () => HTMLImageElement }).Image;
  if (typeof ImageCtor === "function") {
    return await new Promise<boolean>((resolve) => {
      const img = new ImageCtor();
      const done = (ok: boolean) => resolve(ok);
      img.onload = () => done(img.naturalWidth > 0 && img.naturalHeight > 0);
      img.onerror = () => done(false);
      img.src = `data:${mediaType};base64,${toBase64(bytes)}`;
    });
  }

  // 两者都没有：**无法判定解码**，按"不可用"处理
  return false;
};

/**
 * 37-1：读一张本地图片。
 *
 * - 只接受 **PNG / JPEG**（按签名 + **实际解码**双检）；
 * - 计算 `sha256:<hex>` 与 base64；
 * - 失败返回**局部诊断**，不抛异常、不产生副作用。
 */
export async function readLocalImage(
  file: unknown, decode: ImageDecoder = browserImageDecoder,
): Promise<{ image: LocalImage } | { diagnostics: AssetDiagnostic[] }> {
  const diagnostics: AssetDiagnostic[] = [];
  const candidate = file as
    { name?: unknown; size?: unknown; arrayBuffer?: unknown } | null;
  if (!candidate || typeof candidate.arrayBuffer !== "function") {
    return { diagnostics: [{ where: "file", message: "请选择一个图片文件" }] };
  }
  if (typeof candidate.size === "number" && candidate.size === 0) {
    return { diagnostics: [{ where: "file", message: "文件是空的" }] };
  }

  let bytes: Uint8Array;
  try {
    bytes = new Uint8Array(await (candidate.arrayBuffer as () => Promise<ArrayBuffer>)());
  } catch (error) {
    return { diagnostics: [{ where: "file",
      message: `读取文件失败：${(error as Error)?.message ?? String(error)}` }] };
  }

  const mediaType = mediaTypeOfBytes(bytes);
  if (!mediaType) {
    diagnostics.push({
      where: "file",
      message: `只支持 PNG 或 JPEG：${text(candidate.name) || "（未命名）"}`,
    });
    return { diagnostics };
  }
  if (!(await decode(bytes, mediaType))) {
    diagnostics.push({
      where: "file",
      message: `图片无法解码（内容与 ${mediaType} 不符）`,
    });
    return { diagnostics };
  }

  return {
    image: {
      mediaType,
      contentDigest: await digestOf(bytes),
      dataBase64: toBase64(bytes),
    },
  };
}

/** 由 assetId 与类型得到 `assets/<id>.png|.jpg`（**id 要做 URI 编码**）。 */
export function packagePathFor(
  assetId: string, mediaType: "image/png" | "image/jpeg",
): string {
  const extension = mediaType === "image/png" ? "png" : "jpg";
  return `assets/${encodeURIComponent(assetId)}.${extension}`;
}

/**
 * 37-1：**添加一张图片到工程库**。
 *
 * - `assetId` **trim 后非空且唯一**（重复不覆盖，直接拒绝）；
 * - 路径按 `assets/<encodeURIComponent(id)>.png|.jpg`；
 * - 沿既有 `Asset` 四字段追加；**保原其他资产与库内容**；
 * - **不自动按内容去重**同一张图（明确不做哈希去重框架）。
 */
export function addProjectAsset(
  document: unknown, contents: unknown, assetId: string, image: LocalImage,
): { document: AuthorPackage; contents: ProjectAssetContents }
  | { diagnostics: AssetDiagnostic[] } {
  const trimmed = text(assetId).trim();
  const diagnostics: AssetDiagnostic[] = [];
  if (trimmed === "") {
    diagnostics.push({ where: "assetId", message: "图片 id 不能为空" });
  }
  if (!image || (image.mediaType !== "image/png" && image.mediaType !== "image/jpeg")) {
    diagnostics.push({
      where: "mediaType", message: "图片类型必须是 image/png 或 image/jpeg",
    });
  }
  if (!image?.contentDigest) {
    diagnostics.push({ where: "contentDigest", message: "缺少内容摘要" });
  }
  if (typeof image?.dataBase64 !== "string" || image.dataBase64 === "") {
    diagnostics.push({ where: "dataBase64", message: "缺少图片内容" });
  }

  const doc = asRecord(document);
  if (!doc) {
    return { diagnostics: [{ where: "document", message: "没有可用的工程" }] };
  }
  const assets = asArray(doc.assets);
  if (trimmed !== "" && assets.some((one) => text(asRecord(one)?.assetId) === trimmed)) {
    diagnostics.push({
      where: "assetId", message: `图片 id 已存在：${trimmed}（不会覆盖）`,
    });
  }
  if (diagnostics.length > 0) return { diagnostics };

  const packagePath = packagePathFor(trimmed, image.mediaType);
  const bag = asRecord(contents) ?? {};
  if (bag[packagePath]) {
    return { diagnostics: [{ where: "packagePath",
      message: `包内路径已存在：${packagePath}（不会覆盖）` }] };
  }

  const nextAssets = [...assets, {
    assetId: trimmed,
    mediaType: image.mediaType,
    contentDigest: image.contentDigest,
    packagePath,
  }];
  const nextContents: ProjectAssetContents = {
    ...(bag as ProjectAssetContents),
    [packagePath]: {
      packagePath,
      mediaType: image.mediaType,
      contentDigest: image.contentDigest,
      dataBase64: image.dataBase64,
    },
  };
  const nextDocument = { ...doc, assets: nextAssets } as unknown as AuthorPackage;
  return { document: nextDocument, contents: nextContents };
}

/** 找出引用某个 assetId 的元素 id（**只看 `style.imageAssetId`**）。 */
export function elementsReferencingAsset(
  document: unknown, assetId: string,
): string[] {
  const doc = asRecord(document);
  const presentation = asRecord(doc?.presentation);
  const found: string[] = [];
  for (const one of asArray(presentation?.elements)) {
    const element = asRecord(one);
    const style = asRecord(element?.style);
    if (text(style?.imageAssetId) === assetId) {
      found.push(text(element?.id));
    }
  }
  // R122 第 3 步③：**物料牌面**也引用素材——只扫布局会让「仅被牌面引用」
  // 的图片被删掉。复用同一个引用收集函数，不另写扫描。
  for (const reference of collectMaterialAssetReferences(doc, assetId)) {
    found.push(`${reference.definitionId}/${reference.formId}/${reference.faceId}`);
  }
  return found;
}

/**
 * 37-1：**从工程库删除一张图片**。
 *
 * - 条目必须存在；
 * - **被 `style.imageAssetId` 引用时拒绝**，并列出 `elementId`；
 * - **共享路径的最后一个 asset 引用消失才删内容**；
 * - **未知 style / 绑定原样保持**（只扫描本片正式定义的 `imageAssetId`）。
 */
/**
 * EC-NEXT-37：**为缺内容的条目补齐字节**。
 *
 * 语义约束（照 37-3「不以自动下载代替补齐」）：
 * - 条目必须**已声明**（有 `assetId` 与 `packagePath`）；
 * - 传入的图片**类型必须与声明一致**、**摘要必须与声明一致**——
 *   不一致就拒绝，**不覆盖声明、不改 identity/metadata**；
 * - 成功**只补内容**，`document` 原样返回（声明不变）。
 */
export function fillProjectAssetContents(
  document: unknown, contents: unknown, assetId: string, image: LocalImage,
): { contents: ProjectAssetContents } | { diagnostics: AssetDiagnostic[] } {
  const doc = asRecord(document);
  if (!doc) {
    return { diagnostics: [{ where: "document", message: "没有可用的工程" }] };
  }
  const trimmed = text(assetId).trim();
  const declared = asArray(doc.assets).find(
    (one) => text(asRecord(one)?.assetId) === trimmed);
  if (!declared) {
    return { diagnostics: [{ where: "assetId",
      message: `工程里没有这个图片声明：${trimmed || "（空）"}` }] };
  }
  const asset = asRecord(declared) as Loose;
  const packagePath = text(asset.packagePath);
  const mediaType = text(asset.mediaType);
  const contentDigest = text(asset.contentDigest);

  if (image.mediaType !== mediaType) {
    return { diagnostics: [{ where: "mediaType",
      message: `选择的文件类型是 ${image.mediaType}，声明要求 ${mediaType}` }] };
  }
  if (image.contentDigest !== contentDigest) {
    return { diagnostics: [{ where: "contentDigest",
      message: `文件摘要与声明不符：声明 ${contentDigest}，文件 ${image.contentDigest}` }] };
  }

  const bag = { ...(asRecord(contents) ?? {}) } as ProjectAssetContents;
  bag[packagePath] = {
    packagePath,
    mediaType: image.mediaType,
    contentDigest: image.contentDigest,
    dataBase64: image.dataBase64,
  };
  return { contents: bag };
}

export function removeProjectAsset(
  document: unknown, contents: unknown, assetId: string,
): { document: AuthorPackage; contents: ProjectAssetContents }
  | { diagnostics: AssetDiagnostic[] } {
  const doc = asRecord(document);
  if (!doc) {
    return { diagnostics: [{ where: "document", message: "没有可用的工程" }] };
  }
  const assets = asArray(doc.assets);
  const target = assets.find(
    (one) => text(asRecord(one)?.assetId) === text(assetId).trim());
  if (!target) {
    return { diagnostics: [{ where: "assetId",
      message: `图片不存在：${text(assetId)}` }] };
  }

  const referencing = elementsReferencingAsset(doc, text(assetId).trim());
  if (referencing.length > 0) {
    return { diagnostics: [{ where: "assetId",
      message: `图片正被使用，不能删除：${referencing.join("、")}` }] };
  }

  const nextAssets = assets.filter((one) => one !== target);
  const targetPath = text(asRecord(target)?.packagePath);
  // **共享路径的最后一个 asset 引用消失才删内容**
  const stillUsed = nextAssets.some(
    (one) => text(asRecord(one)?.packagePath) === targetPath);
  const bag = { ...(asRecord(contents) ?? {}) } as ProjectAssetContents;
  if (!stillUsed && targetPath !== "") delete bag[targetPath];

  const nextDocument = { ...doc, assets: nextAssets } as unknown as AuthorPackage;
  return { document: nextDocument, contents: bag };
}
