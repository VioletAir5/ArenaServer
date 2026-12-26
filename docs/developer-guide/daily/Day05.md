# Day05｜2026-10-01 周四｜跨线程唤醒与任务队列

[Day04](Day04.md) · [逐日目录](README.md) · [Day06](Day06.md)

## A. 当天工程目标

**原计划主线：** 实现 eventfd wakeup、MPSC pending functor、批量交换执行

**原计划硬验收：** 4 线程各投递 10 万任务不丢；停止时无死锁；记录队列峰值

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

MPSC是多生产者单消费者，多个业务线程投递，只有loop owner执行。mutex保护队列不意味着应在锁内运行任务；回调可能再次投递，锁内执行会死锁。eventfd是64位内核计数器，写入累加使fd readable，读取取走累计值；任务正文仍在C++队列，计数不能当任务数。

## C. 需求拆解

1. 构造EventLoop记录threadId，建NONBLOCK/CLOEXEC eventfd，Channel纳入同一poller。
2. queueInLoop接收owning functor，锁内append并记录空→非空与峰值，锁外wakeup。
3. doPendingFunctors锁内swap到局部vector，锁外逐个执行，新投递留下一批。
4. runInLoop在owner直接执行，否则queue；调用者必须接受同步重入。
5. quit以atomic发布并唤醒；明确停止是否drain全部已接受任务，不凭接口名字承诺。

## D. 核心实现原理

空→非空唤醒合并系统调用，但owner在loop开始前投递也必须唤醒，否则poll(-1)可永久睡眠。swap后外线程从空追加会再次唤醒，避免丢通知。eventfd饱和EAGAIN说明已经readable，不需忙重试；EINTR才重试。

任务发布的C++ happens-before来自mutex，eventfd负责调度，不能拿Linux通知代替语言层数据同步。局部vector执行让callback可安全再投递，但长任务依然阻塞整个owner的网络、timer与请求。

当前pending vector没有通用硬限；Host独立256动作mailbox和Dispatcher64请求限额不约束所有queueInLoop调用。无锁队列是替代方案，复杂点在内存回收和停止协议，先用争用测量证明必要性。

## E. 对照当前真实源码

链路：foreign queueInLoop → lock/emplace → wakeup → epoll → handleWakeup → doPendingFunctors swap → callback。removeChannel还使本批active指针失效，说明跨线程任务不能直接销毁owner正在分发的Channel。

实际源码节选：[services/gateway/src/net/EventLoop.cpp](../../../services/gateway/src/net/EventLoop.cpp)，第 93 行起。

```cpp
void EventLoop::queueInLoop(Functor cb)
{
    bool needWakeup = false;
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        needWakeup = m_pendingFunctors.empty();
        m_pendingFunctors.emplace_back(std::move(cb));
        m_peakPendingFunctors = std::max(
            m_peakPendingFunctors,
            m_pendingFunctors.size()
        );
    }
    // An empty-to-nonempty transition must wake the poller even when
    // a task is queued by the owner before loop() or during a
    // callback.
    if (needWakeup)
    {
        wakeup();
    }
}

std::size_t EventLoop::peakPendingFunctorCount() const
```

实际源码节选：[services/gateway/src/net/EventLoop.cpp](../../../services/gateway/src/net/EventLoop.cpp)，第 267 行起。

```cpp
void EventLoop::doPendingFunctors()
{
    std::vector<Functor> functors;
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        functors.swap(m_pendingFunctors);
    }
    for (auto& functor : functors)
    {
        functor();
    }
}
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "EventLoopTest|EventLoopThreadTest|ConnectionHost"
```

每任务唯一ID，核对4×10万总数、每生产者顺序、执行线程与峰值。加入开始loop前投递、回调再投递、睡眠quit和callback抛异常。TSan独立运行；任务计数相等仍不能证明捕获对象无UAF。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. eventfd值为何不是任务数？
2. owner开始loop前投递为何也唤醒？
3. 锁内运行functor有什么重入问题？
4. quit后能断言所有任务已执行吗？

## H. 不依赖 AI 的实践任务

独立实现有界OwnerMailbox：tryPost返回bool，stop后拒绝。8生产者竞态测试，验收accepted+rejected=总数，动作只在owner，已接受任务有完成或取消终局，stop不双执行。

## I. 实现状态

- **已实现且有证据：** eventfd、mutex MPSC、批次swap与峰值。
- **部分实现：** EventLoop基础队列无通用硬限，连接层另有mailbox。
- **待验收：** 本轮统一套件已通过4×10万唯一执行/owner/stop与相关场景；TSan仍待独立报告。

**本轮已执行的共享证据：** EventLoopTest.FourThreadsDeliverFourHundredThousandTasksAndStop，均在 [CTest控制台](../evidence/ctest-console.log) 标记Passed；准确运行范围与两项fd耗尽例外见 [验证记录](../evidence/验证记录.md)。这不改变“本页未单独重跑命令”的说明。

### 原计划阅读与个人训练边界

原理阅读：[eventfd(2)](https://man7.org/linux/man-pages/man2/eventfd.2.html) + [C++ Core Guidelines: Concurrency](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#S-concurrency)：唤醒计数、线程所有权、锁范围

成熟源码阅读：[muduo EventLoop.cc](https://github.com/chenshuo/muduo/blob/master/muduo/net/EventLoop.cc)：追 queueInLoop→wakeup→doPendingFunctors

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[并发调度](../10-并发调度与线程安全.md)。
