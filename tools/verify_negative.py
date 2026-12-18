"""反向验证助手（round101）。

**要解决的问题：** 我做过 22 轮反向验证，至少 3 次出现假阳性：
- round97：用 `repr()` 的显示结果当文件字节（其实没缺陷）；
- round100：注入代码花括号不匹配 → 检查因**语法崩溃**报红，被当成语义回归；
- round99：注入被另一条路径掩盖，测试抓不到。

这些都是**验证方法失效**，不是产品缺陷。本工具把「注入 → 必须红 → 红的原因要对得上」
固定成流程，并在注入后**先做语法/加载自检**，避免语法错误冒充语义回归。

用法（Python）：

    from tools.verify_negative import expect_red

    with expect_red(
        target="packages/editor/public/index.html",
        old="原文本",
        new="注入后的文本",
        command=["node", "--experimental-strip-types", "--test",
                 "packages/editor/tests/methodDemoReload.test.ts"],
        must_match=r"not ok \\d+ - 容量区",
        label="失败时清掉草稿",
    ):
        ...   # 可选：在此断言期间做别的检查

它会：
1. 注入前先备份，断言 `old` 在文件里**恰好一处**（避免改错地方）；
2. 注入后按文件类型做**语法/加载自检**——语法坏就报 `INVALID` 而不是 `PASS`；
3. 跑命令，要求**退出码非 0**，且输出**匹配 `must_match`**；
4. 无论成败都恢复原文件，并校验恢复后的摘要与备份一致。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class NegativeResult:
    ok: bool
    verdict: str          # "PASS" / "INVALID" / "FAIL"
    detail: str
    exit_code: int | None = None
    output: str = ""


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _syntax_check(path: Path) -> str:
    """注入后的语法/加载自检。返回空串表示通过，否则返回原因。"""
    suffix = path.suffix.lower()

    if suffix in (".ts", ".mts", ".tsx"):
        # 用 Node 的类型剥离实际加载一次模块
        rel = path.relative_to(ROOT).as_posix()
        code = (f"import('./{rel}').then(() => process.stdout.write('LOADED'))"
                .replace("//", "/"))
        done = subprocess.run(
            ["node", "--experimental-strip-types", "--input-type=module",
             "-e", code],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", cwd=str(ROOT))
        if "LOADED" not in (done.stdout or ""):
            return (done.stderr or done.stdout or "")[:300]
        return ""

    if suffix == ".py":
        done = subprocess.run(
            [sys.executable, "-B", "-c",
             f"import py_compile,sys;py_compile.compile(r'{path}', doraise=True)"],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        if done.returncode != 0:
            return (done.stderr or "")[:300]
        return ""

    if suffix in (".html", ".htm"):
        # 内联 module 脚本的语法：抽出 <script type="module"> 交给 node 解析。
        # **必须写临时文件**：脚本上千行，塞进 `-e` 参数会超 Windows 命令行上限
        # （WinError 206），这正是我 round101 没测到的缺陷。
        text = path.read_text(encoding="utf-8")
        match = re.search(r'<script type="module">([\s\S]*?)</script>', text)
        if not match:
            return "找不到内联 module 脚本"
        body = match.group(1)
        import tempfile
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".mjs", delete=False, encoding="utf-8", newline="\n")
        try:
            handle.write(body)
            handle.close()
            done = subprocess.run(
                ["node", handle.name],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", cwd=str(ROOT))
            stderr = done.stderr or ""
            if "SyntaxError" in stderr:
                return stderr[:300]
            return ""
        finally:
            Path(handle.name).unlink(missing_ok=True)

    return ""


@contextmanager
def expect_red(target, old, new, command, must_match, label=""):
    """注入缺陷后必须红，且红的原因要对得上。"""
    path = Path(target)
    if not path.is_absolute():
        path = ROOT / path
    result = NegativeResult(ok=False, verdict="FAIL", detail="")

    if not path.exists():
        result.detail = f"目标不存在：{path}"
        yield result
        return

    # **按原字节备份**：读文本再以 LF 写回会丢掉 CRLF（QA-TOOLS-01）
    original_bytes = path.read_bytes()
    backup_digest = hashlib.sha256(original_bytes).hexdigest()
    original = original_bytes.decode("utf-8")
    occurrences = original.count(old)
    if occurrences != 1:
        result.detail = (f"注入点出现 {occurrences} 次（必须恰好 1 次）："
                         f"{old[:60]!r}")
        yield result
        return

    try:
        # 注入也走字节：保留文件原有换行风格，避免额外扰动
        path.write_bytes(original.replace(old, new, 1).encode("utf-8"))

        # ① 语法/加载自检——坏语法不能冒充语义回归
        syntax_problem = _syntax_check(path)
        if syntax_problem:
            result.verdict = "INVALID"
            result.detail = f"注入后语法/加载失败，本次验证不算数：{syntax_problem}"
            yield result
            return

        # ② 跑命令：必须红
        done = subprocess.run(
            [str(part) for part in command],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", cwd=str(ROOT))
        output = (done.stdout or "") + (done.stderr or "")
        result.exit_code = done.returncode
        result.output = output

        if done.returncode == 0:
            result.detail = "注入缺陷后命令仍成功——没有抓到回归"
            yield result
            return

        # ③ 红的原因要对得上，不能「随便红了」
        if must_match and not re.search(must_match, output):
            result.detail = (f"命令红了但原因不匹配 /{must_match}/，"
                             f"可能是别的问题：{output.strip()[-300:]}")
            yield result
            return

        result.ok = True
        result.verdict = "PASS"
        result.detail = "注入缺陷后按预期报红，且原因匹配"
        yield result
    finally:
        path.write_bytes(original_bytes)
        if _digest(path) != backup_digest:
            # **恢复失败必须让整次验证失败**，不能只打印警告
            result.ok = False
            result.verdict = "FAIL"
            result.detail = (
                f"恢复后摘要不一致，目标文件可能已被改动：{path}"
                f"（期望 {backup_digest[:16]}…，实际 {_digest(path)[:16]}…）")
