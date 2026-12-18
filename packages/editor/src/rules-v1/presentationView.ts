/**
 * EC-NEXT-34 34-3：**布局预览的 DOM 渲染层**。
 *
 * 边界：
 * - 只把**已校验**的几何数值写成 `style`，所有文本走 `textContent`——
 *   **不用作者字符串拼 HTML**（避免把作者输入当标记解析）；
 * - 选元素**按 id**回调，不按数组下标（下标跨载入没有身份意义）；
 * - **同 zIndex 按原数组顺序**绘制，数组顺序本身不改；
 * - 本模块**不写 document**、不提交配置、不碰试玩。
 */
import type { Element, Presentation } from "@cardgame/project-model/rules-v1";
import { DEFAULT_STYLE } from "./presentationStyleForm.ts";

/** 缩放比例（只影响视口，不进导出）。 */
export type Zoom = 0.5 | 1 | 2;

export interface PresentationView {
  /** 重画整块预览。`zoom` 只影响视口显示。 */
  render(
    presentation: Presentation, selectedId: string, zoom: Zoom,
    resolveImage?: ResolveImage,
    // R127：**接口也必须声明第五参**——只改实现而接口仍是四参，
    // 会让 TS 侧的调用检查看不见第五个实参。
    resolveAppearance?: ResolveAppearance,
  ): void;
  /** 拆掉本 view 建的所有节点。 */
  destroy(): void;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function numberOr(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

/**
 * 建预览。`onSelect(elementId)` 在作者点选元素时回调。
 *
 * DOM 结构（全部由代码创建，无 innerHTML）：
 *
 * ```
 * .pv-wrap            （外层，按缩放后尺寸占位）
 *   .pv-canvas        （画布，transform: scale(zoom)，origin 左上）
 *     .pv-el          （每个元素，按几何定位）
 *       .pv-el-label  （id / kind 文本）
 * ```
 */
/** 手势回调（由页面接 35 的换算模块）。 */
/**
 * EC-NEXT-38-2：**图片解析回调**。
 *
 * 传 `assetId` 返回可显示的 URL（通常来自 37 内容库的 ObjectURL），
 * 或 `null` 表示**没有可用图片**（缺内容/缺声明）→ 视图画**具名占位**。
 *
 * 纯几何调用可以省略这个回调；省略时一律按占位处理。
 */
export type ResolveImage = (assetId: string) => { url: string } | null;

/**
 * 40-3 / R127：**外观解析器**（可选第五参）。
 *
 * 传元素的 `binding.appearance`，**成功返回 `{ style }`**；
 * 返回 `null` 表示**解析失败**——此时视图**不画旧的直接 style**，
 * 而是画**具名失效占位**（引用失效不能冒充已解析牌面）。
 *
 * 只有**成员不存在**（未配置）或**明确解除引用**时才回落到元素自己的直接 `style`。
 */
export type ResolveAppearance = (reference: unknown) => { style: unknown } | null;

export interface GestureHandlers {
  /** 元素主体按下：选择并开始移动。 */
  onMoveStart?: (elementId: string, event: PointerEvent) => void;
  /** 右下柄按下：开始改尺寸。 */
  onResizeStart?: (elementId: string, event: PointerEvent) => void;
}

/**
 * 建预览。`onSelect(elementId)` 在作者点选元素时回调；
 * `handlers` 提供 35 的手势接线（可选）。
 */
export function createPresentationView(
  container: { appendChild(node: never): unknown; ownerDocument?: unknown } | null,
  onSelect: (elementId: string) => void,
  handlers?: GestureHandlers,
): PresentationView {
  const doc = (container && (container as { ownerDocument?: Document }).ownerDocument)
    ?? globalThis.document;
  const wrap = doc.createElement("div");
  wrap.className = "pv-wrap";
  const canvas = doc.createElement("div");
  canvas.className = "pv-canvas";
  wrap.appendChild(canvas);
  if (container) (container as unknown as { appendChild(n: unknown): void })
    .appendChild(wrap);

  function clear(node: { firstChild?: unknown; removeChild(n: never): unknown }): void {
    const target = node as unknown as {
      firstChild: unknown; removeChild(n: unknown): void;
    };
    while (target.firstChild) target.removeChild(target.firstChild);
  }

  return {
    render(
      presentation: Presentation, selectedId: string, zoom: Zoom,
      resolveImage?: ResolveImage,
      resolveAppearance?: ResolveAppearance,
    ): void {
      const canvasSize = (presentation as unknown as { canvas?: unknown }).canvas;
      const width = numberOr((canvasSize as { width?: unknown })?.width, 0);
      const height = numberOr((canvasSize as { height?: unknown })?.height, 0);

      // 外层按**缩放后**尺寸占位，避免遮挡相邻区
      wrap.style.width = `${Math.max(0, width * zoom)}px`;
      wrap.style.height = `${Math.max(0, height * zoom)}px`;
      wrap.style.overflow = "hidden";

      // transform-origin 固定左上，缩放只属视口
      canvas.style.position = "relative";
      canvas.style.width = `${Math.max(0, width)}px`;
      canvas.style.height = `${Math.max(0, height)}px`;
      canvas.style.transformOrigin = "left top";
      canvas.style.transform = `scale(${zoom})`;

      clear(canvas as never);
      if (width <= 0 || height <= 0) return;

      const elements = asArray((presentation as unknown as { elements?: unknown })
        .elements) as Element[];
      // **按原数组顺序**绘制；同 zIndex 不重排
      elements.forEach((rawElement, index) => {
        // 40-3（R126 修正）：带 `binding.appearance` 时**构造绘制副本**。
        //
        // 三种状态必须分开（原来把 null 与"解析失败"都当成未配置，会用旧的直接 style
        // **冒充已解析牌面**——这正是 R126 要求改掉的）：
        //   ① 成员**不存在** = 未配置 → 按原直接 style 正常画；
        //   ② 成员是 **null** = **非法** → 具名失效占位；
        //   ③ 成员是对象但解析失败 / 没给解析器 = **失效或待接** → 具名失效占位。
        // 占位**保几何**（id/kind/位置/尺寸不动），只把文字换成具名错误说明；
        // **绝不把解析结果写回元素、不复制素材**。
        const state = (() => {
          const binding = (rawElement as unknown as { binding?: unknown }).binding;
          if (!binding || typeof binding !== "object" || Array.isArray(binding)) {
            return { kind: "plain" as const };
          }
          if (!Object.prototype.hasOwnProperty.call(binding, "appearance")) {
            return { kind: "plain" as const };                 // ① 未配置
          }
          const reference = (binding as { appearance?: unknown }).appearance;
          if (reference === null || reference === undefined) {
            return { kind: "invalid" as const,
              why: "binding.appearance 不能是 null（未配置请删掉该成员）" };
          }
          if (!resolveAppearance) {
            return { kind: "invalid" as const, why: "牌面引用的解析器尚未接上" };
          }
          const resolved = resolveAppearance(reference);
          if (!resolved) {
            return { kind: "invalid" as const, why: "牌面引用失效（目标面不存在或不可解析）" };
          }
          return { kind: "resolved" as const, style: resolved.style };
        })();
        const element = (() => {
          if (state.kind === "plain") return rawElement;
          const base = rawElement as unknown as Record<string, unknown>;
          if (state.kind === "resolved") {
            return { ...base, style: state.style } as unknown as Element;
          }
          // **具名失效占位**：保几何，文字换成明确说明，不画原直接 style 的文字/颜色
          return {
            ...base,
            style: {
              text: `［牌面引用失效：${state.why}］`,
              color: "#b91c1c",
              backgroundColor: "#fee2e2",
              fontSize: 12,
              shape: "rectangle",
            },
            // 占位不带图片引用（避免显示别的面的图）
          } as unknown as Element;
        })();
        const id = text((element as unknown as { id?: unknown }).id);
        const kind = text((element as unknown as { kind?: unknown }).kind);
        const box = doc.createElement("div");
        box.className = "pv-el";
        box.setAttribute("data-element-id", id);
        box.setAttribute("data-index", String(index));
        if (id && id === selectedId) box.setAttribute("data-selected", "1");
        // 只用**数值**写 style；作者文本一律 textContent
        box.style.position = "absolute";
        box.style.left = `${numberOr((element as unknown as { x?: unknown }).x, 0)}px`;
        box.style.top = `${numberOr((element as unknown as { y?: unknown }).y, 0)}px`;
        box.style.width = `${numberOr(
          (element as unknown as { width?: unknown }).width, 0)}px`;
        box.style.height = `${numberOr(
          (element as unknown as { height?: unknown }).height, 0)}px`;
        box.style.zIndex = String(numberOr(
          (element as unknown as { zIndex?: unknown }).zIndex, 0));
        box.style.boxSizing = "border-box";
        box.style.border = id === selectedId ? "2px solid #3b82f6" : "1px solid #94a3b8";

        // R114-5：**与表单同一个缺省来源** —— 缺字段或非法字段都用 DEFAULT_STYLE
        // 做安全展示，已存合法值覆盖；**不借渲染把默认写进 document**。
        const style = (element as unknown as { style?: unknown }).style;
        const styleRecord = (style && typeof style === "object" && !Array.isArray(style))
          ? (style as Record<string, unknown>) : {};
        const hexOnly = (value: unknown) =>
          typeof value === "string" && /^#[0-9a-fA-F]{6}$/.test(value) ? value : "";
        box.style.color = hexOnly(styleRecord.color) || DEFAULT_STYLE.color;
        box.style.backgroundColor =
          hexOnly(styleRecord.backgroundColor) || DEFAULT_STYLE.backgroundColor;
        const fontSizeValue = styleRecord.fontSize;
        box.style.fontSize = (typeof fontSizeValue === "number"
          && Number.isFinite(fontSizeValue) && fontSizeValue > 0)
          // 逻辑像素：外层已有 transform: scale(zoom)，故**随视口整体缩放**
          ? `${fontSizeValue}px`
          : `${DEFAULT_STYLE.fontSize}px`;
        // 形状：只认 ellipse；缺省与非法都走矩形显示
        if (styleRecord.shape === "ellipse") {
          box.style.borderRadius = "50%";
        }
        box.style.overflow = "hidden";

        // R114-5 + EC-NEXT-38-2：**图片在文字下方**
        // 只认本片正式定义的 `style.imageAssetId`；没有解析器就画具名占位。
        const imageRef = typeof styleRecord.imageAssetId === "string"
          ? styleRecord.imageAssetId : "";
        if (imageRef !== "") {
          const resolved = resolveImage ? resolveImage(imageRef) : null;
          if (resolved?.url) {
            const img = doc.createElement("img");
            img.className = "pv-el-image";
            img.alt = imageRef;                     // **作者 id 作替代文本**
            img.src = resolved.url;                 // URL 只在视图里用，**不写包**
            img.style.position = "absolute";
            img.style.inset = "0";
            img.style.width = "100%";
            img.style.height = "100%";
            img.style.objectFit = "contain";        // **contain 不拉伸**
            img.style.pointerEvents = "none";       // **不抢手势**
            box.appendChild(img);
          } else {
            // **缺内容/缺声明：具名占位**，不静默当没图
            const placeholder = doc.createElement("span");
            placeholder.className = "pv-el-image-missing";
            placeholder.textContent = "缺图：" + imageRef;
            placeholder.style.position = "absolute";
            placeholder.style.inset = "0";
            placeholder.style.display = "flex";
            placeholder.style.alignItems = "center";
            placeholder.style.justifyContent = "center";
            placeholder.style.pointerEvents = "none";
            box.appendChild(placeholder);
          }
        }

        // **文字**：独立文本节点、textContent、保换行
        const textValue = typeof styleRecord.text === "string"
          ? styleRecord.text : DEFAULT_STYLE.text;
        if (textValue !== "") {
          const body = doc.createElement("div");
          body.className = "pv-el-text";
          body.style.whiteSpace = "pre-wrap";
          body.style.wordBreak = "break-word";
          body.textContent = textValue;          // **不用 innerHTML**
          box.appendChild(body);
        }

        // **身份**：id/kind 用独立小标签，不以作者文本代替
        const label = doc.createElement("span");
        label.className = "pv-el-label";
        label.textContent = `${id}${kind ? ` · ${kind}` : ""}`;
        box.appendChild(label);

        // 35-2：元素主体按下 → 选择 + 开始移动（capture 由页面设）
        box.addEventListener("pointerdown", (event) => {
          onSelect(id);
          handlers?.onMoveStart?.(id, event);
        });

        // 35-2：**独立右下柄** → 开始改尺寸
        const handle = doc.createElement("span");
        handle.className = "pv-handle";
        handle.setAttribute("data-handle-for", id);
        handle.style.position = "absolute";
        handle.style.right = "0";
        handle.style.bottom = "0";
        handle.style.width = "10px";
        handle.style.height = "10px";
        handle.style.background = "#3b82f6";
        handle.style.cursor = "nwse-resize";
        handle.addEventListener("pointerdown", (event) => {
          // 不要冒泡到主体，否则会同时开始 move
          event.stopPropagation();
          onSelect(id);
          handlers?.onResizeStart?.(id, event);
        });
        box.appendChild(handle);

        canvas.appendChild(box);
      });
    },

    destroy(): void {
      clear(wrap as never);
      const parent = (wrap as unknown as { parentNode?: unknown }).parentNode;
      if (parent) {
        (parent as unknown as { removeChild(n: unknown): void }).removeChild(wrap);
      }
    },
  };
}

/**
 * 绘制顺序（同 zIndex 按原数组顺序）。
 *
 * 供测试与页面复用，**不修改数组**。
 */
export function paintOrder(presentation: Presentation | null): string[] {
  const elements = asArray((presentation as unknown as { elements?: unknown })
    ?.elements) as Element[];
  return elements
    .map((element, index) => ({
      id: text((element as unknown as { id?: unknown }).id),
      zIndex: numberOr((element as unknown as { zIndex?: unknown }).zIndex, 0),
      index,
    }))
    // zIndex 升序；相同 zIndex 保持原数组下标升序（稳定）
    .sort((a, b) => (a.zIndex - b.zIndex) || (a.index - b.index))
    .map((one) => one.id);
}
