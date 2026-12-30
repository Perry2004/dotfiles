# 后编辑指引

先用 `node show` 或 `resource get` 检查媒体状态和参数。图片/视频媒体字段为可选值，缺失表示未知，不能按 0 理解。
视频 `fps` 沿用现有资源查询口径，可能来自交付档；`effectiveFps` 还会考虑成功补帧产物已达到的目标。执行准入由服务端读取权威原片信息。
使用 `node upscale video --resolution 1080P|2K|4K|6K|8K`、`node cutout image` 或 `node interpolate video --fps 30|60`，均需传 `--node-id`。
后编辑默认不要带 `--title`。只有用户明确要求完整自定义产物标题时才传入。
这些命令提交即执行，没有 `--run`；`--dry-run` 仅检查本地参数。

用 `model upscale --kind post_edit --type video` 查询视频超分模型；图片超分使用 `model pro_hd --kind post_edit --type image`。
将 `model_name` 参数枚举中的模型标识传给 `--model`。视频使用 `node upscale video --model <model> --resolution 1080P|2K|4K|6K|8K`；图片模型选择按[图片超清积分流程](credits-and-hitl.md#图片超清使用独立批准作用域)执行。
视频省略模型时沿用默认模型。目录中的分辨率可能来自多个模型；具体模型、分辨率和来源是否能组合使用，以实际报价为准。一批任务使用同一个显式模型。

支持多源的操作可重复传入 1..20 个不同的 `--node-id`，整批使用同一操作和目标参数。
`--submit-id` 必须唯一、等长同序，省略时 CLI 逐项生成。
需要确认时沿用现有积分批准流程，批准整批消费上限。凭证隔离到具体后编辑操作。
任一报价 unknown/blocked 时整批停止；不能按免费处理，也不能擅自删掉失败成员后继续消费。
服务端在 quote、confirm 和首次 run 重新读取当前来源并校验。
读取 typed `preflight` 事实和可选 `diagnostics[].detail` 原因，不解析 message，也不上报客户端自算的媒体事实。

30 FPS 请求补到 60 FPS，在会员权益等条件满足时可继续；请求 30 FPS 会被阻断。
既有 1 FPS 容差将 29/59 FPS 视为已达到 30/60 FPS。
受理后异步完成。中断或 UNKNOWN 时保留每项 submitId，用 `operation status|wait` 恢复，不自动换身份重发。原片复刻有未核验回执时，按下文复刻指引处理。
批量 run 不是原子事务，需要逐项检查产物。
普通后编辑遇到服务端明确的受理前积分拒绝时，可用原 submitId 和不变参数重新执行同一后编辑命令，CLI 会重新报价并按原已知批准上限重新确认。过期的不透明凭证需重新取得后编辑凭证或显式提供已批准的上限，不能猜测或自动提高额度。单凭超时、断连、UNKNOWN、ABSENT 或错误码 7、8，都不能重提。仅单项原片复刻有下文的存储回执例外。

## 会员免费补帧

报价或提交明确说明当前区域不支持该操作时，不要重试或请求积分确认。已受理任务沿用原恢复链路。

会员有效且来源合格，完整 ready 报价为 0 且 `confirmationRequired=false` 时，跳过积分询问和确认接口。
默认使用 `node interpolate video --node-id <nodeId> --fps 60 --wait`，不附加积分上限或凭证。
显式 `--credit-ceiling 0` 仍走现有零上限确认分支。
零金额不代表可执行：blocked、unknown、缺字段或报价失败都在提交前停止。
执行时服务端再次核实会员和免费权益；免费权益不可用时拒绝，不能转为付费生成。

## 深度动作捕捉

[深度动作捕捉与动作迁移](post-edit/depth-motion-capture/SKILL.md)

## 视频编辑

使用 `node video-edit` 生成编辑后的视频；使用 `node edit video` 修改节点的生成参数，默认只保存。

使用 `node video-edit --node-id <nodeId> --prompt "把光线改为黄昏" --wait` 编辑一个已有视频。本地源视频先上传到画布，可在指令中使用 `{{node:ID}}` 或 `{{res:ID}}` 指定参考素材用途。成功后返回新节点。

## 原片复刻

`node recreate video` 使用已保存画布中的一个可播放视频节点，至少需要一张参考图或一个图片主体。成功后会创建一个新视频节点，并连回原片。

| 用户意图 | `--sub-mode` |
| --- | --- |
| 物体替换，把原片里的商品换成照片中的商品 | `object_swap` |
| 动作迁移，让图里的主体做出原片中的动作 | `motion_transfer` |
| 创意改写，沿用原片的镜头顺序，重新设计场景或风格 | `creative_recast` |

1. 在当前区域执行 `model ls --type video --refresh`，找到支持 `recreate` 的模型。用 `model <model> --type video --format json` 核对子模式、引用数和分辨率，将返回的 `model` 标识传给 `--model`。Lite 仅支持前两种模式。省略 `--resolution` 时使用模型默认值。所选组合不可用时，先问用户再调整。
2. 优先复用已选中的视频节点。原片在本地时，按[上传与引用指引](identity-and-references.md)执行 `resource upload --project-id <projectId> --file ./clip.mp4 --type video`，再执行 `node create video --project-id <projectId> --resource-id <resourceId> --import-kind local_upload`。等视频可播放后，用返回的 `nodeId` 作为来源。
3. 用 `node recreate video inspect --project-id <projectId> --node-id <sourceNodeId> --model <model> --format json` 检查原片和默认规格。仅当 `data.items[0].preflight.status` 为 `ready` 时继续。预检不报价、不提交。
4. 图片节点或图片主体用 `--ref node:<ID>`，可重复传入。同项目图片资源用 `--ref res:<ID>`。正文可以为空。需要指定素材用途时，在 `--prompt` 中用 `{{node:ID}}` 或 `{{res:ID}}` 提及素材。即使省略 `--ref`，正文提及的素材也计入引用，同一标识只计一次。不要在正文中引用原片。

以替换一款商品为例，选好模型、原片和商品图，为这一版分配独立的 UUID，先在本地检查参数。

```sh
dreamina-canvas node recreate video --project-id "$projectId" --node-id "$sourceNodeId" \
  --model "$model" --sub-mode object_swap --ref "node:$productNodeId" \
  --submit-id "$submitId" --dry-run --format json
```

- `--dry-run` 只检查本地参数。去掉它后会先报价，若无需确认可能直接提交。此命令不接受 `--run`。用户只想询价时不要提交。
- 多款商品各用一组引用和一个 `submitId`，按[积分批准指引](credits-and-hitl.md)逐组核价。需要批准且尚未获批时，`--non-interactive` 会以退出码 10 停下。读取 `creditConfirmation.minimumCreditCeiling`，记下该组的 `partialData.items[0].submitId`。列出付款方、每组报价、总价和每组建议上限，取得覆盖各组的批准后再消费。报价不明或超出已批上限时停下。
- 获批后保持参数和原 ID 不变，传入该组已批准的 `--credit-ceiling` 或匹配本操作的 `--credit-token`，二选一。普通 `node confirm` 凭证不能用于复刻。记录已受理的 ID 和输出节点。断连且未收到回执时，只对没取回结果的组用原 ID 执行 `operation status <submitId>` 或 `operation wait <submitId>` [恢复原单](recovery-and-idempotency.md)。查不到记录也不要换号重发。
- 仅当本机已保存以下两种回执之一，且距首次尝试未满七天时，才可用相同账号、空间、项目、来源和参数再试。显式带上 `--submit-id <原ID>`，省略会生成新 ID，可能再次扣费。
  - 服务端明确要求为本单重新批准积分（如 `creditConfirmation.reason=expired`）时，重新取得本操作的有效 `--credit-token`，或显式传入用户本次批准的 `--credit-ceiling`。CLI 会重新报价，未经批准不得提高上限。
  - 收到 `submission_storage_unconfirmed` 时，服务端可能已受理原单。先用 `operation status <submitId>` 查询原单。若结果仍未确认，`status` 和 `wait` 都无法核验同号结果是否属于本次请求。换用新的 `--submit-id` 会作为新请求另行计费。
    - 新报价超过原上限时，CLI 会阻止按当前报价用原 ID 续提，退出码为 2。不要请求提高上限。若因涨价或来源已删除而无法取回结果，请到画布查看原输出节点。
    - 其他情况下，每次重试前都要重新取得用户批准。上次用了数字上限，就用 `--credit-ceiling` 传入相同或更低的上限。上次用了令牌，就用 `--credit-token` 传入原令牌。上次免确认时，也要传入本次批准的上限或本操作的令牌。两项都不传或只传 `--yes` 时，CLI 在报价后停止，退出码为 10。
- 收到 `submission_digest_conflict` 后，停止用该 ID 提交或认领结果。只有 `submission_rejected_before_acceptance` 确认这次请求未被受理。解决问题后，如确定要另开一单，再用新 ID。

## 视频翻译

将单个已就绪的源视频节点（最长 6 分钟）翻译成 1..20 种唯一目标语种，每种语种产出独立视频节点与资源，并附带可选字幕文件：

1. 只读检查源视频资格及当前地区可选目标语种（不扣费）：
   `dreamina-canvas node translate video inspect --node-id <sourceVideoNodeID> --format json`
2. 使用实时检查返回的语种代码提交翻译（可重复传入 `--target-language`）：
   `dreamina-canvas node translate video --node-id <sourceVideoNodeID> --target-language en --target-language ja --wait --format json`
3. 整批所选语种共用一次总额积分批准；每种语种持有独立 `submitId`、输出 `nodeId` 与 `resourceIds`。出现部分失败或中断时，按各语种原 `submitId` 执行 `operation status|wait` 只读恢复；仅对已证实终态失败的语种重新发起新的 `node translate video` 请求。
4. 通过 `resource get --resource-id <resourceId>` 查看可选 `subtitle`（`format`、`fileName`），并使用 `dreamina-canvas resource download <resourceId> --attachment subtitle -o <path>` 下载字幕文件。
