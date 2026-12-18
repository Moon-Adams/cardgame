/**
 * EC-NEXT-02 02-1 · 多区域容量选择适配（编辑器侧）。
 *
 * **只读**作者定义，不改文档、不建草稿：回答两个问题
 * 1. 这个包里有**哪些可编辑的 region**（列表 + 不可编辑原因）；
 * 2. 某个 `definitionId` 是否是**有效选择**（失效 id 不得悄悄落到第一项）。
 *
 * 数值规则不在这里——仍由 `pageState.editRegionMemberCapacity` 负责
 * （非负安全整数、0 有含义、`03`/`+3`/`3.0` 等价、无容量或非法原值不补默认）。
 * 这里只做**定位与可编辑性判断**，所以放在独立文件里，不与被锁的
 * `pageState.ts` / `index.html` 争写权。
 */

export interface CapacityTarget {
  /** 定义 id（region）。 */
  id: string;
  /** 页面显示用的短标签：优先 `label`/`name`，否则回退到 id。 */
  label: string;
  /** 当前是否可编辑（`members` 已存在且是合法非负安全整数）。 */
  editable: boolean;
  /** 已是合法非负安全整数时的当前值。 */
  members?: number;
  /** 不可编辑时的原因（面向作者）。 */
  reason?: string;
}

export interface CapacityTargets {
  targets: CapacityTarget[];
  /**
   * **真实错误**：只含「文档无法解析」这类让整个选择不可信的情况。
   *
   * `diagnostics` 非空时页面的**就绪门**才应阻断编译/运行。
   */
  diagnostics: Array<{ where: string; message: string }>;
  /**
   * **可用性说明**（R74-01）：本区为什么没有可选目标。
   *
   * 这是**导航提示**，不是作者错误——「包里没有 region 定义」完全合法，
   * 只是容量面板不可用。页面据此**禁用本区**，但**不得**阻断编译/运行。
   * 由已解析的结构事实产生（`targets.length === 0`），不靠错误字符串匹配。
   */
  availability?: string;
}

/** region 定义里可能承载容量的位置（沿用既有 `body.capacities.members`）。 */
function membersOf(definition: Record<string, unknown>): unknown {
  const body = (definition.body ?? {}) as Record<string, unknown>;
  const capacities = (body.capacities ?? {}) as Record<string, unknown>;
  return capacities.members;
}

/**
 * 列出文档里所有 region 定义及其可编辑性。
 *
 * 不可编辑的**仍要列出**并说明原因（PLAN 02-1：「可列出已有 region 但不可编辑项须说明原因」）——
 * 让作者看到「有这个区域，但它的 members 缺失/非法」，而不是当成不存在。
 */
export function listCapacityTargets(documentText: string): CapacityTargets {
  const diagnostics: Array<{ where: string; message: string }> = [];
  let parsed: { definitions?: unknown };
  try {
    parsed = JSON.parse(documentText) as { definitions?: unknown };
  } catch {
    return {
      targets: [],
      // 解析失败是**真实错误**：文档不可信，应当阻断
      diagnostics: [{ where: "document", message: "文档不是合法 JSON" }],
    };
  }
  const definitions = Array.isArray(parsed.definitions) ? parsed.definitions : [];
  const targets: CapacityTarget[] = [];
  for (const raw of definitions) {
    if (typeof raw !== "object" || raw === null) continue;
    const definition = raw as Record<string, unknown>;
    if (definition.kind !== "region") continue;
    const id = String(definition.id ?? "");
    if (!id) continue;
    const label = String(
      definition.label ?? definition.name ?? id,
    );
    const members = membersOf(definition);
    if (members === undefined) {
      targets.push({
        id, label, editable: false,
        reason: "该区域没有容量成员数（members 缺失）——本片不补默认值",
      });
      continue;
    }
    if (!Number.isSafeInteger(members) || (members as number) < 0) {
      targets.push({
        id, label, editable: false,
        reason: `容量成员数不是非负安全整数（原值 ${JSON.stringify(members)}）`
          + "——本片不修正非法原值",
      });
      continue;
    }
    targets.push({ id, label, editable: true, members: members as number });
  }
  // **不把「没有 region」当错误**：那是面板不可用，包本身合法。
  // 只有目标存在但全部不可编辑时，才需要把各条原因一并展示（由 target.reason 承担）。
  let availability: string | undefined;
  if (targets.length === 0) {
    availability = "当前包没有可编辑成员容量的区域（文档里没有 region 定义）；包本身合法，可正常编译/运行";
  } else if (targets.every((one) => !one.editable)) {
    // **不是**「没有区域」：区域存在但都不可编辑（缺 members / 原值非法）。
    // 同样只是面板不可用，原因见各条 `reason`。
    availability = "当前包没有可编辑成员容量的区域（region 存在但原因见各区域）";
  }
  return { targets, diagnostics, availability };
}

/**
 * 校验一个 `definitionId` 是否是**有效且可编辑**的容量选择。
 *
 * **失效 id 不落到第一项**：找不到或不可编辑都返回诊断，
 * 由调用方要求作者重新选（PLAN 02-1 明确）。
 */
export function readCapacitySelection(
  documentText: string,
  definitionId: string,
): CapacityTarget | Array<{ where: string; message: string }> {
  const wanted = definitionId.trim();
  if (!wanted) {
    return [{ where: "definitionId", message: "必须显式指定要编辑的区域 id" }];
  }
  const { targets, diagnostics } = listCapacityTargets(documentText);
  if (diagnostics.length > 0 && targets.length === 0) {
    return diagnostics;
  }
  const hit = targets.find((item) => item.id === wanted);
  if (!hit) {
    // 不悄悄落到第一项
    const available = targets.map((item) => item.id).join("、");
    return [{
      where: "definitionId",
      message: `没有区域定义 ${wanted}`
        + (available ? `（可选：${available}）` : ""),
    }];
  }
  if (!hit.editable) {
    return [{
      where: "definitionId",
      message: `${wanted} 当前不可编辑：${hit.reason ?? "原因未知"}`,
    }];
  }
  return hit;
}
