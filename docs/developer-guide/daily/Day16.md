# Day16｜2026-10-19 周一｜领域模型与状态机

[Day15](Day15.md) · [逐日目录](README.md) · [Day17](Day17.md)

## A. 当天工程目标

**原计划主线：** 定义 Player/Session/Ticket/Room/Battle/Settlement；写合法状态迁移表

**原计划硬验收：** 非法转换全被拒；每个状态写 owner 与线程；状态机有 table-driven tests

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

领域实体身份与生命周期应独立于socket。PlayerId/SessionId/TicketId等强类型防止误把同数值不同语义ID互换。表驱动状态机把合法(from,event,to)列为闭合图，revision保护陈旧命令，owner线程保证无需对每字段加锁。

## C. 需求拆解

1. 为Player/Session/Ticket/Room/Battle/Settlement分别写状态/事件/owner/终态；没有副作用先实现纯合法性判断。
2. 定义Rule数组与完整states/events，编译期检查重复值、未声明节点与歧义(from,event)。
3. OwnedStateMachine构造记录owner，snapshot/apply先检查threadId再读可变成员；wrong thread返回typed error。
4. apply顺序：事件有效→expectedRevision一致→查迁移→revision未耗尽→写新态并revision++，失败状态完全不变。
5. Entity组合强ID和状态机；网络/数据库副作用由拥有它的服务执行，不在迁移规则里阻塞调用。

## D. 核心实现原理

revision与thread affinity不是替代关系：单线程也有延迟消息，用revision拒绝基于旧快照的命令；线程检查先做，避免外线程为判错先读m_state形成数据竞争。uint64耗尽不能wrap后重新接受旧revision。

Ticket有Queued→Reserved→Assigned及释放reservation/取消/到期/分配失败；Reserved是内部原子配对阶段，不应向客户端暴露半配对。状态规则存在不代表业务副作用已实现，Battle/Settlement目前仍主要模型，不能称已经战斗结算。

替代Boost.Statechart类型状态机可把行为组织进状态类型，但模板/跳转阅读成本更高；表驱动便于遍历所有state×event负例，当前纯模型与网关解耦。

## E. 对照当前真实源码

链路：服务owner命令 → Entity::apply → OwnedStateMachine::apply → Rule表 → Snapshot(state,revision)。真实文件位于domain/include/arena/domain与shared/include/state，当前业务只逐步使用这些模型；domain的ownerExecutor字符串是设计声明，要看调用方才算线程证据。

实际源码节选：[shared/include/state/OwnedStateMachine.h](../../../shared/include/state/OwnedStateMachine.h)，第 115 行起。

```cpp
    Result apply(Event event, std::uint64_t expectedRevision) noexcept
    {
        if (std::this_thread::get_id() != m_owner)
            return std::unexpected(TransitionError::WrongThread);
        if (!detail::contains(Definition::events, event))
            return std::unexpected(TransitionError::InvalidEvent);
        if (expectedRevision != m_revision)
            return std::unexpected(TransitionError::StaleRevision);
        for (const auto rule : Definition::rules)
        {
            if (rule.from != m_state || rule.event != event)
                continue;
            if (m_revision ==
                std::numeric_limits<std::uint64_t>::max())
                return std::unexpected(
                    TransitionError::RevisionExhausted
                );
            m_state = rule.to;
            ++m_revision;
            return Snapshot<State>{m_state, m_revision};
        }
        return std::unexpected(TransitionError::IllegalTransition);
    }

private:
    const std::thread::id m_owner{std::this_thread::get_id()};
    State m_state{Definition::initial};
```

实际源码节选：[domain/include/arena/domain/Ticket.h](../../../domain/include/arena/domain/Ticket.h)，第 52 行起。

```cpp
    static constexpr std::array rules{
        Transition{State::Queued, Event::Reserve, State::Reserved},
        Transition{
            State::Reserved, Event::ReleaseReservation, State::Queued
        },
        Transition{State::Reserved, Event::Assign, State::Assigned},
        Transition{State::Queued, Event::Cancel, State::Cancelled},
        Transition{State::Reserved, Event::Cancel, State::Cancelled},
        Transition{
            State::Queued, Event::DeadlineExpired, State::Expired
        },
        Transition{
            State::Reserved, Event::DeadlineExpired, State::Expired
        },
        Transition{
            State::Reserved, Event::AllocationFailed, State::Failed
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build -N -R "Lifecycle|StateMachine"
ctest --test-dir build --output-on-failure -R "Lifecycle|StateMachine"
```

表驱动枚举每实体全部state/event组合，核对非法转换不改revision；测试invalid enum、stale revision、wrong thread、revision最大值。线程测试不能在外线程调用非线程安全的实体业务字段再期待状态机替你保护。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. owner与revision分别挡哪类错误？
2. 为何thread检查必须在读状态前？
3. Reserved为何不应作为半结果发客户端？
4. 状态表含Settlement是否代表结算已落库？

## H. 不依赖 AI 的实践任务

为独立练习的Party实体设计Forming/Ready/Closed，写transition table与全组合测试。约束纯模型无socket/数据库副作用，快照是值。验收非法/陈旧/错线程不改状态，终态不复活。

## I. 实现状态

- **已实现且有证据：** 六领域模型、强类型ID、owner/revision状态机与表驱动测试。
- **部分实现：** Match/Room开始使用实体，Battle/Settlement运行副作用未形成完整闭环。
- **待验收：** 状态组合/陈旧revision/错线程当前回归已由本轮统一套件执行通过；运行副作用仍按各业务页分项判断。

### 原计划阅读与个人训练边界

原理阅读：[Skynet Actor model](https://github.com/cloudwu/skynet/wiki/Actor) + [cppreference chrono](https://en.cppreference.com/w/cpp/chrono)：单写者、消息顺序、逻辑时钟

成熟源码阅读：[Boost.Statechart StopWatch](https://github.com/boostorg/statechart/tree/master/example/StopWatch)：比较类型状态机与表驱动状态机

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[游戏业务架构](../09-游戏业务服务架构.md) · [并发调度](../10-并发调度与线程安全.md)。
