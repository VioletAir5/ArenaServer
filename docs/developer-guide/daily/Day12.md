# Day12｜2026-10-08 周四｜WebSocket 入口与统一协议层

[Day11](Day11.md) · [逐日目录](README.md) · [Day13](Day13.md)

## A. 当天工程目标

**原计划主线：** 用 Beast 增加 WebSocket，复用 PacketCodec/业务分发；限制 origin、帧长、队列

**原计划硬验收：** TCP/WS 客户端都能登录前握手；异常 close code 可观测；慢客户端有上限

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

WebSocket先HTTP Upgrade再双向帧协议，拥有控制帧/close握手；不能把TCP EOF当WS正常close。Beast async_read交完整WS消息，但Arena仍有自己的长度帧：二者边界不可混同。Origin限制面向浏览器来源，不替代身份认证；非浏览器可以伪造Origin。

## C. 需求拆解

1. 在接TCP时取得共享admission lease，升级期间也计数；HTTP限制header=8192/body=0并加握手期限。
2. 校验Upgrade、target=/ws和允许Origin，失败回400/403后abort。
3. 成功升级才打开Host；只收binary，Beast组装消息后把字节送统一Arena组帧。
4. 写队列总量1MiB，单在途async_write；读暂停需保留已完成message，禁止同时复用flat_buffer。
5. drain后写尽再async_close，close handshake最长5秒；所有timer与socket取消都能走幂等abort并释放lease。

## D. 核心实现原理

WS消息可能含半个Arena帧，也可能多个Arena帧；WS的frame fragmentation由Beast处理，应用协议的stream fragmentation由PacketCodec处理。移除一层会使TCP/WS行为不同。kMaxMessageBytes=256KiB+8，网关body仍受PacketCodec上限，两套预算分别保护容器与业务帧。

当前匿名WebSocketConnection实现ITransport，位于WebSocketServer.cpp，没有独立WebSocketConnection.h。它异步handler多为强self捕获，与AsioConnect弱self不同：socket/timer被取消并完成后释放强引用，必须审查stop能驱动完成而非立刻context.stop留下悬挂。

替代直接让业务依赖Beast message简化短期代码，却破坏跨transport一致性；当前Host让消息分发复用，HTTP/WS专有关闭仍留adapter。

## E. 对照当前真实源码

链路：accept → WebSocketConnection::start/onRequest → async_accept → opened回调/Host → readNext/onRead → Host::received → ArenaProtocol → send → async_write → beginClose/async_close。升级失败不应创建已认证Session。

实际源码节选：[services/gateway/src/net/WebSocketServer.cpp](../../../services/gateway/src/net/WebSocketServer.cpp)，第 48 行起。

```cpp
constexpr std::size_t kMaxMessageBytes = 256 * 1024 + 8;
constexpr std::size_t kMaxQueuedBytes = 1024 * 1024;
constexpr auto kCloseTimeout = std::chrono::seconds(5);

class WebSocketConnection final
```

实际源码节选：[services/gateway/src/net/WebSocketServer.cpp](../../../services/gateway/src/net/WebSocketServer.cpp)，第 299 行起。

```cpp
        if (!websocket::is_upgrade(request) ||
            request.target() != "/ws" ||
            request[http::field::origin] != m_allowedOrigin)
        {
            const auto status = websocket::is_upgrade(request)
                                    ? http::status::forbidden
                                    : http::status::bad_request;
            auto response = std::make_shared<
                http::response<http::string_body>>(
                status,
                request.version()
            );
            response->set(http::field::server, "ArenaServer");
            response->set(http::field::content_type, "text/plain");
            response->body() = "WebSocket upgrade rejected";
            response->prepare_payload();
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "WebSocketTransport_|ChaosRun_WebSocketFraming|MessageDrainTransport_ws|PacketPolicyTransport_ws|SecurityPolicyTransport_ws"
```

覆盖合法Upgrade、Origin错误、path错误、慢HTTP、text帧、超长消息、控制close、TCP突然断开、慢写队列。要分别验证WS fragmentation与Arena帧分片/粘连，关闭code可观测，grace内外资源都归零。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. WS消息边界为何不能替代Arena组帧？
2. Origin检查能否当认证？
3. 握手未完成是否占名额？
4. 强self异步handler如何在退出时释放？

## H. 不依赖 AI 的实践任务

实现一个独立WS客户端，把一个Arena帧分三条binary message，再把两帧放同一message。验收与TCP回包一致；追加text帧与超长帧应确定拒绝，不把未知close当通过。

## I. 实现状态

- **已实现且有证据：** Beast入口、path/Origin/HTTP预算、统一协议、发送上限和关闭期限。
- **边界：** 未见TLS终止在本adapter，不把ws描述为wss。
- **待验收：** 当前握手限制/组帧/WS协议回归已由本轮统一套件执行；长期慢读队列曲线与生产TLS未验收。

### 原计划阅读与个人训练边界

原理阅读：[RFC 6455](https://www.rfc-editor.org/rfc/rfc6455.html)：handshake、framing、closing 与安全考虑

成熟源码阅读：[Beast websocket_server_async.cpp](https://github.com/boostorg/beast/blob/develop/example/websocket/server/async/websocket_server_async.cpp)：追 upgrade→read→write→close，补齐生产限制

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[Transport生命周期](../04-Transport与连接生命周期.md)。
