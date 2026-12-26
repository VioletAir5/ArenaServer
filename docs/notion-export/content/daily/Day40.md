<table-of-contents />


计划日期：2026-11-12；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day39](Day39.md) · [Day41](Day41.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：建立 fixture、fake clock/fake transport、testcontainers 或本地依赖编排。

交付判据：关键域模型无真实时间/网络依赖；mutation 式改错会导致测试失败。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

确定性测试把时间、调度和外部 I/O 变成可控制的输入。fake clock 只有时间值还不够，timer scheduler 也要在测试要求时触发到期 callback；否则虽然 now 可注入，测试仍在等真实事件循环。domain core 只收值，才能不启动 socket 测边界。

Fixture 应为每个用例创建新资源并在 owner 线程析构；共享 fixture 可能把旧定时器、身份或队列留给后一个测试。mutation 是故意改错关键条件检查测试能否杀死错误，不能用覆盖率代替有效断言。

原计划底层阅读：[GoogleTest Primer](https://google.github.io/googletest/primer.html)：fixture、参数化、失败信息和测试隔离。

原计划成熟源码阅读：[GoogleTest sample3_unittest.cc](https://github.com/google/googletest/blob/main/googletest/samples/sample3_unittest.cc)：仿写 fixture，并证明测试不是“永远绿”。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **内存｜make_obj_using_allocator 构造协议**（C40）— 速览：uses-allocator 构造协议统一向嵌套对象传递分配器，但构造参数位置取决于类型支持形式；口述：①uses_allocator_construction_args 如何选择构造签名？②ArenaServer 组合消息对象怎样共享同一 arena？；深挖：[cppreference uses allocator construction](https://en.cppreference.com/w/cpp/memory/uses_allocator_construction_args.html)
  - [ ] **网络｜TCP Fast Open**（L40）— 速览：TCP Fast Open 允许握手阶段携带数据以减少往返，但面临重放、部署兼容与幂等性要求；口述：①TFO 数据为何可能需要重传或被重放？②ArenaServer 登录首包是否适合 TFO？；深挖：[tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html)
  - [ ] **网络｜TLS KeyUpdate 与前向保密**（N40）— 速览：TLS 1.3 的临时密钥交换让长期证书私钥日后泄露时不应解密既往会话，KeyUpdate 可在不中断连接的情况下派生新流量密钥；它不会替代证书轮换或端点安全；口述：①前向保密保护的威胁模型是什么，KeyUpdate 与重新完整握手有何区别？②ArenaServer 超长 WebSocket 会话怎样制定流量密钥更新策略并处理双方同时更新？；深挖：[RFC 8446 — Key and Initialization Vector Update](https://www.rfc-editor.org/rfc/rfc8446.html#section-7.2.2)
  - [ ] **体系结构/系统｜Coordinated Omission 压测偏差**（S40）— 速览：闭环压测器等待响应后才发下一个请求，会在服务停顿时自动降低到达率，从而漏记本应到达的等待请求；固定到达率与纠正直方图更能暴露停顿；口述：①闭环模型何时合理、何时掩盖过载？②ArenaServer 如何设计固定到达率登录洪峰并记录被拒绝请求延迟？；深挖：[HdrHistogram — Coordinated Omission](https://hdrhistogram.github.io/HdrHistogram/)
  - [ ] ⭐ **算法与数据结构｜A星搜索**（A40）— 速览：A*用g+h排序；可采纳且一致的启发式保证最优并减少扩展；口述：①h高估会怎样？②服务器寻路怎样在质量与CPU预算间取舍？；深挖：[NIST A-star](https://xlinux.nist.gov/dads/HTML/astar.html)
  - [ ] **数据库｜深分页**（D40）— 速览：大OFFSET仍需扫描丢弃前行，基于稳定唯一游标的seek分页更可扩展；口述：①游标为何要含同分主键？②排行榜翻页怎样防重复漏项？；深挖：[MySQL LIMIT](https://dev.mysql.com/doc/refman/8.4/en/limit-optimization.html)
  - [ ] **分布式系统进阶｜Bulkhead资源隔离**（X40）— 速览：按依赖或优先级隔离线程、连接和队列，防止单一故障耗尽共享资源；口述：①与熔断区别？②聊天和结算如何隔离连接池？；深挖：[Azure Bulkhead](https://learn.microsoft.com/en-us/azure/architecture/patterns/bulkhead)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 24）：C24 / L24 / N24 / S24 / A24 / D24 / X24；第2组（Day 8）：C08 / L08 / N08 / S08 / A08 / D08 / X08。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：字符串与 Trie，4题）**：1. [208 Implement Trie](https://leetcode.cn/problems/implement-trie-prefix-tree/)（Medium）　2. [336 Palindrome Pairs](https://leetcode.cn/problems/palindrome-pairs/)（Hard）　3. [648 Replace Words](https://leetcode.cn/problems/replace-words/)（Medium）　4. [745 Prefix and Suffix Search](https://leetcode.cn/problems/prefix-and-suffix-search/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>划出纯域边界</td>
		<td>RoomActor::step</td>
		<td>Member/Input/Snapshot</td>
		<td>值序列 → 新状态+结果</td>
		<td>真实 core 无网络/时钟；先独立 oracle</td>
	</tr>
	<tr>
		<td>控制时间和调度</td>
		<td>RoomServiceConfig::now / OwnerTimers</td>
		<td>逻辑 now、到期队列、live 标记</td>
		<td>advance → 指定 callback</td>
		<td>取消后仍就绪 callback 也要测试</td>
	</tr>
	<tr>
		<td>伪造通信</td>
		<td>FakeTransport / FakeCompletion</td>
		<td>有界输入、错误、延迟事件</td>
		<td>事件脚本 → 回调序列</td>
		<td>复制 payload；显式模型 partial、close、late reply</td>
	</tr>
	<tr>
		<td>隔离集成依赖</td>
		<td>IntegrationFixture</td>
		<td>PID/随机端口/ready/cleanup</td>
		<td>fixture → 本地服务</td>
		<td>目前PG/Redis未接入；未来可选容器或本地依赖</td>
	</tr>
	<tr>
		<td>检验测试本身</td>
		<td>MutationPlan</td>
		<td>20关键分支→预期失败测试</td>
		<td>临时变异 → kill/survive</td>
		<td>独立分支恢复每个变异，不能改生产代码让报告好看</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前 RoomServiceTest 已注入 now 与 OwnerTimers。at(50ms) 改逻辑时间后手工触发 due，使“49 ms 不 tick、50 ms tick”无需 sleep；readyAfterCancel 则模拟 timer 已进入就绪队列、取消仍可能晚到。真实异步库的取消不是清除所有已投递回调，因此 fake 若取消后永远不再触发，会漏掉生命周期漏洞。

RoomActorTest 的独立 ReferenceRoom 和固定 seed 输入排列测试，强于把实际函数结果再喂回同一函数：oracle 使用自己的状态计算路径，并检验每 tick checksum、重复/冲突和序号 gap。添加新状态必须同步更新独立 oracle，而不能只把期待值改到通过。

并发测试用 barrier 控制“生产者发布与 stop 的交错”，不要依赖 sleep 猜概率；owner-only actor 禁止跨线程读，producer 只能提交复制命令。析构先 stop、取消 timer、清 actor、结算 pending，再释放 fixture；把 callback 捕获到 fixture 的指针视为明确寿命约束。替代方案是全网络测试，覆盖更真实但慢且不易定位，适合作为最后一层而非替代纯域测试。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
clock.set(49ms); timers.due(clock.now)
assert ticks == 0
clock.set(50ms); timers.due(clock.now)
assert ticks == 1
service.stop()
timers.invokeAlreadyReadyCallback()
assert noActorsRecreated and pendingCompletedOnce
mutate(sequence == previous+1 -> sequence >= previous)
assert gapRegressionTestFails
```

本日主调用链（未来组件是待实现设计）：

```plain text
fixture setup → 注入 now/scheduler/transport → 提交值 → 手工推进事件 → 不变量断言 → owner teardown → 触发晚回调反例
```

失败时序与恢复：stop 取消 timer 后，已经复制的 callback 仍被测试执行。若回调持强 service 并重建 actor，会在 teardown 后访问 fixture。当前弱 State 捕获+running 检查需保持；测试在取消后再次调用 saved action，验证没有 actor 复活。

## E. 对照当前真实源码

- `tests/room/RoomServiceTest.cpp`：OwnerTimers::due、readyAfterCancel 与 RoomServiceTest::at
- `tests/room/RoomActorTest.cpp`：ReferenceRoom、固定 seed 和 permutation property tests
- `services/room/include/room/RoomActor.h`：无网络/墙钟的纯值 step 与 replay API
- `tests/gateway/net/ITransportTest.cpp`：现有传输接口测试可作为 fake 边界起点

实际源码节选，来自 tests/room/RoomServiceTest.cpp 第 103 行附近；以符号为长期定位入口：

```c++
            jwt,
            [] {}
        );
        if (!result)
            throw std::runtime_error("test login failed");
        return std::move(*result);
    }
    void join(
        const SessionGrant& grant,
        arena::domain::RoomId id = arena::domain::RoomId{7}
    )
    {
        ASSERT_TRUE(online->joinRoom(grant.lease->binding, id));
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
		<td>时间边界</td>
		<td>49/50ms、长暂停、取消后就绪</td>
		<td>无sleep、tick连续、catch-up有界</td>
	</tr>
	<tr>
		<td>状态 oracle</td>
		<td>同一输入打乱到达序、成员顺序</td>
		<td>canonical snapshot与独立模型一致</td>
	</tr>
	<tr>
		<td>并发关闭</td>
		<td>barrier控制producer与stop</td>
		<td>零race，接纳命令完成一次</td>
	</tr>
	<tr>
		<td>测试有效性</td>
		<td>20关键条件独立变异</td>
		<td>至少18被杀死，原实现恢复后全绿</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 40。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	关键域模型行覆盖≥90%、分支≥80%；测试随机顺序跑 100 次 0 flaky；fake clock 推进无需 sleep；变异 20 个关键条件至少杀死 18 个；集成测试≤5 分钟。
</callout>

- [ ] **验收工具**：CTest/GoogleTest；gcovr/llvm-cov；mull mutation；testcontainers；TSan；rr；ctest --repeat until-fail。
- [ ] **高风险问题**：测试依赖真实时间；共享 fixture 循环污染；端口冲突；后台线程未退出；析构死锁；只断言实现细节导致伪安全。
- [ ] **诊断 SOP**：先随机顺序+重复定位 flaky→rr/TSan 查竞态→检查 fake clock 与资源 owner→thread dump 查 teardown→以不变量重写断言→mutation 检验有效性。
- [ ] **故障注入**：随机化顺序/seed；让 fake transport 丢包；teardown 时保留后台任务；故意改错 20 个分支。
- [ ] **必须保存的证据**：保存覆盖率、mutation score、100 次 flaky 报告、最小失败 seed 和测试时长。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. OwnerTimers 为什么比只有 fake now 更完整？
2. RoomActor 的独立 oracle 如何避免复用实现错误？
3. 取消 timer 后为何还要调用 readyAfterCancel？
4. 如果行覆盖90%但mutation只杀5/20说明什么？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：不看实现，写“同 seq 同控制 Duplicate、同 seq 异控制 Conflict、seq gap 不推进”的三组断言，并解释顺序。扩展练习：给 RoomService 造一个计时器调度失败与 stop 同时发生的确定性交错，要求一次完成、零 actor 复活；再独立变异两个比较条件，证明测试会失败。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>fake clock / fake scheduler / fixture</td>
		<td>已实现且有证据</td>
		<td>RoomServiceTest::start / at / OwnerTimers</td>
	</tr>
	<tr>
		<td>纯域 oracle / property 测试</td>
		<td>已实现且有证据</td>
		<td>RoomActorTest 的 ReferenceRoom 与固定 seed</td>
	</tr>
	<tr>
		<td>testcontainers / PG Redis 集成环境</td>
		<td>尚未实现</td>
		<td>依赖尚未落地，不能描述容器测试已存在</td>
	</tr>
	<tr>
		<td>覆盖90/80、100次随机、18/20 mutation</td>
		<td>无法确认</td>
		<td>本次无对应覆盖率/mutation/重复报告</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
