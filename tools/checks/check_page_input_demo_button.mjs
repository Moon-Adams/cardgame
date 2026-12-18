/**
 * R62-03 页面证据：载入输入示例按钮的静态接线（round148）。
 *
 * **证据范围要诚实**：本探针只做**静态检查**（按钮、回调内容、未引用不存在的函数）。
 * 它**不执行页面脚本、不触发点击**——真实点击证据属于浏览器范围，
 * 由 C 的 R62-06 取得；示例包的形状与可执行性由
 * 历史脚本验证，原件见 reports/codex/TASK-00-15/20261128-round240/source/tools/check_input_demo_package.py。
 */
import { readFileSync } from "node:fs";

const HTML = readFileSync("packages/editor/public/index.html", "utf8");
const problems = [];

// ① 按钮与回调都在
for (const needle of ['id="loadInputDemo"',
                      '$("loadInputDemo")?.addEventListener',
                      "page.inputDemoPackage()"]) {
  if (!HTML.includes(needle)) problems.push(`缺少 ${needle}`);
}

// ② 不得引用不存在的 reset 函数（本片曾误写过 resetConditionDraft）
for (const ghost of ["resetConditionDraft()", "resetInvocationDraft()"]) {
  if (HTML.includes(ghost)) problems.push(`引用了不存在的 ${ghost}`);
}

// ③ 换包必须清 dirty 标志与在飞序号（照 loadMethodDemo 的实际写法）
const start = HTML.indexOf('$("loadInputDemo")?.addEventListener');
const end = HTML.indexOf("});", start);
const block = HTML.slice(start, end);
for (const needle of ["conditionDirty = false", "invocationDirty = false",
                      "editSeq += 1", "runSeq += 1",
                      "resetInputRoundDraft()", "resetFlowDraft()",
                      "resetRegionCapacityDraft()"]) {
  if (!block.includes(needle)) problems.push(`点击回调缺少 ${needle}`);
}

// ④ 回调必须重建 PageState 而不是就地改旧状态
if (!block.includes("page.open(")) {
  problems.push("回调未用 page.open 重建 PageState");
}

console.log("点击回调长度:", block.length, "字符（静态检查范围）");
console.log();
if (problems.length) {
  for (const line of problems) console.log("[FAIL]", line);
  process.exit(1);
}
console.log("PASS（静态）：按钮与回调齐备、未引用不存在的函数、"
  + "换包重建 PageState 并清 dirty/在飞序号");
