/**
 * 方法试玩的最小消费者（round40 QA-EC06-03⑤）。
 *
 * REVIEW 指出：`compile_bridge.d.mts` 没发布 `setup`/`invoke`/`state`
 * 与 `RunSummary.invocations`/`regions`，一个实际导入声明的最小消费者
 * 出现 **3 个类型错误**。开发侧「全量 tsc 通过」没覆盖这种调用形状，
 * 因为它只检查包内文件，不检查外部消费者。
 *
 * 本文件**只做类型检查**（不进 tsc 的 include 也不具备运行意义），
 * 用 `check_consumer_types.mjs` 编译它。
 */

import { compileAuthorPackage } from "./compile_bridge.mjs";
import type { RunInvocation, RunRegions, RunSummary } from "./compile_bridge.mjs";

export async function playOneInvocation(authorPackage: object) {
  const result = await compileAuthorPackage(authorPackage, {
    // 这三个是 round40 补齐的选项：漏发布时这里会报类型错误
    setup: {
      regions: [{ id: "table", members: ["a", "b", "c"], ordered: true }],
    },
    invoke: ["flipB"],
    state: "s1",
  });

  const run: RunSummary | null | undefined = result.run;
  if (!run) return null;

  // 这两个是补齐的返回值字段
  const invocations: RunInvocation[] = run.invocations;
  const regions: RunRegions | Record<string, never> = run.regions;

  const first = invocations[0];
  const facing = "placements" in regions
    ? regions.placements["b"]?.facing
    : undefined;

  return { status: first?.status ?? "", facing: facing ?? null };
}
