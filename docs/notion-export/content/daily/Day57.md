<table-of-contents />


计划日期：2026-11-29；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day56](Day56.md) · [Day58](Day58.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：跑 2 小时 soak：匹配、战斗、AOI、聊天、赛季、重连、结算、故障。

交付判据：资产守恒；0 crash/leak/race；SLO 达标；demo 脚本一键复现。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Soak test检验随时间积累的资源问题，不是把短测试循环次数写大。FD、RSS、timer、pending和业务终态应有共同时间线；RSS受allocator高水位影响，单次上升不等于泄漏，持续趋势加对象/队列证据才可归因。

端到端验收必须跑真实实现链。Match配对、Room模拟、AOI、聊天、赛季与结算目前不是一个完成的系统；缺一条链应显示阻断，不能把mock成功算成真实整局。四大不变量epoch、single-writer、idempotency、backpressure分别保护身份、状态修改、重复副作用和资源上界。

原计划底层阅读：复盘 epoch、single-writer、idempotency、backpressure 四大不变量。

原计划成熟源码阅读：[Nakama match_handler.go](https://github.com/heroiclabs/nakama/blob/master/server/match_handler.go) + [Debezium outbox example](https://github.com/debezium/debezium-examples/tree/main/outbox)：形成代码阅读差异表；打 v0.9 tag。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] ⭐ **性能｜small string optimization 的边界**（C57）— 速览：SSO 是常见实现优化而非标准保证，代码不能依赖容量阈值或对象布局；口述：①移动短字符串一定是 O(1) 吗？②ArenaServer 协议字段如何避免对 SSO 的错误假设？；深挖：[cppreference basic_string](https://en.cppreference.com/w/cpp/string/basic_string.html)
  - [ ] **信号｜备用信号栈**（L57）— 速览：sigaltstack 可让处理器在备用栈运行，适合诊断栈溢出，但备用栈也必须预留足够空间并限制处理逻辑；口述：①SA_ONSTACK 如何与 sigaltstack 配合？②ArenaServer 崩溃处理器如何在主栈损坏时记录最小信息？；深挖：[sigaltstack(2)](https://man7.org/linux/man-pages/man2/sigaltstack.2.html)
  - [ ] **网络｜连接池与请求队头阻塞**（N57）— 速览：连接复用减少握手，但池上限、协议多路复用和每连接并发决定排队位置；慢请求与长响应会在不支持独立流的连接上阻塞后续工作；口述：①连接池太小和太大分别带来什么问题？②ArenaServer Gateway 调用 Auth 时如何依据 QPS、RTT 和每连接并发估算池大小？；深挖：[gRPC Performance Best Practices](https://grpc.io/docs/guides/performance/)
  - [ ] **体系结构/系统｜令牌桶与突发预算**（S57）— 速览：令牌按速率补充、桶容量允许有限突发；分布式限流若每请求强一致会增加延迟，常采用本地配额切片并接受短期误差；口述：①令牌桶的 rate 与 burst 分别控制什么？②ArenaServer 如何同时实现账号、IP、接口和全局四层限流而不让 Redis 成为瓶颈？；深挖：[RFC 3290 — Token Bucket](https://www.rfc-editor.org/rfc/rfc3290.html)
  - [ ] **算法与数据结构｜分层时间轮**（A57）— 速览：按到期跨度分层分桶，把大量定时器插删降为近O(1)并以精度换效率；口述：①级联何时发生？②百万心跳定时器如何控制抖动？；深挖：[Timing Wheels Paper](https://dl.acm.org/doi/10.1145/41457.37504)
  - [ ] **数据库｜Redis淘汰策略**（D57）— 速览：达到maxmemory后按策略淘汰或拒写，策略必须匹配数据可重建性；口述：①allkeys-lru与volatile-ttl区别？②会话和缓存能否混实例？；深挖：[Redis Eviction](https://redis.io/docs/latest/develop/reference/eviction/)
  - [ ] **分布式系统进阶｜数据分片迁移**（X57）— 速览：迁移需快照、增量追赶、双读写或路由epoch，切换点必须可恢复；口述：①如何避免漏写？②Room迁移状态机有哪些阶段？；深挖：[Spanner Paper](https://research.google/pubs/spanner-googles-globally-distributed-database-2/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 41）：C41 / L41 / N41 / S41 / A41 / D41 / X41；第2组（Day 25）：C25 / L25 / N25 / S25 / A25 / D25 / X25；第3组（Day 9）：C09 / L09 / N09 / S09 / A09 / D09 / X09。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：数组与哈希，4题）**：1. [36 Valid Sudoku](https://leetcode.cn/problems/valid-sudoku/)（Medium）　2. [41 First Missing Positive](https://leetcode.cn/problems/first-missing-positive/)（Hard）　3. [49 Group Anagrams](https://leetcode.cn/problems/group-anagrams/)（Medium）　4. [128 Longest Consecutive Sequence](https://leetcode.cn/problems/longest-consecutive-sequence/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
- [ ] **LeetCode 周赛**：参加 [Weekly Contest](https://leetcode.cn/contest/)，赛后 60 分钟内补完未过题；周赛题不替代上面的 4 道 Medium/Hard，将至少 1 个技巧加入错题本。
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
		<td>列依赖完成门</td>
		<td>SoakPreflight</td>
		<td>功能/真实或fake/证据矩阵</td>
		<td>当前系统 → 可跑范围</td>
		<td>缺AOI/聊天/Storage先判未具备完整验收条件</td>
	</tr>
	<tr>
		<td>完整局业务账目</td>
		<td>GameScenarioLedger</td>
		<td>局ID、参与者、match/room/settle状态</td>
		<td>行为 → 一局终态</td>
		<td>成功/失败/取消都对账，至少1000完整局</td>
	</tr>
	<tr>
		<td>长时资源采样</td>
		<td>SoakTelemetry</td>
		<td>15分钟检查点、FD/RSS/queue</td>
		<td>2小时 → 时序</td>
		<td>记录暖机与稳态区间，斜率算法明确</td>
	</tr>
	<tr>
		<td>插入可恢复故障</td>
		<td>ScheduledChaos</td>
		<td>固定seed、注入句柄、恢复阶段</td>
		<td>随机fault → 时间线</td>
		<td>Room crash/Redis down30s/丢包/重连，清理确定</td>
	</tr>
	<tr>
		<td>异常冻结与重跑</td>
		<td>SoakIncident</td>
		<td>core/trace/profile/asset diff</td>
		<td>异常 → 最小重现</td>
		<td>先留现场；修复后重新完整2小时，不拼接通过时段</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

长时验证最容易作弊的地方是只数“收到回复”。完整局至少确认匹配唯一分配、成员进入同一权威Room、输入有确定性结果、结算进入持久ledger且重复不改变资产。当前Match票据Assigned不自动创建Room，RoomActor也无战斗结束和奖励，所以现有RoomTransport成功不能当“1000完整局”。

资源斜率以稳定负载、暖机后固定窗口测量，计划要求<1%/小时；同时记录绝对值与容量上界。玩家/房间自然增长会合法增加RSS，应先让场景达到固定保留量或把对象数作协变量。ASan/LSan、TSan分别跑，不能拿TSan版CPU/内存与Release容量直接比较；0 sanitizer报告只限执行路径。

每15分钟核对SLO、队列、FD、RSS、owner计数和资产守恒；异常先冻结新操作、保留最近输入seed与状态日志，再定位哪条不变量首先破坏。重连风暴下旧epoch不得删新session；Room crash后是否恢复由持久方案决定，当前内存replay不可替代。替代方案先做分层soak能尽早发现bug，但报告应标局部范围，不提前打v0.9全链路完成。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
requireAllRealDependenciesReady()
startScenario(seed, atSafeCapacity)
for interval in twoHours:
  runCompleteGameWithStableGameId()
  every15Minutes:
    assertSLOAndResourceBudgets()
    assertNoUnfinishedStateLeak()
    assertAssetConservation()
  injectScheduledRecoverableFaultAndRecord()
onAnyInvariantFailure:
  freezeAndCapture(); markRunFailed()
afterFix -> restartFullTwoHourRun()
```

本日主调用链（未来组件是待实现设计）：

```plain text
preflight功能门 → 固定seed完整局 → match/Room/游戏扩展/settlement → 15分资源巡检 → 故障/恢复 → 不变量对账 → 完整soak报告
```

失败时序与恢复：1小时45分出现pending缓慢增长，若只保留前90分钟绿数据就漏掉长寿命回调泄漏。保存当时输入、队列owner和profile，最小化取消/恢复交错；修复后从头再跑2小时，旧失败报告仍归档。

## E. 对照当前真实源码

- `tests/match/MatchmakingIntegrationTest.py`：当前配对票据测试，未自动连接完整战局
- `tests/room/RoomIntegrationTest.py`：当前Room全量快照/输入/reconnect测试
- `services/gateway/app/main.cpp`：结束时ROOM_COUNTS、MATCH_COUNTS和online资源统计
- `services/storage/README.md`：持久结算尚缺，无法验证真实资产守恒

实际源码节选，来自 services/gateway/app/main.cpp 第 258 行附近；以符号为长期定位入口：

```c++
void printRooms(const RoomService& rooms)
{
    const auto metrics = rooms.metrics();
    std::cerr << "ROOM_COUNTS actors=" << metrics.actors
              << " ticks=" << metrics.ticks
              << " applied=" << metrics.applied
              << " rejected=" << metrics.rejected
              << " duplicates=" << metrics.duplicates
              << " skipped_wall_slots=" << metrics.skippedWallSlots
              << '\n';
}
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'RoomTransport|MatchmakingTransport|OnlinePresenceTransport' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>完整业务</td>
		<td>2小时至少1000局真实依赖</td>
		<td>错误<0.1%，P99达SLO，资产差异0</td>
	</tr>
	<tr>
		<td>资源趋势</td>
		<td>暖机后持续采样FD/RSS</td>
		<td>斜率<1%/小时，无pending/timer单向增长</td>
	</tr>
	<tr>
		<td>低概率故障</td>
		<td>随机crash/down/丢包/重连</td>
		<td>不变量成立，恢复有时间线</td>
	</tr>
	<tr>
		<td>回归纪律</td>
		<td>末段故障后修复</td>
		<td>完整重跑，不拼接不同run数据</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 57。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	2 小时 soak；≥1000 完整局；业务错误率<0.1%；P99 满足已定义 SLO；0 crash、0 TSan/ASan/LSan、FD/RSS 无持续增长（斜率<1%/小时）；资产差异=0。
</callout>

- [ ] **验收工具**：机器人；k6；Prometheus/Grafana；OpenTelemetry；ASan/TSan/LSan；lsof；heaptrack；SQL invariant；tc/toxiproxy。
- [ ] **高风险问题**：慢泄漏；定时器/FD 泄漏；低概率死锁；恢复重试风暴；指标高基数；压测器瓶颈；跨功能状态污染。
- [ ] **诊断 SOP**：每 15 分钟巡检 SLO/CPU/RSS/FD/队列→异常先冻结现场→core/thread dump/profile→按 trace 找请求→验证资产→最小复现→修复后完整重跑。
- [ ] **故障注入**：soak 中随机 Room crash、Redis 30 秒 down、5% 丢包、客户端重连风暴；保持自动化时间线。
- [ ] **必须保存的证据**：保存 2 小时 dashboard、1000 局 CSV、Sanitizer、资源斜率、资产 SQL、故障时间线和一键 demo。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 现有Assigned ticket能否算一场完整游戏？
2. RSS上升如何区分allocator高水位和慢泄漏？
3. 四大不变量各能阻止哪种故障？
4. 为何修复后不能只补跑剩余15分钟？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：为现有RoomTransport做状态/资源终态清单，明确它未涵盖结算和AOI。扩展练习：设计GameScenarioLedger和2小时soak输出schema，写缺依赖阻断、异常冻结与全量重跑规则；待真实链完成再生成至少1000局CSV与资产对账。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>匹配/Room/重连局部集成</td>
		<td>已实现且有证据</td>
		<td>MatchmakingTransport、RoomTransport</td>
	</tr>
	<tr>
		<td>AOI/聊天/赛季/持久结算完整链</td>
		<td>尚未实现</td>
		<td>后续日计划功能尚缺</td>
	</tr>
	<tr>
		<td>2小时/1000局/零leak-race与v0.9</td>
		<td>无法确认</td>
		<td>当前无该全链路运行报告</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
