// TASK-00 类型检查冒烟反例：answer 声明为 number 却赋字符串，tsc 应报类型错误。
export const answer: number = "not-a-number";

export interface TypedRef {
  kind: "card" | "region";
  id: string;
}

// kind 不是合法枚举成员，tsc 应报错。
export const ref: TypedRef = { kind: "bogus", id: "c9" };
