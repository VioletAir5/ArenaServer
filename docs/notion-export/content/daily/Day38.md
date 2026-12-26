<table-of-contents />


计划日期：2026-11-10；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day37](Day37.md) · [Day39](Day39.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：埋 RED/USE 指标、队列深度、tick lag；定义 3 个 SLI/SLO 和告警。

交付判据：没有 player_id/room_id label；直方图桶覆盖 SLO；故障能触发信号。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Counter 记录累计事件，Gauge 描述当前数量，Histogram 统计分布。进程重启会使 Counter reset，分析用 rate/increase 而非直接相减。队列深度 Gauge 不是总入队 Counter，tick lag 也不是 tick 执行时长，单位必须写清。

标签（label）决定时序数量。有限 backend、operation、result 可聚合；player_id/room_id/request_id 的乘法膨胀会让观测系统自身过载。单玩家定位通过日志/trace，不能用高基数指标替代。SLO 是用户可见成功和及时完成的比例，不能只采成功请求延迟。

原计划底层阅读：[Prometheus instrumentation](https://prometheus.io/docs/practices/instrumentation/) + [Prometheus histograms](https://prometheus.io/docs/practices/histograms/) + [Google SRE: SLO](https://sre.google/sre-book/service-level-objectives/)。

原计划成熟源码阅读：[prometheus-cpp family.h](https://github.com/jupp0r/prometheus-cpp/blob/master/core/include/prometheus/family.h)：理解 label set→metric instance 与注册并发边界。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **容器｜节点句柄与异构查找**（C38）— 速览：节点句柄允许无元素复制地转移关联容器节点，透明比较器可避免构造临时键；口述：①extract 后键为何可修改？②ArenaServer 路由表如何用 string_view 异构查找？；深挖：[cppreference node handle](https://en.cppreference.com/w/cpp/container/node_handle.html)
  - [ ] **文件系统｜rename 原子替换**（L38）— 速览：同一挂载点内 rename 可原子替换目标名称，但不自动保证崩溃后的持久性；口述：①跨文件系统 rename 为什么失败？②ArenaServer 配置热更新怎样用临时文件替换？；深挖：[rename(2)](https://man7.org/linux/man-pages/man2/rename.2.html)
  - [ ] ⭐ **网络｜SNI 与 ALPN 协商**（N38）— 速览：SNI 让客户端在握手时声明目标主机名以选择证书，ALPN 协商 TLS 上层协议；二者都在连接建立阶段影响入口路由和协议栈选择；口述：①SNI 与 HTTP Host 的层次有何不同？②ArenaServer 同一 443 端口承载 WebSocket 与 gRPC 时如何用 ALPN/代理路由？；深挖：[RFC 7301 — ALPN](https://www.rfc-editor.org/rfc/rfc7301.html)
  - [ ] **体系结构/系统｜线程池大小与阻塞系数**（S38）— 速览：CPU 密集任务的并发度通常接近可用核数，I/O 阻塞任务可增加线程隐藏等待；混合池会让慢阻塞任务占满 worker，隔离池和异步 I/O 更可控；口述：①为什么线程数不是越多吞吐越高？②ArenaServer 如何隔离 Room tick、数据库调用和日志压缩任务的执行资源？；深挖：[Java ForkJoinPool Documentation](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/ForkJoinPool.html)
  - [ ] **算法与数据结构｜欧拉路径与Hierholzer算法**（A38）— 速览：在满足度数和连通条件时，每条边恰走一次；Hierholzer用拼接环在线性时间构造；口述：①有向图存在欧拉路径的条件？②怎样生成覆盖每条测试转移的协议序列？；深挖：[NIST Euler Cycle](https://xlinux.nist.gov/dads/HTML/eulerCycle.html)
  - [ ] **数据库｜连接算法**（D38）— 速览：MySQL依据成本选择嵌套循环和哈希连接，索引、行数与内存决定表现；口述：①小表驱动为何常更好？②玩家与战绩连接怎样诊断？；深挖：[MySQL Hash Join](https://dev.mysql.com/doc/refman/8.4/en/hash-joins.html)
  - [ ] **分布式系统进阶｜分区内消息顺序**（X38）— 速览：消息系统通常只保证单分区顺序；键选择决定并行度，重试可能改变观察顺序；口述：①全局顺序代价是什么？②同一玩家事件怎样选partition key？；深挖：[Kafka Design](https://kafka.apache.org/documentation/#design)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 22）：C22 / L22 / N22 / S22 / A22 / D22 / X22；第2组（Day 6）：C06 / L06 / N06 / S06 / A06 / D06 / X06。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：动态规划，4题）**：1. [5 Longest Palindromic Substring](https://leetcode.cn/problems/longest-palindromic-substring/)（Medium）　2. [97 Interleaving String](https://leetcode.cn/problems/interleaving-string/)（Medium）　3. [139 Word Break](https://leetcode.cn/problems/word-break/)（Medium）　4. [312 Burst Balloons](https://leetcode.cn/problems/burst-balloons/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>确定三个 SLI</td>
		<td>SliSpecification</td>
		<td>分子/分母/窗口/排除项</td>
		<td>login、match、tick → 判定</td>
		<td>先写拒绝、timeout 是否计失败，不先画 dashboard</td>
	</tr>
	<tr>
		<td>定义有限指标集</td>
		<td>MetricRegistry</td>
		<td>counter/gauge/histogram schema</td>
		<td>事件 → 度量</td>
		<td>秒、字节、条数分开；所有 label 值有限集合</td>
	</tr>
	<tr>
		<td>挂接真实提交点</td>
		<td>RoomService metrics adapter</td>
		<td>owner 快照、累计计数</td>
		<td>actor commit → tick count</td>
		<td>计数在提交后；队列读取需同步，不能 scrape 线程直读 actor</td>
	</tr>
	<tr>
		<td>导出与聚合</td>
		<td>MetricsExporter</td>
		<td>不可变 scrape snapshot</td>
		<td>HTTP scrape → 文本</td>
		<td>有界序列化，exporter 故障不阻塞业务 owner</td>
	</tr>
	<tr>
		<td>规则与故障验证</td>
		<td>AlertRuleSuite</td>
		<td>histogram 桶、recording rules</td>
		<td>人为故障 → 告警</td>
		<td>SLO 阈值落桶边界；窗口抖动和 counter reset 单测</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

先定义 SLI 事件边界。例如“输入及时处理”从客户端预定发出到收到 tick ACK 是 E2E；仅测 RoomActor::step 排除了排队和网络，只能叫内部执行时长。三个 SLO 可分别针对 login 成功率、match 等待时长、Room tick lag，数值由需求与负载模型定义，不能先凭目标反推实验通过。

若延迟目标为 100 ms，histogram 必须有 0.1 秒边界。以合并后的 bucket 计算比例/分位数，不能平均不同实例 P99。桶聚合与分位数误差的依据见[Prometheus Histograms and summaries](https://prometheus.io/docs/practices/histograms/)（本轮核对）；本教程使用经典固定桶方案，具体库接入仍待实现。度量所有 accepted、rejected、timeout，否则过载时只返回最快成功响应会“变好”。actor 单写者在 commit 后增计数，外部 scrape 拿复制快照；若改为每线程局部 counters，merge 时说明快照非原子一致的误差。

当前 RoomMetrics 与 MatchMetrics 是本地结构和 stderr 输出，不是 Prometheus exporter。不要让 exporter 任意线程调用 RoomService::metrics，它明确 requireOwner。可定时在 owner 抽取不可变 snapshot 再供 HTTP 线程读取。替代方案是直接在热路径用共享指标库，集成简单，但需测锁/原子开销，先不为观测引入新瓶颈。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
ownerAfterTick():
  counts.ticks += 1
  snapshot = copyFiniteMetricsAndQueueDepth()
  publishedSnapshot.storeImmutable(snapshot)
scrapeThread():
  encodeOnlyPublishedSnapshot()
ruleTest():
  injectErrors(5_percent)
  assertAlertWithin(60_seconds)
```

本日主调用链（未来组件是待实现设计）：

```plain text
业务提交/拒绝 → 有限指标事件 → owner 聚合快照 → exporter → recording rule → SLI/SLO → 告警
```

失败时序与恢复：采集线程为了读取实时 actors 直接调用 RoomService::metrics，会触发 owner 校验；绕过校验会产生 race。改为 owner 发布快照，exporter 停摆只使观测陈旧，不能持有 actor 锁或无限堆积 scrape 请求。

## E. 对照当前真实源码

- `services/gateway/include/net/RoomService.h`：RoomMetrics 的 ticks/applied/rejected/skippedWallSlots
- `services/gateway/src/net/RoomService.cpp`：metrics 要求 owner；stepRoom 在提交后记录计数
- `services/gateway/app/main.cpp`：目前 printRooms / printMatch 是进程结束时文本输出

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
		<td>类型和单位</td>
		<td>每次提交/拒绝/排队推进</td>
		<td>Counter 单调、Gauge 回落、lag 以秒输出</td>
	</tr>
	<tr>
		<td>基数</td>
		<td>构造百万不同 RoomId</td>
		<td>时序不随玩家/房间数量增长</td>
	</tr>
	<tr>
		<td>规则</td>
		<td>counter reset、5% error、200ms 延迟</td>
		<td>60秒内告警，恢复不抖</td>
	</tr>
	<tr>
		<td>开销/隔离</td>
		<td>exporter 暂停并对比开关基线</td>
		<td>业务继续，scrape 队列有界</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 38。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	RED/USE 与 queue/tick 指标均有单元测试；禁止 player_id/room_id label；每个 histogram SLO 阈值落在桶边界；注入故障 60 秒内告警；无故障 1 小时 0 误报。
</callout>

- [ ] **验收工具**：promtool check/test rules；Prometheus；Grafana；curl /metrics；cardinality query；k6/toxiproxy。
- [ ] **高风险问题**：标签基数爆炸；counter reset 误算；直方图桶错误；告警抖动；指标锁竞争拖慢主线；采集死循环。
- [ ] **诊断 SOP**：先查 scrape/cardinality→确认指标类型与单位→用 recording rule 重算 SLI→故障注入验证告警→perf 看埋点开销→去除高基数并加 for 窗口。
- [ ] **故障注入**：动态生成 100 万 room_id label；重启 counter；制造 5% error/200 ms 延迟；让 exporter 暂停。
- [ ] **必须保存的证据**：保存 promtool 结果、cardinality 前后、告警触发/恢复时间、仪表盘截图和埋点开销。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. RoomService::metrics 为什么不能被 HTTP 线程直接调用？
2. P99 为什么不能跨实例求平均？
3. 100ms SLO 在 histogram 中应该是什么桶值与单位？
4. 过载拒绝是否应计入 SLO 分母，如何写清？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：用固定延迟数组计算 bucket 与 SLI 比例，再制造 counter reset，验证规则不负增长。扩展练习：只发布 Room owner 的不可变度量快照，限定 label 枚举并写基数测试；Prometheus exporter 与告警配置必须新建后才可运行，最终附 promtool 与故障触发原始报告。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>Room / Match 本地计数与直方数组</td>
		<td>已实现且有证据</td>
		<td>RoomMetrics 与 MatchmakingService::metrics</td>
	</tr>
	<tr>
		<td>Prometheus exporter / RED USE / SLO 告警</td>
		<td>尚未实现</td>
		<td>当前没有指标端点及规则配置</td>
	</tr>
	<tr>
		<td>禁止高基数、桶边界与告警门槛</td>
		<td>无法确认</td>
		<td>无相应自动化和 1 小时误报演练</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
