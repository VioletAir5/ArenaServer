<table-of-contents />


计划日期：2026-11-24；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day51](Day51.md) · [Day53](Day53.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：实现 uniform grid AOI，增删移动、兴趣集合差分和广播预算。

交付判据：1 万实体移动下正确；比较全扫描；记录复杂度、P99、内存。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Uniform grid把连续坐标映射到格子，只从相邻候选中做精确距离过滤。它减少均匀分布候选，不保证最坏复杂度：全部实体挤在一格仍退化近全扫描。AOI是兴趣集合，不是房间成员关系，两者不能互相替代。

负坐标应数学floor除法，C++整数除法向0截断会把-1/cellSize映成0导致漏格。查询半径R要扫ceil(R/cellSize)格，而不是固定九宫格；格子变小虽降每格人数，却增加邻格数量与索引开销。

原计划底层阅读：空间分桶、邻域、热点格子、稳定迭代顺序。

原计划成熟源码阅读：[Nakama match_handler.go](https://github.com/heroiclabs/nakama/blob/master/server/match_handler.go)：比较 Room 内状态遍历与消息广播边界。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜信号量与锁存器**（C52）— 速览：counting_semaphore 表达许可计数，latch 是一次性倒计数同步点，二者用途不同；口述：①信号量为何不绑定所有者线程？②ArenaServer 如何限制并发数据库请求？；深挖：[cppreference counting_semaphore](https://en.cppreference.com/w/cpp/thread/counting_semaphore.html)
  - [ ] **事件IO｜io_uring 队列模型**（L52）— 速览：io_uring 通过共享提交与完成环减少系统调用并支持异步操作，仍须管理请求生命周期和背压；口述：①SQE 与 CQE 分别表示什么？②ArenaServer 如何保证请求上下文活到完成事件？；深挖：[Linux io_uring](https://www.kernel.org/doc/html/latest/io_uring/index.html)
  - [ ] ⭐ **网络｜EDNS(0)、DNS 报文大小与 TCP 回退**（N52）— 速览：EDNS(0) 扩展 DNS 能力并让客户端声明可接收的 UDP payload 大小；响应过大、路径分片或截断时需通过更小响应或 TCP 回退完成解析，盲目宣告超大缓冲会增加分片风险；口述：①DNS TC 位与 EDNS UDP payload size 分别起什么作用？②ArenaServer 服务域名加入大量记录后出现间歇解析失败，如何验证分片、防火墙和 TCP/53 回退？；深挖：[RFC 6891 — Extension Mechanisms for DNS](https://www.rfc-editor.org/rfc/rfc6891.html)
  - [ ] **体系结构/系统｜Trace Context 与跨进程因果链**（S52）— 速览：W3C Trace Context 用 traceparent/tracestate 传播追踪身份与采样信息；传播只建立关联，仍需正确创建 span、记录错误并防止不受信任输入污染系统；口述：①trace-id、parent-id 和 sampled flag 各表示什么？②ArenaServer 如何跨 Gateway→Lobby→Room→DB 传播上下文并避免把玩家自带 trace-id 当可信？；深挖：[W3C Trace Context Recommendation](https://www.w3.org/TR/trace-context/)
  - [ ] **算法与数据结构｜摊还分析**（A52）— 速览：聚合、记账和势能法约束操作序列总成本，不代表每次操作都快；口述：①动态数组push为何均摊O(1)？②如何解释偶发扩容尖峰？；深挖：[MIT Amortization](https://ocw.mit.edu/courses/6-046j-design-and-analysis-of-algorithms-spring-2015/resources/lecture-11-augmentation-and-dynamic-order-statistics/)
  - [ ] **数据库｜乐观并发控制**（D52）— 速览：版本列条件UPDATE在冲突少时避免持锁等待，影响行数为零即重读重试；口述：①ABA怎样避免？②玩家配置更新如何带版本号？；深挖：[MySQL UPDATE](https://dev.mysql.com/doc/refman/8.4/en/update.html)
  - [ ] **分布式系统进阶｜请求对冲**（X52）— 速览：延迟分位后发送备用请求可降尾延迟但增加负载，必须取消输家并限额；口述：①何时会恶化过载？②只读资料查询怎样对冲？；深挖：[The Tail at Scale](https://research.google/pubs/the-tail-at-scale/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 36）：C36 / L36 / N36 / S36 / A36 / D36 / X36；第2组（Day 20）：C20 / L20 / N20 / S20 / A20 / D20 / X20；第3组（Day 4）：C04 / L04 / N04 / S04 / A04 / D04 / X04。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：动态规划，4题）**：1. [72 Edit Distance](https://leetcode.cn/problems/edit-distance/)（Medium）　2. [115 Distinct Subsequences](https://leetcode.cn/problems/distinct-subsequences/)（Hard）　3. [300 Longest Increasing Subsequence](https://leetcode.cn/problems/longest-increasing-subsequence/)（Medium）　4. [322 Coin Change](https://leetcode.cn/problems/coin-change/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>定义只含值的空间模型</td>
		<td>AoiIndex</td>
		<td>EntityId→pos/cell、cell→实体集合</td>
		<td>增删/移动 → 索引</td>
		<td>先与Room membership分离；一个实体恰在一格</td>
	</tr>
	<tr>
		<td>正确坐标映射</td>
		<td>cellOf(x,y)</td>
		<td>有界signed cell key</td>
		<td>坐标 → floor坐标</td>
		<td>负数、边界、整数溢出单测；key不碰撞</td>
	</tr>
	<tr>
		<td>分两阶段更新</td>
		<td>applyMoves / rebuildTouchedCells</td>
		<td>pending moves、touched cells</td>
		<td>同tick事件 → 一致快照</td>
		<td>先收集再commit；不迭代中删同容器</td>
	</tr>
	<tr>
		<td>查询与差分</td>
		<td>queryInterest / diff</td>
		<td>候选set、sorted visible ids</td>
		<td>observer → enter/leave/update</td>
		<td>精确过滤并排除自己；稳定排序支持回放</td>
	</tr>
	<tr>
		<td>限制广播成本</td>
		<td>FanoutBudget</td>
		<td>每tick条数/字节/observer预算</td>
		<td>差分 → 有界outbox</td>
		<td>热点格退化有观测和降级，不无限遍历回调</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

从最小oracle开始：对每个observer全扫描，按相同半径规则求兴趣集合；grid结果与它完全一致后再谈性能。实体迁格要维护两个方向索引，先验证旧格存在、目标格可容纳/可分配，准备所有潜在失败后统一提交，防止删除旧格后分配失败使实体消失。当前RoomActor使用有界整数坐标适合做最初示例，但只有64成员默认上限，不是1万AOI实体模型。

tick内先应用所有增删移动，再基于同一位置快照求兴趣，最后对上次集合做enter/leave差分；若边遍历边调用用户回调，callback删observer可能UAF。将事件作为owning值放入有界outbox，遍历结束后发出；observer generation防删除后ID复用误投递。实体ID排序提供稳定输出，unordered容器遍历顺序不应进入checksum。

均匀网格实现简单且低常数；稀疏大地图/极不均匀密度可考虑层次网格或树，但移动与拆并成本更高。先量化候选数分布、热点格占用、P99与RSS，再调整cellSize，不因为算法平均O(1)就保证tick上限。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
cellOf(v, size):
  q = v / size; r = v % size
  return q - (r < 0 ? 1 : 0)
tick(mutations):
  prepared = validateAndPrepareAllIndexChanges(mutations)
  commitBothEntityAndCellIndexes(prepared)
  for observer in stableIdOrder:
    candidates = neighboringCells(ceil(radius/cellSize))
    visible = exactDistanceFilter(candidates)
    enqueueBoundedDiff(oldVisible, visible)
  deliverAfterTraversalWithGenerationCheck()
```

本日主调用链（未来组件是待实现设计）：

```plain text
Room输入commit → 同tick空间mutation批次 → 双索引更新 → 邻格候选 → 精确距离 → 稳定集合差分 → 有界fan-out
```

失败时序与恢复：实体恰在x=-1、cellSize=10，向0截断落0格，邻域查询会漏掉真正的负格邻居。oracle最小化为两个实体与一个边界穿越即可复现。另一个故障是广播回调删除observer，必须推迟派发并核对generation。

## E. 对照当前真实源码

- `services/room/include/room/RoomActor.h`：当前PlayerState有整数坐标，但无AOI索引
- `services/room/src/RoomActor.cpp`：位置更新与稳定快照排序可作为值输入
- `tests/room/RoomActorTest.cpp`：现有坐标clamp/负坐标checksum测试，不是AOI oracle
- `services/gateway/src/net/RoomHandler.cpp`：现有完整成员快照，尚无兴趣差分广播

实际源码节选，来自 services/room/src/RoomActor.cpp 第 302 行附近；以符号为长期定位入口：

```c++
            return InputStatus::Stale;
        if (player->sequence == UINT64_MAX ||
            input.sequence != player->sequence + 1)
            return InputStatus::Gap;
        player->x = moved(player->x, input.dx, config.positionLimit);
        player->y = moved(player->y, input.dy, config.positionLimit);
        player->sequence = input.sequence;
        player->lastDx = input.dx;
        player->lastDy = input.dy;
        return InputStatus::Applied;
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
		<td>小数据oracle</td>
		<td>随机增删移动、负坐标与边界</td>
		<td>grid与O(N²)100%一致</td>
	</tr>
	<tr>
		<td>万实体</td>
		<td>每tick10%移动</td>
		<td>P99≤20ms，RSS<500MB</td>
	</tr>
	<tr>
		<td>热点退化</td>
		<td>全挤一格并移动</td>
		<td>候选/预算有界，性能退化如实报告</td>
	</tr>
	<tr>
		<td>生命周期</td>
		<td>广播前删除/重建observer</td>
		<td>无UAF，旧generation不接消息</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 52。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	1 万实体、每 tick 10% 移动；AOI 结果与 O(N²) oracle 100% 一致；P99 tick≤20 ms；RSS<500 MB；广播 fanout 有上限；边界/跨格测试全过。
</callout>

- [ ] **验收工具**：Google Benchmark；property test；perf；heaptrack；ASan/UBSan；Prometheus aoi_candidates/fanout。
- [ ] **高风险问题**：实体重复/遗漏；跨格更新非原子；迭代中删除 UAF；热点格退化；负坐标取整错误；广播递归/死循环。
- [ ] **诊断 SOP**：小规模 oracle 对比→最小化失败场景→ASan 查容器失效→perf 查热点格→记录候选数分布→调整 cell size/批更新→大规模复验。
- [ ] **故障注入**：实体在边界来回穿越、同 tick 增删移动、所有实体挤一格、负坐标、观察者析构仍回调。
- [ ] **必须保存的证据**：保存 oracle 对比、边界 corpus、perf/heaptrack、P99/RSS、热点格退化结果。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 负坐标除法为什么需要floor？
2. 半径大于cellSize时为何九宫格会漏实体？
3. 如何保证实体从旧格迁到新格不会半提交？
4. 稳定顺序和callback延后分别保护什么？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：实现纯AoiIndex，仅insert/remove/move/query，并用全扫描oracle验证一百个实体和负坐标。扩展练习：增加observer兴趣差分与owning outbox，约束广播条数/字节，测试同tick增删移动、全挤一格与observer销毁；万实体门槛必须实测后记录。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>整数坐标与稳定快照</td>
		<td>已实现且有证据</td>
		<td>RoomActor PlayerState与canonical snapshot</td>
	</tr>
	<tr>
		<td>uniform grid / 兴趣差分 / 广播预算</td>
		<td>尚未实现</td>
		<td>当前未定义AOI实体与索引</td>
	</tr>
	<tr>
		<td>万实体oracle/P99/RSS门槛</td>
		<td>无法确认</td>
		<td>无AOI实现和对应benchmark</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
