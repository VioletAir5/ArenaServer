# Day11｜2026-10-07 周三｜Protobuf 协议演进与兼容测试

[Day10](Day10.md) · [逐日目录](README.md) · [Day12](Day12.md)

## A. 当天工程目标

**原计划主线：** 定义 Envelope/login/ping/error；加字段兼容、未知字段、大小/深度限制测试

**原计划硬验收：** 旧客户端读新消息、新客户端读旧消息；字段号不复用；恶意消息被拒

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

Protobuf tag是长期线契约，删除字段应reserved，不能复用。unknown field允许旧schema读新数据，但不代表应用支持未知业务MsgId。oneof保证同一时刻一个payload，默认值/字段缺失仍需业务校验。字节预算与递归深度分别防大消息和嵌套炸弹。

## C. 需求拆解

1. Envelope保存request_id、sent_at、msg_id和oneof；login/ping/error明确请求响应方向。
2. 冻结legacy proto作为兼容fixture，新字段用新tag；删除的tag2与名字reserved。
3. EnvelopeCodec先限制bytes，再设置CodedInputStream总预算与recursion；解析临时对象，完整消费且语义有效后Swap到output。
4. validEnvelope检查oneof及Error.causes深度；未知显式msg_id允许进入router生成typed unknown error，而非模糊parse失败。
5. ArenaProtocol验证msg_id与payload匹配、响应类型匹配；外层wire requestId与内层64位ID分别保存，避免截断。

## D. 核心实现原理

语法兼容不等于语义兼容。旧客户端可忽略新字段，却可能不懂新业务结果；新增oneof成员要验证旧客户端行为。当前compat fixture包含被删除字段，测试应覆盖旧→新、新→旧、未知字段重新序列化保留。

decode在临时parsed上执行，失败不污染调用者output，提供强结果边界。SetRecursionLimit保护protobuf嵌套，应用errorWithinDepth又约束可输出错误树；编码也验深度，避免服务端自己生成过深消息。

Envelope上限256KiB，外层Frame还有metadata，因此应用payload可用空间受网关body限再收窄。替代JSON便于调试但解析成本、数字精度与schema兼容责任不同；不能因用了protobuf省掉认证与长度限制。

## E. 对照当前真实源码

链路：PacketCodec完整帧 → EnvelopeCodec::decode → payloadMsgId/requestPayloadMatches → RequestMessage owning对象 → Dispatcher。当前proto除login/ping已有session/match/room输入等，不能仅描述成Day11原始小schema。

实际源码节选：[shared/proto/envelope.proto](../../../shared/proto/envelope.proto)，第 51 行起。

```proto
message Envelope {
  uint64 request_id = 1;
  reserved 2;
  reserved "legacy_client_tag";
  uint64 sent_at_unix_ms = 3;
  // Zero means a v1 peer: infer from the known payload. Never reuse
  // this tag.
  uint32 msg_id = 4;

  oneof payload {
    LoginRequest login_request = 10;
    LoginResponse login_response = 11;
    Ping ping = 12;
    Pong pong = 13;
    Error error = 14;
```

实际源码节选：[shared/src/protocol/EnvelopeCodec.cpp](../../../shared/src/protocol/EnvelopeCodec.cpp)，第 80 行起。

```cpp
    input.SetTotalBytesLimit(static_cast<int>(kMaxBytes));
    input.SetRecursionLimit(kMaxDepth);

    arena::protocol::Envelope parsed;
    if (!parsed.ParseFromCodedStream(&input) ||
        !input.ConsumedEntireMessage() || !validEnvelope(parsed))
    {
        return false;
    }
    output.Swap(&parsed);
    return true;
}

std::optional<std::string>
EnvelopeCodec::encode(const arena::protocol::Envelope& envelope)
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "EnvelopeCodec|PacketCodecTransport_|MessageDispatch"
```

验证legacy互读与unknown fields、空payload、超256KiB、深度16边界、尾部垃圾、msgId/payload不符。失败后原output完全不变；保存固定二进制fixture，不只在同一新版schema内自编码自解码。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. unknown field保留是否意味着未知业务可执行？
2. tag2为何reserved名字与编号？
3. 解析失败为何用临时对象？
4. 外32位与内64位requestId如何避免串错？

## H. 不依赖 AI 的实践任务

独立设计新增ClientCapabilities字段，先写兼容矩阵和二进制fixture，再在练习proto加新tag。验收旧消息新端可读、新消息旧端忽略新字段，删除后编号不复用；不修改本项目协议。

## I. 实现状态

- **已实现且有证据：** Envelope/兼容fixture、reserved、大小/深度限制、typed未知消息路径。
- **边界：** protobuf兼容不等于业务语义自动兼容。
- **待验收：** 旧新互读与当前恶意消息单测已由本轮统一套件执行通过；未来schema每次变更仍需新增兼容fixture。

### 原计划阅读与个人训练边界

原理阅读：[Proto3 Guide](https://protobuf.dev/programming-guides/proto3/) + [Protobuf Encoding](https://protobuf.dev/programming-guides/encoding/)：wire type、unknown field、compatibility

成熟源码阅读：[Protobuf unknown_field_set.cc](https://github.com/protocolbuffers/protobuf/blob/main/src/google/protobuf/unknown_field_set.cc) + [Protobuf coded_stream.cc](https://github.com/protocolbuffers/protobuf/blob/main/src/google/protobuf/io/coded_stream.cc)：跟未知字段保留和总字节预算

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[协议与路由](../06-协议编解码与消息分发.md)。
