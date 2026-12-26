# Day03｜2026-09-29 周二｜ET、partial I/O 与背压

[Day02](Day02.md) · [逐日目录](README.md) · [Day04](Day04.md)

## A. 当天工程目标

**原计划主线：** 切到 ET；实现读到 EAGAIN、发送偏移、高低水位、慢客户端断开策略

**原计划硬验收：** 随机分片/粘包下字节不丢不重；慢读客户端不会让待发送内存无界

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

ET报告就绪变化；内核仍有数据却提前返回不一定再获边沿，所以读至EAGAIN，短读不是退出条件。写就绪也不保证全部写完。高低水位用滞回避免阈值抖动，硬限提供最后资源保证。

## C. 需求拆解

1. 每连接建立ingress队列和pending计数；foreign send在锁下复制，owner才能碰socket/Channel。
2. sendInLoop循环send，成功n后推进指针/剩余量，EINTR重试，EAGAIN缓存余量并启EPOLLOUT。
3. handleWrite持续消费前缀，清空后关写兴趣，避免空队列writable空转。
4. BackpressureFeature接收新旧pending，高位设暂停原因并开timer，低位撤timer并清自己的原因。
5. 恢复ET读时处理已有数据；read回调加重入保护，防止同步resume使外层视图失效。

## D. 核心实现原理

pending必须同时包含m_sendQueue和m_outputBuffer；只看owner Buffer会漏算外线程已获准字节。size > limit-pending也避免加法溢出。跨线程共享仅ingress/pending由mutex保护，socket状态归loop；Feature无锁来自owner串行约束。

Host使用暂停位集：背压清除不能清除协议原因。超时关闭必须取消timer；output回调可能同步close，需要callback退栈期间对象存活。

替代每send无界queueInLoop虽然接口简单，却可把内存从网络Buffer转移到functor队列。当前合并drain并对字节硬限；业务自行分配结果仍需单独约束。

## E. 对照当前真实源码

调用链：send → m_sendQueue → drainSendQueue → sendInLoop → output callback → Host::outputChanged → BackpressureFeature → setReadPaused。write事件经handleWrite反向减压。原计划背压直接在connection，当前已迁移Host feature，transport保留硬限和基本暂停。

实际源码节选：[services/gateway/src/net/TcpConnection.cpp](../../../services/gateway/src/net/TcpConnection.cpp)，第 106 行起。

```cpp
        if (data.size() > kHardOutputLimit - m_pendingBytes)
        {
            m_acceptingSends = false;
            overflow = true;
        }
        else
        {
            // Only ingress buffers are mutable; the owner has not
            // borrowed this tail for a socket write.
            if (!m_sendQueue.empty() &&
                m_sendQueue.back().size() + data.size() <= 64 * 1024)
            {
```

实际源码节选：[services/gateway/src/net/BackpressureFeature.cpp](../../../services/gateway/src/net/BackpressureFeature.cpp)，第 31 行起。

```cpp
    if (!m_paused && bytes >= m_high)
    {
        m_paused = true;
        m_timer = control.scheduleAt(
            ConnectionClock::now() + m_timeout,
            [](ConnectionChannel& c)
            {
                c.context().rejections->record(
                    RejectionReason::SlowClient
                );
                std::cerr << "connection slow client timeout id="
                          << c.context().connectionId << '\n';
                c.close();
            }
        );
        control.setReadPaused(ReadPauseReason::Backpressure, true);
    }
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "TcpServerPreservesRandomByteStream|TcpServerDisconnectsSlowClient|PacketBuffer|ConnectionHost|Backpressure|TcpServerWorkers_(stream|slow)"
```

随机字节流必须逐字节比对，不只比总长度；不读客户端持续发送应达到慢超时/硬限并关闭。并发send检查已接受数据不丢不重，跨线程总pending始终受限。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 短读为何不等于EAGAIN？
2. pending为何含ingress？
3. 清背压为何不能直接resume？
4. 如何构造output callback同步close的测试？

## H. 不依赖 AI 的实践任务

用假scheduler测high=64/low=16，输入63、64、40、16再触发超时；同时保留另一个暂停原因。验收：只装一个timer，低位取消，清背压不恢复其他暂停，close恰好一次。

## I. 实现状态

- **已实现且有证据：** ET drain、短写缓存、软水位/硬限与慢读超时。
- **已被重构替换：** 策略从TcpConnection上移Host。
- **待验收：** 随机流/慢客户端场景已由本轮统一套件通过；长时资源曲线仍待归档。

**本轮已执行的共享证据：** TcpServerPreservesRandomByteStream、TcpServerDisconnectsSlowClient，均在 [CTest控制台](../evidence/ctest-console.log) 标记Passed；准确运行范围与两项fd耗尽例外见 [验证记录](../evidence/验证记录.md)。这不改变“本页未单独重跑命令”的说明。

### 原计划阅读与个人训练边界

原理阅读：[epoll(7)](https://man7.org/linux/man-pages/man7/epoll.7.html) + [tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html)：ET、partial send、内核缓冲与错误语义

成熟源码阅读：[muduo Channel.cc](https://github.com/chenshuo/muduo/blob/master/muduo/net/Channel.cc)：读 handleEventWithGuard，写 owner 生命周期不变量

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[Transport生命周期](../04-Transport与连接生命周期.md)。
