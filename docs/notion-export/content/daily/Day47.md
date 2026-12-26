<table-of-contents />


计划日期：2026-11-19；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day46](Day46.md) · [Day48](Day48.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：对基线采样 perf；生成 flamegraph；列 top3 热点与证据。

交付判据：能区分 CPU、锁等待、I/O 等待；优化前保存 profile 与假设。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

On-CPU采样记录线程正在执行时的栈宽度，off-CPU观察阻塞/调度等待；它们的分母不同，不能把两张图的百分比直接相加。火焰图宽度是样本累计，不是函数墙钟总耗时，也不是自动的根因判定。

帧指针、DWARF、优化内联和build-id影响栈展开质量。采样必须命中正确PID/TID与稳定负载窗口；WSL/内核权限可能限制事件，失败要保留原因，不能补一张想象中的图。

原计划底层阅读：[perf-record(1)](https://man7.org/linux/man-pages/man1/perf-record.1.html)：采样频率、调用栈、符号与观察者效应。

原计划成熟源码阅读：[FlameGraph stackcollapse-perf.pl](https://github.com/brendangregg/FlameGraph/blob/master/stackcollapse-perf.pl)：解释宽度代表样本而非根因。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜线程局部存储**（C47）— 速览：thread_local 对象每线程一份并按线程生命周期初始化销毁，跨线程保存其地址会引入寿命与归属风险；口述：①函数局部 thread_local 何时初始化？②ArenaServer 每线程缓存怎样在 worker 退出时安全清理？；深挖：[cppreference storage duration](https://en.cppreference.com/w/cpp/language/storage_duration.html)
  - [ ] **事件IO｜异步IO信号所有权**（L47）— 速览：O_ASYNC/F_SETOWN 可让 fd 就绪触发信号，但信号排队与可扩展性限制使其适用面窄；口述：①怎样指定接收 IO 信号的线程？②ArenaServer 为何通常选择 epoll 而不是 SIGIO 驱动连接？；深挖：[fcntl(2)](https://man7.org/linux/man-pages/man2/fcntl.2.html)
  - [ ] **网络｜UDP 校验和、缓冲区与丢包观测**（N47）— 速览：UDP 接收按数据报交付，用户缓冲太小会截断，内核队列满会直接丢包；应用应监控 socket/系统丢包而不能把所有缺包归因于线路；口述：①MSG_TRUNC 表示什么？②ArenaServer 实时输入 UDP 丢包时如何区分内核接收队列溢出和路径丢失？；深挖：[udp(7)](https://man7.org/linux/man-pages/man7/udp.7.html)
  - [ ] **体系结构/系统｜UndefinedBehaviorSanitizer**（S47）— 速览：UBSan 对有符号溢出、错位访问、无效转换等未定义行为插桩；recover 与 trap 模式适用场景不同，仍需结合编译器警告和静态分析；口述：①为什么有符号整数溢出不是按二进制自然回绕的可移植保证？②ArenaServer 长度字段计算如何防止溢出绕过包大小上限？；深挖：[Clang UndefinedBehaviorSanitizer](https://clang.llvm.org/docs/UndefinedBehaviorSanitizer.html)
  - [ ] ⭐ **算法与数据结构｜Meet-in-the-Middle**（A47）— 速览：把指数搜索拆成两半并合并结果，可把约2^n降为约2^(n/2)的时间与空间；口述：①与普通分治区别？②小规模复杂匹配规则如何精确求解？；深挖：[Horowitz-Sahni Paper](https://doi.org/10.1145/321906.321909)
  - [ ] **数据库｜MySQL角色与最小权限**（D47）— 速览：角色聚合权限并按职责授予，应用账号不应拥有DDL、全库或授权权限；口述：①默认角色如何生效？②ArenaServer运行与迁移账号怎样分离？；深挖：[MySQL Roles](https://dev.mysql.com/doc/refman/8.4/en/roles.html)
  - [ ] **分布式系统进阶｜DNS TTL与负缓存**（X47）— 速览：解析器和客户端缓存正负结果，TTL只给上界意图而实现缓存与连接复用会延长切换；口述：①NXDOMAIN为何也会缓存？②服务切流怎样验证客户端收敛？；深挖：[RFC 2308](https://www.rfc-editor.org/rfc/rfc2308.html)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 31）：C31 / L31 / N31 / S31 / A31 / D31 / X31；第2组（Day 15）：C15 / L15 / N15 / S15 / A15 / D15 / X15。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：图搜索与最短路，4题）**：1. [133 Clone Graph](https://leetcode.cn/problems/clone-graph/)（Medium）　2. [332 Reconstruct Itinerary](https://leetcode.cn/problems/reconstruct-itinerary/)（Hard）　3. [695 Max Area of Island](https://leetcode.cn/problems/max-area-of-island/)（Medium）　4. [787 Cheapest Flights Within K Stops](https://leetcode.cn/problems/cheapest-flights-within-k-stops/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>锁定问题窗口</td>
		<td>ProfileManifest</td>
		<td>PID/TID/build-id/负载时间</td>
		<td>基线 → 可采样窗口</td>
		<td>先判CPU饱和还是等待，确保含稳态≥60秒</td>
	</tr>
	<tr>
		<td>采集CPU路径</td>
		<td>PerfCpuCapture</td>
		<td>perf.data、频率、栈模式</td>
		<td>目标线程 → 样本栈</td>
		<td>建议命令需perf权限；开销与符号完整度测量</td>
	</tr>
	<tr>
		<td>采集等待证据</td>
		<td>OffCpuCapture</td>
		<td>调度/阻塞事件、唤醒关系</td>
		<td>等待 → 分类</td>
		<td>offcputime/bpftrace后续可选；权限不足如实记录</td>
	</tr>
	<tr>
		<td>符号与归并</td>
		<td>StackSymbolizer</td>
		<td>对应二进制和debug符号</td>
		<td>地址 → 符号栈</td>
		<td>先核对build-id；不能拿另一版符号解释core/profile</td>
	</tr>
	<tr>
		<td>形成可证伪假设</td>
		<td>HotspotReport</td>
		<td>top3占比、源码链、A/B方案</td>
		<td>样本 → 优化假设</td>
		<td>样本可解释≥90%，采样开销<5%；未采样不优化</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

先看饱和信号，再选择采集。CPU高但吞吐低可能busy loop、锁自旋或序列化；CPU低而P99高可能mutex/futex等待、IO或runnable排队。一个宽malloc栈提示分配成本，不证明换allocator一定改善端到端；需要沿真实调用链看是谁分配、活多久、是否能减少工作。

现有RoomActor::step会排序roster/input、准备working副本、生成journal后提交，适合验证“大Room时排序还是复制更贵”的假设。RoomService::submit的mutex与OnlineRegistry共享状态是潜在等待点，但没有profile不能称热点。EventLoop::loop常在epoll_wait休眠是健康idle可能性，不应仅因栈宽就删等待。

建议待环境准备后针对已确认目标PID做perf record -F 99 -g -p <PID> -- sleep 60，再用perf report检查符号；这是未来手工命令说明，本次没有执行。off-CPU依系统内核工具选perf sched或eBPF，不能承诺一个命令在所有WSL可用。替代方案gdb线程快照快速但采样稀疏且扰动大，适合死锁现场，不适合量化函数CPU占比。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
classifyByResourceSignals()
captureSameSteadyWindow(cpuProfile, schedulerOrOffCpuProfile)
assert buildIdMatchesSymbols
for hotspot in top3:
  record(sampleShare, callerChain, suspectedMechanism)
  statePrediction("if X is cause, A/B changes metric Y")
measureInstrumentationOverheadAgainstUnprofiledRun()
```

本日主调用链（未来组件是待实现设计）：

```plain text
基线SLO/USE → PID/TID → on/off CPU原始样本 → build-id符号化 → 火焰图 → 源码验证 → top3假设 → 控制实验
```

失败时序与恢复：profile显示大量unknown地址，直接将剩余已解析栈归一化会夸大热点。先匹配debug符号、展开方式和权限，报告无法解释的比例；未达到90%可解释门槛就不下“top3根因”结论。

## E. 对照当前真实源码

- `services/room/src/RoomActor.cpp`：RoomActor::step包含规范排序、状态副本和journal提交，可定位候选成本
- `services/gateway/src/net/RoomService.cpp`：submit mutex与cutoff swap是需要实测的同步点
- `services/gateway/src/net/EventLoop.cpp`：loop/poll/queue路径用于区分idle与busy
- `CMakePresets.json`：编译设置影响符号与采样，非已生成profile

实际源码节选，来自 services/room/src/RoomActor.cpp 第 365 行附近；以符号为长期定位入口：

```c++
        throw std::overflow_error("room tick identity exhausted");

    Snapshot working{
        state.room.id(),
        state.current.incarnation,
        state.current.tick + 1,
        0,
        state.reconcile(members)
    };
    std::vector<std::size_t> order(inputs.size());
    std::iota(order.begin(), order.end(), 0);
    std::sort(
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
		<td>busy loop</td>
		<td>隔离测试handler重复计算</td>
		<td>on-CPU热点明显，无IO假象</td>
	</tr>
	<tr>
		<td>持锁sleep</td>
		<td>仅测试桩内sleep持锁</td>
		<td>off-CPU等待关联持锁线程</td>
	</tr>
	<tr>
		<td>慢IO</td>
		<td>隔离依赖延迟</td>
		<td>业务CPU低但等待长，定位真实边界</td>
	</tr>
	<tr>
		<td>观察者效应</td>
		<td>同参数开/关采样</td>
		<td>开销<5%，样本解释≥90%</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 47。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	采样覆盖≥60 秒且包含稳态；on-CPU/off-CPU 总样本可解释≥90%；列出 top3 热点各占比；每个优化假设绑定 profile 证据；采样开销<5%。
</callout>

- [ ] **验收工具**：perf record/report；perf sched/timechart；FlameGraph；bpftrace/offcputime；pidstat -w；gdb thread dump。
- [ ] **高风险问题**：符号缺失；优化错进程/错阶段；把锁等待误判 CPU；采样频率过高；busy loop 与阻塞混淆；内联导致归因错误。
- [ ] **诊断 SOP**：先用 USE/RED 判 CPU 还是等待→pidstat 找线程→on/off CPU 各采样→检查符号→火焰图定位→源码验证调用链→提出可证伪假设。
- [ ] **故障注入**：注入一个 busy loop、一个持锁 sleep、一个慢 I/O；要求仅靠 profile 正确分类三者。
- [ ] **必须保存的证据**：保存原始 perf.data、两张火焰图、top3 表、诊断推理链和未优化基线。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. epoll_wait栈很宽为什么可能是正常？
2. RoomActor step的哪几段可能分配或排序，如何验证？
3. on-CPU百分比和off-CPU百分比为何不能相加？
4. 符号不匹配会怎样产生可信但错误的结论？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：不运行profiler，先画RoomActor step实际分配/排序/提交调用链，写三个可被测量推翻的假设。扩展练习：在隔离基线中分别注入busy loop、持锁等待、慢IO并盲判；实际使用perf或其他工具后，将真实成功命令与限制记入Obsidian tool note，不能仅保存图片。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>可供profile的真实owner/同步路径</td>
		<td>已实现且有证据</td>
		<td>RoomActor::step、RoomService::submit、EventLoop</td>
	</tr>
	<tr>
		<td>本日on/off CPU数据与火焰图</td>
		<td>无法确认</td>
		<td>本次未采样，不宣称存在top3性能根因</td>
	</tr>
	<tr>
		<td>≥60秒/可解释≥90%/开销<5%</td>
		<td>无法确认</td>
		<td>需要未来原始profile及对照数据</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
