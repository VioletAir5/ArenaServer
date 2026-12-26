<table-of-contents />


计划日期：2026-11-06；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day33](Day33.md) · [Day35](Day35.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：实现 consistent hash/显式 route、owner epoch、Prepare→Freeze→Transfer→Commit。

交付判据：旧 epoch 消息被拒；迁移期间输入不丢不重；失败可回滚。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

一致性哈希只帮助减少节点变更后的 key 重映射，不能授予修改 Room 的权力。路由 epoch 是单写者授权版本（fencing token），与 TCP 连接号、登录 session epoch、RoomActor incarnation、成员 membership epoch 都不是同一维度。

迁移是分布式状态机。Freeze 必须定义输入截止点；Transfer 必须包含之后重放所需的完整状态与去重元数据；Commit 必须有唯一可恢复的决策点。仅复制玩家坐标会丢失 last_seq 和 membership，随后重试会被再次应用。

原计划底层阅读：[etcd Raft README](https://github.com/etcd-io/raft)：只学习 term/epoch 与旧消息拒绝，不实现共识。

原计划成熟源码阅读：[etcd raft.go](https://github.com/etcd-io/raft/blob/main/raft.go)：读 Step 对旧 term 的处理并写 route 不变量。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **错误处理｜错误码类别与 error_condition**（C34）— 速览：error_code 保存具体错误域和值，error_condition 用于可移植条件匹配，category 决定解释和等价关系；口述：①error_code 与 error_condition 如何比较？②ArenaServer 如何统一系统错误与协议错误而不丢失原始码？；深挖：[cppreference error_code](https://en.cppreference.com/w/cpp/error/error_code.html)
  - [ ] **文件系统｜文件描述符复制与范围操作**（L34）— 速览：dup3 可原子设置 CLOEXEC，close_range 可批量关闭或标记描述符，适合进程启动边界收敛 fd 集合；口述：①dup2 与 dup3 的错误语义有何差别？②ArenaServer 启动子进程前怎样避免遍历超大 fd 表？；深挖：[close_range(2)](https://man7.org/linux/man-pages/man2/close_range.2.html)
  - [ ] **网络｜ECN 显式拥塞通知**（N34）— 速览：ECN 允许支持的网络设备标记拥塞而非必须丢包，端点据此降低发送速率；它需要路径与双方协议栈协同，不能消除所有队列和丢包；口述：①ECT、CE、ECE、CWR 大致如何协作？②ArenaServer 数据中心内启用 ECN 前应观察哪些交换机与主机指标？；深挖：[RFC 3168 — Explicit Congestion Notification](https://www.rfc-editor.org/rfc/rfc3168.html)
  - [ ] **体系结构/系统｜PGO、采样剖析与代码布局优化**（S34）— 速览：Profile-Guided Optimization 用代表性运行数据指导内联、分支布局和热点函数放置；训练流量偏离生产会固化错误假设，因此必须保留无 PGO 基线并验证二进制体积与尾延迟；口述：①instrumentation PGO 与 sample PGO 的数据来源和扰动有何差异？②ArenaServer 应选择哪些登录、匹配和房间 tick 场景训练 profile，如何防止只优化平均吞吐却恶化 P99？；深挖：[Clang Users Manual — Profile Guided Optimization](https://clang.llvm.org/docs/UsersManual.html#profile-guided-optimization)
  - [ ] **算法与数据结构｜滚动哈希**（A34）— 速览：多项式前缀哈希可O(1)比较等长子串，但碰撞要求双哈希或最终字节校验；口述：①如何删除窗口首字符贡献？②协议去重为何不能只信哈希？；深挖：[Rabin-Karp Paper](https://doi.org/10.1147/rd.312.0249)
  - [ ] ⭐ **数据库｜Online DDL**（D34）— 速览：ALGORITHM与LOCK决定是否重建表及阻塞读写，在线不等于零成本；口述：①INSTANT/INPLACE/COPY区别？②高峰期加列前验证什么？；深挖：[InnoDB Online DDL](https://dev.mysql.com/doc/refman/8.4/en/innodb-online-ddl-operations.html)
  - [ ] **分布式系统进阶｜临时节点与会话失效**（X34）— 速览：临时节点绑定会话而非TCP瞬时状态，会话过期后才删除并触发观察通知；口述：①短暂断连为何不立即摘除？②Lobby注册如何处理会话重建？；深挖：[ZooKeeper Programmer Guide](https://zookeeper.apache.org/doc/current/zookeeperProgrammers.html)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 18）：C18 / L18 / N18 / S18 / A18 / D18 / X18；第2组（Day 2）：C02 / L02 / N02 / S02 / A02 / D02 / X02。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：拓扑排序与并查集，4题）**：1. [207 Course Schedule](https://leetcode.cn/problems/course-schedule/)（Medium）　2. [802 Find Eventual Safe States](https://leetcode.cn/problems/find-eventual-safe-states/)（Medium）　3. [721 Accounts Merge](https://leetcode.cn/problems/accounts-merge/)（Medium）　4. [1202 Smallest String With Swaps](https://leetcode.cn/problems/smallest-string-with-swaps/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>定义权威路由</td>
		<td>RouteStore::compareAndSwap</td>
		<td>room → owner/epoch/phase</td>
		<td>期望旧路由 → 新路由或冲突</td>
		<td>先写 single-writer 不变量；哈希结果只是初始建议</td>
	</tr>
	<tr>
		<td>准备目标</td>
		<td>MigrationCoordinator::prepare</td>
		<td>migration_id、资源 reservation</td>
		<td>Room+目标 → 可接收证明</td>
		<td>同一 migration_id 重试幂等；超时释放 reservation</td>
	</tr>
	<tr>
		<td>冻结输入</td>
		<td>RoomOwner::freeze</td>
		<td>cutoff_seq / tick 与有限缓冲</td>
		<td>正常 owner → Frozen</td>
		<td>先禁止旧 owner commit，再导出快照；满缓冲明确拒绝重试</td>
	</tr>
	<tr>
		<td>传输与验证</td>
		<td>TransferImage::validate</td>
		<td>配置、快照、sequence、checksum</td>
		<td>带版本镜像 → Prepared target</td>
		<td>限制大小并校验完整性；目标尚无写权</td>
	</tr>
	<tr>
		<td>唯一提交与补偿</td>
		<td>RouteStore::commit</td>
		<td>epoch+1、决策日志</td>
		<td>Prepared → Active 新 owner</td>
		<td>CAS 成功是切换点；Commit 后禁止回滚旧 owner</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

迁移安全来自“谁能提交”的单一判据，不来自“我认为另一个节点已停”。旧 owner 网络分区后仍运行，只有所有写入口检查权威 epoch 或受保证的租约，才能 fencing。若下游持久层不验证 token，旧 owner 的晚到结算仍可能污染资产。当前代码的 process-local incarnation 只能防同进程 actor 替换；进程重启后该计数不能充当全局 epoch。

Prepare 阶段可撤销；Freeze 后先保存 checkpoint、连续 tick 和末序号，缓存后续输入且设容量上限；Transfer 只构造不可写目标；Commit 原子更新权威 route，目标才开始处理。Commit 前失败可在确认目标无权后恢复旧 owner；Commit 后失败只能让新 epoch 接管，不能“回滚”出第二个写者。

可选的显式 route 表比一致性哈希更容易表达热点迁移，代价是持久协调与缓存失效。使用哈希作为默认分片、显式表记录迁移覆盖项是一种方案，但必须有实际一致性存储才能声称抗分区，不能用普通内存 map 冒充共识。

状态图为待实现迁移模型；Commit后的恢复只能继续新epoch，不能复活旧owner：

```mermaid
stateDiagram-v2
    [*] --> ActiveOld
    ActiveOld --> Prepare
    Prepare --> Freeze
    Freeze --> Transfer
    Transfer --> Commit
    Commit --> ActiveNew
    Prepare --> ActiveOld: 目标未获写权时撤销
    Freeze --> ActiveOld: 确认未Commit后恢复
    Transfer --> ActiveOld: 确认未Commit后恢复
    Commit --> Reconcile: 结果未知
    Reconcile --> ActiveNew: 读取持久决策
```

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
prepare(id, oldEpoch, target)
freezeOldOwnerAtTick(T)
image = {state, config, T, dedupState, checksum}
target.loadReadOnly(image)
if route.CAS(owner=old, epoch=E, newOwner=target, epoch=E+1):
  target.activate(E+1); old.retire()
else:
  reconcileDecisionBeforeAnyResume()
```

本日主调用链（未来组件是待实现设计）：

```plain text
route lookup → Prepare → 旧 owner Freeze → 有界 Transfer → checksum verify → route CAS Commit → 新 owner 激活 → 旧 owner 退役
```

失败时序与恢复：路由 Commit 已成功但 coordinator 未收到 ACK 后崩溃。重启必须读持久决策；发现 epoch 已 E+1 就重发激活/退役，不能恢复 E。延迟的 E 输入在新 owner 被拒，客户端刷新 route 后以同一输入 ID 重试，由迁移的去重状态判断。

## E. 对照当前真实源码

- `services/room/include/room/RoomActor.h`：Member / Snapshot / ReplayLog 明确区分 incarnation 和 membership epoch
- `services/gateway/src/net/RoomService.cpp`：authorize 与 stepRoom 校验 SessionBinding、roomEpoch 和 incarnation
- `services/room/src/RoomActor.cpp`：RoomActor::replay 校验每 tick checksum；仅本地重放
- `services/room/README.md`：结合真实组件核对 Room 当前部署边界

实际源码节选，来自 services/gateway/src/net/RoomService.cpp 第 304 行附近；以符号为长期定位入口：

```c++
                        batch[index].error =
                            batch[index].snapshotComplete
                                ? arena::protocol::ERR_UNAVAILABLE
                                : arena::protocol::
                                      ERR_BUSINESS_FAILURE;
                return;
            }
        }
        std::vector<service::room::Member> members;
        members.reserve(roster.size());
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
		<td>正常迁移</td>
		<td>1000 Room 在每个 phase 记录 history</td>
		<td>输入 0 丢重，checksum 连续</td>
	</tr>
	<tr>
		<td>旧消息</td>
		<td>迁移后重发旧 epoch input</td>
		<td>100% 拒绝且不推进新状态</td>
	</tr>
	<tr>
		<td>中途 crash</td>
		<td>Prepare/Freeze/Transfer/Commit 各固定点故障</td>
		<td>10 秒内到唯一 owner 或安全拒绝</td>
	</tr>
	<tr>
		<td>重复 Commit</td>
		<td>相同 migration_id 连发</td>
		<td>epoch 只增加一次，无重复副作用</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 34。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	1000 个 Room 迁移，输入 0 丢失/0 重复；旧 epoch 消息拒绝率 100%；迁移 P99≤2 秒；任一步骤 crash 后 10 秒内回滚或接管；checksum 连续。
</callout>

- [ ] **验收工具**：状态机 property test；toxiproxy；kill -9 harness；OpenTelemetry；Prometheus migration_phase；history checker；rr。
- [ ] **高风险问题**：双 owner split-brain；Freeze 后仍收输入；Transfer 超时卡死；旧消息晚到；补偿循环；route cache 不失效。
- [ ] **诊断 SOP**：按 room_id/epoch 收集事件历史→验证 single-writer 不变量→定位最后持久 phase→查旧路由来源→执行幂等补偿→history checker 判定丢重→固定故障点回归。
- [ ] **故障注入**：Prepare/Freeze/Transfer/Commit 每点 kill；网络分区让双端都认为 owner；延迟旧 epoch 消息；重复 Commit。
- [ ] **必须保存的证据**：保存迁移 history、phase 时序图、checksum、1000 次统计、split-brain 负例和回滚日志。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. consistent hash 为什么不能防 split brain？
2. 当前 incarnation 与 roomEpoch 分别由哪里检查？
3. Commit 回包丢失时为何不能直接回滚？
4. 恢复镜像为什么必须包含 sequence 与最后控制值？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：写纯内存迁移模型与 history checker，遍历四阶段的 crash / 重试，断言任何一步至多一个 Active owner。扩展练习：把它接到支持 CAS 的持久 RouteStore 测试桩，定义未知提交结果的 reconcile 接口；验收必须给出旧 epoch 拒绝、重复 Commit 和每阶段失败的反例，不要求在本次文档任务实现共识。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>本地 actor / 成员 fencing</td>
		<td>已实现且有证据</td>
		<td>RoomService::authorize / stepRoom 与 RoomActor 身份检查</td>
	</tr>
	<tr>
		<td>持久 route epoch / 分片迁移状态机</td>
		<td>尚未实现</td>
		<td>当前无 RouteStore、Prepare→Commit 服务间迁移</td>
	</tr>
	<tr>
		<td>本地确定性回放</td>
		<td>已实现且有证据</td>
		<td>RoomActor::replay；不能代替跨进程恢复</td>
	</tr>
	<tr>
		<td>1000 Room 迁移 / split-brain 门槛</td>
		<td>无法确认</td>
		<td>没有相应部署和迁移历史产物</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
