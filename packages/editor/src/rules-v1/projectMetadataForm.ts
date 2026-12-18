/**
 * EC-NEXT-33 33-1：**工程说明**（metadata 的 name / description / tags）的表单读写。
 *
 * 契约要点（author-package.schema.json）：
 * - `metadata` **可缺省**；`name`/`description`/`author`/`rulesVersion` 为 `string`，
 *   `tags` 为 `string[]`；
 * - 本片**只编辑 name / description / tags**，**保 author / rulesVersion**；
 * - 包的 `packageId`/`revision`/`schemaVersion`/`semanticVersion` **只读**——
 *   不通过说明编辑改变身份或版本。
 *
 * 这是一个**纯表单层**：读取不写回，解析只做校验与规范化。
 */
import * as collectionForm from "./collectionForm.ts";

/** 表单诊断（与既有 `FormDiagnostic` 同形）。 */
export interface MetadataDiagnostic {
  where: string;
  message: string;
}

/** 表单值：说明文字原样，标签是原生字符串数组。 */
export interface ProjectMetadataForm {
  name: string;
  description: string;
  tags: string[];
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/**
 * 从**文档文本**读出说明表单。
 *
 * **读取不写回**：文档里 `metadata` 缺省或某属性缺失时，这里只返回空串 / `[]`，
 * 不改动传入的文本，也不"顺手补上"属性。
 */
export function readProjectMetadata(documentText: unknown): ProjectMetadataForm {
  let doc: Record<string, unknown> | undefined;
  try {
    doc = asRecord(typeof documentText === "string"
      ? JSON.parse(documentText)
      : documentText);
  } catch {
    doc = undefined;
  }
  const metadata = asRecord(doc?.metadata);
  const tags = Array.isArray(metadata?.tags)
    ? metadata.tags.filter((item) => typeof item === "string") as string[]
    : [];
  return {
    name: text(metadata?.name),
    description: text(metadata?.description),
    tags,
  };
}

/**
 * 校验并规范化表单输入。
 *
 * - `name` / `description` **原样保存**（允许空串、多行，不 trim）；
 * - `tags` 用 **JSON 原生字符串数组**：复用 `parseTextCollection`
 *   （**不按逗号猜分隔、不做 `String()` 强转**）；
 * - 失败返回诊断数组（与既有诊断同形），调用方保原输入。
 */
export function parseProjectMetadataForm(
  form: unknown,
): ProjectMetadataForm | MetadataDiagnostic[] {
  const raw = asRecord(form);
  if (!raw) {
    return [{ where: "metadata", message: "表单不是对象" }];
  }
  if (typeof raw.name !== "string") {
    return [{ where: "name", message: "工程名称必须是字符串" }];
  }
  if (typeof raw.description !== "string") {
    return [{ where: "description", message: "工程说明必须是字符串" }];
  }

  // 标签：接受 JSON 数组文本，或已经是字符串数组
  let tags: string[];
  if (Array.isArray(raw.tags)) {
    if (!raw.tags.every((item) => typeof item === "string")) {
      return [{ where: "tags", message: "标签只接受字符串" }];
    }
    tags = [...(raw.tags as string[])];
  } else if (typeof raw.tags === "string") {
    const parsed = collectionForm.parseTextCollection(raw.tags);
    if (collectionForm.isCollectionDiagnostics(parsed)) {
      const first = parsed[0];
      return [{
        where: "tags",
        message: first ? first.message : "标签列表无法解析",
      }];
    }
    tags = parsed as string[];
  } else {
    return [{ where: "tags", message: "标签必须是 JSON 字符串数组" }];
  }

  return { name: raw.name, description: raw.description, tags };
}

/** 判断解析结果是诊断还是表单。 */
export function isMetadataDiagnostics(
  got: ProjectMetadataForm | MetadataDiagnostic[],
): got is MetadataDiagnostic[] {
  return Array.isArray(got);
}
