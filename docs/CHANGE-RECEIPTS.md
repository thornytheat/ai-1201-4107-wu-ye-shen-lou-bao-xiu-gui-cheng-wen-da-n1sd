# 物业渗漏保修规程问答变更回执

`sample_data/request.json` 是完整查询实例。`sample_data/field_catalog.json` 包含初始目录和演练变更。选择任一已记录的行更正，会在后续回执里看到该行的新版本。

运维需要对比 `warranty_provision` 数据时，先查看 `release`、`live_release` 和记录的 `row_version`，再检查观察证据的 `rules_revision`。目录回滚可以恢复正常旧索引，永久撤回保持生效。

## 重试与重发

答复发送失败后用同一 `request_id` 和同一请求体重试：发布版未变时原样返回库存答复；发布版已前进时返回带 `reissue` 块的同回执答复。`reissue.original_release` 是原答复依据的版本，`live_release` 是当前生效版，`withdrawn_citations` 逐条给出被剔除引文及其状态（换版、撤下、授权收回、资格失效、原文失配），`receipt` 始终保持不变。若同一 `request_id` 改了请求内容，仍按 `decision-id-in-use` 返回 409。

追问通过 `previous` 挂接上游回执，答复中的 `reused_clues` 说明哪些引文仍是有效检索线索（`retained`）、哪些已失效（`lost` / `lost_status`）。即便判断入户范围的条款刚换版，只要还有其它有效引文，已确认漏点的 `focus` 就继续沿用，住户无需重报漏点。
