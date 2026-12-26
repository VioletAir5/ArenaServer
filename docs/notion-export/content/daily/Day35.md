<table-of-contents />


计划日期：2026-11-07；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day34](Day34.md) · [Day36](Day36.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：实现有界 mailbox、每轮消息预算、热点 Room 降级/驱逐。

交付判据：单热点房间不能饿死其他房间；队列深度/P99 可观测；过载明确拒绝。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

有界 mailbox 把过载变成可预期拒绝：容量要同时约束消息数、最大单消息字节和 producer 暂存。公平性不是“每个房间有队列”就自动成立；全局 FIFO 中一个房间的十万条消息仍可挡住后面所有普通房间。

每轮消息预算解决可调度工作量，wall-time 预算解决单个 handler 很慢的情况；协作调度无法抢占已经进入的 500 ms 无限循环。Room 单写者保证 actor 内无须加锁，但多线程 producer 与 stop 共享 mailbox admission，仍需要互斥保护。

原计划底层阅读：背压、公平调度、head-of-line blocking；[Google SRE: Handling Overload](https://sre.google/sre-book/handling-overload/)。

原计划成熟源码阅读：[Skynet skynet_mq.c](https://github.com/cloudwu/skynet/blob/master/skynet-src/skynet_mq.c)：追全局 runnable queue 与单服务 mailbox。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **错误处理｜嵌套异常与上下文传播**（C35）— 速览：throw_with_nested 可保留底层异常并附加高层上下文，诊断链须递归提取且避免切片；口述：①nested_exception 如何保存原因链？②ArenaServer 加载配置失败时怎样同时保留文件、解析和业务上下文？；深挖：[cppreference nested_exception](https://en.cppreference.com/w/cpp/error/nested_exception.html)
  - [ ] **文件系统｜openat2 路径解析约束**（L35）— 速览：openat2 的 RESOLVE 标志可限制符号链接、挂载点和目录逃逸，降低不可信路径解析竞态；口述：①RESOLVE_BENEATH 与 RESOLVE_IN_ROOT 有何区别？②ArenaServer 模组加载如何限制路径留在资源根目录？；深挖：[openat2(2)](https://man7.org/linux/man-pages/man2/openat2.2.html)
  - [ ] **网络｜BBR 与带宽时延积**（N35）— 速览：BBR 通过估计瓶颈带宽和最小 RTT 建立发送模型，不以丢包作为唯一拥塞信号；队列中合适的在途数据量与带宽时延积相关；口述：①BDP 如何估算，为什么高 BDP 链路需要更大窗口？②ArenaServer 跨地域 RPC 切换 BBR 前怎样设计公平性与尾延迟对照实验？；深挖：[Google Research — BBR Congestion-Based Congestion Control](https://research.google/pubs/bbr-congestion-based-congestion-control/)
  - [ ] **体系结构/系统｜Roofline 模型与内存带宽上限**（S35）— 速览：Roofline 用算术强度把性能上限分为计算受限与内存带宽受限；优化前应判断热点离哪条上限更近，否则继续减少指令可能无法改善由内存流量决定的吞吐；口述：①算术强度如何计算，ridge point 表示什么？②ArenaServer AOI 扫描在 CPU IPC 不高却内存带宽接近峰值时，应优先压缩数据、分块还是加线程？；深挖：[Williams et al. — Roofline: An Insightful Visual Performance Model](https://crd.lbl.gov/assets/pubs_presos/roofline-ieee.pdf)
  - [ ] **算法与数据结构｜环形缓冲区**（A35）— 速览：固定数组与读写游标避免搬移，必须明确满空判定和并发内存序；口述：①如何区分满与空？②网络收包缓冲怎样处理回绕和扩容？；深挖：[Linux Circular Buffers](https://www.kernel.org/doc/html/latest/core-api/circular-buffers.html)
  - [ ] **数据库｜Optimizer Trace**（D35）— 速览：Optimizer Trace记录候选访问路径、转换和成本选择，适合解释EXPLAIN未说明的淘汰原因；口述：①为何不能长期全量开启？②错误索引选择怎样取证？；深挖：[MySQL Optimizer Trace](https://dev.mysql.com/doc/refman/8.4/en/optimizer-tracing.html)
  - [ ] ⭐ **分布式系统进阶｜Three-Phase Commit边界**（X35）— 速览：3PC增加pre-commit以在同步且无分区假设下降低阻塞，但不能在真实异步分区网络中普遍保证安全活性；口述：①3PC比2PC多什么状态？②为何工程中远少于共识提交？；深挖：[Nonblocking Commit Paper](https://dl.acm.org/doi/10.1145/800215.806891)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 19）：C19 / L19 / N19 / S19 / A19 / D19 / X19；第2组（Day 3）：C03 / L03 / N03 / S03 / A03 / D03 / X03。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：堆与优先队列，4题）**：1. [215 Kth Largest Element](https://leetcode.cn/problems/kth-largest-element-in-an-array/)（Medium）　2. [347 Top K Frequent Elements](https://leetcode.cn/problems/top-k-frequent-elements/)（Medium）　3. [378 Kth Smallest in Sorted Matrix](https://leetcode.cn/problems/kth-smallest-element-in-a-sorted-matrix/)（Medium）　4. [767 Reorganize String](https://leetcode.cn/problems/reorganize-string/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>核对已有界限</td>
		<td>RoomService::State::submit</td>
		<td>maxPending / pendingRooms</td>
		<td>Command → bool accepted</td>
		<td>false 时 callback 不会调用；调用方必须自行回复拒绝</td>
	</tr>
	<tr>
		<td>定义公平工作单元</td>
		<td>RoomRunQueue</td>
		<td>runnable RoomId 环+scheduled 标志</td>
		<td>空→非空 → 入 runnable 一次</td>
		<td>避免同 actor 并发执行；队列有界且去重</td>
	</tr>
	<tr>
		<td>实施每轮预算</td>
		<td>runOneRoom(maxMessages,maxDuration)</td>
		<td>每 Room 待办 deque</td>
		<td>一轮 → 剩余重新排尾</td>
		<td>预算 N 精确处理 N 条；慢 handler 需拆小任务</td>
	</tr>
	<tr>
		<td>过载反馈</td>
		<td>MailboxAdmissionResult</td>
		<td>拒绝原因、重试建议、优先级</td>
		<td>full → 明确拒绝</td>
		<td>不要静默 drop 有副作用命令；重试必须退避</td>
	</tr>
	<tr>
		<td>销毁和观测</td>
		<td>retireRoom / aggregateMetrics</td>
		<td>generation、depth、lag 分桶</td>
		<td>停止 → 取消/结算待办</td>
		<td>先关闭 admission 再清队列；指标不用 room_id label</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前实现已经有全局 1024、每 Room 256 的默认 admission 界限，且在 owner 的 50 ms cutoff 把 pending 整批 swap 出来，按 RoomId 分组 step。它与原计划的“独立 runnable queue + 每轮消息预算”不同：当前每 tick 接纳一个有限 batch，maxInputsPerTick 对每房间工作量形成界限，尚没有可动态轮转的公平执行器；不能从有界就宣称 1000 普通房间 P99≤10 ms。

实现 runnable 模型时只允许一个 scheduled token 代表一个 Room。producer 由空变非空时入全局队列；consumer 取出 token，最多执行 N 条，将剩余非空队列重新排尾；最后一次检查非空与清 scheduled 必须和生产者入队协商，否则可能丢唤醒。用同一小锁处理队列和 scheduled 比先做无锁结构更容易证明正确。

预算是消息数而不是 CPU 预留。昂贵 handler 应拆成可中断步骤或移到有界计算池，结果带 epoch 回 owner；不能把同一 RoomActor 任意放多个线程。替代方案是静态分片 owner，简单且局部性好，但一个热点仍会拖慢同 shard 普通房间，需要热点迁移或准入隔离。

待实现公平队列的所有权：

```mermaid
flowchart LR
    P["多个producer"] --> L["mailbox admission lock"]
    L --> Q["每Room有界队列"]
    L --> R["唯一runnable token"]
    R --> O["固定owner执行最多N条"]
    O --> C["锁外completion"]
    O --> R
```

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
submit(room, msg):
  lock(mailbox)
  if retired or bytes+msg.bytes>limit: return Reject
  append(msg)
  if !scheduled: scheduled=true; runnable.push(roomToken)
run(roomToken):
  executeAtMost(N, ownerOnly)
  underLock:
    if queue.notEmpty(): runnable.push(roomToken)
    else: scheduled=false
```

本日主调用链（未来组件是待实现设计）：

```plain text
连接 producer → submit 有界准入 → Room runnable token → owner 处理 N 条 → 有剩余排尾 → completion 回连接 owner
```

失败时序与恢复：consumer 看到队列空，producer 此时追加但看到 scheduled=true 不再唤醒，consumer 随后设 false，会永久滞留。必须把“判空、清 scheduled”与 producer 的空转非空登记置于同一同步协议。Room 析构先退役 token，迟到任务核验 generation 后只释放值，不获得 actor 引用。

## E. 对照当前真实源码

- `services/gateway/src/net/RoomService.cpp`：submit、step、stop 是当前有界 cutoff mailbox
- `services/gateway/include/net/RoomService.h`：默认容量、20 Hz、maxCatchUp 与 metrics 定义
- `tests/room/RoomServiceTest.cpp`：有并发 producer、容量拒绝、停止后回调等测试

实际源码节选，来自 services/gateway/src/net/RoomService.cpp 第 137 行附近；以符号为长期定位入口：

```c++
    bool submit(Command command)
    {
        std::lock_guard lock(mutex);
        if (!accepting || pending.size() >= config.maxPending)
            return false;
        try
        {
            auto [count, inserted] = pendingRooms.try_emplace(
                command.room,
                0
            );
            (void)inserted;
            if (count->second >= config.maxPendingPerRoom)
                return false;
            try
            {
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
		<td>容量边界</td>
		<td>逐条填到 global/per-room 上限再多一条</td>
		<td>上限以内接纳，超限 false 且不回调</td>
	</tr>
	<tr>
		<td>公平性</td>
		<td>1 热点 10 万 msg/s 与 1000 普通 Room</td>
		<td>普通 P99 tick lag≤10 ms，预算误差≤1</td>
	</tr>
	<tr>
		<td>handler 过慢</td>
		<td>一个 handler 忙 500 ms</td>
		<td>可观测 lag；不可宣称协作调度能抢占它</td>
	</tr>
	<tr>
		<td>关闭竞态</td>
		<td>producer 持续提交时 owner stop</td>
		<td>已收命令完成一次，拒绝命令零回调，无 UAF</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 35。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	1 热点 Room 10 万 msg/s 时，1000 普通 Room 的 P99 tick lag≤10 ms；mailbox 达上限后明确拒绝；内存上界可计算；单轮预算误差≤1 条。
</callout>

- [ ] **验收工具**：wrk2/自制 bot；Prometheus mailbox_depth/tick_lag/drop；perf sched；top -H；gdb；TSan。
- [ ] **高风险问题**：无限 mailbox OOM；单 actor 死循环；公平队列实现竞态；拒绝后重试风暴；优先级反转；队列析构 UAF。
- [ ] **诊断 SOP**：看 per-room 队列和 lag→top/perf 找独占线程→gdb 栈查循环→TSan 查队列竞态→验证预算/轮转→设置有界队列与 Retry-After→压力复验。
- [ ] **故障注入**：热点 Room 洪泛；handler 忙循环 500 ms；消费者暂停；客户端无退避重试；销毁仍有消息的 Room。
- [ ] **必须保存的证据**：保存公平性延迟图、队列/内存上界计算、drop/retry 曲线、线程栈和 Sanitizer 报告。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 当前每个 RoomActor 为什么无锁而 mailbox 必须有锁？
2. maxPendingPerRoom 与 actor.maxInputsPerTick 有什么配置不变量？
3. 有界 FIFO 为什么仍会饿死普通房间？
4. 怎样证明 scheduled 标志不会丢唤醒？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：按现有 RoomServiceTest 的 fake scheduler 写一个单线程 runnable ring 模型，预算设 3，输入两个房间各 7 条，断言执行顺序和每轮≤3。扩展练习：加入并发 producer、字节界限、retire generation 和拒绝反馈；用热点/普通两类 histogram 证明公平性，不能把每房间 ID 放进 Prometheus label。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>全局/每 Room 有界 mailbox</td>
		<td>已实现且有证据</td>
		<td>State::submit；默认 1024 / 256</td>
	</tr>
	<tr>
		<td>固定 owner / 20 Hz cutoff / 有界 catch-up</td>
		<td>已实现且有证据</td>
		<td>State::step、tick、maxCatchUp</td>
	</tr>
	<tr>
		<td>runnable 轮转与每轮独立预算</td>
		<td>尚未实现</td>
		<td>当前按 RoomId 遍历 cutoff batch</td>
	</tr>
	<tr>
		<td>10 万 msg/s / 1000 Room 公平性</td>
		<td>无法确认</td>
		<td>默认 maxRooms=128；需显式配置并实测</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
