<table-of-contents />


计划日期：2026-11-17；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day44](Day44.md) · [Day46](Day46.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：实现 login/match/battle/reconnect bot，支持固定速率与随机种子。

交付判据：场景可复现；客户端侧记录 end-to-end 延迟；不会只测 Echo。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

固定到达率发生器应按绝对单调时间调度，第i个计划时刻 t0+i/λ；如果每次睡1/λ加处理耗时，实际速率会缓慢下降。调度迟到必须记录lateness并计入端到端等待，不能把未及时发送的请求从分布中消失。

Seed可复现逻辑决策，但真实线程调度和网络响应顺序未必可复现；把随机流按bot/action独立派生，才能避免一个bot超时改变全部后续随机序列。连接状态机必须处理request id、半包、超时、FIN和重连身份，不是只调用send。

原计划底层阅读：负载发生器自身瓶颈、open-loop、采样偏差。

原计划成熟源码阅读：[wrk2 wrk.c](https://github.com/giltene/wrk2/blob/master/src/wrk.c)：追线程/连接分配和延迟记录。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜false sharing 与干扰尺寸**（C45）— 速览：不同线程写同一缓存行中的独立变量会造成一致性流量，可按硬件破坏性干扰尺寸隔离；口述：①false sharing 为何不是数据竞争？②ArenaServer 每线程计数器如何布局？；深挖：[cppreference hardware interference size](https://en.cppreference.com/w/cpp/thread/hardware_destructive_interference_size.html)
  - [ ] **网络｜零拷贝sendfile**（L45）— 速览：sendfile 在内核对象间传输数据，减少用户态复制但受输入输出类型与偏移语义限制；口述：①sendfile 返回短写如何处理？②ArenaServer 下发静态资源时如何接入事件循环？；深挖：[sendfile(2)](https://man7.org/linux/man-pages/man2/sendfile.2.html)
  - [ ] ⭐ **网络｜Protobuf Wire Format 与兼容演进**（N45）— 速览：字段号和 wire type 决定编码，未知字段可被保留或跳过；删除字段后必须 reserved，不能复用旧字段号，否则新旧版本会误解同一字节；口述：①新增 optional 字段为何通常前向兼容？②ArenaServer 灰度期间如何验证旧 Gateway 与新 RoomServer 的消息兼容性？；深挖：[Protocol Buffers Documentation — Encoding](https://protobuf.dev/programming-guides/encoding/)
  - [ ] **体系结构/系统｜AddressSanitizer 与内存错误**（S45）— 速览：ASan 通过影子内存和插桩检测越界、UAF 等错误，显著增加内存与运行开销；它不能证明不存在所有内存错误，也不适合直接作为生产性能基线；口述：①ASan 如何发现 heap-use-after-free？②ArenaServer PacketCodec fuzz 如何与 ASan 组合并最小化崩溃输入？；深挖：[Clang AddressSanitizer](https://clang.llvm.org/docs/AddressSanitizer.html)
  - [ ] **算法与数据结构｜最大流**（A45）— 速览：残量网络允许撤销局部选择，最大流最小割定理连接可行流与瓶颈；口述：①反向边的意义是什么？②跨机房容量分配如何建图？；深挖：[NIST Maximum Flow](https://xlinux.nist.gov/dads/HTML/maxFlow.html)
  - [ ] **数据库｜Group Replication**（D45）— 速览：组复制用一致性协议和写集认证维护成员与冲突，仍需处理多数派和流控；口述：①多主冲突何时发生？②ArenaServer选单主还是多主？；深挖：[MySQL Group Replication](https://dev.mysql.com/doc/refman/8.4/en/group-replication.html)
  - [ ] **分布式系统进阶｜Priority Inversion**（X45）— 速览：高优任务等待低优任务持有资源时会反转优先级，可用继承或上限协议缓解；口述：①中优任务为何加剧阻塞？②结算线程锁竞争如何治理？；深挖：[Priority Inheritance Paper](https://doi.org/10.1109/12.57058)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 29）：C29 / L29 / N29 / S29 / A29 / D29 / X29；第2组（Day 13）：C13 / L13 / N13 / S13 / A13 / D13 / X13。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：链表、栈与队列，4题）**：1. [19 Remove Nth Node From End](https://leetcode.cn/problems/remove-nth-node-from-end-of-list/)（Medium）　2. [25 Reverse Nodes in k-Group](https://leetcode.cn/problems/reverse-nodes-in-k-group/)（Hard）　3. [138 Copy List with Random Pointer](https://leetcode.cn/problems/copy-list-with-random-pointer/)（Medium）　4. [739 Daily Temperatures](https://leetcode.cn/problems/daily-temperatures/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>定义场景FSM</td>
		<td>BotScenario</td>
		<td>Disconnected/Login/Lobby/Match/Room/Reconnect</td>
		<td>响应/时间事件 → 下一动作</td>
		<td>先复用真实协议fixture；当前无自动match到Room全链</td>
	</tr>
	<tr>
		<td>绝对速率调度</td>
		<td>ArrivalScheduler</td>
		<td>预定时间min-heap、seed</td>
		<td>rate → 计划动作</td>
		<td>不等待前一响应才安排下一请求；inflight上限触发明确generator overload</td>
	</tr>
	<tr>
		<td>协议关联</td>
		<td>BotConnection</td>
		<td>decoder、pending、seq、epoch</td>
		<td>字节流 → 匹配响应</td>
		<td>request id不复用在途；断连不能把未知写直接当失败</td>
	</tr>
	<tr>
		<td>E2E采样</td>
		<td>BoundedSampleRecorder</td>
		<td>scheduled/send/finish时间、outcome</td>
		<td>一次尝试 → HDR/CSV</td>
		<td>超时拒绝也计数；预定至完成与send至完成分开</td>
	</tr>
	<tr>
		<td>发生器自检</td>
		<td>GeneratorHealth</td>
		<td>CPU/FD/端口/实际速率</td>
		<td>负载机状态 → 停止条件</td>
		<td>先证明CPU<60%、无丢样本，才推服务容量</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

login、match、battle、reconnect四类事件有依赖，不能在未登录就发送控制并将拒绝算作战斗吞吐。定义每个bot会话状态，并把用户行为think time与open-loop流量安排分开：业务前置不满足时记录blocked/not-issued，不能伪造成功完成。当前MatchQueue只产生pair票据，并未自动分配Room；bot需先以现有join/snapshot/input协议建立有限验证链，完整未来场景另记未实现。

E2E建议同时保存预定到达到完成与实际发出到完成两种延迟，前者暴露generator排队与服务停顿，后者看网络+服务。planned、issued、accepted、completed、timeout、rejected、generator_drop计数必须可对账。每条样本的timeout是结果而不是删掉的点；样本队列满要立即标整轮无效或同步聚合，不能静默drop。

固定seed不仅记录一个数字，还记录随机算法版本、每bot子seed、协议fixture版本和场景参数。重连后session_epoch更新，Room input要重新获取incarnation/member_epoch及last_seq。替代方案wrk2 HTTP压测不能直接理解Arena二进制业务；它可借鉴固定速率模型，但不是可直接拿来跑battle的工具。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
for actionIndex in deterministicPlan(seed):
  due = start + actionIndex / targetRate
  scheduleAt(due, action)
onDue(action):
  if inflightFull: recordGeneratorOverload(due); stopOrFailRun()
  else:
    id = nextRequestId()
    pending[id] = {due, now, deadline}
    sendFramedRequest(action)
onResponseOrTimeout(id):
  recordBothLatenciesAndOutcome()
  updateSessionFSMOnlyFromValidatedResponse()
```

本日主调用链（未来组件是待实现设计）：

```plain text
seed行为计划 → 绝对到达调度 → bot身份FSM → PacketCodec/protobuf发送 → request关联 → 响应/timeout → 有界样本 → 速率/资源自检
```

失败时序与恢复：服务停顿1秒，closed-loop bot只在恢复后发一条，看起来P99很低。固定计划应记录这一秒所有应到请求的等待；若generator自身也暂停，报告lateness和欠发数量，不允许把这段从测量窗口裁掉。

## E. 对照当前真实源码

- `tests/room/RoomIntegrationTest.py`：现有跨transport snapshot/input/reconnect验证可作bot协议样本
- `tests/match/MatchmakingIntegrationTest.py`：票据join/cancel/status流程，不是完整battle bot
- `tests/gateway/net/ChaosRun.py`：已有seed/连接场景，未提供本日全业务固定速率发生器
- `shared/proto/envelope.proto`：真实输入seq/incarnation/member epoch字段

实际源码节选，来自 tests/room/RoomServiceTest.cpp 第 125 行附近；以符号为长期定位入口：

```c++
    }
    void at(std::chrono::milliseconds elapsed)
    {
        now = ConnectionClock::time_point{} + elapsed;
        timers.due(now);
    }
    sim::Snapshot initialize(const SessionGrant& grant)
    {
        std::optional<RoomService::SnapshotResult> result;
        EXPECT_TRUE(rooms->snapshot(
            grant.lease->binding,
            grant.snapshot.sessionId,
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'RoomTransport|MatchmakingTransport' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>复现性</td>
		<td>相同seed生成两次行为计划</td>
		<td>动作序列100%一致；实际调度另记录</td>
	</tr>
	<tr>
		<td>速率</td>
		<td>服务延迟/停顿，计划固定</td>
		<td>目标/实际差≤2%，不因等待响应降压</td>
	</tr>
	<tr>
		<td>全场景</td>
		<td>login/match/battle/reconnect各1万次</td>
		<td>成功/拒绝/timeout可对账，E2E分位数齐全</td>
	</tr>
	<tr>
		<td>发生器资源</td>
		<td>增加rate到自身瓶颈</td>
		<td>CPU<60%有效区间；超限停，样本0丢</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 45。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	相同 seed 的行为序列 100% 一致；固定到达率误差≤2%；负载机 CPU<60%；客户端丢样本=0；login/match/battle/reconnect 各≥1 万次；E2E P50/P95/P99 全记录。
</callout>

- [ ] **验收工具**：wrk2 思路/自制 bot；HdrHistogram；pidstat；Prometheus；pcap/tcpdump；固定 seed 日志；NTP/chrony 检查。
- [ ] **高风险问题**：机器人自身死循环；协调遗漏导致到达率漂移；时间戳跨机偏差；客户端连接/端口耗尽；只测成功路径；采样队列 OOM。
- [ ] **诊断 SOP**：先检查负载机 CPU/FD/端口→对比目标/实际到达率→核对时钟→抓包验证客户端时间→thread dump 查 bot 卡死→限有界样本队列→再看服务端。
- [ ] **故障注入**：让 1% bot 断线、超时、错误协议；handler 人为忙循环；提高到达率直到负载机瓶颈，验证停止条件。
- [ ] **必须保存的证据**：保存 seed、实际到达率、负载机资源、E2E HDR 文件、抓包摘要和场景成功/失败计数。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为何t0+i/λ比每轮sleep(1/λ)更稳？
2. 同seed为何不保证真实网络时序相同？
3. 当前匹配成功是否自动创建Room并开始battle？
4. pre-scheduled与send-start两种延迟分别揭示什么？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：实现不联网的ArrivalScheduler，fake clock注入1秒停顿，验证预定动作没有消失且lateness被记录。扩展练习：为真实RoomIntegration协议写有界bot FSM，重连后重新获取fence；验收1万次操作计数闭合与发生器CPU上限，脚本创建前不要声称已有一键bot。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>现有协议集成测试脚本</td>
		<td>已实现且有证据</td>
		<td>RoomIntegrationTest.py、MatchmakingIntegrationTest.py</td>
	</tr>
	<tr>
		<td>固定速率全业务bot / HDR输出</td>
		<td>尚未实现</td>
		<td>ChaosRun不是login→battle完整发生器</td>
	</tr>
	<tr>
		<td>同seed全序列/速率误差/每场景1万次</td>
		<td>无法确认</td>
		<td>本次未运行相关负载实验</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
