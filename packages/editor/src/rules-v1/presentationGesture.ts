/**
 * EC-NEXT-35 35-1：**画布手势的纯换算**。
 *
 * 设计要点：
 * - 手势只产出**几何候选**，由调用方决定是否写进草稿；本模块**不碰 document**；
 * - 坐标一律用**客户端增量 ÷ 缩放**：
 *   `dx = (clientX - startX) / zoom`——因此**不受页面滚动或画布 offset 影响**
 *   （不读 `offsetLeft`、不读 `scrollTop`）；
 * - `resize` 只改**右下角**（`width`/`height` 增加同样的逻辑增量，左上角不动）；
 * - **不吸附、不夹紧**：负位移就允许为负（`move` 的 x/y 可负）；
 *   `resize` 后的尺寸若不为正，交给 34 的解析约定拒绝；
 * - 起点快照里保留**原 dirty**，便于取消时精确回滚。
 */
import type { Element } from "@cardgame/project-model/rules-v1";

/** 手势模式。 */
export type GestureMode = "move" | "resize";

/** 指针位置（只要客户端坐标，与滚动无关）。 */
export interface PointerPosition {
  clientX: number;
  clientY: number;
}

/** 一组几何候选。 */
export interface GestureGeometry {
  x: number;
  y: number;
  width: number;
  height: number;
  zIndex: number;
}

/**
 * 手势起点快照。
 *
 * `geometry` 是 `pointerdown` 时**元素的值**；`zoom` 是当时视口缩放；
 * `dirty` 是开始前的草稿 dirty（取消时恢复）。
 */
export interface GeometryGestureStart {
  elementId: string;
  mode: GestureMode;
  pointer: PointerPosition;
  zoom: number;
  geometry: GestureGeometry;
  dirty: boolean;
}

function numberOr(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function geometryOf(element: Element): GestureGeometry {
  return {
    x: numberOr((element as unknown as { x?: unknown }).x, 0),
    y: numberOr((element as unknown as { y?: unknown }).y, 0),
    width: numberOr((element as unknown as { width?: unknown }).width, 0),
    height: numberOr((element as unknown as { height?: unknown }).height, 0),
    zIndex: numberOr((element as unknown as { zIndex?: unknown }).zIndex, 0),
  };
}

/**
 * 开始手势。
 *
 * `zoom` 必须是**正有限数**（否则无法换算，直接抛错——这属于调用方 bug，
 * 不该悄悄用 1 掩盖）。
 */
export function beginGeometryGesture(
  element: Element,
  pointer: PointerPosition,
  mode: GestureMode,
  zoom: number,
  dirty: boolean,
): GeometryGestureStart {
  if (!Number.isFinite(zoom) || zoom <= 0) {
    throw new Error(`zoom 必须是正有限数：${zoom}`);
  }
  const id = typeof (element as unknown as { id?: unknown }).id === "string"
    ? String((element as unknown as { id: unknown }).id) : "";
  return {
    elementId: id,
    mode,
    pointer: { clientX: numberOr(pointer?.clientX, 0), clientY: numberOr(pointer?.clientY, 0) },
    zoom,
    geometry: geometryOf(element),
    dirty: Boolean(dirty),
  };
}

/**
 * 更新手势，返回**几何候选**（不落地）。
 *
 * - `move`：x/y 各加逻辑增量（可为负）；
 * - `resize`：width/height 各加逻辑增量（左上角不动）；
 * - `zIndex` 不变。
 */
export function updateGeometryGesture(
  start: GeometryGestureStart,
  pointer: PointerPosition,
): GestureGeometry {
  const zoom = start.zoom;
  // **客户端增量 ÷ 缩放**：与滚动/offset 无关
  const dx = (numberOr(pointer?.clientX, start.pointer.clientX) - start.pointer.clientX)
    / zoom;
  const dy = (numberOr(pointer?.clientY, start.pointer.clientY) - start.pointer.clientY)
    / zoom;
  const base = start.geometry;
  if (start.mode === "resize") {
    return {
      x: base.x,
      y: base.y,
      width: base.width + dx,
      height: base.height + dy,
      zIndex: base.zIndex,
    };
  }
  return {
    x: base.x + dx,
    y: base.y + dy,
    width: base.width,
    height: base.height,
    zIndex: base.zIndex,
  };
}

/** 取消手势：返回**起点几何**与原 dirty（由调用方写回）。 */
export function cancelGeometryGesture(
  start: GeometryGestureStart,
): { geometry: GestureGeometry; dirty: boolean; elementId: string } {
  return {
    geometry: { ...start.geometry },
    dirty: start.dirty,
    elementId: start.elementId,
  };
}

/**
 * 候选是否**可落地**（照 34 的数值约定，不吸附不夹紧）。
 *
 * 只做"能否应用"的判断：x/y 必须有限；width/height 必须**有限且为正**；
 * zIndex 必须是整数。
 */
export function isLandableGeometry(
  geometry: GestureGeometry,
): { ok: true } | { ok: false; where: string; message: string } {
  const finite = (value: unknown) => typeof value === "number" && Number.isFinite(value);
  if (!finite(geometry?.x) || !finite(geometry?.y)) {
    return { ok: false, where: "x/y", message: "坐标必须是有限数" };
  }
  if (!finite(geometry?.width) || !finite(geometry?.height)) {
    return { ok: false, where: "width/height", message: "尺寸必须是有限数" };
  }
  if (geometry.width <= 0 || geometry.height <= 0) {
    return { ok: false, where: "width/height", message: "尺寸必须大于 0" };
  }
  if (!Number.isInteger(geometry?.zIndex)) {
    return { ok: false, where: "zIndex", message: "层次必须是整数" };
  }
  return { ok: true };
}

/**
 * 把几何候选转成**表单原文**（供页面同步数值输入框）。
 *
 * R111-1：坐标与尺寸**直接 `String(value)` 保留有限小数**，
 * **不 `Math.round`**——否则手势回写会把 20.5 变成 21，与规则 04 冲突。
 * `zIndex` 本身是整数，`String` 即为整数文本。
 */
export function geometryToTexts(geometry: GestureGeometry): {
  x: string; y: string; width: string; height: string; zIndex: string;
} {
  return {
    x: String(geometry.x),
    y: String(geometry.y),
    width: String(geometry.width),
    height: String(geometry.height),
    zIndex: String(geometry.zIndex),
  };
}
