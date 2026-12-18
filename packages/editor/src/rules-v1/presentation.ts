/** S07 桌面布局编辑操作（TASK-09）。

画布拖动与坐标/尺寸表单使用同一数据源；元素有 zIndex 层次与 actorVisibility
行动者显示条件（不同玩家按钮可占同坐标并按当前行动者出现）。纯数据层，UI 绑定在
DOM/浏览器验证。
 */
import type { Element, Presentation } from "@cardgame/project-model/rules-v1";

function replaceElement(p: Presentation, id: string, patch: Partial<Element>): Presentation {
  return {
    ...p,
    elements: p.elements.map((e) => (e.id === id ? { ...e, ...patch } : e)),
  };
}

function requireElement(p: Presentation, id: string): Element {
  const el = p.elements.find((e) => e.id === id);
  if (!el) throw new Error(`unknown element ${id}`);
  return el;
}

export function moveElement(p: Presentation, id: string, x: number, y: number): Presentation {
  requireElement(p, id);
  if (!Number.isFinite(x) || !Number.isFinite(y)) throw new Error("x/y must be finite");
  return replaceElement(p, id, { x, y });
}

export function resizeElement(p: Presentation, id: string, width: number, height: number): Presentation {
  requireElement(p, id);
  if (!Number.isFinite(width) || !Number.isFinite(height)) throw new Error("width/height must be finite");
  if (width <= 0 || height <= 0) throw new Error("width/height must be positive");
  return replaceElement(p, id, { width, height });
}

export function setZIndex(p: Presentation, id: string, zIndex: number): Presentation {
  requireElement(p, id);
  if (!Number.isInteger(zIndex)) throw new Error("zIndex must be an integer");
  return replaceElement(p, id, { zIndex });
}

export function setActorVisibility(p: Presentation, id: string, actors: string[]): Presentation {
  requireElement(p, id);
  const av = p.actorVisibility ?? [];
  const others = av.filter((a) => (a as { elementId?: string }).elementId !== id);
  return { ...p, actorVisibility: [...others, { elementId: id, actors }] };
}

/** 按当前行动者过滤可见元素；不同玩家按钮可占同坐标并按行动者出现。 */
export function visibleElementsFor(p: Presentation, actor: string): Element[] {
  const vis = new Map<string, string[]>();
  for (const a of p.actorVisibility ?? []) {
    const rec = a as { elementId?: string; actors?: string[] };
    if (rec.elementId) vis.set(rec.elementId, rec.actors ?? []);
  }
  return p.elements.filter((e) => {
    const actors = vis.get(e.id);
    return actors === undefined || actors.includes(actor);
  });
}
