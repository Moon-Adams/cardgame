/**
 * 运行前后区域与物料状态的**纯比较**（R166-65②）。
 *
 * 只认两份**实际映射**：运行前快照与运行后快照。
 * - 缺快照 / 形状非法 → `available: false`，**不拿作者定义去补**；
 * - 只列出**实际发生变化的条目**（默认视图），
 * - **对象字段顺序不算业务变化**，**数组成员顺序有意义**；
 * - **缺字段、null、空数组是三件不同的事**；
 * - 递归比较完整记录（含未知扩展）；不引新依赖、不做通用 diff。
 */

export interface RunRegionRecord {
  members: string[];
  balances: Record<string, unknown>;
}

export interface RunPlacementRecord {
  region: string | null;
  facing: string | null;
}

export interface RunRegionsLike {
  regions: Record<string, RunRegionRecord>;
  placements: Record<string, RunPlacementRecord>;
}

export type ComparisonGroup = "regions" | "placements";

export interface RegionComparisonEntry {
  group: ComparisonGroup;
  key: string;
  beforePresent: boolean;
  afterPresent: boolean;
  before: unknown;
  after: unknown;
  /** 该条目是否真的变了（出现/消失也算变化）。 */
  changed: boolean;
}

export interface RegionComparison {
  /** 两份快照都可用才为 true。 */
  available: boolean;
  entries: RegionComparisonEntry[];
  /** 不可比较或没有变化时的说明；可比且有变化时为空串。 */
  notice: string;
}

/** 一个值是否"存在且是普通对象映射"。 */
function isRecordMap(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * 递归比较两个 JSON 值是否相等。
 *
 * - 对象：**键集合**相同且逐键递归相等（**不看字段顺序**）；
 * - 数组：**长度与逐项顺序**都相同才算相等（**数组成员顺序有意义**）；
 * - 基本值：严格相等（`null` 只等于 `null`）。
 */
export function jsonValuesEqual(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (Array.isArray(left) || Array.isArray(right)) {
    if (!Array.isArray(left) || !Array.isArray(right)) return false;
    if (left.length !== right.length) return false;
    for (let index = 0; index < left.length; index += 1) {
      if (!jsonValuesEqual(left[index], right[index])) return false;
    }
    return true;
  }
  if (isRecordMap(left) || isRecordMap(right)) {
    if (!isRecordMap(left) || !isRecordMap(right)) return false;
    const leftKeys = Object.keys(left);
    const rightKeys = Object.keys(right);
    if (leftKeys.length !== rightKeys.length) return false;
    for (const key of leftKeys) {
      if (!Object.prototype.hasOwnProperty.call(right, key)) return false;
      if (!jsonValuesEqual(left[key], right[key])) return false;
    }
    return true;
  }
  return false;
}

function collectEntries(
  group: ComparisonGroup,
  beforeMap: Record<string, unknown>,
  afterMap: Record<string, unknown>,
): RegionComparisonEntry[] {
  const entries: RegionComparisonEntry[] = [];
  // **先按 before 的原键顺序**，再追加 after 独有的新键。
  for (const key of Object.keys(beforeMap)) {
    const beforePresent = Object.prototype.hasOwnProperty.call(beforeMap, key);
    const afterPresent = Object.prototype.hasOwnProperty.call(afterMap, key);
    const before = beforePresent ? beforeMap[key] : undefined;
    const after = afterPresent ? afterMap[key] : undefined;
    const changed = !beforePresent || !afterPresent || !jsonValuesEqual(before, after);
    entries.push({ group, key, beforePresent, afterPresent, before, after, changed });
  }
  for (const key of Object.keys(afterMap)) {
    if (Object.prototype.hasOwnProperty.call(beforeMap, key)) continue;
    entries.push({
      group, key, beforePresent: false, afterPresent: true,
      before: undefined, after: afterMap[key], changed: true,
    });
  }
  return entries;
}

/**
 * 比较运行前后两份真实快照。
 *
 * `notice` 的三种情况分开说：
 * - `available: false` → 说明缺哪一份（**不能比较**）；
 * - 可比但没有变化 → 「本次运行前后没有变化」；
 * - 可比且有变化 → 空串（由调用方按条目展示）。
 */
/**
 * 一份值是否是**可用的快照**：root 是非数组对象，且 `regions`/`placements`
 * **都是非 null、非数组的对象映射**。
 *
 * 为什么不能只判 root：**空占位 `{}` 与缺子映射不是「空状态」，是「没有可靠数据」**。
 * 把子映射校验失败统一回退成 `{}`，等于把「不知道」说成「确定是空的」——
 * 于是页面会报「没有变化」，而真实情况是**根本没有可比的东西**。
 *
 * 真实的空状态必须**显式**写成 `{ regions: {}, placements: {} }`（两个键都在、都是映射）。
 * 未知的根字段不影响判定（保持兼容）。
 */
function snapshotMaps(value: unknown):
  { regions: Record<string, unknown>; placements: Record<string, unknown> } | null {
  if (!isRecordMap(value)) return null;
  const regions = value.regions;
  const placements = value.placements;
  if (!isRecordMap(regions) || !isRecordMap(placements)) return null;
  return { regions, placements };
}

export function compareRegionSnapshots(
  before: unknown,
  after: unknown,
): RegionComparison {
  const beforeMaps = snapshotMaps(before);
  const afterMaps = snapshotMaps(after);
  if (beforeMaps === null && afterMaps === null) {
    return { available: false, entries: [],
      notice: "缺少运行前与运行后的状态快照，无法对照。" };
  }
  if (beforeMaps === null) {
    return { available: false, entries: [],
      notice: "运行前的状态快照缺失或形状不完整，无法对照。" };
  }
  if (afterMaps === null) {
    return { available: false, entries: [],
      notice: "运行后的状态快照缺失或形状不完整，无法对照。" };
  }

  // 校验通过后**直接取映射**，不再有任何 `: {}` 回退。
  const beforeRegions = beforeMaps.regions;
  const afterRegions = afterMaps.regions;
  const beforePlacements = beforeMaps.placements;
  const afterPlacements = afterMaps.placements;

  const entries = [
    ...collectEntries("regions", beforeRegions, afterRegions),
    ...collectEntries("placements", beforePlacements, afterPlacements),
  ].filter((entry) => entry.changed);

  if (entries.length === 0) {
    return { available: true, entries: [], notice: "本次运行前后没有变化。" };
  }
  return { available: true, entries, notice: "" };
}
