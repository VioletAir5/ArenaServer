# Day18｜2026-10-21 周三｜Lobby 在线 registry 与断线重连

[Day17](Day17.md) · [逐日目录](README.md) · [Day19](Day19.md)

## A. 当天工程目标

**原计划主线：** 实现 online registry、presence、断线 grace period、重连恢复入口

**原计划硬验收：** 重连后 session/room 绑定一致；过期 grace 可回收；无悬挂玩家

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

逻辑session可以跨连接存活：Online表示有当前transport，Detached表示断线但在grace保留。JWT expiry用wall clock，因为是跨端时间声明；grace用steady_clock，因为是本进程相对恢复窗口。roomEpoch表示成员代次，session epoch表示transport授权代次，两者目的不同。

registry需同时维护player→record与room→members，跨索引移动必须一个事务，否则快照出现幽灵成员。返回owning snapshot而非暴露内部指针。

## C. 需求拆解

1. OnlineSnapshot保存player/session/connection/epoch/presence/room/graceDeadline/roomEpoch；统一mutex拥有值记录。
2. detach仅匹配完整binding且Online时执行一次，置connectionId=0/Detached并设now+grace；重复断开不得续命。
3. JWT恢复要求player/epoch/expiresAt与未过期记录完全一致；成功换transport epoch，保留sessionId/room/roomEpoch。
4. 密码重新登录创建新session且清旧room，不能假装同一逻辑session恢复。
5. joinRoom预验容量与新索引分配，再原子迁移；grace成员仍占位置。Maintenance独立管理周期sweep，最后一个连接断开后仍可清理。

## D. 核心实现原理

逻辑过期与物理回收分开：activeCount只算仍有效Online lease，retainedCount包括等待回收的Detached，指标不能混用。查询可按目标player/room惰性prune，周期sweep防冷记录永久占位。

grace deadline exclusive：now≥deadline即过期。JWT到期可早于grace，任何一者到期都失效；墙钟/steady时钟变化需分别测试。恢复不能只验JWT签名，否则进程重启丢registry后任意旧token会重建已经撤销的session。

锁覆盖双索引一致性，kick回调在锁外；注入的now在锁内调用，不能重入registry。替代每连接timer回收会在最后连接销毁时失去维护owner，当前management maintenance与transport寿命分离。

### 原子room迁移和回收的异常安全

joinRoom不是先leave旧room再尝试新room：它先验证新room容量和roomEpoch未耗尽，准备完整OnlineState回复与目标索引分配，再插目标成员，最后removeRoom旧索引和更新snapshot。若分配失败，旧room/epoch不变；否则客户端会在“转房失败”后意外无房。maxRooms满但调用者是旧房最后成员时，可以退休旧房腾位，容量判断不能只看map.size。

OnlineRegistry的Kicks析构在锁释放后运行，roomMembers/snapshot/sweep也可能触发过期kick。调用者不能假设“读快照无回调副作用”，尤其RoomService在读取roster后重新检查running，防kick重入停止服务后又创建Actor。registry的值快照隔离了数据寿命，但没有消除回调重入。

detached grace保留room槽位，是为了恢复时不抢已被别人占的位置；代价是临时离线玩家占容量。maxPlayers计Online+Detached，防断连洪泛留下无限逻辑记录。maintenance.stop应在server drain前停周期工作，registry.shutdown在连接owner退役后最终清权威；过早shutdown会把仍在drain的有效请求全部失权。

## E. 对照当前真实源码

链路：Host closed → ArenaProtocol::stop → ConnectionSession::disconnect → SessionLease::release → OnlineRegistry::detach；恢复login → install(resume) → 新lease；management timer → OnlineRegistryMaintenance → sweep。当前“Lobby”语义主要在Gateway OnlineRegistry，不是独立Lobby服务。

实际源码节选：[services/gateway/src/net/OnlineRegistry.cpp](../../../services/gateway/src/net/OnlineRegistry.cpp)，第 430 行起。

```cpp
    if (m_state->stopped || found == m_state->players.end() ||
        !sameBinding(found->second.binding, binding) ||
        found->second.snapshot.presence != Presence::Online)
        return;
    auto& entry = found->second;
    if (entry.active)
        entry.active->m_valid.store(false, std::memory_order_release);
    entry.active.reset();
    try
    {
        const auto now = m_state->config.now();
        if (entry.wallNow() >= entry.expiresAt ||
```

实际源码节选：[services/gateway/src/net/OnlineRegistry.cpp](../../../services/gateway/src/net/OnlineRegistry.cpp)，第 449 行起。

```cpp
        entry.snapshot.connectionId = 0;
        entry.snapshot.presence = Presence::Detached;
        const auto
            latest = std::chrono::steady_clock::time_point::max() -
                     m_state->config.grace;
        entry.snapshot.graceDeadline =
            now > latest
                ? std::chrono::steady_clock::time_point::max()
                : now + m_state->config.grace;
    }
    catch (...)
    {
        // A failing injected clock cannot leave a disconnected player
        // online forever, nor escape a connection cleanup destructor.
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "OnlineRegistry|OnlineProtocol|OnlinePresenceTransport_|AccountLoginTransport_"
```

假双时钟验证deadline前/等于/后、重复detach不延长、同room重试不增成员、满room失败保留原绑定、恢复保留session/room。maintenance在0连接时仍回收；多线程读取快照应是完整值。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. grace与JWT为何用两种时钟？
2. 密码重登与JWT恢复保留哪些ID？
3. Detached是否占房间名额？
4. 为何不能把sweep绑到任一连接timer？

## H. 不依赖 AI 的实践任务

用假时钟写两玩家room恢复测试：一人Detached，另一人离开，满员情况下第三人join，再推进到grace边界。验收双索引一致，无旧room误删新绑定，恢复与过期顺序可解释。

## I. 实现状态

- **已实现且有证据：** process-local presence/grace/JWT恢复/room roster与独立maintenance。
- **部分实现：** 大厅功能以Gateway registry呈现，Lobby目录仍占位。
- **边界：** 进程重启后内存registry丢失，不承诺跨重启恢复。
- **待验收：** 当前grace/room/maintenance回归已由本轮统一套件执行通过；跨重启恢复不在当前契约。

### 原计划阅读与个人训练边界

原理阅读：[cppreference chrono](https://en.cppreference.com/w/cpp/chrono)：steady_clock 与 wall clock 分工；所有权图

成熟源码阅读：[Nakama session_registry.go](https://github.com/heroiclabs/nakama/blob/master/server/session_registry.go)：比较单点 registry、并发控制和断开语义

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[认证与Session](../07-认证与Session管理.md) · [业务服务](../09-游戏业务服务架构.md)。
