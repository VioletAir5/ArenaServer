<table-of-contents />


计划日期：2026-11-05；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day32](Day32.md) · [Day34](Day34.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：把三个模块跑成独立进程；统一启动编排与契约集成测试。

交付判据：客户端流程不变；单进程重启不拖垮其他模块；依赖失败快速返回。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

进程隔离（process isolation）把地址空间、崩溃与资源上限分开，但同时把函数返回变成可能超时的远程结果。连接成功只能说明 transport 可用，不能说明依赖已加载数据并 ready。原先的 shared_ptr 不能跨进程使用，必须变成稳定业务 ID 和序列化值。

Deadline budget 是一次请求的总剩余时间，包含排队、建连、服务执行及返回；下游不得每跳重置成完整超时。重试只适用于已知幂等操作，连接中断后的写结果可能未知。连接池应有总连接、每依赖 inflight 与等待队列上限；只加进程数而不加这些限制，会把本地有界队列搬成远程无限等待。

原计划底层阅读：进程间故障、连接池、deadline budget；复习 [gRPC Deadlines](https://grpc.io/docs/guides/deadlines/)。

原计划成熟源码阅读：[Envoy cluster_manager_impl.cc](https://github.com/envoyproxy/envoy/blob/main/source/common/upstream/cluster_manager_impl.cc)：映射 Gateway→Lobby 的 host 更新与连接复用。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **类型系统｜std::optional 语义**（C33）— 速览：optional 表达值可能缺席，不应混淆缺席、错误和默认值；口述：①optional<T&> 为什么未标准化？②ArenaServer 配置查询何时该用 optional 而非异常？；深挖：[cppreference optional](https://en.cppreference.com/w/cpp/utility/optional.html)
  - [ ] **文件系统｜openat 与目录fd**（L33）— 速览：openat 相对稳定目录 fd 解析路径，可减少工作目录依赖和部分路径竞态；口述：①AT_FDCWD 的含义是什么？②ArenaServer 加载配置如何防御路径替换竞态？；深挖：[openat(2)](https://man7.org/linux/man-pages/man2/openat.2.html)
  - [ ] **网络｜SACK 与丢包恢复**（N33）— 速览：累计 ACK 只能说明连续收到的最高字节，SACK 让接收方报告额外已到达区间，使发送方在多段丢失时避免重传已收到数据；口述：①SACK block 描述什么？②ArenaServer 跨洲链路多丢包时为什么只调大超时不能改善有效吞吐？；深挖：[RFC 2018 — TCP Selective Acknowledgment Options](https://www.rfc-editor.org/rfc/rfc2018.html)
  - [ ] **体系结构/系统｜SIMD 与自动向量化**（S33）— 速览：SIMD 一条指令处理多个同类型元素，编译器只有在依赖、别名和控制流允许时才能自动向量化；对齐、尾部处理与降频效应均需测量；口述：①循环携带依赖为何阻止向量化？②ArenaServer AOI 距离筛选如何检查编译器向量化报告并做标量对照？；深挖：[LLVM Loop Vectorizer](https://llvm.org/docs/Vectorizers.html)
  - [ ] ⭐ **算法与数据结构｜稀疏表RMQ**（A33）— 速览：对静态幂等区间运算预处理2次幂块，可O(1)回答最值查询且不支持高效更新；口述：①为何重叠块不影响min？②静态地图高度查询是否适用？；深挖：[Sparse Table](https://cp-algorithms.com/data_structures/sparse-table.html)
  - [ ] **数据库｜自增锁**（D33）— 速览：自增锁模式在可预测连续值、并发批量插入和复制安全间取舍；口述：①为何ID会有空洞？②日志批量写入选何模式？；深挖：[InnoDB AUTO_INCREMENT](https://dev.mysql.com/doc/refman/8.4/en/innodb-auto-increment-handling.html)
  - [ ] **分布式系统进阶｜Raft ReadIndex与线性读**（X33）— 速览：领导者需确认仍处于当前任期和多数派可达，才能在不追加每次读日志的情况下安全读取；口述：①旧Leader为何会读旧？②配置读取如何降低日志写入？；深挖：[etcd API Guarantees](https://etcd.io/docs/v3.5/learning/api_guarantees/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 17）：C17 / L17 / N17 / S17 / A17 / D17 / X17；第2组（Day 1）：C01 / L01 / N01 / S01 / A01 / D01 / X01。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：图搜索与最短路，4题）**：1. [127 Word Ladder](https://leetcode.cn/problems/word-ladder/)（Hard）　2. [200 Number of Islands](https://leetcode.cn/problems/number-of-islands/)（Medium）　3. [417 Pacific Atlantic Water Flow](https://leetcode.cn/problems/pacific-atlantic-water-flow/)（Medium）　4. [743 Network Delay Time](https://leetcode.cn/problems/network-delay-time/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>冻结外部行为</td>
		<td>ContractSuite</td>
		<td>输入/响应黄金样本</td>
		<td>现有登录/会话消息 → 相同结果</td>
		<td>先保存成功、错误、超时和旧版本语料；敏感凭证用测试桩</td>
	</tr>
	<tr>
		<td>抽出逻辑边界</td>
		<td>AuthFacade / LobbyFacade</td>
		<td>值类型请求、结果和稳定错误域</td>
		<td>绑定身份+业务参数 → 结果</td>
		<td>先用进程内适配器跑原测试；不把 ConnectionContext 送下游</td>
	</tr>
	<tr>
		<td>建立进程入口</td>
		<td>auth_main / lobby_main</td>
		<td>启动配置、ready 状态</td>
		<td>端口+配置 → ready 或非零退出</td>
		<td>依赖未就绪不接受有副作用请求；错误配置不无限重启</td>
	</tr>
	<tr>
		<td>接入有界调用</td>
		<td>RpcClientAdapter</td>
		<td>pending 表、deadline、取消令牌</td>
		<td>请求+剩余预算 → 一次完成</td>
		<td>超时与响应争同一完成门；晚回包不再碰连接</td>
	</tr>
	<tr>
		<td>编排与契约</td>
		<td>ServiceHarness</td>
		<td>PID/端口/日志清单</td>
		<td>三进程 → 启停与重启证据</td>
		<td>按 readiness 而非 sleep 排序；固定版本组合与退避 jitter</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

正确的拆分顺序是先冻结契约，再替换调用介质。否则“登录仍成功”可能只是新服务绕过了旧校验。Gateway 继续拥有连接和其线程亲和数据，Auth 返回身份结论，Lobby 返回业务值；回包通过 Gateway 的 owner poster 投递。进程内 callback 不等于网络 RPC，callback 成功入队也不等于客户端收到响应。

每个远程调用至少区分未发出、已发送结果未知、收到明确业务拒绝、收到成功四种事实。总预算在入口取单调 deadline，每跳计算剩余值并扣除返回余量；跨进程不要直接传不同主机的 steady_clock time_point，而传协议支持的 deadline/剩余预算。避免 Gateway→Auth→Lobby→Gateway 的同步环，身份信息应随可信内部上下文传递。

替代方案是继续模块化单进程。它省去部署与网络故障成本，在当前规模完全可能更合适；本日拆分的理由应是独立发布/故障域需求，不能仅以“分布式更高级”为依据。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
onGatewayRequest(request):
  ctx = copyAuthenticatedIdentityAndBudget(request)
  if !downstreamLimiter.tryAcquire(): return UNAVAILABLE
  call = pending.insert(ctx.requestId, ctx.deadline)
  sendToAuth(ctx.valuesOnly)
  onCompletion(result):
    if call.finishOnce(result):
      gatewayOwnerPoster(replyWithCurrentBindingCheck(result))
```

本日主调用链（未来组件是待实现设计）：

```plain text
客户端 → Gateway handler → 有界 RPC client → Auth / Lobby → 值结果 → Gateway owner poster → 当前连接
```

失败时序与恢复：Auth 已提交认证结果后回包丢失，Gateway deadline 到期，再重试会得到第二次结果。认证读操作可按契约重试；创建会话必须携带幂等键。随后旧调用迟到，finishOnce 失败即丢弃；不得把旧 SessionBinding 写进已重连的新连接。

## E. 对照当前真实源码

- `services/gateway/app/main.cpp`：main 在同一可执行程序内创建 OnlineRegistry、MatchmakingService、RoomService
- `services/gateway/CMakeLists.txt`：arena_gateway 直接链接 arena_auth / arena_match / arena_room
- `services/lobby/README.md`：Lobby 仍是目标占位，不是独立可执行服务
- `services/gateway/src/net/ConnectionHost.cpp`：Mailbox::post 是现有回连接 owner 的受界限投递机制

实际源码节选，来自 services/gateway/app/main.cpp 第 413 行附近；以符号为长期定位入口：

```c++
                );
                matcher = std::make_shared<MatchmakingService>(
                    online,
                    [](arena::domain::PlayerId)
                        -> std::optional<std::uint32_t>
                    {
                        // Every player starts with a provisional
                        // server rating until a persistent rating
                        // adapter is configured.
                        return 1500;
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'AuthSessionTest|OnlineRegistryTest|ConnectionContext' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>正常</td>
		<td>保存旧客户端字节输入，分别跑前后端</td>
		<td>消息 ID、错误语义及最终身份一致</td>
	</tr>
	<tr>
		<td>超时</td>
		<td>下游接收后不回应</td>
		<td>总时间≤入口预算，pending/permit 释放一次</td>
	</tr>
	<tr>
		<td>重启</td>
		<td>Auth、Lobby、Gateway 各 30 次</td>
		<td>其余进程不 crash，无 FD 增长</td>
	</tr>
	<tr>
		<td>版本不兼容</td>
		<td>旧 schema 向新服务发送冻结语料</td>
		<td>明确拒绝或兼容，不产生误认证</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 33。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	Gateway/Auth/Lobby 各独立重启 30 次；其余进程 0 crash；故障 1 秒内快速失败；客户端成功率≥99.9%；契约测试覆盖正常/超时/错误/版本不兼容。
</callout>

- [ ] **验收工具**：Docker Compose；toxiproxy；OpenTelemetry；Prometheus；pstree/ss；gdb core；contract tests。
- [ ] **高风险问题**：启动顺序依赖；同步 RPC 环导致分布式死锁；重启连接风暴；错误码丢失；僵尸连接/FD 泄漏；旧新协议不兼容。
- [ ] **诊断 SOP**：先画请求等待图→trace 找互等 span→ss/lsof 查连接增长→按错误码定位边界→断开同步环或异步化→加入指数退避+jitter→反复重启复验。
- [ ] **故障注入**：同时重启两个服务；制造 Gateway→Auth→Lobby→Gateway 环；协议降一版；让 DNS/连接建立延迟。
- [ ] **必须保存的证据**：保存 90 次重启结果、trace 等待图、FD/连接曲线、契约测试报告和恢复时间。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么进程内回调被取消不能证明下游没有执行？
2. 当前 main 把哪三个业务组件直接创建在 Gateway 内？
3. 跨线程回复为何传值和 poster，而不捕获 ConnectionContext 指针？
4. 如果 Auth 与 Lobby 同时重启，你会给哪一层重试预算？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：给一个进程内只读身份查询写契约 fixture，输入非法、超时、未知版本均得到稳定错误。扩展练习：设计 Auth 进程适配器，约束最多 64 inflight、等待队列 128、每请求只完成一次；先用 fake transport 验证断连和晚回包，再接真实 RPC。不要在未建立凭证安全边界时公开监听。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>Gateway/Auth 模块边界</td>
		<td>部分实现</td>
		<td>已有 arena_auth 库和 LoginHandler；仍被同一 gateway 链接</td>
	</tr>
	<tr>
		<td>Gateway/Auth/Lobby 三独立进程</td>
		<td>尚未实现</td>
		<td>Lobby README 占位；没有三服务独立启动编排</td>
	</tr>
	<tr>
		<td>请求 deadline / 回 owner 机制</td>
		<td>部分实现</td>
		<td>当前 RequestDispatcher 和 Host poster 可借鉴；不是服务间 RPC</td>
	</tr>
	<tr>
		<td>90 次重启与契约量化报告</td>
		<td>无法确认</td>
		<td>未取得对应完整演练产物</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
