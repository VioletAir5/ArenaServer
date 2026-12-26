# Day06｜2026-10-02 周五｜定时器与心跳

[Day05](Day05.md) · [逐日目录](README.md) · [Day07](Day07.md)

## A. 当天工程目标

**原计划主线：** 实现 timerfd + 最小堆，支持取消、重复任务、连接 idle timeout

**原计划硬验收：** 10 万 timer 正确触发/取消；记录 P50/P99 漂移；析构后不回调

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

墙钟可被校时跳变，超时使用steady_clock/CLOCK_MONOTONIC。deadline到达只表示可以执行，长callback会造成调度延迟。最小堆给最早deadline；按ID取消需id→index，每次交换更新两个索引。取消已开始callback不能回滚其副作用。

## C. 需求拆解

1. Timer保存id/expiration/interval/callback；one-shot interval=0；拒绝零间隔和空callback。
2. TimerQueue拥有timerfd/Channel，heap存Timer值，indices存位置；更早timer插入后立刻arm。
3. cancel按索引removeAt；取消堆顶重arm，运行中重复timer设cancelRunning阻止重插。
4. handleRead读计数后用now比较堆顶，取到期timer在堆外运行，允许callback新增/取消。
5. idle按lastActivity算期限，关闭取消timer；捕获this必须有析构顺序保证，跨backend使用scheduler。

## D. 核心实现原理

一个timerfd服务整个用户态堆，不是每个业务timer建fd。arm把剩余时间最少设1ns，全零itimerspec表示停表。读出的expirations不是到期业务timer数量，必须比较堆里期限。

当前重复任务执行后restart(Timer::Clock::now())，是fixed-delay，会积累执行时间漂移；RoomService后续用绝对deadline与有界catch-up，不能混称fixed-rate。callback异常重arm后上抛，不是自动吞异常。

timer操作owner亲和，无锁依靠串行保证；外线程先queue。销毁前removeChannel，连接销毁前撤销其timer。替代时间轮适合大量粗粒度timer，但精度/内存/取消复杂度不同。

## E. 对照当前真实源码

链路：EventLoop::runAfter/runEvery → addAfter/addEvery → insert/siftUp → arm → timerfd → handleRead → removeAt → Timer::run → restart/insert。当前Asio另用steady_timer，统一的是ConnectionScheduler契约。

实际源码节选：[services/gateway/src/net/TimerQueue.cpp](../../../services/gateway/src/net/TimerQueue.cpp)，第 103 行起。

```cpp
bool TimerQueue::cancel(TimerId id)
{
    const auto it = m_indices.find(id);
    if (it != m_indices.end())
    {
        const bool wasEarliest = it->second == 0;
        const auto previousDeadline = m_heap.front().expiration();
        removeAt(it->second);
        if (wasEarliest &&
            (m_heap.empty() ||
             m_heap.front().expiration() != previousDeadline))
        {
            arm();
        }
        return true;
    }
    if (id != 0 && id == m_runningId)
    {
        m_cancelRunning = true;
        return true;
    }
    return false;
```

实际源码节选：[services/gateway/src/net/TimerQueue.cpp](../../../services/gateway/src/net/TimerQueue.cpp)，第 297 行起。

```cpp
        const bool repeat = timer.repeat() && !m_cancelRunning;
        m_runningId = 0;
        if (repeat)
        {
            timer.restart(Timer::Clock::now());
            insert(std::move(timer));
        }
    }
    arm();
}
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "TimerQueue|TcpServerClosesIdleConnection|AsioConnect|OnlineRegistryMaintenance"
```

测试乱序插入、同deadline按ID、取消堆顶/中间/正在运行重复timer、callback内新增和析构后不回调。10万timer须记scheduled/actual差，报告P50/P99与负载，不以timerfd计数代替。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. cancelRunning解决什么？
2. 堆交换为何更新indices？
3. runEvery是否固定频率？
4. 捕获this timer未取消就析构会怎样？

## H. 不依赖 AI 的实践任务

用假时钟写timer队列模型，callback A取消B并新建C。验收顺序确定、异常不留悬空索引；对比fixed-delay/fixed-rate在50ms callback下10次触发时间。

## I. 实现状态

- **已实现且有证据：** timerfd/堆/索引取消/重复任务/idle。
- **部分实现：** 基础重复任务不是严格fixed-rate。
- **待验收：** 本轮统一套件已通过10万timer（半取消/半触发恰一次）；测试计算drift上界P50/P99，但本套证据未单独列出数值，不能据此承诺性能上限。

**本轮已执行的共享证据：** TimerQueueTest.HundredThousandTimersFireOrCancelExactlyOnce，均在 [CTest控制台](../evidence/ctest-console.log) 标记Passed；准确运行范围与两项fd耗尽例外见 [验证记录](../evidence/验证记录.md)。这不改变“本页未单独重跑命令”的说明。

### 原计划阅读与个人训练边界

原理阅读：[timerfd_create(2)](https://man7.org/linux/man-pages/man2/timerfd_create.2.html) + [cppreference chrono](https://en.cppreference.com/w/cpp/chrono)：monotonic clock、漂移、取消竞态

成熟源码阅读：[muduo TimerQueue.cc](https://github.com/chenshuo/muduo/blob/master/muduo/net/TimerQueue.cc)：追插入、重置、取消以及 timerfd 重设

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[Linux Reactor](../03-Linux与Reactor底层.md)。
