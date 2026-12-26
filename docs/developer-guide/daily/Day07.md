# Day07｜2026-10-03 周六｜连接生命周期与优雅关闭

[Day06](Day06.md) · [逐日目录](README.md) · [Day08](Day08.md)

## A. 当天工程目标

**原计划主线：** 补齐半关闭、RST、超时、服务停止状态机和 callback guard

**原计划硬验收：** 覆盖 peer close/RST/server stop；连接对象只析构一次；未完成回调安全返回

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

TCP半关闭允许发送FIN后继续接收；shutdown(SHUT_WR)和close不等价。RST是异常终止；MSG_NOSIGNAL避免写失败产生SIGPIPE。shared_ptr只保寿命，不能保成员线程安全；Channel::tie在分发时lock弱引用，不能替代owner注销。

## C. 需求拆解

1. 列Connected、PeerHalfClosed、WriteDraining、WriteDrainingPeerClosed、WriteHalfClosed、Disconnected六态，逐个推read=0/shutdown/writeEmpty/fatal。
2. close先置Disconnected，拒新send并清ingress，再通知owner；重复close无操作。
3. 延迟到事件退栈后移除：撤timer、removeChannel、清Host/回调，最后放Socket/Lease。
4. Host用eventDepth延迟onClosed，避免receive里close时协议成员当场释放。
5. server stop先停止accept，Host drain拒新请求但允许已接收回复；grace期限到强关，清完连接再join workers。

## D. 核心实现原理

EOF时pending>0要继续发送已接受输出；local shutdown先拒新send并排空，发FIN后继续读至EOF或服务期限。RST/致命IO错误则丢剩余输出并关闭，是明确失败终局。

TcpConnection::close不直接close fd，worker registry在owner延迟注销Channel再释放Socket。epoll DEL不能撤回当前已复制事件；EventLoop使active vector残留指针失效，tie使正在回调的对象存活，两个机制保护不同窗口。

立即销毁容易UAF与fd重用误投递；无限强捕获异步self则可能让取消回调长期保活甚至成环。当前registry强拥有、回调弱观察，必须守owner最终释放。

## E. 对照当前真实源码

链路：Channel → handleRead/handleError → close → TcpServer::Worker::deferRemoval → removeClosedConnections → removeChannel → registry erase。协议关闭经Host::transportClosed → finishEvent → notifyClosed → ArenaProtocol::stop。

实际源码节选：[services/gateway/src/net/TcpConnection.cpp](../../../services/gateway/src/net/TcpConnection.cpp)，第 482 行起。

```cpp
void TcpConnection::close()
{
    if (m_state == TcpConnectionState::Disconnected)
    {
        return;
    }

    m_state = TcpConnectionState::Disconnected;
    {
        std::lock_guard lock(m_sendMutex);
        m_acceptingSends = false;
        m_sendQueue.clear();
        m_sendDrainPosted = false;
        m_pendingBytes = 0;
    }

    // The close callback arranges owner-side Channel removal and
    // final release after the active event dispatch. Do not close the
    // fd here.

    if (m_closeCallback)
    {
        m_closeCallback(this);
    }
```

实际源码节选：[services/gateway/include/net/ConnectionHost.h](../../../services/gateway/include/net/ConnectionHost.h)，第 99 行起。

```cpp
    /// Delays close hooks until the outermost callback returns.
    unsigned m_eventDepth{0};
    /// Independent causes that must all clear before reads resume.
    std::uint32_t m_pauseReasons{0};
    /// Coalesces output changes caused by synchronous read/write
    /// reentry.
    std::size_t m_reportedOutput{0}, m_nextOutput{0};
};
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "ConnectionOwnership|ConnectionLifecycle|ConnectionHost|TcpServerHandlesPeerReset|TcpServerGracefulStop|MessageDrain|ApplicationLifecycle"
```

分别FIN、SO_LINGER=0 RST、慢读drain、stop期限、callback中close与重复close。验收registry/admission归零、析构owner正确、关闭回调一次，已接受回复符合drain契约；ASan/TSan分目录。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. EOF时pending>0为何不立即删？
2. tie和removeChannel各解决什么？
3. close为何不直接关fd？
4. 先join worker后清连接有何问题？

## H. 不依赖 AI 的实践任务

独立写六态表和无socket随机事件模型。验收Disconnected不可恢复、FIN最多一次、shutdown拒新send，每份已接受字节最终发送或明确丢弃。

## I. 实现状态

- **已实现且有证据：** 六态半关闭、幂等close、deferred removal、Host退栈保护与grace期限。
- **已被重构替换：** 协议stop从transport上移。
- **待验收：** 已有FIN/RST/stop与所有权回归已由本轮统一套件执行；独立ASan/TSan及长时组合仍待验收。

### 原计划阅读与个人训练边界

原理阅读：[socket(7)](https://man7.org/linux/man-pages/man7/socket.7.html) + [tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html)：shutdown、close、SO_LINGER 与 TIME_WAIT

成熟源码阅读：[muduo Channel.cc](https://github.com/chenshuo/muduo/blob/master/muduo/net/Channel.cc) + [muduo TcpServer.cc](https://github.com/chenshuo/muduo/blob/master/muduo/net/TcpServer.cc)：找 tie、removeConnection、线程亲和

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[连接生命周期](../04-Transport与连接生命周期.md)。
