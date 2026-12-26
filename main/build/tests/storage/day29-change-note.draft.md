# Day 29：持久化闭环、Schema、EXPLAIN 与故障验收

## Summary

本阶段把 **可选持久化模式** 的真实 Gateway 请求接入 Python Storage RPC 与 PostgreSQL：账号/玩家查询、持久匹配 ID、终局结果、奖励与 outbox 形成闭环。结算经过本地 spool 持久化后发送；Room 收到 PG 提交确认后才对外完成。Redis 是提交后的派生投影，不参与资产正确性。

- 验收范围：正常功能、边界、确定性故障与真实进程集成；不包含长期压测。
- 源码提交：`f3e847e4f264b416b003eea5f89d824467c32a12`，已提交并推送，收口时 HEAD == origin/main。
- 最终全量结果：**Debug 716/716，0 failed，307.27 秒；Release 相关选择 175/175，0 failed，37.96 秒**。
- 本文依据当前源码与最终测试报告。知识图谱最近已验收源码基线为 43e247d32935e297d9bef48158b09bfce35010cd；本次已提交源码 f3e847e4f264b416b003eea5f89d824467c32a12 的图谱全量刷新正在独立执行。本文不使用尚未验收的图谱证明新链路，以下实现与锚点已按本次源码核对。

Day 29 原始硬验收是“完整对局后数据可查询；重启不重复结算；形成 schema/EXPLAIN/故障报告”。[计划审计 Day 29](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/plan-64-audit.json) 保留了原始要求；下面逐项给出实现与证据。

## Motivation

原来的 Gateway 对局流程能在进程内完成，但账号来源、在线绑定和房间终态不足以构成数据库持久化闭环。进程退出后的历史结果查询、提交回应丢失时的重复奖励、数据库中断时的过早 Finished，需要分别处理。

关键是区分三个时刻：接收有限任务、结果文件完成 fsync、PG 事务确认提交。三者不能共用一个“成功”语义。幂等性同时依靠稳定命令身份、完整载荷比较与数据库约束，而不是依靠客户端认为某次调用“没有收到回应”。

## Changed Files

本篇覆盖 Day 29 集成的相关文件；基础 RPC、Repository、outbox 已在前序工程中建立，本文同时引用其当前实现，不把它们全部算作本次新增。

| 范围 | 实际源码与作用 |
| --- | --- |
| 生产入口 | [main.cpp](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/gateway/app/main.cpp) 431 行起读取持久化配置，启动时 prime，安装异步登录、ID、结算与历史查询回调 |
| Native 适配器 | [PersistentStorage.h](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/gateway/include/net/PersistentStorage.h)、[PersistentStorage.cpp](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/gateway/src/net/PersistentStorage.cpp)：认证、有限工作队列、ID 块、本地 spool、RPC 与取消 |
| 请求生命周期 | [RequestDispatcher.cpp](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/gateway/src/net/RequestDispatcher.cpp)、[LoginHandler.cpp](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/gateway/src/net/LoginHandler.cpp)、[RoomHandler.cpp](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/gateway/src/net/RoomHandler.cpp)：异步完成回 owner、deadline/session fence、历史结果查询 |
| Room 与匹配 | [RoomService.cpp](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/gateway/src/net/RoomService.cpp) 597/715/802 行：持久化投递、冻结结果、确认后完成；[MatchQueue.cpp](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/match/src/MatchQueue.cpp)、[OnlineRegistry.h](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/gateway/include/net/OnlineRegistry.h)：durable ticket ID 与冻结 initialMmr |
| Storage 服务 | [server.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/server.py) 139/250/300 行：typed handlers、同事务结果与结算、提交后 Redis 投影；[worker.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/worker.py)、[database.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/database.py) |
| 数据契约 | [storage.proto](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/shared/proto/storage.proto)、[repositories.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/repositories.py)、[005_result_controls.up.sql](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/migrations/005_result_controls.up.sql) / [down](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/migrations/005_result_controls.down.sql)：保留最后方向与序号，历史返回不伪造零方向；repositories.py:353 的 get_for_result 为首次写入保留事务身份锁 |
| 验收修正 | [AuthTestProfile.h](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/tests/gateway/net/AuthTestProfile.h)：仅测试 JWT 时钟；[AssetTransferTest.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/tests/storage/AssetTransferTest.py)：精确接纳既有锁超时契约，不改生产重试预算 |
| 验收 | [PersistentStorageTest.cpp](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/tests/gateway/net/PersistentStorageTest.cpp)、[PersistentGatewayTest.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/tests/storage/PersistentGatewayTest.py)、[StorageRpcTest.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/tests/storage/StorageRpcTest.py)、[StorageMigrationTest.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/tests/storage/StorageMigrationTest.py)；另含既有请求/登录/房间/匹配边界测试 |

## Before

默认原型把在线 registry、匹配队列、Room actor 与终局视图放在 Gateway 内存中；本地密码账号模式读取文件。Room 内存态完成不等于资产和结果已写 PG；历史结果不能仅靠重启后的内存查询恢复。

本机的架构设计提案不作为实现证明。本阶段说明沿实际 main → handler → adapter → RPC → Storage → transaction 路径核对。

## After

**默认仍是内存原型模式。** 只有配置 ARENA_STORAGE_PORT 才启用 PersistentStorage，且需要相应的 ARENA_INTERNAL_TOKEN、ARENA_SETTLEMENT_SPOOL_DIR 及现有 JWT 配置。Storage 服务只监听 loopback，内部凭证至少 32 字节；启动 prime 在有限时间内校验 spool 并预取已提交 ID，失败时拒绝启动该模式。本文没有把默认运行描述成已经自动连接 PG。

持久化模式从 PG 读取 canonical account/player。停用账号、非 active 玩家拒绝登录；密码 KDF 在有限 CPU worker 执行。成功登录缓存 canonical MMR，开房分配冻结 initialMmr，结算不再临时读取可能变化的缓存。

只有终局结果被持久化；**运行中的 Room、online registry、grace 绑定仍是进程内状态**。同一进程的异常断线恢复、重启后的历史终局查询、已落盘待提交结果恢复，是三个不同场景。活跃对局的完整进程崩溃恢复仍是后续 Day 36 范围。

## Runtime Flow

1. TCP 或 WebSocket 解包后进入现有 request dispatcher。异步登录携带 deadline/correlation，通过 PersistentStorage 发 account.find；认证完成后由请求执行上下文回 Gateway owner，并检查请求是否仍有效。
2. 匹配新 ticket 从预取的 PG ID 块取值；缺货返回容量错误并触发有限预取。队列以 ticket ID 形成稳定 match ID，room ID 使用现有高位编码。
3. Room owner 达到终局时冻结 roster、序号、坐标、方向、checksum、initialMmr 与墙钟时间，进入 Settling。持久化 hook 返回 true 只表示任务已获有限准入。
4. 适配器的 CPU/文件 worker 写带 SHA-256 校验的 pending 文件：write 全部字节 → fsync 临时文件 → 原子 rename → fsync 目录；之后才发送 match.save_result。attempt 在发送前持久化，崩溃不能借重启重置预算。
5. Python handler 把同步 UoW 交给有限 worker；server.py:269 在结果写 UoW 的第一步调用 MatchRepository.get_for_result，先保留同 match 的事务级身份锁，再读父行/创建。一次事务写 game_match、match_player、settlement、inventory、asset_ledger 与 outbox。稳定 UUID 由 match ID 确定；相同身份不同完整结果返回冲突，相同请求重放返回原回执。
6. PG 提交确认、typed reply 完整校验后，适配器清理 pending 并回调 true。Room owner 才 Finished、释放在线匹配/房间绑定并允许读取终局。PG 回应丢失时以同一身份重试，不产生第二次奖励。
7. 重启后先恢复已 fsync 的 pending，预算延续。新会话查历史结果时，adapter 先 match.get 并验证玩家在 roster 中，再 settlement.get，两个 RPC 共用原 deadline。
8. Redis 排行投影只在 DB 成功返回后尝试；失败有界、可以丢弃投影任务。Storage --publish 显式开启运行时 outbox drain；默认关闭。consumer receipt 与 reward audit projection 同事务提交，消费者不再次修改 inventory。

## Data / State Changes

### 当前 Schema

本次私有库从空库应用迁移 001–005，再加载 seed。机器证据包含完整 columns/constraints/indexes/triggers/functions 与每个迁移 SHA-256；不存在用类图代替 DDL 的情况。

| arena 表 | 主键 / 关键关系与约束 | 权威职责 |
| --- | --- | --- |
| account | account_id PK；account_name unique、C collation；状态与版本化 digest CHECK | 账号身份与凭据摘要 |
| player | player_id PK；account_id unique + FK；MMR 0–10000、状态 CHECK | 一账号一玩家与 canonical MMR |
| item | item_id PK；item_code unique | 物品定义 |
| inventory | (player_id,item_id) PK；两条 FK；quantity/revision 非负 | 权威资产余额 |
| game_match | match_id PK；终态、时间、winner 与 roster 约束/触发器 | 对局生命周期与 final checksum |
| match_player | (match_id,player_id) PK；(match_id,slot) unique；match/player FK；控制方向 -1..1 | 固定两人 roster、session/epoch、initial MMR、末次输入与位置 |
| settlement | settlement_id PK；match_id、idempotency_key unique；terminal match 复合 FK | 幂等结算命令与提交态 |
| outbox | event_id UUID PK；(settlement_id,event_type) unique；committed settlement FK | 同事务生成的待发布事件 |
| asset_transfer | transfer_id UUID PK；来源/目标玩家与 item FK；数量正、身份不可变 | 转账幂等回执 |
| asset_ledger | (settlement_id,player_id,item_id) PK；committed settlement 延迟 FK | 不可变奖励明细，与余额同事务 |
| outbox_delivery | event_id PK/FK；lease token/expiry 成对；dead-letter 状态 CHECK | 发布租约 fencing、有限重试与人工 requeue |
| consumer_receipt | (consumer,event_id) PK；payload hash 长度 CHECK；event FK | 消费去重凭证 |
| settlement_reward_projection | (consumer,event_id,player_id,item_id) PK；receipt 复合 FK | 奖励审计投影，不铸造资产 |
| runtime_ids | namespace PK；仅 match；next_id 范围/单调触发器 | 跨进程 ID 块分配，允许空洞、禁止复用 |

此外 public.arena_schema_migrations 记录迁移版本/校验和。当前 catalog 在 arena 下为 14 张业务表、14 PK、19 FK、9 UNIQUE、49 CHECK（包含 domain CHECK）、32 个索引；迁移历史表另计。arena.entity_id/uint64 采用无 typmod 的 numeric 加整数/范围 CHECK，保留全 uint64 且拒绝小数；native 新分配 match ID 限正 signed-63-bit。

005 给 match_player 加 last_dx/last_dy，旧行默认 0。created/started/finished 时间在 Room 冻结一次，按前值夹紧；未开始的 ready_timeout 保留 started=0/数据库 NULL，已进入 Playing 的中断保留真实 started 时间。

### EXPLAIN 实测

[完整 JSON 证据](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/day29-explain-report.json)；[复现脚本](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/day29_explain.py)。PostgreSQL 14.24，私有 Unix socket，listen_addresses=''，不读取外部 DSN。seed 外只追加 2048 组账号/玩家/对局与 4096 roster 行并 ANALYZE；行数分别为 account 2053、player 2052、game_match 2054、match_player 4107、settlement 4、outbox 2、runtime_ids 1。

没有 SET enable_seqscan=off。9 条查询每条执行 EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)，advisory / FOR UPDATE / SKIP LOCKED 语句置于 BEGIN/ROLLBACK；不会真的 claim 或发奖，结束后 advisory_locks_after=0。报告保留采集时的历史 HEAD；其中 4 个查询来源的源码 SHA-256 已重新核对，与最终提交 f3e847e4f264b416b003eea5f89d824467c32a12 对应文件一致。

| 查询 | 默认实际节点 / 索引 | 返回行 | Execution Time ms |
| --- | --- | ---: | ---: |
| result identity advisory guard | Result；事务结束释放 | 1 | 0.014 |
| exact account name | Index Scan / account_name_uq | 1 | 0.062 |
| player by account | Index Scan / player_account_uq | 1 | 0.045 |
| match parent FOR UPDATE | LockRows + Index Scan / game_match_state_uq | 1 | 0.512 |
| roster ORDER BY slot | Index Scan / match_player_slot_uq，无额外 Sort | 2 | 0.037 |
| committed settlement JOIN outbox | Nested Loop + 两个 Seq Scan | 1 | 0.038 |
| runtime_ids FOR UPDATE | LockRows + Seq Scan（仅 1 行） | 1 | 0.045 |
| max existing match ID | Limit + Index Only Scan / game_match_pk | 1 | 0.035 |
| outbox claim + lease filter + SKIP LOCKED | Limit + LockRows + Sort + Nested Loop；outbox 顺扫、delivery PK 索引 | 1 | 0.096 |

这些是小型私有库的单次服务端查询计划与耗时，**不是 RPC 耗时、P99、百万行容量或生产 SLO**。4/2/1 行表选择 Seq Scan 合理；表增长、分布和并发变化后应重新测量。JSON 保留原始 buffers、cost、actual rows、planning/execution，本文不依靠截图判断索引。

## Concurrency / Ownership / Lifetime

Gateway network/request/Room owner 不等待 SQL、KDF 或 fsync。Room 状态只在 owner 线程变更，因此其 actor 状态不需要通过共享大锁防并发写；跨线程完成必须重新交回 owner。

PersistentStorage 有独立 Asio I/O 线程与一个有限 CPU/文件 worker；两者用 mutex、condition_variable 与有限容器交接。CPU 与磁盘工作轮换，避免连续 KDF 饿死结果落盘。默认 auth/lookup 共 64 个、待工作 128、spool 128 项/8 MiB、MMR cache 100000、ID 块 128，均有配置上界。failed 文件仍占配额；磁盘临时重写另有单条记录的有限额外空间，不宣称物理目录字节绝不超过逻辑 quota。

Room 的 PersistenceAttempt 只共享原子 outcome；callback CAS 一次并通过 weak State 唤醒 owner。stop 在 admission 锁下关闭接受与 wake 通道，晚回调不能再投向销毁的 owner。Adapter 回调不强持 adapter，避免循环；cancel handle 可跨线程，lookup followup handle 用 mutex 防止首个快速回复覆盖第二阶段取消句柄。

Python Worker 在 asyncio loop 上同步执行有限准入，才把 Database.run 提交到固定 executor；不会先进入无界 ThreadPool 队列。取消设置 observer 并通过独立有限 canceller 对当前连接取消。detach 在连接回池前完成，防止晚取消误伤下一位借用者；实际 SQL/取消未结束前不归还 worker 容量。UoW 与 Repository 只在所属线程、事务有效期内使用，返回 immutable DTO。get_for_result 的 PG 事务锁覆盖父行尚不存在的窗口，持有到整个 UoW commit/rollback；不会在返回 DTO 时提前释放。跨多个 match 的未来调用必须统一锁顺序，直接 create() 的原有语义不受此新入口自动保护。

正常 stop 关闭准入、取消 RPC、处理剩余已接受落盘任务，等待实际操作清理并 join 两线程；RPC、任务与回调都有明确终点。回调内销毁特殊路径仅做停机请求，再由最后线程持有的 State 收束，不能在自己的线程直接 join 自己。

## Invariants

- PG 是 inventory、对局与结算的权威；Redis 故障不改变权威资产。
- 同一 match ID 对应同一 roster、session/epoch、initialMmr、序号、末次方向、结果、checksum、版本及冻结时间；不同载荷不能覆盖旧结果。
- completed 当前服务端策略为每位参与者 item 1 加 10；aborted 不发奖。客户端不能提交任意奖励策略。
- match、settlement、余额、ledger 与 outbox 同事务；消费者只产生去重 receipt/审计投影。
- 任务获准入不等于完成落盘，落盘不等于 PG 提交确认；Room 不可用前两者提前宣布 Finished。
- 未知 COMMIT 保持相同 ID/UUID 重查或重放；不能为了“重试”生成新身份。
- attempt 上限、jitter、nextDue 保存在 spool；重启不恢复免费预算。终止 .failed 需要显式人工 requeue，Room 不自动无限重新接单。
- 历史查询要验证已认证 canonical player 属于 roster；不得仅凭客户端给出的 match ID 暴露其他玩家结果。

## Failure Paths

| 故障 | 实际行为与证据 | 边界 |
| --- | --- | --- |
| PG 暂停/关闭 | Room 保持 Settling，客户端拿不到过早终局；同一 Gateway 在 PG 恢复后提交并完成 | 测试是短时确定性故障，不是 5 分钟演练 |
| Redis 不可达 | DB 写入与奖励成功；派生投影失败有界记录 | 没有把 cache 当余额权威；未证明所有投影自动补齐 |
| Gateway 在 pending fsync 后 SIGKILL | 从同一私有 spool 重启发送同一结果；DB/奖励不重复 | 仅已 durable 的终局任务恢复；不是活跃 Room 全量恢复 |
| COMMIT 成功但回应丢失 | 同身份重试/查询得到既有回执，完整载荷冲突仍拒绝 | 不把网络 timeout 当回滚 |
| 预算耗尽/永久参数冲突 | .pending→.failed、fsync 目录、回调 false 一次；Room 终止阻塞，failed 保留配额 | operator requeue 是显式新预算，不自动解除 live Room 的终止阻塞 |
| spool 损坏/目录重复 owner/满额 | checksum/文件验证失败则 fail closed；flock 排他；有限准入拒绝 | 已接受但 fsync 前崩溃仍可能丢失，不能承诺 exactly-once admission |
| 请求断连/deadline/Session 被替换 | 撤销异步请求，晚完成不得安装旧会话或越过 owner fence | 已运行 KDF/SQL 的实际资源结束与客户端响应超时不是同一时刻 |
| outbox publisher 崩溃/重投 | 同事务 outbox、租约 UUID fencing、consumer receipt 去重，投影不二次发奖 | --publish 必须显式开启；默认不开 drain |

**libpq 14 限制：** Python 使用同步 psycopg/libpq，放在固定 worker，不在 asyncio loop 阻塞。statement/lock timeout 限 PG 服务端等待；libpq ≥17 的 cancel_safe 有 timeout，旧 libpq 的 legacy cancel 回退无法给远程网络黑洞提供硬时间上界。连接与容量保留到实际操作结束，避免假释放/误复用；因此这里不宣称所有远程故障下 stop/cancel 都有硬实时上限。本机私有 Unix socket 取消通过，不等于跨网硬取消得到证明。

## Trade-offs

本地 durable spool 使终局恢复不依赖 PG 当时在线，但把 Gateway 的私有文件目录纳入部署和容量管理。fsync 顺序保证已落盘记录可重放；其前提是保留相同目录、底层文件系统遵守 fsync，并且进程不把它放在易失临时卷中。磁盘故障时 fail closed 更容易解释，但需要操作恢复。

只保存终局而不持久化全部活跃 Room，把本阶段边界限制在 Day 29；online/session/grace 不会自动跨进程复活。ID 分块允许跳号，以换取 owner 路径无阻塞和跨进程不复用；并不追求连续编号。

固定 worker、有限 retries 和 .failed 牺牲无限等待的“最终一定成功”，换来容量和失败分类可解释。正常 DB 短时恢复可自动重放；预算耗尽需要人工决策，不用隐藏重试伪造高可用。

## Verification

本节已读取最终正常验收报告并核对本次已提交源码。Debug 为完整正常集合（排除 Performance），Release 为明确选择的相关 175 项；不将 Release 子集称为全部测试。

- Native PersistentStorageTest.*：5/5 focused 通过（1298 ms），真实本地文件系统与 loopback fixture；覆盖 canonical KDF/有限准入/取消、落盘先于 RPC、丢 ack 同身份重试、跨重启预算、failed 手动 requeue、配额/排他锁/损坏。该 fixture 不替代真实 PG 集成。
- [persistent-gateway-report.json](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/persistent-gateway-report.json)：真实 C++ Gateway + Python Storage + 私有 PG，TCP/WS 对局、RST 恢复、重启历史查询、PG down 保持 Settling、durable pending 后真实 SIGKILL、abort 无奖励；最终 4 场景通过（CTest 41.45 秒），3 completed + 1 aborted，7 次 Gateway 启动、真实 SIGKILL 后 2 次重启重放，0 repeated awards；4 条 outbox 最终 published，consumer projection 与 ledger 完全一致，Redis 全程不可达，最终玩家 42/43 的余额为 130/280，私有集群已清理。
- [storage-rpc-report.json](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/storage-rpc-report.json)：真实 PG + 实际服务子进程 + C++ probe；最终 7 组通过（CTest 12.19 秒），含相同/冲突并发请求、重启重放、Redis down、实际 PG 活跃查询取消与 worker 复用、opt-in publisher drain/去重/inflight stop。并发报告保留两个实际返回类型/status；要求一个 original ack 和一个 CONFLICT，并比较完整载荷、canonical 重读、每 match 的 ledger=2/settlement=1/outbox=1 与逐玩家 quantity/revision，未接纳额外 timeout 代替冲突。
- [repository-boundary-report.json](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/repository-boundary-report.json)：池满/排队有界、连接丢失恢复、真实延迟 FK COMMIT 23503、真实 SERIALIZABLE 40001、未知提交回应解析、cleanup 故障隔离；最终 12 组通过（CTest 9.69 秒）；16 个 pools 全部关闭，checked_out=0、idle_transactions=0、cluster_cleaned=true。新增真实身份锁回归覆盖 MAX64、2^63、同 ID 等待、不同 ID 独立、迁移 namespace 分离、commit/rollback/commit 失败后无残留。
- [settlement-outbox-report.json](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/settlement-outbox-report.json)：100 producer 重放、100 consumer 重投、租约过期/旧 publisher fencing、DLQ/requeue、6 个实际 SIGKILL 点（commit/publish/ack 前后），库存一次变化。
- [storage-migration-report.json](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/storage-migration-report.json)：空库 up/down、001–005、约束负例与回滚；完整 schema/catalog 快照保存在同目录。
- [day29-explain-report.json](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/day29-explain-report.json)：本次新跑 9/9 查询，包含身份锁；private cluster stop 与目录删除均 true，结束后 PG advisory locks=0，查询源码 SHA 与本次提交一致。

### 同 match 首次写入的真实唯一索引锁环：已修复

完整 Debug 第三轮曾为 715/716，其中 StorageRpcAcceptance 的异载荷并发断言失败。[原始失败日志](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/day29-debug-rpc-race-red.log) 与 [失败 JSON](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/storage-rpc-report.failed-fullnormal3.json) 保留在 build。紧密私有库复现捕获的是一个成功与一个 DEADLINE_EXCEEDED；安全服务端探针进一步定位为真正的 lock_timeout/55P03、attempts=1、elapsed≈1.106 秒、仍剩约 0.892 秒 RPC 预算。它不是双成功，也不是客户端先用完 2 秒。

诊断时只把私有 PG 的 deadlock_timeout 调为 100ms 并开 log_lock_waits；[PG 自身证据](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/storage-rpc-race-repro.detector100ms.json) 明确记录 deadlock detected、ShareLock 等待与 while inserting index tuple in relation game_match_state_uq。该证据支持本次的具体锁环：同一新 match 的 speculative INSERT 与随后状态更新的复合 UNIQUE 检查互相等待；原 lock_timeout=1000ms 与默认 detector=1000ms 竞争时，55P03 可能先返回，错过既有 40P01 全事务重试。官方 [PG14 唯一性检查说明](https://www.postgresql.org/docs/14/index-unique-checks.html) 解释了未提交冲突键必须等待另一事务结束的一般机制；具体锁环结论来自这里的实际 PG 日志，不由文档泛推。

修复在 repositories.py:353 的 get_for_result，由 server.py:269 在结果 UoW 第一行调用。先取得事务级 single-bigint advisory lock，再读取父行并创建/校验完整结果，从而保留父行不存在的身份。uint64→signed64 是双射：小于 2^63 保持原值，否则减 2^64；2^63→INT64_MIN，MAX64→-1。实际迁移使用 two-int key (1095910734,1296648018)，测试同时持有这个迁移 key 和同 bit pattern 的 match key，证明 namespace 分离；两者最终无残留。

锁持有至 commit/rollback，真实 commit 23503 失败后也归零。等待不会刷新 SERIALIZABLE snapshot：真实回归中等待方仍先遇 40001，再以完整 UoW 第 2 次成功，不能把 advisory lock 当作刷新快照。[身份锁回归证据](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/repository-identity-lock-report.json) 与最终 Repository 报告均覆盖这点。

[修复后紧密复现](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/storage-rpc-race-repro.json) 已恢复默认 detector=1000ms，连续两 case 都通过，且两种 payload 分别作为赢家出现；相同 payload 一个 original/一个 replay，不同 payload 恰有一个 original ack/一个 CONFLICT，完整结果与库存/ledger/receipt/outbox 一致，最后 worker active=0、checked_out=0、private cluster clean。最终完整 Debug 又覆盖该用例通过。生产预算未修改，未把 55P03 扩充为可接受 CONFLICT；所有临时 DEBUG 探针已移除。此修复覆盖当前保存结果入口；直接 create() 或未来跨聚合事务仍须遵守明确的锁协议与顺序。

### 测试故障的 red/green 证据

最终验收期间另修正两项测试假设，保留实际业务断言，没有改生产 JWT 时间语义或生产事务重试预算：

1. **WSL 墙钟回拨影响测试 token。** Room 恢复场景在第 220 行重用刚签发的 JWT；注入 6 秒墙钟回拨时，[before 日志](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/day29-room-clock-reversal-before.log) 实际报 ERR 1003。仅 test-only AuthTestProfile 的 presence 配置改为固定 epoch + steady elapsed，token 过期仍随真实经过时间推进；生产 JwtTokens 未改变。[after 日志](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/day29-room-clock-reversal-after.log) 保留完整 20Hz、sequence fences、ABA/JWT recovery 与独立 checksum 断言通过。[15 个 auth/presence/Room transports](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/day29-room-clock-focused.log) 与 [5 个 matchmaking transports](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/day29-room-clock-match.log) 共 20 项通过。这里证明测试摆脱宿主校时干扰，不宣称生产 JWT 对任意墙钟回拨无影响。
2. **有限锁等待可以拒绝有资金的命令。** 100 worker × 10 commands 不应把“余额足够”等同“每次有限尝试都必须成功”。AssetTransferTest 逐条收集 ack 或严格分类的错误，校验并发阶段成功命令对应的余额/revision/完整 receipt，所有拒绝 UUID 不得有 receipt；静默后每个拒绝 UUID 仅重交一次，再检验全部 1000 个命令的最终余额、完整回执与资产守恒。除有限 40001 serialization 预算耗尽外，契约已有的最终 lock_timeout/55P03 也必须接纳：之前只能是 40001，最终 55P03 不自动重试，attempt/delay/jitter 精确核对。[asset-transfer-report.json](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/tests/storage/asset-transfer-report.json) 的真实 50 ms 锁等待 oracle 给出 attempts=1、elapsed≈57ms、55P03、delays=[]；失败余额与 receipt 不变。最终该 100 worker/1000 commands 运行报告 concurrent_acknowledged=1000、concurrent_rejected=0、quiescent_resolutions=0；独立确定性拒绝/恢复用例仍验证有限失败的原子性。该测试不把拒绝计为并发成功，也没有用无上限循环或放宽预算使测试变绿。

Release 已完成的相关验收为 **175/175，0 failed，37.96 秒**；[Release 日志](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/day29-release-acceptance.log) 保留实际选择的测试。Release 精确命令/范围见下；最终 Debug 为 716/716、0 failed、307.27 秒，以上两个测试修正及真实锁环修复均已包含。

最终正常验收命令（当前机器的 helper 直接执行下面对应的 CMake/CTest argv，失败即退出）：

~~~sh
cd /home/wzt/ArenaServer
python3 .cache/day29-acceptance.py debug
# 对应：
cmake --build build -j4
ctest --test-dir build -E Performance --output-on-failure -j4

python3 .cache/day29-acceptance.py release
# 对应相关选择：
cmake --build build-release -j4
ctest --test-dir build-release -R 'MessageDispatch|PersistentStorage|OnlineProtocol|OnlineRegistry|MatchQueue|RoomService|FullJourney|RoomTransport|OnlinePresence|MatchmakingTransport|AccountLoginTransport' --output-on-failure -j4

# 独立 EXPLAIN 采集与此前 focused adapter 运行：
.cache/storage-venv/bin/python build/tests/storage/day29_explain.py
build/tests/arena_tests --gtest_filter=PersistentStorageTest.* --gtest_color=no
~~~

[Debug 日志](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/build/day29-debug-acceptance.log)：716/716、0 failed、307.27 秒。Release 日志如上：175/175、0 failed、37.96 秒。CTest 包含 PostgresStorageMigrations、RepositoryTransactionBoundary、SettlementOutboxAcceptance、StorageRpcAcceptance、PersistentGatewayJourney、RedisCacheAcceptance。

收口证据 SHA-256（本地文件可重新校验）：

| 文件 | SHA-256 |
| --- | --- |
| build/day29-debug-acceptance.log | cf5237d5b3c5b027c73dbf9415c7edfa1d8d93963102161e59b1ac3fb0f14336 |
| build/day29-release-acceptance.log | 52705804ed31c29856b231b0438c473bcc3dda0b608d2d6a96d4c6b278f2ee4f |
| build/tests/storage/day29-explain-report.json | 78c4bc72fcf267be0c1e1d1a6847a7dd8d8bff4ad407d891814b9df7049a6d78 |
| build/tests/storage/repository-boundary-report.json | ed9dc671a2ddc070ecafb736398961bd1ddecdd39f783302779b2bf87d1ecc43 |
| build/tests/storage/storage-rpc-report.json | 5b5c4206cd11175a809070c45c1c1bcbd2a1b57a3a24109fea2326fc7dcb49b8 |
| build/tests/storage/persistent-gateway-report.json | f53d46210660bbb504db089942acce576332f5824f593acea9a0d1b306b23d68 |

仍明确保留的实现/验证边界：远程 libpq14 同步 I/O 与 legacy cancel 没有硬时间上界；fsync 前的准入任务、活跃 Room、进程间 session/全局 epochs 恢复仍属未来 Day33/36。按 normal-only 范围，本次没有跑长期 soak、500 局、50 次随机重启、5 分钟 PG/Redis 中断、10 分钟 backlog 清空或 sanitizer，不能由少量正常验收替代这些扩展门槛。

## Related Knowledge

本篇不新增工具教程。可复用原理与本项目事实分别集中在本篇 [[#Concurrency / Ownership / Lifetime]]、[[#Invariants]]、[[#Failure Paths]]；DDL、查询计划与复现命令见 [[#Data / State Changes]] / [[#Verification]]。

相关实现：[transactions.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/transactions.py) 的 retry budget 与未知提交分类、[settlement.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/settlement.py) 84/171 行的同事务奖励/稳定回执、[outbox.py](file://wsl.localhost/Ubuntu/home/wzt/ArenaServer/services/storage/outbox.py) 70 行的 SKIP LOCKED 与 lease fencing。每个结论都应回到当前源码和机器报告复核，不把“exactly once”泛化为所有请求、所有崩溃窗口都不丢失。
