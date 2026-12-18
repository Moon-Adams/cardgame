"""从 Python 源码生成函数目录记录。仅读取和解析文本。"""
from __future__ import annotations

import ast
from pathlib import Path
import tokenize


Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def brief(text: str, limit: int = 140) -> str:
    """把长表达式或说明收进一条目录记录。"""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def literal_type(node: ast.expr | None) -> str | None:
    """识别可直接确定类型的语法形态。"""
    if node is None:
        return "None"
    if isinstance(node, ast.Constant):
        return "None" if node.value is None else type(node.value).__name__
    if isinstance(node, (ast.Dict, ast.DictComp)):
        return "dict"
    if isinstance(node, (ast.List, ast.ListComp)):
        return "list"
    if isinstance(node, (ast.Set, ast.SetComp)):
        return "set"
    if isinstance(node, ast.Tuple):
        return "tuple"
    if isinstance(node, ast.JoinedStr):
        return "str"
    if isinstance(node, ast.GeneratorExp):
        return "generator"
    return None


def parameters(args: ast.arguments) -> str:
    """保留签名中的位置、关键字、可变参数和默认值。"""
    def describe(arg: ast.arg, default: ast.expr | None = None, prefix: str = "") -> str:
        kind = ast.unparse(arg.annotation) if arg.annotation else "类型未声明"
        value = "" if default is None else " = " + ast.unparse(default)
        return f"{prefix}{arg.arg}: {kind}{value}"

    positional = args.posonlyargs + args.args
    defaults = [None] * (len(positional) - len(args.defaults)) + args.defaults
    parts = [describe(arg, default) for arg, default in zip(positional, defaults)]
    if args.posonlyargs:
        parts.insert(len(args.posonlyargs), "/")
    if args.vararg:
        parts.append(describe(args.vararg, prefix="*"))
    elif args.kwonlyargs:
        parts.append("*")
    parts.extend(describe(arg, default) for arg, default in zip(args.kwonlyargs, args.kw_defaults))
    if args.kwarg:
        parts.append(describe(args.kwarg, prefix="**"))
    return ", ".join(parts) or "无参数"


def body_nodes(node: Definition):
    """遍历定义本身的实现，嵌套函数与类独立入册。"""
    body = [node.body] if isinstance(node, ast.Lambda) else node.body
    pending = list(reversed(body))
    while pending:
        child = pending.pop()
        yield child
        if isinstance(child, SCOPES):
            continue
        pending.extend(reversed(list(ast.iter_child_nodes(child))))


def local_names(body: list[ast.AST]) -> str:
    """列出函数体直接绑定的名字，按出现顺序去重。"""
    external = set()
    comprehension_targets = set()
    for part in body:
        if isinstance(part, (ast.Global, ast.Nonlocal)):
            external.update(part.names)
        elif isinstance(part, ast.comprehension):
            comprehension_targets.update(ast.walk(part.target))

    names = []
    for part in body:
        if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store):
            if part not in comprehension_targets:
                names.append(part.id)
        elif isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(part.name)
        elif isinstance(part, ast.alias):
            names.append(part.asname or part.name.split(".", 1)[0])
        elif isinstance(part, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and part.name:
            names.append(part.name)
        elif isinstance(part, ast.MatchMapping) and part.rest:
            names.append(part.rest)
    return ", ".join(name for name in dict.fromkeys(names) if name not in external)


def returned_names(node: Definition, body: list[ast.AST]) -> str:
    """列出直接返回的名称、字典字符串键或元组中的具名成员。"""
    if isinstance(node, ast.Lambda):
        values = [node.body]
    else:
        values = [part.value for part in body if isinstance(part, ast.Return)]
    names = []
    for value in values:
        if isinstance(value, ast.Name):
            names.append(value.id)
        elif isinstance(value, ast.Dict):
            names.extend(key.value for key in value.keys
                         if isinstance(key, ast.Constant) and isinstance(key.value, str))
        elif isinstance(value, ast.Tuple):
            names.extend(item.id for item in value.elts if isinstance(item, ast.Name))
    return ", ".join(dict.fromkeys(names))


def result_type(node: Definition, body: list[ast.AST]) -> str:
    """区分返回注解、生成器、协程及能从函数体确定的普通结果。"""
    async_fn = isinstance(node, ast.AsyncFunctionDef)
    annotation = None if isinstance(node, ast.Lambda) else node.returns
    generator = any(isinstance(part, (ast.Yield, ast.YieldFrom)) for part in body)
    if annotation:
        kind = ast.unparse(annotation)
    elif generator:
        kind = "异步生成器（元素类型未声明）" if async_fn else "生成器（元素类型未声明）"
    else:
        if isinstance(node, ast.Lambda):
            values = [node.body]
            final_return = True
        else:
            values = [part.value for part in body if isinstance(part, ast.Return)]
            final_return = isinstance(node.body[-1], ast.Return)
        if not values:
            last = node.body[-1]
            if isinstance(last, ast.Expr) and isinstance(last.value, ast.Constant) and last.value.value is Ellipsis:
                kind = "类型未声明（省略实现）"
            elif isinstance(last, ast.Raise):
                kind = "抛出异常（返回类型未声明）"
            else:
                kind = "正常结束时为 None（无显式返回）"
        else:
            kinds = [literal_type(value) for value in values]
            if None in kinds:
                kind = "类型未声明"
            else:
                if not final_return and "None" not in kinds:
                    kind = "显式返回 " + " | ".join(dict.fromkeys(kinds)) + "（结束路径未推断）"
                else:
                    kind = " | ".join(dict.fromkeys(kinds)) + "（据返回语句）"
    if async_fn and not generator:
        return f"协程，await 结果为 {kind}"
    return kind


def purpose(node: Definition, body: list[ast.AST]) -> str:
    """优先采用原说明，从实现提取有据可查的行为、断言与返回表达式。"""
    if not isinstance(node, ast.Lambda):
        doc = ast.get_docstring(node)
        if doc:
            return brief(doc.split("\n\n", 1)[0], 220)
    else:
        return "计算并返回 " + brief(ast.unparse(node.body))

    checks = []
    calls = []
    writes = []
    returns = []
    errors = []
    yielded = []
    for part in body:
        if isinstance(part, ast.Call):
            target = ast.unparse(part.func)
            if target.startswith("self.assert"):
                checks.append(brief(ast.unparse(part), 112))
            elif target not in calls:
                calls.append(target)
        elif isinstance(part, ast.Assert):
            checks.append(brief(ast.unparse(part.test), 112))
        elif isinstance(part, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = part.targets if isinstance(part, ast.Assign) else [part.target]
            writes.extend(ast.unparse(t) for t in targets if isinstance(t, (ast.Attribute, ast.Subscript)))
        elif isinstance(part, ast.Return) and part.value:
            returns.append(brief(ast.unparse(part.value), 108))
        elif isinstance(part, (ast.Yield, ast.YieldFrom)):
            expression = ast.unparse(part.value) if part.value else "None"
            yielded.append(brief(expression, 105))
        elif isinstance(part, ast.Raise) and part.exc:
            errors.append(brief(ast.unparse(part.exc), 85))
    if checks:
        return "检查 " + "、".join(dict.fromkeys(checks[:2]))
    actions = []
    if writes:
        actions.append("写入 " + "、".join(list(dict.fromkeys(writes))[:3]))
    if calls:
        actions.append("调用 " + "、".join(brief(target, 50) for target in calls[:3]))
    if returns:
        actions.append("返回 " + " 或 ".join(list(dict.fromkeys(returns))[:2]))
    if yielded:
        actions.append("通过 yield 提供 " + " 或 ".join(list(dict.fromkeys(yielded))[:2]))
    if errors and not actions:
        actions.append("抛出 " + errors[0])
    if not actions:
        actions.append("函数体语句为 " + brief(ast.unparse(node.body[0]), 120))
    return "，".join(actions)


class Catalog(ast.NodeVisitor):
    """沿词法嵌套关系建立限定名。"""

    def __init__(self) -> None:
        self.scope: list[str] = []
        self.rows: list[dict] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def _function(self, node: Definition) -> None:
        if isinstance(node, ast.Lambda):
            local = f"<lambda@{node.lineno}:{node.col_offset + 1}>"
        else:
            local = node.name
        self.scope.append(local)
        body = list(body_nodes(node))
        self.rows.append({
            "name": ".".join(self.scope),
            "line": node.lineno,
            "inputs": parameters(node.args),
            "output": result_type(node, body),
            "variables": local_names(body),
            "returns": returned_names(node, body),
            "purpose": purpose(node, body),
        })
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function
    visit_Lambda = _function


def extract(path: Path) -> list[dict]:
    """依照源文件编码读取 Python，并返回函数、方法和匿名函数记录。"""
    with tokenize.open(path) as source:
        tree = ast.parse(source.read(), filename=str(path))
    visitor = Catalog()
    visitor.visit(tree)
    return sorted(visitor.rows, key=lambda row: row["line"])
