# 数据表

数据表沿用 CLI 原有会员/试用、团队订阅和画布权限准入；表格本身免费不代表非会员可以使用 CLI。公开包固定生产环境，内部包只允许 PPE 写入。命令可发现或本地 `--dry-run` 通过不代表服务端已部署支持或授权成功；权限拒绝时，不得更换凭据、请求头或环境绕过。

用数据表在用户画布中整理分镜、素材或商品。不确定输入时查询已安装命令的帮助或 schema。复用当前账号、空间和目标画布；需要时阅读[团队与空间选择](team-space.md)。

## 创建与读取

按用户任务选择 `blank`、`storyboard`、`asset` 或 `product` 模板。可能需要重试的写入，应在执行前保存节点 ID 和更新 UUID，连同完整请求一起保留；结果不确定时不要换新身份重试。

```bash
dreamina-canvas node create table --project-id '<画布 UUID>' --template storyboard --title '分镜计划' --node-id '<稳定节点 ID>' --update-id '<稳定更新 UUID>' --format json
dreamina-canvas node show --project-id '<画布 UUID>' --node-id '<返回的节点 ID>' --format json
```

对同一画布执行 `node ls --type table` 可查找已有数据表。创建回执包含节点身份和保存版本；编辑前使用 `node show` 读取内容。

## 编辑与核验

使用读回的行、列和选项 ID。把预期操作写入 JSON 数组文件，并携带稳定更新 UUID 提交：

```bash
dreamina-canvas node edit table --project-id '<画布 UUID>' --node-id '<数据表节点 ID>' --update-id '<稳定更新 UUID>' --ops '@table-ops.json' --format json
dreamina-canvas node show --project-id '<画布 UUID>' --node-id '<数据表节点 ID>' --format json
```

例如，确认行 `r0` 和文本列 `c0` 存在后，文件可包含：

```json
[{"kind":"set-cells","cells":[{"rowId":"r0","colId":"c0","value":{"kind":"text","parts":[{"type":"text","text":"开场镜头"}]}}]}]
```

读回的单选名称和引用名称是展示文本。单选写入使用 `optionId`；附件引用把读回的每个 `nodeIds` 项转成 `source` 或 `sources` 中的 `{kind:"canvas-node",nodeId}`，不要把读投影原样当作单元格值写入。新增行、列或选项可使用 `$name` 占位；保存回执中的 `allocatedIds` 用于后续编辑。普通编辑使用默认 `edit`；`paste` 可能按行列上限截断，必须核对保存结果。

创建和编辑只保存表格内容，不发起生成。成功的修改回执确认保存版本；报告完成前，对照读回内容检查预期修改。`--dry-run` 只做本地校验，不能证明权限、当前表格状态或单个操作有效。

## 结果不确定

保留原账号、空间、画布、节点 ID、更新 UUID 和完整操作内容，先读取目标表。需要重试时复用相同请求和身份，幂等重放不应新建另一张表或再应用一次编辑。超时后不能换新身份。权限或服务不支持错误不代表可以切换环境或绕过授权。共享恢复规则见[恢复指引](recovery-and-idempotency.md)。
