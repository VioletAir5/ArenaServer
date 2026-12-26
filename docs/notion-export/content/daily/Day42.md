<table-of-contents />


计划日期：2026-11-14；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day41](Day41.md) · [Day43](Day43.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：跑 TSan；实现拒绝新请求→完成旧请求→deadline 强退→持久化状态。

交付判据：无 data race；SIGTERM 可预测退出；重启后幂等恢复；无僵尸 route。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Data race 是缺少 happens-before 的冲突内存访问，逻辑竞态则可能在所有访问都加锁时仍发生。TSan 的零报告只覆盖此次执行到的交错，不证明没有死锁，也不证明持久恢复幂等。

Drain 是停止接纳新工作、允许已接纳工作完成、到绝对deadline强退的状态机。TCP 发送完响应后的 shutdown(SHUT_WR) 只关闭发送方向，仍需接收 FIN/EOF或超时清理；直接停止 executor 会使取消回调和资源回收永远不执行。

原计划底层阅读：[ThreadSanitizer](https://clang.llvm.org/docs/ThreadSanitizer.html) + [Google SRE: Handling Overload](https://sre.google/sre-book/handling-overload/)：race、drain 与过载动作。

原计划成熟源码阅读：[Envoy drain_manager_impl.cc](https://github.com/envoyproxy/envoy/blob/main/source/server/drain_manager_impl.cc) + [PostgreSQL recovery tests](https://github.com/postgres/postgres/tree/master/src/test/recovery/t)：比较 drain 状态与恢复判据。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜栅栏同步**（C42）— 速览：atomic_thread_fence 可在没有对同一原子执行加载存储的位置建立排序，但必须配合原子通信才能形成跨线程同步；口述：①fence-fence synchronization 需要哪些条件？②ArenaServer 环形队列何时需要栅栏而不是更强的原子操作？；深挖：[cppreference atomic_thread_fence](https://en.cppreference.com/w/cpp/atomic/atomic_thread_fence.html)
  - [ ] **网络｜粘包与流式协议**（L42）— 速览：TCP提供有序字节流而非消息边界，应用层必须用长度、分隔符或定长协议分帧；口述：①一次 send 对应一次 recv 吗？②ArenaServer 解码器如何处理半包和多包？；深挖：[tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html)
  - [ ] **网络｜HTTP/2 多路复用与流量控制**（N42）— 速览：HTTP/2 在一个连接上复用多个流并分别标识帧，但 TCP 丢包仍会阻塞连接内所有流；连接级与流级窗口都需要正确更新以形成背压；口述：①HTTP/2 如何消除 HTTP/1.1 应用层队头阻塞却仍受 TCP 队头阻塞？②ArenaServer gRPC 大响应如何避免占满连接窗口饿死心跳？；深挖：[RFC 9113 — HTTP/2](https://www.rfc-editor.org/rfc/rfc9113.html)
  - [ ] **体系结构/系统｜eBPF 可观测性与验证器**（S42）— 速览：eBPF 程序在内核挂载点执行并经验证器检查安全性，可低开销采集调度、网络和系统调用事件；采样与聚合设计仍会造成观测开销和偏差；口述：①验证器为何限制循环和指针访问？②ArenaServer off-CPU 延迟如何用 eBPF 区分锁等待、I/O 与调度排队？；深挖：[Linux BPF Documentation](https://docs.kernel.org/bpf/index.html)
  - [ ] **算法与数据结构｜Floyd-Warshall**（A42）— 速览：动态规划按允许中间点集合求全源最短路，时间O(V³)、空间O(V²)；口述：①状态转移为何不重不漏？②小规模机房拓扑何时适用？；深挖：[NIST Floyd-Warshall](https://xlinux.nist.gov/dads/HTML/floydWarshall.html)
  - [ ] **数据库｜多线程副本应用**（D42）— 速览：副本可按依赖并行应用事务以降低延迟，但提交顺序与冲突检测约束并行度；口述：①worker更多为何不总更快？②大事务如何拖慢追赶？；深挖：[MySQL Replica Threads](https://dev.mysql.com/doc/refman/8.4/en/replication-threads.html)
  - [ ] ⭐ **分布式系统进阶｜重试预算**（X42）— 速览：限制重试占比可防依赖故障时放大负载，且只重试瞬态和幂等操作；口述：①多层重试为何指数放大？②ArenaServer在哪一层重试？；深挖：[Google SRE Overload](https://sre.google/sre-book/handling-overload/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 26）：C26 / L26 / N26 / S26 / A26 / D26 / X26；第2组（Day 10）：C10 / L10 / N10 / S10 / A10 / D10 / X10。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：并发与系统调度思维，4题）**：1. [1115 Print FooBar Alternately](https://leetcode.cn/problems/print-foobar-alternately/)（Medium）　2. [1117 Building H2O](https://leetcode.cn/problems/building-h2o/)（Medium）　3. [1226 Dining Philosophers](https://leetcode.cn/problems/the-dining-philosophers/)（Medium）　4. [1882 Process Tasks Using Servers](https://leetcode.cn/problems/process-tasks-using-servers/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>固定停止入口</td>
		<td>main signal adapter</td>
		<td>SIGTERM → owner事件</td>
		<td>信号 → begin stop</td>
		<td>现有 epoll signalfd / Asio signal_set；不在裸信号处理器加锁</td>
	</tr>
	<tr>
		<td>退役接纳</td>
		<td>Server::stop / Host::shutdown</td>
		<td>accepting/draining状态</td>
		<td>新连接/新请求 → 拒绝</td>
		<td>listener与业务各层都关入口，100ms内可观测</td>
	</tr>
	<tr>
		<td>等待在途请求</td>
		<td>RequestDispatcher::drain</td>
		<td>pending表、replyDepth</td>
		<td>旧请求 → 一次终态</td>
		<td>回调重入不能提前通知 drained；晚回包看generation</td>
	</tr>
	<tr>
		<td>强制收敛与回收</td>
		<td>stopDeadline timer</td>
		<td>绝对deadline、cancel owner</td>
		<td>仍未完成 → timeout/close</td>
		<td>不要先停loop；先取消/关闭、回收，再join</td>
	</tr>
	<tr>
		<td>恢复和race验证</td>
		<td>RecoveryHarness / TSan suite</td>
		<td>状态checkpoint、幂等键、资源计数</td>
		<td>重启 → 不重复副作用</td>
		<td>持久恢复/route当前待建；TSan全测与过滤preset分清</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前 Host::shutdown 先设 m_draining，解除旧的应用读暂停，让底层继续读取以观察 EOF；received 通过 acceptingInput 丢弃新应用字节。若 handler 提供 onDraining，等待其 pending map 清空后 finishDrain，再调用 transport->shutdown。这个顺序避免“一暂停读取就看不到 FIN”。Host 用 m_eventDepth 推迟 closed 通知，应保留以应对同步重入。

RequestDispatcher::finish 校验 request id 与 generation，先从 pending 移除、取消 timer，再发回复并通知 drained；replyDepth 防回复期间重入使 drain 完成过早。Host poster mailbox 在 close 后停止接纳跨线程完成，且 weak Host 只在 owner 获取，避免 foreign 线程最后释放 owner-affine对象。停止不是简单 bool，更涉及 executor何时允许销毁。

现有 main 收到停止信号先 stop Room/Match维护，再 stop 网络server；所以不能宣称“所有旧 Room mailbox 已完成业务”，RoomService::stop 会以 unavailable结算等待命令并清actor。若未来要求保存战局，需在新 drain状态中先持久化/迁移成功再退役actor。TSan preset当前只过滤网络测试族，不等于计划“全测试0race”；ASan与TSan分开构建执行。

下图只描绘当前Host层的主要状态；全服务持久化drain仍待实现：

```mermaid
stateDiagram-v2
    [*] --> Running
    Running --> Draining: shutdown
    Draining --> WriteShutdown: protocol drained
    WriteShutdown --> Closed: EOF或deadline close
    Running --> Closed: close或transport error
    Draining --> Closed: close或transport error
```

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
Running -> Draining:
  stopAcceptingConnections()
  stopAdmittingApplicationRequests()
  awaitPendingOrAbsoluteDeadline()
onDrained:
  flushWritesThenShutdownWrite()
onDeadline:
  cancelPendingOnce(); closeTransports()
afterOwnersReclaimed:
  persistOrVerifyRecoveryDecision()
  joinWorkers(); destroyExecutors()
```

本日主调用链（未来组件是待实现设计）：

```plain text
SIGTERM → signalfd/signal_set → server stop → Host draining → RequestDispatcher pending清理 → finishDrain → transport shutdown → deadline close → owner回收 → join
```

失败时序与恢复：旧响应处理期间同步重入触发 close，若 drained先发出就可能销毁协议对象，随后reply仍访问它。replyDepth与eventDepth分别保护请求和Host栈内回调；超时回调晚到也必须检查generation，不重复reply或释放permit。

## E. 对照当前真实源码

- `services/gateway/src/net/ConnectionHost.cpp`：shutdown / finishDrain / acceptingInput / eventDepth
- `services/gateway/src/net/RequestDispatcher.cpp`：notifyDrained、finish、replyDepth
- `services/gateway/app/main.cpp`：epoll信号转事件和Asio信号回调；Room先stop
- `tests/gateway/net/CMakeLists.txt`：现有 MessageDrainTransport 三后端测试
- `CMakePresets.json`：TSan过滤范围有限，不是全测试

实际源码节选，来自 services/gateway/src/net/ConnectionHost.cpp 第 320 行附近；以符号为长期定位入口：

```c++
void ConnectionHost::shutdown()
{
    requireOwner();
    if (m_closing || m_draining)
        return;
    auto keep = shared_from_this();
    m_draining = true;
    ++m_eventDepth;
    try
    {
        // Once input is quiescent, reads only discard bytes or
        // observe EOF. A stale application/authentication pause must
        // not hide peer FIN.
        if (m_pauseReasons)
        {
            m_pauseReasons = 0;
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'MessageDrainTransport|RequestDispatcher|TcpConnectionTest|ConnectionHost' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>正常drain</td>
		<td>有在途延迟回复时SIGTERM</td>
		<td>100ms内拒新，旧请求恰一终态</td>
	</tr>
	<tr>
		<td>deadline</td>
		<td>handler永不完成、peer不FIN</td>
		<td>10秒内收敛，资源回到基线</td>
	</tr>
	<tr>
		<td>重入关闭</td>
		<td>reply中close/stop，再投迟到完成</td>
		<td>无重复reply、无UAF、自join</td>
	</tr>
	<tr>
		<td>持久恢复</td>
		<td>先补存储后重启100次</td>
		<td>零重复结算、零僵尸route、FD不泄漏</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 42。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	TSan 全测试 0 race；SIGTERM 后 100 ms 内停止接新请求、10 秒内完成 drain；超时任务被取消；重启 100 次 0 重复结算/0 僵尸 route/0 FD 泄漏。
</callout>

- [ ] **验收工具**：TSan；gdb `thread apply all bt`；helgrind（交叉验证）；kill/timeout；lsof；Prometheus inflight/ready；core dump。
- [ ] **高风险问题**：锁顺序反转死锁；条件变量丢唤醒；signal handler 做非 async-signal-safe 操作；join 自己；shutdown callback 循环引用；use-after-free。
- [ ] **诊断 SOP**：先 TSan/race→SIGTERM 后观察 ready/inflight→超时则 thread dump 画 wait-for graph→核对锁顺序和 join→ASan/LSan 查析构→把信号仅转成事件→100 次复验。
- [ ] **故障注入**：在持锁时触发 shutdown；两个线程反序锁；丢一次 notify；callback 捕获 service shared_ptr；drain 中注入慢请求。
- [ ] **必须保存的证据**：保存 TSan/Helgrind、死锁线程栈与 wait-for 图、100 次关闭时长、FD/route 核对和修复测试。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. Host drain 为什么恢复底层读而丢弃应用字节？
2. replyDepth 与 eventDepth 各保护什么重入？
3. 当前main先stop Room意味着哪些等待命令不会完成模拟？
4. 为什么TSan preset跑绿不等于“全测试无race”？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：读完shutdown后独立画 Host、protocol、transport三个状态机，写取消回调已就绪与reply内close两个用例。扩展练习：设计Room持久checkpoint drain阶段，限制等待deadline且失败明确拒绝退出/记录恢复决策；不得把当前清空actors描述为保存战局。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>SIGTERM转owner事件 / Host drain / transport half-close</td>
		<td>已实现且有证据</td>
		<td>main、Host及MessageDrainTransport</td>
	</tr>
	<tr>
		<td>TSan独立preset</td>
		<td>已实现且有证据</td>
		<td>gcc15-tsan，默认过滤网络测试</td>
	</tr>
	<tr>
		<td>持久化战局/幂等恢复/route退役</td>
		<td>尚未实现</td>
		<td>无相应存储与分布式路由</td>
	</tr>
	<tr>
		<td>全测试0race、100次恢复量化门槛</td>
		<td>无法确认</td>
		<td>需要全范围独立运行报告</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
