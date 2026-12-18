// 通过 JS 桥做端到端验证（round129）——这才是页面实际走的路径。
//
// 断言：compileAuthorPackage(package, {inputSequence}) 能拿到 sealedValues 且 after=s2。
import { readFileSync } from "node:fs";
import { compileAuthorPackage } from "../compile_bridge.mjs";

const REF = "reports/codex/TASK-00-15/20261122-round55";
const pkg = JSON.parse(readFileSync(`${REF}/reference-author-package.json`, "utf8"));
const seq = JSON.parse(readFileSync(`${REF}/reference-input-sequence.json`, "utf8"));

const problems = [];

// ① 正常序列
const ok = await compileAuthorPackage(pkg, { flowId: "main", inputSequence: seq });
console.log("ok:", ok.ok, "| after:", ok.run?.after, "| stopReason:", ok.run?.stopReason);
console.log("sealed:", ok.run?.sealed, "| sealedValues:", JSON.stringify(ok.run?.sealedValues));
console.log("inputReplies:", JSON.stringify(ok.run?.inputReplies));
console.log("waitingAt:", ok.run?.waitingAt);

if (ok.ok !== true) problems.push(`运行失败：${ok.error}`);
if (ok.run?.after !== "s2") problems.push(`期望 after=s2，实际 ${ok.run?.after}`);
if (ok.run?.sealed !== true) problems.push(`期望 sealed=true，实际 ${ok.run?.sealed}`);
const expected = JSON.stringify({ p1: { answer: 1 }, p2: { answer: 2 } });
if (JSON.stringify(ok.run?.sealedValues) !== expected) {
  problems.push(`sealedValues 不符：${JSON.stringify(ok.run?.sealedValues)}`);
}
if ((ok.run?.inputReplies ?? []).length !== 2) {
  problems.push(`inputReplies 应为 2 条，实际 ${JSON.stringify(ok.run?.inputReplies)}`);
}

// ② 互斥：inputSequence + turnValues
const clash = await compileAuthorPackage(pkg, {
  flowId: "main", inputSequence: seq, turnValues: [{}],
});
console.log("互斥:", clash.ok, "|", String(clash.error ?? "").slice(0, 60));
if (clash.ok !== false) problems.push("inputSequence + turnValues 应被拒");
if (!String(clash.error ?? "").includes("互斥")) {
  problems.push(`互斥错误信息不符：${clash.error}`);
}

// ③ 仅一人 → 停 s1
const half = await compileAuthorPackage(pkg, { flowId: "main", inputSequence: [seq[0]] });
console.log("仅一人:", half.run?.after, "| waitingAt:", half.run?.waitingAt);
if (half.run?.after !== "s1") problems.push(`仅一人应停 s1，实际 ${half.run?.after}`);
if (half.run?.waitingAt !== 0) problems.push(`仅一人 waitingAt 应为 0，实际 ${half.run?.waitingAt}`);

console.log();
if (problems.length) {
  for (const line of problems) console.log("[FAIL]", line);
  process.exit(1);
}
console.log("PASS: 桥端到端——序列跑通 s2、sealedValues 正确、与 turnValues 互斥、仅一人停 s1");
