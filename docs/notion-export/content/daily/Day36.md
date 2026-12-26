<table-of-contents />


计划日期：2026-11-08；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day35](Day35.md) · [Day37](Day37.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：编排多进程；演练 kill -9、重启、路由刷新、Room 恢复；补 runbook。

交付判据：任一非存储进程可独立重启；旧路由自动失效；演练时间线完整。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Supervisor 管的是进程生命周期，不是业务恢复正确性。crash 后拉起新 PID 并不证明 Room 状态已恢复；ready 必须在恢复、不变量检查、路由登记之后。故障检测可能误判，旧进程还活着时不能单靠重启获得新写权。

重启预算限制一段时间内的次数；指数退避加 jitter 把同步连接风暴打散。幂等恢复同时需要稳定事件 ID 与状态版本。SIGKILL 无清理机会，因此不能把正确性建立在析构、退出日志或 SIGTERM drain 必定执行上。

原计划底层阅读：故障域、split brain 风险、epoch 与幂等组合。

原计划成熟源码阅读：[Skynet service_mgr.lua](https://github.com/cloudwu/skynet/blob/master/service/service_mgr.lua) + [etcd raft.go](https://github.com/etcd-io/raft/blob/main/raft.go)：对照服务恢复和旧 owner 拒绝；打 v0.5 tag。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] ⭐ **容器｜deque 分段存储与失效规则**（C36）— 速览：deque 支持两端常数复杂度扩展但不保证整体连续，其插入删除的引用与迭代器失效规则不同于 vector；口述：①deque 为什么不能转换为 span？②ArenaServer 任务队列选择 deque 时应关注哪些局部性成本？；深挖：[cppreference deque](https://en.cppreference.com/w/cpp/container/deque.html)
  - [ ] **文件系统｜稀疏文件与打洞**（L36）— 速览：fallocate 可预分配空间或对支持的文件系统打洞，操作模式决定文件大小、数据与块映射变化；口述：①PUNCH_HOLE 为什么通常配合 KEEP_SIZE？②ArenaServer 录像归档如何回收已消费区段？；深挖：[fallocate(2)](https://man7.org/linux/man-pages/man2/fallocate.2.html)
  - [ ] **网络｜TCP Window Scale 与 Timestamp 选项**（N36）— 速览：Window Scale 让接收窗口超过 16 位字段上限以利用高带宽时延积链路，Timestamp 可改进 RTT 测量并辅助 PAWS 拒绝旧重复段；两项在握手时协商且连接中不可随意改变；口述：①为什么长肥网络只增大 socket buffer 而未协商 window scale 仍可能吃不满带宽？②ArenaServer 跨洲链路如何用 BDP、窗口缩放和 timestamp 指标解释吞吐上限？；深挖：[RFC 7323 — TCP Extensions for High Performance](https://www.rfc-editor.org/rfc/rfc7323.html)
  - [ ] **体系结构/系统｜Work Stealing 与任务调度**（S36）— 速览：work stealing 让空闲 worker 从其他队列窃取任务，能平衡不规则计算；任务粒度过细、数据局部性丢失和跨 NUMA 窃取会抵消收益；口述：①为何常由 owner 从一端操作、stealer 从另一端窃取？②ArenaServer 房间 tick 能否被任意窃取，怎样维护房间串行性？；深挖：[Cilk Work-Stealing Scheduler paper](https://supertech.csail.mit.edu/papers/steal.pdf)
  - [ ] **算法与数据结构｜KMP字符串匹配**（A36）— 速览：失败函数复用已知前后缀，使匹配最坏O(n+m)；口述：①next数组表达什么不变量？②敏感词扫描何时需要多模式算法替代？；深挖：[NIST KMP](https://xlinux.nist.gov/dads/HTML/knuthMorrisPratt.html)
  - [ ] **数据库｜降序索引**（D36）— 速览：索引列可独立指定ASC/DESC，使混合方向ORDER BY避免额外排序；口述：①反向扫描为何不能覆盖所有混合方向？②同分按时间倒序的榜单如何建索引？；深挖：[MySQL Descending Indexes](https://dev.mysql.com/doc/refman/8.4/en/descending-indexes.html)
  - [ ] **分布式系统进阶｜Event Sourcing**（X36）— 速览：以不可变事件序列作为事实源并重建状态，要求事件演进、快照和副作用重放策略；口述：①事件与当前状态谁是事实源？②战局回放如何做版本兼容？；深挖：[Azure Event Sourcing](https://learn.microsoft.com/en-us/azure/architecture/patterns/event-sourcing)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 20）：C20 / L20 / N20 / S20 / A20 / D20 / X20；第2组（Day 4）：C04 / L04 / N04 / S04 / A04 / D04 / X04。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：二分查找与答案二分，4题）**：1. [33 Search in Rotated Sorted Array](https://leetcode.cn/problems/search-in-rotated-sorted-array/)（Medium）　2. [74 Search a 2D Matrix](https://leetcode.cn/problems/search-a-2d-matrix/)（Medium）　3. [154 Find Minimum in Rotated Array II](https://leetcode.cn/problems/find-minimum-in-rotated-sorted-array-ii/)（Hard）　4. [410 Split Array Largest Sum](https://leetcode.cn/problems/split-array-largest-sum/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>写进程清单</td>
		<td>SupervisorManifest</td>
		<td>可执行文件、依赖、ready 探针</td>
		<td>配置 → 期望进程集合</td>
		<td>先区分存活、就绪、业务恢复，不以端口开放替代 ready</td>
	</tr>
	<tr>
		<td>封装重启策略</td>
		<td>RestartBudget</td>
		<td>时间窗口、次数、退避</td>
		<td>exit → 延迟启动或停止</td>
		<td>1 分钟>5 次视为风暴，配置错误需人工可诊断</td>
	</tr>
	<tr>
		<td>定义恢复事务</td>
		<td>RecoveryCoordinator</td>
		<td>checkpoint、event cursor、epoch</td>
		<td>新实例 → recovered</td>
		<td>未通过校验不能发布 route；重复恢复不重复结算</td>
	</tr>
	<tr>
		<td>路由租期与废除</td>
		<td>RouteRefreshLoop</td>
		<td>owner generation / expiry</td>
		<td>旧 route → expired / 新 route</td>
		<td>TTL 不是写授权；旧 owner 仍需 fencing</td>
	</tr>
	<tr>
		<td>自动化演练</td>
		<td>ChaosHarness</td>
		<td>每次 seed、PID、注入/ready 时间</td>
		<td>100 次 kill → 报告</td>
		<td>仅隔离测试环境；清理注入并保存失败现场</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

恢复路径应是 crash→detect→restart→recover→ready→route refresh，而不是 restart 后立即把所有流量发给新进程。每个阶段记录单调间隔与统一事件 ID，才能区分“supervisor 太慢”和“恢复太慢”。依赖不可用时只重启失败进程可能无限循环，应根据错误分类等待依赖或进入 Failed，不把健康进程也拖入全量重启。

Room 本地 replayLog 可以重建有界 tick 历史，但日志目前在进程内，kill -9 会一起消失。要恢复，需先实现持久 checkpoint 和连续事件的写入顺序，并为副作用设置幂等键。快照写到一半时采用版本/校验和与原子发布；不要只保存最后一份可能撕裂的文件。

旧 route 在 30 秒内失效属于发现/缓存收敛要求；新 owner 写权必须更强，不能在 route TTL 到期前后留下双写窗口。systemd、supervisord、容器 restart 都能拉起进程，选择应由运行环境决定，而非在应用代码里 fork 无限自重启。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
onExit(process, code):
  recordCrash(code, buildId)
  if !budget.allow(now): markFailed(); return
  waitBackoffWithJitter()
  child = spawn(config)
  child.restoreAndValidate()
  child.acquireNewOwnerEpoch()
  publishReadyAndRoute(child)
  expireOldRoute()
```

本日主调用链（未来组件是待实现设计）：

```plain text
故障注入 → 进程退出 → supervisor 检测 → 有界退避 → 启动 → 状态恢复 → epoch 授权 → ready → route 收敛
```

失败时序与恢复：错误配置每次启动都退出，若无限立即重启会刷爆日志并产生连接风暴。达到预算后保持 Failed 并保留第一条根因。另一个故障是恢复提交成功、ready 前 crash；下次恢复仍以同一事件 ID 重做，必须不重复资产副作用。

## E. 对照当前真实源码

- `services/gateway/app/main.cpp`：当前只有 ArenaServer 进程的启动/信号退出入口
- `services/room/src/RoomActor.cpp`：有界 replay 可作为恢复核心，但未持久化
- `services/storage/README.md`：无 Storage 实现，不能声称已具备故障后资产恢复
- `tests/gateway/net/ChaosRun.py`：已有 gateway chaos 脚本；不等价本日多进程 supervisor

实际源码节选，来自 services/gateway/app/main.cpp 第 178 行附近；以符号为长期定位入口：

```c++
private:
    void consumeSignals()
    {
        signalfd_siginfo info{};
        for (;;)
        {
            const auto count = ::read(
                m_fd.get(),
                &info,
                sizeof(info)
            );
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'RoomActorTest|MessageDrainTransport|TcpServerTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>正常重启</td>
		<td>独立进程起停并保留身份</td>
		<td>ready 前不服务，其他进程不 crash</td>
	</tr>
	<tr>
		<td>永久错误</td>
		<td>提供无效配置反复退出</td>
		<td>预算触发，1 分钟≤5 次启动尝试</td>
	</tr>
	<tr>
		<td>重复恢复</td>
		<td>恢复提交后、ready 前故障</td>
		<td>状态和副作用不重复</td>
	</tr>
	<tr>
		<td>route 僵尸</td>
		<td>冻结更新后 kill 旧 owner</td>
		<td>30 秒内 route 失效，写权无重叠</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 36。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	任一非存储进程 kill -9 后 10 秒内恢复；旧 route 30 秒内全部失效；连续 100 次随机 kill 无资产差异；supervisor 不出现 1 分钟>5 次重启风暴。
</callout>

- [ ] **验收工具**：systemd/supervisord 或 Docker restart；chaos script；Prometheus；OpenTelemetry；journalctl；ss/lsof；core dump。
- [ ] **高风险问题**：重启循环；依赖未就绪即拉起；僵尸 route；恢复任务重复执行；PID1 信号问题；日志刷爆磁盘。
- [ ] **诊断 SOP**：按时间线核对 crash→detect→restart→ready→route refresh→看 exit code/core→检查重启预算与退避→核对状态恢复幂等→清除旧 route→再跑随机 kill。
- [ ] **故障注入**：kill -9 各进程；让配置永久错误触发 crash loop；磁盘只读；route 更新延迟；同时杀 Gateway+Room。
- [ ] **必须保存的证据**：保存 100 次 chaos 结果、恢复时间分布、重启预算日志、旧 route 指标和 runbook。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么 SIGKILL 测试不能依赖析构函数？
2. 当前 RoomActor replayLog 为什么不能证明持久恢复？
3. route TTL 与 epoch fencing 分别解决什么？
4. 你会如何把 10 秒恢复时间拆成可定位的阶段？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：用假进程状态写 supervisor FSM，输入退出码、ready、timeout，输出重启动作，测试 1 分钟第六次重启被拦。扩展练习：设计恢复 manifest，含 build/schema/checkpoint hash/event cursor/owner epoch，并用提交后崩溃用例证明重复恢复安全；没有持久存储前只称模型测试。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>单进程信号处理 / 退出</td>
		<td>已实现且有证据</td>
		<td>main 的 EpollShutdown 与 Asio signal_set</td>
	</tr>
	<tr>
		<td>本地 deterministic replay</td>
		<td>已实现且有证据</td>
		<td>RoomActor::replay，内存日志</td>
	</tr>
	<tr>
		<td>supervisor / 多进程恢复 / route refresh</td>
		<td>尚未实现</td>
		<td>当前无上述编排及持久路由</td>
	</tr>
	<tr>
		<td>v0.5 演练和 tag</td>
		<td>无法确认</td>
		<td>不以原计划文字推导标签或 100 次故障结果</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
