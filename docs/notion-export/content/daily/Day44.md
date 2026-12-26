<table-of-contents />


计划日期：2026-11-16；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day43](Day43.md) · [Day45](Day45.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：定义 DAU/CCU、消息频率、房间大小、读写比、open/closed loop 和停止条件。

交付判据：写出可计算的流量模型；每个数字标注假设；确定安全阈值。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

DAU是日活人数，CCU是同时在线，吞吐是单位时间完成量，不能互相直接换算。Little定律 L=λW用于稳定系统长期平均值，W包括选定边界内等待+服务；用P99代替平均W会使推导失效。

Open-loop按预定到达时间产生工作，closed-loop由上次完成决定下一次发送。闭环适合有固定玩家think-time的会话行为，但服务停顿时会自动降压；容量边界需要固定到达率补充。消息fan-out、重试、重连、序列化字节和网络协议开销必须分别计算。

原计划底层阅读：[Google SRE: Handling Overload](https://sre.google/sre-book/handling-overload/)：排队、级联失败、负载削减。

原计划成熟源码阅读：[wrk2 wrk.c](https://github.com/giltene/wrk2/blob/master/src/wrk.c)：理解 fixed-rate 和 coordinated omission。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜ABA 问题**（C44）— 速览：CAS 只比较位模式，值从 A 变 B 再回 A 会隐藏中间变化，常以版本标记或安全回收处理；口述：①ABA 与数据竞争有何区别？②ArenaServer 无锁连接池如何加入 tagged pointer？；深挖：[C++ Core Guidelines CP.100](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#cp100-dont-use-lock-free-programming-unless-you-absolutely-have-to)
  - [ ] ⭐ **网络｜SO_REUSEPORT**（L44）— 速览：SO_REUSEPORT 允许多个套接字绑定同一地址端口并由内核分配流量，组内程序需一致配置；口述：①它与 SO_REUSEADDR 有何不同？②ArenaServer 多 reactor 监听如何评估负载倾斜？；深挖：[socket(7)](https://man7.org/linux/man-pages/man7/socket.7.html)
  - [ ] **网络｜gRPC 状态码与错误模型**（N44）— 速览：gRPC 状态码区分调用语义错误、资源不足、不可用和 deadline 等情形；重试策略必须依据状态码、方法幂等性和是否已产生副作用共同决定；口述：①UNAVAILABLE、DEADLINE_EXCEEDED、ABORTED 应分别怎样理解？②ArenaServer 发奖 RPC 该返回什么结构让上游区分安全重试、业务拒绝与结果未知？；深挖：[gRPC Documentation — Status Codes](https://grpc.io/docs/guides/status-codes/)
  - [ ] **体系结构/系统｜Core Dump 与崩溃现场**（S44）— 速览：core dump 保存进程崩溃时的内存和寄存器等状态，是否生成受 rlimit、内核模式和容器配置影响；它可能包含令牌与玩家数据，需限制访问与保留周期；口述：①程序崩溃却没有 core 应检查哪些设置？②ArenaServer 如何在隐私约束下采集、上传、符号化并清理 core？；深挖：[core(5)](https://man7.org/linux/man-pages/man5/core.5.html)
  - [ ] **算法与数据结构｜强连通分量**（A44）— 速览：Tarjan用发现序与low-link在线性时间压缩有向图环；口述：①low-link为何不能随意用已访问点更新？②服务依赖环如何汇总定位？；深挖：[NIST Strongly Connected Component](https://xlinux.nist.gov/dads/HTML/stronglyConnectedComponents.html)
  - [ ] **数据库｜延迟复制**（D44）— 速览：副本故意延迟应用可为误操作提供恢复窗口，但不是备份且增加监控与切换复杂度；口述：①如何暂停在误删前？②延迟副本的RPO/RTO怎样定义？；深挖：[MySQL Delayed Replication](https://dev.mysql.com/doc/refman/8.4/en/replication-delayed.html)
  - [ ] **分布式系统进阶｜Weighted Fair Queuing**（X44）— 速览：WFQ近似按权重公平分享链路或处理容量，避免大流独占但需定义流与成本；口述：①与严格优先队列区别？②不同房间流量如何公平调度？；深挖：[RFC 2212](https://www.rfc-editor.org/rfc/rfc2212)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 28）：C28 / L28 / N28 / S28 / A28 / D28 / X28；第2组（Day 12）：C12 / L12 / N12 / S12 / A12 / D12 / X12。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：双指针与滑动窗口，4题）**：1. [11 Container With Most Water](https://leetcode.cn/problems/container-with-most-water/)（Medium）　2. [42 Trapping Rain Water](https://leetcode.cn/problems/trapping-rain-water/)（Hard）　3. [239 Sliding Window Maximum](https://leetcode.cn/problems/sliding-window-maximum/)（Hard）　4. [567 Permutation in String](https://leetcode.cn/problems/permutation-in-string/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>写假设表</td>
		<td>LoadAssumptions</td>
		<td>值/单位/来源/可信范围</td>
		<td>产品假设 → 可审查输入</td>
		<td>未知标假设，不从CPU利用率反推用户数</td>
	</tr>
	<tr>
		<td>分解消息率</td>
		<td>TrafficCalculator</td>
		<td>CCU×活跃比例×每秒消息</td>
		<td>用户行为 → 入站req/s</td>
		<td>login/match/battle/reconnect分开；算峰值倍率</td>
	</tr>
	<tr>
		<td>计算扇出字节</td>
		<td>BandwidthBudget</td>
		<td>payload+frame、fanout、headers</td>
		<td>消息 → 入出bytes/s</td>
		<td>room人数翻倍可能使广播量非线性增长</td>
	</tr>
	<tr>
		<td>估算资源</td>
		<td>CapacityModel</td>
		<td>平均service time、RSS/conn、FD/DBQPS</td>
		<td>三档负载 → 预算</td>
		<td>Little只用稳态均值；maxPending等界限纳入</td>
	</tr>
	<tr>
		<td>设停止和敏感性</td>
		<td>ExperimentGuard</td>
		<td>SLO、70%预算、负载机上限</td>
		<td>加压 → 继续/停止</td>
		<td>CPU不是唯一停点；频率×10和30秒重连单列</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

先给一个标注“教学假设”的算例：CCU=10000、20%每秒发10条控制，则入站20000 msg/s；每条wire 100字节得到约2MB/s应用入站，不含TCP/IP/TLS重传；若平均每输入广播给8人、每次120字节，则应用出站约19.2MB/s。这个模型不代表当前机器或ArenaServer实测能力。变更Room人数时必须重新推fan-out，不能只按连接数线性扩容。

若平均E2E为50ms且λ=20000/s，边界内平均inflight约1000；这与现有RoomService默认maxPending=1024数值接近也不能判定足够，因为批量cutoff、热点分布、突发与其他请求会改变峰值。默认maxRooms=128、每房最多64成员只是代码资源政策，不是已经压到8192在线的容量证据。

对CPU按每操作CPU秒相加，对RAM按连接/队列/actor/cache与峰值分配相加，对DB按每业务事务次数算QPS。每一资源要求预算≤70%，但不能把不同量纲的CPU%和MB简单相加。替代方案是经验按CCU买机器，启动快却无法解释瓶颈；用微基准校准模型并保留误差区间更可审查。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
inRate = CCU * activeRatio * controlsPerSecond
outBytes = inRate * meanFanout * meanWireBytes
meanInflight = arrivalRate * meanE2eSeconds
cpuCores = sum(operationRate * meanCpuSeconds)
memory = connections*bytesPerConnection + boundedQueues + actorState
for scenario in [low, expected, peak]:
  requireResourceBudgetsAtMost70Percent()
  evaluateSensitivity(frequencyX10, reconnectIn30s)
```

本日主调用链（未来组件是待实现设计）：

```plain text
用户行为假设 → 消息率 → fan-out与wire字节 → 服务时间/inflight → CPU/RAM/FD/DB预算 → 预实验 → 敏感性修正
```

失败时序与恢复：压测吞吐停止上升但服务器CPU仅40%，先看到负载机CPU90%或临时端口不足。若误认服务器容量，就会得到保守又不可迁移的“最大CCU”。记录计划和实际到达率，先解除发生器瓶颈再继续，不通过加大服务器线程掩盖。

## E. 对照当前真实源码

- `services/gateway/include/net/RoomService.h`：默认Room/队列界限，不代表负载容量
- `services/room/include/room/RoomActor.h`：ActorConfig的成员/输入/历史上限
- `services/gateway/app/main.cpp`：接入总连接/IP限制与默认端口配置
- `tests/gateway/net/ChaosRun.py`：现有peak-connections与seed参数不等价全业务负载模型

实际源码节选，来自 services/gateway/app/main.cpp 第 355 行附近；以符号为长期定位入口：

```c++
    }
    PacketPolicyFactory packetPolicies;
    if (protocol == "handshake")
        packetPolicies =
            [](PacketPolicyChain& policies, const ConnectionContext&)
        {
            policies.add<PacketRatePolicy>(200.0, 100.0);
            policies.add<PacketTypePolicy>(
                std::vector<std::uint16_t>{1}
            );
        };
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
		<td>量纲</td>
		<td>所有公式输入带单位</td>
		<td>bytes/s、req/s、core-seconds不混算</td>
	</tr>
	<tr>
		<td>三档模型</td>
		<td>低/预期/峰值CCU和消息率</td>
		<td>各资源预算≤70%，来源可追溯</td>
	</tr>
	<tr>
		<td>突发</td>
		<td>频率×10、房间人数翻倍、30秒重连</td>
		<td>指出最先越界资源与保护动作</td>
	</tr>
	<tr>
		<td>发生器先满</td>
		<td>负载机CPU90%</td>
		<td>主动停止并标注实验无效容量结论</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 44。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	所有容量数字有单位和来源；Little's Law 计算可复核；至少 3 档 CCU 与消息频率；CPU/RAM/带宽/连接/DB QPS 预算总和≤70% 资源；停止条件与 SLO 明确。
</callout>

- [ ] **验收工具**：Jupyter/表格；Prometheus 历史数据；wrk2/k6 预实验；Little's Law；Google Benchmark；单位检查脚本。
- [ ] **高风险问题**：平均值掩盖峰值；open/closed loop 混淆；负载机先饱和；遗漏重连风暴/扇出；单位或倍率错误；容量循环论证。
- [ ] **诊断 SOP**：先逐项写假设→量纲检查→用微基准校准服务时间→计算资源预算→小压测验证→发现偏差后只改有证据的参数→记录敏感性分析。
- [ ] **故障注入**：将消息频率×10、房间人数翻倍、重连集中到 30 秒；模拟负载机 CPU 90% 识别伪瓶颈。
- [ ] **必须保存的证据**：保存容量表、公式、来源、三档场景、预实验原始数据、敏感性图和停止条件。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. Little定律为何不能把P99延迟放入W？
2. 当前maxRooms、maxPending是容量政策还是性能证据？
3. 输入控制广播给N人时，哪些成本随N增长？
4. 你会用什么证据排除负载机先饱和？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：制作三档假设表，独立计算入站、出站、平均inflight和fd，逐项标单位与来源。扩展练习：用现有局部测试测一个真实服务时间，写明它排除了哪些E2E阶段，再做敏感性分析；不把该局部值直接宣称完整业务容量。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>有限资源配置输入</td>
		<td>已实现且有证据</td>
		<td>Admission/RoomService/ActorConfig</td>
	</tr>
	<tr>
		<td>完整业务CCU/CPU/带宽/DB模型</td>
		<td>尚未实现</td>
		<td>无完整业务bot和Storage负载数据</td>
	</tr>
	<tr>
		<td>三档≤70%与停止条件实证</td>
		<td>无法确认</td>
		<td>需要新容量表及预实验产物</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
