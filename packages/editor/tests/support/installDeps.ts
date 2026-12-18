/**
 * 测试侧注入：把真实的 Node 实现传给表单。
 *
 * 生产代码不再直接 import `expression.ts`（它顶层读 `node:fs`，浏览器加载不了），
 * 改为由宿主注入。Node 测试在这里注入真实实现——用的是**同一份产品代码**，
 * 不是复制品；浏览器页面则注入 fetch 来的工具目录。
 */
import { loadToolCatalog, validateExpressionGraph } from "@cardgame/project-model/rules-v1";

import { injectFormDeps } from "../../src/rules-v1/conditionForm.ts";
import { injectToolCatalog } from "../../src/rules-v1/pageState.ts";

let installed = false;

/** 幂等安装：多个测试文件各调一次也不会重复。 */
export function installFormDeps(): void {
  if (installed) return;
  injectFormDeps({ loadToolCatalog, validateExpressionGraph });
  injectToolCatalog(loadToolCatalog());
  installed = true;
}

installFormDeps();
