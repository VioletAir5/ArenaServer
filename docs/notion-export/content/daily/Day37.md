<table-of-contents />


计划日期：2026-11-09；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day36](Day36.md) · [Day38](Day38.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：定义 error code、severity、retryability；JSON 日志带 trace/request/player hash。

交付判据：一次请求跨进程可检索；敏感字段脱敏；高频错误有采样/聚合。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

错误模型应把稳定业务 code、原始系统原因、是否可重试和严重程度分开。severity 描述运维影响，不应让每个用户参数错误都刷 ERROR；retryability 还依赖方法是否幂等及结果是否未知。

结构化日志（structured logging）是可被 schema 解析的事件，而不是把 event=k v 文本命名为 JSON。request_id 标识请求，trace_id 关联跨 hop 因果；它们不是授权凭证。敏感数据从写日志前就剔除，异步 sink 的队列和超长字段都必须有界。

原计划底层阅读：错误语义、日志基数与 PII 边界；[gRPC Status Codes](https://grpc.io/docs/guides/status-codes/)。

原计划成熟源码阅读：[gRPC client_context.h](https://github.com/grpc/grpc/blob/master/include/grpcpp/client_context.h)：核对 metadata/status/cancel 如何进入日志上下文。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **容器｜unordered_map 重哈希**（C37）— 速览：重哈希会使迭代器失效但不使元素引用失效，负载因子控制桶增长；口述：①reserve 和 rehash 的语义差别是什么？②ArenaServer 会话表如何降低扩容抖动？；深挖：[cppreference unordered_map](https://en.cppreference.com/w/cpp/container/unordered_map.html)
  - [ ] ⭐ **文件系统｜文件租约与变更通知**（L37）— 速览：inotify 提供路径对象变化事件但队列可能溢出、事件可能合并，不能单独作为绝对一致性来源；口述：①IN_Q_OVERFLOW 后应如何恢复？②ArenaServer 热加载配置如何用通知加全量校验？；深挖：[inotify(7)](https://man7.org/linux/man-pages/man7/inotify.7.html)
  - [ ] **网络｜TLS 会话恢复与 0-RTT**（N37）— 速览：TLS 1.3 可用 PSK/session ticket 恢复会话并减少握手；0-RTT 数据不具普通握手同等的重放保护，服务端只能接受幂等或具独立防重放机制的操作；口述：①session resumption 与完整握手少了什么？②ArenaServer 哪些请求可放 0-RTT，购买道具为何不可以？；深挖：[RFC 8446 — TLS 1.3](https://www.rfc-editor.org/rfc/rfc8446.html)
  - [ ] **体系结构/系统｜Actor 隔离与 Mailbox**（S37）— 速览：Actor 通过消息串行处理私有状态以减少共享内存竞争，但 mailbox 仍需容量、优先级和公平策略；位置透明会掩盖远程失败与延迟差异；口述：①Actor 模型消除了哪些竞争、没有消除哪些问题？②ArenaServer Room Actor 的 mailbox 满时应丢弃、背压还是断开请求？；深挖：[Orleans Documentation — Grain lifecycle](https://learn.microsoft.com/en-us/dotnet/orleans/implementation/grain-lifecycle)
  - [ ] **算法与数据结构｜Aho-Corasick自动机**（A37）— 速览：Trie加失败链接一次扫描匹配多模式，输出量仍计入复杂度；口述：①失败链接如何构造？②聊天敏感词热更新怎样避免阻塞？；深挖：[Aho-Corasick Paper](https://dl.acm.org/doi/10.1145/360825.360855)
  - [ ] **数据库｜直方图**（D37）— 速览：列直方图补充非索引列值分布，但维护成本和陈旧性需管理；口述：①与索引统计区别？②稀有房间状态查询何时受益？；深挖：[MySQL Histograms](https://dev.mysql.com/doc/refman/8.4/en/optimizer-statistics.html)
  - [ ] **分布式系统进阶｜Change Data Capture**（X37）— 速览：CDC从数据库提交日志提取变更，顺序与位点可恢复但下游通常仍是至少一次；口述：①为何优于轮询全表？②玩家变更怎样驱动搜索索引？；深挖：[Debezium Architecture](https://debezium.io/documentation/reference/stable/architecture.html)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 21）：C21 / L21 / N21 / S21 / A21 / D21 / X21；第2组（Day 5）：C05 / L05 / N05 / S05 / A05 / D05 / X05。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：回溯与搜索剪枝，4题）**：1. [17 Letter Combinations](https://leetcode.cn/problems/letter-combinations-of-a-phone-number/)（Medium）　2. [40 Combination Sum II](https://leetcode.cn/problems/combination-sum-ii/)（Medium）　3. [51 N-Queens](https://leetcode.cn/problems/n-queens/)（Hard）　4. [131 Palindrome Partitioning](https://leetcode.cn/problems/palindrome-partitioning/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>定义错误契约</td>
		<td>ErrorDescriptor</td>
		<td>code/category/retryability</td>
		<td>系统/业务结果 → 稳定错误</td>
		<td>保留原 errno 但对客户端隐藏内部堆栈</td>
	</tr>
	<tr>
		<td>定义日志 schema</td>
		<td>LogEvent</td>
		<td>event/version/request/trace/subject_hash</td>
		<td>上下文+结果 → JSON</td>
		<td>字段限制长度；非法 UTF-8 的转义策略可测试</td>
	</tr>
	<tr>
		<td>传播关联值</td>
		<td>RequestLogContext</td>
		<td>不可变 owning 字符串</td>
		<td>入口 → callback / 下游</td>
		<td>跨线程显式 capture；不引用临时 PacketView</td>
	</tr>
	<tr>
		<td>限制日志成本</td>
		<td>BoundedLogSink</td>
		<td>队列、采样计数、first-error 状态</td>
		<td>事件 → 写入或 drop 计数</td>
		<td>首错保留；sink 错误用独立最小输出防递归</td>
	</tr>
	<tr>
		<td>验证隐私与演进</td>
		<td>SchemaPrivacySuite</td>
		<td>敏感测试标记、schema 版本</td>
		<td>日志文件 → 覆盖率报告</td>
		<td>token/password/body 测试标记 0 命中</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

先给协议错误码建立语义表，再给内部原因建日志字段。错误分类不能只看一个 code：UNAVAILABLE 的读请求可能安全重试，发奖请求则可能已经提交，需要业务幂等键确认。原计划谈 gRPC status；当前 Envelope 自有 ErrorCode，不能机械地一一映射而丢失“未知提交”语义。

日志上下文必须随请求值移动，不能依赖线程局部变量自动跨异步边界。connection owner 复制 request_id、绑定代数和散列主体，业务 owner 添加决策字段，回包完成后记录 latency；logger 不拥有 ConnectionHost。高频重复错误可按有限 error category 聚合，并保留首条、定时摘要和 dropped 总数，避免把每个玩家的独立桶放进无界 map。

JSON 必须通过真正 encoder 输出，转义引号、控制字符和非法字节；手工拼接会被用户名中的换行破坏。player hash 若需要跨进程关联，应约定受控的轮换策略；不要把可枚举裸哈希当作匿名保证。同步写 stderr 简单、便于崩溃前留痕，代价是可能阻塞；异步方案必须明确队满如何处理关键审计。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
emit(error, immutableContext):
  event = boundedSchema(error.code, requestId, traceId, safeSubjectHash)
  event.removeCredentialAndBodyFields()
  if sink.isInsideFailureHandler(): writeMinimalFallbackOnce()
  elif sampler.keepFirstOrSummary(error.category):
    if !sink.tryPush(encodeJson(event)): logDropCounter.increment()
```

本日主调用链（未来组件是待实现设计）：

```plain text
入口分配 request_id → 显式复制日志上下文 → 业务结果分类 → schema 脱敏 → 有界 sink → 关联查询
```

失败时序与恢复：sink 写盘失败后 error handler 再调用同一 logger，可能递归直到栈溢出。递归保护分支只写有限最小消息并计数，不再次进入 sink；若关键审计无法持久化，按业务契约拒绝敏感操作，而非悄悄继续。

## E. 对照当前真实源码

- `shared/proto/envelope.proto`：已有 ErrorCode 与 request_id，尚无统一 trace 字段
- `services/gateway/src/net/RoomService.cpp`：room_tick 是 spdlog 文本字段，非完整 JSON 日志
- `services/gateway/app/main.cpp`：ROOM_COUNTS / MATCH_COUNTS / admission 目前向 stderr 输出

实际源码节选，来自 services/gateway/src/net/RoomService.cpp 第 350 行附近；以符号为长期定位入口：

```c++
        for (const auto status : result.results)
        {
            if (status == service::room::InputStatus::Applied)
                ++counts.applied;
            else if (status == service::room::InputStatus::Duplicate)
                ++counts.duplicates;
            else
                ++counts.rejected;
        }
        try
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'EnvelopeCodecTest|RoomServiceTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>正常关联</td>
		<td>一条请求跨 fake hop/线程</td>
		<td>所有事件 request_id 相同，trace 不漏 hop</td>
	</tr>
	<tr>
		<td>内容安全</td>
		<td>用户名带引号/换行/非法 UTF-8</td>
		<td>JSON 全可解析，敏感测试标记 0 命中</td>
	</tr>
	<tr>
		<td>错误风暴</td>
		<td>每秒 10 万同类错误</td>
		<td>首错+摘要保留，sink 有界，业务不递归</td>
	</tr>
	<tr>
		<td>sink 故障</td>
		<td>模拟磁盘满和 encoder 抛错</td>
		<td>有限 fallback，drop 可计数，关键审计策略明确</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 37。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	100% 请求都有 request_id，跨进程 trace_id 贯通率≥99.9%；日志 JSON 解析成功率 100%；敏感字段扫描 0 命中；错误风暴时日志量受控且关键错误不丢。
</callout>

- [ ] **验收工具**：jq；OpenTelemetry；Loki/grep；gitleaks/自制敏感词 scanner；Prometheus log_drop；schema test。
- [ ] **高风险问题**：错误码重复/语义漂移；日志格式破坏；player_id 高基数；采样掩盖首错；异常递归记录形成死循环；敏感信息泄漏。
- [ ] **诊断 SOP**：先用 request_id 查全链→统计缺失 hop→schema 校验 JSON→按 error code 聚合→检查采样决策→敏感扫描→为 logger 加递归保护和容量上限。
- [ ] **故障注入**：注入每秒 10 万相同错误、logger sink 失败、非法 UTF-8、超长字段、异常处理内再次抛异常。
- [ ] **必须保存的证据**：保存日志 schema 测试、贯通率统计、敏感扫描报告、采样前后量与一条完整故障链。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么 event=room_tick 的文本不能算 JSON schema？
2. 当前协议 request_id 在哪定义，跨进程 trace 是否已有？
3. 错误码可重试为何还取决于幂等与结果未知？
4. 如何避免异步 logger 把 connection owner 生命周期延长？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：写只接受固定 LogEvent 的 JSON encoder 测试，含引号、换行、超长与非法字节；不要从生产凭证生成 fixture。扩展练习：实现有界 sink 测试桩，模拟 sink down 和递归调用，验收首错保留、摘要计数准确、敏感字段测试标记零命中。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>稳定协议错误码 / request_id</td>
		<td>已实现且有证据</td>
		<td>envelope.proto 的 ErrorCode / Envelope</td>
	</tr>
	<tr>
		<td>部分运行事件与计数文本</td>
		<td>已实现且有证据</td>
		<td>spdlog room_tick 与 main print*</td>
	</tr>
	<tr>
		<td>统一 JSON / trace 跨进程 / privacy schema</td>
		<td>尚未实现</td>
		<td>尚无对应完整日志链与 schema 测试</td>
	</tr>
	<tr>
		<td>100% request / 99.9% trace 贯通</td>
		<td>无法确认</td>
		<td>无量化日志贯通报告</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
