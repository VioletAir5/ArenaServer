# Day22｜2026-10-25 周日｜内存态垂直闭环 v0.3

[Day21](Day21.md) · [逐日目录](README.md) · [Day23](Day23.md)

## A. 当天工程目标

**原计划主线：** 打通登录→大厅→匹配→开房→对局→结算桩→重连

**原计划硬验收：** 两个机器人完整打一局；异常断线可恢复；状态/日志/指标可追踪

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

垂直闭环是同一玩家身份穿过所有模块并形成业务终局，模块分别有单测不等于链路跑通。三条不变量：单写者保证每个状态只一个owner提交，epoch保证旧连接失权，幂等键保证重试不重复业务副作用。必须为跨模块转移明确失败补偿和所有权。

## C. 需求拆解

1. 先冻结两机器人场景与ID清单：player/session/epoch/ticket/match/room/incarnation/settlement，记录每步输入与终态。
2. 使用测试注入可用账号登录→查询presence→join match；把Assigned结果与开房分配区分。
3. **待实现方案：** allocation owner以matchId为幂等键建room，重新校验两session可入，原子安装双人成员或补偿，成功才release队列assignment。
4. 已有room input/snapshot链用于简易对局；新增明确Battle完成条件，再以settlementId调用结算桩，重复完成只返回同结果。
5. 断线grace恢复原session/roomEpoch，旧transport epoch输入拒绝；各阶段超时有取消/回滚/继续执行契约。
6. 用一个整合机器人测试覆盖登录至结算后重连，而不是串联多个互不共享状态的测试名。

## D. 核心实现原理

当前部件已有：测试账号登录、在线room roster、1v1匹配、手动joinRoom、room整数tick与grace恢复。缺口在“匹配→自动开房→Battle结束→Settlement”，这些不能用示意箭头画成已跑通。

尤其main冷启动：UnavailablePasswordAccounts/Digest使密码登录失败，JWT恢复又要求registry现存记录；仅设JWT key不足以让生产机器人首次登录。可用测试fixture证明模块契约，但还需真实adapter后才能验生产闭环。

跨模块不能靠“先release ticket再尝试开房”消除占用，否则开房失败会让玩家丢失匹配归属；反之永不release又钉死队列。应以allocation状态/幂等记录保存可恢复事务阶段，选明确补偿策略。当前没有数据库原子事务横跨这些内存模块，需owner编排。

### 待实现allocation编排可以先这样拆

候选记录Allocation{matchId, players[2], sessions[2], state, roomId, attempt}归一个management owner，state为Provisional/Allocating/Allocated/Failed。重复matchId查询同记录；在Allocating前复核双方current session。只要实际room安装API还只有逐人joinRoom，就不能承诺双人成员原子安装：要新增双人事务接口，或记录第一人已安装并在第二人失败时按roomEpoch条件补偿，避免误撤后来玩家的自愿转房。

Allocated才释放queue assignment，并将roomId发送双方；通知丢失由status同matchId重读，不能新建room。Failed释放或重新排队必须明确是否沿用原waited时间。关闭时未完成allocation要返回Unavailable/保留可恢复事实，不能只clear map。

结算桩即使不落库也要有稳定settlementId与payload fingerprint；同ID不同结果必须Conflict。Battle结束由owner一次转换，不由客户端“我赢了”直接加资产。这个阶段的内存幂等只对同进程有效，Day28才引入持久事务保证跨重启。

## E. 对照当前真实源码

当前链：LoginHandler→OnlineRegistry；MatchHandler→MatchmakingService→MatchQueue；RoomHandler→RoomService→RoomActor。三条路径共用session权威，但MatchQueue明确不分配room，MatchmakingService::tick只advance。这是部分实现，不是已发布v0.3。

实际源码节选：[services/match/include/match/MatchQueue.h](../../../services/match/include/match/MatchQueue.h)，第 138 行起。

```cpp
/** @brief Serializes ticket identity, lifecycle, pairing and
 * accounting.
 *
 * Construct, call and destroy on one owner thread. Availability is
 * sampled on that owner and must not reenter this queue. No room
 * allocation is performed.
 */
class MatchQueue final
```

实际源码节选：[services/gateway/app/main.cpp](../../../services/gateway/app/main.cpp)，第 382 行起。

```cpp
                        service::auth::UnavailablePasswordAccounts>(),
                    std::make_shared<
                        service::auth::UnavailablePasswordDigest>()
                );
                service::auth::JwtConfig jwt;
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "AccountLoginTransport_|OnlinePresenceTransport_|MatchmakingTransport_|RoomTransport_"
```

以上仅验证相邻链，不证明完整一局。待新增整合场景后按诊断台：200局100%成功、关键迁移一次、断1–30秒后95%三秒内/100%最终恢复、30分钟0crash/race且RSS增长<5%；保存CSV、trace、恢复分布与FD/RSS，当前不勾这些门槛。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 四组集成测试全绿为何仍不能证明闭环？
2. main有JWT key为何仍不能首次密码登录？
3. 开房前release ticket有什么失败窗口？
4. 断线后哪些ID保留，哪些generation改变？

## H. 不依赖 AI 的实践任务

独立写一份闭环契约测试设计与allocation状态表，至少含配对后玩家失效、room满、开房成功但响应丢失、重复allocation四种情况。验收每种有唯一room或明确补偿，没有玩家双room/双settlement；先设计再在隔离分支实现。

## I. 实现状态

- **部分实现：** 登录/在线/匹配/room模拟/重连各模块及相邻测试。
- **尚未实现：** 自动匹配开房、完整Battle终局、结算桩编排和生产可用密码入口。
- **无法确认：** v0.3 tag与200局/30分钟整合硬验收。
- **待实现方案：** allocation与settlement步骤是建议，不冒充已有函数。

### 原计划阅读与个人训练边界

原理阅读：复盘单写者、epoch、幂等三条核心不变量

成熟源码阅读：[Nakama matchmaker.go](https://github.com/heroiclabs/nakama/blob/master/server/matchmaker.go) + [Nakama match_handler.go](https://github.com/heroiclabs/nakama/blob/master/server/match_handler.go)：对照 ticket 与 room 生命周期；打 v0.3 tag

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[完整请求生命周期](../12-完整请求生命周期.md) · [技术债](../14-当前实现状态与技术债.md)。
