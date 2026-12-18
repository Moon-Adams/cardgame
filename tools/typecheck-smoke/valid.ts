// TASK-00 类型检查冒烟正例：类型正确，tsc --noEmit --strict 应通过。
export const answer: number = 42;

export interface TypedRef {
  kind: "card" | "region";
  id: string;
}

export const ref: TypedRef = { kind: "card", id: "c9" };
