<table-of-contents />


计划日期：2026-11-11；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day38](Day38.md) · [Day40](Day40.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：为 login/match/settle 创建 span；传播 context；错误优先采样。

交付判据：一条 trace 覆盖 Gateway→Lobby→Room→Storage；能定位最长 span。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Trace 是因果链而不是按墙钟排序的日志。span 有 parent、开始/结束和状态；跨线程必须显式传 context，thread_local 的 current span 不会自动出现在另一个 executor。外部 trace context 不提供身份可信度，仍要独立认证。

head sampling 在入口决策时还不知道后面是否失败，因此“正常低采样、错误100%”不能只靠普通入口采样保证。可采用有限尾部缓冲的 tail sampling 或设计错误单独保留策略；collector 故障时 span 不能无限留在业务进程。

原计划底层阅读：[OpenTelemetry Trace spec](https://opentelemetry.io/docs/specs/otel/trace/)：parent、sampler、recording/no-op、context propagation。

原计划成熟源码阅读：[OpenTelemetry tracer.cc](https://github.com/open-telemetry/opentelemetry-cpp/blob/main/sdk/src/trace/tracer.cc)：追 StartSpan 的 parent 与 sampling 分支。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **内存｜未初始化内存算法**（C39）— 速览：uninitialized_copy、construct_at 与 destroy 系列在原始存储中显式管理构造和销毁，异常时须回滚已构造元素；口述：①未初始化算法与普通 copy 有何根本区别？②ArenaServer 固定槽数组怎样异常安全地批量构造任务？；深挖：[cppreference uninitialized_copy](https://en.cppreference.com/w/cpp/memory/uninitialized_copy.html)
  - [ ] **网络｜TCP监听队列**（L39）— 速览：listen backlog 与内核上限共同影响已完成连接队列，半连接队列另受 SYN 参数控制；口述：①SYN backlog 与 accept queue 有何区别？②ArenaServer 突发登录时怎样定位排队丢弃？；深挖：[listen(2)](https://man7.org/linux/man-pages/man2/listen.2.html)
  - [ ] **网络｜双向 TLS 与服务身份**（N39）— 速览：mTLS 让客户端和服务器都验证对方证书，适合服务间身份认证；证书身份仍需映射到授权策略，并处理签发、轮换和吊销；口述：①mTLS 提供认证后为什么仍需授权？②ArenaServer Gateway 与内部服务如何实现短期证书轮换而不中断长连接？；深挖：[RFC 8446 — CertificateRequest](https://www.rfc-editor.org/rfc/rfc8446.html#section-4.4.2)
  - [ ] ⭐ **体系结构/系统｜尾延迟与请求扇出**（S39）— 速览：一次请求并行依赖多个下游时，总延迟取决于最慢分支，单节点小概率慢请求会被扇出放大；减少扇出、设 deadline、hedging 和隔离热点需权衡额外负载；口述：①为什么 99% 单节点成功率在 100 路 fan-out 下表现很差？②ArenaServer 全服排行榜聚合如何控制分片扇出和慢分片？；深挖：[Google Research — The Tail at Scale](https://research.google/pubs/the-tail-at-scale/)
  - [ ] **算法与数据结构｜双向BFS**（A39）— 速览：从起终点同时扩展可把分支因子指数中的深度近似减半，交汇与终止条件必须正确；口述：①为何总扩展较小前沿？②跨区跳数路由如何加速查询？；深挖：[NIST Bidirectional Search](https://xlinux.nist.gov/dads/HTML/bidirectional.html)
  - [ ] **数据库｜排序与临时表**（D39）— 速览：无法利用索引顺序时需filesort，结果或中间集过大可能落盘；口述：①filesort一定是磁盘排序吗？②排行榜如何避免大范围排序？；深挖：[MySQL ORDER BY](https://dev.mysql.com/doc/refman/8.4/en/order-by-optimization.html)
  - [ ] **分布式系统进阶｜Dead Letter Queue**（X39）— 速览：不可处理消息需隔离并保留原因、原载荷与重放流程，DLQ不是静默丢弃终点；口述：①何时重试转DLQ？②坏战绩事件怎样安全修复重放？；深挖：[AWS SQS DLQ](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 23）：C23 / L23 / N23 / S23 / A23 / D23 / X23；第2组（Day 7）：C07 / L07 / N07 / S07 / A07 / D07 / X07。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：贪心与区间，4题）**：1. [45 Jump Game II](https://leetcode.cn/problems/jump-game-ii/)（Medium）　2. [56 Merge Intervals](https://leetcode.cn/problems/merge-intervals/)（Medium）　3. [134 Gas Station](https://leetcode.cn/problems/gas-station/)（Medium）　4. [452 Minimum Arrows](https://leetcode.cn/problems/minimum-number-of-arrows-to-burst-balloons/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>定义三条业务 trace</td>
		<td>TracePlan</td>
		<td>login/match/settle span 名称</td>
		<td>用户动作 → 有限 span 树</td>
		<td>settle 当前待实现；不伪造真实全链路</td>
	</tr>
	<tr>
		<td>抽取传播上下文</td>
		<td>TraceCarrierAdapter</td>
		<td>traceparent/tracestate 或 RPC metadata</td>
		<td>可信边界输入 → validated context</td>
		<td>长度与格式限制；不能拿玩家上下文做授权</td>
	</tr>
	<tr>
		<td>跨 owner 传递</td>
		<td>RequestTraceContext</td>
		<td>owning context、span guard</td>
		<td>callback/task → child span</td>
		<td>显式复制、结束一次；避免捕获 service shared_ptr 环</td>
	</tr>
	<tr>
		<td>实现非阻塞导出</td>
		<td>SpanExporterQueue</td>
		<td>有界 batch、drop 计数</td>
		<td>已结束 span → collector</td>
		<td>collector down 不阻塞业务，重试有预算</td>
	</tr>
	<tr>
		<td>选择采样与验证</td>
		<td>SamplingPolicy</td>
		<td>入口比例、尾部错误规则</td>
		<td>request outcome →保留策略</td>
		<td>错误100%需尾部可见性；测P99开销与长span</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

span 范围应覆盖排队还是只覆盖业务执行，必须在命名里明确。Gateway server span 可以含总等待，Room consumer span 表达 mailbox 出队后的处理；中间 queue wait 用事件或独立 span，不把两者混为“Room CPU 慢”。回调失联或 cancellation 也必须结束 span，并记录终态，而不是让 span 只在成功回包分支 End。

当前 RequestDispatcher 的异步 completion 与 Host poster 是上下文容易丢失的边界。捕获一个不可变 trace context 值，再在执行线程创建 scoped context；不可变Context和Attach/Detach作用域契约见[OpenTelemetry Context规范](https://opentelemetry.io/docs/specs/otel/context/)（本轮核对）。离开作用域恢复该线程前一个 context，避免串请求污染。span guard 的 owner 应是一次调用，不是长期 Session；用 weak 回调打破 service/span 环。

错误优先采样的实现必须说明失败发生在哪一层、采样决策何时作出。只说 sampler=1% 同时写“所有错误保留”在逻辑上不足。[OpenTelemetry Sampling](https://opentelemetry.io/docs/concepts/sampling/)明确说明head sampling无法独自保证保留包含后续错误的所有trace，tail sampling也需状态与资源（本轮核对）。tail sampling 会占内存，需总容量、窗口、超时与丢弃计数。替代方案是只保留固定比例 trace 加全量错误日志，成本更低，但不能宣称满足本日错误 trace 100% 的硬验收。

待实现追踪的跨执行器边界：

```mermaid
sequenceDiagram
    participant G as Gateway owner
    participant Q as Bounded mailbox
    participant R as Room owner
    participant E as Bounded exporter
    G->>Q: owning command + immutable context
    Q->>R: cutoff consume
    R->>R: scoped child span
    R-->>G: value completion via poster
    G->>E: root ended once
    E-->>E: collector down时有界drop
```

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
startRequest(validatedCarrier):
  root = startSpan(parent=carrier)
  taskContext = copyContext(root)
  enqueueBounded([taskContext]:
    child = scopedSpan(taskContext, "room.consume")
    try: process()
    finally: child.endOnce(status))
  finallyOnRequestTerminal:
    root.endOnce(status)
exporterFailure -> boundedDropCounter; neverBlockOwner
```

本日主调用链（未来组件是待实现设计）：

```plain text
Gateway server span → RPC client/server span（待实现）→ Room mailbox context → Storage span（待实现）→ 有界 exporter → collector
```

失败时序与恢复：Room 处理成功后上游断连，若 span 只在 send success 时结束就泄漏。终态归请求完成门控制，断连/timeout 也 End；迟到回调 EndOnce 无副作用。collector 停 10 分钟时丢弃策略只影响可见性，不能累积十分钟业务对象。

## E. 对照当前真实源码

- `services/gateway/src/net/RequestDispatcher.cpp`：本地异步请求完成、超时/取消边界，可作为插桩位置
- `services/gateway/src/net/ConnectionHost.cpp`：Mailbox::post 与 owner action 是上下文传递边界
- `services/gateway/src/net/RoomService.cpp`：tick cutoff 与 completion 分离，需分别度量等待和执行
- `services/storage/README.md`：尚无 Storage / settle 可追踪链路

实际源码节选，来自 services/gateway/src/net/ConnectionHost.cpp 第 70 行附近；以符号为长期定位入口：

```c++
                        if (!mailbox->active)
                            return;
                        target = mailbox->host;
                    }
                    if (auto self = target.lock())
                        self->runAction(std::move(action));
                }
            );
            return true;
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'RequestDispatcher|ConnectionContext|RoomServiceTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>上下文传播</td>
		<td>依次经过两个 fake executor</td>
		<td>父子关系完整，故意漏 context 的测试失败</td>
	</tr>
	<tr>
		<td>结束生命周期</td>
		<td>超时/断连/晚完成/重复 End</td>
		<td>每 span 恰一终态，无未结束积累</td>
	</tr>
	<tr>
		<td>collector down</td>
		<td>有界导出队列写满</td>
		<td>业务不阻塞，drop 可观测</td>
	</tr>
	<tr>
		<td>采样开销</td>
		<td>同一五次基线开/关追踪</td>
		<td>P99增加<5%，错误保留策略如实可证</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 39。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	login/match/settle trace 贯通率≥99%；context 丢失测试 100% 报错；P99 tracing 开销<5%；错误请求采样率 100%、正常流量按设定比例；最长 span 可定位。
</callout>

- [ ] **验收工具**：OpenTelemetry Collector；Jaeger；toxiproxy；k6；Prometheus；traceql；perf。
- [ ] **高风险问题**：线程切换丢 context；span 未结束泄漏；trace 采样放大；错误状态未记录；时钟偏差；callback 循环持有 span。
- [ ] **诊断 SOP**：从缺失 trace 的首个 hop 查 propagator→核对 async callback capture→统计 unfinished span→对比关闭/开启 tracing 基线→校正采样与属性基数→回归。
- [ ] **故障注入**：刻意不传 context、异步跨线程、collector down、span 重复 end、下游超时；确认业务不被阻塞。
- [ ] **必须保存的证据**：保存三条完整 trace、贯通率、开销对比、collector down 结果和最长 span 分析。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么 current span 的线程局部状态不能跨 executor？
2. 当前 Host poster 的哪个位置需要复制 trace context？
3. 入口1%采样为什么不能保证后续错误100%保留？
4. 最长 span 是否一定是最耗 CPU 的函数？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：不用真实 collector，写只记录 parent/child/end 的 fake tracer，把一个请求跨两个 fake executor 调度，验证取消和晚回包仍只结束一次。扩展练习：给有界 exporter 设计失败与重试状态机，明确尾部采样容量及漏样统计；先补完整服务链再做三条 trace 贯通验收。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>本地异步回调 / owner handoff</td>
		<td>已实现且有证据</td>
		<td>RequestDispatcher、Host Mailbox、RoomService completion</td>
	</tr>
	<tr>
		<td>OTel context / span / exporter</td>
		<td>尚未实现</td>
		<td>无对应集成及 collector 配置</td>
	</tr>
	<tr>
		<td>Gateway→Lobby→Room→Storage trace</td>
		<td>尚未实现</td>
		<td>Lobby/Storage 与服务间RPC不在当前主链</td>
	</tr>
	<tr>
		<td>贯通≥99% / 错误100% / 开销<5%</td>
		<td>无法确认</td>
		<td>无对应完整trace与A/B测量</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
