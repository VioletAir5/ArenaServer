# Day29｜2026-11-01 周日｜持久化闭环 v0.4

[Day28](Day28.md) · [逐日目录](README.md) · [Day30](Day30.md)

## A. 当天工程目标

**原计划主线：** 把玩家、对局结果、结算接入 PG/Redis；跑断库/重启恢复演练

**原计划硬验收：** 完整对局后数据可查询；重启不重复结算；形成 schema/EXPLAIN/故障报告

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

持久化闭环的终点是重启后能查询同一对局与结算且不重复资产副作用，不是“收到成功响应”。需要区分真源（PG账务/结果）、派生状态（Redis榜）、可丢失瞬态（socket）与需恢复控制事实（未完成outbox）。故障演练应检业务不变量而非只检进程存活。

## C. 需求拆解

**待实现方案，依赖Day22闭环及Day23–28全部完成。**
1. 绑定真实账号Repository到LoginAuthenticator，清除生产Unavailable入口；player/asset从PG加载到owning DTO。
2. Battle完成以稳定match_id/settlement_id提交Storage，事务保存结果/ledger/outbox；响应丢失时同key查询结果，不能重建新结算。
3. Redis只消费已提交事件；重启先连接PG与校验schema，恢复publisher/consumer，再发布ready；缓存按dataVersion重建。
4. 先写机器人500局正常核对SQL，再写随机重启50次history，检查唯一结算、资产总量与参与者结果。
5. PG/Redis分别中断5分钟，记录哪些读可陈旧、哪些写拒绝、哪些已接受请求结果未知；恢复有有限并发和退避。
6. 保存schema dump、EXPLAIN、trace、DB/cache版本、backlog/FD/RSS曲线，tag对应commit与配置。

## D. 核心实现原理

恢复不能把旧缓存写回PG，否则会反向污染真源。缓存读取携带版本，事件乱序时旧version不得覆盖新version；清缓存是派生重建手段，不能用于“修复”账务。数据库不可用时不要假装内存结算成功后无界排队，除非另有明确可靠日志与acceptance契约。

崩溃后上游请求可能处于“结果未知”：先查settlement_id，已提交返回原结果，未提交可重试同key。Settlement状态机revision只在内存，进程重启归零不能作全局幂等证据。服务退出drain也不能替代crash恢复。

替代先写Redis异步回PG低延迟但改变持久性承诺，丢缓存/队列会丢资产。当前计划优先PG事务真源，这个权衡应进ADR，容量不足以限流/排队预算处理，而不是悄悄弱化正确性。

## E. 对照当前真实源码

当前主程序有epoll/Asio装配和信号grace stop，没有PG/Redis依赖；Storage占位，Battle/Settlement未形成运行结算。因此v0.4全目标尚未实现。ApplicationLifecycle仅能证明当前应用生命周期，不证明持久恢复。

实际源码节选：[services/gateway/app/main.cpp](../../../services/gateway/app/main.cpp)，第 320 行起。

```cpp
    std::shared_ptr<OnlineRegistry> online;
    std::shared_ptr<MatchmakingService> matcher;
    std::shared_ptr<RoomService> rooms;
    OnlineRegistryConfig onlineConfig;
    std::uint16_t tcpPort = 8888;
    std::uint16_t wsPort = 8889;
```

实际源码节选：[services/storage/README.md](../../../services/storage/README.md)，第 3 行起。

```text
Target components: DataAccessFacade, RedisAdapter, PersistenceCoordinator, MySQLAdapter. No implementation exists yet.

This directory is reserved for the storage container in docs/architecture/workspace.dsl. Add its own CMake target, executable, and tests when implementation begins.
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "ApplicationLifecycle|AccountLoginTransport_|MatchmakingTransport_|RoomTransport_"
# 持久化整合/Compose故障演练当前不存在，不能用上述绿灯替代
```

待实现后500局PG结果全可查，随机重启50次0重复/0资产差；PG/Redis各停5分钟有可解释降级，恢复backlog10分钟归零。按trace检查commit前后丢响应，保存SQL invariant而非只看客户端返回数。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 客户端超时为何仍可能已结算？
2. 旧缓存恢复为何不能反写真源？
3. 应用grace stop为何不证明crash恢复？
4. 如何证明50次重启未重复奖励？

## H. 不依赖 AI 的实践任务

独立设计一份可重复恢复runbook：固定seed/数据集、每个kill点、查询不变量、清理隔离资源与产物目录。验收任何失败能定位到match/settlement/event ID，能区分未提交与已提交未响应，不使用“重跑到绿”覆盖证据。

## I. 实现状态

- **尚未实现：** PG/Redis持久化闭环、崩溃恢复与v0.4交付。
- **部分实现：** 当前内存业务部件与应用优雅退出。
- **无法确认：** 500局/50次重启/数据库演练报告或Release tag。
- **待实现方案：** 本页装配与恢复顺序。

### 原计划阅读与个人训练边界

原理阅读：[PostgreSQL EXPLAIN](https://www.postgresql.org/docs/current/using-explain.html) + [PostgreSQL Transaction Isolation](https://www.postgresql.org/docs/current/transaction-iso.html)：用证据验证访问路径

成熟源码阅读：[PgBouncer pooler.c](https://github.com/pgbouncer/pgbouncer/blob/master/src/pooler.c) + [Redis expire.c](https://github.com/redis/redis/blob/unstable/src/expire.c)：池耗尽与缓存故障边界；打 v0.4 tag

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[完整请求生命周期](../12-完整请求生命周期.md) · [技术债](../14-当前实现状态与技术债.md)。
