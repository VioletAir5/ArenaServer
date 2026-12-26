# Day02｜2026-09-28 周一｜epoll LT Echo 与连接上限

[Day01](Day01.md) · [逐日目录](README.md) · [Day03](Day03.md)

## A. 当天工程目标

**原计划主线：** 实现非阻塞 accept/read/write、fd RAII、连接数上限和 Echo 集成测试

**原计划硬验收：** 1000 连接反复建连无 fd 泄漏；超限连接明确拒绝；ASan 通过

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

fd 是进程描述符表索引，close后数字可被重用；连接必须有独立ID。RAII把关闭责任绑定对象，移动转移责任，复制会双关。LT在条件仍满足时持续报告就绪，非阻塞accept无连接返回EAGAIN；EINTR可重试，read=0表示EOF。

## C. 需求拆解

1. FileDescriptor禁复制、noexcept移动；测试移动赋值先关目标旧fd，源变无效。
2. Socket创建时设置NONBLOCK/CLOEXEC；bind/listen失败保留errno，由RAII回收。
3. Acceptor只负责listener与回调，accept至EAGAIN，把Socket和peer移交owner；拒绝则局部Socket析构。
4. 在昂贵对象创建前预留admission。输入IP不含端口，输出Lease或拒绝；global/IP检查与计数须在同一锁中。
5. Echo回调收到借用字节，send必须复制。注入worker/Host构造异常，检查Socket与Lease归还。

## D. 核心实现原理

检查与增加计数分开会让并发accept越限。AdmissionController在一个mutex事务内做global/IP检查与加计数。Lease先分配再修改计数，避免bad_alloc留下无人归还的名额；m_reserved使被拒Lease析构不减计数。

EMFILE时LT listener持续readable会忙循环。Acceptor关闭reserve fd，accept一个并立即释放，再重开/dev/null；同时禁用读兴趣，timer后重试。该路径保护loop，不保证客户端收到应用层错误。ENFILE/ENOBUFS/ENOMEM也进入资源重试。

替代SO_REUSEPORT能分散accept，但跨listener预算仍需同步。当前AdmissionController可覆盖进程内多入口，不是跨主机配额。

## E. 对照当前真实源码

当前数据连接已ET，本日LT阶段对应listener与历史练习。调用链：epoll_wait → Channel → Acceptor::handleRead → TcpServer::handleNewConnection → tryAcquire → worker handoff → Host。实现文件实际拼写Accptor.cpp，头是Acceptor.h。

实际源码节选：[services/gateway/src/net/Accptor.cpp](../../../services/gateway/src/net/Accptor.cpp)，第 95 行起。

```cpp
void Acceptor::handleRead()
{
    while (m_listening)
    {
        InetAddress peer;
        std::optional<Socket> clientSocket;
        try
        {
            clientSocket = m_listenSocket.accept(&peer);
        }
        catch (const std::system_error& error)
        {
            const int code = error.code().value();
            std::cerr << "accept failed: " << error.what() << '\n';
            if (code == EMFILE || code == ENFILE || code == ENOBUFS ||
                code == ENOMEM)
            {
```

实际源码节选：[services/gateway/src/net/AdmissionController.cpp](../../../services/gateway/src/net/AdmissionController.cpp)，第 81 行起。

```cpp
    auto lease = std::shared_ptr<Lease>(new Lease(m_state, key));
    std::lock_guard lock(m_state->mutex);
    auto& counters = m_state->counters;
    if (counters.active >= m_state->limits.maxConnections)
    {
        ++counters.rejectedTotal;
        ++counters.rejectedGlobal;
        return {};
    }
    const auto found = m_state->perIp.find(key);
    if (found != m_state->perIp.end() &&
        found->second >= m_state->limits.maxConnectionsPerIp)
    {
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build -N -R "FileDescriptor|SocketTest|Admission|TcpServerThousand|TcpServerRejects|FdExhaustion"
ctest --test-dir build --output-on-failure -R "FileDescriptor|SocketTest|Admission|TcpServerThousand|TcpServerRejects|FdExhaustion"
```

验证1000连接后fd回基线、超限计数增加、进程内降低fd限制后listener不忙转且恢复。资源耗尽场景串行隔离，ASan在独立build-asan运行相同子集；不要修改整机限制。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. Lease为何先分配再计数？
2. fd为何不能当永久连接ID？
3. EMFILE只return为何会LT忙循环？
4. Host构造失败由谁归还名额？

## H. 不依赖 AI 的实践任务

写global=3/perIP=2的接入单测，从两个IP并发申请并在创建后阶段抛异常。约束：Lease不暴露可写计数。验收：全部释放active=0，失败不加active，global/IP拒绝可区分。

## I. 实现状态

- **已实现且有证据：** fd RAII、nonblocking accept、global/IP预算与资源重试测试。
- **已被重构替换：** 纯Echo单体阶段，当前是Host/协议组合。
- **待验收：** 1000连接与超限场景已由本轮统一套件通过；ASan仍待独立执行。两项epoll fd耗尽在默认UBSan配置失败，未插桩配置2/2通过，详见验证记录。

**本轮已执行的共享证据：** TcpServerThousandConnectionsNoFdLeak、TcpServerRejectsOverLimit，均在 [CTest控制台](../evidence/ctest-console.log) 标记Passed；准确运行范围与两项fd耗尽例外见 [验证记录](../evidence/验证记录.md)。这不改变“本页未单独重跑命令”的说明。

### 原计划阅读与个人训练边界

原理阅读：[epoll(7)](https://man7.org/linux/man-pages/man7/epoll.7.html) + [socket(7)](https://man7.org/linux/man-pages/man7/socket.7.html)：LT、非阻塞、accept 错误与 EAGAIN

成熟源码阅读：[muduo Acceptor.cc](https://github.com/chenshuo/muduo/blob/master/muduo/net/Acceptor.cc)：追 handleRead 和 EMFILE idle-fd 处理

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[Linux Reactor](../03-Linux与Reactor底层.md) · [连接治理](../05-Gateway与连接治理.md)。
