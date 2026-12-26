<table-of-contents />


计划日期：2026-11-28；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day55](Day55.md) · [Day57](Day57.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：校验速度/冷却/资源守恒/序号；记录可解释风险信号，不自动封禁。

交付判据：伪造输入被拒；正常高延迟不误伤；规则可灰度/回滚。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

服务端权威（server authoritative）表示客户端发送意图，状态由服务端规则提交；不能接受客户端直接写位置、余额或“冷却结束”。验证要先检查类型/范围/身份，再做不会溢出的计算，最后在同一owner或事务里更新。

网络抖动、乱序和重复不必然作弊。把协议拒绝原因与风险信号分开：Gap提示补序、Duplicate是安全重试、Conflict更值得调查，但单个信号也不能自动永久封禁。规则要有版本、灰度分组和可逆开关。

原计划底层阅读：权威状态、客户端不可信、误报成本和证据链。

原计划成熟源码阅读：[Nakama runtime_lua_match_core.go](https://github.com/heroiclabs/nakama/blob/master/server/runtime_lua_match_core.go)：梳理脚本输入边界与服务端状态所有权。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **性能｜分支预测提示与可测性**（C56）— 速览：likely/unlikely 只提供优化提示而不改变语义，真实收益依工作负载和编译器布局且必须基准验证；口述：①属性作用于哪类语句？②ArenaServer 错误慢路径加 unlikely 前应采集什么证据？；深挖：[cppreference likelihood attributes](https://en.cppreference.com/w/cpp/language/attributes/likely.html)
  - [ ] **信号｜实时信号排队**（L56）— 速览：实时信号可排队并携带值，按编号有序递送，但仍受队列资源限制且不适合承载大数据；口述：①标准信号与实时信号的合并语义有何区别？②ArenaServer 控制面能否用实时信号传递操作编号？；深挖：[signal(7)](https://man7.org/linux/man-pages/man7/signal.7.html)
  - [ ] **网络｜异常实例驱逐与被动健康检查**（N56）— 速览：被动健康检查依据真实请求的连续错误或成功率临时驱逐后端，比主动探测更贴近业务路径，但阈值过敏会在局部故障时继续缩容健康容量；口述：①主动与被动健康检查各能发现什么？②ArenaServer 某 Auth 实例因下游超时错误率升高时，如何避免所有代理同步驱逐造成震荡？；深挖：[Envoy Documentation — Outlier Detection](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)
  - [ ] **体系结构/系统｜Bulkhead 资源隔离**（S56）— 速览：bulkhead 将线程、连接、队列或实例容量按租户/功能隔离，使一个依赖或流量类别耗尽资源时不拖垮全部服务；隔离过细则降低统计复用；口述：①bulkhead 与 circuit breaker 分别限制什么？②ArenaServer 聊天、登录与战斗流量应如何划分连接池和队列，保住对局核心路径？；深挖：[AWS Builders' Library — Avoiding Insurmountable Queue Backlogs](https://aws.amazon.com/builders-library/avoiding-insurmountable-queue-backlogs/)
  - [ ] **算法与数据结构｜令牌桶**（A56）— 速览：令牌按速率补充且桶容量允许突发，消费失败即可拒绝或排队；口述：①与漏桶差异？②聊天限流怎样允许短突发又控制长期速率？；深挖：[RFC 3290](https://www.rfc-editor.org/rfc/rfc3290.html)
  - [ ] **数据库｜Redis WATCH乐观事务**（D56）— 速览：WATCH在被监视键变化时令EXEC失败，客户端必须重读并有界重试；事务不支持回滚；口述：①排队期命令何时执行？②房间版本更新怎样防覆盖？；深挖：[Redis Transactions](https://redis.io/docs/latest/develop/using-commands/transactions/)
  - [ ] ⭐ **分布式系统进阶｜反熵与Merkle树**（X56）— 速览：摘要树逐层比较定位副本差异，减少全量传输但修复仍需版本决策；口述：①叶粒度如何取舍？②存档副本怎样后台校验？；深挖：[Dynamo Paper](https://www.allthingsdistributed.com/files/amazon-dynamo-sosp2007.pdf)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 40）：C40 / L40 / N40 / S40 / A40 / D40 / X40；第2组（Day 24）：C24 / L24 / N24 / S24 / A24 / D24 / X24；第3组（Day 8）：C08 / L08 / N08 / S08 / A08 / D08 / X08。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：并发与系统调度思维，4题）**：1. [1116 Print Zero Even Odd](https://leetcode.cn/problems/print-zero-even-odd/)（Medium）　2. [1195 Fizz Buzz Multithreaded](https://leetcode.cn/problems/fizz-buzz-multithreaded/)（Medium）　3. [1834 Single-Threaded CPU](https://leetcode.cn/problems/single-threaded-cpu/)（Medium）　4. [2050 Parallel Courses III](https://leetcode.cn/problems/parallel-courses-iii/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>列出已有信任边界</td>
		<td>InputValidationMap</td>
		<td>SessionBinding/incarnation/member/seq</td>
		<td>不可信控制 → Typed status</td>
		<td>先查真实RoomHandler与RoomService双重授权</td>
	</tr>
	<tr>
		<td>扩充权威规则</td>
		<td>AuthoritativeRules</td>
		<td>速度/冷却/资源预算</td>
		<td>意图+服务端状态 → 决策</td>
		<td>用服务端tick；整数溢出/NaN先拒绝</td>
	</tr>
	<tr>
		<td>分离状态与信号</td>
		<td>RiskSignal</td>
		<td>reason/ruleVersion/证据引用</td>
		<td>拒绝 → 可解释事件</td>
		<td>不在指标放player ID，不记录凭证，禁止自动封禁</td>
	</tr>
	<tr>
		<td>规则快照发布</td>
		<td>RuleSnapshot</td>
		<td>版本、灰度、rollback</td>
		<td>配置 → 固定请求版本</td>
		<td>与Day54一致，更新不制造半版本规则</td>
	</tr>
	<tr>
		<td>评估误伤与开销</td>
		<td>RuleEvaluationSuite</td>
		<td>真假标注样本、混淆矩阵</td>
		<td>重放 → 拒绝/误伤/耗时</td>
		<td>各类伪造1万，正常高延迟10万；先离线后灰度</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前RoomActor已实现Member身份匹配、控制[-1,1]、非零连续sequence、Duplicate/Conflict/Stale/Gap分类、坐标clamp和UINT64_MAX不回绕。RoomService在owner tick前重查SessionBinding、logical session、presence、membership epoch、actor incarnation，防止排队期间身份被替换。它们是权威输入基础，但不是完整移动速度/技能冷却/资产守恒反作弊。

特别要看当前语义：一个tick内允许同玩家多个连续seq控制并排序应用，每条控制移动一格；maxInputsPerTick限制总尝试数，但没有“每玩家每tick最大移动步数”的速度规则。不能把dx范围[-1,1]推导为“速度已经防作弊”。扩展时需定义每tick合法移动预算、积压输入如何处理，以及高延迟集中到达是否保留原输入时间；客户端时间只能作受限提示，不能任意倒拨服务端冷却。

规则决策先在working state验证，再与状态同提交；日志/风险sink失败不能逆向撤销已经commit的游戏状态，也不能让同一seq重试被再次应用。score只作调查线索，混淆矩阵量化正常抖动误伤。替代方案相信客户端可降服务器成本但失去资产和竞技安全；全量同步强校验则可能增延迟，需按权威核心与可容忍预测区分。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
validate(input, authoritativeState, ruleSnapshot):
  checkCurrentBindingAndMembership()
  rejectInvalidNumericDomainBeforeArithmetic()
  classifySequenceWithoutWrapping()
  if exactRetry: return Duplicate
  if !serverTickMovementBudget.allow(input): return RuleReject
  if !cooldownAndResourceInvariantsHold(): return RuleReject
  commitWorkingStateAndSequenceTogether()
  emitExplainableSignalMetadataOnly()
  neverAutoBanFromSingleRule()
```

本日主调用链（未来组件是待实现设计）：

```plain text
连接owner复制控制 → RoomService tick重授权 → RoomActor规范排序/冲突分组 → 权威规则 → working state → checksum/journal原子提交 → typed reply/风险信号
```

失败时序与恢复：高延迟客户端积压五条连续输入在同tick到达，若直接按到达间隔判断超速会误伤；若无预算全应用又可被恶意洪泛利用。需要明确服务端tick预算与允许补偿窗口，并用标注的延迟样本重放，不能只调阈值直到测试都过。

## E. 对照当前真实源码

- `services/room/src/RoomActor.cpp`：State::apply、validControls、moved、冲突分组是当前校验
- `services/gateway/src/net/RoomService.cpp`：authorize / stepRoom在cutoff验证完整fence
- `services/gateway/src/net/RoomHandler.cpp`：身份/room来自服务端binding，不取客户端player_id
- `tests/room/RoomActorTest.cpp`：Gap、Conflict、极值与同tick多连续输入测试

实际源码节选，来自 services/room/src/RoomActor.cpp 第 286 行附近；以符号为长期定位入口：

```c++
     * attempt. */
    InputStatus apply(
        std::vector<PlayerState>& players, const Input& input
    ) const noexcept
    {
        if (!validControls(input))
            return InputStatus::Invalid;
        auto* player = find(players, input.member);
        if (!player)
            return InputStatus::NotMember;
        if (input.sequence == player->sequence)
            return input.dx == player->lastDx &&
                           input.dy == player->lastDy
                       ? InputStatus::Duplicate
                       : InputStatus::Conflict;
        if (input.sequence < player->sequence)
            return InputStatus::Stale;
        if (player->sequence == UINT64_MAX ||
            input.sequence != player->sequence + 1)
            return InputStatus::Gap;
        player->x = moved(player->x, input.dx, config.positionLimit);
        player->y = moved(player->y, input.dy, config.positionLimit);
        player->sequence = input.sequence;
        player->lastDx = input.dx;
        player->lastDy = input.dy;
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
		<td>已有序号</td>
		<td>重复、冲突、gap、UINT64_MAX</td>
		<td>状态分类正确，拒绝不推进seq</td>
	</tr>
	<tr>
		<td>伪造规则</td>
		<td>速度/冷却/资源/seq各1万</td>
		<td>100%拒绝；数值先验证防溢出</td>
	</tr>
	<tr>
		<td>高延迟</td>
		<td>10万正常样本+300ms抖动重排</td>
		<td>误伤<0.1%，理由可解释</td>
	</tr>
	<tr>
		<td>热更新</td>
		<td>灰度/回滚与tick并发</td>
		<td>≤1分钟切换，校验P99<1ms，无race</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 56。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	伪造速度/冷却/资源/序号各 1 万例拒绝率 100%；10 万正常高延迟样本误伤率<0.1%；规则开关/灰度/回滚≤1 分钟；校验 P99<1 ms。
</callout>

- [ ] **验收工具**：property test；fuzz；k6；Prometheus reject_reason/latency；离线 replay；ROC/混淆矩阵；TSan。
- [ ] **高风险问题**：客户端时钟误用；乱序被误判；规则状态竞态；整数溢出绕过；高基数风险标签；自动封禁不可逆；校验死循环。
- [ ] **诊断 SOP**：先离线重放真/假样本→按 reason 看混淆矩阵→最小化误伤→检查服务端时间/序号窗口→UBSan/fuzz 边界→灰度观察→只记录信号不自动封禁。
- [ ] **故障注入**：速度=NaN/极值、序号回绕、300 ms 抖动、包重复/乱序、规则热更新并发。
- [ ] **必须保存的证据**：保存混淆矩阵、拒绝原因分布、fuzz/UBSan、P99、灰度与回滚记录。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 当前dx∈[-1,1]是否已经限制每玩家每秒速度？
2. RoomService为什么在入队和tick执行前都要鉴权？
3. Duplicate与Conflict分别说明哪种输入历史？
4. 如何用服务端tick避免客户端时间绕冷却又控制误伤？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：不看实现写一个反例，证明同tick多连续seq能移动多格，再对照RoomActorTest。扩展练习：设计每玩家tick移动预算规则，用fake clock与高延迟样本评估误伤；保留Gap可重试与Duplicate不重应用，风险只记录不自动封禁。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>身份/控制范围/序号/坐标权威基础</td>
		<td>已实现且有证据</td>
		<td>RoomService fencing、RoomActor::apply</td>
	</tr>
	<tr>
		<td>每玩家速度/技能冷却/资产规则</td>
		<td>尚未实现</td>
		<td>当前按每输入一步，允许同tick多连续seq</td>
	</tr>
	<tr>
		<td>风险信号/规则灰度/混淆矩阵</td>
		<td>尚未实现</td>
		<td>无完整反作弊控制面</td>
	</tr>
	<tr>
		<td>伪造/误伤/P99量化门槛</td>
		<td>无法确认</td>
		<td>现有局部测试不替代10万高延迟数据</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
