<table-of-contents />


计划日期：2026-11-23；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day50](Day50.md) · [Day52](Day52.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：实现 snapshot id、delta、ack、基线失效回退 full snapshot。

交付判据：乱序/丢包模拟下最终收敛；重连不依赖无限历史；大小有上限。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Snapshot是完整权威状态，delta是相对某个已确认基线的变化。delta必须显式带base_id与target_id；ack表示客户端已成功应用并保存该基线，不是“服务器把字节交给send”。TCP本身有序可靠，乱序/丢包应在应用fake transport或未来不同传输层建模，不能把TCP网络重传误当成消息丢失。

重连后连接epoch、actor incarnation、成员epoch与snapshot id共同决定消息是否属于当前世界。客户端不能用晚到旧full覆盖新状态。有限历史意味着断线过久时全量回退，而不是保存无限delta链。

原计划底层阅读：[Proto3 Guide](https://protobuf.dev/programming-guides/proto3/) + [Protobuf Arena Guide](https://protobuf.dev/reference/cpp/arenas/)：版本、基线、生命周期。

原计划成熟源码阅读：[GameNetworkingSockets connections.cpp](https://github.com/ValveSoftware/GameNetworkingSockets/blob/master/src/steamnetworkingsockets/clientlib/steamnetworkingsockets_connections.cpp)：只读确认/丢包/重传所需状态，映射到同步协议。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜atomic shared_ptr**（C51）— 速览：atomic<shared_ptr> 原子化指针发布与引用计数相关操作，适合读多写少的不可变快照；口述：①原子更新与对象本身线程安全有何区别？②ArenaServer 怎样无锁替换路由快照？；深挖：[cppreference atomic shared_ptr](https://en.cppreference.com/w/cpp/memory/shared_ptr/atomic2.html)
  - [ ] ⭐ **事件IO｜套接字时间戳**（L51）— 速览：SO_TIMESTAMP 系列通过控制消息返回内核接收或发送时间戳，可减少用户态调度延迟对测量的污染；口述：①SCM_TIMESTAMP 与用户态 clock_gettime 的测量点有何不同？②ArenaServer 如何测量入站包进入内核到处理的排队时间？；深挖：[socket(7)](https://man7.org/linux/man-pages/man7/socket.7.html)
  - [ ] **网络｜Socket 时间戳与延迟分解**（N51）— 速览：内核 socket 时间戳能减少用户态调度抖动对收包时刻的污染；软硬件时间戳精度和时钟域不同，测量前必须明确位置与同步方式；口述：①应用 `steady_clock` 打点与内核收包时间有什么差异？②ArenaServer 如何分解客户端到 Gateway 的网络、排队和业务处理延迟？；深挖：[Linux networking timestamping](https://docs.kernel.org/networking/timestamping.html)
  - [ ] **体系结构/系统｜结构化日志与事件模式**（S51）— 速览：结构化日志把稳定字段与人类文本分离，便于查询和关联；日志级别、采样、敏感字段脱敏与 schema 演进应在设计时确定；口述：①为什么 player_id 适合日志字段却不适合 Prometheus label？②ArenaServer 如何用 request_id、session_epoch 和 room_id 串联一次失败加入房间？；深挖：[OpenTelemetry Logs Data Model](https://opentelemetry.io/docs/specs/otel/logs/data-model/)
  - [ ] **算法与数据结构｜分治复杂度**（A51）— 速览：主定理比较子问题总规模与合并成本，但不适用于所有非均匀递归；口述：①T(n)=2T(n/2)+n是多少？②并行聚合战报何时值得分治？；深挖：[MIT Master Theorem](https://ocw.mit.edu/courses/6-046j-design-and-analysis-of-algorithms-spring-2015/resources/lecture-1-course-overview-interval-scheduling/)
  - [ ] **数据库｜唯一约束与幂等**（D51）— 速览：唯一键把去重不变量放到原子写路径，可配合INSERT冲突处理实现幂等；口述：①先查后插为何有竞态？②领奖请求幂等键怎样设计？；深挖：[MySQL UNIQUE Index](https://dev.mysql.com/doc/refman/8.4/en/create-index.html)
  - [ ] **分布式系统进阶｜尾延迟**（X51）— 速览：扇出请求的总体延迟由最慢分支主导，排队和共享资源放大长尾；口述：①为何平均值无用？②大厅聚合如何设分支deadline？；深挖：[The Tail at Scale](https://research.google/pubs/the-tail-at-scale/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 35）：C35 / L35 / N35 / S35 / A35 / D35 / X35；第2组（Day 19）：C19 / L19 / N19 / S19 / A19 / D19 / X19；第3组（Day 3）：C03 / L03 / N03 / S03 / A03 / D03 / X03。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：回溯与搜索剪枝，4题）**：1. [39 Combination Sum](https://leetcode.cn/problems/combination-sum/)（Medium）　2. [46 Permutations](https://leetcode.cn/problems/permutations/)（Medium）　3. [79 Word Search](https://leetcode.cn/problems/word-search/)（Medium）　4. [212 Word Search II](https://leetcode.cn/problems/word-search-ii/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>定义同步身份</td>
		<td>SyncSnapshotId</td>
		<td>room/routeEpoch/incarnation/tick</td>
		<td>权威状态 → 唯一版本</td>
		<td>不要只用tick；actor重建tick会从0开始</td>
	</tr>
	<tr>
		<td>构建有限基线</td>
		<td>ClientSyncState</td>
		<td>已ack基线、有限snapshot ring</td>
		<td>client ack → 保留/释放</td>
		<td>总字节/数量/时间三界限；max历史与reconnect契约匹配</td>
	</tr>
	<tr>
		<td>生成可自证delta</td>
		<td>DeltaCodec</td>
		<td>base_id/target_id/changes/deletes</td>
		<td>base+target → delta</td>
		<td>更新/删除均显式；缺base拒应用</td>
	</tr>
	<tr>
		<td>客户端提交与ack</td>
		<td>ClientReplica::apply</td>
		<td>当前snapshot与checksum</td>
		<td>full/delta → 新状态+ack</td>
		<td>先验证后原子替换；旧target不倒退</td>
	</tr>
	<tr>
		<td>失效恢复</td>
		<td>ResyncProtocol</td>
		<td>resync reason、deadline、full快照</td>
		<td>missing base → full</td>
		<td>≤2RTT回退；重连清旧ack并重取当前fence</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前RoomHandler对snapshot请求和input响应都编码完整RoomSnapshot，包含incarnation、tick、checksum、checksum_version、position_limit与成员last_seq。它是poll/ACK基础，不存在delta、baseline ack或客户端缓存协议。RoomActor replayLog保留200ticks与rolling checkpoint，目的为内部确定性回放，不是按每客户端ack维护的同步历史，不能直接把它称delta缓存。

设计delta时固定基线为已ack快照，而非最近“发送”快照：发送成功只意味着进入transport队列，客户端可能断线未应用。若基线过期，服务器发送full并标明reset；客户端只接受属于当前incarnation且target不倒退的快照。ACK自身可重复，去重不得造成无限重发；uint64耗尽时应重建同步代数，避免普通比较跨wrap失效。

delta可降低稳定场景带宽，但小房间或大量变化时full更简单且可能更便宜。设阈值delta太大就full，并限制每客户端保留的bytes。客户端checksum对比需要与服务端同一明确编码规则，不能raw struct hash。替代方案固定频率full，状态简单、恢复强，代价是带宽；应以实测证明delta值得引入。

待实现baseline失效恢复：

```mermaid
sequenceDiagram
    participant S as Server
    participant C as Client replica
    S->>C: Full 10
    C-->>S: Ack applied 10
    S--xC: Delta base10 target11
    S->>C: Delta base11 target12
    C-->>S: Missing baseline 11
    S->>C: Full 12 reset
    C-->>S: Ack applied 12
    S->>C: Late Full 9
    C->>C: Reject regression
```

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
onSync(client, current):
  base = cache.find(client.lastAppliedAck)
  if base.missing or base.incarnation != current.incarnation:
    sendFull(current, resetBaseline=true)
  else:
    sendDelta(base.id, current.id, boundedDiff(base,current))
onClientDelta(delta):
  if local.id != delta.baseId: requestFull()
  elif targetIsCurrentOrNewerAndSameWorld():
    validateThenCommit(delta); ackApplied(targetId)
  else: ignoreOldMessage()
```

本日主调用链（未来组件是待实现设计）：

```plain text
RoomActor commit → owning Snapshot → per-client已ack基线 → bounded delta/full → 客户端原子应用 → checksum → ack → 释放旧基线
```

失败时序与恢复：delta 10→11丢失，服务器误以“已发11”为基线发送11→12。客户端只有10，必须检测base mismatch并发resync；服务器发full12，随后晚到full9不得覆盖12。重连换incarnation时清旧基线，不能仅比较tick大小。

## E. 对照当前真实源码

- `services/gateway/src/net/RoomHandler.cpp`：encodeSnapshot与输入响应当前均携完整状态
- `services/room/include/room/RoomActor.h`：Snapshot、ReplayLog、rolling checkpoint界限
- `shared/proto/envelope.proto`：RoomSnapshot含checksum版本和fence；无delta/ack消息
- `tests/room/RoomIntegrationTest.py`：现有full snapshot/input/fence链

实际源码节选，来自 services/gateway/src/net/RoomHandler.cpp 第 22 行附近；以符号为长期定位入口：

```c++
)
{
    response.set_room_id(snapshot.roomId.value());
    response.set_incarnation(snapshot.incarnation);
    response.set_tick(snapshot.tick);
    response.set_checksum(snapshot.checksum);
    response.set_checksum_version(
        service::room::RoomActor::checksumVersion
    );
    response.set_position_limit(positionLimit);
    for (const auto& player : snapshot.players)
    {
        auto* member = response.add_players();
        member->set_player_id(player.member.playerId.value());
        member->set_session_id(player.member.sessionId.value());
        member->set_member_epoch(player.member.epoch);
        member->set_x(player.x);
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
		<td>full基线</td>
		<td>首次连接/清空缓存</td>
		<td>完整状态与checksum一致</td>
	</tr>
	<tr>
		<td>delta缺口</td>
		<td>fake消息层5%丢、10%乱序、300ms</td>
		<td>1000客户端100%最终收敛，≤2RTTfull回退</td>
	</tr>
	<tr>
		<td>旧状态</td>
		<td>延迟旧full和旧incarnation</td>
		<td>不倒退、不跨actor应用</td>
	</tr>
	<tr>
		<td>缓存资源</td>
		<td>断线10分钟后重连</td>
		<td>有限历史/字节，full恢复而非无限保留</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 51。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	5% 丢包+10% 乱序+300 ms 延迟下 1000 客户端最终 100% 收敛；delta 丢失后≤2 个 RTT 回退全量；重连不保留无限历史；单快照/缓存大小有硬上限。
</callout>

- [ ] **验收工具**：tc netem；toxiproxy；Wireshark/tshark；property test；checksum；Prometheus snapshot_bytes/resync；ASan。
- [ ] **高风险问题**：基线失效未检测；ack 回绕；delta 链无限增长；旧 snapshot 覆盖新状态；buffer 生命周期 UAF；重传死循环。
- [ ] **诊断 SOP**：抓包按 snapshot_id/ack 排序→找首个缺口→比较客户端/服务端 checksum→检查回退触发→看历史缓存上界→ASan 查 buffer owner→固定网络 seed 回归。
- [ ] **故障注入**：丢关键 delta、延迟旧 full snapshot、重复 ack、序号回绕、断线 10 分钟后重连。
- [ ] **必须保存的证据**：保存 pcap、收敛时间分布、checksum、缓存内存曲线、协议时序图和固定 seed 测试。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 当前RoomActor replay历史为何不是客户端delta基线缓存？
2. ack应该在收到、解析还是提交快照后发出？
3. 为什么snapshot id不能只有tick？
4. TCP上如何准确解释应用层乱序/丢包测试？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：写不联网ClientReplica模型，只支持full和base/target delta，测试缺口、旧full、重复ack。扩展练习：基于真实RoomSnapshot字段设计有界baseline ring与resync消息，验收不同incarnation绝不混用、缓存硬上限和断线过期full回退；新增协议字段/消息需兼容测试。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>完整RoomSnapshot / fence / checksum</td>
		<td>已实现且有证据</td>
		<td>RoomHandler、protobuf、RoomActor</td>
	</tr>
	<tr>
		<td>有限内部replay历史</td>
		<td>已实现且有证据</td>
		<td>historyTicks+rolling checkpoint；用途与客户端同步不同</td>
	</tr>
	<tr>
		<td>delta / ack / baseline失效协议</td>
		<td>尚未实现</td>
		<td>当前完整快照响应</td>
	</tr>
	<tr>
		<td>1000客户端网络收敛与2RTT</td>
		<td>无法确认</td>
		<td>缺对应同步协议和实验</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
