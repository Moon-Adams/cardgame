/**
 * EC-NEXT-08 08-1：工程文件的**浏览器侧**读入与写出（单文件作者 JSON）。
 *
 * **本模块只做纯解析/序列化，不接触 Node API。**
 *
 * QA-EC08-FILE01 订正：原实现直接 `import node:fs` 并从 project-model 总入口
 * 取 `buildValidator`，页面静态模块一加载就因缺少 Node 模块而整段脚本失败。
 * 现在 **schema 校验移到本地服务**（`POST /api/validate-project`），
 * 本模块只负责「这串文本是不是一个对象 + 有没有可识别的 schemaVersion」。
 *
 * 因此 `readProjectFile` 通过**不代表**结构合法——调用方必须再走服务校验，
 * 只有服务返回 `valid: true` 才换包。函数返回值里用 `needsSchemaCheck` 明确标注这一点。
 */

/** 文件层诊断：与表单诊断同形（`where` + `message`），便于页面统一显示。 */
import * as projectAssets from "./projectAssets.ts";
import * as presentationForm from "./presentationForm.ts";
import * as materialAppearanceForm from "./materialAppearanceForm.ts";

export interface ProjectFileDiagnostic {
  where: string;
  message: string;
}

/** 解析通过但**尚未做 schema 校验**的候选（调用方必须再请求服务校验）。 */
export interface ProjectFileCandidate {
  document: Record<string, unknown>;
  /** 恒为 `true`：提醒调用方这一步只完成了 JSON 解析与版本存在性检查。 */
  needsSchemaCheck: true;
  /**
   * 37-3：文件容器里的图片内容。
   *
   * **原作者 JSON 路径不带这个键**（旧形状保持），只有
   * `format = "cardgame-project"` 的容器才填。
   */
  assetContents?: projectAssets.ProjectAssetContents;
}

export type ReadProjectFileResult =
  | { candidate: ProjectFileCandidate; diagnostics: [] }
  | { candidate: null; diagnostics: ProjectFileDiagnostic[] };

/** 文件容器的格式标识与版本（照 `editor-project-file/1.0.0` 契约）。 */
export const PROJECT_FILE_FORMAT = "cardgame-project";
export const PROJECT_FILE_FORMAT_VERSION = "1.0.0";

/**
 * 37-3：**认出文件容器**（`format` + `formatVersion` + `document` + `files`）。
 *
 * 返回 `null` 表示"这不是容器，按原作者 JSON 处理"。
 * **纯读取只检查结构**：base64/摘要/解码由 `validateProjectAssetContents` 负责。
 */
function readProjectContainer(text: string): ReadProjectFileResult | null {
  const trimmed = typeof text === "string" ? text.trim() : "";
  if (!trimmed) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return null;                      // 不是 JSON：交给原路径报错
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return null;
  const record = parsed as Record<string, unknown>;
  if (record.format !== PROJECT_FILE_FORMAT) return null;

  // 从这里起，**这是容器**：结构不对就明确拒绝，不退回作者 JSON 路径
  if (record.formatVersion !== PROJECT_FILE_FORMAT_VERSION) {
    return { candidate: null, diagnostics: [{
      where: "formatVersion",
      message: `不支持的工程文件版本：${JSON.stringify(record.formatVersion)}`
        + `（需要 ${PROJECT_FILE_FORMAT_VERSION}）`,
    }] };
  }
  const document = record.document;
  if (document === null || typeof document !== "object" || Array.isArray(document)) {
    return { candidate: null, diagnostics: [{
      where: "document", message: "工程文件里的 document 必须是对象",
    }] };
  }
  const files = record.files;
  if (!Array.isArray(files)) {
    return { candidate: null, diagnostics: [{
      where: "files", message: "工程文件里的 files 必须是数组",
    }] };
  }

  // R129：**导入时**就校验布局的牌面引用。
  // 原来完整容器里带着「faceId 指向不存在的面」也能导入成功，
  // 坏引用一路带到编译/运行才暴露。这里在**结构校验之后、内容读取之前**先拦，
  // 只校**引用**；`legacy` 作者 JSON（非容器）仍走原路径，可修入口保持不变。
  // R130：导入也是**整包出口**，坏显示条件同样不允许进（完整容器原来能带坏条件进来）
  const importRefProblems = presentationForm.validatePresentationBindings(
    (document as Record<string, unknown>).presentation,
    JSON.stringify(document),
  );
  if (importRefProblems.length > 0) {
    const first = importRefProblems[0]!;
    return { candidate: null, diagnostics: [{ where: first.where,
      message: `工程文件里的布局配置有问题，不能导入：${first.message}` }] };
  }

  const contents: projectAssets.ProjectAssetContents = {};
  const diagnostics: ProjectFileDiagnostic[] = [];
  files.forEach((one, index) => {
    const file = (one && typeof one === "object" && !Array.isArray(one))
      ? (one as Record<string, unknown>) : null;
    if (!file) {
      diagnostics.push({ where: `files[${index}]`, message: "必须是对象" });
      return;
    }
    const packagePath = typeof file.packagePath === "string" ? file.packagePath : "";
    const mediaType = file.mediaType;
    const contentDigest = typeof file.contentDigest === "string" ? file.contentDigest : "";
    const dataBase64 = typeof file.dataBase64 === "string" ? file.dataBase64 : "";
    if (packagePath === "") {
      diagnostics.push({ where: `files[${index}].packagePath`, message: "必须是非空字符串" });
      return;
    }
    if (mediaType !== "image/png" && mediaType !== "image/jpeg") {
      diagnostics.push({ where: `files[${index}].mediaType`,
        message: "必须是 image/png 或 image/jpeg" });
      return;
    }
    if (contentDigest === "" || dataBase64 === "") {
      diagnostics.push({ where: `files[${index}]`,
        message: "contentDigest 与 dataBase64 都必须非空" });
      return;
    }
    if (contents[packagePath]) {
      diagnostics.push({ where: `files[${index}].packagePath`,
        message: `包内路径重复：${packagePath}` });
      return;
    }
    contents[packagePath] = { packagePath, mediaType, contentDigest, dataBase64 };
  });

  if (diagnostics.length > 0) return { candidate: null, diagnostics };
  return {
    candidate: {
      document: document as Record<string, unknown>,
      needsSchemaCheck: true,
      assetContents: contents,
    },
    diagnostics: [],
  };
}

/**
 * 37-3：**异步校验图片内容**是否与声明一致。
 *
 * 核 base64 可解、摘要匹配、PNG/JPEG 能解码、路径唯一、以及
 * `document.assets` 与本片正式定义的 `style.imageAssetId` 引用一致。
 * **未通过不得激活**（由调用方把握）。
 */
export async function validateProjectAssetContents(
  document: unknown,
  contents: unknown,
  // ASSET02：解码器可注入（默认真实浏览器实现）；单测环境没有 DOM 解码器时可传桩
  decode: projectAssets.ImageDecoder = projectAssets.browserImageDecoder,
): Promise<ProjectFileDiagnostic[]> {
  const diagnostics: ProjectFileDiagnostic[] = [];
  const bag = (contents && typeof contents === "object" && !Array.isArray(contents))
    ? (contents as projectAssets.ProjectAssetContents) : {};
  const doc = (document && typeof document === "object" && !Array.isArray(document))
    ? (document as Record<string, unknown>) : null;
  if (!doc) return [{ where: "document", message: "document 必须是对象" }];

  // ① 声明与实际内容一一对应
  const declaredAssets = Array.isArray(doc.assets) ? doc.assets : [];
  const declaredPaths = new Set<string>();
  for (const one of declaredAssets) {
    const asset = (one && typeof one === "object" && !Array.isArray(one))
      ? (one as Record<string, unknown>) : null;
    const assetId = typeof asset?.assetId === "string" ? asset.assetId : "";
    const packagePath = typeof asset?.packagePath === "string" ? asset.packagePath : "";
    if (assetId === "" || packagePath === "") {
      diagnostics.push({ where: "assets", message: "资产声明缺少 assetId 或 packagePath" });
      continue;
    }
    declaredPaths.add(packagePath);
    const file = bag[packagePath];
    if (!file) {
      diagnostics.push({ where: `assets[${assetId}]`,
        message: `缺少图片内容：${packagePath}` });
      continue;
    }
    const digest = typeof asset?.contentDigest === "string" ? asset.contentDigest : "";
    if (digest !== file.contentDigest) {
      diagnostics.push({ where: `assets[${assetId}].contentDigest`,
        message: `摘要与内容不一致：声明 ${digest}，实际 ${file.contentDigest}` });
    }
    const mediaType = asset?.mediaType;
    if (mediaType !== file.mediaType) {
      diagnostics.push({ where: `assets[${assetId}].mediaType`,
        message: `类型与内容不一致：声明 ${String(mediaType)}，实际 ${file.mediaType}` });
    }
  }

  // ② 内容里多出来的路径（没有声明的）
  for (const path of Object.keys(bag)) {
    if (!declaredPaths.has(path)) {
      diagnostics.push({ where: `files[${path}]`, message: "内容没有对应的资产声明" });
    }
  }

  // ②b R122 第 3 步④：**牌面引用的图片必须已声明**。
  // 原来只核 `doc.assets` 与内容的一一对应，牌面里写了个没声明的 id 时**无诊断**。
  // 复用 `validateMaterialAppearance`（与 readiness/build/apply 同一入口）。
  const definitions = Array.isArray(doc.definitions) ? doc.definitions : [];
  for (const one of definitions) {
    const definition = (one && typeof one === "object" && !Array.isArray(one))
      ? (one as Record<string, unknown>) : null;
    if (!definition || definition.kind !== "material") continue;
    const id = typeof definition.id === "string" ? definition.id : "";
    const body = (definition.body && typeof definition.body === "object"
      && !Array.isArray(definition.body))
      ? (definition.body as Record<string, unknown>) : null;
    if (!body || !Object.prototype.hasOwnProperty.call(body, "appearance")) continue;
    for (const problem of materialAppearanceForm.validateMaterialAppearance(
      body.appearance, declaredAssets, `definitions[${id}].body.appearance`)) {
      diagnostics.push({ where: problem.where, message: problem.message });
    }
  }

  // ③ 每条内容：base64、摘要、解码
  for (const [path, file] of Object.entries(bag)) {
    let bytes: Uint8Array;
    try {
      bytes = Uint8Array.from(atob(file.dataBase64), (one) => one.charCodeAt(0));
    } catch {
      diagnostics.push({ where: `files[${path}].dataBase64`,
        message: "base64 无法解码" });
      continue;
    }
    if (bytes.length === 0) {
      diagnostics.push({ where: `files[${path}].dataBase64`, message: "内容为空" });
      continue;
    }
    const bySignature = projectAssets.mediaTypeOfBytes(bytes);
    if (!bySignature) {
      diagnostics.push({ where: `files[${path}]`,
        message: "内容不是 PNG 或 JPEG" });
      continue;
    }
    if (bySignature !== file.mediaType) {
      diagnostics.push({ where: `files[${path}].mediaType`,
        message: `声明的类型是 ${file.mediaType}，实际内容像是 ${bySignature}` });
      continue;
    }
    // ASSET02：**必须真实解码**，不能只看签名——否则 8 字节 PNG 头也能「激活」
    const decoded = await decode(bytes, bySignature);
    if (!decoded) {
      diagnostics.push({
        where: `files[${path}]`,
        message: "图片无法解码（签名对但内容损坏）",
      });
      continue;
    }
    const actual = await digestOfBytes(bytes);
    if (actual !== file.contentDigest) {
      diagnostics.push({ where: `files[${path}].contentDigest`,
        message: `摘要不符：声明 ${file.contentDigest}，实际 ${actual}` });
    }
  }

  // ④ 本片正式定义的引用：`style.imageAssetId` 必须指向存在的声明
  const assetIds = new Set(declaredAssets.map((one) => {
    const asset = (one && typeof one === "object" && !Array.isArray(one))
      ? (one as Record<string, unknown>) : null;
    return typeof asset?.assetId === "string" ? asset.assetId : "";
  }));
  const presentation = (doc.presentation && typeof doc.presentation === "object")
    ? (doc.presentation as Record<string, unknown>) : null;
  for (const one of Array.isArray(presentation?.elements) ? presentation!.elements as unknown[] : []) {
    const element = (one && typeof one === "object" && !Array.isArray(one))
      ? (one as Record<string, unknown>) : null;
    const style = (element?.style && typeof element.style === "object")
      ? (element.style as Record<string, unknown>) : null;
    const ref = typeof style?.imageAssetId === "string" ? style.imageAssetId : "";
    if (ref !== "" && !assetIds.has(ref)) {
      diagnostics.push({ where: `elements[${String(element?.id)}].style.imageAssetId`,
        message: `引用了不存在的图片：${ref}` });
    }
  }

  return diagnostics;
}

/** 字节 → `sha256:<hex>`（与 `projectAssets` 同格式）。 */
async function digestOfBytes(bytes: Uint8Array): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  const view = new Uint8Array(hash);
  let hex = "";
  for (const one of view) hex += one.toString(16).padStart(2, "0");
  return `sha256:${hex}`;
}

/**
 * 解析一份工程文件文本。
 *
 * 只做浏览器可完成的部分：非空 → JSON → 顶层是对象 → `schemaVersion` 是非空字符串。
 * **不做**结构/契约校验（那是服务端 `POST /api/validate-project` 的职责）。
 */
export function readProjectFile(text: string): ReadProjectFileResult {
  const container = readProjectContainer(text);
  if (container) return container;
  const trimmed = typeof text === "string" ? text.trim() : "";
  if (!trimmed) {
    return { candidate: null, diagnostics: [
      { where: "file", message: "工程文件是空的" },
    ] };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch (error) {
    return { candidate: null, diagnostics: [
      { where: "file", message: `不是合法 JSON：${(error as Error).message}` },
    ] };
  }

  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { candidate: null, diagnostics: [
      { where: "file", message: "工程文件顶层必须是对象" },
    ] };
  }

  const document = parsed as Record<string, unknown>;

  // **显式要求文件自己的版本**；不默认成当前候选，也不在此判断是否受支持
  const declared = document.schemaVersion;
  if (typeof declared !== "string" || declared.length === 0) {
    return { candidate: null, diagnostics: [
      { where: "schemaVersion", message: "缺少 schemaVersion，无法确定契约版本" },
    ] };
  }

  // 未知字段**原样保留**在候选里：契约禁止的字段由服务端校验拒绝，不在这里静默删
  return { candidate: { document, needsSchemaCheck: true }, diagnostics: [] };
}

/**
 * 写出工程文件文本。
 *
 * `documentText` 是**已应用**配置的 JSON 文本（`PageState.document`）。
 * 只做规范化缩进；若不是合法 JSON 则原样返回
 * （不让导出悄悄改变内容）。
 */
export function writeProjectFile(documentText: string): string {
  const text = typeof documentText === "string" ? documentText : "";
  try {
    const parsed = JSON.parse(text) as unknown;
    return `${JSON.stringify(parsed, null, 2)}\n`;
  } catch {
    return text;
  }
}

/** 供页面判断「这份文本能否被导出」（不合法时不应触发下载）。 */
/**
 * 导出为**原作者 JSON**（没有素材时的路径，签名与语义都与以前相同）。
 *
 * 需要带素材时用 `exportContainerText`。
 */
export function exportDocumentText(document: string): string {
  return writeProjectFile(document);
}

export function isWritableProjectText(documentText: string): boolean {
  try {
    JSON.parse(documentText);
    return true;
  } catch {
    return false;
  }
}

/** 建议的文件名：`<packageId>-r<revision>.json`，缺失字段退回 `author-package.json`。 */
export function suggestedFileName(documentText: string): string {
  try {
    const parsed = JSON.parse(documentText) as {
      packageId?: unknown; revision?: unknown;
    };
    const id = typeof parsed.packageId === "string" && parsed.packageId.length > 0
      ? parsed.packageId
      : "author-package";
    const rev = typeof parsed.revision === "number"
      ? `-r${parsed.revision}`
      : "";
    return `${id}${rev}.json`;
  } catch {
    return "author-package.json";
  }
}

/**
 * 从**已应用**文档取导出文本。
 *
 * `PageState.document` 本身就是 `AuthorSession.exportDocument()` 产出的 **JSON 文本**，
 * 所以这里**只做规范化**，不再构造 `AuthorSession` —— 把文本再塞进 session
 * 会得到"字符串包的字符串"（round167 已修的双层包装问题）。
 */
/**
 * 37-3：导出工程文本。
 *
 * - **没有素材**：仍生成**原作者 JSON**（与以前逐字节同形）；
 * - **有素材**：要求 `document.assets` 与内容**一一对应且摘要/类型匹配**，
 *   生成 `cardgame-project` 文件容器，**保持原 author 的 schemaVersion/packageId/revision
 *   与原图字节**；
 * - 内容不齐或对不上时**返回诊断**，不悄悄导出半个包。
 */
export function exportContainerText(
  document: string,
  assetContents?: projectAssets.ProjectAssetContents,
): string | { diagnostics: ProjectFileDiagnostic[] } {
  const bag = assetContents ?? {};
  // ASSET03：**不能只看内容库是否为空**——有资产声明但没内容时，
  // 沿旧作者导出会静默产出"引用型 JSON"，看起来成功其实缺素材。
  const declaredCount = (() => {
    try {
      const parsed = JSON.parse(typeof document === "string" ? document : "");
      const assets = (parsed && typeof parsed === "object")
        ? (parsed as Record<string, unknown>).assets : undefined;
      return Array.isArray(assets) ? assets.length : 0;
    } catch { return 0; }
  })();
  // R129：**在早返之前**先校验布局的牌面引用。
  //
  // 原来「无资产声明 + 内容库为空」会直接 `writeProjectFile(document)` 返回，
  // 于是含**坏引用**的工程也能"成功导出"——作者拿到一份看似正常的包，
  // 重导入或运行才发现引用悬空。这里先拦，且只校**引用**。
  const exportRefProblems = (() => {
    try {
      const parsedForRefs = JSON.parse(typeof document === "string" ? document : "");
      if (!parsedForRefs || typeof parsedForRefs !== "object"
          || Array.isArray(parsedForRefs)) return [];
      const presentation = (parsedForRefs as Record<string, unknown>).presentation;
      // R130：导出是**整包出口**，显示条件也要校（坏条件不许导出）
      return presentationForm.validatePresentationBindings(presentation, document);
    } catch { return []; }
  })();
  if (exportRefProblems.length > 0) {
    const first = exportRefProblems[0]!;
    return { diagnostics: [{ where: first.where,
      message: `布局配置有问题，不能导出：${first.message}` }] };
  }

  // **只有声明与内容都为空**才走旧作者路径
  if (declaredCount === 0 && Object.keys(bag).length === 0) {
    return writeProjectFile(document);
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(typeof document === "string" ? document : "");
  } catch (error) {
    return { diagnostics: [{ where: "document",
      message: `不是合法 JSON：${(error as Error).message}` }] };
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { diagnostics: [{ where: "document", message: "工程顶层必须是对象" }] };
  }
  const record = parsed as Record<string, unknown>;
  const declared = Array.isArray(record.assets) ? record.assets : [];
  if (declared.length === 0) {
    // 有内容却没有任何声明：明确拒绝，不猜
    return { diagnostics: [{ where: "assets",
      message: "有图片内容但工程里没有 assets 声明" }] };
  }
  if (declared.length > 0 && Object.keys(bag).length === 0) {
    // ASSET03：**有声明但完全没有内容**——逐资产给诊断，让作者知道要补哪些
    return { diagnostics: declared.map((one) => {
      const asset = (one && typeof one === "object" && !Array.isArray(one))
        ? (one as Record<string, unknown>) : null;
      const assetId = typeof asset?.assetId === "string" ? asset.assetId : "";
      return { where: `assets[${assetId}]`,
        message: `缺少图片内容：${String(asset?.packagePath ?? "")}` };
    }) };
  }

  const diagnostics: ProjectFileDiagnostic[] = [];
  const files: projectAssets.ProjectAssetFile[] = [];
  for (const one of declared) {
    const asset = (one && typeof one === "object" && !Array.isArray(one))
      ? (one as Record<string, unknown>) : null;
    const assetId = typeof asset?.assetId === "string" ? asset.assetId : "";
    const packagePath = typeof asset?.packagePath === "string" ? asset.packagePath : "";
    const mediaType = asset?.mediaType;
    const contentDigest = typeof asset?.contentDigest === "string" ? asset.contentDigest : "";
    const file = bag[packagePath];
    if (!file) {
      diagnostics.push({ where: `assets[${assetId}]`,
        message: `缺少图片内容：${packagePath}` });
      continue;
    }
    if (file.mediaType !== mediaType) {
      diagnostics.push({ where: `assets[${assetId}].mediaType`,
        message: `声明 ${String(mediaType)} 与内容 ${file.mediaType} 不一致` });
      continue;
    }
    if (file.contentDigest !== contentDigest) {
      diagnostics.push({ where: `assets[${assetId}].contentDigest`,
        message: `声明 ${contentDigest} 与内容 ${file.contentDigest} 不一致` });
      continue;
    }
    // ASSET04：**共享 packagePath 只输出一次**（两个 assetId 可指向同一文件），
    // 否则导出的容器自己读不回来（读取侧按路径唯一）
    if (!files.some((one) => one.packagePath === packagePath)) files.push(file);
  }
  if (diagnostics.length > 0) return { diagnostics };

  // 内容里多出来的路径同样拒绝（不允许导出未声明的字节）
  for (const path of Object.keys(bag)) {
    if (!files.some((one) => one.packagePath === path)) {
      diagnostics.push({ where: `files[${path}]`, message: "内容没有对应的资产声明" });
    }
  }
  if (diagnostics.length > 0) return { diagnostics };

  const container = {
    format: PROJECT_FILE_FORMAT,
    formatVersion: PROJECT_FILE_FORMAT_VERSION,
    // **原 document 原样放进容器**：保 schemaVersion/packageId/revision 与图字节
    document: record,
    files: files.map((one) => ({
      packagePath: one.packagePath,
      mediaType: one.mediaType,
      contentDigest: one.contentDigest,
      dataBase64: one.dataBase64,
    })),
  };
  return JSON.stringify(container, null, 2);
}
