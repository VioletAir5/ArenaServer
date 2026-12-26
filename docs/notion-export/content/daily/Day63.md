<table-of-contents />


计划日期：2026-12-05；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day62](Day62.md) · [Day64](Day64.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：从需求→容量→API→数据→一致性→故障→演进做 45 分钟白板。

交付判据：能算流量/存储；明确 single-writer、shard、backpressure、SLO；录音复盘。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

系统设计先澄清游戏类型、同步模式、地域、SLO和资产安全，再计算量级。百万在线是题设，不是ArenaServer当前实测规模。CCU不能直接推服务器数，需消息频率、活跃比例、fan-out、平均服务时间和故障冗余。

Single-writer把一个Room的修改串行化；shard决定工作归属；backpressure限制进入系统的工作；SLO定义用户可见结果。这四个机制必须互相连接：热点Room无法无限靠分片平均，迁移需要epoch与恢复协议，资产结算需要持久幂等。

原计划底层阅读：[Google SRE: SLO](https://sre.google/sre-book/service-level-objectives/) + [Google SRE: Handling Overload](https://sre.google/sre-book/handling-overload/)：用 SLO 驱动容量和降级。

原计划成熟源码阅读：[Envoy cluster_manager_impl.cc](https://github.com/envoyproxy/envoy/blob/main/source/common/upstream/cluster_manager_impl.cc) + [etcd raft.go](https://github.com/etcd-io/raft/blob/main/raft.go)：准备路由、drain、epoch 的取舍答案。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **工程｜ODR 与 inline 变量**（C63）— 速览：ODR 限制实体定义数量，inline 实体可在多个翻译单元中出现等价定义；口述：①头文件定义非 inline 全局变量会怎样？②ArenaServer 注册表跨动态库时如何避免重复实体？；深挖：[cppreference ODR](https://en.cppreference.com/w/cpp/language/definition.html)
  - [ ] **可观测性｜eBPF verifier 与跟踪边界**（L63）— 速览：eBPF 程序装载前由验证器检查控制流与内存安全，并通过 map 与用户态交换聚合数据；口述：①验证器为何要求可证明有界的执行？②ArenaServer 如何用 eBPF 观测网络尾延迟而控制探针开销？；深挖：[Linux BPF documentation](https://www.kernel.org/doc/html/latest/bpf/index.html)
  - [ ] **网络｜tc netem 与可重复网络故障**（N63）— 速览：netem 可在指定接口注入延迟、抖动、丢包、重复和重排；实验需明确方向、分布、队列位置和随机种子，避免把注入器自身瓶颈误判为系统行为；口述：①固定 1% 丢包与突发丢包对协议影响为何不同？②ArenaServer 如何用 netem 验证心跳误判、RPC deadline 和重连退避？；深挖：[tc-netem(8)](https://man7.org/linux/man-pages/man8/tc-netem.8.html)
  - [ ] **体系结构/系统｜RPO、RTO、备份与恢复演练**（S63）— 速览：RPO 限定可接受的数据丢失窗口，RTO 限定恢复服务所需时间；只有实际执行恢复、校验一致性并计时的备份才构成可依赖的恢复能力；口述：①同步复制能否替代离线备份，为什么？②ArenaServer 玩家资产库如何定义 RPO/RTO，并演练误删、主库损坏和区域故障三种恢复？；深挖：[Google SRE Book — Data Integrity](https://sre.google/sre-book/data-integrity/)
  - [ ] **算法与数据结构｜无锁队列**（A63）— 速览：CAS循环需要处理ABA、内存回收与内存序；lock-free只保证系统整体进展；口述：①Michael-Scott队列的不变量是什么？②跨线程任务队列何时不该无锁？；深挖：[Michael-Scott Queue](https://www.cs.rochester.edu/research/synchronization/pseudocode/queues.html)
  - [ ] **数据库｜Redis ACL与命令隔离**（D63）— 速览：ACL可按用户限制键模式、命令类别与频道，应用应使用最小权限并审计危险命令；口述：①key pattern能否替代租户隔离？②ArenaServer如何禁止FLUSHALL？；深挖：[Redis ACL](https://redis.io/docs/latest/operate/oss_and_stack/management/security/acl/)
  - [ ] ⭐ **分布式系统进阶｜优雅降级**（X63）— 速览：依赖失败时保留核心路径并明确陈旧、缺省或拒绝语义，避免无界回退链；口述：①fallback为何可能放大故障？②好友服务宕机大厅显示什么？；深挖：[AWS Fallback](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 47）：C47 / L47 / N47 / S47 / A47 / D47 / X47；第2组（Day 31）：C31 / L31 / N31 / S31 / A31 / D31 / X31；第3组（Day 15）：C15 / L15 / N15 / S15 / A15 / D15 / X15。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：堆与优先队列，4题）**：1. [215 Kth Largest Element](https://leetcode.cn/problems/kth-largest-element-in-an-array/)（Medium）　2. [295 Find Median from Data Stream](https://leetcode.cn/problems/find-median-from-data-stream/)（Hard）　3. [347 Top K Frequent Elements](https://leetcode.cn/problems/top-k-frequent-elements/)（Medium）　4. [373 Find K Pairs with Smallest Sums](https://leetcode.cn/problems/find-k-pairs-with-smallest-sums/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
- [ ] **周末提醒**：确认明日 LeetCode Weekly Contest 的场次并报名；准备 90 分钟无打扰时间。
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
		<td>需求/非目标5分钟</td>
		<td>DesignRequirements</td>
		<td>游戏模式/人数/地区/一致性/SLO</td>
		<td>题设 → 假设</td>
		<td>不知道先明确假设，不上来画六服务</td>
	</tr>
	<tr>
		<td>容量6分钟</td>
		<td>CapacityWorksheet</td>
		<td>CCU/active/msg/fanout/bytes</td>
		<td>量级 → 资源预算</td>
		<td>用平均值算Little，峰值/故障另列；全部带单位</td>
	</tr>
	<tr>
		<td>API与数据6分钟</td>
		<td>ContractAndOwnershipMap</td>
		<td>命令/事件/快照/ledger</td>
		<td>用户动作 → owner和存储</td>
		<td>同步等待链无环，身份不用客户端自报</td>
	</tr>
	<tr>
		<td>一致性8分钟</td>
		<td>InvariantMatrix</td>
		<td>session/route/actor/member epoch</td>
		<td>正常/重试 → 安全判据</td>
		<td>Room单写者、结算唯一键、缓存与权威区分</td>
	</tr>
	<tr>
		<td>故障8分钟与演进5分钟</td>
		<td>FailureEvolutionPlan</td>
		<td>每依赖deadline/retry/degrade/recover</td>
		<td>故障 → 动作与触发线</td>
		<td>余下7分钟用于澄清/追问/缓冲，总45分钟</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

教学假设可从1,000,000 CCU、20%活跃、10 input/s推出2,000,000 input/s；100字节/条为200MB/s应用入站，8倍120字节fan-out为1.92GB/s出站，尚未算协议与复制。若单shard安全吞吐为经过真实实验的Q，节点数才可按ceil(total/Q)并加故障冗余推导；当前没有Q，必须留变量而非编一个服务器数量。

设计先给每类状态owner：Gateway管连接，身份目录管session binding，Match管ticket，Room owner管模拟，Storage ledger管资产。服务拆分是部署取舍，当前实际多为一个ArenaServer进程；白板画未来六服务要标明目标设计。关键API至少带request/idempotency id、可信身份、deadline；Room input带actor/member/route fence，不能把fd作为业务ID。

对每条箭头追问timeout后是否执行、可否重试、怎样取消、怎样降级与恢复。Redis down可使非关键社交陈旧，但资产不能默认发成功；跨区分区宁可拒绝新的Room写授权也不双owner。演进触发用实测SLO/热点/部署需求，不一开始上共识和多区双写。诊断台给的5+6+6+8+8+5共38分钟，剩余7分钟明确留讨论，保留其45分钟总目标，不默默改数字。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
clarifyRequirementsAndNonGoals()
deriveRatesBytesAndFailureHeadroomWithUnits()
assignSingleOwnerToEveryMutableState()
drawAcyclicPrimaryRequestPath()
for dependency in graph:
  specifyDeadlineRetryBudgetDegradationAndRecovery()
for state in [session, room, asset]:
  stateInvariantAndHowOldOrDuplicateWorkIsFenced()
defineEvolutionTriggersFromMeasuredBottlenecks()
reserve7MinutesForChallengesWithin45Minutes()
```

本日主调用链（未来组件是待实现设计）：

```plain text
需求 → 带单位容量 → API/owner/数据 → 四大不变量 → timeout/retry/degrade矩阵 → 热点与分区 → 演进触发 → 复盘评分
```

失败时序与恢复：面试官把CCU翻倍并加单Room热点：不要推翻全架构。重算流量并说明普通shard可横向增，单Room仍受单写CPU/广播上界，先降频/AOI/预算/专用owner，再讨论可拆逻辑；route迁移不能丢seq或形成双写。

## E. 对照当前真实源码

- `services/gateway/app/main.cpp`：当前单进程入口，用来区分白板目标与现实
- `services/gateway/src/net/RoomService.cpp`：真实single-owner、bounded mailbox与tick
- `services/gateway/src/net/OnlineRegistry.cpp`：session fencing例子
- `services/match/src/MatchQueue.cpp`：进程内ticket幂等与配对
- `docs/architecture/README.md`：明确是目标proposal

实际源码节选，来自 services/gateway/src/net/RoomService.cpp 第 536 行附近；以符号为长期定位入口：

```c++
    /// The following state is owner-only; callbacks are invoked after
    /// leaving its references.
    std::map<
        arena::domain::RoomId,
        std::unique_ptr<service::room::RoomActor>,
        RoomLess>
        actors;
    RoomMetrics counts;
    ConnectionScheduler scheduler;
    ConnectionTimer timer;
    ConnectionClock::time_point deadline{};
    bool running{false}, started{false};
};

RoomService::RoomService(
    std::shared_ptr<OnlineRegistry> online, RoomServiceConfig config
)
    : m_state(
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'RoomActorTest|RoomServiceTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>容量追问</td>
		<td>CCU×2、频率×10、fanout变化</td>
		<td>公式/单位/瓶颈相应调整，未知Q不编造</td>
	</tr>
	<tr>
		<td>热点</td>
		<td>一个Room承担80%工作</td>
		<td>单写者不被破坏，有可执行降级和迁移边界</td>
	</tr>
	<tr>
		<td>分区/重复</td>
		<td>旧owner/Redis down/重复settle</td>
		<td>fencing与持久幂等方案清楚，当前缺口如实</td>
	</tr>
	<tr>
		<td>演讲节奏</td>
		<td>两次45分钟录音</td>
		<td>覆盖四机制；第二次rubric≥80%</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 63。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	45 分钟完整讲完：需求5、容量6、API/数据6、一致性8、故障8、演进5 分钟；容量计算误差可解释；至少覆盖 single-writer/shard/backpressure/SLO；两次录音第二次评分≥80%。
</callout>

- [ ] **验收工具**：白板/Excalidraw；计时器；容量表；C4；failure-mode checklist；录屏与评分 rubric。
- [ ] **高风险问题**：一上来画架构；容量数字无单位；同步调用环；忽略热点/跨区/恢复；一致性口号化；无限重试；设计无法演进。
- [ ] **诊断 SOP**：先澄清目标/非目标→算量级→定 owner/不变量→画主链→逐依赖问超时/重试/降级→找单点/热点→给演进触发条件→复盘时间分配。
- [ ] **故障注入**：面试中临时加入双倍 CCU、单 Room 热点、跨区网络分区、Redis 故障、结算重复；现场调整而非推翻。
- [ ] **必须保存的证据**：保存两次白板/录音、评分表、容量计算、故障矩阵、遗漏项与第二轮改进。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 百万在线题设与你当前工程规模如何区分？
2. 单Room热点为何不能靠consistent hash自动解决？
3. 如何逐箭头检查timeout、retry、degrade避免循环依赖？
4. 没有实测每shard Q时服务器数应该怎样表达？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：只用一页纸写百万在线的单位化容量推导，所有参数注明题设/假设/实测/未知。扩展练习：完成两次45分钟白板，第二轮随机加跨区分区、重复结算、热点Room三种约束；输出API、owner、不变量与故障矩阵，不凭空声称当前已支持百万在线。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>single-writer/有界队列/session fence局部实例</td>
		<td>已实现且有证据</td>
		<td>RoomService、OnlineRegistry、MatchQueue</td>
	</tr>
	<tr>
		<td>百万在线多进程目标架构</td>
		<td>尚未实现</td>
		<td>本日是设计模拟，非规模部署事实</td>
	</tr>
	<tr>
		<td>两次45分钟与评分≥80%</td>
		<td>无法确认</td>
		<td>需实际录音/白板/容量表，文档不能替代</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
