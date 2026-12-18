"""Run rules_v1 开发切片检查：python -B tools/rules_v1_checks.py list|run NAME|all。

TASK-00 固定 Python 模块装载、tests/rules_v1 叶目录测试发现、JSON Schema
Draft 2020-12 校验和 TypeScript 类型检查的精确命令与版本。通过只说明对应切片
可运行且能检出有意构造的错误；产品行为验收按程序计划 P0—P8 另取证据。
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
# Python 导入根：python（rules_v1.*）+ tests/rules_v1（共享夹具与测试包）。
PYTHON_PATH = os.pathsep.join(
    str(p) for p in (ROOT / "python", ROOT / "tests" / "rules_v1")
)
TIMEOUT_SECONDS = 120
OUTPUT_TAIL_CHARS = 8000
TSC_JS = ROOT / "node_modules" / "typescript" / "lib" / "tsc.js"
TYPECHECK_SMOKE_DIR = ROOT / "tools" / "typecheck-smoke"
TYPECHECK_VALID_TSCONFIG = TYPECHECK_SMOKE_DIR / "tsconfig.valid.json"
TYPECHECK_INVALID_TSCONFIG = TYPECHECK_SMOKE_DIR / "tsconfig.invalid.json"
EXPECTED_TYPE_ERROR = "TS2322"


def _run(cmd: list[str], cwd: Path, env: dict | None = None, timeout: int = TIMEOUT_SECONDS) -> dict:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            cmd, cwd=str(cwd), env=env, shell=False, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        return {
            "exit_code": completed.returncode,
            "duration_seconds": round(time.monotonic() - started, 6),
            "output": output,
            "output_tail": output[-OUTPUT_TAIL_CHARS:],
            "output_truncated": len(output) > OUTPUT_TAIL_CHARS,
        }
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + (exc.stderr or "")
        return {
            "exit_code": 124, "duration_seconds": round(time.monotonic() - started, 6),
            "output": output, "output_tail": output[-OUTPUT_TAIL_CHARS:],
            "output_truncated": len(output) > OUTPUT_TAIL_CHARS, "timeout": True,
        }
    except OSError as exc:
        return {
            "exit_code": 127, "duration_seconds": round(time.monotonic() - started, 6),
            "output": "", "output_tail": "", "output_truncated": False, "error": str(exc),
        }


def _py_env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = PYTHON_PATH
    return env


def env_block() -> dict:
    node = shutil.which("node")
    result = {
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "node": None,
        "typescript": None,
        "jsonschema": None,
        "schema_draft": "2020-12",
    }
    if node:
        r = _run([node, "--version"], ROOT, timeout=30)
        result["node"] = r["output"].strip() or None
    try:
        from importlib.metadata import PackageNotFoundError, version as _pkg_version  # noqa: PLC0415
        result["jsonschema"] = _pkg_version("jsonschema")
    except (ImportError, PackageNotFoundError):
        pass
    if TSC_JS.is_file():
        r = _run([node, str(TSC_JS), "--version"], ROOT, timeout=60)
        result["typescript"] = (r["output"].strip() or None)
    return result


def slice_module_load() -> dict:
    code = (
        "import json, rules_v1;"
        "print(json.dumps({'machine_version': rules_v1.MACHINE_VERSION,"
        "'schema_version': rules_v1.SCHEMA_VERSION,"
        "'schema_root_exists': rules_v1.SCHEMA_ROOT.is_dir()}))"
    )
    r = _run([sys.executable, "-B", "-c", code], ROOT, env=_py_env())
    scope = "从 python/ 导入根装载 rules_v1 并断言版本与契约根。"
    limitations = "只检查装载与版本，不验证任何业务语义。"
    if r["exit_code"] != 0:
        return {**r, "status": "failed", "scope": scope, "limitations": limitations,
                "error": f"装载失败 exit={r['exit_code']}: {r['output_tail']}"}
    line = next((ln for ln in r["output"].splitlines() if "machine_version" in ln), None)
    if line is None:
        return {**r, "status": "failed", "scope": scope, "limitations": limitations,
                "error": "装载输出未包含 machine_version"}
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        return {**r, "status": "failed", "scope": scope, "limitations": limitations,
                "error": f"无法解析装载输出: {exc}"}
    version_ok = payload.get("machine_version") == "0.1.9"
    schema_ok = payload.get("schema_version") == "0.1.9"
    root_ok = payload.get("schema_root_exists") is True
    ok = version_ok and schema_ok and root_ok
    return {**r, "status": "passed" if ok else "failed",
            "exit_code": 0 if ok else 1,
            "scope": scope, "limitations": limitations,
            "machine_version": payload.get("machine_version"),
            "expected_machine_version": "0.1.9",
            "schema_version": payload.get("schema_version"),
            "expected_schema_version": "0.1.9",
            "schema_root_exists": payload.get("schema_root_exists")}


def slice_tests() -> dict:
    cmd = [sys.executable, "-B", "-m", "unittest", "discover",
           "-s", "tests/rules_v1", "-p", "test_*.py", "-v"]
    r = _run(cmd, ROOT, env=_py_env())
    r["status"] = "passed" if r["exit_code"] == 0 else "failed"
    r["scope"] = "发现并运行 tests/rules_v1 各叶目录的 test_*.py。"
    r["limitations"] = "当前仅 contracts 叶目录；全目录发现验证在 TASK-02 后补齐。"
    return r


def slice_typecheck() -> dict:
    node = shutil.which("node")
    scope = "tsc 对合法样例通过、对有意构造的类型错误命中 TS2322。"
    limitations = "typecheck-smoke 专用 tsconfig（extends 根 tsconfig.base.json，module=ESNext）。"
    base = {"scope": scope, "limitations": limitations}
    if not node or not TSC_JS.is_file():
        return {**base, "status": "error", "exit_code": 127, "duration_seconds": 0.0,
                "output": "", "output_tail": "",
                "error": "node 或 node_modules/typescript 缺失，先执行 npm install。"}
    missing = [str(p.relative_to(ROOT)) for p in (
        TYPECHECK_VALID_TSCONFIG, TYPECHECK_INVALID_TSCONFIG) if not p.is_file()]
    if missing:
        return {**base, "status": "failed", "exit_code": 1, "duration_seconds": 0.0,
                "output": "", "output_tail": "",
                "error": f"缺失 tsconfig: {missing}"}
    valid = _run([node, str(TSC_JS), "--noEmit", "-p", str(TYPECHECK_VALID_TSCONFIG)], ROOT)
    invalid = _run([node, str(TSC_JS), "--noEmit", "-p", str(TYPECHECK_INVALID_TSCONFIG)], ROOT)
    valid_ok = valid["exit_code"] == 0
    invalid_hit = invalid["exit_code"] != 0 and EXPECTED_TYPE_ERROR in invalid["output"]
    ok = valid_ok and invalid_hit
    return {
        **base,
        "status": "passed" if ok else "failed",
        "exit_code": 0 if ok else 1,
        "valid_file": {"exit_code": valid["exit_code"],
                       "output_tail": valid["output_tail"]},
        "invalid_file": {"exit_code": invalid["exit_code"],
                         "output_tail": invalid["output_tail"],
                         "expected_diagnostic": EXPECTED_TYPE_ERROR,
                         "diagnostic_hit": EXPECTED_TYPE_ERROR in invalid["output"]},
    }


def slice_ts_contracts() -> dict:
    node = shutil.which("node")
    if not node:
        return {
            "status": "error", "exit_code": 127, "duration_seconds": 0.0,
            "output": "", "output_tail": "", "scope": "TS 端共享夹具判定。",
            "limitations": "未执行：node 缺失。", "error": "node 未找到。",
        }
    cmd = [node, "--experimental-strip-types", "--test",
           "packages/project-model/tests/contracts.test.ts"]
    r = _run(cmd, ROOT)
    r["status"] = "passed" if r["exit_code"] == 0 else "failed"
    r["scope"] = "TypeScript 端读取与 Python 端相同的共享夹具并取得一致判定。"
    r["limitations"] = "需先在 packages/project-model 执行 npm.cmd install。"
    return r


def slice_ts_typecheck() -> dict:
    node = shutil.which("node")
    if not node or not TSC_JS.is_file():
        return {
            "status": "error", "exit_code": 127, "duration_seconds": 0.0,
            "output": "", "output_tail": "", "scope": "TS 端严格类型检查。",
            "limitations": "未执行：node 或 typescript 缺失。",
            "error": "node 或 node_modules/typescript 缺失，先执行 npm install。",
        }
    cmd = [node, str(TSC_JS), "--noEmit", "-p",
           "packages/project-model/tsconfig.json"]
    r = _run(cmd, ROOT)
    r["status"] = "passed" if r["exit_code"] == 0 else "failed"
    r["scope"] = "packages/project-model/src/rules-v1 的 tsc 严格类型检查。"
    r["limitations"] = "仅覆盖 project-model；editor/player 在后续 Task 接入。"
    return r


PROFILES = {
    "module-load": slice_module_load,
    "tests": slice_tests,
    "typecheck": slice_typecheck,
    "ts-contracts": slice_ts_contracts,
    "ts-typecheck": slice_ts_typecheck,
}


def describe(name: str) -> dict:
    scopes = {
        "module-load": ("装载 rules_v1 模块并核对版本", "不验证业务语义"),
        "tests": ("发现 tests/rules_v1 叶目录测试并运行", "当前仅 contracts 叶目录"),
        "typecheck": ("tsc 类型检查冒烟（正反例）", "需先 npm install typescript"),
        "ts-contracts": ("TS 端共享夹具判定与 Python 端一致", "需先 npm install project-model"),
        "ts-typecheck": ("TS 端规则类型严格检查", "仅 project-model"),
    }
    scope, limitations = scopes[name]
    return {"name": name, "scope": scope, "limitations": limitations}


def run_slice(name: str) -> dict:
    result = PROFILES[name]()
    result["name"] = name
    result["cwd"] = str(ROOT)
    return result


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="action")
    commands.add_parser("list", help="列出固定切片而不运行")
    run = commands.add_parser("run", help="运行单个切片或 all")
    run.add_argument("name")
    try:
        args = parser.parse_args(argv)
    except ValueError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=True))
        return 2
    if args.action == "list":
        print(json.dumps({"checks": [describe(n) for n in PROFILES]},
                         ensure_ascii=True, indent=2))
        return 0
    names = list(PROFILES) if args.name == "all" else [args.name]
    if args.name != "all" and args.name not in PROFILES:
        print(json.dumps({"status": "error", "error": f"unknown slice: {args.name}",
                          "available": list(PROFILES)}, ensure_ascii=True, indent=2))
        return 2
    results = [run_slice(n) for n in names]
    summary = {
        "status": "passed" if all(r["status"] == "passed" for r in results) else "failed",
        "env": env_block(),
        "slices": results,
    }
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0 if summary["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
