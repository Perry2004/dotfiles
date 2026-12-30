# 画布工作流与模板

支持从已有分组或模板复用流程、试跑和批量生成、复用未变更节点的产物，以及查询或取消运行。用户提出这些需求时，按需查询 `workflow --help` 和对应子命令的 `schema`，了解具体用法与能力限额。

积分确认与失败/未知结果恢复沿用共享规则，见[积分批准](credits-and-hitl.md)与[操作恢复](recovery-and-idempotency.md)。

## 工作流运行与变量填写

填写工作流变量前，读取 `schema workflow quote`。`combos-file` 描述包含 `fileContent` 字段类型、条件约束及 `fileExample` 示例。使用所选工作流来源的变量定义中的真实身份和枚举选项替换示例，不把示例直接当作真实项目数据提交。列表参数 `--selected-combo-ids`、`--selected-step-ids`、`--from-node-ids` 每次接收一个 ID：重复传入参数，不用逗号拼接。写请求结果未知时，保留人读输出的 `operation_ref` 或 JSON 中的 `error.operationRef`；运行用同一 `--submit-id` 重试，其余原请求内容不变。

## 工作流模板的发现、创建与实例化

工作流模板是公开的 `workflow template` 命令族。具体 flag 以已安装 `schema` 为准，生命周期如下：

1. 用只读的 `workflow template ls`（scope 为 `mine|recent`）与 `workflow template get <template-id>` 发现模板，后者返回模板详情、typed `variablesJson`、`operationDefinitionsJson`、`inputSlots` 与 `snapshotDigest`。
2. 从分组准备创建用只读命令 `workflow template prepare-save --project-id <projectId> --group-node-id <groupNodeId> --definition-revision <revision>`，返回固定 head 快照的权威 `snapshotDigest` 与 `inputSlots`；不要在本地计算摘要。
3. 用写命令 `workflow template create` 创建：传入相同的 source 与 revision、第 2 步的 `--expected-snapshot-digest`、非空 `--name`（CN 最多 128 字节，ROW/TTP 最多 100 个 Unicode 字符）和显式 `--cover-resource-id`。CLI 不扫描默认封面。`--description` 可选（CN 最多 200 个 Unicode 字符，ROW/TTP 最多 500 个 Unicode 字符）；`--tags` 最多 5 项，每项 trim 后 1 到 15 个 Unicode 字符，每个值重复一次 `--tags` 传入。
4. `--request-id` 是 `create` 的幂等键：省略时只生成一次。结果未知时，用同一 `--request-id` 和完全相同的请求体重放，禁止换新 ID，否则会创建重复模板；保留返回的 `operationRef` / `error.operationRef`。
5. 用写命令 `workflow template instantiate` 实例化已有模板，用只读命令 `workflow template instantiation <instantiate-id>` 恢复进度；不确定结果时不得重新实例化来代替恢复查询。
6. 运行模板沿用既有链路：`workflow quote --source template --template-id <id> --template-version <v> ...`，再 `workflow confirm`、`workflow run`；运行恢复用同一 submit 身份走 `workflow get` / `workflow wait`。

`prepare-save`、`list`、`get`、`instantiation` 是纯读；`create` 与 `instantiate` 是远端写，遵循与其他写命令相同的环境写闸。
