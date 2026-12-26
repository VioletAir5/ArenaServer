# Day10｜2026-10-06 周二｜Session 串行发送队列与取消

[Day09](Day09.md) · [逐日目录](README.md) · [Day11](Day11.md)

## A. 当天工程目标

**原计划主线：** 实现每连接 send queue、strand、operation_aborted 分支、统一 close once

**原计划硬验收：** 并发调用 send 不并发 async_write；断开后队列释放；取消路径测试全绿

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

同socket不能无控制地重叠多个写操作，否则buffer顺序和offset难以保证。strand提供handler互斥，但foreign send仍需安全入口。取消意味着最终handler可能带operation_aborted运行，不意味着handler从宇宙消失；关闭幂等与buffer保活必须独立成立。

## C. 需求拆解

1. ingress队列用mutex保护并累计pending，上限1MiB；首次入队post一个drain，不为每包重复post。
2. owner m_output保存shared WriteBuffer，frontOffset指向队首尚未写部分，m_writing标单个在途write。
3. writeNext发async_write_some；handler减pending并推进offset，队首写完pop后才发下一笔。
4. closeOnce先置Closed，再拒send/清队列/关socket/撤timer，回调最多一次。
5. read状态Idle/InFlight/Ready/Delivering分开，暂停时完成数据留Ready，resume只交付一次；取消与暂停不能丢已完成数据。

## D. 核心实现原理

writeNext发起时复制shared buffer到handler，即使closeOnce清空m_output，在途内核IO的内存仍有效。handler先weak lock、检查operation_aborted/Closed，避免触碰已清空的队列与offset。错误分支在处理剩余状态前必须明确terminal；不能用“取消无回调”省略测试。

AsioConnect同样有TCP半关闭六态，shutdown先拒新send并drain，finishWrite负责最终SHUT_WR或close。m_pendingBytes跨线程受mutex保护，m_frontOffset/m_writing只owner访问；strand并不赋予任意线程调用close的权限，requireOwner仍在。

替代async_write组合操作会替你完成全buffer写，但队列顺序、总字节预算、关闭和buffer生命周期仍由应用负责；当前async_write_some显式管理offset，便于和Reactor对照。

## E. 对照当前真实源码

链路：send → ingress → strand post drain → m_output → writeNext → async_write_some completion → offset/pending更新 → finishWrite/writeNext。close路径含socket.close与timer.cancel，server延迟map erase。

实际源码节选：[services/gateway/src/net/AsioConnect.cpp](../../../services/gateway/src/net/AsioConnect.cpp)，第 226 行起。

```cpp
void AsioConnect::closeOnce()
{
    requireOwner();
    if (m_state == State::Closed)
    {
        return;
    }
    auto keepAlive = weak_from_this().lock();
    m_state = State::Closed;
    {
        std::lock_guard lock(m_sendMutex);
        m_acceptingSends = false;
        m_sendQueue.clear();
        m_sendDrainPosted = false;
        m_pendingBytes = 0;
    }
    boost::system::error_code ignored;
    m_socket.close(ignored);
    m_idleTimer.cancel(ignored);
    m_output.clear();
    m_frontOffset = 0;
    m_readState = ReadState::Idle;
    // In-flight handlers retain their buffers, never the connection.
    // Notify once; the server defers map erasure until dispatch
    // returns.
    if (m_closeCallback)
    {
        auto callback = m_closeCallback;
```

实际源码节选：[services/gateway/src/net/AsioConnect.cpp](../../../services/gateway/src/net/AsioConnect.cpp)，第 472 行起。

```cpp
    const auto offset = m_frontOffset;
    m_socket.async_write_some(
        boost::asio::buffer(
            buffer->data() + offset,
            buffer->size() - offset
        ),
        boost::asio::bind_executor(
            m_strand,
            [weak = weak_from_this(), buffer](
                boost::system::error_code error,
                std::size_t bytes
            )
            {
                auto self = weak.lock();
                if (!self)
                {
                    return;
                }
                if (error == boost::asio::error::operation_aborted)
                {
                    self->closeOnce();
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "AsioConnectTest|AsioTcpServer_(stream|rst|stop|slow)|ConnectionOwnership"
```

多线程send给带序号的buffer，验证每个buffer内部顺序且无重叠write；在read/write/timer每种in-flight阶段close，随后继续run context处理取消回调。资源耗尽/slow场景分别检查1MiB硬限与释放。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 清output后为什么write buffer仍有效？
2. m_writing何时设/清，为何必须owner？
3. operation_aborted后还可读取队首吗？
4. strand存在为何close仍requireOwner？

## H. 不依赖 AI 的实践任务

给独立FakeAsyncStream加入可控短写和延迟完成，先写7字节、取消、再完成旧handler。验收offset不越界，close一次，队列释放，handler不保活connection，buffer直到完成才销毁。

## I. 实现状态

- **已实现且有证据：** mutex ingress、strand/owner串行写、offset、operation_aborted与closeOnce。
- **命名差异：** 当前transport发送队列不是逻辑玩家Session。
- **待验收：** 现有并发send/取消/半关闭测试已由本轮统一套件执行；独立ASan/TSan报告仍待补。

### 原计划阅读与个人训练边界

原理阅读：[Asio strand](https://www.boost.org/doc/libs/latest/doc/html/boost_asio/reference/io_context__strand.html) + [Asio Cancellation](https://www.boost.org/latest/doc/html/boost_asio/overview/model/cancellation.html)：串行化不是线程，取消不等于回调消失

成熟源码阅读：[Asio cancellation_signal.hpp](https://github.com/boostorg/asio/blob/master/include/boost/asio/cancellation_signal.hpp) + [Asio executor_work_guard.hpp](https://github.com/boostorg/asio/blob/master/include/boost/asio/executor_work_guard.hpp)：解释 cancel slot 与 run 退出条件

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[Transport生命周期](../04-Transport与连接生命周期.md) · [并发调度](../10-并发调度与线程安全.md)。
