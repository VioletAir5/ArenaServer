<table-of-contents />


计划日期：2026-11-25；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day52](Day52.md) · [Day54](Day54.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：实现频道/私聊、token bucket、敏感操作审计、离线策略。

交付判据：洪泛者被限但其他玩家不受影响；日志可追溯且不泄露正文。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Token bucket用rate限制长期平均、capacity允许有限突发，补充时用单调时钟并clamp到capacity。每连接桶不能代替账号桶：同玩家重连或多连接会重置/绕过配额；IP桶也不能当唯一主体，会误伤共享NAT用户。

频道权限在服务端验证，私聊目标存在不等于调用者有权发送。审计记录主体、动作、目标范围、结果和event_id，正文/凭证不应进入普通日志。离线投递是至少一次还是最多一次必须明示，并定义保留上限和过期策略。

原计划底层阅读：限流共享范围、key 上限、封禁与审计的一致性。

原计划成熟源码阅读：[Envoy local rate limit](https://github.com/envoyproxy/envoy/tree/main/source/extensions/filters/http/local_ratelimit)：追 token bucket、共享状态和早期拒绝。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **异步｜执行器与执行上下文分离**（C53）— 速览：异步操作应把工作描述与执行位置分离，避免库组件隐式创建线程或绑定单一调度策略；口述：①执行策略为何应由调用方注入？②ArenaServer 如何让同一任务在 reactor 或计算池调度？；深挖：[C++ Core Guidelines CP.4](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#cp4-think-in-terms-of-tasks-rather-than-threads)
  - [ ] **同步｜文件锁与开放文件描述锁**（L53）— 速览：传统记录锁与 OFD 锁在进程关联、线程协作和关闭 fd 时的行为不同，选择错误会意外释放锁；口述：①OFD 锁为何更适合多线程？②ArenaServer 多实例竞争迁移锁时如何避免关闭旁路 fd 导致解锁？；深挖：[fcntl_locking(2)](https://man7.org/linux/man-pages/man2/fcntl_locking.2.html)
  - [ ] **网络｜反向代理地址传递与信任边界**（N53）— 速览：X-Forwarded-For 等应用头可被客户端伪造，只有来自受信代理且经过清洗的值才能用于审计或限流；PROXY protocol 则在受控链路上传递连接元数据；口述：①为什么不能直接取最左侧 XFF 作为真实 IP？②ArenaServer 多层 CDN/LB 后如何定义可信代理链并防止绕过 IP 限流？；深挖：[Envoy Documentation — Original IP Detection](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_conn_man/headers#x-forwarded-for)
  - [ ] ⭐ **体系结构/系统｜无损热重启与监听 FD 交接**（S53）— 速览：热重启通常由旧进程继续服务已有连接、新进程接收新连接，并通过继承/传递监听 fd 协调；协议状态若无法迁移，长连接仍需可控 drain 与客户端重连；口述：①exec 时 FD_CLOEXEC 如何影响监听 socket？②ArenaServer Gateway 发布时怎样防止短暂双接收、连接丢失和版本不兼容？；深挖：[Envoy Hot Restart](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/operations/hot_restart)
  - [ ] **算法与数据结构｜蓄水池采样**（A53）— 速览：未知长度流中以k/i概率替换可保持每个元素等概率入样；口述：①归纳证明如何做？②怎样从无限战斗日志抽取均匀样本？；深挖：[Vitter Reservoir Sampling](https://dl.acm.org/doi/10.1145/3147.3165)
  - [ ] **数据库｜悲观锁SKIP LOCKED**（D53）— 速览：SKIP LOCKED让多个消费者跳过已锁任务，但结果视图不一致且可能饥饿；口述：①适合普通业务查询吗？②发奖任务如何并行领取？；深挖：[MySQL Locking Reads](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html)
  - [ ] **分布式系统进阶｜Read Repair**（X53）— 速览：协调者比较多个副本版本并在读路径修复陈旧副本，可渐进收敛但增加读尾延迟；口述：①与反熵区别？②玩家资料读修复怎样限速？；深挖：[Cassandra Read Repair](https://cassandra.apache.org/doc/latest/cassandra/managing/operating/read_repair.html)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 37）：C37 / L37 / N37 / S37 / A37 / D37 / X37；第2组（Day 21）：C21 / L21 / N21 / S21 / A21 / D21 / X21；第3组（Day 5）：C05 / L05 / N05 / S05 / A05 / D05 / X05。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：贪心与区间，4题）**：1. [55 Jump Game](https://leetcode.cn/problems/jump-game/)（Medium）　2. [57 Insert Interval](https://leetcode.cn/problems/insert-interval/)（Medium）　3. [435 Non-overlapping Intervals](https://leetcode.cn/problems/non-overlapping-intervals/)（Medium）　4. [763 Partition Labels](https://leetcode.cn/problems/partition-labels/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>定义聊天契约</td>
		<td>ChatCommand</td>
		<td>channel/target/message_id/body</td>
		<td>已认证输入 → accept/reject</td>
		<td>服务端生成主体；限制字节与字符策略，明确非法UTF-8</td>
	</tr>
	<tr>
		<td>权限与有界频道</td>
		<td>ChatChannelOwner</td>
		<td>成员set、有限outbox</td>
		<td>sender+channel → recipients</td>
		<td>不能客户端指定任意成员；私聊检查访问策略</td>
	</tr>
	<tr>
		<td>分层令牌桶</td>
		<td>ChatRateLimiter</td>
		<td>account/channel/IP有限key桶</td>
		<td>当前时间+主体 → permit</td>
		<td>惰性过期+key上限；单洪泛不占满正常用户配额</td>
	</tr>
	<tr>
		<td>审计与消息事件</td>
		<td>AuditSink</td>
		<td>event_id/actor_hash/action/outcome</td>
		<td>敏感动作 → 稳定元数据</td>
		<td>sink失败策略明确；不记录正文，不递归logger</td>
	</tr>
	<tr>
		<td>离线与重试</td>
		<td>OfflineDelivery</td>
		<td>有限TTL队列、dedup cursor</td>
		<td>事件重投 → 一次可见</td>
		<td>message_id幂等；满队列拒绝或过期策略写入契约</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前PacketRatePolicy每个连接实例持m_tokens/m_last，inspect在完整帧边界补充和消费。它没有账号/频道共享配额，也不能区分聊天与战斗请求。可以借鉴其“单调时间、负时间不补充、tokens≤capacity”的数学机制，但聊天新增桶应绑定可信账号，不是body里的player_id；连接断开不能自动刷新账号突发预算。

双层桶应避免半消费造成不公平。可在同owner预检查账号和频道预算后一起消费，或清楚接受失败也消耗某层配额的策略；跨分片就要有一致性/近似误差说明。热key桶更新不要调用外部sink持锁；audit先生成owning事件，再在锁外投有界队列。日志正文零泄漏包括错误分支，不应在非法UTF-8报错时打印原body。

广播到一千人时，单条聊天可放大千倍出站成本，所以还需频道outbox与fan-out预算；只限发信人msg/s不足以保护大频道。离线消息若当前不支持可明确返回offline，不必第一天引入持久消息队列。替代方案Redis全局限流可跨进程共享，但增加网络RTT和故障依赖；本地配额切片更快但有短时误差，需与产品公平性要求一致。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
handleChat(authenticated, command):
  validateBodyBoundsAndChannelAuthorization()
  if !accountBucket.allow() or !channelBudget.allow():
    auditMetadataOnly(REJECT_RATE)
    return TOO_MANY_REQUESTS
  event = owningMessageWithStableId()
  if !channelOutbox.tryPush(event): return UNAVAILABLE
  auditMetadataOnly(ACCEPT, event.id)
  fanoutWithinByteAndRecipientBudget(event)
  deliverOfflineOnlyUnderExplicitTTLAndDedupPolicy()
```

本日主调用链（未来组件是待实现设计）：

```plain text
已认证聊天请求 → 字节/权限校验 → 账号/频道桶 → 有界频道outbox → 元数据审计 → 有界fan-out/离线策略
```

失败时序与恢复：洪泛者每次重连获得新连接桶，绕过原PacketRatePolicy；账号桶跨连接保留并有TTL/key上限。审计sink故障若退回同logger重试会递归，需要独立最小错误通道；正常用户的限流key必须与洪泛者分离。

## E. 对照当前真实源码

- `services/gateway/src/net/PacketRatePolicy.cpp`：现有每连接完整帧token bucket
- `services/gateway/include/net/PacketRatePolicy.h`：可注入Now的桶接口
- `services/gateway/src/net/RequestDispatcher.cpp`：现有请求日志不能直接当正文安全审计
- `services/lobby/README.md`：聊天所在逻辑服务仍占位

实际源码节选，来自 services/gateway/src/net/PacketRatePolicy.cpp 第 29 行附近；以符号为长期定位入口：

```c++
PacketDecision PacketRatePolicy::inspect(
    const ConnectionContext& context, PacketView
)
{
    const auto now = m_now();
    if (now > m_last)
    {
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
ctest --preset gcc15 -R 'PacketPolicyTest|PacketPolicyTransport' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>桶数学</td>
		<td>fake clock前进/倒退/长暂停</td>
		<td>0≤tokens≤capacity，长期rate受控</td>
	</tr>
	<tr>
		<td>洪泛隔离</td>
		<td>1用户1万msg/s+1000正常用户</td>
		<td>洪泛≥99%被限，正常≥99.9%、P99≤100ms</td>
	</tr>
	<tr>
		<td>权限/内容</td>
		<td>越权频道、私聊、非法UTF-8/超长</td>
		<td>拒绝无副作用，普通日志无正文</td>
	</tr>
	<tr>
		<td>离线重投</td>
		<td>重复message_id、sink down</td>
		<td>队列有界、重复策略一致、审计可追溯</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 53。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	单洪泛用户 1 万 msg/s 时被限流≥99%，1000 正常用户成功率≥99.9%、P99≤100 ms；每频道队列有界；审计日志 100% 可追溯且正文 0 泄漏。
</callout>

- [ ] **验收工具**：k6/自制 bot；Prometheus per-class rate/drop；Loki/jq；敏感扫描；TSan；fuzz；token-bucket property test。
- [ ] **高风险问题**：限流锁成为热点；错误 key 导致全局误伤；队列 OOM；审计递归写日志；私聊越权；离线消息重复。
- [ ] **诊断 SOP**：按主体/频道分解 drop→确认 key 与桶参数→perf/TSan 查限流器→看队列深度→审计 schema/脱敏扫描→用 event_id 检查重复。
- [ ] **故障注入**：单用户洪泛、单 IP 多账号、时钟跳变、审计 sink down、重复离线投递、超长/非法 UTF-8 消息。
- [ ] **必须保存的证据**：保存洪泛与正常用户曲线、限流参数、TSan、审计抽样/敏感扫描和重复投递结果。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 当前PacketRatePolicy共享到账号级了吗？
2. 为什么重连可以绕过仅连接级桶？
3. 限msg/s为何不能单独保护千人频道广播？
4. audit sink失败时敏感命令应如何处理？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：不用网络写账号token bucket性质测试，含时间倒退、容量clamp和重连不重置。扩展练习：设计ChatCommand与权限表，再加入有界频道outbox和元数据审计；验收洪泛/正常主体隔离、零正文泄漏、离线事件重放不重复可见。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>每连接packet token bucket</td>
		<td>已实现且有证据</td>
		<td>PacketRatePolicy::inspect</td>
	</tr>
	<tr>
		<td>频道/私聊/账号桶/审计/离线投递</td>
		<td>尚未实现</td>
		<td>无ChatCommand或聊天服务</td>
	</tr>
	<tr>
		<td>洪泛隔离与审计量化报告</td>
		<td>无法确认</td>
		<td>当前PacketPolicy测试不能证明聊天全链路目标</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
