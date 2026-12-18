/**
 * EC-NEXT-37 37-4：**图片库列表视图**。
 *
 * 边界：
 * - 输入 `document.assets`（声明）与 `assetContents`（字节），输出**删除/补齐回调**；
 * - **只创建缩略图 ObjectURL**，**绝不把 URL 写进包**；
 * - 换库/销毁时**释放**已创建的 URL；
 * - **缺内容条目具名显示**，不隐藏、不自动清除。
 */
import type { ProjectAssetContents } from "./projectAssets.ts";

/** 一条要显示的库条目。 */
export interface AssetRow {
  assetId: string;
  mediaType: string;
  packagePath: string;
  /** 有字节 → 缩略图 URL；缺内容 → `null`。 */
  url: string | null;
  /** 缺内容时为 `true`（**具名显示**，不隐藏）。 */
  missing: boolean;
}

/** 视图句柄。 */
export interface AssetLibraryView {
  render(document: unknown, contents: ProjectAssetContents): void;
  destroy(): void;
}

export interface AssetLibraryHandlers {
  /** 作者点「删除」；由调用方决定是否真的移除（可能被引用而拒绝）。 */
  onRemove?: (assetId: string) => void;
  /**
   * EC-NEXT-37：作者点「补齐」——**缺内容**时用来选一个本地文件补上。
   *
   * 视图只负责发起；真正校验类型/摘要由调用方（`fillProjectAssetContents`）负责。
   */
  onFill?: (assetId: string) => void;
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

/**
 * 37-4：创建图片库视图。
 *
 * `container` 是一个空容器（页面侧提供）；视图自己管缩略图 URL 的生命周期。
 */
export function createAssetLibrary(
  container: unknown, handlers: AssetLibraryHandlers = {},
): AssetLibraryView {
  const host = container as { innerHTML?: string; appendChild?: unknown } | null;
  const doc = (host as unknown as { ownerDocument?: Document })?.ownerDocument
    ?? (typeof document !== "undefined" ? document : undefined);
  /** 本次渲染创建的 URL，重绘/销毁时统一释放。 */
  let urls: string[] = [];

  function release(): void {
    for (const one of urls) {
      try { URL.revokeObjectURL(one); } catch { /* 已失效忽略 */ }
    }
    urls = [];
  }

  function render(document_: unknown, contents: ProjectAssetContents): void {
    release();
    if (!doc || !host) return;
    const element = host as unknown as HTMLElement;
    element.innerHTML = "";

    const declared = asArray(asRecord(document_)?.assets);
    if (declared.length === 0) {
      const empty = doc.createElement("div");
      empty.className = "asset-empty";
      empty.textContent = "图片库是空的";
      element.appendChild(empty);
      return;
    }

    for (const one of declared) {
      const asset = asRecord(one);
      const assetId = text(asset?.assetId);
      const packagePath = text(asset?.packagePath);
      const file = contents?.[packagePath];
      const row = doc.createElement("div");
      row.className = "asset-row";
      row.setAttribute("data-asset-id", assetId);

      if (file) {
        // **只为可显示的图片创建 URL**；PNG/JPEG 都交给浏览器
        const bytes = Uint8Array.from(atob(file.dataBase64), (c) => c.charCodeAt(0));
        const url = URL.createObjectURL(new Blob([bytes], { type: file.mediaType }));
        urls.push(url);
        const img = doc.createElement("img");
        img.className = "asset-thumb";
        img.alt = assetId;
        img.src = url;                       // **只在视图里用，不写包**
        img.width = 48;
        img.height = 48;
        row.appendChild(img);
      } else {
        // **缺内容：具名显示**，不隐藏也不自动删
        const missing = doc.createElement("span");
        missing.className = "asset-missing";
        missing.textContent = `缺内容：${assetId}（${packagePath}）`;
        row.appendChild(missing);

        // **补齐入口**：只在缺内容时出现，且不自动去下载
        const fill = doc.createElement("button");
        fill.type = "button";
        fill.className = "asset-fill";
        fill.setAttribute("data-fill-asset", assetId);
        fill.textContent = "补齐";
        fill.addEventListener("click", () => handlers.onFill?.(assetId));
        row.appendChild(fill);
      }

      const label = doc.createElement("span");
      label.className = "asset-label";
      label.textContent = `${assetId} · ${text(asset?.mediaType)}`;
      row.appendChild(label);

      const remove = doc.createElement("button");
      remove.type = "button";
      remove.className = "asset-remove";
      remove.setAttribute("data-remove-asset", assetId);
      remove.textContent = "删除";
      remove.addEventListener("click", () => handlers.onRemove?.(assetId));
      row.appendChild(remove);

      element.appendChild(row);
    }
  }

  return {
    render,
    destroy() {
      release();
      if (host) (host as unknown as HTMLElement).innerHTML = "";
    },
  };
}
