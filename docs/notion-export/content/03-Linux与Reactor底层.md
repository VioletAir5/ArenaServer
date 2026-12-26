<table-of-contents />


> 核对日期：2026-10-25。这里描述 `services/gateway` 当前原生 epoll 后端。Asio 后端见 [04](04-Transport与连接生命周期.md)。目标架构文档不能替代当前实现。

## 1. 设计背景：把等待与执行分开

逐连接阻塞 read 会被慢客户端占住。Reactor 将 socket 设为非阻塞，把等待交给 epoll，把实际读写留在回调中；就绪通知表示可以尝试 I/O，不等于完整消息已到达。

当前结构为 FileDescriptor → Socket → Channel → EpollPoller → EventLoop，连接读写由 TcpConnection 完成。Channel 不拥有 fd，Poller 不拥有 Channel，Loop 不拥有普通连接；Server 必须安排注销和销毁。

替代方案包括每连接一线程、poll、Asio、io_uring。每连接线程简单，但线程栈/调度成本随连接数增长；poll 每轮提交和扫描数组；Asio 隐藏 readiness 细节，同时引入 executor / handler 契约；仓库没有 io_uring Adapter。保留原生 Reactor 提供直接可维护的 Linux 后端，不能因此断言一定比 Asio 快。

Acceptor 只订阅 EPOLLIN，采用水平触发（Level Triggered，LT）；TcpConnection 启用 EPOLLET / EPOLLRDHUP，采用边缘触发（Edge Triggered，ET）。正常路径排空读写到 EAGAIN，读暂停恢复时主动 handleRead。ET 未排空即等待可能留住旧数据，这是 [Linux epoll 手册](https://man7.org/linux/man-pages/man7/epoll.7.html) 明确说明的语义。

## 2. 数据结构、字段与不变量

<table header-row="true">
	<tr>
		<td>类型</td>
		<td>关键字段与 API</td>
		<td>不变量 / 所有权</td>
	</tr>
	<tr>
		<td>`shared/include/os/FileDescriptor.h`</td>
		<td>_fd，移动构造/赋值，reset</td>
		<td>非负才关闭，移动源变 -1，禁拷贝，独占 fd 引用</td>
	</tr>
	<tr>
		<td>`services/gateway/include/net/Socket.h`</td>
		<td>fd_，createTcpNonBlocking，accept</td>
		<td>持有 FileDescriptor，accept4 设置 NONBLOCK / CLOEXEC</td>
	</tr>
	<tr>
		<td>`services/gateway/include/net/InetAddress.h`</td>
		<td>sockaddr_in m_addr</td>
		<td>当前 IPv4，端口网络字节序；值对象，不持有 socket</td>
	</tr>
	<tr>
		<td>`services/gateway/include/net/Channel.h`</td>
		<td>m_fd / m_events / m_revents / m_owner</td>
		<td>events 是监听意愿，revents 是实际事件；注册期 Channel 与 fd 必须有效</td>
	</tr>
	<tr>
		<td>`services/gateway/include/net/EpollPoller.h`</td>
		<td>m_epollFd / m_events</td>
		<td>epoll fd 用 RAII；event.data.ptr 借用 Channel</td>
	</tr>
	<tr>
		<td>`services/gateway/include/net/EventLoop.h`</td>
		<td>m_threadId / m_quit / m_mutex / m_pendingFunctors</td>
		<td>构造线程就是 owner；Channel / Timer 只在 owner 修改；入队可跨线程</td>
	</tr>
	<tr>
		<td>`services/gateway/include/net/TimerQueue.h`</td>
		<td>m_heap / m_indices / m_runningId / m_cancelRunning</td>
		<td>小顶堆与 id→下标表同步；front 最早；仅 owner 修改</td>
	</tr>
</table>

`shared/src/os/FileDescriptor.cpp:40` 调用一次 close 后置 -1，不循环重试。这与 read/write 的 EINTR 循环不同，不能机械统一。RAII 释放 fd 引用，不替你 epoll DEL，也不保证析构线程。

Channel::tie 保存 weak_ptr；handleEvent 入口提升临时 shared_ptr，同一次事件的多次回调共用存活保护，不形成强引用环。普通连接由 Worker::addConnection 调用 tie(connection)；wakeup / timer Channel 由 Loop 直接拥有。

## 3. 关键函数逐步阅读

下面对定义、调用者、参数、内部调用、状态、分配、同步、调度、结果、错误、易错分支逐项展开；不要只记函数名。

### 3.1 EventLoop::loop / removeChannel

定义：`services/gateway/src/net/EventLoop.cpp:47`。主线程或 EventLoopThread::threadFunc 调用；无参数，必须在构造线程。执行 poll(-1) → 遍历活动 Channel → 清批次 → pending functors；原子 m_quit 决定退出。

每次取项使用 exchange(entry, nullptr)。一个 callback 可能删除同批次另一条连接；removeChannel 先 EPOLL_CTL_DEL，再把本批次所有匹配项置空。DEL 不能撤回已经复制到用户态的指针，两处配合防止悬空访问。

实际源码节选，`services/gateway/src/net/EventLoop.cpp`：

```c++
Channel* channel = std::exchange(entry, nullptr);
if (channel != nullptr)
{
    channel->handleEvent();
}
```

正常分发不加锁，因为 Channel 归唯一 owner。活动数组和 Poller 数组可能扩容，不保证整个循环零分配。epoll_wait 的 EINTR 返回空批次，其他错误抛出。Loop 不吞普通 callback 异常；EventLoopThread 记录异常并退出。最危险的改法是直接 erase 正在遍历的 vector，或误以为 quit 自动执行全部清理。

### 3.2 queueInLoop / runInLoop / eventfd

定义：`services/gateway/src/net/EventLoop.cpp`。Server 交接和 Host poster 调用。参数 std::function 的捕获数据须有足够生命期；返回仅表示已入队。runInLoop 在 owner 直接执行，因此可重入；queueInLoop 始终排队。

持 mutex 检查空→非空，追加 callback、记录峰值，解锁后 wakeup。wakeup 向非阻塞 eventfd 写 uint64_t 1；EINTR 重试，EAGAIN 表示计数已饱和、已有可读通知。handleWakeup 读累积计数；doPendingFunctors 通过 swap 取一批，执行 callback 时不持锁。

mutex 发布任务与捕获数据，eventfd 唤醒 epoll_wait。仅写 eventfd 不会让无锁 vector 合法。空→非空唤醒覆盖 owner 在 loop 前排任务、或 callback 内排任务。

队列当前无界，只有峰值统计。Host 另有限制 completion。std::function/vector 可分配；入队后 wakeup 出错也会抛出，因此异常不必然等于任务未入队。

### 3.3 Channel::handleEvent / setEvents

定义：`services/gateway/src/net/Channel.cpp`。Loop 设置 revents 后调用，顺序为 ERR/HUP → OUT → IN → RDHUP；同一 mask 可以执行多个 callback。入口 guard 活到返回。

setEvents 保存旧 mask 再执行更新 callback；epoll MOD 抛出时恢复旧 mask 并继续抛出。它无锁、无调度。回调可能重入和逻辑 close，后续 callback 依赖 Transport 的 closed 检查，不能假设 close 后本轮不再进入读函数。

### 3.4 EpollPoller::poll

定义：`services/gateway/src/net/EpollPoller.cpp`。Loop 传 timeout 和输出 vector；将 data.ptr 转 Channel，设置 revents，追加活动项；返回数填满数组后为下一轮翻倍。EINTR 之外系统错误抛出。

它没有 connectionId / generation 校验；安全来自 owner 上先注销、失效当前批次、再销毁，以及 guard。若改成 fd 查连接表，必须额外设计代际校验，否则 fd 重用可把旧事件映射到新连接。

### 3.5 Acceptor::handleRead / suspendForResourceError

定义：`services/gateway/src/net/Accptor.cpp`，文件名确实少一个 e。Socket::accept 内部重试 EINTR，EAGAIN 返回空 optional，其他错误抛 system_error。Acceptor 循环 accept，移动 Socket 给 Server，不复制所有权。

EMFILE / ENFILE / ENOBUFS / ENOMEM 分支暂停 listener 读兴趣，释放预留 /dev/null fd，尝试 accept 并立即关闭一个等待连接，重新打开预留 fd，再定时重试。LT listener 留着可读却一直失败会热循环。stop 取消 retry timer、注销 Channel、关闭 socket，重复无效。retry 安排失败则关闭 listener 并抛出，避免永久挂起。

### 3.6 TimerQueue::addAfter / cancel / handleRead

定义：`services/gateway/src/net/TimerQueue.cpp:55`。经 EventLoop owner 检查进入；delay/interval 必须严格正值，callback 非空。插 heap 同时插下标表；表分配失败回滚 heap 末项。插入/删除 O(log N)，取消先由表定位再调整堆。

timerfd 使用 CLOCK_MONOTONIC。arm 写入距堆顶的时间，过期压到至少 1ns，空堆写零撤销。read 得到到期次数，本实现检查 heap deadline 执行到期 Timer，不按次数机械重复。

取消 heap 内 timer 立即移除；取消运行中 timer 设置 m_cancelRunning，阻止重复插回，不能撤销副作用。重复 timer 从 callback 结束后的 now restart，不补齐错过周期。callback 能增删其他 timer。异常先清 running id、重新 arm，再向外抛；Loop 是否继续由外层决定。

## 4. 完整事件循环

```mermaid
flowchart TD
    P[epoll_wait 阻塞] --> R[写入 revents 与活动数组]
    R --> C{下一活动项}
    C -- 非空 --> H[Channel 持 guard 分发]
    H --> E[错误 可写 可读 半关闭回调]
    E --> X[Transport 或 Acceptor 系统调用]
    X --> C
    C -- 批次结束 --> Q[交换 pending functors]
    Q --> D[执行交接与延后回收]
    D --> S{quit}
    S -- 否 --> P
    S -- 是 --> F[返回上层析构]
    W[外线程 queueInLoop] --> V[mutex 入队]
    V --> N[eventfd 写入]
    N --> P
    T[timerfd 就绪] --> R
```

TCP 收包：epoll_wait → Channel::handleEvent → TcpConnection::handleRead → Host::received → 协议。timerfd/eventfd 是同一 Loop 管理的 fd，不是额外线程。

## 5. 线程、析构与 fd 重用

`services/gateway/src/net/EventLoopThread.cpp` 在 worker 栈上构造 Loop，通过 mutex / condition_variable 发布指针。m_startComplete 独立于指针：worker 可能启动后又退出并清空指针；只等非空会在失败/退出时永久等。join 不持 publication mutex，否则 worker 无法清指针。

`services/gateway/src/net/EventLoopThreadPool.cpp` 在 base 上 round-robin 分连接；workerCount=0 返回 base；同一连接不会轮流换 Loop。stop 先向所有 worker requestStop，再 join；worker 不能 join 自己，显式 stop 抛错，析构遇到则 terminate。

Loop 成员按声明逆序销毁。TimerQueue 析构要 removeChannel，所以活动数组必须比 TimerQueue 晚销毁。普通连接必须由 Server 先回收，不能让连接析构访问已死 Loop。

fd 是可复用槽号，两次 fd=20 不证明同一连接。业务用 process-wide connectionId；Server admission ticket 是另一种本地序号。回收顺序见 [04](04-Transport与连接生命周期.md)。

## 6. 边界条件

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>当前处理</td>
		<td>保护性质</td>
	</tr>
	<tr>
		<td>EINTR</td>
		<td>accept/read/write/eventfd/timerfd 重试，epoll_wait 结束本轮</td>
		<td>不当 EOF</td>
	</tr>
	<tr>
		<td>EAGAIN</td>
		<td>当前无进展，等待下轮</td>
		<td>ET 已排空或有恢复路径</td>
	</tr>
	<tr>
		<td>短读/短写</td>
		<td>循环推进指针/计数</td>
		<td>包边界交给 Codec</td>
	</tr>
	<tr>
		<td>RDHUP</td>
		<td>仍读尾部数据与 EOF</td>
		<td>不丢最后请求</td>
	</tr>
	<tr>
		<td>删除同批 ready Channel</td>
		<td>注销同时置空活动项</td>
		<td>用户态缓存失效</td>
	</tr>
	<tr>
		<td>高产生产者</td>
		<td>pending vector 无界</td>
		<td>不宣称 Loop 有总内存上界</td>
	</tr>
	<tr>
		<td>持续可读连接</td>
		<td>排空，无通用每轮预算</td>
		<td>加预算必须保留 ET ready 状态</td>
	</tr>
	<tr>
		<td>callback 已开始</td>
		<td>取消阻止重复，不能撤副作用</td>
		<td>检查业务关闭/代际状态</td>
	</tr>
</table>

## 7. 测试与验证

本章写作未单独执行测试；集中验证实际结果见 [验证记录](evidence/验证记录.md) 与 [11](11-测试性能与故障排查.md)。下面是现存测试与复现命令，不代表本章已获得通过结果。 本次主控 gcc15 构建成功；593项中591通过，两项fd耗尽测试及重试失败于 Sanitizer pipe CHECK；关闭UBSan的独立定向构建中这两项2/2通过。该结果不能概括成全部测试通过，未运行 ASan/TSan/perf/gdb。

```bash
# WSL 仓库根，按 02 章完成 gcc15 配置和构建后
ctest --preset gcc15 -R 'ChannelTest|EpollPollerTest|EventLoopTest|TimerQueueTest|EventLoopThread' --output-on-failure
ctest --preset gcc15 -R 'TcpServerRecoversFromFdExhaustion|TcpServerStopsDuringFdExhaustion' --output-on-failure
```

`tests/gateway/net/ChannelTest.cpp` 覆盖 mask、HUP、回滚、tie；`tests/gateway/net/EventLoopTest.cpp` 覆盖 40 万任务、quit 唤醒、同批删除；`tests/gateway/net/TimerQueueTest.cpp` 覆盖排序、运行中取消、十万 Timer、析构丢弃。测试存在是覆盖意图，结果另核。

最小注入：两个同时 ready 的 eventfd，第一 callback 注销/销毁第二，预期第二 callback 不执行且无悬空访问。独立子进程降低 fd 限额后压满，释放后应恢复接入，stop 仍完成。ASan 可查悬空 callback，TSan 可查发布/队列同步；本章没有独立加跑ASan/TSan；默认含UBSan的统一套件结果按验证记录解释。

## 8. 独立实现能力

不看源码回答：eventfd 为什么不能代 mutex？DEL 后为何清活动数组？tie 为何 weak、guard 为何 shared？ET 恢复为何主动 drain？退出 worker 前为何先回收连接？

最小练习：用 eventfd、epoll、mutex vector 写固定 owner 任务循环。验收：启动前任务可执行，四生产者各一万任务无遗漏，空闲 quit 唤醒，callback 内排任务不丢；所有捕获数据独立存活。

工程练习：设计每轮读字节预算，画出预算耗尽但未 EAGAIN 的状态，安排 owner 待继续队列；验证持续发送者不饿死 timer / 其他连接。保护 owner 唯一、注销先于析构、批次能失效、停止不依赖未承诺的排空四条性质。

继续阅读：[04](04-Transport与连接生命周期.md) · [05](05-Gateway与连接治理.md) · [10](10-并发调度与线程安全.md)。
