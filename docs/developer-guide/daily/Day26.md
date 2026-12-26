# Day26｜2026-10-29 周四｜Redis session、排行榜与 TTL

[Day25](Day25.md) · [逐日目录](README.md) · [Day27](Day27.md)

## A. 当天工程目标

**原计划主线：** 实现 session TTL、sorted-set leaderboard、pipeline 批量查询

**原计划硬验收：** TTL 到期行为可测；热点 key/大 value 有上限；降级时不破坏资产正确性

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

Redis TTL控制逻辑可见期，键过期不保证在精确那一毫秒物理回收；读路径和后台过期共同工作。[EXPIRE契约](https://redis.io/docs/latest/commands/expire/)。Sorted Set按score排序，适合排行榜；score为双精度，超大整数需明确精度范围。pipeline批量发命令减少RTT，但不保证事务原子性。[Pipeline说明](https://redis.io/docs/latest/develop/using-commands/pipelining/)。

## C. 需求拆解

**待实现方案，RedisAdapter尚不存在。**
1. 定key命名/版本：session:{playerId}保存session/epoch/expiry且有TTL，leaderboard:{season}保存score；key/value、batch和在途请求都有界。
2. 写session使用原子SET value PX ttl，不拆成SET后EXPIRE留下崩溃永生key；续期/删除必须比较session epoch，旧连接不能续/删新会话。
3. 进程内OnlineRegistry仍是当前权威；迁到共享Redis前需明确CAS脚本/单owner及失联策略，不能让两个权威各自踢旧。
4. 排行榜从PG已提交结算事件派生，按eventId去重后更新；资产真源留PG，Redis不可用只影响派生读。
5. pipeline保存请求顺序索引与结果映射，批量限制字节/数量，超时后连接响应流需排空或丢弃，不能把旧回复给新请求。
6. Redis down时限并发/熔断，不把失败命令无限放进内存；返回缓存不可用或受控降级。

## D. 核心实现原理

教学命令（仅一次性Redis中的demo key，不是当前应用集成）：

```bash
redis-cli SET arena:demo:session:1 '{"session":7,"epoch":3}' PX 5000
redis-cli PTTL arena:demo:session:1
redis-cli ZADD arena:demo:ranking 1500 player-1 1600 player-2
redis-cli ZREVRANGE arena:demo:ranking 0 99 WITHSCORES
```

并发删session不能“先GET比较再DEL”，中间新登录可能替换；需要同Redis原子操作校验值再变更。TTL只是租约，不自动解决旧请求提交，仍需fencing epoch传到实际业务owner。

10万session集中同TTL会过期风暴，续期加入有限抖动但不得超过JWT有效期。排行榜重建可慢，资产写不允许缓存成功DB失败；先DB commit再派生更新，丢响应可按eventId重复处理。替代纯内存排行榜低延迟但跨进程与重启丢失，当前尚未做该选择。

compare-and-delete可用短Lua脚本在Redis内完成“读身份→匹配→删除”；[Redis脚本原子执行说明](https://redis.io/docs/latest/develop/programmability/eval-intro/)也提醒脚本执行期间会阻塞其他活动。因此脚本必须O(1)/小输入，明确KEYS参数，不能扫描所有session。原子隔离不等于任意脚本错误会自动撤销此前所有写，先校验所有输入再变更；脚本缓存丢失需处理NOSCRIPT重载。

## E. 对照当前真实源码

当前OnlineRegistry用mutex和内存记录，session/grace完全不依赖Redis。Storage README把RedisAdapter列目标；没有Redis client/TTL/排行榜实现。把本页key加入文档不表示代码已支持。

实际源码节选：[services/storage/README.md](../../../services/storage/README.md)，第 3 行起。

```text
Target components: DataAccessFacade, RedisAdapter, PersistenceCoordinator, MySQLAdapter. No implementation exists yet.
```

实际源码节选：[services/gateway/include/net/OnlineRegistry.h](../../../services/gateway/include/net/OnlineRegistry.h)，第 40 行起。

```cpp
    /// Monotonic authority generation that fences older connections.
    std::uint64_t epoch;
};
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "OnlineRegistry|OnlinePresence"
# 下列仅检查外部工具是否存在，不证明应用集成
redis-cli --version
```

待实现后10万TTL逻辑误差≤1秒、100万排行榜top100 P99≤20ms、pipeline RTT降80%、bigkey<1MB；停Redis/300ms延迟/2MB value/断链，检查DB资产零丢失重复且队列有界。区分测量logical expiry与物理内存释放，不错误承诺后台毫秒回收。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. pipeline为何不原子？
2. GET比较再DEL为何会删新session？
3. TTL为何不能替代epoch？
4. Redis down时哪些功能可降级、哪些必须拒绝？

## H. 不依赖 AI 的实践任务

独立写原子compare-and-delete脚本测试，旧epoch删除与新epoch安装并发。验收新值永不被旧删除/续期，TTL始终存在；再测试pipeline中一条错误不使结果索引错位。

## I. 实现状态

- **尚未实现：** Redis session/排行榜/pipeline/TTL与降级。
- **已实现且有证据：** 进程内epoch/grace可作为未来迁移语义。
- **待实现方案：** keys/脚本契约/命令仅教学。
- **待验收：** 诊断台10万TTL/百万榜/RTT与资产不变量。

### 原计划阅读与个人训练边界

原理阅读：[Redis data types](https://redis.io/docs/latest/develop/data-types/) + [Redis EXPIRE](https://redis.io/docs/latest/commands/expire/) + [Redis pipelining](https://redis.io/docs/latest/develop/using-commands/pipelining/)

成熟源码阅读：[Redis expire.c](https://github.com/redis/redis/blob/unstable/src/expire.c)：读 activeExpireCycle 时间预算与过期风暴

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[认证与Session](../07-认证与Session管理.md) · [技术债](../14-当前实现状态与技术债.md)。
