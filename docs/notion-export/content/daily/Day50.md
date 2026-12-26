<table-of-contents />


计划日期：2026-11-22；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day49](Day49.md) · [Day51](Day51.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：做阶梯压测直到 SLO 破坏；确定 safe capacity 和过载动作。

交付判据：报告含拐点、瓶颈、资源、错误、队列；给出限流/降级阈值。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

容量拐点是增加到达率后吞吐不再线性增长、延迟/错误/队列开始违反目标的位置。safe capacity是留有失效和突发余量的操作线，计划要求不超过拐点70%；不能只看CPU70%就替代实测容量。

Overload动作要阻止昂贵工作进入深队列。接入限流保护连接/内存，业务并发限制保护下游，Room mailbox保护owner；它们的信号和拒绝语义不同。恢复需要迟滞/冷却，避免刚好在阈值附近反复开关。

原计划底层阅读：[Google SRE: Handling Overload](https://sre.google/sre-book/handling-overload/)：容量线必须绑定可执行保护。

原计划成熟源码阅读：[Envoy overload_manager_impl.cc](https://github.com/envoyproxy/envoy/blob/main/source/server/overload_manager_impl.cc)：把资源压力映射为 stop accepting/disable 等动作；打 v0.7。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] ⭐ **并发｜shared_mutex 读写锁**（C50）— 速览：shared_mutex 允许并发读与独占写，但公平性与饥饿行为不由便携接口充分保证；口述：①读多写少就一定更快吗？②ArenaServer 配置快照适合读写锁还是原子 shared_ptr？；深挖：[cppreference shared_mutex](https://en.cppreference.com/w/cpp/thread/shared_mutex.html)
  - [ ] **事件IO｜Unix域套接字凭据**（L50）— 速览：Unix 域套接字可通过 SO_PEERCRED 或辅助消息获得对端凭据，用于本机 IPC 身份校验；口述：①流式与数据报 Unix socket 的边界语义有何差异？②ArenaServer 管理端口如何验证本机客户端身份？；深挖：[unix(7)](https://man7.org/linux/man-pages/man7/unix.7.html)
  - [ ] **网络｜Unix Domain Socket 凭据与 FD 传递**（N50）— 速览：Unix socket 支持本机字节流/数据报，并可用 ancillary data 传递进程凭据和已打开 fd；接收方必须校验身份、消息边界与 fd 生命周期；口述：①SCM_RIGHTS 传递的是 fd 数字还是内核对象引用？②ArenaServer 热重启时如何把监听 socket 安全交给新进程？；深挖：[unix(7)](https://man7.org/linux/man-pages/man7/unix.7.html)
  - [ ] **体系结构/系统｜Property-Based Testing 与不变量**（S50）— 速览：性质测试生成大量输入序列验证始终成立的不变量，并在失败时缩减反例；它适合状态机与编解码往返，不等于随机输入无断言；口述：①example-based 与 property-based 测试关注点有何不同？②ArenaServer 房间状态机可定义哪些守恒、幂等和序列化往返性质？；深挖：[RapidCheck GitHub](https://github.com/emil-e/rapidcheck)
  - [ ] **算法与数据结构｜编辑距离**（A50）— 速览：二维DP以插入删除替换定义前缀距离，可滚动数组降空间；口述：①转移如何覆盖最后一步？②昵称模糊检测阈值如何避免误杀？；深挖：[NIST Edit Distance](https://xlinux.nist.gov/dads/HTML/editDistance.html)
  - [ ] **数据库｜CHECK约束与业务不变量**（D50）— 速览：CHECK在单行写入时原子验证确定性表达式，不能查询其他行或替代跨行事务约束；口述：①为何不能用CHECK限制全局总量？②玩家余额非负应放在哪层？；深挖：[MySQL CHECK Constraints](https://dev.mysql.com/doc/refman/8.4/en/create-table-check-constraints.html)
  - [ ] **分布式系统进阶｜分布式追踪上下文**（X50）— 速览：trace/span上下文跨进程传播建立因果路径，采样影响成本与可见性；口述：①如何避免上下文伪造？②匹配链路怎样定位尾延迟？；深挖：[W3C Trace Context](https://www.w3.org/TR/trace-context/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 34）：C34 / L34 / N34 / S34 / A34 / D34 / X34；第2组（Day 18）：C18 / L18 / N18 / S18 / A18 / D18 / X18；第3组（Day 2）：C02 / L02 / N02 / S02 / A02 / D02 / X02。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：二分查找与答案二分，4题）**：1. [34 First and Last Position](https://leetcode.cn/problems/find-first-and-last-position-of-element-in-sorted-array/)（Medium）　2. [153 Find Minimum in Rotated Array](https://leetcode.cn/problems/find-minimum-in-rotated-sorted-array/)（Medium）　3. [162 Find Peak Element](https://leetcode.cn/problems/find-peak-element/)（Medium）　4. [875 Koko Eating Bananas](https://leetcode.cn/problems/koko-eating-bananas/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>固定阶梯实验</td>
		<td>CapacitySweep</td>
		<td>每档rate/10分钟/同场景</td>
		<td>增加到达 → 曲线</td>
		<td>负载机有效区间先验证；各档包含稳态</td>
	</tr>
	<tr>
		<td>定义首次破坏</td>
		<td>SloBreakDetector</td>
		<td>延迟/错误/queue/资源门槛</td>
		<td>样本 → 首个失败档</td>
		<td>所有结果计入；记录破坏的是哪条SLO</td>
	</tr>
	<tr>
		<td>定位饱和资源</td>
		<td>SaturationReport</td>
		<td>CPU/RAM/FD/网络/DB/队列</td>
		<td>拐点 → 因果假设</td>
		<td>使用之前profile证据，排除发生器瓶颈</td>
	</tr>
	<tr>
		<td>绑定保护动作</td>
		<td>OverloadPolicy</td>
		<td>高低阈值、拒绝码、优先级</td>
		<td>压力 → reject/degrade</td>
		<td>操作可执行且有界；聊天可降级，资产不能默认成功</td>
	</tr>
	<tr>
		<td>验证恢复与报告</td>
		<td>CapacityReport</td>
		<td>70%计算、过载/恢复曲线</td>
		<td>骤降流量 → 恢复</td>
		<td>2倍容量对照；backlog不拖长恢复，配置可复跑</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前AdmissionController管全局/IP连接，PacketRatePolicy管每连接完整帧，RoomService::submit管总量/每房间命令。它们已提供保护原语，但没有自动把“延迟或资源压力”变成统一动态policy，也没有证明哪组配置是safe capacity。静态上限应被报告为policy，不是性能结论。

例如首次SLO破坏在目标rate=R，只在该机、编译、数据、场景有效；safe≤0.7R，并应说明故障冗余是否另计。业务请求中匹配、控制、聊天的比例变化会改变R，不能把echo峰值套给完整战斗。每阶梯至少10分钟，观测队列趋势比某一瞬时P99更能发现慢性超载。

过载先拒绝新工作，给客户端稳定错误与退避建议；不能fallback到更贵数据库或立即重试。流量降回safe后，看pending/RSS/重试是否回到基线；队列有界也可能持续满导致恢复滞后，需要过期丢弃与清理语义。替代方案一味扩线程可能增加争用/下游压力，应由profile与容量模型支持，而不是默认下一步。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
for rate in staircase:
  runAtLeast(10_minutes)
  assertGeneratorHealthy()
  collectAllOutcomesAndQueueTrends()
  if violatesSLO:
    knee = rate; break
safeCapacity = min(policyLimit, 0.70 * knee)
applyAdmissionBeforeExpensiveWork()
verifyBurst(2 * knee)
dropLoadToSafe(); verifyBacklogAndRetryRecovery()
```

本日主调用链（未来组件是待实现设计）：

```plain text
固定业务负载 → 阶梯 → SLO首次破坏 → 饱和资源定位 → 70%安全线 → 准入/降级阈值 → 2倍过载 → 降压恢复
```

失败时序与恢复：保护触发后把被拒聊天请求改成查询PG好友关系的fallback，反而增加下游负载。降级应减少工作且明确陈旧/缺省/拒绝语义；恢复观察需包含重试流量，不因原始流量下降就立即解除所有限制。

## E. 对照当前真实源码

- `services/gateway/src/net/AdmissionController.cpp`：接入前全局/IP预算
- `services/gateway/src/net/PacketRatePolicy.cpp`：完整帧token bucket，可早期拒绝
- `services/gateway/src/net/RoomService.cpp`：每Room/全局mailbox有界
- `docs/tcp-backpressure.md`：缓冲策略背景，核对当前Host/transport实现

实际源码节选，来自 services/gateway/src/net/PacketRatePolicy.cpp 第 36 行附近；以符号为长期定位入口：

```c++
        const double elapsed = std::chrono::duration<double>(
                                   now - m_last
        )
                                   .count();
        m_tokens = std::min(m_capacity, m_tokens + elapsed * m_rate);
        m_last = now;
    }
    if (m_tokens >= 1)
    {
        m_tokens -= 1;
        return PacketDecision::Continue;
    }
    context.rejections->record(RejectionReason::PacketRateExceeded);
    return m_exhausted;
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'AdmissionControllerTest|PacketPolicyTest|RoomServiceTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>容量阶梯</td>
		<td>每档≥10分钟到SLO破坏</td>
		<td>拐点/资源/错误/queue齐备</td>
	</tr>
	<tr>
		<td>过载保护</td>
		<td>跨容量2倍并对照关闭保护</td>
		<td>内存/队列有界，拒绝明确</td>
	</tr>
	<tr>
		<td>依赖变慢</td>
		<td>DB服务时间3倍（依赖建成后）</td>
		<td>动态可用容量下降有保护</td>
	</tr>
	<tr>
		<td>恢复</td>
		<td>目标rate骤降到safe</td>
		<td>backlog/重试无持续滞后，曲线可解释</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 50。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	阶梯压测每档≥10 分钟直到 SLO 首次破坏；定位饱和资源；safe capacity≤拐点的 70%；过载时错误可控、队列有界、恢复无滞后；报告可复跑。
</callout>

- [ ] **验收工具**：k6/wrk2；Prometheus/Grafana；HdrHistogram；perf；pidstat/iostat；tc；容量脚本。
- [ ] **高风险问题**：队列无限增长；coordinated omission；降级反而增加负载；恢复后 backlog 拖垮；连接/端口先耗尽；把负载机瓶颈当服务瓶颈。
- [ ] **诊断 SOP**：逐档看吞吐/延迟/错误/队列/资源→找先饱和指标→验证负载机→触发限流→停止加压→观察恢复→反向验证阈值。
- [ ] **故障注入**：跨过容量 2 倍；禁用限流对照；中途让 DB 变慢 3 倍；流量骤降看 backlog 是否清理。
- [ ] **必须保存的证据**：保存阶梯原始数据、拐点图、safe capacity 计算、过载/恢复曲线和阈值配置。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么连接上限1000不是1000CCU性能证明？
2. 容量拐点70%与CPU利用率70%是否同一件事？
3. 如何判断fallback是在削减工作还是放大工作？
4. 流量降下来后还应观察哪些恢复信号？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：给现有三层限制作一张“受保护资源/触发点/错误/重试语义”表。扩展练习：设计有高低阈值迟滞的OverloadPolicy纯模型，注入锯齿压力和骤降；验收无抖动、动作有界、资产操作不被伪成功。完整容量实验需未来bot与SLO先就绪。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>连接/帧/Room队列限制</td>
		<td>已实现且有证据</td>
		<td>Admission、PacketRatePolicy、RoomService</td>
	</tr>
	<tr>
		<td>完整阶梯/动态过载policy</td>
		<td>尚未实现</td>
		<td>缺全业务发生器和SLO导出链</td>
	</tr>
	<tr>
		<td>safe capacity / v0.7报告</td>
		<td>无法确认</td>
		<td>未取得每档10分钟及恢复原始数据</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
