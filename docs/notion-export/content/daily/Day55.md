<table-of-contents />


计划日期：2026-11-27；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day54](Day54.md) · [Day56](Day56.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：实现 Redis ZSET 排名、稳定 tie-break、赛季冻结、批量持久化。

交付判据：同分顺序稳定；翻页无重复/遗漏；结算重试不重复发奖。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

排行榜必须有总序：score相同仍用稳定唯一tie key。Redis ZSET score采用浮点表示，不能任意把64位整数、时间和ID塞进小数位而假设精度足够。成员字节序tie-break不自动等于业务要求的数值ID顺序，编码要明确。

Cursor pagination只在排序规则和快照边界明确时避免重复/遗漏；动态榜上边读边写，单靠last_score,last_id也无法保证“遍历某时刻全部成员”，需冻结榜/版本快照。结算是批次进度与逐人奖励幂等两层问题，pipeline不提供事务原子性。

原计划底层阅读：排序稳定性、cursor pagination、快照与幂等。

原计划成熟源码阅读：[Redis expire.c](https://github.com/redis/redis/blob/unstable/src/expire.c) + [Debezium outbox example](https://github.com/debezium/debezium-examples/tree/main/outbox)：组合缓存生命周期与事件结算。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **异步｜共享 future 与多消费者**（C55）— 速览：shared_future 可复制并允许多个等待者观察同一结果，但结果对象本身的并发访问仍需满足线程安全要求；口述：①future::get 与 shared_future::get 的生命周期差异是什么？②ArenaServer 配置加载结果如何广播给多个子系统？；深挖：[cppreference shared_future](https://en.cppreference.com/w/cpp/thread/shared_future.html)
  - [ ] **同步｜读写锁与饥饿**（L55）— 速览：读写锁允许并发读，但优先策略和高争用可能导致饥饿或吞吐下降；口述：①升级读锁为什么危险？②ArenaServer 全局索引应如何用基准选择锁？；深挖：[pthread_rwlock_rdlock(3)](https://man7.org/linux/man-pages/man3/pthread_rwlock_rdlock.3p.html)
  - [ ] **网络｜一致性哈希负载均衡**（N55）— 速览：一致性哈希按请求 key 选择后端，在成员变化时减少重映射；它只能提供粘性倾向，仍需处理热点、权重、故障摘除与状态所有权 epoch；口述：①ring hash 与随机/round-robin 的流量特征有何区别？②ArenaServer 如何按 player_id 粘到 Lobby，同时在实例摘除时避免旧状态冲突？；深挖：[Envoy Ring Hash Load Balancing](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/load_balancers#ring-hash)
  - [ ] **体系结构/系统｜Feature Flag 与灰度发布**（S55）— 速览：feature flag 将代码部署与功能启用分离，可按群体逐步放量；旗标是运行时配置和技术债，必须有所有者、默认值、审计和删除期限；口述：①灰度、金丝雀和 A/B test 的目标有什么不同？②ArenaServer 新匹配算法如何保证同一玩家会话稳定分组且异常时快速回退？；深挖：[OpenFeature Specification](https://openfeature.dev/specification/)
  - [ ] **算法与数据结构｜HyperLogLog**（A55）— 速览：利用哈希前导零极值估计基数，分桶与偏差修正换取固定小内存；口述：①为何前导零反映基数？②怎样估计日活去重玩家数？；深挖：[HyperLogLog Paper](https://algo.inria.fr/flajolet/Publications/FlFuGaMe07.pdf)
  - [ ] ⭐ **数据库｜Redis Pipeline**（D55）— 速览：流水线批量发送命令减少往返次数，但不提供事务原子性且批次过大会占内存；口述：①与MULTI/EXEC区别？②批量刷新在线状态怎样定批次？；深挖：[Redis Pipelining](https://redis.io/docs/latest/develop/use/pipelining/)
  - [ ] **分布式系统进阶｜CRDT**（X55）— 速览：满足交换、结合、幂等的合并使副本无需协调即可收敛，但语义受限；口述：①状态型与操作型区别？②跨区在线计数能否用？；深挖：[CRDT Paper](https://inria.hal.science/inria-00555588/document)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 39）：C39 / L39 / N39 / S39 / A39 / D39 / X39；第2组（Day 23）：C23 / L23 / N23 / S23 / A23 / D23 / X23；第3组（Day 7）：C07 / L07 / N07 / S07 / A07 / D07 / X07。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：设计数据结构，4题）**：1. [173 BST Iterator](https://leetcode.cn/problems/binary-search-tree-iterator/)（Medium）　2. [341 Flatten Nested List Iterator](https://leetcode.cn/problems/flatten-nested-list-iterator/)（Medium）　3. [380 Insert Delete GetRandom O(1)](https://leetcode.cn/problems/insert-delete-getrandom-o1/)（Medium）　4. [460 LFU Cache](https://leetcode.cn/problems/lfu-cache/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
- [ ] **收尾**：更新 README/ADR/性能或故障证据，写三句复盘：今天交付、最大风险、明天第一步。
</toggle>

## C. 需求拆解

按表中顺序落地。新增接口均为**待实现教学设计**；已存在的名称在 E 节给出依据。

<table header-row="true">
	<tr>
		<td>解决问题</td>
		<td>类 / 函数边界</td>
		<td>数据结构</td>
		<td>输入 → 输出</td>
		<td>实现顺序与边界</td>
	</tr>
	<tr>
		<td>定义排名总序</td>
		<td>RankKeyCodec</td>
		<td>整数score、固定宽tie key</td>
		<td>player score → 可比较键</td>
		<td>边界精度先测试；禁止未经证明的浮点拼位</td>
	</tr>
	<tr>
		<td>分页一致性</td>
		<td>RankCursor</td>
		<td>season/snapshot_version/next_rank</td>
		<td>cursor → page+next</td>
		<td>最小方案固定冻结榜ZRANGE rank区间；实时复合seek需额外索引</td>
	</tr>
	<tr>
		<td>赛季冻结</td>
		<td>SeasonStateMachine</td>
		<td>Open/Freezing/Frozen/Settling/Closed</td>
		<td>截止事件 → immutable榜</td>
		<td>拒绝旧season写，记录输入cutoff/epoch</td>
	</tr>
	<tr>
		<td>奖励ledger</td>
		<td>SettlementWorker</td>
		<td>season/player/rewardVersion唯一键</td>
		<td>排名 → 原子奖励结果</td>
		<td>业务资产与幂等记录同事务；重复消费安全</td>
	</tr>
	<tr>
		<td>批量推进与缓存</td>
		<td>SettlementCheckpoint</td>
		<td>cursor、批次统计、outbox</td>
		<td>半批crash → 继续</td>
		<td>checkpoint只表示已提交进度；Redis缓存失效可重建</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

先把排序实现成纯函数与小数据oracle，再接ZSET。若业务为分高优先、同分先达成优先、再player id，必须为每个维度明确升降序、溢出/精度和字段长度。Redis同score按member字典序排列只能覆盖你明确编码出来的顺序；[ZADD精度说明](https://redis.io/docs/latest/commands/zadd/)说明score是64位double、整数精确区间为±2^53（本轮核对）。若用十进制文本ID不补齐，10可能排在2前面。数据源与缓存谁权威也要先决定，不能Redis丢数据就丢资产结算依据。

冻结点用season epoch与输入cutoff阻挡迟到成绩，产生一个不可变版本供分页与结算。游标含snapshot版本，动态榜分页可提供“尽力实时视图”，但不能同时宣称零遗漏的固定全集；若验收要求全量遍历0丢重就用冻结快照。旧榜冻结后不再受新赛季写入影响。最小可落地方案使用不可变ZSET榜键，cursor包含snapshot_version与next_rank；每页按该版本ZRANGE的固定rank区间读取并返回新cursor，过期版本明确拒绝。这个rank位置只因榜已冻结才稳定。实时复合score/tie seek需要额外索引，不能假定BYLEX可跨不同score提供总序：[ZRANGE官方契约](https://redis.io/docs/latest/commands/zrange/)说明BYLEX有所有元素同score的前提（本轮核对）。

发奖按(season_id,player_id,reward_rule_version)唯一键，在同一数据库事务里写奖励与幂等结果；工作进度游标可落后导致重做，但不能超过已提交位置造成漏奖。半批成功逐条有ledger可恢复，outbox至少一次消费者仍去重。Pipeline降低往返但会积压响应内存，需有限批次；它与事务的目的不同，参见[Redis Pipelining](https://redis.io/docs/latest/develop/using-commands/pipelining/)与[Redis Transactions](https://redis.io/docs/latest/develop/using-commands/transactions/)（本轮核对）。替代方案单条大事务冻结/发全部奖简单但锁与恢复成本高，应分批并有进度/守恒检查。

待实现赛季状态机：

```mermaid
stateDiagram-v2
    [*] --> Open
    Open --> Freezing: 截止并停止旧season写
    Freezing --> Frozen: 固定snapshot版本
    Frozen --> Settling
    Settling --> Settling: 幂等批次重试
    Settling --> Closed: 逐人ledger对账成功
```

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
freezeSeason(seasonEpoch, cutoff):
  rejectLaterWritesToOldSeason()
  snapshot = createImmutableRankingVersion(cutoff)
for page in seek(snapshot, cursor):
  for rankedPlayer in page:
    transaction:
      if uniqueRewardKeyExists(): return savedResult
      applyRewardAndInsertIdempotencyAndOutbox()
  persistCursorAfterCommittedRows()
onCrash -> reloadCursorAndRepeatSafely()
```

本日主调用链（未来组件是待实现设计）：

```plain text
成绩事件 → 版本化排名总序 → season冻结 → snapshot游标 → 批量结算 → 资产+唯一键+outbox同事务 → 安全恢复
```

失败时序与恢复：一批100人已发前60人后crash，checkpoint仍在上一批。重启重做100人，前60人由唯一键返回原结果，后40人正常发；如果只记录batch done再发奖，crash会导致漏40或整批重复，均不满足守恒。

## E. 对照当前真实源码

- `services/match/src/MatchQueue.cpp`：已有票据幂等key与终态历史，可借鉴但不是资产ledger
- `services/match/include/match/MatchQueue.h`：MMR只用于匹配质量，不是排行榜
- `services/storage/README.md`：无Redis ZSET或持久结算实现
- `services/room/include/room/RoomActor.h`：现有RoomActor只做参考位移，无赛季成绩/奖励链

实际源码节选，来自 services/match/src/MatchQueue.cpp 第 106 行附近；以符号为长期定位入口：

```c++
struct MatchQueue::State
{
    struct Key
    {
        /// Stable player identity, independent of a transport
        /// connection.
        std::uint64_t player;
        /// Logical session prevents password replacement from
        /// replaying an old command.
        std::uint64_t session;
        /// Original join key; fresh keys never alias this retry
        /// history.
        std::uint64_t operation;
        bool operator==(const Key&) const = default;
    };
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'MatchQueueTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>同分总序</td>
		<td>100万成员、10万同分与极值</td>
		<td>稳定顺序100%，精度不误排</td>
	</tr>
	<tr>
		<td>分页</td>
		<td>固定snapshot全量遍历，旁路写新榜</td>
		<td>0重0漏；旧cursor不切到新榜</td>
	</tr>
	<tr>
		<td>冻结</td>
		<td>截止前后并发成绩/迟到消息</td>
		<td>旧榜Frozen后不变</td>
	</tr>
	<tr>
		<td>部分失败</td>
		<td>半批crash、100次重复奖励</td>
		<td>每人一次，asset diff=0，top100 P99≤50ms</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 55。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	100 万成员同分 tie-break 100% 稳定；游标翻页全量遍历 0 重复/0 遗漏；赛季冻结后旧榜不变；结算重试 100 次每人仅发一次；top100 P99≤50 ms。
</callout>

- [ ] **验收工具**：redis-cli；property test；k6；SQL/Redis diff checker；SLOWLOG；Prometheus settlement_backlog；kill -9 harness。
- [ ] **高风险问题**：浮点 score 精度；offset 分页漂移；冻结竞态；批处理部分成功；重复发奖；hot key/大 key；结算死循环。
- [ ] **诊断 SOP**：小数据 oracle 对比→检查 score/tie key 编码→用 cursor 替 offset→冻结时记录 epoch→按 player/event 查幂等→SLOWLOG 定位→故障后继续批次。
- [ ] **故障注入**：分页间插入/删除、同分 10 万人、结算半批 crash、重复消费、Redis 重启。
- [ ] **必须保存的证据**：保存全量 diff、分页覆盖、P99/slowlog、发奖幂等证明、冻结/恢复时间线。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么实时榜cursor仍可能漏掉后来插入的成员？
2. ZSET浮点score拼接ID有什么风险？
3. batch checkpoint为什么不能代替逐玩家幂等记录？
4. 当前MatchQueue MMR为什么不是排行榜服务？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：实现纯排序/游标模型，含同分、十进制ID顺序陷阱和固定snapshot遍历。扩展练习：用fake事务ledger模拟100人半批crash与100次重试，检查逐人奖励一次、游标不超前；真实Redis/SQL上线前补跨依赖一致性与缓存重建测试。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>匹配MMR与ticket幂等机制</td>
		<td>已实现且有证据</td>
		<td>MatchQueue；范围限进程内票据</td>
	</tr>
	<tr>
		<td>Redis排行榜/赛季冻结/持久发奖</td>
		<td>尚未实现</td>
		<td>当前无这些存储和业务目标</td>
	</tr>
	<tr>
		<td>百万同分/全量分页/100次幂等报告</td>
		<td>无法确认</td>
		<td>无相应实现及性能产物</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
