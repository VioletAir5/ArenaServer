# Day23｜2026-10-26 周一｜PostgreSQL 数据模型与迁移

[Day22](Day22.md) · [逐日目录](README.md) · [Day24](Day24.md)

## A. 当天工程目标

**原计划主线：** 设计 account/player/inventory/match/settlement/outbox；写 up/down migration

**原计划硬验收：** PK/FK/unique/check 完整；迁移可从空库应用和回滚；有测试数据

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

数据库约束是并发写入下最终正确性边界，应用“先查询是否存在”会竞态。PK标识行，FK禁止悬空引用，UNIQUE承载幂等/名称唯一，CHECK限制单行值；跨多行资产守恒仍需事务。索引是访问路径，不保证优化器总使用；低选择性/小表顺扫可能更合理。[PostgreSQL约束说明](https://www.postgresql.org/docs/current/ddl-constraints.html)。

## C. 需求拆解

**以下全为待实现方案，候选表与SQL均不存在于当前仓库。**
1. account：id、规范化account_name唯一、password_digest；player：id、account_id FK且unique（先按一账号一角色）；统一timestamptz存审计时间，业务ID与内存strong ID转换检查范围。
2. inventory：(player_id,item_id)复合PK、quantity非负；match：match_id PK、结果版本/状态；match_player以(match_id,player_id)唯一存参与者，避免两列player1/player2难扩展。
3. settlement：settlement_id PK、match_id UNIQUE、payload_hash、status；ledger记录每次资产delta与来源settlement，UNIQUE(settlement_id,player_id,item_id)防同项重复。
4. outbox：event_id PK、aggregate_id、event_type、schema_version、payload、created_at、available_at、published_at、attempts，payload有应用大小界限。
5. migration按依赖顺序up；down逆序，生产数据破坏性回滚需策略而非盲drop。每版记checksum，失败不得留下部分schema；seed与结构迁移分开。
6. 给FK查询侧和outbox待发布扫描设计索引；用代表性100万行数据EXPLAIN，不把“出现Seq Scan”一律判失败。

## D. 核心实现原理

最小约束示例（教学SQL，须先在隔离测试库执行）：

```sql
CREATE TABLE arena_demo_player (
  player_id bigint PRIMARY KEY CHECK (player_id > 0)
);
CREATE TABLE arena_demo_inventory (
  player_id bigint NOT NULL REFERENCES arena_demo_player(player_id),
  item_id bigint NOT NULL CHECK (item_id > 0),
  quantity bigint NOT NULL CHECK (quantity >= 0),
  PRIMARY KEY (player_id, item_id)
);
```

这是逐步起点，不是完整migration。下一步先写负例：无player插inventory、重复复合键、负quantity均失败；再加match/settlement/ledger/outbox。金额/数量用整数最小单位并验溢出，不用float。

内存ID当前uint64而PG bigint有符号，必须选“限制到INT64_MAX”或numeric/文本编码并明确索引代价，不能静默cast。跨服务FK在同库部署阶段有价值，拆库后改owner API与事件，不应让FK成为服务直读表借口。替代全JSON表灵活，但关键约束和查询难下沉。

## E. 对照当前真实源码

当前Storage只有README占位，文中还列MySQLAdapter目标；新计划改PostgreSQL是计划变化，不能声称已有MySQL迁移。根CMake未引入Storage target，未见migration、SQL schema或数据库client依赖。可复用领域strong ID与Settlement状态概念，但它们不负责持久化。

实际源码节选：[services/storage/README.md](../../../services/storage/README.md)，第 3 行起。

```text
Target components: DataAccessFacade, RedisAdapter, PersistenceCoordinator, MySQLAdapter. No implementation exists yet.

This directory is reserved for the storage container in docs/architecture/workspace.dsl. Add its own CMake target, executable, and tests when implementation begins.
```

实际源码节选：[domain/include/arena/domain/Settlement.h](../../../domain/include/arena/domain/Settlement.h)，第 13 行起。

```cpp
    enum class State : std::uint8_t
    {
        Pending,
        Applying,
        RetryWait,
        Committed,
        Failed
    };
    enum class Event : std::uint8_t
    {
        BeginApply,
        CommitConfirmed,
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "Lifecycle"
# 仅在已提供隔离测试库和迁移文件后，才执行本日DDL；当前没有数据库测试target
psql --version
```

现有Lifecycle只护领域模型，不能证明SQL。待实现后空库up→seed→down→up连续20次；每个PK/FK/unique/check负例明确失败，事务中途失败schema无半成品。100万行关键查询保存EXPLAIN JSON与估算/实际行数，解释意外全扫原因。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 先查名称再insert为何不安全？
2. uint64到bigint有什么范围问题？
3. CHECK能否保证跨行资产总额？
4. down migration为何不一定可无损回滚？

## H. 不依赖 AI 的实践任务

独立为背包三表（player/item/inventory）写up/down与五个约束负例，在一次性数据库中循环20次。验收失败事务不留表/数据半成品，数量非负、引用有效，输出schema dump diff；不在原项目加业务实现。

## I. 实现状态

- **尚未实现：** PostgreSQL模型、migration、seed及约束/访问路径验收。
- **已实现且有证据：** 可映射的领域ID/状态模型，Storage明确占位。
- **无法确认：** 任何PG连接/运行版本/测试库；psql命令未在本轮执行。
- **待实现方案：** 本页表和SQL是教学建议，不是现有接口。

### 原计划阅读与个人训练边界

原理阅读：[PostgreSQL Constraints](https://www.postgresql.org/docs/current/ddl-constraints.html) + [PostgreSQL Indexes](https://www.postgresql.org/docs/current/indexes.html)：约束是正确性，索引是访问路径

成熟源码阅读：[PostgreSQL indxpath.c](https://github.com/postgres/postgres/blob/master/src/backend/optimizer/path/indxpath.c)：解释有索引仍可能顺序扫描

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[业务服务](../09-游戏业务服务架构.md) · [技术债](../14-当前实现状态与技术债.md)。
