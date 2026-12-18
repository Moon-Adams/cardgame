"""制牌表：组合候选生成与整批应用（纯模型，不含 Qt）。

对应细则 `batch-ready.md` 的可逆决定：

- 每行是**独立卡定义** `{id, kind: "material", body: {cardAttributes: ...}}`，不是开局实例；
- 行有**稳定可见 ID**：手填行由作者输入；组合行按 `前缀 + 起始序号` 生成候选 ID，
  **追加到草稿后固定**，不随重排/改值重算；
- 组合按所选字段顺序做**笛卡尔积**，最后一列变化最快；
- 单元格两态：「无此属性」= 提交缺键；「设置值」= 提交该值。**清除用明确 remove，不写 null**；
- 任一冲突**整批不采用**，原有定义与素材**不重建**；
- 不做扑克专用分支：52 张只是验例，不是产品常量。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from . import material_document as md

# 行的身份：new = 本次新建（可能还在草稿里），existing = 包里已有的卡
ROW_NEW = "new"
ROW_EXISTING = "existing"


@dataclass(frozen=True)
class ColumnSpec:
    """一列：字段名 + 类型（integer / enum）+ 枚举成员（enum 用）。"""
    name: str
    type: str                        # "integer" | "enum"
    enum_values: tuple[str, ...] = ()


@dataclass
class DraftRow:
    """草稿里的一行。

    - `row_id`：稳定可见 ID（作者看到并用于拒绝诊断的那个）；
    - `kind`：new / existing；
    - `changes`：该行要落地的字段变更（add/set/remove）；
    - `values`：作者在表格里填的原文（便于失败时保留，不参与模型）；
    - `unset`：作者明确选择「无此属性」的字段名（提交缺键）。
    """
    row_id: str
    kind: str = ROW_NEW
    changes: list[md.FieldChange] = field(default_factory=list)
    values: dict[str, str] = field(default_factory=dict)
    unset: list[str] = field(default_factory=list)
    # 该行在**打开制牌表时**的原始声明（existing 行用它算"有效声明"）：
    # 只有它能区分"本来就缺键"与"被作者删掉"，也保证未触碰字段不重建。
    baseline: dict[str, Any] = field(default_factory=dict)


@dataclass
class DraftResult:
    """组合预览结果：只产生候选，**不改**任何包。"""
    rows: list[DraftRow] = field(default_factory=list)
    diagnostics: list[md.Diagnostic] = field(default_factory=list)
    total: int = 0

    @property
    def ok(self) -> bool:
        return not self.diagnostics


def _combination_values(values: Sequence[Sequence[str]]) -> list[tuple[str, ...]]:
    """笛卡尔积；**最后一列变化最快**（细则明确要求）。"""
    if not values:
        return [()]
    result: list[tuple[str, ...]] = [()]
    for column in values:
        result = [prefix + (one,) for prefix in result for one in column]
    return result


def build_combinations(fields: Sequence[ColumnSpec],
                       value_lists: Sequence[Sequence[str]],
                       prefix: str,
                       start: int) -> DraftResult:
    """按所选字段与作者列举的有限值生成组合候选行。

    - 只产生**有限**候选；数量不做截断（`total` 给完整数量）；
    - 重复值**具名拒绝**，不静默去重；
    - 前缀为空 / 起始序号为负 / 字段与值列表长度不符 → 拒绝；
    - 生成的 ID 形如 `<prefix><序号>`，序号从 `start` 起连续递增。
    """
    problems: list[md.Diagnostic] = []
    if not fields:
        return DraftResult([], [md.Diagnostic("$fields", "至少选一个字段")])
    if len(fields) != len(value_lists):
        return DraftResult([], [md.Diagnostic(
            "$valueLists",
            f"字段数 {len(fields)} 与值列表数 {len(value_lists)} 不一致")])
    if not isinstance(prefix, str) or prefix.strip() == "":
        problems.append(md.Diagnostic("$prefix", "ID 前缀必填"))
    if not isinstance(start, int) or start < 0:
        problems.append(md.Diagnostic("$start", "起始序号必须是非负整数"))
    # 每列的取值：必须非空、无重复、无空串
    for column, values in zip(fields, value_lists):
        if column.type not in ("integer", "enum"):
            problems.append(md.Diagnostic(
                f"$fields.{column.name}", f"本片只支持 integer / enum，收到 {column.type!r}"))
        if column.type == "enum" and not column.enum_values:
            problems.append(md.Diagnostic(
                f"$fields.{column.name}.enumValues", "枚举字段必须给出成员"))
        if not values:
            problems.append(md.Diagnostic(f"$valueLists.{column.name}", "该字段的取值列表为空"))
            continue
        seen: set[str] = set()
        for index, one in enumerate(values):
            if not isinstance(one, str) or one == "":
                problems.append(md.Diagnostic(
                    f"$valueLists.{column.name}[{index}]", "取值不能是空字符串"))
                continue
            if one in seen:
                problems.append(md.Diagnostic(
                    f"$valueLists.{column.name}[{index}]",
                    f"重复取值：{one}（不静默去重，请作者自己决定）"))
            seen.add(one)
    if problems:
        return DraftResult([], problems)

    tuples = _combination_values([list(one) for one in value_lists])
    rows: list[DraftRow] = []
    for offset, combination in enumerate(tuples):
        row_id = f"{prefix}{start + offset}"
        changes: list[md.FieldChange] = []
        values: dict[str, str] = {}
        for column, raw in zip(fields, combination):
            values[column.name] = raw
            if column.type == "integer":
                # 整数列的取值原文直接交给 parse_integer_text（0 合法、空文本报错）
                changes.append(md.FieldChange("add", column.name, "integer",
                                              integer_text=raw))
            else:
                changes.append(md.FieldChange("add", column.name, "enum",
                                              enum_values=tuple(column.enum_values),
                                              enum_value=raw))
        rows.append(DraftRow(row_id=row_id, kind=ROW_NEW, changes=changes, values=values))
    return DraftResult(rows, [], len(rows))


def build_new_card(row_id: str, changes: list[md.FieldChange],
                   values: dict[str, str] | None = None) -> DraftRow:
    """手工新行：作者输入 ID 与逐字段值。"""
    return DraftRow(row_id=row_id, kind=ROW_NEW, changes=list(changes),
                    values=dict(values or {}))


def build_existing_row(package: Mapping[str, Any], row_id: str,
                       changes: list[md.FieldChange]) -> DraftRow:
    """已有卡行：身份只读，只允许改/增/删属性。"""
    if md.find_material(package, row_id) is None:
        return DraftRow(row_id=row_id, kind=ROW_EXISTING,
                        changes=[], values={})
    return DraftRow(row_id=row_id, kind=ROW_EXISTING, changes=list(changes))


def apply_card_rows(package: Mapping[str, Any], rows: Sequence[DraftRow]) -> md.EditResult:
    """一次核完全部行（ID / 操作 / 字段 / 枚举）后提交**副本**。

    纪律：
    - 新行 ID 不得与包内既有 materials 或本批新行**重名** → 整批拒，不覆盖、不自动换名；
    - 已有行按原位置更新，**不重建**既有定义/素材；
    - 新行按草稿顺序**尾追加**；
    - 未触碰的未知 body / 牌面 / 素材 / 依赖原样保留；
    - 任一失败整批不采用，诊断带行 ID、字段与具体原因。
    """
    if not rows:
        return md.EditResult(md._deep_copy(package), [], {"rows": 0})
    diagnostics: list[md.Diagnostic] = []
    existing_ids = {str(one.get("id")) for one in package.get("materials", []) or []}
    new_ids: set[str] = set()
    for row in rows:
        if not isinstance(row.row_id, str) or row.row_id.strip() == "":
            diagnostics.append(md.Diagnostic("$.rows", "行 ID 必填"))
            continue
        if row.kind == ROW_NEW:
            if row.row_id in existing_ids:
                diagnostics.append(md.Diagnostic(
                    f"$.rows.{row.row_id}",
                    f"新行 ID 与工程里已有定义重名：{row.row_id}（不覆盖）"))
            elif row.row_id in new_ids:
                diagnostics.append(md.Diagnostic(
                    f"$.rows.{row.row_id}", f"本批新行 ID 重复：{row.row_id}"))
            new_ids.add(row.row_id)
        elif row.kind == ROW_EXISTING:
            if row.row_id not in existing_ids:
                diagnostics.append(md.Diagnostic(
                    f"$.rows.{row.row_id}", f"已有行指向不存在的定义：{row.row_id}"))
        else:
            diagnostics.append(md.Diagnostic(
                f"$.rows.{row.row_id}", f"未知行类型：{row.kind!r}"))
    if diagnostics:
        return md.EditResult(None, diagnostics)

    candidate = md._deep_copy(package)
    applied = 0
    for row in rows:
        if row.kind == ROW_NEW:
            created = md.add_card_material(candidate, row.row_id)
            if not created.ok:
                return md.EditResult(None, [
                    md.Diagnostic(f"$.rows.{row.row_id}", str(one.message))
                    for one in created.diagnostics])
            candidate = created.package
        if row.changes:
            changed = md.apply_card_field_changes(candidate, row.row_id, row.changes)
            if not changed.ok:
                return md.EditResult(None, [
                    md.Diagnostic(f"$.rows.{row.row_id}", str(one))
                    for one in changed.diagnostics])
            candidate = changed.package
        applied += 1
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [], {"rows": applied})
