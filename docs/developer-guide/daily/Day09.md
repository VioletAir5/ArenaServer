# Day09｜2026-10-05 周一｜用 ADR 决定自研 Reactor 与 Asio 的边界

[Day08](Day08.md) · [逐日目录](README.md) · [Day10](Day10.md)

## A. 当天工程目标

**原计划主线：** 保留自研核作学习证据；新增 Asio transport adapter；写 ADR-002 和迁移测试

**原计划硬验收：** 同一 PacketCodec 在两种 transport 上通过；ADR 写清收益、风险与退出策略

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

io_context是异步完成处理器的调度环境，run驱动handler；executor决定在哪里执行，strand保证序列化但本身不是线程。当前项目还有更强约束：一个context只由一个owner线程run。异步函数返回时IO尚未结束，buffer须活到handler完成。

## C. 需求拆解

1. 先抽ITransport的send/shutdown/close/pauseRead/resumeRead/pendingBytes/id，协议只接ConnectionChannel，不向下dynamic_cast。
2. AsioConnect保存socket/strand/timer，start必须在callback装配后且具有shared ownership。
3. readNext只允许一个read in-flight，捕获shared buffer与weak connection；完成后把借用span交Host。
4. send复制到入口队列，由owner单写流水线发送；后续Day10补取消和偏移。
5. 两adapter使用同一HandlerFactory、PacketCodec与跨transport测试；ADR记收益、owner限制、关闭差异和退出方案。

## D. 核心实现原理

自研Reactor面向“就绪”：epoll告诉可读，再自行read到EAGAIN；Asio面向“异步完成”：发起async_read_some，handler接收error与bytes。底层可都基于epoll，但上层生命周期责任不同，不能把handler当成read系统调用的同步返回。

当前Asio read handler捕获weak self和shared buffer；连接被registry删除后，buffer仍可支持未完成IO，weak lock失败即退出。把buffer放栈上会UAF；把所有handler都强捕获self虽能保活却可能拖住关闭，当前TCP adapter选弱回调加独立buffer。

Host使协议不认识具体backend，packet policies与request dispatcher可复用。替代“直接用Asio替换所有Reactor”减少代码维护，但丢失学习核和对照基线；当前两套backend并存意味着需要一致性测试，并非维护免费。

## E. 对照当前真实源码

链路：AsioTcpServer accept → owner handoff → AsioConnect/Host → start → async_read_some → deliverRead → Host::received → ArenaProtocol。当前名字是AsioConnect，不是AsioTcpConnection；不应创造不存在的类。

实际源码节选：[services/gateway/include/net/AsioConnect.h](../../../services/gateway/include/net/AsioConnect.h)，第 24 行起。

```cpp
// Run the context on exactly one owner thread. Construct, start,
// mutate (except send), and finally release on that thread. send()
// copies and queues bytes from any thread; foreign callers need
// shared ownership. id() is also cross-thread safe. start() follows
// callback setup and requires shared ownership.
/** @brief Owns one Boost.Asio TCP connection and its asynchronous
 * I/O. */
class AsioConnect final
    : public ITransport,
      public std::enable_shared_from_this<AsioConnect>
{
```

实际源码节选：[services/gateway/src/net/AsioConnect.cpp](../../../services/gateway/src/net/AsioConnect.cpp)，第 366 行起。

```cpp
    m_socket.async_read_some(
        boost::asio::buffer(*buffer),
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
                    return;
                }
                if (self->m_state == State::Closed)
                {
                    return;
                }
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "ITransportTest|AsioConnectTest|PacketCodecTransport_|ConnectionContextTransport_"
```

同一个帧序列在epoll/asio、0/4worker下应相同；验证分片、非法头、关闭后late read、owner析构。先列ctest -N确认名称；backend正确性不能由单backend测试推出。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. strand为何不是专用线程？
2. 为什么handler要独立持buffer？
3. Host如何让PacketCodec不知道Asio？
4. 两个线程run同一context是否符合本项目契约？

## H. 不依赖 AI 的实践任务

独立写FakeTransport驱动Host，按任意片段送入同一ArenaProtocol，再用真实epoll/asio重复。约束协议不include具体adapter。验收响应字节一致、关闭一次，测试能在无socket时验证协议。

## I. 实现状态

- **已实现且有证据：** ITransport、Asio adapter、Host与统一协议和跨backend测试定义。
- **已被重构替换：** adapter不再拥有Arena协议和业务Feature。
- **无法确认：** 原ADR-002当日交付和迁移收益量化；跨backend协议回归已由本轮统一套件执行，并存不代表Asio一定更快。

### 原计划阅读与个人训练边界

原理阅读：[Boost.Asio Basic Anatomy](https://www.boost.org/latest/doc/html/boost_asio/overview/basics.html)：io_context、executor、handler 生命周期

成熟源码阅读：[Asio chat_server.cpp](https://github.com/boostorg/asio/blob/master/example/cpp11/chat/chat_server.cpp)：追 accept→read→broadcast→串行 write

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[Transport生命周期](../04-Transport与连接生命周期.md)。
