"""Build the collaboration function directory from first-party source definitions."""
from __future__ import annotations

import argparse
from glob import escape
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib.parse import quote

if __package__:
    from .function_catalog_python import extract
else:
    from function_catalog_python import extract

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "cooperation_doc/function-index"
PAGES = CATALOG / "modules"
MARK = "<!-- cardgame-function-index -->"
EXTENSIONS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".html", ".htm", ".ps1"}
IGNORE = {".venv", "node_modules", ".git", "dist", "build", "__pycache__", ".pytest_cache", ".tooling"}
COPIES = {"source", "declared", "changed", "integrated", "observed", "before", "before-publish", "locked", "snapshot", "snapshots"}
LABELS = {
    "python": "现行 Python 内核、编译和服务",
    "packages": "现行编辑器、作者模型及其测试",
    "tools": "开发工具、服务桥和检查入口",
    "tests": "现行 Python 测试",
    "archive": "旧版维护源码和测试",
    "reports": "独立复现、历史工具和证据脚本",
}
PAGE_SIZE = 64
INVENTORY_VERSION = 1


def walk_sources(base):
    for root, dirs, files in os.walk(base):
        folder = Path(root)
        rel = folder.relative_to(ROOT)
        excluded = IGNORE | (COPIES if "reports" in rel.parts else set())
        dirs[:] = sorted(d for d in dirs if d not in excluded and not (folder/d).is_symlink() and not (folder/d).is_junction())
        for name in sorted(files):
            p = folder / name
            if p.suffix.lower() in EXTENSIONS and not p.is_symlink():
                yield p


def source_files():
    for base in LABELS:
        yield from walk_sources(ROOT / base)
    for p in sorted(ROOT.iterdir()):
        if p.is_file() and not p.name.startswith("tmp_") and p.suffix.lower() in EXTENSIONS:
            yield p


def scoped_sources(scopes):
    for scope in scopes:
        directory = scope.is_dir()
        folder = (scope if directory else scope.parent).relative_to(ROOT)
        parts = folder.parts
        if parts and (parts[0] not in LABELS or IGNORE.intersection(parts)):
            continue
        if "reports" in parts and COPIES.intersection(parts[parts.index("reports") + 1:]):
            continue
        if directory:
            yield from walk_sources(scope)
        elif (parts or not scope.name.startswith("tmp_")) and scope.suffix.lower() in EXTENSIONS and scope.is_file():
            yield scope


def load_inventory():
    if not (PAGES / "README.md").is_file():
        return None
    try:
        raw = json.loads((CATALOG / "source-inventory.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict) or raw.get("version") != INVENTORY_VERSION or not isinstance(raw.get("sources"), dict):
        return None
    sources = {}
    for name, has_definitions in raw["sources"].items():
        relative = Path(name)
        if not relative.parts or relative.anchor or ".." in relative.parts or type(has_definitions) is not bool:
            return None
        sources[ROOT / relative] = has_definitions
    return sources


def link(current, target, line=None):
    relative = os.path.relpath(target, current.parent).replace(os.sep, "/")
    return quote(relative, safe="/.-_") + (f"#L{line}" if line else "")


def cell(value):
    text = " ".join(str(value).split()).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return text.replace("\\", "\\\\").replace("|", r"\|").replace("[", r"\[").replace("]", r"\]")


def page_path(source, part=1):
    base = PAGES / source.relative_to(ROOT)
    suffix = "" if part == 1 else f".part-{part:02}"
    return base.with_name(f"{base.name}{suffix}.md")


def get_js(paths):
    args = [shutil.which("node") or "node", str(ROOT / "tools/function_catalog_js.cjs")]
    run = subprocess.run(args, cwd=ROOT, input=json.dumps(paths, ensure_ascii=False), capture_output=True, encoding="utf-8")
    if run.returncode:
        raise RuntimeError(run.stderr.strip() or run.stdout[:300])
    records = json.loads(run.stdout)
    if set(records) != set(paths):
        raise RuntimeError("JS 提取器返回的源文件清单与输入不同")
    return records


def get_ps(paths):
    # Parse, never execute, the repository's historical PowerShell tools.
    code = r"""
    $ErrorActionPreference = 'Stop'
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $files = ConvertFrom-Json $env:CARDGAME_INDEX_PS
    $result = @{}
    foreach ($file in $files) {
        $tokens=$null
        $errors=$null
        $tree=[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path -LiteralPath $file).Path,[ref]$tokens,[ref]$errors)
        if ($errors.Count) { throw $errors[0] }
        $result[$file]=@($tree.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst]},$true) | ForEach-Object {
            $params=if ($_.Parameters) {$_.Parameters} else {$_.Body.ParamBlock.Parameters}
            [PSCustomObject]@{name=$_.Name;line=$_.Extent.StartLineNumber;inputs=(@($params | Where-Object {$_} | ForEach-Object {$_.Extent.Text}) -join ', ');output='';purpose=''}
        })
    }
    ConvertTo-Json -Depth 5 -InputObject $result -Compress
    """
    env = dict(os.environ, CARDGAME_INDEX_PS=json.dumps(paths))
    proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", code], cwd=ROOT, env=env, capture_output=True, encoding="utf-8")
    if proc.returncode:
        raise RuntimeError(proc.stderr)
    return json.loads(proc.stdout)


def render_source(source, rows, annotations):
    total = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    for part in range(1, total + 1):
        path = page_path(source, part)
        title = source.relative_to(ROOT).as_posix()
        content = [MARK, f"# {title}", "", f"[模块目录](README.md) · [源文件]({link(path, source)})"]
        if total > 1:
            content.append(" · ".join(f"[第 {n} 页 L{rows[(n-1)*PAGE_SIZE]['line']}–{rows[min(len(rows), n*PAGE_SIZE)-1]['line']}]({link(path, page_path(source, n))})" for n in range(1, total+1)))
        subset = rows[(part-1)*PAGE_SIZE:part*PAGE_SIZE]
        if subset:
            content.extend(["", "| 函数或声明 | 源码行 | 输入变量及类型 | 返回类型 | 局部变量 | 直接返回名或字段 | 功能 |", "|---|---:|---|---|---|---|---|"])
        else:
            content.extend(["", "本文件没有显式函数定义。"])
        for row in subset:
            name, line = row["name"], row["line"]
            note = annotations.get(name, {})
            inputs = cell(row["inputs"] or "无参数")
            output = cell(note.get("output") or row["output"] or "未声明")
            purpose = cell(note.get("purpose") or row["purpose"] or "见此行定义。")
            variables = cell(row.get("variables") or note.get("variables") or "—")
            returns = cell(row.get("returns") or note.get("returns") or "—")
            content.append(f"| {cell(name)} | [{line}]({link(path, source, line)}) | {inputs} | {output} | {variables} | {returns} | {purpose} |")
        yield path, "\n".join(content) + "\n"


def module_directories(sources):
    dirs = set()
    for p in sources:
        folder = p.parent.relative_to(ROOT)
        dirs.add(folder)
        dirs.update(folder.parents)
    return dirs


def render_navigation(sources, with_definitions, folders=None):
    dirs = module_directories(sources)
    children_by_folder = {}
    for folder in dirs:
        if folder.parts:
            children_by_folder.setdefault(folder.parent, []).append(folder)
    files_by_folder = {}
    for source in sources:
        files_by_folder.setdefault(source.parent.relative_to(ROOT), []).append(source)
    for folder in sorted(dirs if folders is None else dirs & folders):
        path = PAGES / folder / "README.md"
        lines = [MARK, f"# {folder.as_posix() if folder.parts else '源码模块'}", "",
                 f"[全部模块]({link(path, CATALOG/'README.md')})"]
        if folder.parts:
            lines.append(f" · [上级]({link(path, path.parent.parent/'README.md')})")
        children = sorted(children_by_folder.get(folder, ()))
        if children:
            lines += ["", "## 子目录", ""]
            lines.extend(f"- [{d.name}]({link(path, PAGES/d/'README.md')})" for d in children)
        files = sorted(files_by_folder.get(folder, ()))
        if files:
            lines += ["", "## 源文件", ""]
            for p in files:
                target = page_path(p) if p in with_definitions else p
                label = p.name if p in with_definitions else f"{p.name}（无函数，查看源码）"
                lines.append(f"- [{label}]({link(path, target)})")
        yield path, "\n".join(lines) + "\n"


def publish(path, text):
    data = text.encode("utf-8")
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(data)
    temp.replace(path)


def scoped_pages(sources, folders):
    for folder in folders:
        yield PAGES / folder / "README.md"
    for source in sources:
        first = page_path(source)
        yield first
        yield from first.parent.glob(escape(source.name) + ".part-*.md")


def retire_pages(candidates, pages):
    marker = MARK.encode("utf-8")
    for path in candidates:
        if path in pages:
            continue
        try:
            with path.open("rb") as stream:
                generated = stream.read(len(marker)) == marker
        except FileNotFoundError:
            continue
        if generated:
            path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="已变更或删除的源码文件/模块，默认刷新全部")
    args = parser.parse_args()
    filters = [(ROOT / value).resolve() for value in args.paths]
    for p in filters:
        if not p.is_relative_to(ROOT):
            parser.error(f"源码范围超出项目: {p}")
    if ROOT in filters:
        filters = []

    def selected(p):
        return not filters or any(p == scope or p.is_relative_to(scope) for scope in filters)

    previous = load_inventory() if filters else None
    if previous is None:
        all_sources = set(source_files())
        sources = {p for p in all_sources if selected(p)}
        inventory = {p: page_path(p).is_file() for p in all_sources - sources}
        folders = None
        candidates = (
            p for p in PAGES.rglob("*.md")
            if p.name == "README.md" or selected(
                ROOT / p.relative_to(PAGES).parent / p.name[:-3].rsplit(".part-", 1)[0]
            )
        )
    else:
        sources = set(scoped_sources(filters))
        affected = sources | {p for p in previous if selected(p)}
        inventory = {p: status for p, status in previous.items() if p not in affected}
        folders = module_directories(affected)
        candidates = scoped_pages(affected, folders)

    paths = {p: p.relative_to(ROOT).as_posix() for p in sorted(sources)}
    annotations = json.loads((CATALOG/"descriptions.json").read_text(encoding="utf-8-sig"))
    rows_by_path = {}
    pending = list(paths)
    for attempt in range(3):
        signatures = {p: hashlib.sha256(p.read_bytes()).digest() for p in pending}
        js_paths = [paths[p] for p in pending if p.suffix.lower() not in {".py", ".ps1"}]
        others = get_js(js_paths) if js_paths else {}
        ps_paths = [paths[p] for p in pending if p.suffix.lower() == ".ps1"]
        if ps_paths:
            others.update(get_ps(ps_paths))
        for p in pending:
            rows_by_path[p] = extract(p) if p.suffix.lower() == ".py" else others[paths[p]]
        pending = [p for p, h in signatures.items() if hashlib.sha256(p.read_bytes()).digest() != h]
        if not pending:
            break
    if pending:
        raise RuntimeError("提取期间持续变化：" + ", ".join(paths[p] for p in pending))
    pages, count = {}, 0
    for source, rows in rows_by_path.items():
        count += len(rows)
        inventory[source] = bool(rows)
        if rows:
            pages.update(render_source(source, rows, annotations.get(paths[source], {})))
    with_definitions = {p for p, status in inventory.items() if status}
    pages.update(render_navigation(inventory, with_definitions, folders))
    for path, text in pages.items():
        publish(path, text)
    retire_pages(candidates, pages)
    saved = {p.relative_to(ROOT).as_posix(): status for p, status in inventory.items()}
    publish(CATALOG / "source-inventory.json", json.dumps(
        {"version": INVENTORY_VERSION, "sources": saved}, ensure_ascii=False, sort_keys=True, indent=2
    ) + "\n")
    print(f"{len(sources)} 个源文件，{count} 条函数/声明记录；模块导航涵盖 {len(inventory)} 个源文件。")


if __name__ == "__main__":
    main()
