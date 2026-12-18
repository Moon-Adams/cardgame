# N2a 文件接口 1.0.0

N1 v3 样例为输入，两个 schema 与 validate.py 为 B 发布的文件接口，不依赖 DS 脚本。N2a 先支持 cardgame-material-package/1.0.0 作为物料工程持久文件及完整物料包；导出完整包，暂不承诺子集导出。format 不同于旧 cardgame-project。cardgame-rules-project/1.0.0 是独立作者 envelope：document 保持既有游戏 schemaVersion，materialImports 为快照；此 schema 仅验证容器结构，既有游戏文档仍须交现有结构校验。不得当作既有编译器可直接消费的完整包，N2b 验证单个规则工程的显式物料更新和字段冲突保旧；跨工作区依赖替换及完整装配归 N7。单独文件引用样例 reports/deepseek/native-n1/samples/material-package.candidate.json、rules-envelope.candidate.json；样例属于验证资料，不是正式接口依赖。

四数组 dependencies 必填，N2a 仅保留清单，不宣称解析或执行；非空依赖的导入消费须在能力实现时拒绝或明确提示，不静默丢弃。导入槽 importId 是 UUID v4，创建一次并存盘；revision 是非负安全整数。N2b 的单工程更新保留 importId，同源 revision 回退或同版内容不一致时拒绝并保留旧工程；N7 再处理完整依赖替换。

JSON 对象重复键拒绝，定义 ID、assetId、文件路径、同一 formId 下 faceId、同一物料 formId、每类依赖项均唯一；资源路径为相对正斜杠路径，禁止空段、点段、反斜杠、冒号与绝对路径。assets 与 files 按完整路径精确关联，媒体类型和 SHA-256 一致；base64 严格标准字母及补位且重编码相同。appearance.imageAssetId 精确命中声明；图片签名检查不等于图片可解码，N2a 必须以真实 Qt 解码并报告失败。未知 body 字段以 JSON 原值保留；顶层/固定结构未知键拒绝，避免静默丢弃。非 JSON 值、孤立代理项、非有限值、分数及超出 ±(2^53−1) 整数明确拒绝并保原文件；JSON 中 1.0 也按当前有界实现拒绝，禁止静默转换。此是 N2a 边界，不声称旧游戏数据不含小数；遇不能无损读取的旧数据时保原文并报告，后续决定新版本。

快照 contentDigest 是 sha256: 加小写十六进制，输入为 materials、assets、dependencies 与 files（只取 packagePath/mediaType/contentDigest），文件按 packagePath UTF-8 字节序排列，其余数组保持原序；对象键按 UTF-8 字节序，无空白，UTF-8 编码，JSON 转义采用标准短转义，其余 U+0000–001F 小写四位转义。文件字节不直接放入摘要载荷，但逐文件 SHA 覆盖全部原始字节，包括未知 PNG 块；计算前必须先验证 base64 对应摘要。metadata、format、revision、digest 本身不属于内容摘要。快照的包身份和 revision 仍须单独核验。

保存先处理未应用草稿；验证失败、解码失败或临时文件替换失败保持旧磁盘文件与当前内存草稿，不报告保存成功；导入先验证候选、失败保原规则工程。旧工程另存保原文件。拒绝项带路径和原因，N2a 实现中须有可操作诊断。

验证：python validate.py <文件>；该独立检查覆盖结构、精确素材、唯一性、字节摘要、内容摘要和有界 JSON；不是图像完整解码器，不执行旧游戏结构验证，不证明 Qt、编译或建局。本版本文件冻结；语义变化须发布新版本。
