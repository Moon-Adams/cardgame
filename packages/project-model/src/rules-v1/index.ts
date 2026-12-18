/** rules-v1 作者模型与契约类型入口。 */

export * from "./types.ts";
export { buildValidator, runContractCases, SCHEMA_DIR, FIXTURES_DIR,
         SUPPORTED_SCHEMA_VERSIONS, schemaDirFor,
         type SupportedSchemaVersion } from "./validate.ts";
export { AuthorSession, type Patch } from "./session.ts";
export * from "./expression.ts";
export * from "./flowStateRename.ts";
export * from "./declaredFieldEdit.ts";
export * from "./queryReadEdit.ts";
// **EC-NEXT-R288-TRIGGER**：事件订阅的版本能力（单一来源，见模块注释）。
export { EVENT_TRIGGER_VERSIONS, supportsEventTrigger,
         eventTriggerVersionList } from "./eventTriggerVersions.ts";
