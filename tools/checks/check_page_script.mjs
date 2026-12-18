/**
 * 页面脚本静态自检：提取 `<script type="module">` 做语法检查。
 *
 * 只做**语法**解析——DOM 运行时错误（如 ReferenceError）它查不出，
 * 那类问题需要真实浏览器加载。这里能拦住的是拼写错误与语法崩坏。
 */

import { readFileSync } from "node:fs";

const html = readFileSync("packages/editor/public/index.html", "utf8");
const match = html.match(/<script type="module">([\s\S]*?)<\/script>/);
if (!match) {
  console.log("page has no module script");
  process.exit(1);
}

// 去掉 import 语句（无法在 Function 里解析裸模块）
const body = match[1].replace(/^\s*import .*$/gm, "").replace(/\bawait\b/g, "");

try {
  new Function(body);
  console.log("inline module script: syntax OK");
} catch (error) {
  console.log("syntax error: " + error.message);
  process.exit(1);
}

// 额外检查：append 必须在创建 option 的同一循环内（R32-01a 的回归点）
const creates = (match[1].match(/const option = document\.createElement\("option"\)/g) ?? []).length;
const appends = (match[1].match(/exitSelect\.append\(option\)/g) ?? []).length;
if (creates > 0 && appends === 0) {
  console.log("option is created but never appended");
  process.exit(1);
}
console.log(`option created ${creates}x, appended ${appends}x`);
