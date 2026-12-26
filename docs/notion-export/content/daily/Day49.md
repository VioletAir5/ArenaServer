<table-of-contents />


计划日期：2026-11-21；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day48](Day48.md) · [Day50](Day50.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：定位一处真实 contention；依次试缩短临界区、分片、批处理、换锁。

交付判据：perf lock/TSan 正确；展示 before/after；无收益则回滚实验。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Contention是多个线程竞争同一资源产生等待，不等于“代码里有mutex”。读多写少不自动适合shared_mutex：写者饥饿、公平性和cache line迁移可能使吞吐更差。Spinlock只在极短且不会被抢占/阻塞的临界区才可能合适，IO或分配置于其中会烧满CPU。

分片减少冲突却增加跨分片事务复杂度。OnlineRegistry同时维护player与room索引，单纯按player hash拆锁会让joinRoom需要跨shard更新；若没有锁序或owner协议，可能破坏“玩家只在一个房间”不变量。

原计划底层阅读：内存序、cache line、false sharing；复习 [C++ Core Guidelines: Concurrency](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#S-concurrency)。

原计划成熟源码阅读：[Folly SharedMutex.h](https://github.com/facebook/folly/blob/main/folly/SharedMutex.h)：只作设计对照，不盲目替换标准锁。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜锁层级与运行期校验**（C49）— 速览：为锁定义全局层级并在获取时校验可系统性避免反向加锁，设计重点是跨模块保持偏序；口述：①锁层级如何打破死锁的环路等待条件？②ArenaServer 玩家、房间、排行榜三类锁如何规定顺序？；深挖：[C++ Core Guidelines CP.21](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#cp21-use-stdlock-or-stdscoped_lock-to-acquire-multiple-mutexes)
  - [ ] **事件IO｜管道容量与背压**（L49）— 速览：pipe 是有界字节流，写满后阻塞或返回 EAGAIN，PIPE_BUF 只规定一定范围内写入的原子性；口述：①大于 PIPE_BUF 的多写者输出会怎样？②ArenaServer 日志管道如何避免消费者变慢拖死业务线程？；深挖：[pipe(7)](https://man7.org/linux/man-pages/man7/pipe.7.html)
  - [ ] **网络｜IP Multicast 与组成员**（N49）— 速览：组播让网络复制发往组地址的数据，接收端通过 IGMP/MLD 管理成员关系；跨网络部署、可靠性与拥塞控制复杂，互联网游戏后端通常不会用它替代应用层 fan-out；口述：①组播与广播、单播有何区别？②ArenaServer 同机房观战分发何时可能考虑组播，为什么仍需丢包与权限方案？；深挖：[RFC 1112 — Host Extensions for IP Multicasting](https://www.rfc-editor.org/rfc/rfc1112.html)
  - [ ] **体系结构/系统｜确定性测试与可控时间**（S49）— 速览：并发和定时逻辑若直接依赖真实线程、网络与 wall clock 会产生慢且易抖测试；注入时钟、执行器和伪传输可让状态转换按测试控制推进；口述：①sleep-based test 为什么容易假阳性/假阴性？②ArenaServer 心跳超时和重连退避怎样用 fake clock 在毫秒内验证数分钟逻辑？；深挖：[GoogleTest Advanced Guide](https://google.github.io/googletest/advanced.html)
  - [ ] **算法与数据结构｜最长递增子序列**（A49）— 速览：维护各长度最小尾值可O(n log n)求长度，但恢复序列需前驱信息；口述：①tails为何不一定是真实子序列？②如何分析玩家段位连续提升趋势？；深挖：[NIST Longest Increasing Subsequence](https://xlinux.nist.gov/dads/HTML/longestIncreasingSubsequence.html)
  - [ ] **数据库｜JSON列**（D49）— 速览：原生JSON会校验并二进制存储，常查路径应生成列并索引，核心关系仍宜规范化；口述：①何时不该用JSON？②活动扩展字段如何索引？；深挖：[MySQL JSON](https://dev.mysql.com/doc/refman/8.4/en/json.html)
  - [ ] ⭐ **分布式系统进阶｜流量阴影与金丝雀**（X49）— 速览：渐进放量缩小故障半径，决策需基于对照指标并可快速回滚；口述：①影子流量为何不能产生副作用？②新匹配算法怎样发布？；深挖：[Argo Rollouts](https://argo-rollouts.readthedocs.io/en/stable/features/canary/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 33）：C33 / L33 / N33 / S33 / A33 / D33 / X33；第2组（Day 17）：C17 / L17 / N17 / S17 / A17 / D17 / X17；第3组（Day 1）：C01 / L01 / N01 / S01 / A01 / D01 / X01。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：堆与优先队列，4题）**：1. [295 Find Median from Data Stream](https://leetcode.cn/problems/find-median-from-data-stream/)（Hard）　2. [373 Find K Pairs with Smallest Sums](https://leetcode.cn/problems/find-k-pairs-with-smallest-sums/)（Medium）　3. [502 IPO](https://leetcode.cn/problems/ipo/)（Hard）　4. [857 Minimum Cost to Hire K Workers](https://leetcode.cn/problems/minimum-cost-to-hire-k-workers/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>确认值得优化</td>
		<td>LockEvidence</td>
		<td>等待时间/hold时间/调用栈</td>
		<td>profile → ≥5%等待候选</td>
		<td>本次未profile，不能直接指定某锁是热点</td>
	</tr>
	<tr>
		<td>缩短临界区</td>
		<td>RegistryTransaction</td>
		<td>需一致字段、延后回调列表</td>
		<td>输入 → 原子状态+外部动作</td>
		<td>分配/回调能移出时先移出；保留失败语义</td>
	</tr>
	<tr>
		<td>设计分片不变量</td>
		<td>ShardPlan</td>
		<td>player/room索引归属与锁偏序</td>
		<td>业务事务 → 所需shards</td>
		<td>跨shard按稳定全序加锁，避免锁中callback</td>
	</tr>
	<tr>
		<td>有界batch实验</td>
		<td>MailboxBatch</td>
		<td>cutoff batch、每轮预算</td>
		<td>多条输入 → 一次锁持有</td>
		<td>上限限制持锁时长和公平性，不无限累积</td>
	</tr>
	<tr>
		<td>验证并选择</td>
		<td>ContentionABSuite</td>
		<td>5轮性能+TSan+公平性</td>
		<td>各方案 → 保留/回滚</td>
		<td>P99≥10%或CPU降≥10%；无收益恢复原方案</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

OnlineRegistry::State::Kicks先于事务lock声明，利用逆析构顺序，在lock释放后执行kick；这不是代码风格细节，而是防止回调重入拿同锁、或跨owner同步环。优化锁时若把kick重新挪进lock，可能让替换session死锁。先列出player、active lease、rooms索引和roomEpoch共同维护的不变量，再改变锁边界。

RoomService::submit只在短锁下检查accepting与两个容量、追加复制Command；step用swap取走batch后在锁外处理actors。这已经是缩短临界区/批处理的真实例子，但尚无证据它是争用热点。把mutex换无锁队列还要解决按Room容量计数、关闭屏障和回调释放owner，复杂度明显更高。

实验按缩短→分片→batch→换锁顺序，一次改变一个因素。热点80%落同shard时均匀hash不消除热点，需要迁移/隔离；多个线程的计数器挤同cache line会出现false sharing而不是C++ data race，TSan不报告它。替代方案保留小mutex，若等待<5%或收益不足就是合理结果，报告“回滚”是有效工程结论。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
if measuredLockWaitShare < 0.05: stopOptimization()
baseline = saveFiveRuns()
for candidate in [shorterCriticalSection, sharding, boundedBatch, alternativeLock]:
  assertSharedInvariants()
  runTSanAndDeadlockCases()
  measureFiveRunsAndFairness()
  if p99Improvement>=10% or cpuReduction>=10%:
    keepIfOtherSLOsHold()
  else: revertCandidate()
```

本日主调用链（未来组件是待实现设计）：

```plain text
锁等待profile → 锁/数据不变量图 → 单因素实验 → correctness/TSan → E2E五轮 → 公平性 → 保留或回滚
```

失败时序与恢复：分片后joinRoom先持player shard再等room shard，expiry反序持room再等player，形成ABBA。为全体事务定义同一锁偏序或让room owner串行协调；不要靠“几乎不会同时发生”接受死锁，也不要在持锁时调用任意kick。

## E. 对照当前真实源码

- `services/gateway/src/net/OnlineRegistry.cpp`：State::Kicks在lock外执行kick，保护索引事务
- `services/gateway/src/net/RoomService.cpp`：submit短锁、step在锁外执行actor
- `services/gateway/src/net/AdmissionController.cpp`：接入计数同步是另一个需测量候选
- `tests/auth/OnlineRegistryTest.cpp`：身份替换与房间索引相关回归

实际源码节选，来自 services/gateway/src/net/OnlineRegistry.cpp 第 46 行附近；以符号为长期定位入口：

```c++
        std::function<std::int64_t()> wallNow;
        std::shared_ptr<SessionLease> active;
    };

    // Declare this before the transaction lock. Its destructor runs
    // only after that lock is released, including early returns and
    // exceptions.
    struct Kicks
    {
        std::vector<std::shared_ptr<SessionLease>> leases;
        ~Kicks()
        {
            for (const auto& lease : leases)
            {
                try
                {
                    lease->m_kick();
                }
                catch (...)
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'OnlineRegistryTest|RoomServiceTest|AdmissionControllerTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>锁顺序</td>
		<td>两线程反序路径用barrier控制</td>
		<td>不会形成等待环；超时保留线程栈</td>
	</tr>
	<tr>
		<td>热点倾斜</td>
		<td>80%流量同shard</td>
		<td>不以均匀流量掩盖热点，普通流公平</td>
	</tr>
	<tr>
		<td>回调重入</td>
		<td>kick回调再访问registry</td>
		<td>锁已释放，无死锁且状态已commit</td>
	</tr>
	<tr>
		<td>性能决策</td>
		<td>各方案五轮+TSan</td>
		<td>零race，10%门槛，否则回滚</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 49。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	真实 contention 点锁等待占比≥5% 才优化；TSan 0 race；各方案 5 次；最终 P99 改善≥10% 或 CPU 降≥10%，否则回滚；公平性无明显退化。
</callout>

- [ ] **验收工具**：perf lock；bpftrace lockstat；TSan；Google Benchmark；FlameGraph；Prometheus mutex_wait；rr。
- [ ] **高风险问题**：锁顺序反转死锁；分片 key 偏斜；伪共享；换 spinlock 导致满核；batch 饥饿；读写锁写者饥饿。
- [ ] **诊断 SOP**：perf lock 定位→thread dump/锁图确认→测临界区→依次缩短/分片/batch→TSan→端到端 A/B→检查公平性与 CPU→决定保留。
- [ ] **故障注入**：反序获取两把锁；80% 流量落同 shard；让 writer 长时间等待；spinlock 临界区 sleep。
- [ ] **必须保存的证据**：保存锁等待 profile、wait-for 图、每方案结果、TSan、公平性曲线和回滚记录。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. Kicks在事务lock之前声明为什么影响回调时机？
2. RoomService现有swap batch减少了哪段持锁工作？
3. 为什么player分片可能破坏room索引事务？
4. TSan没有报告能否排除false sharing和死锁？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：为OnlineRegistry画数据一致性图和锁内/锁外动作表，重点证明kick时状态已提交。扩展练习：写一个只在测试分支运行的分片模型，包含join/leave/expiry，给出统一锁序与热点80%场景；实测达不到门槛就恢复原锁，不为完成计划强行保留优化。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>短锁/锁外callback/有界batch机制</td>
		<td>已实现且有证据</td>
		<td>OnlineRegistry::Kicks、RoomService::submit/step</td>
	</tr>
	<tr>
		<td>真实≥5%热点诊断</td>
		<td>无法确认</td>
		<td>未取得本日锁等待profile</td>
	</tr>
	<tr>
		<td>分片/替换锁与五轮收益</td>
		<td>尚未实现</td>
		<td>当前没有本日实验更改；无收益应回滚</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
