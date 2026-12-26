<table-of-contents />


计划日期：2026-11-15；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day42](Day42.md) · [Day44](Day44.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：注入 PG timeout、Redis down、Room crash、网络延迟；对 3 个 SLO 验证。

交付判据：每个故障有发现、缓解、恢复时间；没有资产破坏；完成 postmortem。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

故障演练先定义用户影响、成功标准与停止条件，再执行注入。MTTD从故障实际生效到可操作信号出现，MTTR从生效到用户服务恢复；进程重启完成不是恢复终点。

Error budget 衡量一段窗口内不满足SLO的请求或时间，不能把注入流量全部从分母去掉。数据不变量是独立安全判据：可用性暂时下降可被预算容忍，资产被重复修改不可因为P99好看而通过。

原计划底层阅读：[Google SRE: SLO](https://sre.google/sre-book/service-level-objectives/)：error budget 与演练成功标准。

原计划成熟源码阅读：[Toxiproxy proxy.go](https://github.com/Shopify/toxiproxy/blob/main/proxy.go)：理解双向 proxy 生命周期；打 v0.6 tag。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] ⭐ **并发｜compare_exchange 弱与强**（C43）— 速览：weak CAS 可伪失败并适合循环，strong 更适合不循环但两者都要正确处理 expected 更新；口述：①CAS 失败内存序为何不能是 release？②ArenaServer freelist 的 CAS 循环怎样写？；深挖：[cppreference atomic compare_exchange](https://en.cppreference.com/w/cpp/atomic/atomic/compare_exchange.html)
  - [ ] **网络｜TCP_NODELAY与Nagle**（L43）— 速览：TCP_NODELAY 禁用 Nagle 小包合并，可降低交互延迟但可能增加包量；口述：①Nagle 与延迟确认如何产生延迟？②ArenaServer 哪类消息适合开启 NODELAY？；深挖：[tcp(7) socket options](https://man7.org/linux/man-pages/man7/tcp.7.html)
  - [ ] **网络｜QUIC 与 HTTP/3**（N43）— 速览：QUIC 基于 UDP 在用户态提供可靠流、拥塞控制和 TLS 1.3，单流丢包不会阻塞其他流；连接 ID 支持网络路径变化后的连接迁移；口述：①QUIC 为什么仍是可靠传输却选择 UDP？②ArenaServer 移动客户端 Wi-Fi/蜂窝切换时 QUIC 连接迁移带来什么收益与安全校验？；深挖：[RFC 9000 — QUIC](https://www.rfc-editor.org/rfc/rfc9000.html)
  - [ ] **体系结构/系统｜DWARF、符号化与 Build ID**（S43）— 速览：DWARF 保存源码行、类型和展开信息，发布二进制可剥离符号但应单独保存并用 build ID 精确匹配；错误版本符号会生成可信却错误的栈；口述：①strip 后为什么仍应保留独立 debug 文件？②ArenaServer 如何让线上 core、容器镜像与 CI 产物精确对应？；深挖：[GDB Separate Debug Files](https://sourceware.org/gdb/current/onlinedocs/gdb.html/Separate-Debug-Files.html)
  - [ ] **算法与数据结构｜最小生成树**（A43）— 速览：Kruskal按边贪心配合并查集，Prim按割扩展；割性质保证安全边；口述：①MST与最短路区别？②部署专线成本规划怎样建模？；深挖：[NIST Minimum Spanning Tree](https://xlinux.nist.gov/dads/HTML/minimumSpanningTree.html)
  - [ ] **数据库｜复制过滤**（D43）— 速览：复制过滤可选择事件但规则受binlog格式和默认数据库语义影响，误配会造成静默数据分叉；口述：①ROW模式怎样匹配库表？②如何验证过滤后副本完整性？；深挖：[MySQL Replication Filters](https://dev.mysql.com/doc/refman/8.4/en/replication-rules.html)
  - [ ] **分布式系统进阶｜Admission Control**（X43）— 速览：准入控制在占用昂贵资源前按当前容量拒绝工作，比进入深队列后超时更便宜；口述：①用并发还是CPU作信号？②开房请求怎样早拒绝？；深挖：[Google SRE Overload](https://sre.google/sre-book/handling-overload/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 27）：C27 / L27 / N27 / S27 / A27 / D27 / X27；第2组（Day 11）：C11 / L11 / N11 / S11 / A11 / D11 / X11。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：数组与哈希，4题）**：1. [41 First Missing Positive](https://leetcode.cn/problems/first-missing-positive/)（Hard）　2. [128 Longest Consecutive Sequence](https://leetcode.cn/problems/longest-consecutive-sequence/)（Medium）　3. [238 Product of Array Except Self](https://leetcode.cn/problems/product-of-array-except-self/)（Medium）　4. [974 Subarray Sums Divisible by K](https://leetcode.cn/problems/subarray-sums-divisible-by-k/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>建立前置检查</td>
		<td>DrillPreflight</td>
		<td>版本/依赖/备份/停止条件</td>
		<td>环境 → 可演练或阻断</td>
		<td>PG/Redis/settlement未实现时不伪造资产结果</td>
	</tr>
	<tr>
		<td>单故障基线</td>
		<td>FaultScenario</td>
		<td>目标、方向、持续、恢复动作</td>
		<td>一类故障 → 时间线</td>
		<td>先验证注入器确实生效，再看服务信号</td>
	</tr>
	<tr>
		<td>隔离与缓解</td>
		<td>MitigationPlan</td>
		<td>限流/熔断/有界重试配置</td>
		<td>影响面 → 最小动作</td>
		<td>不直接重启全部服务；记录每次动作与依据</td>
	</tr>
	<tr>
		<td>检查数据安全</td>
		<td>InvariantChecker</td>
		<td>稳定事件ID、账本前后快照</td>
		<td>故障前后 → 差异</td>
		<td>按业务守恒式比对，不只查进程退出码</td>
	</tr>
	<tr>
		<td>复盘与清理</td>
		<td>PostmortemRecord</td>
		<td>发现/缓解/恢复时间、行动项</td>
		<td>现场 → 可复跑报告</td>
		<td>确认网络规则代理故障清除；失败仍保存</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

四类故障有不同故障域：数据库timeout会占满连接池和等待队列；Redis down影响缓存/在线状态时要给明确降级语义；Room crash会丢进程内状态；网络延迟/丢包放大deadline与重试。一次注入多个故障前，应先独立验证每种观察信号，否则难区分哪个环节触发了级联。

本日教程依赖前面真正实现的持久存储、SLO、tracing和恢复链。当前工程有Gateway chaos和本地Room replay，但没有PG/Redis资产链，不能把协议echo的0丢包报告当作资产守恒证据。准备阶段应把“不适用/未建依赖”写在矩阵上，而不是给出假的SQL命令。

注入网络时明确interface/namespace、出入方向、分布、seed、清理动作和影响范围，优先使用隔离代理/容器网络。开始故障、收到告警、执行缓解、SLO恢复、数据核对各记独立时间；指标显示恢复后还需看backlog和幂等任务是否持续重放。替代方案是桌面推演，适合依赖未完成时建立runbook，但不能替代真实MTTD/MTTR达标证据。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
preflight()
for fault in [dbTimeout, redisDown, roomCrash, networkImpairment]:
  baseline = snapshotSloAndInvariants()
  handle = injectIntoIsolatedEnvironment(fault)
  recordActualActivation()
  awaitDetectionWithDeadline()
  mitigateSmallestConfirmedCause()
  handle.cleanup()
  verifyRecoveryAndAssetDifferenceZero()
  savePostmortemEvenOnFailure()
```

本日主调用链（未来组件是待实现设计）：

```plain text
preflight → 注入验证 → SLO/RED检测 → trace边界 → 资源/队列 → 数据不变量 → 缓解 → 清理 → 恢复核验 → 复盘
```

失败时序与恢复：数据库提交成功后响应超时，上游多层重试触发重复奖励。应先保存trace和同一事件ID，停止无界重试，核对幂等记录；“重启全部进程”会丢现场但不撤销已提交资产。修复后必须在相同提交/回包断点回归。

## E. 对照当前真实源码

- `tests/gateway/net/ChaosRun.py`：已有Gateway协议/连接chaos，范围不含PG/Redis资产
- `docs/reports/v0.2-chaos-20261011.md`：已有报告仅可按原环境和场景引用
- `services/room/src/RoomActor.cpp`：内存replay核心，不是进程crash恢复服务
- `services/storage/README.md`：当前无Storage适配器

实际源码节选，来自 services/gateway/src/net/RoomService.cpp 第 495 行附近；以符号为长期定位入口：

```c++
    void stop() noexcept
    {
        if (std::this_thread::get_id() != owner)
            std::terminate();
        std::vector<Command> abandoned;
        {
            std::lock_guard lock(mutex);
            accepting = false;
            running = false;
            started = true;
            abandoned.swap(pending);
            pendingRooms.clear();
        }
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'RoomActorTest|RoomTransport|ConnectionLifecycle' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>PG timeout</td>
		<td>先实现DB链后延迟响应</td>
		<td>有限inflight，无重试放大，资产差异0</td>
	</tr>
	<tr>
		<td>Redis down</td>
		<td>隔离代理断开依赖</td>
		<td>核心路径按约定降级，恢复不污染状态</td>
	</tr>
	<tr>
		<td>Room crash</td>
		<td>隔离目标进程强退</td>
		<td>重建owner有fencing，旧消息拒绝</td>
	</tr>
	<tr>
		<td>网络故障</td>
		<td>+300ms/5%丢包并记录方向</td>
		<td>3个SLO信号触发，MTTD≤60s、MTTR≤10min</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 43。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	PG timeout、Redis down、Room crash、网络+300 ms/5% 丢包四类故障全部演练；MTTD≤60 秒、MTTR≤10 分钟；3 个 SLO 信号均触发；资产差异=0；每次都有 postmortem。
</callout>

- [ ] **验收工具**：toxiproxy；tc netem；kill -9；Prometheus/Grafana/Alertmanager；Jaeger；SQL invariant checker；journalctl。
- [ ] **高风险问题**：多故障串联定位错误；告警缺失/风暴；自动重试放大；恢复脚本非幂等；诊断者只看日志不看指标；故障注入未清理。
- [ ] **诊断 SOP**：固定流程：确认影响面→看 SLO/RED→trace 定位边界→查资源与队列→验证数据不变量→实施最小缓解→恢复→清理注入→复盘补探针。
- [ ] **故障注入**：按单故障→双故障顺序：PG timeout+Redis down、Room crash+网络抖动；禁止直接重启全部服务。
- [ ] **必须保存的证据**：保存每次时间线、MTTD/MTTR、告警/trace/指标证据、资产 SQL、根因树和行动项负责人/截止日。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么进程ready不能作为MTTR唯一终点？
2. 当前ChaosRun覆盖哪些故障域，哪些没有？
3. 数据库timeout为什么可能是结果未知而非执行失败？
4. 故障清理后还需验证哪些backlog和不变量？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：针对现有Gateway断连场景写一张“现象→指标→调用链→最小缓解→回归”诊断卡。扩展练习：为待实现资产结算设计提交后丢回包的演练脚本接口和invariant checker契约；先用fake ledger，不得伪称真实PG资产已验证。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>Gateway故障注入脚本与旧报告</td>
		<td>已实现且有证据</td>
		<td>ChaosRun.py和v0.2报告；场景范围有限</td>
	</tr>
	<tr>
		<td>PG/Redis/Room独立进程故障演练</td>
		<td>尚未实现</td>
		<td>下游依赖与独立Room服务尚未接通</td>
	</tr>
	<tr>
		<td>本日3SLO/MTTD/MTTR/资产核对</td>
		<td>无法确认</td>
		<td>缺相应全链路实验数据</td>
	</tr>
	<tr>
		<td>v0.6发布</td>
		<td>无法确认</td>
		<td>本篇不创建tag也不依据计划推断tag</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
