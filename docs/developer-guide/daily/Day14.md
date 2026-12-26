# Day14｜2026-10-10 周六｜路由表、错误模型与 correlation id

[Day13](Day13.md) · [逐日目录](README.md) · [Day15](Day15.md)

## A. 当天工程目标

**原计划主线：** 实现 MsgId→Handler、Typed Error、请求 id、超时；输出协议表

**原计划硬验收：** 未知消息/超时/业务错误稳定映射；日志能由 request id 串起一次调用

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

Router把MsgId映射Handler，Typed Error稳定表达客户端责任与可重试性。correlation id用于串联一次请求，不能当玩家身份。超时是调用方停止等待，不自动回滚业务副作用；取消必须另有下游契约。

## C. 需求拆解

1. MessageRegistry注册handler/options(timeout/auth)，seal后只读；重复id/响应id/非法timeout启动时拒绝。
2. ArenaProtocol复制owning RequestMessage，保留内64位requestId及外wire32位，验证id/payload方向。
3. Dispatcher在owner建pending[id]={metadata,generation,deadline,timer}，上限64；未知/未授权/重复/满额映射稳定ErrorCode。
4. complete跨线程只atomic claim一次，再通过bounded poster回owner，不保存Channel裸引用。
5. finish匹配id+generation，先erase/撤timer再回复，late completion不能完成复用ID；drain拒新请求并等pending空。

## D. 核心实现原理

只有requestId不够：旧请求超时后客户端复用相同ID，旧回调晚到会误完成新请求；generation把每次入场变成不同ticket。atomic claimed屏蔽业务重复complete，owner pending+generation屏蔽timeout/取消/复用竞态，两层解决不同问题。

poster mailbox满时complete已claim但动作未入owner；当前请求留pending直到原deadline，并不无界重试。kMaxPending=64只约束dispatcher持有请求，无法约束业务handler在外部分配的任务。stop清pending让weak state晚回调失效，但不能自动取消已经运行的业务IO。

响应先检查连接connected与superseded，旧session即便物理socket尚未关闭也不能再发授权结果。替代同步handler简化状态，但会阻塞loop；异步实现必须支付上述生命周期复杂度。

## E. 对照当前真实源码

链路：ArenaProtocol::onFrame → RequestDispatcher::dispatch → MessageRegistry::find → route.handler → complete → channel.poster → State::finish → sendReply → EnvelopeCodec/PacketCodec → Host::send。当前有进程内路由/timeout，不能称已实现gRPC。

实际源码节选：[services/gateway/src/net/RequestDispatcher.cpp](../../../services/gateway/src/net/RequestDispatcher.cpp)，第 105 行起。

```cpp
        const auto found = pending.find(id);
        if (stopped || found == pending.end() ||
            found->second.generation != ticket)
            return;
        auto entry = std::move(found->second);
        pending.erase(found);
        entry.timer.reset();
        if (ConnectionClock::now() >= entry.deadline)
            result = std::unexpected(arena::protocol::ERR_TIMEOUT);
        respond(channel, entry.metadata, std::move(result));
        notifyDrained();
    }

```

实际源码节选：[services/gateway/src/net/RequestDispatcher.cpp](../../../services/gateway/src/net/RequestDispatcher.cpp)，第 252 行起。

```cpp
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

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "MessageDispatch|MessageDrain|ConnectionHost"
```

覆盖unknown/mismatch/unauthenticated/duplicate/timeout/business exception；让业务多线程重复complete、超时后复用ID、断连后完成、poster满、drain期间完成。通过条件每请求终结一次、id不串、pending/Timer释放，日志有connection/request/msg/code。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. generation与atomic claimed为何都要？
2. 超时是否意味着业务没有执行？
3. mailbox满后当前请求如何结束？
4. complete为何不捕获ConnectionChannel&？

## H. 不依赖 AI 的实践任务

注册一个练习handler，保留completion由两线程竞争调用，再让其超时后复用相同ID。验收只返回正确generation结果，晚回调无输出，不使用sleep决定竞态，用屏障/假scheduler。

## I. 实现状态

- **已实现且有证据：** sealed路由表、typed错误、双ID保留、请求deadline/一次完成和drain。
- **部分实现：** 日志关联是进程内；未见分布式trace与下游取消传播。
- **待验收：** 当前late-completion/timeout/drain单测与transport回归已由本轮统一套件执行；不代表未来RPC取消已实现。

### 原计划阅读与个人训练边界

原理阅读：[gRPC Status Codes](https://grpc.io/docs/guides/status-codes/)：错误类别、可重试性与客户端责任

成熟源码阅读：[gRPC client_context.h](https://github.com/grpc/grpc/blob/master/include/grpcpp/client_context.h)：从公共接口提炼 metadata/deadline/cancel

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[协议与路由](../06-协议编解码与消息分发.md)。
