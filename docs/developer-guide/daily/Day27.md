# Day27｜2026-10-30 周五｜Cache-aside、singleflight 与雪崩保护

[Day26](Day26.md) · [逐日目录](README.md) · [Day28](Day28.md)

## A. 当天工程目标

**原计划主线：** 实现 cache miss 合并、随机 TTL、negative cache、超时降级

**原计划硬验收：** 1000 并发同 key 回源次数受控；Redis 故障时 DB 不被瞬间打穿

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

Cache-aside是读缓存、miss回真源、写后失效/更新。缓存一致性有窗口，不能用缓存值决定不可逆资产操作。singleflight合并同key并发miss：一个leader回源，多waiter共享结果；它不是全局锁，更不是永久cache。负缓存只表示短期不存在，不能掩盖权限/网络错误。

雪崩是大量key同时失效，击穿是热点key miss，穿透是不存在key洪泛，三者要分别设置策略。

## C. 需求拆解

**以下为待实现方案，当前无cache实现。**
1. CacheEntry含value/dataVersion/expiry，NotFound与Unavailable区分；value受尺寸上限。
2. inflight[key]持shared Flight，含generation/leader deadline/waiters/完成态；map mutex只覆盖查建，不覆盖DB。
3. 首个miss成为leader，其他注册bounded waiter；每waiter独立deadline，某waiter取消不应误取消所有调用者。
4. leader成功/失败/异常/取消都经finishOnce广播并按(key,generation)条件erase，旧leader晚回调不能删新Flight。
5. TTL在基准上下做有限jitter，NotFound短TTL且创建成功主动invalidate；错误不负缓存。跨key回源用semaphore/有界worker限制DB QPS。
6. Redis故障快速熔断，允许可接受陈旧值的读或明确失败；禁止无限绕过Redis全部冲DB，禁止资产只写缓存。

## D. 核心实现原理

候选接口（教学伪代码）：

```cpp
// 均不存在于当前仓库。
using ReadResult = expected<VersionedPlayerView, ReadError>;
bool asyncGetPlayer(PlayerId id, Deadline deadline,
                    CancelToken cancel, Completion<ReadResult> done);
// bool=false表示未接受；accepted后done恰好一次。
// DataVersion在PG写事务提交后单调更新。
```

最危险竞态是leader A超时、Flight被替换为B、A晚回调erase(key)把B删掉；generation或shared Flight身份比较和请求dispatcher同理。completion不得在map锁内执行，否则waiter回调再读相同key死锁。promise失败必须set_exception/typed result，不可让所有future永久等待。

随机TTL只能分散时间，不能限制总体回源；singleflight只能合并同key，随机key攻击仍需全局并发预算。替代长期锁住key回源易实现但占线程、易锁泄漏；异步共享Flight更灵活但取消协议更复杂。

## E. 对照当前真实源码

当前可迁移的机制是RequestDispatcher的id+generation和weak completion、ThreadPool的任务执行；它们不是singleflight。未见Redis/PG client或CacheAside类，不能以本页伪代码命名真实路径。

实际源码节选：[services/gateway/src/net/RequestDispatcher.cpp](../../../services/gateway/src/net/RequestDispatcher.cpp)，第 107 行起。

```cpp
            found->second.generation != ticket)
            return;
        auto entry = std::move(found->second);
        pending.erase(found);
        entry.timer.reset();
        if (ConnectionClock::now() >= entry.deadline)
            result = std::unexpected(arena::protocol::ERR_TIMEOUT);
        respond(channel, entry.metadata, std::move(result));
```

实际源码节选：[services/storage/README.md](../../../services/storage/README.md)，第 3 行起。

```text
Target components: DataAccessFacade, RedisAdapter, PersistenceCoordinator, MySQLAdapter. No implementation exists yet.
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "MessageDispatch|ThreadPool"
# Cache/singleflight集成测试尚无target；先完成PG/Redis与隔离fixture
```

待实现后1000并发同key DB回源≤2，hit P99≤10ms/miss≤100ms，TTL分散≥20%；Redis down时DB QPS≤正常峰值2倍。注入leader超时/异常/取消、1万key同时过期、随机不存在key洪泛；所有waiter终结、inflight归零，负缓存创建后失效。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. singleflight为何挡不住随机key穿透？
2. 旧leader怎样误删新Flight？
3. 一个waiter取消能否取消全部回源？
4. 负缓存为何不能保存Unavailable？

## H. 不依赖 AI 的实践任务

独立写FakeLoader的singleflight模型：leader A延迟、全部waiter超时、新leader B创建、A最后完成。验收B不被删，所有accepted waiter恰终结一次，map与waiter上限可测，callback可重入不死锁。

## I. 实现状态

- **尚未实现：** cache-aside/singleflight/TTL jitter/negative cache与故障降级。
- **已实现且有证据：** dispatcher generation提供可迁移竞态模式。
- **待实现方案：** 候选async接口和Flight状态。
- **待验收：** 同key回源、延迟/TTL/DB放大全部指标。

### 原计划阅读与个人训练边界

原理阅读：缓存一致性窗口、穿透/击穿/雪崩；定义哪些数据禁止只存缓存

成熟源码阅读：[hiredis async example](https://github.com/redis/hiredis/blob/master/examples/example-libevent.c)：理解异步命令与 event loop，策略留在业务层

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[独立开发](../13-独立功能开发指南.md) · [技术债](../14-当前实现状态与技术债.md)。
