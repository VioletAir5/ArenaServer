<table-of-contents />


## 先判断是否存在RPC

当前根CMake没有gRPC依赖/目标，shared/proto/envelope.proto没有service/rpc定义；源码没有CompletionQueue、ClientContext、ServerContext、Fiber或IOManager运行时。`services/gateway/include/net/MessageRegistry.h`拥有请求数据，`services/gateway/src/net/RequestDispatcher.cpp`管理进程内completion，Match/Room mailbox也是同进程调用。这些能力可复用于未来RPC接入，但不是已经存在的网络RPC。

本章上半部分析真实异步边界，下半部明确为**待实现方案**。未来计划主要在Day30–36，不能因为某些CTest标签名为rpc便推断已部署gRPC。

## 当前请求异步契约

MessageHandler输入shared_ptr<const RequestMessage>与RequestCompletion；Envelope拥有数据，原始收包span不跨回调保存。context的元数据不可变，但session仍只能owner线程访问。

RequestDispatcher::dispatch在owner线程登记Pending，含ReplyMetadata、generation、steady deadline、ConnectionTimer；单连接最多64项。handler调用时没有自动工作池，默认同步运行；完成可来自任意线程。

实际源码节选，RequestDispatcher.cpp：

```c++
if (claimed->exchange(true, std::memory_order_relaxed))
    return;
```

它只让第一个业务completion尝试回投；relaxed足够选举一次调用者，因为payload数据通过poster的同步队列移交，不靠这个原子发布对象状态。completion捕获weak State和持久poster，不捕获裸channel。Mailbox满则本次结果丢弃，pending保持到原deadline；数量上限不会限制handler自己另分配的内存。

owner执行State::finish时按id查找并检查generation，移出并erase、取消timer，再检查now>=deadline，必要时把结果改为ERR_TIMEOUT。旧结果不会完成复用id的新请求。respond还检查channel.connected与session.superseded，防止对断开/踢旧连接回包。

**取消边界：** stop清pending、清drain回调与timer，但没有请求级cancel token传给下游。用户断开或请求超时不保证Match/Room里已接纳的动作被取消，更不会回滚已提交tick。这是业务幂等、查询与恢复必须解决的问题。

## 待实现：选择一条最小gRPC链路

先做只读状态查询而非扣资产。定义独立内部proto与target，避免把客户端Envelope当所有内部服务的公共数据库。请求含request_id、logical session、调用者身份；业务响应显式区分未找到、过期代次、不可用。token不进入日志。

官方C++异步API通过CompletionQueue返回tag/ok；每项操作的tag必须对应尚存活的call state。服务关闭后再关闭CQ，并排空剩余完成事件，不能一看到取消就释放仍会被返回的tag。[官方异步教程](https://grpc.io/docs/languages/cpp/async/)

建议CallState（教学性设计，当前不存在）：

<table header-row="true">
	<tr>
		<td>字段</td>
		<td>所有者与寿命</td>
	</tr>
	<tr>
		<td>request/reply/context/status</td>
		<td>一次RPC拥有，直到Finish完成事件</td>
	</tr>
	<tr>
		<td>requestId/generation</td>
		<td>上游身份与晚到结果栅栏</td>
	</tr>
	<tr>
		<td>deadline</td>
		<td>上游剩余预算减去编码/回投余量</td>
	</tr>
	<tr>
		<td>cancellation flag/handle</td>
		<td>与完成竞态，只能结束一次</td>
	</tr>
	<tr>
		<td>weak owner poster</td>
		<td>跨CQ线程回I/O owner，不直接访问Session</td>
	</tr>
	<tr>
		<td>operation tags</td>
		<td>每个未完成操作独立，归零后才能回收CallState</td>
	</tr>
</table>

不要用一个bool同时表示“上游不要结果”“RPC已完成”“对象可以析构”。可分为Created、InFlight、CancellationRequested、CompletionObserved、Retired；取消请求与正常完成都可能在途，只有收到实际终结事件才知道库不再访问状态。

## deadline、重试与错误

gRPC默认不自动给所有调用设置有限deadline，必须应用显式设置。总预算不能在每一跳重置，计算剩余时间，并为owner回投/编码留余量。[官方deadline指南](https://grpc.io/docs/guides/deadlines/)

建议映射：DEADLINE_EXCEEDED→ERR_TIMEOUT；UNAVAILABLE→ERR_UNAVAILABLE；未经授权→ERR_UNAUTHENTICATED；业务前置条件失败→稳定业务错误；不把内部异常文本透传客户端。request id是关联，不是幂等键。

取消是协作信号，不能强行中断用户handler或撤销已发生的状态修改。[官方取消指南](https://grpc.io/docs/guides/cancellation/)。资产类RPC需要业务操作id、数据库唯一约束与结果重放；读请求可按预算重试，可写请求必须先证明幂等。重试次数、指数退避、jitter与全链路放大上限都要测。

## 计划链路与当前链路分图

```mermaid
sequenceDiagram
    participant IO as 当前连接owner
    participant D as 当前Dispatcher
    participant CQ as 待实现CQ线程
    participant S as 待实现下游服务
    IO->>D: dispatch并登记generation/deadline
    D->>CQ: 候选RPC adapter创建call state
    CQ->>S: 传递剩余预算与关联信息
    S-->>CQ: completion或deadline/cancel
    CQ-->>IO: poster投递拥有结果
    IO->>D: finish(id,generation)
    Note over IO,D: 连接关闭或代次变化则丢弃晚到结果
```

图中CQ和下游为设计预期，未跑通。当前的等价跨线程路径是handler→MatchmakingService/RoomService的值命令→管理owner→completion→连接poster。

## 安全退出顺序与测试

待实现退出顺序：关闭新RPC接纳；停止新业务任务；向在途调用发取消/设置退出deadline；继续消费CQ完成；按库契约关闭server再关闭CQ并排空；join CQ线程；确认poster失效后释放runtime。不能先销毁executor再让CQ回调投递。

建议故障测试：下游永不返回；cancel与Finish同时到达；上游已断开；requestId复用；CQ shutdown返回ok=false；下游成功但上游timeout；重复重试写。验收同时检查结果、call-state计数、队列峰值、退出期限与副作用次数。

当前可运行邻接测试为MessageDispatchTest及MatchmakingServiceTest/RoomServiceTest；它们证明owner回投与迟到抑制的一部分，**不能证明gRPC取消/CQ排空**。具体执行记录见[验证记录](evidence/验证记录.md)。

## 独立练习

原理题：deadline与超时时长差在哪？为何cancel不等于回滚？为何CQ线程不能读ConnectionSession？tag什么时候可以释放？

最小练习：不引入gRPC，写一个假下游产生乱序/重复结果，接当前Dispatcher，验证generation、deadline、断开与drain。工程练习：再接只读gRPC方法，接口不能泄漏transport，所有结果owner回投，退出后call-state归零。先提交设计与失败测试，当前教材不修改产品。
