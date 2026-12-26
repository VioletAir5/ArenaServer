<table-of-contents />


> 当前实现核对：2026-10-25。Gateway 是当前实现服务；TCP Listener 没有统一名为 Listener 的基类，实际入口是 Acceptor、AsioTcpServer::Impl、WebSocketServer::Impl。不要把目标设计中的名称当成已存在类型。

## 1. 为什么分开接入、连接和消息治理

治理有三种时间尺度：连接刚 accept 时限制 socket 数；字节传输期间限制积压和慢客户端；完整帧到达后限制包类型、速率和业务请求。全部混进 TcpConnection 会让不同后端重复实现认证/限流；全部等到 protobuf handler 再做又会过晚占用 fd、buffer、解析 CPU。

当前职责链是 Listener → 本地容量/共享 AdmissionController → Worker Entry / ConnectionHost → Transport 与 Feature → FrameProtocol / PacketPolicy → ArenaProtocol / Dispatcher → Handler。依赖从上层协议指向抽象 ConnectionChannel，不反向暴露 fd。

替代方案：仅每 listener 限额很简单，但 TCP+WS 会各获一份容量；只做全局原子计数无法原子地同时保护每 IP 限额；把 Feature 做全局单例省内存，却让不同连接共享 m_paused / timer / tokens。项目选择共享控制器+租约，连接内 Feature/Policy 独立实例，注册后冻结；代价是每连接对象与共享计数锁。

## 2. 数据结构与不变量

### 2.1 AdmissionController 与 Lease

`services/gateway/src/net/AdmissionController.cpp` 中 State 保存不可变 Limits、mutex、Snapshot、IPv4→计数表。ipKey 使用 sockaddr_in 的二进制地址，不含临时源端口；同 IP 不同端口共用额度。IPv6、代理真实 IP、跨进程分布式额度当前未实现。

<table header-row="true">
	<tr>
		<td>字段</td>
		<td>含义 / 必须保持的性质</td>
	</tr>
	<tr>
		<td>limits.maxConnections</td>
		<td>该共享 controller 覆盖的 TCP/WS 总容量，必须正数</td>
	</tr>
	<tr>
		<td>limits.maxConnectionsPerIp</td>
		<td>同一 IPv4 容量，必须正数</td>
	</tr>
	<tr>
		<td>counters.active</td>
		<td>已成功预留但最后 Lease 尚未释放的数量，包括 worker 交接、WS 升级中</td>
	</tr>
	<tr>
		<td>perIp[ip]</td>
		<td>与 active 相同口径的分 IP 计数；归零即 erase，不能无限积累已离线 IP</td>
	</tr>
	<tr>
		<td>counters.peak / rejected*</td>
		<td>历史峰值和拒绝原因；local/global/perIp 不同边界</td>
	</tr>
	<tr>
		<td>Lease::m_reserved</td>
		<td>只有全部计数提交成功才置 true；未成功租约析构不扣账</td>
	</tr>
	<tr>
		<td>Lease::m_state</td>
		<td>shared 持 State，controller 先销毁也能安全归还</td>
	</tr>
</table>

Lease 对象不是可拷贝的计数票据；外部共享的是 shared_ptr<Lease>，只有最后引用析构才归还一次。accepted holder 和 Entry 可能暂时共享，但绝不能每份 shared_ptr 各扣一次。

### 2.2 ConnectionHost

`services/gateway/include/net/ConnectionHost.h` 把四组状态组合在一个 owner 对象中：

<table header-row="true">
	<tr>
		<td>字段组</td>
		<td>用途与不变量</td>
	</tr>
	<tr>
		<td>m_transport / m_context / m_scheduler / m_handler</td>
		<td>构造必须非空，transport id 与 context id 一致；Host 持有 Transport/协议，不把 socket 暴露给协议</td>
	</tr>
	<tr>
		<td>m_started / m_features.m_sealed</td>
		<td>start 一次，Feature 只能 start 前注册</td>
	</tr>
	<tr>
		<td>m_closing / m_closed / m_closedNotified</td>
		<td>请求关闭、收到 Transport 关闭、已经通知协议是三个时刻；onClosed 一次</td>
	</tr>
	<tr>
		<td>m_draining / m_writeShutdown</td>
		<td>停止新请求但允许旧请求回复；协议 drain 后只 shutdown 写一次</td>
	</tr>
	<tr>
		<td>m_eventDepth</td>
		<td>外层 callback 未退栈时不调用关闭 hook，防重入清掉正在使用的协议状态</td>
	</tr>
	<tr>
		<td>m_pauseReasons</td>
		<td>Backpressure=1 / Application=2；全部原因清零才恢复读取</td>
	</tr>
	<tr>
		<td>m_notifyingOutput / m_reportedOutput / m_nextOutput</td>
		<td>合并同步读写重入引发的水位变化，不递归走 Feature 链</td>
	</tr>
	<tr>
		<td>m_mailbox</td>
		<td>外线程 completion 安全入口；独立 mutex，最多 256 个等待外线程 action</td>
	</tr>
</table>

`services/gateway/include/net/ConnectionContext.h` 的 id、peer、acceptedAt 为不可变 admission 元数据；session 虽由 shared_ptr 指向，却仍要求 owner 访问。acceptedAt 在 accept 当时采样，早于 worker 交接和 WS upgrade；peer 来自 socket，不信任客户端 HTTP 字段。

### 2.3 两条治理链不能混淆

ConnectionPipeline 的 IConnectionFeature 接收 onConnected / onOutputBufferChanged / onClosed，控制 Transport 生命周期与压力。PacketPolicyChain 在完整帧、protobuf 解析前 inspect，返回 Continue / Drop / Close。前者不解析包，后者不直接拥有 socket。它们都按注册顺序、每连接新建，并 seal 后不支持热移除。

## 3. 核心函数逐步讲解

### 3.1 AdmissionController::tryAcquire

定义：`services/gateway/src/net/AdmissionController.cpp:76`；三个 listener 在 accept 后调用；参数 peer 必须是实际 socket 地址。步骤如下。

1. 提取 IPv4 key，先分配 Lease；分配失败前不改计数。
2. 加 State mutex，先检查 global，再检查 per-IP；拒绝更新对应统计并返回空 shared_ptr。
3. try_emplace IP 项，之后增加 IP count、active，更新 peak/trackedIps。
4. 最后设置 reserved=true，返回租约；Lease 析构持同一锁扣 IP/active，零项移除。

这里同步横跨 listener、worker 归还、监控快照，确实需要锁，owner 亲和不能覆盖共享总表。锁内不调用业务。IP 表插入可分配并抛出，计数尚未改变；成功计数后均为不可抛算术操作。最易错的是先增 active 再分配租约，异常就永久泄漏名额；或把释放绑在 Server 的某条正常 close 分支，漏掉注册失败。

### 3.2 TcpServer::handleNewConnection 与 AsioWorker::add

定义：`services/gateway/src/net/TcpServer.cpp`、`services/gateway/src/net/AsioTcpServer.cpp`。base 先检查 Running、本地 admission 集合容量，再共享 tryAcquire；成功分配本地 ticket、选 worker、把 Socket/AcceptedFd+Lease 交接。base 从此不读写 worker 连接表。

worker 构造 Transport、Context、Host，安装弱 Host 回调，插 Entry，然后 start。原生 start 注册相关数据前已经由构造注册 Channel，需要异常路径 removeChannel；Asio socket 仅 native fd 跨 context，避免 service 所有权串错。注册失败清理本地资源并异步通知 base 移除 ticket。交接 pending 期间名额已占，不存在“还没进 map 就无限 accept”的漏洞。

WebSocket 同样在 Upgrade 之前拿 Lease，所以慢 HTTP 握手也计入共享上限。后端不存在时不能宣传所有 listener 都共享：必须给构造函数传同一个 controller，main 的 handshake TCP+WS 确实这样接线。

### 3.3 ConnectionHost::start / received

定义：`services/gateway/src/net/ConnectionHost.cpp`。Worker 插表、接好 callback 后调用 start；构造参数验证 id 一致，start 额外要求 shared ownership。start 开启 mailbox、seal Feature、增加 eventDepth，顺序调用 feature.onConnected，再 handler.onStarted。任一钩子 close/drain 会停止继续启动协议。异常计 CallbackFailure，转 close，不穿透成全进程崩溃。

received 只在 acceptingInput 为真时交付借用 span，临时 shared 保活、增加 eventDepth、调用 onMessage，再 finishEvent。它不复制每个输入 span；拥有型 RequestMessage 在 ArenaProtocol 中生成。事件外层返回之前不执行可能清理 decoder 的 onClosed，避免 callback 尚在使用 Codec 就被销毁。

### 3.4 setReadPaused / outputChanged / BackpressureFeature

定义：`services/gateway/src/net/ConnectionHost.cpp`、`services/gateway/src/net/BackpressureFeature.cpp:27`。Feature 或应用在 owner 调用 setReadPaused，只有 0→非0 调 Transport.pauseRead，非0→0 才 resumeRead。后者可能同步触发原生读和协议回调，所以修改 mask 必须先于调用 resume。

outputChanged 将最新 bytes 写 m_nextOutput；若正在通知只记录，不递归遍历；外层循环比较 reported/next 并按实际变化通知 Feature。callback 异常关闭连接。Backpressure 用迟滞（Hysteresis）：

- bytes >= 512KiB，首次暂停，安排 5 秒慢端 timer，设 Backpressure bit。
- bytes <= 256KiB，撤 timer、清 Backpressure bit；Application bit 仍在则不恢复。
- 一直不能降到低水位，timer 记录 SlowClient 并 close。
- Transport 无论是否装 Feature，都在复制前执行 1MiB 总 pending 硬限。

实际源码节选，`services/gateway/src/net/BackpressureFeature.cpp`：

```c++
else if (m_paused && bytes <= m_low)
{
    m_paused = false;
    m_timer.reset();
    control.setReadPaused(ReadPauseReason::Backpressure, false);
}
```

低高阈值分离防止一字节上下抖动反复 MOD / timer 分配。它传播的是“停止读更多请求”，并不撤销已接受异步业务；业务仍可能继续生产响应，所以硬限和 pending 请求限额也必需。持续高水位计时不是每次输出变化都重新延期。

### 3.5 ConnectionHost::close / transportClosed / finishEvent

close 是 owner 操作；重复请求直接返回。先 m_closing=true，关闭 Mailbox admission，再 pauseRead，使用 defer 弱捕获调 Transport.close。正常路径延后到当前 callback 退栈；defer 失败的 fallback 直接 close，eventDepth 仍保护协议 hook。transportClosed 设置 m_closed，只有 depth=0 才 notifyClosed；否则 finishEvent 在最外层退栈时触发。

notifyClosed 调 handler.onClosed 一次，再 feature.onClosed。协议 onClosed 清 pending 请求、断开 Session；Feature 撤 timer。接口 onClosed noexcept 的 Feature 若自己抛异常将 terminate，不能指望 Host 吞掉违反 noexcept 的行为。close 不是 ConnectionHost 自己 erase worker map，Transport callback/Worker 负责最终回收。

### 3.6 ConnectionHost::shutdown / finishDrain

shutdown 先设 draining，使 acceptingInput=false，但 connected 仍可供旧响应发送。清所有 pause reasons 并 resume 原生读，防旧 Application 暂停藏住 FIN；收到新字节时 Host 忽略应用数据。调用 handler.onDraining，等待协议 pending 清空、响应已入发送队列；drained callback 要求 owner，再 finishDrain 把 writeShutdown=true，调用 Transport.shutdown。Transport 然后排空输出并 FIN/Close。

因此 grace 不是睡几秒后突然 close：接入停止、业务 admission 停止、已有请求 drain、输出 drain、协议关闭、超时强制回收是不同阶段。Server 到截止仍有连接才 forceClose。任何阶段异常会转连接 close，不应该让请求永久挂在 draining。

## 4. 当前主程序到底启用了哪些策略

证据：`services/gateway/app/main.cpp`。命令行支持 epoll/asio 与 raw/packet/handshake；handshake 仅接受 asio，WS 只随 handshake 创建。

<table header-row="true">
	<tr>
		<td>模式</td>
		<td>输入处理</td>
		<td>治理 / 身份</td>
	</tr>
	<tr>
		<td>raw</td>
		<td>空 handler factory 退回原样字节回显</td>
		<td>默认 Backpressure，共享连接限额，60 秒 I/O idle</td>
	</tr>
	<tr>
		<td>packet</td>
		<td>makePacketEchoHandler</td>
		<td>组帧回显；不是完整登录业务模式</td>
	</tr>
	<tr>
		<td>asio handshake</td>
		<td>ArenaProtocol + registry</td>
		<td>每连接令牌桶 capacity=200、rate=100/s，外层 type 白名单 {1}</td>
	</tr>
	<tr>
		<td>handshake 有 ARENA_JWT_KEY</td>
		<td>makeLoginMessageRegistry + Online/Match/Room 对象</td>
		<td>密码适配器当前 Unavailable；JWT resume 仍需合法已留存在线记录</td>
	</tr>
</table>

main 默认 ARENA_MAX_CONNECTIONS=1000，PER_IP=100，TCP 8888 / WS 8889，监听 127.0.0.1；可用环境变量覆盖。每 TCP 后端配置 4 worker，WS 在 base context。数值是该启动入口配置，不是 ITransport 硬编码的全局约定。

当前没有独立生效的“accept 后 N 秒必须登录”默认计时器。expireLogin API 和 acceptedAt 元数据存在，不等于 main 已安排登录 deadline；60 秒 I/O idle 可被持续 ping 延长，不能当登录时限。新增该策略应以 acceptedAt 为基准、在 owner 定时，并与成功 bind 的取消/过期竞争配套测试。

## 5. 完整治理时序与线程

```mermaid
sequenceDiagram
    participant C as Client
    participant B as Listener owner
    participant A as Shared Admission
    participant W as Connection owner
    participant H as Host
    participant P as Protocol
    C->>B: accept
    B->>A: local 校验后 tryAcquire peer
    A-->>B: Lease 或拒绝
    B->>W: socket 与 Lease 交接
    W->>H: 建 Host 与 Feature
    H->>P: start
    C->>W: bytes
    W->>H: received
    H->>P: framing 与 packet policy
    P->>H: reply
    H->>W: send
    W->>H: pending 超高水位
    H->>W: pauseRead
    W->>H: pending 降到低水位
    H->>W: resumeRead
    B->>W: stop grace
    W->>H: shutdown
    H->>P: drain
    P-->>H: 既有请求已入输出
    H->>W: Transport shutdown
    W->>A: fd 关闭与 owner 引用回收后归还 Lease
```

共享 Admission 有 mutex；Host/Feature/Policy 的可变字段仅 owner，因此不加大锁。工厂捕获的共享 registry 已 sealed，捕获 OnlineRegistry 等服务则各自同步。工厂被复制到多个 worker，不意味着其捕获的可变对象自动线程安全。

## 6. 边界条件与资源预算

总内存不能简单写成连接数×1MiB：Codec buffer、在途 read buffer、pending RequestMessage protobuf、completion 捕获、业务队列、WS 强持在途 handler 都另占内存。1MiB 是单连接输出字节账本，不含 allocator 容量、对象头和业务分配。

连接数限额不等于连接建立速率限制：快速 connect/close 仍会消耗 accept/分配 CPU。PacketRatePolicy 按完整帧扣 token，不按 read 次数；粘包一次会逐帧检查，拆包不能绕过，但长时间慢速不完整帧仍依赖其他策略。packet Drop 丢整帧、Close 停解析；auth 权限在 Dispatcher route 上，外层 type 白名单并不等于消息 MsgId 白名单。

close 与业务 completion 竞争时，Mailbox.close 在 mutex 下 active=false、清 weak target 和 defer。已接受 action 后续变 no-op，晚 action 返回 false；外线程不触碰 owner 弱引用，避免最后 shared 释放在外线程。上限只数待派发外线程 action，不限任意大小 result 捕获；详见 [10](10-并发调度与线程安全.md)。

原生 scheduler 对已过 deadline 取 max(delay,0)，但 TimerQueue::addAfter 拒绝 delay<=0；该边界需要回归/统一语义，当前不能写成“所有过去的 scheduleAt 都立即运行”。此任务只记录问题，不改业务代码。

## 7. 测试与验证

本次主控实测：gcc15构建成功，593项中591通过，两项fd耗尽测试及重试失败于 Sanitizer pipe CHECK；no-ubsan定向同两项2/2通过。未运行ASan/TSan/perf/gdb；不能据此声称全绿或证明全部并发无竞态。

本章未单独执行测试，集中结果见 [验证记录](evidence/验证记录.md) 与 [11](11-测试性能与故障排查.md)。`tests/gateway/net/AdmissionControllerTest.cpp` 验证同 IP 不同端口、共享 Lease 最后归还、controller 先销毁、IP 表不积累；`tests/gateway/net/AdmissionServerTest.cpp` 覆盖 TCP+WS 升级前共享上限和工厂异常；`tests/gateway/net/ConnectionHostTest.cpp` 覆盖独立暂停原因、hook 重入、timer 取消、bounded mailbox 和 drain。

```bash
ctest --preset gcc15 -R 'AdmissionControllerTest|AdmissionServerTest|ConnectionHostTest|ConnectionHostDrainTest|BackpressureFeatureTest' --output-on-failure
ctest --preset gcc15 -R 'PacketPolicyTransport|SecurityPolicyTransport|MessageDrainTransport' --output-on-failure
```

最小验证应把 fake Transport 的 resumeRead 设计为立即回调 received/outputChanged，验证低水位恢复不递归破坏链；将工厂故意 throw 非 std 异常，确认该连接释放名额、下一连接仍可接入；保留 poster 后销毁 Host，再调用晚 completion 必须 false 且不访问旧 executor。ASan / TSan 可辅助检查，此章未运行它们。

## 8. 独立实现能力

自测：为什么 Upgrade 前占 Lease？本地 ticket / fd / connectionId 哪个能当会话身份？为什么两个暂停原因不能用一个 bool？为什么输出低于高水位仍可能保持暂停？为什么 connected=true 但 acceptingInput=false？drain 结束时只保证哪一层已完成？

最小练习：独立实现线程安全的全局+每 IP 租约器，支持共享租约和 controller 先析构。验收：并发 acquire/release 不超限、失败不占名额、归零 IP 移除、异常分配不漏账。

工程练习：新增 LoginDeadlineFeature。约束：不解析 protobuf、不调用密码库；在 owner 读 Session，deadline 以 acceptedAt 为起点，已认证不误踢，已过 deadline 明确处理；测试认证与超时同轮顺序、WS 慢升级、shutdown/drain、timer 取消后就绪回调。接口与分层建议见 [13](13-独立功能开发指南.md)。
