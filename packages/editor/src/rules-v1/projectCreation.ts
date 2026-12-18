/**
 * EC-NEXT-17 17-1：**空工程构造**（纯函数，无副作用）。
 *
 * 设计要点（round91 执行计划）：
 * - `packageId` trim 后非空，空值**定位拒绝**；不加新 id 正则、不做跨文件查重；
 * - 输出固定 `schemaVersion`/`semanticVersion` = **"0.2.1"**、`revision` = 1，
 *   `definitions`/`flows`/`queries`/`events`/`invocations` **全为空数组**；
 * - **每次返回新对象**；**不借用 demoPackage 再删除**；
 * - **不暗造** game/player/region，**不造默认 main**；
 * - 仅 `import type` 引用作者类型——浏览器值依赖纯函数，
 *   不从 project-model 总入口带入 Node 模块。
 */

import type { AuthorPackage } from "@cardgame/project-model/rules-v1";

/** 本片新建工程**固定**使用的机器版本（页面须明确显示）。 */
export const NEW_PROJECT_SCHEMA_VERSION = "0.2.1";

/** 定位诊断：与页面其他表单同一形状。 */
export interface ProjectCreationDiagnostic {
  where: string;
  message: string;
}

export interface BuildEmptyProjectResult {
  /** 成功时是新对象；失败为 `null`。 */
  document: AuthorPackage | null;
  diagnostics: ProjectCreationDiagnostic[];
}

export interface BuildEmptyProjectInput {
  packageId: string;
}

/**
 * 构造一个**合法但完全为空**的作者工程。
 *
 * 调用方仍需经 `POST /api/validate-project`（body 为 `{document}`）校验后才激活——
 * 本函数只负责构造，不校验、不落盘。
 */
export function buildEmptyProject(
  input: BuildEmptyProjectInput,
): BuildEmptyProjectResult {
  const packageId = String(input?.packageId ?? "").trim();
  if (!packageId) {
    return {
      document: null,
      diagnostics: [{ where: "packageId", message: "工程 id 不能为空" }],
    };
  }

  // 每次都是新对象（不共享引用、不复用样例）
  const document = {
    schemaVersion: NEW_PROJECT_SCHEMA_VERSION,
    semanticVersion: NEW_PROJECT_SCHEMA_VERSION,
    packageId,
    revision: 1,
    definitions: [],
    flows: [],
    queries: [],
    events: [],
    invocations: [],
  } as unknown as AuthorPackage;

  return { document, diagnostics: [] };
}
