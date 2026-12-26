<table-of-contents />


> 当前实现核对：2026-10-25。原生 epoll、Boost.Asio TCP、Boost.Beast WebSocket 都接入 ConnectionHost；它们的底层关闭机制并不相同。先读 [03](03-Linux与Reactor底层.md)，再读本章与 [05](05-Gateway与连接治理.md)。

## 1. 设计背景与接口边界

协议关心收到字节、发送响应、暂停读取、关闭；它不应依赖 epoll mask 或 Beast stream。当前 `services/gateway/include/net/ITransport.h` 封装字节传输；`services/gateway/include/net/ConnectionChannel.h` 则是 Host 提供给协议的 owner 操作界面。ConnectionHost **不继承 ITransport**，这项边界有静态测试。

把所有能力都放 TcpConnection 可以减少对象数，却会让认证、组帧、限流和底层 socket 生命周期绑死；把业务拿到 shared_ptr<ITransport> 后任意跨线程调用则误把共享生命期当成同步。当前选择 Host 独立管协议，Transport 只管 I/O，跨线程业务返回走 poster。代价是 callback 接线和 teardown 分为多层，必须逐层理解。

<table header-row="true">
	<tr>
		<td>ITransport 操作</td>
		<td>真实契约</td>
	</tr>
	<tr>
		<td>id</td>
		<td>连接生命期稳定、非零、process-wide；不是 fd</td>
	</tr>
	<tr>
		<td>send(span)</td>
		<td>返回前发送或复制输入；调用者可立即释放输入；超发送硬上限关闭</td>
	</tr>
	<tr>
		<td>shutdown</td>
		<td>拒收新 send，排空已收输出；TCP 发 FIN 后继续读到 peer EOF，WS 开始 Close 流程</td>
	</tr>
	<tr>
		<td>close</td>
		<td>逻辑关闭、幂等，不保证排空；owner 负责后续注销/回收</td>
	</tr>
	<tr>
		<td>connected</td>
		<td>逻辑关闭之前为 true，包括 draining / 半关闭；不等于还接受新 send</td>
	</tr>
	<tr>
		<td>pauseRead / resumeRead</td>
		<td>暂停交付；恢复要处理已经到达的数据</td>
	</tr>
	<tr>
		<td>pendingBytes</td>
		<td>已接受但尚未观察成功写出的字节，包括异步在途写；不是对端已消费数</td>
	</tr>
</table>

一般操作和最终释放要求 owner。原生/Asio TCP 的 send 有明确并发入口，id 不可变；不要把这些例外扩展为所有方法线程安全。WS 的实现包含同步发送队列，但通过协议仍应使用 Host poster，不依赖匿名内部类的额外能力。

## 2. 字段、状态和所有权

### 2.1 谁拥有连接

```mermaid
flowchart LR
    S[Server 或 Worker 连接表] -->|shared| H[ConnectionHost]
    H -->|shared| T[ITransport 具体实现]
    H -->|handler 强持有| P[ArenaProtocol 或其他协议状态]
    T -.弱引用回调.-> H
    S -->|shared| L[AdmissionController Lease]
    C[外线程 completion] --> M[Mailbox 与 weak State]
    M -.owner 上提升 weak.-> H
```

原生和 Asio Worker Entry 中 transport 是裸观察指针，Host 才是 owning shared_ptr；Entry 声明 admission 在前、host 在后，正常逆序析构使 Host/Transport 的 owner 引用先释放，再归还租约。WS 在途 handler 会额外强持 Transport，见下文，不能把 TCP 的精确析构次序无条件套过去。

`services/gateway/src/net/ConnectionId.cpp` 用原子 CAS 递增 uint64_t。relaxed 足够分配唯一序号，因为这里不发布其他对象状态；耗尽后留 0 哨兵并抛出，不回绕复用。fd 可立即复用，connectionId 不作为 fd 处理。Server 本地 ticket 用来记接入账本，和业务 connectionId 也不是同一个序号。

### 2.2 TCP 共同状态机

原生 `services/gateway/include/net/TcpConnection.h` 与 AsioConnect::State 同构，终态分别叫 Disconnected / Closed。

```mermaid
stateDiagram-v2
    [*] --> Connected
    Connected --> PeerHalfClosed: peer EOF 且尚有输出
    Connected --> WriteDraining: 本地主动 shutdown
    PeerHalfClosed --> WriteDrainingPeerClosed: 本地 shutdown
    WriteDraining --> WriteDrainingPeerClosed: peer EOF
    WriteDraining --> WriteHalfClosed: 输出归零并 SHUT_WR
    WriteDrainingPeerClosed --> Closed: 输出归零并 SHUT_WR
    PeerHalfClosed --> Closed: 已接受输出归零
    WriteHalfClosed --> Closed: peer EOF
    Connected --> Closed: 无输出的 EOF 或错误或 close
    WriteDraining --> Closed: RST 或超时或 close
```

这里 Closed 概括两个类的终态。connected 为 true 的 WriteHalfClosed 已经禁止新发送，但底层仍须观察读 EOF。Host graceful drain 时丢弃新应用输入而保留原生读取，以便 FIN 不被旧暂停原因藏住。

### 2.3 字段不变量

<table header-row="true">
	<tr>
		<td>实现</td>
		<td>字段</td>
		<td>作用 / 不变量</td>
	</tr>
	<tr>
		<td>TcpConnection</td>
		<td>m_socket / m_channel</td>
		<td>同 owner 构造；Channel 注册先于分发，注销先于最终释放</td>
	</tr>
	<tr>
		<td>TcpConnection</td>
		<td>m_inputBuffer / m_outputBuffer</td>
		<td>owner 专属；输入 view 仅 callback 期间有效；输出保存短写尾部</td>
	</tr>
	<tr>
		<td>TCP 两实现</td>
		<td>m_sendMutex / m_sendQueue / m_pendingBytes</td>
		<td>并发 send 的 ingress；pending 同时覆盖未 drain 队列和 owner 输出</td>
	</tr>
	<tr>
		<td>TCP 两实现</td>
		<td>m_acceptingSends / m_sendDrainPosted</td>
		<td>与 ingress 共锁；shutdown 后不再接受；合并 drain 通知</td>
	</tr>
	<tr>
		<td>TcpConnection</td>
		<td>m_reading / m_drainingSends</td>
		<td>防同步 callback 递归使缓冲 view 失效或重复 drain</td>
	</tr>
	<tr>
		<td>AsioConnect</td>
		<td>m_strand / m_owner</td>
		<td>strand 串行 handler；项目还要求固定一个 run 线程</td>
	</tr>
	<tr>
		<td>AsioConnect</td>
		<td>m_input / m_readState</td>
		<td>共享 8192 字节 read buffer；Idle→InFlight→Ready→Delivering→Idle</td>
	</tr>
	<tr>
		<td>AsioConnect</td>
		<td>m_output / m_frontOffset / m_writing</td>
		<td>同时至多一个异步写；在途 front 不可扩容/改写；offset 仅按实际完成数推进</td>
	</tr>
	<tr>
		<td>AsioConnect</td>
		<td>m_idleTimer / m_lastActivity</td>
		<td>读写成功字节更新时间，timer 到期重算真正空闲时长</td>
	</tr>
</table>

## 3. 重点函数逐步教学

### 3.1 TcpConnection::send / drainSendQueue / sendInLoop

定义：`services/gateway/src/net/TcpConnection.cpp:81`。调用者可以是 owner 的 Host::send 或持有 shared 所有权的外线程。输入 span 必须在本次调用中有效；空数据无事发生。

1. 判断 owner，外线程没有 shared ownership 则抛逻辑错误；owner 临时 keepAlive 防 output callback 释放外部引用。
2. 锁 ingress，检查 acceptingSends，再以 `size > limit - pending` 判溢出，避免加法溢出。
3. 复制字节，尽量合并不超过 64KiB 的 ingress 尾块；增加 pending；外线程只安排一次 weak drain。
4. owner 直接 drain；外线程 queueInLoop。drain 交换整个 ingress 到局部队列，锁外调用 sendInLoop。
5. 若 owner 输出空，循环 send(MSG_NOSIGNAL)；成功推进指针并扣 pending，EINTR 重试，EAGAIN 留尾部到 outputBuffer。
6. 输出未空启用 EPOLLOUT，后续 handleWrite 继续；每次变更通知 Host 水位。

分配发生在复制 vector/deque、owner buffer 增长、任务捕获；锁只包共享入口和字节账本，不包 socket I/O 或业务 callback。超限 owner close，外线程排 close，后续 send 被 acceptingSends 拒绝。错误收束到 handleIoError → close。最易错的是只数 outputBuffer，漏掉尚未进入 owner 的 ingress；或者发送时改写在途缓冲。

实际源码节选，`services/gateway/src/net/TcpConnection.cpp` 第 106 行附近：

```c++
if (data.size() > kHardOutputLimit - m_pendingBytes)
{
    m_acceptingSends = false;
    overflow = true;
}
```

“并发发送保持顺序”指按 ingress mutex 获得的接收顺序形成一条有序字节流；不同生产者同时调用没有外部预先确定的全序。应用要跨调用维持业务先后，必须在应用层定义顺序。

### 3.2 TcpConnection::handleRead / handleWrite / finishShutdownWrite

定义：`services/gateway/src/net/TcpConnection.cpp:300`。由 Channel owner callback 调用；handleRead 无参数，使用 8192 栈 buffer，追加到有界 PacketBuffer 后调用 message callback，随后消费该次全部可读数据。真正跨 read 保留半帧的是 FrameProtocol 的 PacketCodec，不是 Transport inputBuffer。

读 n>0 交付，n==0 是 EOF；EINTR 继续，EAGAIN 返回。EOF 先看状态和 pending：若仍有输出进入 PeerHalfClosed / WriteDrainingPeerClosed，而不是立即丢输出；本地已经 SHUT_WR 则关。写侧按成功 n 扣 pending，EAGAIN 保留未发送数据。输出归零且 WriteDraining 时执行 Socket::shutdownWrite，再进入 WriteHalfClosed 继续读。

pauseRead 取消 EPOLLIN；resumeRead 重订阅并主动 handleRead，以消费 ET 下旧数据。m_reading 阻止 callback 内 resumeRead 再入导致输入 view 被移动。MSG_NOSIGNAL 抑制 SIGPIPE，EPIPE/RST 作为连接错误关闭。handleError 查询 SO_ERROR；若 HUP 却 error=0，仍走 handleRead 排尾数据/EOF。

### 3.3 TcpConnection::close 与 Worker::removeClosedConnections

定义：`services/gateway/src/net/TcpConnection.cpp:482`、`services/gateway/src/net/TcpServer.cpp`。close 先改终态、锁内清 ingress/pending，通知 callback 一次；这里**不关闭 fd**。callback 通知 Host transportClosed，再把 ticket 加入 pendingRemove，queueInLoop 延后回收。

当前事件批次结束后 Worker removeChannel → erase Entry → Host/Transport 释放 → Socket RAII close → onRemoved 向 base 归还本地 ticket。这样 fd 在 Channel 仍可能被本批次引用时不会复用。析构只检查 owner，不自动 unregister；直接构造连接的测试必须自己注销，不能只 reset shared_ptr。

### 3.4 AsioConnect::readNext / deliverRead

定义：`services/gateway/src/net/AsioConnect.cpp:354`。start / 上次交付结束 / resumeRead 调用 readNext；状态允许、未暂停、ReadState=Idle 才启动一次 async_read_some。handler 绑定 strand，捕获 shared read buffer 和 weak connection。

完成后先处理 operation_aborted，再检查 Closed；保存 bytes/error，置 Ready。即使收到数据时已经 pause，buffer 仍保存 Ready 而不启动第二次读。resumeRead 同步 deliverRead。交付先置 Delivering，callback 可暂停/恢复/关闭，结束置 Idle，之后处理 EOF / 错误 / 下一读。必须先交付 bytes 再处理随附错误，不能把 error 当成“本次必定零字节”。

该函数无连接状态锁，因为只有 owner；异步调用分配由 Asio 决定，读 buffer 在构造时 make_shared。callback 异常被抓住并关闭此连接。弱 connection 允许取消后对象先析构；buffer 强引用保证未派发 handler 的内存仍有效。[Boost 1.74 async_read_some 契约](https://www.boost.org/doc/libs/1_74_0/doc/html/boost_asio/reference/basic_stream_socket/async_read_some.html)要求调用者维持底层缓冲生命期，而不是只维持 buffer 描述符。

### 3.5 AsioConnect::writeNext / finishWrite / closeOnce

定义：`services/gateway/src/net/AsioConnect.cpp:463`。writeNext 在 started、未 Closed、未在写且有输出时借用 front+offset 发 async_write_some；handler 强持该 WriteBuffer，弱持连接。完成按 bytes 推 offset、扣 pending，完整 front 才 pop；错误进入 ioError，否则通知水位、继续下一写，再检查 FIN。

不能同时启动两次写，也不能为了合并小包 append 当前在途 front。drainSendQueue 只合并未在途尾块，正是为保护地址稳定。用组合 async_write 可省手工 offset，但仍需队列串行、取消、上限和 drain 状态；当前实现保留 partial-write 控制。

closeOnce 改 Closed，停止入口、清队列和账本，立即 close socket / cancel idle timer，再通知 owner 延后 erase。取消 handler 可能稍后携 operation_aborted 到达；如果 weak 已过期直接返回，若对象仍活再次 closeOnce 幂等。不是“cancel 后回调不再执行”。已关闭路径先检查状态再做账本更新，避免 pending 归零后取消写又减一次。

### 3.6 io_context、executor、strand 与 post

io_context 运行 handler；executor 指定执行上下文；strand 保证其 handler 不同时执行，不保证固定 OS 线程。项目额外明确每个 worker context 只由一个线程 run，构造、状态改变和最后释放都在该线程。因此不能只加一个 strand 就把 context.run 改成多线程池；requireOwner 会拒绝或析构 terminate。[Boost strand 契约](https://www.boost.org/doc/libs/1_74_0/doc/html/boost_asio/reference/strand.html)只承诺串行调用。

当前 scheduler 使用 post，确保真正延后；原生 runInLoop 在 owner 会同步执行。Asio dispatch 可能内联，换用时会改变重入性质。AsioWorker::dispatch 是项目自定义函数：零 worker 模式直接 action，独立 worker 模式 post，不要把它与 boost::asio::dispatch 的具体规则混为一谈。

## 4. Beast WebSocket 的额外状态机

匿名 `services/gateway/src/net/WebSocketServer.cpp:52` 不能从外部头文件直接实例化。状态：ReadingHttp → Upgrading → Open → Draining / ClosePendingWrite → CloseHandshake → Closed。

HTTP parser 头上限 8192、body 上限 0；只接受 `/ws` 与配置 Origin 的 Upgrade；5 秒握手计时。binary 才交付业务；message 上限 256KiB+8，仍需通过 Arena PacketCodec，不能把一个 WS message 自动当成合法 Arena frame。

readNext / onRead / deliverRead 用 reading、readReady、delivering 避免重叠读与同步重入。暂停时已完成 message 保留；draining 时消耗数据但继续处理控制/close。writeNext 同时一个 Beast async_write，handler 强持 front 和 self。shutdown 排空全部已接受输出后发 normal close；策略 close 丢弃尚未在途输出，保留在途 front 到完成，避免 close 与数据写重叠。close timeout 为 5 秒，Server grace 可更早 abort。

与 TCP 不同，WS handler 强持 self；abort 立即关底层 socket并移除表项，取消 handler 可能仍保活 transport 到后续派发。Host 可先释放并归还租约，fd 已关，但不能宣称此时所有 handler buffer 都已释放。

Beast 1.74 的 [async_close 契约](https://www.boost.org/doc/libs/1_74_0/libs/beast/doc/html/beast/ref/boost__beast__websocket__stream/async_close.html)要求关闭开始后不再启动数据写；当前 startClose 等 in-flight write 完成再 performClose。项目在 async_close completion 里 abort 底层连接；因此“发起 Close”与“已证明双方完整握手”必须分开，测试应观察对端 close code 和断开，而不只看函数被调用。

## 5. 接入、交接与完整时序

```mermaid
sequenceDiagram
    participant B as Base Listener
    participant W as Owner Worker
    participant H as ConnectionHost
    participant T as Transport
    participant P as Protocol
    B->>B: 本地容量与 AdmissionLease
    B->>W: 交接唯一 socket 或 AcceptedFd
    W->>T: owner 构造与注册
    W->>H: 构造并装弱回调
    W->>W: 插 Entry
    W->>H: start
    H->>P: onStarted
    T->>H: received 借用字节
    H->>P: onMessage
    P->>H: send 复制响应
    H->>T: send
    H->>P: onDraining
    P-->>H: 既有请求响应已入发送队列
    H->>T: shutdown 排空与 FIN 或 Close
    T->>H: transportClosed
    H->>P: onClosed 外层事件退栈后
    W->>W: 注销并 erase
    W-->>B: 归还本地 ticket
```

Asio 不把整个 socket 跨 context 移动：base 的 socket.release 得 native fd，AcceptedFd RAII 包住；worker 新建绑定自身 context 的 socket 后 assign，成功才 take。这样原 Asio service 不在错误线程析构。失败时 holder 关 fd、租约回收、ticket 被撤销，详见 AsioTcpServer.cpp。

## 6. 极端情况与设计限制

<table header-row="true">
	<tr>
		<td>情况</td>
		<td>当前路径 / 需要警惕</td>
	</tr>
	<tr>
		<td>重复 close</td>
		<td>各层终态保护与 once 通知；不应重复删除/扣账</td>
	</tr>
	<tr>
		<td>peer FIN 后尚有 ingress</td>
		<td>pending 同时数 ingress，先 flush 再关；不能只看 owner output 是否空</td>
	</tr>
	<tr>
		<td>本地 FIN 后 peer 继续发</td>
		<td>Transport 可继续读；Host drain 不再受理应用请求</td>
	</tr>
	<tr>
		<td>RST</td>
		<td>原生 SO_ERROR / read error，Asio connection_reset，WS error，均收束关闭</td>
	</tr>
	<tr>
		<td>慢客户端</td>
		<td>512KiB 暂停、256KiB 恢复、5秒水位超时、1MiB 硬限，策略见 05</td>
	</tr>
	<tr>
		<td>callback 内 close 并释放外部引用</td>
		<td>原生 Channel tie / keepAlive；Asio handler 临时 self 与强 buffer；Host eventDepth</td>
	</tr>
	<tr>
		<td>外线程最后释放 TCP 对象</td>
		<td>析构检查 owner 并 terminate；shared_ptr 不是许可</td>
	</tr>
	<tr>
		<td>Asio stop 直接 context.stop</td>
		<td>可遗弃已就绪取消完成，buffer 活到 context 销毁；当前 worker cleanup 释放 work guard 让 run 自然排完</td>
	</tr>
	<tr>
		<td>原生 Loop 先退出再排 cleanup</td>
		<td>cleanup future 可能永远等；Server 必须先 owner cleanup 再 stop worker</td>
	</tr>
	<tr>
		<td>WS 错误握手 / 超长帧</td>
		<td>HTTP 错误响应后 abort、Beast message_too_big 收束；不是通用 TCP 半关闭</td>
	</tr>
</table>

## 7. 测试、注入与验证范围

本次主控实测：gcc15构建成功，593项中591通过，两项fd耗尽测试及重试失败于 Sanitizer pipe CHECK；no-ubsan定向同两项2/2通过。未运行ASan/TSan/perf/gdb；不能据此声称全绿或证明全部并发无竞态。

本章未独立运行测试，实际集中结果见 [验证记录](evidence/验证记录.md) 与 [11](11-测试性能与故障排查.md)。现有 `tests/gateway/net/ConnectionLifecycleTest.cpp` 覆盖并发 send、外线程入口未 drain 前 FIN、SIGPIPE、半关闭、慢端；`tests/gateway/net/AsioConnectTest.cpp` 覆盖短写、暂停在途读、取消后不保活连接、callback 自释放；`tests/gateway/net/WebSocketIntegrationTest.py` 验证升级与帧界限。它们不是自动证明全部竞态的形式化证明。

```bash
ctest --preset gcc15 -R 'TcpConnectionTest|AsioConnectTest|ConnectionOwnership|ITransportTest' --output-on-failure
ctest --preset gcc15 -R 'WebSocketTransport_HandshakeLimits|TcpServerHandlesPeerReset|MessageDrainTransport' --output-on-failure
```

最小测试：把 SO_SNDBUF 缩为 4096，发送 512KiB，peer 分批读取；预期完整有序且 pending 归零后才观察 FIN。取消测试在 start 后 close/reset，先断言 weak 过期再 pump context，验证 handler buffer 仍安全；参考 CancelledIoDoesNotRetainConnection。RST 用测试 peer 的 SO_LINGER(1,0) 后关闭；只断言连接被清理，不要求 TCP RST 能强制返回一个固定异常文本。

ASan/UBSan 适合在 callback 自释放、fd churn 场景检查；TSan 要同时覆盖外线程 ingress 和 shutdown。这里没有独立加跑ASan/TSan；默认含UBSan的统一结果及其两项例外见验证记录。没有测试可仅凭“多运行几次没崩”证明关闭竞争完全消失。

## 8. 不依赖 AI 的实践

自测：为什么 connected 不等于可 send？为什么 peer FIN 后还能写？pending 为何包含 ingress？取消后为什么仍保留 buffer？strand 为什么不能代固定 owner？原生 close 为何不直接 close fd？

最小练习：用 socketpair 实现一个带 Connected / Draining / HalfClosed / Closed 的字节 Transport，仅支持一个 owner；测试短写、EAGAIN、peer FIN、重复 close 和输入 span 即时释放。

工程扩展：为 ITransport 新增 TLS Adapter，先写 owner 与读写取消契约，不把 TLS record 当 Arena frame。验收：shutdown 排空、握手 deadline、取消后 buffer 生存、1MiB 入口硬限、协议共用、测试 matrix 覆盖。保护唯一写链、借用 view 不外逃、owner 最后释放、ticket 与 fd 不混淆、close 通知只一次。

继续阅读：[05 Gateway 治理](05-Gateway与连接治理.md) · [06 协议](06-协议编解码与消息分发.md) · [10 并发](10-并发调度与线程安全.md)。
