<table-of-contents />


计划日期：2026-11-18；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day45](Day45.md) · [Day47](Day47.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：固定硬件/编译/配置/数据；预热；重复 5 次；记录吞吐/P50/P95/P99/RSS/CPU。

交付判据：原始数据与命令入库；方差可解释；不隐藏错误率和超时。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

可复现基线必须固定代码commit、工作树差异、编译器/flags、依赖、配置、输入数据和硬件资源。Debug/ASan吞吐不能与Release直接比较；二进制有符号也不代表没有优化，要记录实际编译选项。

重复实验检验噪声，CV=标准差/均值只适合说明选定统计量的相对离散程度，不等于置信区间。超时和拒绝不可删去；若只对成功请求统计延迟，同时必须给出总请求结果分布，避免容量崩溃被成功样本掩盖。

原计划底层阅读：[Google Benchmark Guide](https://google.github.io/benchmark/user_guide.html)：warmup、repetition、aggregate 与噪声。

原计划成熟源码阅读：[Google Benchmark benchmark_runner.cc](https://github.com/google/benchmark/blob/main/src/benchmark_runner.cc)：追 iteration 校准和 aggregate。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜barrier 阶段同步**（C46）— 速览：barrier 是可重复使用的阶段同步点，完成函数在下一阶段开始前执行并可动态减少参与者；口述：①barrier 与 latch 的生命周期差异是什么？②ArenaServer 多分片 tick 如何汇合后再推进下一帧？；深挖：[cppreference barrier](https://en.cppreference.com/w/cpp/thread/barrier.html)
  - [ ] **网络｜scatter-gather IO**（L46）— 速览：readv/writev 一次系统调用处理多个缓冲区，调用对整体写入具有规定的原子性语义但仍可能短传输；口述：①如何推进部分 writev 的 iovec？②ArenaServer 怎样拼接包头与包体而不复制？；深挖：[readv(2)](https://man7.org/linux/man-pages/man2/readv.2.html)
  - [ ] **网络｜WebSocket 压缩扩展与压缩炸弹**（N46）— 速览：permessage-deflate 通过扩展协商对消息压缩，context takeover 可提高压缩率却增加跨消息状态、内存与侧信道风险；解压后大小必须单独设上限，不能只限制线上帧长度；口述：①`client_no_context_takeover` 改变什么，为什么压缩后小包仍可能解压成巨量数据？②ArenaServer Gateway 如何按消息类型启用压缩并限制解压 CPU、内存与最终消息大小？；深挖：[RFC 7692 — Compression Extensions for WebSocket](https://www.rfc-editor.org/rfc/rfc7692.html)
  - [ ] ⭐ **体系结构/系统｜ThreadSanitizer 与数据竞争**（S46）— 速览：TSan 动态检测未由 happens-before 同步的冲突内存访问，开销较高且覆盖取决于测试执行路径；发现的数据竞争即使“目前没出错”也属于 C++ 未定义行为；口述：①数据竞争与逻辑竞态有何区别？②ArenaServer 如何构造可重复的 Session close/send 竞态测试供 TSan 覆盖？；深挖：[Clang ThreadSanitizer](https://clang.llvm.org/docs/ThreadSanitizer.html)
  - [ ] **算法与数据结构｜二分图匹配**（A46）— 速览：增广路每次增加一个匹配，Hopcroft-Karp分层批量增广；口述：①何时图不是二分图？②组队角色与玩家偏好如何求最大匹配？；深挖：[NIST Bipartite Matching](https://xlinux.nist.gov/dads/HTML/bipartiteMatching.html)
  - [ ] **数据库｜备份与时间点恢复**（D46）— 速览：全量备份加后续binlog可恢复到目标时刻，恢复演练才证明备份可用；口述：①RPO/RTO如何影响策略？②误发奖励后怎样止损恢复？；深挖：[MySQL PITR](https://dev.mysql.com/doc/refman/8.4/en/point-in-time-recovery.html)
  - [ ] **分布式系统进阶｜自适应并发限制**（X46）— 速览：以延迟或排队变化反馈调整并发，比固定阈值更能适应容量变化；口述：①反馈滞后有何风险？②RPC入口怎样测量控制？；深挖：[Netflix Concurrency Limits](https://github.com/Netflix/concurrency-limits)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 30）：C30 / L30 / N30 / S30 / A30 / D30 / X30；第2组（Day 14）：C14 / L14 / N14 / S14 / A14 / D14 / X14。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：二叉树与 BST，4题）**：1. [105 Build Tree from Traversals](https://leetcode.cn/problems/construct-binary-tree-from-preorder-and-inorder-traversal/)（Medium）　2. [199 Right Side View](https://leetcode.cn/problems/binary-tree-right-side-view/)（Medium）　3. [236 Lowest Common Ancestor](https://leetcode.cn/problems/lowest-common-ancestor-of-a-binary-tree/)（Medium）　4. [437 Path Sum III](https://leetcode.cn/problems/path-sum-iii/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>冻结manifest</td>
		<td>BenchmarkManifest</td>
		<td>SHA/diff/compiler/flags/config/datahash</td>
		<td>环境 → 唯一run标识</td>
		<td>记录未提交改动；不把可变main或latest当固定版本</td>
	</tr>
	<tr>
		<td>校验idle与预热</td>
		<td>WarmupController</td>
		<td>5分钟预热、稳定判据</td>
		<td>环境 → steady窗口</td>
		<td>预热数据单存；JIT虽无仍有page/cache/连接初始化</td>
	</tr>
	<tr>
		<td>重复五轮</td>
		<td>ExperimentRunner</td>
		<td>独立run seed、顺序、cooldown</td>
		<td>同参数 → 5份原始样本</td>
		<td>不只选最好一次；干扰剔除需书面原因</td>
	</tr>
	<tr>
		<td>统计全结果</td>
		<td>BaselineAggregator</td>
		<td>HDR/CSV、错误/timeout</td>
		<td>原始样本 → QPS/P50/P95/P99/CV</td>
		<td>禁止平均各实例P99；按统一直方合并</td>
	</tr>
	<tr>
		<td>验证可复跑</td>
		<td>ReproductionRecipe</td>
		<td>完整命令与依赖检查</td>
		<td>新环境 → 同范围结果</td>
		<td>解释CPU governor/WSL资源/后台进程差异</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

ArenaServer默认gcc15是Debug且启用UBSan；直接把该preset的结果写“Release基线”是事实错误。当前没有命名Release preset，应先新增独立构建目录并明确关闭/保留何种instrumentation，再比较；本次文档不修改构建代码。已有Performance tests只是局部内核微基准，不能替代login/match/Room全链路。

每轮保存预定/实际到达、总请求/完成/错误/timeout、吞吐、端到端直方图、RSS、CPU和队列走势。若过载导致大量timeout，成功P99改善并不表示优化，必须看整个结果账目。五轮按中位数/均值和离散程度报告，CV>5%就先解释背景噪声，不因有一轮好看去掉其余轮。

设计对照时交错AB运行降低温度、后台负载等漂移影响，并固定不同版本的配置含义。硬件事件如cycles与context-switch帮助排除噪声，但本次没有使用perf；原计划工具后续使用时按AGENTS给每个实际工具写可复用Obsidian tool note。替代方案是单次最长跑，能看到慢泄漏却不能估计轮次间噪声，需与重复实验互补。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
manifest = freezeSourceBuildConfigDataAndHost()
assert generatorNotBottleneck()
warmUp(5_minutes)
for run in range(5):
  raw = runFixedRateScenario(manifest)
  saveUnfiltered(raw, allOutcomes, resources)
report = aggregateWithoutDroppingTimeouts()
if report.CV > 0.05: requireWrittenNoiseExplanation()
verifyRecipeOnFreshBuildDirectory()
```

本日主调用链（未来组件是待实现设计）：

```plain text
固定manifest → 空载资源 → 预热5分钟 → 同参数5轮 → 对账错误/timeout → 合并直方图 → CV/环境解释 → 复跑
```

失败时序与恢复：第3轮同时有后台构建导致P99翻倍。不能静默删除；保存现场与干扰证据，标为受污染，按预先定义规则补跑并同时报告原五轮。若所有轮次都抖动，先修实验控制，不用更多小数位伪装精确。

## E. 对照当前真实源码

- `CMakePresets.json`：gcc15 Debug/UBSan，ASan和TSan独立；无Release命名preset
- `tests/gateway/net/EpollPollerPerformanceTest.cpp`：已有局部Performance测试
- `tests/shared/concurrent/BlockingQueuePerformanceTest.cpp`：队列局部性能测试
- `docs/reports/v0.2-chaos-20261011-metrics.csv`：历史原始数据有明确范围，不能扩成新完整基线

实际源码节选，来自 services/gateway/src/net/RoomService.cpp 第 389 行附近；以符号为长期定位入口：

```c++
    void step()
    {
        std::vector<Command> batch;
        {
            std::lock_guard lock(mutex);
            pending.swap(batch);
            pendingRooms.clear();
        }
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
		<td>环境固定</td>
		<td>记录SHA/dirty diff/依赖/flags/config</td>
		<td>manifest可唯一重建本轮</td>
	</tr>
	<tr>
		<td>重复/预热</td>
		<td>预热5分、五轮固定负载</td>
		<td>原始数据齐，CV≤5%或书面解释</td>
	</tr>
	<tr>
		<td>错误透明</td>
		<td>注入1%timeout</td>
		<td>总数闭合，失败不从报告消失</td>
	</tr>
	<tr>
		<td>干扰</td>
		<td>中途CPU/IO背景负载</td>
		<td>识别资源信号，保留被污染原数据</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 46。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	固定 commit/compiler/flags/config/data；预热 5 分钟；重复 5 次；吞吐/延迟 CV≤5%（否则解释）；错误率/超时完整展示；原始数据可一键复跑。
</callout>

- [ ] **验收工具**：hyperfine；k6/wrk2；HdrHistogram；perf stat；pidstat/sar；Docker stats；Git SHA/CMakePresets。
- [ ] **高风险问题**：频率缩放/后台任务污染；预热不足；负载机瓶颈；coordinated omission；只报最好一次；Release 带调试差异。
- [ ] **诊断 SOP**：锁定环境元数据→空载基线→预热→5 次运行→检查负载机→算 CV→若抖动看 perf stat/context switch/IO→剔除只能有书面理由。
- [ ] **故障注入**：运行中启动 CPU/IO 干扰；关闭预热；切换 governor；制造 1% 超时，确认报告不会吞掉。
- [ ] **必须保存的证据**：保存 manifest、5 份原始 HDR/CSV、统计脚本输出、perf stat、环境快照和复跑命令。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么现有gcc15 preset不能称Release基线？
2. 平均五轮P99是否等于所有样本P99？
3. 哪些数据需要和吞吐一起报才能发现“只剩快成功”？
4. CV>5%时为何应先查环境而不是挑最好一轮？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：为一次已有单元或局部性能命令写完整manifest，列明不能推导的E2E结论。扩展练习：写五轮结果聚合器，输入含timeout/拒绝/缺样本，校验计数守恒并生成分位数与CV；先用合成数据证明统计不会隐藏失败，再接未来bot。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>Debug/ASan/TSan构建与局部性能测试</td>
		<td>已实现且有证据</td>
		<td>CMakePresets和Performance测试源</td>
	</tr>
	<tr>
		<td>独立Release preset / 全业务五轮基线</td>
		<td>尚未实现</td>
		<td>当前构建无Release命名preset，bot尚缺</td>
	</tr>
	<tr>
		<td>CV≤5% / 可复跑完整性能报告</td>
		<td>无法确认</td>
		<td>历史chaos数据不是本日新实验</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
