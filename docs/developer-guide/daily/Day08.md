# Day08｜2026-10-04 周日｜one-loop-per-thread 网络核 v0.1

[Day07](Day07.md) · [逐日目录](README.md) · [Day09](Day09.md)

## A. 当天工程目标

**原计划主线：** 实现 Acceptor 分发、I/O 线程池、连接 thread affinity；跑 30 分钟 churn

**原计划硬验收：** 建立 QPS/P99/RSS/fd 基线；无泄漏、无跨线程直接改连接；打 v0.1 tag

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

one-loop-per-thread让连接固定owner，socket/Channel/协议不并发修改；不是每个事件随机派线程。loop指针发布需同步，线程退出后缓存裸指针可能悬空；join不能在被join线程自身调用。churn观察长期资源能否回到基线。

## C. 需求拆解

1. EventLoopThread在自身构造loop，发布成功或异常；startLoop等待结果。
2. Pool在base owner启动，失败回滚已启动worker并保留原异常。
3. accept后round-robin选择owner，用owning任务移动Socket/Lease，目标才构造连接与注册Channel。
4. TcpServer::Worker持连接表，base只追server ticket与停止进度，不直改worker对象。
5. stop先accept再逐worker drain，期限后forceClose，资源清完再停pool；零worker使用base。

## D. 核心实现原理

不能accept线程先构造/register再搬对象，因为构造已经确定owner和timer亲和。Socket在handoff独占移动，目标拒收/异常都由RAII回收；Lease覆盖pending与active，避免已占fd不计配额。

EventLoopThreadPool::getNextLoop重新验证worker发布，不返回可能已退出线程的永久缓存。stopWorkers先给所有worker requestStop，再逐个join，避免第一个慢join阻碍其他停止；保存首异常仍停完全部。

SO_REUSEPORT替代可降低分发，但负载偏斜、共享预算、退出更复杂。30分钟性能必须记录机器/负载/编译参数，短测试无法外推容量。

## E. 对照当前真实源码

链路：TcpServer start → EventLoopThreadPool::start → EventLoopThread::startLoop → accept → getNextLoop → queueInLoop(Socket/Lease) → TcpServer::Worker::addConnection → TcpConnection/Host。v0.1标签与历史性能需分别找产物，不能用当前代码回填当日结果。

实际源码节选：[services/gateway/src/net/EventLoopThreadPool.cpp](../../../services/gateway/src/net/EventLoopThreadPool.cpp)，第 93 行起。

```cpp
void EventLoopThreadPool::start()
{
    requireBaseThread();
    if (m_started)
    {
        return;
    }

    std::vector<std::unique_ptr<EventLoopThread>> threads;
    threads.reserve(m_threadCount);
    try
    {
        for (std::size_t i = 0; i < m_threadCount; ++i)
        {
            auto thread = std::make_unique<EventLoopThread>();
            thread->startLoop();
            threads.push_back(std::move(thread));
        }
    }
    catch (...)
    {
        // Keep the original startup error; rollback joins successful
        // workers.
```

实际源码节选：[services/gateway/src/net/TcpServer.cpp](../../../services/gateway/src/net/TcpServer.cpp)，第 86 行起。

```cpp
            connection->channel().tie(connection);
            auto context = std::make_shared<ConnectionContext>(
                connection->id(),
                std::move(peer),
                acceptedAt
            );
            auto host = makeConnectionHost(
                connection,
                context,
                connectionScheduler(*loop),
                handlerFactory,
                featureFactory
            );
            const std::weak_ptr<ConnectionHost> hostWeak = host;
            connection->setMessageCallback(
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "EventLoopThreadPoolTest|EventLoopThreadTest|TcpServerWorkerTest|TcpServerWorkers_"
```

4worker检查处理与析构threadId，注入第k个worker失败验证回滚，accept与stop竞态验证Lease/FD。长churn另归档QPS/P99/RSS/fd和30分钟完整窗口；基础pending functor仍无通用硬限。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 为何不能accept线程构造再搬连接？
2. worker启动失败仅销毁vector够吗？
3. getNextLoop为何验证发布？
4. 0与4worker时timer/连接owner是谁？

## H. 不依赖 AI 的实践任务

在accept到目标构造间放屏障并发stop，独立写handoff故障用例。约束不复制Socket、base不清worker表。验收最多注册一次、Lease归还、无自join/UAF。

## I. 实现状态

- **已实现且有证据：** pool/round-robin/owner断言/失败回滚/4worker测试定义。
- **无法确认：** 30分钟churn、原v0.1 tag及当日性能基线。
- **待验收：** 四worker回归已由本轮统一套件执行通过；30分钟资源稳定性仍待验收。

### 原计划阅读与个人训练边界

原理阅读：[epoll(7)](https://man7.org/linux/man-pages/man7/epoll.7.html)：惊群/reuseport；[C++ Core Guidelines: Concurrency](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines#S-concurrency)：数据竞争与所有权

成熟源码阅读：[muduo TcpServer.cc](https://github.com/chenshuo/muduo/blob/master/muduo/net/TcpServer.cc) + [libevent epoll.c](https://github.com/libevent/libevent/blob/master/epoll.c)：比较分发策略与 backend 关注集合

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[并发调度](../10-并发调度与线程安全.md)。
