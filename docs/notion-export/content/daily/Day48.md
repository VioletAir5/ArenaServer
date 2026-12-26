<table-of-contents />


计划日期：2026-11-20；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day47](Day47.md) · [Day49](Day49.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：对 Packet/Protobuf 比较 heap vs arena、copy vs move、batch；只保留胜者。

交付判据：端到端 P99/吞吐/RSS 同时报告；小于方差不宣称提升。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Arena分配器按区域批量回收，减少逐对象释放成本，但区域生命期决定峰值内存。把短请求对象挂到Session长寿命arena会使内存无法及时回收；跨arena移动也可能触发复制，不能看到std::move就宣称零拷贝。

PacketView/span是观察视图，复制视图不延长底层buffer寿命；异步发送必须拥有字节或显式持有owner。Batch减少系统调用但引入排队等待，需要条数、字节数和最早deadline三重flush限制。

原计划底层阅读：[Protobuf Arena Guide](https://protobuf.dev/reference/cpp/arenas/)：对象生命周期、块增长与批量回收。

原计划成熟源码阅读：[Protobuf arena.cc](https://github.com/protocolbuffers/protobuf/blob/main/src/google/protobuf/arena.cc)：理解 cleanup 和峰值 RSS 代价。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜call_once 与安全初始化**（C48）— 速览：call_once 对成功调用只执行一次，抛异常的调用不完成 once_flag；口述：①函数局部静态初始化与 call_once 如何选择？②ArenaServer 插件注册表怎样线程安全初始化？；深挖：[cppreference call_once](https://en.cppreference.com/w/cpp/thread/call_once.html)
  - [ ] **事件IO｜poll 与 fd 集合扫描**（L48）— 速览：poll 每次检查传入 fd 数组且返回后写回 revents，复杂度与描述符集合规模相关；口述：①POLLHUP 与可读事件为何可能同时出现？②ArenaServer 小规模管理通道何时用 poll 更简单？；深挖：[poll(2)](https://man7.org/linux/man-pages/man2/poll.2.html)
  - [ ] **网络｜可靠 UDP 的序号、确认与重传**（N48）— 速览：在 UDP 上构建可靠传输必须自己定义序号空间、ACK、重传、乱序缓存、拥塞控制和 MTU 策略；只加重传而无拥塞控制会伤害网络公平性；口述：①可靠有序与可靠无序分别需要哪些状态？②ArenaServer 战斗输入协议哪些消息允许丢弃旧包，哪些必须确认且去重？；深挖：[RFC 8085 — UDP Usage Guidelines](https://www.rfc-editor.org/rfc/rfc8085.html)
  - [ ] **体系结构/系统｜Coverage-Guided Fuzzing**（S48）— 速览：覆盖引导 fuzz 根据新路径反馈变异输入，适合纯函数式解析入口；高质量语料、字典、不变量断言和 sanitizer 比盲目运行更重要；口述：①libFuzzer 的目标函数应满足哪些确定性和隔离要求？②ArenaServer 怎样为长度帧、Protobuf 和 WebSocket 状态机建立分层 fuzz harness？；深挖：[LLVM libFuzzer Documentation](https://llvm.org/docs/LibFuzzer.html)
  - [ ] **算法与数据结构｜背包问题**（A48）— 速览：0/1背包倒序容量避免重复取物，完全背包正序允许重复；口述：①循环方向为何改变语义？②服务器奖励组合如何限制预算？；深挖：[NIST Knapsack](https://xlinux.nist.gov/dads/HTML/knapsackProblem.html)
  - [ ] ⭐ **数据库｜MySQL TLS身份验证**（D48）— 速览：TLS保护链路机密性，客户端还必须验证CA与主机身份，不能只开启加密；口述：①VERIFY_IDENTITY多保证什么？②服务连接池如何轮换证书？；深挖：[MySQL Encrypted Connections](https://dev.mysql.com/doc/refman/8.4/en/using-encrypted-connections.html)
  - [ ] **分布式系统进阶｜控制面与数据面分离**（X48）— 速览：控制面分发期望状态，数据面用最后已知配置继续服务；控制面故障不应直接清空路由；口述：①配置陈旧与不可用怎样取舍？②注册中心宕机时Gateway怎么做？；深挖：[Envoy Architecture](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/operations/dynamic_configuration)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 32）：C32 / L32 / N32 / S32 / A32 / D32 / X32；第2组（Day 16）：C16 / L16 / N16 / S16 / A16 / D16 / X16。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：拓扑排序与并查集，4题）**：1. [210 Course Schedule II](https://leetcode.cn/problems/course-schedule-ii/)（Medium）　2. [684 Redundant Connection](https://leetcode.cn/problems/redundant-connection/)（Medium）　3. [990 Satisfiability of Equality Equations](https://leetcode.cn/problems/satisfiability-of-equality-equations/)（Medium）　4. [1579 Remove Max Edges](https://leetcode.cn/problems/remove-max-number-of-edges-to-keep-graph-fully-traversable/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>确认真实分配点</td>
		<td>AllocationBaseline</td>
		<td>alloc/op、对象寿命图</td>
		<td>profile → 热点</td>
		<td>先测真实成本，不因protobuf就默认arena有益</td>
	</tr>
	<tr>
		<td>最小heap/arena对照</td>
		<td>CodecBenchmark</td>
		<td>相同Envelope语料、每请求arena</td>
		<td>对象 → wire bytes</td>
		<td>构造/序列化/销毁均计入；大包单列</td>
	</tr>
	<tr>
		<td>检查copy/move契约</td>
		<td>OwnedPacketBuffer</td>
		<td>拥有者、view有效期</td>
		<td>跨线程bytes → owning queue</td>
		<td>不能把callback span留到下个tick</td>
	</tr>
	<tr>
		<td>有界batch</td>
		<td>BatchFlushPolicy</td>
		<td>条数/字节/deadline</td>
		<td>消息序列 → 批次</td>
		<td>计最老消息等待；停机/EOF也flush或明确失败</td>
	</tr>
	<tr>
		<td>端到端保留门</td>
		<td>OptimizationDecision</td>
		<td>五轮吞吐/P99/CPU/RSS/alloc</td>
		<td>A/B → 保留/回滚</td>
		<td>round-trip一致，收益>2×噪声且硬SLO不退化>5%</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前PacketCodec::encode返回拥有的Buffer，EnvelopeCodec::encode生成string，decode使用临时parsed并Swap到output；回调payload只在callback返回前有效。优化时先画每段谁拥有字节，再决定减少哪个复制，不能把拥有容器换成span就宣称更高效。Span悬垂可能在压测看似跑快直到释放/重分配后才出错。Arena批量寿命与跨arena复制规则以[Protobuf C++ Arena Guide](https://protobuf.dev/reference/cpp/arenas/)为依据（本轮核对）；本篇新增arena方案未实现。

对RoomActor::step，working/result/journal的复制不是无意义开销：它们在提交前准备潜在抛异常的分配，随后用不抛move/swap使状态与日志原子推进。为了少复制直接原地改current可能破坏strong exception guarantee，让分配失败留下“位置已更新但journal没写”的半提交。任何优化都要保留该失败语义或明确重设计。

微基准对heap与arena应同语料、同生命周期，每轮含分配回收；端到端再测batch带来的等待。大于两倍CV是计划的显著收益门槛，不等于正式统计显著性检验；报告样本量与区间。替代方案是先reserve、减少不必要拷贝、复用有界scratch buffer，侵入小，但也要检查跨请求敏感数据与容量峰值。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
for strategy in [heap, requestScopedArena, boundedReuse]:
  repeat5:
    constructSameMessages()
    encodeDecodeAndCompareSemantics()
    crossAsyncBoundaryWithOwningBytes()
    flushOn(countLimit or byteLimit or earliestDeadline)
    measure(allocPerOp, throughput, p99, cpu, rss)
  rejectIfLifetimeViolationOrSloRegression()
keepOnlyIfImprovementExceedsNoiseGate()
```

本日主调用链（未来组件是待实现设计）：

```plain text
真实分配profile → 同语料微基准 → owner/lifetime验证 → ASan回归 → 五轮E2E A/B → P99/RSS决策 → 保留或回滚
```

失败时序与恢复：把Room snapshot protobuf放在每tick arena，异步write尚未完成就Reset；排队字节引用失效导致UAF。要序列化成拥有bytes再交transport，或让独立packet owner持有arena到所有发送结束，同时限制retention，不能让慢peer无限持arena。

## E. 对照当前真实源码

- `shared/src/protocol/EnvelopeCodec.cpp`：parsed.Swap和string编码路径，无显式arena策略
- `shared/src/protocol/PacketCodec.cpp`：encode返回owning Buffer；feed回调为短寿命view
- `services/room/src/RoomActor.cpp`：step在journal插入前准备对外副本，提交使用nothrow move
- `services/gateway/src/net/PacketBuffer.cpp`：现有buffer相关实现，优化须核对所有权

实际源码节选，来自 services/room/src/RoomActor.cpp 第 422 行附近；以符号为长期定位入口：

```c++
    static_assert(
        std::is_nothrow_move_constructible_v<State::JournalEntry>
    );
    static_assert(std::is_nothrow_move_assignable_v<Snapshot>);
    // Prepare every externally visible copy and rollover allocation
    // before the journal insertion. The following state swaps and
    // deque eviction cannot throw.
    TickResult result{working, std::move(results)};
    State::JournalEntry entry{std::move(record), working};
    std::optional<Snapshot> checkpoint;
    if (state.journal.size() == state.config.historyTicks)
        checkpoint.emplace(state.journal.front().after);
    state.journal.push_back(std::move(entry));
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'PacketCodecTest|EnvelopeCodecTest|RoomActorTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>语义一致</td>
		<td>全部冻结语料round-trip</td>
		<td>字段/错误/unknown兼容语义一致</td>
	</tr>
	<tr>
		<td>寿命</td>
		<td>慢写/跨线程/arena提前reset反例</td>
		<td>ASan捕获，正确方案无悬垂</td>
	</tr>
	<tr>
		<td>batch尾部</td>
		<td>低流量、单消息、drain</td>
		<td>deadline前flush，不无限等凑批</td>
	</tr>
	<tr>
		<td>收益</td>
		<td>每方案五轮E2E</td>
		<td>alloc/CPU/RSS/P99齐报，门槛不过回滚</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 48。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	每方案≥5 次；吞吐、P99、CPU、RSS、alloc/op 同报；改进需>2×噪声/CV 且不得使任一硬 SLO 退化>5%；序列化 round-trip 100% 一致。
</callout>

- [ ] **验收工具**：Google Benchmark；heaptrack；perf；Protobuf benchmark；Massif；k6/HdrHistogram；criterion report。
- [ ] **高风险问题**：arena 生命周期过长内存膨胀；move 后误用；batch 增加尾延迟；零拷贝悬垂引用/UAF；微基准脱离端到端；缓存效应误判。
- [ ] **诊断 SOP**：先 heaptrack 找分配热点→微基准隔离→ASan 检查生命周期→端到端 A/B→看 P99/RSS→无显著收益就回滚→记录适用边界。
- [ ] **故障注入**：故意保留 arena、访问 moved-from 对象、batch 不 flush、引用离开 buffer 生命周期；让 ASan/超时捕获。
- [ ] **必须保存的证据**：保存 benchmark JSON、heaptrack、A/B 五次数据、Sanitizer、置信区间和保留/回滚决策。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. RoomActor step的状态副本为何与异常安全有关？
2. PacketCodec callback内的span能否交异步队列？
3. 每Session arena对短请求有哪些内存风险？
4. batch提升吞吐为何仍可能恶化P99？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：画PacketCodec→EnvelopeCodec→异步send所有权图，指出哪处复制不可直接删。扩展练习：设计三条件batch flush并用fake clock测试单消息、超时、drain；另给RoomActor的分配失败路径设计不变量，不能为了跑分牺牲journal与state一致提交。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>Packet/Envelope拥有语义与强异常提交</td>
		<td>已实现且有证据</td>
		<td>Codec返回值、RoomActor::step</td>
	</tr>
	<tr>
		<td>显式protobuf arena / 新batch优化</td>
		<td>尚未实现</td>
		<td>当前无本日三方案对照实现</td>
	</tr>
	<tr>
		<td>五次A/B / alloc-op / 收益门槛</td>
		<td>无法确认</td>
		<td>本次未使用分配profiler或跑性能实验</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
