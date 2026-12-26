# Day31｜2026-11-03 周二｜内部 RPC：deadline、budget 与取消

[Day30](Day30.md) · [逐日目录](README.md) · [Day32](Day32.md)

## A. 当天工程目标

**原计划主线：** 实现轻量 RPC 或 gRPC；传递 deadline/correlation id；定义 retryable status

**原计划硬验收：** 超时能向下游传播；过期请求不继续占资源；重试不放大非幂等调用

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

deadline是绝对截止点，budget是剩余可用时长；下游预算不能每跳重置。取消表示调用方不再需要结果，不自动撤销已提交副作用，服务端需合作检查并停止工作。[gRPC deadlines](https://grpc.io/docs/guides/deadlines/) 与 [cancellation](https://grpc.io/docs/guides/cancellation/)。

CompletionQueue的tag对应应用状态对象，在最终完成事件前不能释放；ok不是业务Status。C++ CQ方案与callback API择一做清生命周期，不凭“异步”推断无锁。

## C. 需求拆解

**待实现方案，当前无gRPC Runtime。**
1. 先选unary方法如Storage::GetPlayer；proto定义request_id/operation_id/业务字段，metadata传correlation/认证，明确idempotent属性。
2. RpcCall对象拥有ClientContext、request、response、Status、async reader/tag，state为Created/Started/Finishing/Done；Runtime持在途表。
3. 上游剩余budget减安全余量后设下游deadline；本地耗时用steady_clock，跨进程用协议允许的deadline表示并考虑时钟差，禁止传本地steady time_point数值。
4. CQ线程只完成RPC状态并把owning结果post到连接owner，不能直接改ConnectionSession/Host；断连后weak/generation丢late reply。
5. timeout/disconnect向Call请求TryCancel，仍继续收完最终completion再释放；result与cancel竞态以once终结。
6. 仅明确幂等方法按retryable status和剩余预算重试，有限attempt/jitter/全局重试预算；commit结果未知查operation状态。
7. shutdown拒新RPC、取消/等待在途、server shutdown、CQ shutdown并drain至Next false、join，再销毁依赖。

## D. 核心实现原理

候选接口（教学伪代码，非现有源码）：

```cpp
struct RpcRequestContext {
    CorrelationId correlation;
    Deadline deadline;
    OperationId operation; // 非幂等业务也需稳定查询键
};
RpcHandle asyncGetPlayer(RpcRequestContext, PlayerId, Completion);
// RpcHandle::cancel只请求取消，完成回调仍需安全终结一次。
```

上游Dispatcher timeout仅清自身pending，不会通知未来gRPC call；要把取消订阅接入RequestContext/Call handle，不能以现有weak回调声称已传播。CQ线程不能block等待network owner再让owner同步等待CQ，形成环形等待。

kMaxPending=64/Host mailbox256是上游界限；还要限制runtime inflight与下游队列。重试放大率=下游attempts/上游业务请求数，不能只看成功率；UNAVAILABLE也可能发生在副作用已提交之后，retryable状态还需方法幂等语义。替代同步gRPC放DB worker能快速试验，但占满池会拖全业务，必须有界。

## E. 对照当前真实源码

当前RequestDispatcher实现进程内请求deadline、一次完成与owner poster，可借鉴但不是RPC。shared/proto/envelope.proto只有应用message未定义service；根CMake没有gRPC发现/生成target，未见CQ、Fiber、IOManager运行链。

实际源码节选：[services/gateway/src/net/RequestDispatcher.cpp](../../../services/gateway/src/net/RequestDispatcher.cpp)，第 247 行起。

```cpp
    const RequestCompletion complete =
        [weak, post = channel.poster(), claimed, id, ticket](
            MessageReply result
        )
    {
        if (claimed->exchange(true, std::memory_order_relaxed))
            return;
        // No state or channel is acquired on the business thread. A
        // full mailbox leaves the bounded request pending until its
        // existing deadline fires.
        post(
            [weak, id, ticket, result = std::move(result)](
                ConnectionChannel& owner
            ) mutable
            {
                if (auto state = weak.lock())
                    state->finish(
                        owner,
                        id,
                        ticket,
                        std::move(result)
```

实际源码节选：[services/gateway/include/net/RequestDispatcher.h](../../../services/gateway/include/net/RequestDispatcher.h)，第 49 行起。

```cpp
    static constexpr std::size_t kMaxPendingRequests = 64;
    RequestDispatcher(
        ConnectionContext::Ptr,
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "MessageDispatch|MessageDrain|ConnectionHost"
# 当前无gRPC test server/proto service；仅在未来安装工具后检查
# grpcurl -plaintext localhost:50051 list
```

邻接dispatcher测试不证明取消传播。待实现诊断台要求deadline误差≤20ms、下游超时后100ms取消、1000过期请求无残留、retry amplification≤1.2、非幂等0自动重试。注入下游sleep、半开、取消同时完成与shutdown，保存trace/inflight/竞态报告。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. CQ的ok与Status有何区别？
2. TryCancel后能否立刻delete Call？
3. 为何不能跨进程传steady_clock数值？
4. 上游timeout为何不等于下游副作用取消？

## H. 不依赖 AI 的实践任务

独立用FakeRpcRuntime实现Created→Started→Done，控制完成与cancel竞态，连接先断后完成。验收最终callback一次、Call无残留、owner只接值、非幂等无重试；再给实际CQ adapter复用同一契约测试。

## I. 实现状态

- **尚未实现：** RPC/gRPC Runtime、service proto、deadline传播、CQ与合作取消。
- **已实现且有证据：** 本地Dispatcher有deadline/generation/owner完成机制。
- **待实现方案：** RpcCall/RequestContext与退出顺序。
- **待验收：** 全部跨进程deadline/取消/放大率门槛。

### 原计划阅读与个人训练边界

原理阅读：[gRPC Deadlines](https://grpc.io/docs/guides/deadlines/) + [gRPC Retry](https://grpc.io/docs/guides/retry/) + [gRPC Status Codes](https://grpc.io/docs/guides/status-codes/)

成熟源码阅读：[gRPC client_context.h](https://github.com/grpc/grpc/blob/master/include/grpcpp/client_context.h) + [gRPC server.h](https://github.com/grpc/grpc/blob/master/include/grpcpp/server.h)：提炼客户端/服务端 shutdown 责任

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[服务间通信](../08-RPC与服务间通信.md) · [并发调度](../10-并发调度与线程安全.md)。
