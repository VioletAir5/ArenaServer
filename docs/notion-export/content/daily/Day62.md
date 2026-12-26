<table-of-contents />


计划日期：2026-12-04；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day61](Day61.md) · [Day63](Day63.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：整理 40 个问答；每题用 ArenaServer 代码、指标或故障实验回答。

交付判据：两轮 60 分钟录音模拟；空泛答案全部改成数据/取舍/边界。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

面试答案应有结论、机制、源码/实验、取舍、适用边界五层。能背epoll定义却找不到EventLoop调用方不足以说明接手能力；知道一次GTest通过也不能推断容量或无竞态。

C++层面要区分语言保证与项目约束：shared_ptr保计数与对象寿命，不保证被指对象线程安全；owner检查是项目设计约束；atomic relaxed分配身份只需唯一性，不自动发布业务对象。数据库/分布式部分当前多为待实现，应明确提出方案，不能改口称已经部署。

本篇40题是工程证据练习。数据库题可先讲唯一键、事务边界与未知提交结果的待实现设计；现有Storage并无PG/MySQL/Redis客户端，不能用未来方案满足“已经做过”的项目证据分数。

原计划底层阅读：[C++ Core Guidelines: Concurrency](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#S-concurrency) + [tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html) + [PostgreSQL Transaction Isolation](https://www.postgresql.org/docs/current/transaction-iso.html)：核对事实而非背结论。

原计划成熟源码阅读：[libc++ atomic](https://github.com/llvm/llvm-project/blob/main/libcxx/include/atomic)：核对 atomic/RMW/内存序，说明 atomic 不能自动维护多变量不变量。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **设计｜PImpl 与ABI稳定**（C62）— 速览：PImpl 隔离实现依赖并改善 ABI 稳定性，但引入间接访问与分配成本；口述：①含 unique_ptr<Impl> 的类为何常需在 cpp 定义析构？②ArenaServer SDK 如何隐藏实现？；深挖：[C++ Core Guidelines I.27](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#i27-for-stable-library-abi-consider-the-pimpl-idiom)
  - [ ] **可观测性｜压力停顿信息PSI**（L62）— 速览：PSI 汇总 CPU、内存和IO资源争用导致任务停顿的时间比例，可用于容量与退避判断；口述：①some 与 full 压力有何区别？②ArenaServer 如何用 PSI 区分CPU饱和和IO阻塞？；深挖：[Linux PSI](https://www.kernel.org/doc/html/latest/accounting/psi.html)
  - [ ] **网络｜Network Namespace、veth 与容器网络**（N62）— 速览：network namespace 隔离接口、路由和 socket 等网络栈视图，veth 对像虚拟网线连接两个 namespace；容器流量常再经过 bridge、路由或 NAT；口述：①veth 一端收到的包如何出现在另一端？②ArenaServer 容器到宿主正常、到外网失败时按哪些网络层逐段排查？；深挖：[network_namespaces(7)](https://man7.org/linux/man-pages/man7/network_namespaces.7.html)
  - [ ] **体系结构/系统｜seccomp 系统调用沙箱**（S62）— 速览：seccomp-BPF 根据系统调用号和参数限制进程可进入的内核接口，默认拒绝策略能缩小攻击面；规则过紧会造成运行期失败，需基于真实路径测试；口述：①seccomp 与 namespace/capability 分别隔离什么？②ArenaServer Room 进程最小 syscall 集如何通过审计生成并在 CI 验证？；深挖：[seccomp(2)](https://man7.org/linux/man-pages/man2/seccomp.2.html)
  - [ ] **算法与数据结构｜稳定哈希与雪崩效应**（A62）— 速览：非加密哈希需兼顾速度、分布和攻击输入，微小输入变化应充分扩散；口述：①碰撞与安全性有何区别？②客户端可控键如何防哈希洪泛？；深挖：[SipHash Paper](https://www.aumasson.jp/siphash/siphash.pdf)
  - [ ] ⭐ **数据库｜Redis Streams消费组**（D62）— 速览：消费组以PEL跟踪已投递未确认消息，恢复需claim且业务仍要去重；口述：①ACK不等于什么？②掉线任务怎样转移消费者？；深挖：[Redis Streams](https://redis.io/docs/latest/develop/data-types/streams/)
  - [ ] **分布式系统进阶｜容量规划与负载模型**（X62）— 速览：容量应由到达率、服务时间、并发、峰值和冗余预算推导，并用固定到达率压测验证拐点；口述：①Little定律如何用？②ArenaServer单房与全局容量怎样拆算？；深挖：[Google SRE Load Balancing](https://sre.google/sre-book/load-balancing-frontend/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 46）：C46 / L46 / N46 / S46 / A46 / D46 / X46；第2组（Day 30）：C30 / L30 / N30 / S30 / A30 / D30 / X30；第3组（Day 14）：C14 / L14 / N14 / S14 / A14 / D14 / X14。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：拓扑排序与并查集，4题）**：1. [207 Course Schedule](https://leetcode.cn/problems/course-schedule/)（Medium）　2. [210 Course Schedule II](https://leetcode.cn/problems/course-schedule-ii/)（Medium）　3. [802 Find Eventual Safe States](https://leetcode.cn/problems/find-eventual-safe-states/)（Medium）　4. [684 Redundant Connection](https://leetcode.cn/problems/redundant-connection/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>分组40题</td>
		<td>InterviewQuestionBank</td>
		<td>C++/OS/网络/状态/工程各8题</td>
		<td>题目 → source/evidence入口</td>
		<td>至少32题使用真实项目证据；未来能力单独标注</td>
	</tr>
	<tr>
		<td>统一答案结构</td>
		<td>AnswerCard</td>
		<td>结论/原理/证据/取舍/边界</td>
		<td>问题 → 2–4分钟回答</td>
		<td>每题至少一个失败时序，不能堆名词</td>
	</tr>
	<tr>
		<td>检查源码精度</td>
		<td>SourceAnchorCheck</td>
		<td>路径、符号、当前diff</td>
		<td>答案 → 可定位事实</td>
		<td>不拿目标图代替运行图，不编造测量值</td>
	</tr>
	<tr>
		<td>追问与盲答</td>
		<td>InterviewRubric</td>
		<td>两层追问、0–5评分</td>
		<td>随机题 → 得分</td>
		<td>atomic多字段、timeout未知结果、P99样本等边界必须问</td>
	</tr>
	<tr>
		<td>录音复盘</td>
		<td>MockInterviewRecord</td>
		<td>两轮60分、低分题列表</td>
		<td>转写 → 修订与24h复问</td>
		<td>准确率≥80%；缺证据回实际测试或明确未知</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

以下40个起始问题按五组组织，每题括号给出实际落点或待实现边界；它们是练习题与答题抓手，不代表已完成录音：

<table header-row="true">
	<tr>
		<td>编号</td>
		<td>问题</td>
		<td>答案必须落到的机制</td>
	</tr>
	<tr>
		<td>C1</td>
		<td>shared_ptr为什么不能让Host任意线程析构？</td>
		<td>引用计数安全≠owner对象析构安全；Host mailbox只在owner lock weak</td>
	</tr>
	<tr>
		<td>C2</td>
		<td>ConnectionTimer为何不可复制？</td>
		<td>唯一取消责任，move转移，reset交换清空防重复cancel</td>
	</tr>
	<tr>
		<td>C3</td>
		<td>RoomActor为何用PImpl？</td>
		<td>实现依赖隔离与owner状态封装，代价是间接/分配</td>
	</tr>
	<tr>
		<td>C4</td>
		<td>span跨异步回调为何危险？</td>
		<td>不拥有buffer，PacketCodec callback返回后view过期</td>
	</tr>
	<tr>
		<td>C5</td>
		<td>std::move为何不等于零拷贝？</td>
		<td>转为右值，实际类型/allocator决定是否移动与成本</td>
	</tr>
	<tr>
		<td>C6</td>
		<td>RoomActor怎样提供强异常安全？</td>
		<td>working及journal副本先准备，nothrow提交最后发生</td>
	</tr>
	<tr>
		<td>C7</td>
		<td>relaxed身份计数保证什么？</td>
		<td>process-local唯一号分配，不发布其他内存也不保证跨进程</td>
	</tr>
	<tr>
		<td>C8</td>
		<td>atomic一个字段能维护整个registry吗？</td>
		<td>player/room/lease多字段不变量仍需事务锁/owner协议</td>
	</tr>
	<tr>
		<td>L1</td>
		<td>fd复用为何会误投事件？</td>
		<td>fd数字不是连接身份，poller注册代数与ConnectionId</td>
	</tr>
	<tr>
		<td>L2</td>
		<td>eventfd唤醒为何不等于一个任务？</td>
		<td>合并计数/队列才是事实，owner处理pending functors</td>
	</tr>
	<tr>
		<td>L3</td>
		<td>timerfd晚触发如何catch-up？</td>
		<td>Room绝对deadline、maxCatchUp与skippedWallSlots</td>
	</tr>
	<tr>
		<td>L4</td>
		<td>SIGTERM为什么转事件？</td>
		<td>signalfd/signal_set避免裸信号处理器做复杂工作</td>
	</tr>
	<tr>
		<td>L5</td>
		<td>epoll DEL之后旧batch安全吗？</td>
		<td>EventLoop/Poller当前注册失效检查与Channel寿命</td>
	</tr>
	<tr>
		<td>L6</td>
		<td>nonblocking accept返回EAGAIN说明什么？</td>
		<td>暂无就绪连接，退出本轮而不是停止listener</td>
	</tr>
	<tr>
		<td>L7</td>
		<td>FD耗尽怎么验证？</td>
		<td>受限测试环境、idle-fd/失败路径；sanitizer内部也可能需FD</td>
	</tr>
	<tr>
		<td>L8</td>
		<td>容器127.0.0.1和宿主相同吗？</td>
		<td>network namespace隔离，当前main loopback限制</td>
	</tr>
	<tr>
		<td>N1</td>
		<td>一次send为何不等一次recv？</td>
		<td>TCP字节流，PacketCodec增量分帧</td>
	</tr>
	<tr>
		<td>N2</td>
		<td>body length到底包括什么？</td>
		<td>7字节metadata+payload，prefix外的magic/length另算</td>
	</tr>
	<tr>
		<td>N3</td>
		<td>ET为何读到EAGAIN？</td>
		<td>边沿后需排空可读；resume也要处理已就绪数据</td>
	</tr>
	<tr>
		<td>N4</td>
		<td>partial write如何不重不漏？</td>
		<td>pending buffer+offset，仅推进实际发送字节</td>
	</tr>
	<tr>
		<td>N5</td>
		<td>FIN后能否继续发响应？</td>
		<td>half-close，两方向独立，输出排空后SHUT_WR</td>
	</tr>
	<tr>
		<td>N6</td>
		<td>RST和EOF如何区分？</td>
		<td>错误与有序半关闭，最终一次close清理</td>
	</tr>
	<tr>
		<td>N7</td>
		<td>HTTP limit_req管WS帧吗？</td>
		<td>只管握手请求；应用message/rate限制另做</td>
	</tr>
	<tr>
		<td>N8</td>
		<td>timeout能否说明发奖没执行？</td>
		<td>结果可能未知，持久幂等ledger当前待实现</td>
	</tr>
	<tr>
		<td>S1</td>
		<td>旧连接为何不能删新session？</td>
		<td>SessionBinding connectionId+epoch比较，lease有效性</td>
	</tr>
	<tr>
		<td>S2</td>
		<td>JWT有效为何还可能不能resume？</td>
		<td>registry当前epoch/expiry/grace权威，不只签名</td>
	</tr>
	<tr>
		<td>S3</td>
		<td>Room incarnation与member epoch为何分开？</td>
		<td>actor替换和成员离开重入是不同身份空间</td>
	</tr>
	<tr>
		<td>S4</td>
		<td>Gap与Duplicate如何影响seq？</td>
		<td>gap不推进；相同控制同seq不重复应用</td>
	</tr>
	<tr>
		<td>S5</td>
		<td>同seq不同控制为何Conflict？</td>
		<td>防不确定输入分歧，canonical group先统一拒绝</td>
	</tr>
	<tr>
		<td>S6</td>
		<td>replay为何记录空tick？</td>
		<td>tick连续与确定性，不由输入是否为空跳过逻辑时间</td>
	</tr>
	<tr>
		<td>S7</td>
		<td>Match Assigned是否就进入Room？</td>
		<td>当前只是pair ticket，无RoomAllocator自动衔接</td>
	</tr>
	<tr>
		<td>S8</td>
		<td>route epoch和TTL为何不能互替？</td>
		<td>当前route待实现；发现陈旧与写权fencing不同</td>
	</tr>
	<tr>
		<td>E1</td>
		<td>有界队列还会不公平吗？</td>
		<td>单热点占用cutoff，runnable预算/调度仍需设计</td>
	</tr>
	<tr>
		<td>E2</td>
		<td>RoomStop是否持久化战局？</td>
		<td>当前清actor并unavailable待办，没有持久checkpoint</td>
	</tr>
	<tr>
		<td>E3</td>
		<td>TSan preset绿能否称全测试零race？</td>
		<td>当前include过滤网络族，动态路径有限</td>
	</tr>
	<tr>
		<td>E4</td>
		<td>P99可否跨实例平均？</td>
		<td>不可；合并统一分布/桶，再算分位</td>
	</tr>
	<tr>
		<td>E5</td>
		<td>closed-loop为何隐藏停顿？</td>
		<td>等响应才继续发送，coordinated omission</td>
	</tr>
	<tr>
		<td>E6</td>
		<td>malloc火焰图宽就该换allocator吗？</td>
		<td>样本≠根因，要看分配者/lifetime和A/B</td>
	</tr>
	<tr>
		<td>E7</td>
		<td>Redis/PG现在实现了吗？</td>
		<td>Storage占位；不可拿方案当事实</td>
	</tr>
	<tr>
		<td>E8</td>
		<td>如何证明优化收益？</td>
		<td>固定五轮、全结果、噪声、P99/CPU/RSS与回滚门</td>
	</tr>
</table>


以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
for question in shuffledBank(seed):
  answerWithin(2_to_4_minutes)
  requireConclusionMechanismEvidenceTradeoffBoundary()
  askTwoFollowUps()
  recordRubricAndIncorrectClaims()
for weakAnswer:
  inspectCurrentSourceOrRunFocusedExperiment()
  replaceInventedScaleWithMeasuredOrExplicitUnknown()
repeatTwo60MinuteSessionsAndRetestAfter24Hours()
```

本日主调用链（未来组件是待实现设计）：

```plain text
40题分组 → 真实符号定位 → 五层答案 → 两层追问 → 录音转写 → 证据回补 → 24小时随机复问
```

失败时序与恢复：回答“多线程shared_ptr保证ConnectionHost安全”，追问最后引用在foreign线程释放时析构在哪运行。必须修正为Host的owner-only生命周期与Mailbox设计；如果只背“用weak_ptr防循环”，仍未解释owner最后释放风险。

## E. 对照当前真实源码

- `services/gateway/src/net/ConnectionHost.cpp`：Mailbox、requireOwner、析构与ConnectionTimer
- `services/room/src/RoomActor.cpp`：apply/step/replay的精确状态变化
- `services/gateway/src/net/OnlineRegistry.cpp`：SessionBinding与lease权威
- `CMakePresets.json`：Debug与TSan测试范围边界
- `services/storage/README.md`：数据库能力尚未实现，面试必须如实

实际源码节选，来自 services/gateway/src/net/ConnectionHost.cpp 第 165 行附近；以符号为长期定位入口：

```c++
ConnectionHost::~ConnectionHost() noexcept
{
    if (std::this_thread::get_id() != m_owner)
        std::terminate();
    stopPosting();
    notifyClosed();
}
void ConnectionHost::requireOwner() const
{
    if (std::this_thread::get_id() != m_owner)
        throw std::logic_error("connection host requires owner");
}
ConnectionPipeline& ConnectionHost::features()
{
    requireOwner();
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'RoomActorTest|OnlineRegistryTest|PacketCodecTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>可定位</td>
		<td>随机选40题至少32题</td>
		<td>2分钟内找到真实符号/实验，不靠目标图</td>
	</tr>
	<tr>
		<td>事实边界</td>
		<td>追问DB/RPC/百万在线</td>
		<td>明确尚未实现，不能虚构规模</td>
	</tr>
	<tr>
		<td>两层追问</td>
		<td>原理→并发→失败时序</td>
		<td>正确率≥80%，不循环定义</td>
	</tr>
	<tr>
		<td>录音</td>
		<td>两轮各60分钟+24h复问</td>
		<td>空泛答案0，低分项有修订证据</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 62。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	40 题每题 2–4 分钟；至少 32 题可用 ArenaServer 的代码/指标/故障证据回答；两轮 60 分钟录音；空泛答案=0；追问正确率≥80%。
</callout>

- [ ] **验收工具**：录屏/录音；问题 rubric；代码 permalink；性能/故障报告索引；Anki/Notion 复习记录。
- [ ] **高风险问题**：背结论无边界；数据记错；将相关性当因果；只讲成功不讲故障；回答无法定位代码；概念循环论证。
- [ ] **诊断 SOP**：录音转写→按结论/原理/证据/取舍/边界五项评分→缺证据回项目跑实验→修答案→24 小时后随机复问。
- [ ] **故障注入**：面试官追问：为什么不用 shared_ptr、如何证死锁、P99 如何测、DB 死锁如何定位、重试为何安全；每题至少两层追问。
- [ ] **必须保存的证据**：保存两轮录音、40 题 rubric、项目证据链接、低分题清单和复问成绩。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 任选上表一题，如何用五层结构在3分钟内回答？
2. 项目owner约束与C++语言标准保证有何不同？
3. 没有PG实现时，如何讲事务方案才诚实又有技术深度？
4. 哪条已有测试能证明你回答的失败路径？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：从上表选4题盲答并录音，只允许引用真实源码和已有数据。扩展练习：补齐40张答案卡与两层追问rubric，每张卡列一个容易误说的结论；两轮60分钟录音后把错误改为可定位机制，未来服务能力单独写“设计方案”。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>40个起始题与真实答题落点</td>
		<td>已实现且有证据</td>
		<td>本篇D节提供题库骨架；非录音完成证据</td>
	</tr>
	<tr>
		<td>现有源码/测试可支持的部分答案</td>
		<td>已实现且有证据</td>
		<td>Host、registry、Room/Match与codec</td>
	</tr>
	<tr>
		<td>两轮录音/32题项目证据/80%追问</td>
		<td>无法确认</td>
		<td>需本人实际盲答和评分，不能由文档生成替代</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
