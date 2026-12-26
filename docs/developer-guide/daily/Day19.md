# Day19｜2026-10-22 周四｜Matchmaker 公平匹配

[Day18](Day18.md) · [逐日目录](README.md) · [Day20](Day20.md)

## A. 当天工程目标

**原计划主线：** 实现 ticket 入队/取消、MMR 窗口随等待扩张、超时和幂等加入

**原计划硬验收：** 属性测试保证玩家不重复匹配；等待时间与匹配质量可统计

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

公平性不是严格FIFO：匹配需同时权衡等待时长与MMR差。窗口随等待扩张避免弱匹配长期饥饿；必须有上限与超时。幂等join key属于(player,logical session,operation)，不能只用connectionId，否则恢复换连接会重复排队。

单owner队列让两个ticket的配对状态能在一个顺序中提交；外线程只能通过Gateway mailbox投递，不直接操作MatchQueue。

## C. 需求拆解

1. QueueConfig明确initialWindow50/step25/interval1s/max500/timeout30s、maxQueued1024/maxTickets4096和comparisonsPerTick8192。
2. tickets按ID有序存Entry，keys索引重试历史，active索引每player唯一queued/assigned，assignments钉住成对记录。
3. replay先于rating lookup，重复请求在rating源故障时仍拿原ticket；新join捕获服务器MMR，不信客户端。
4. advance先过期回收，再按有限comparison预算选兼容双方；窗口为min(max,initial+floor(wait/interval)*step)，计算先clamp防溢出。
5. 配对终态保留matchId/opponent/peer ticket，release由可信分配owner解除双方active；取消/到期历史按retention回收。

## D. 核心实现原理

只有maxQueued不足以限内存：终态重试历史和assigned fence也占内存，所以另有maxTickets。assigned不会按普通retention自动消失，必须release，否则玩家可能重复匹配；这也要求下游分配责任清晰。

比较预算使一个大队列不阻塞owner，但每tick从头扫会饿死尾部。当前保存searchAnchor/candidateAfter/searchCeiling并轮转anchor，跨tick继续搜索；新到ticket不无限扩大一轮扫描。双方都必须接受gap，不能只按等待久一方的宽窗强拉新玩家。

eligibility在owner调用并禁止重入queue，结合session current过滤Gone/Paused；它只是采样而非与OnlineRegistry全局事务，因此assigned仍是provisional。替代全局大锁把在线与匹配合一会增加耦合与尾延迟。

### 配对与重试历史的三个不变量

第一，active[player]只指一个Queued或Assigned ticket，取消/超时仅在索引仍指该ticket时删除，旧历史不能抹掉新ticket。第二，配对前两方进入内部Reserved后一起Assigned；snapshot不能暴露一方Assigned另一方仍Queued的半状态。第三，matchId钉住双方，release只由可信allocation owner调用，终态历史仍保留供重试读同结果。

queue会在普通查询只维护目标记录，容量压力/advance才全局清理。这样status不是每次O(n)全扫，但advance仍可能有维护成本；comparisonsPerTick只限制候选比较，不自动把所有维护/分配时间变成常数。容量/尾延迟实验要分别测最大retained与最大queued组合。

当前join key保留的是原始操作，不为每个重试新建alias。若已有同session active ticket，即使用新joinKey也返回当前active，不能用新key绕过唯一排队。逻辑session变化则Conflict，避免新密码登录复用旧session排队权。rating在首次入场冻结，重试不改变窗口/入场时间，防客户端用重试抢占公平性。

## E. 对照当前真实源码

链路：MatchHandler → MatchmakingService mailbox → owner tick → replay/rating/join/cancel/status → MatchQueue::advance → snapshot completion。MatchQueue头明确No room allocation is performed；tick只advance，没有配对后自动joinRoom。原计划公平匹配已落下核心，但开房衔接不是此队列自动完成。

实际源码节选：[services/match/include/match/MatchQueue.h](../../../services/match/include/match/MatchQueue.h)，第 63 行起。

```cpp
    /// Candidate comparisons allowed per tick; a rotating cursor
    /// prevents starvation.
    std::size_t comparisonsPerTick{8192};
};
```

实际源码节选：[services/match/src/MatchQueue.cpp](../../../services/match/src/MatchQueue.cpp)，第 267 行起。

```cpp
        const auto steps = elapsedMs(now, entry.admitted) /
                           static_cast<std::uint64_t>(
                               config.expansionInterval.count()
                           );
        const auto headroom = config.maximumWindow -
                              config.initialWindow;
        if (!config.expansionStep || !headroom)
            return config.initialWindow;
        // Clamp before multiplying so an arbitrarily old ticket
        // cannot wrap.
        const auto needed = (static_cast<std::uint64_t>(headroom) +
                             config.expansionStep - 1) /
                            config.expansionStep;
        if (steps >= needed)
            return config.maximumWindow;
        return config.initialWindow + static_cast<std::uint32_t>(
                                          steps * config.expansionStep
                                      );
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "MatchQueue|MatchmakingService|MatchmakingTransport_"
```

生成随机join/cancel/tick/retry历史，每player最多一个active，assigned双方互指且同matchId，窗口单调不超上限，超时不被retry延期。比较预算极小仍应最终轮到尾部；固定seed统计等待/差距分布，不以平均值掩盖饥饿。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 为何需要maxTickets和maxQueued两限？
2. 重试为什么先replay再查MMR？
3. 双方窗口为何都需通过？
4. assigned由谁release，未release有什么结果？

## H. 不依赖 AI 的实践任务

独立写property checker，输入随机命令流与QueueMetrics，验证双方互指/唯一active/计数守恒。约束不读取private容器。验收找到失败时输出最短seed命令序列；另构造尾部ticket在小预算下最终可配对。

## I. 实现状态

- **已实现且有证据：** 有界1v1队列、窗口扩张、超时、session域幂等、预算公平扫描和指标。
- **部分实现：** rating默认1500，未接持久MMR；assigned尚未自动开房。
- **待验收：** 本轮统一套件已通过seeded混合命令属性与transport匹配测试；长期等待质量/容量曲线仍待量化。

**本轮已执行的共享证据：** MatchQueuePropertyTest.SeededMixedCommandsPreservePairAndAccountingInvariants，均在 [CTest控制台](../evidence/ctest-console.log) 标记Passed；准确运行范围与两项fd耗尽例外见 [验证记录](../evidence/验证记录.md)。这不改变“本页未单独重跑命令”的说明。

### 原计划阅读与个人训练边界

原理阅读：优先队列、饥饿、公平性；复习 [C++ Core Guidelines: Concurrency](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#S-concurrency)

成熟源码阅读：[Nakama matchmaker.go](https://github.com/heroiclabs/nakama/blob/master/server/matchmaker.go)：跟一张 ticket 的加入、筛选、取消和匹配

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[游戏业务架构](../09-游戏业务服务架构.md)。
