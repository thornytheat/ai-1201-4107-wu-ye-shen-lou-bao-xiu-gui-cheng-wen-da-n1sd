# 物业渗漏保修规程问答接口与数据

召回前筛选楼栋和读者角色，句段覆盖率用于检索，引用保留原文字符区间与版本。

## 请求与回复

`POST /api/warranty/answer` 传入 `query`、整数 Unix 秒 `at`、可选 `request_id`、`limit`、`revision`、`previous` 和 `options`。`building` 选择查询区，示例用 `maple`。`options.repair_incident_scope` 可加边界条件。`warranty_scheme_filter` 只能选择发布配置登记的来源。完整可运行请求在 `sample_data/request.json`。

输出结果包含判定时刻、发布版、当前生效版、状态、候选脱落原因与结果凭据。每个 `warranty_clause` 都指向明确的行版本。业务测量字段可随记录携带 `clause_notice_days`、`repair_grade`、`attachment_limit`、`estimated_review_hours`。额外计算值 `estimated_triage_hours` 的单位是 `hours`，并注明规则版本和参与计算的观察批次。

搜索尽量使用发布版与请求时刻确定的输入。相同请求标识携带不同内容返回 409；同一请求标识、同一份请求体在规程换版后重试不再报 409，而是重发（reissue）原正式答复。分页游标随目录版本失效。问答引用以 Unicode 字符位置切取原文。

## 回执重发与追问线索

正式答复以 `request_id` 为键持久化，`receipt` 是该份答复的不变身份。纯传输重试（发布版未变）原样返回库存答复；发布版已前进但请求体未变时，按当前生效版对库存引文逐条重验后重发：

- 仍在当前版本、读者仍有楼栋授权、字符区间与原文一致的引文保留并重建 `answer`，`receipt` 与原 `release` 不变。
- 行被撤下记 `clause-withdrawn`，行版本已换记 `clause-superseded`，楼栋授权收回记 `building-authorization-withdrawn`，生效窗口等资格不再满足记 `clause-no-longer-eligible`，原文区间失配记 `citation-text-changed`。
- 失效引文进入 `reissue.withdrawn_citations` 审计数组，不会随重试返回；全部失效时状态转为 `refer-to-property-desk` 并带 `handoff`。`reissue` 同时给出 `original_release`、`live_release` 与保留/剔除计数。

追问（`previous` 指向上一回执）复用已确认的漏点上下文，不要求住户重报漏点。系统对上游回执的每条引文独立核验：只要仍有一条引文当前有效，就沿用其 `focus` 作为检索线索；失效线索按条登记在答复的 `reused_clues.lost`，不影响其余线索。全部线索失效或超出 `followup_ttl` 时不臆造答复，转物业坐席。同一回执可被多条追问引用，每条追问仍是各自 `request_id` 下独立持久化的一份答复。

## 发布与查询状态

持久化采用SQLite WAL 增量链和逐记录倒排变更。`base` 控制预期版本，`operation_id` 使写入可重试。`upsert` 写入完整行，`remove` 从目录中撤下，`ban` 是不可由回滚恢复的撤销。`settings` 是合并进版本配置的完整顶层字段集合。普通有效窗口统一使用左闭右开区间。`POST /api/rollbacks` 需要 `base`、`to` 与 `operation_id`，回滚生成新版本。

`GET /healthz` 返回就绪状态和版本。`GET /routes` 返回已启用接口。读取请求须用 `application/json`，变更通过环境变量配置的操作员凭据授权。成功为 200，校验错误包含 `error` 与 `message`，过期游标和状态冲突为 409。
