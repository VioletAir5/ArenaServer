# Day13｜2026-10-09 周五｜Gateway 鉴权前防线

[Day12](Day12.md) · [逐日目录](README.md) · [Day14](Day14.md)

## A. 当天工程目标

**原计划主线：** 实现连接级 token bucket、IP 并发上限、登录超时、包类型白名单

**原计划硬验收：** 突发流量被早拒；未认证连接不能路由业务包；拒绝原因有计数

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

令牌桶容量C允许突发，每秒r补充，tokens=min(C,tokens+elapsed*r)，每完整帧消费1。按read次数限流会被TCP分片/粘包绕过。包类型白名单控制外层wire type，认证权限还需Router的requiresAuthentication，二者不是一层。

登录期限与idle timeout不同：攻击者持续发ping可永不idle，却始终不登录。期限应从acceptedAt绝对计算，包含worker等待与WS升级耗时。

## C. 需求拆解

1. accept使用socket真实peer IP，AdmissionController同时限制global/IP，不能信任客户端Header提供地址。
2. 每连接创建独立PacketRatePolicy，输入完成帧，输出Continue/Drop/Close；注入单调时钟便于确定性测试。
3. PacketTypePolicy排序去重后二分查找外type；拒绝前记录精确reason，禁止业务访问具体transport。
4. Router默认requiresAuthentication=true，公共ping/login显式false；每次请求检查session current，踢旧后立刻失权。
5. **待实现方案：** 协议start计算acceptedAt+loginBudget，设ConnectionTimer；到期仅Pending→Expired成功时记数并关闭，成功bind/stop撤timer，不能被ping续期。

## D. 核心实现原理

当前main在handshake模式装配桶capacity200/rate100与type={1}；PacketRatePolicy在完整帧上收费，不会按分片扣费。配置容量/速率须有限且正，时间倒退不补token。

登录超时目前只有ConnectionSession::expireLogin状态API及测试，未见生产自动timer装配；60秒transport idle和WS握手超时不等价。该差异是本日未完成项，教程必须教如何补，而非把测试手动expire误写为线上实现。

拒绝计数用共享RejectionCounters观察，各原因在明确层负责，避免同一包被每层重复计。替代按IP桶更能限制多连接攻击但可能误伤NAT，需进程共享与条目回收；当前连接桶不承诺防分布式攻击。

### 登录期限候选状态机与竞态

下图只表示**待实现设计**；当前没有把该timer装入生产协议：

```mermaid
stateDiagram-v2
  [*] --> Pending
  Pending --> Authenticated: 成功bind且先撤登录timer
  Pending --> Expired: acceptedAt加budget到期
  Authenticated --> Closed: 断连或lease撤销
  Expired --> Closed: 记录登录超时并关闭
  Pending --> Closed: 协议错误或peer close
```

候选timer用owner ConnectionTimer持有。start先算绝对deadline，若升级/排队已耗尽预算立即触发expire；否则scheduleAt(deadline, action)。action不捕获裸Host，通过ConnectionChannel参数拿session，只有expireLogin返回true才计数与close。bind成功与timer在同一owner串行，即使同一轮就绪也必有一个先发生；后来者读到非Pending必须无操作。stop无条件reset timer并disconnect，防已关连接晚回调再碰状态。

不要用网络读取持续更新时间戳当登录期限，否则ping/垃圾帧能续命；也不要每次收到login重新设deadline，否则失败凭证可以不断延长。真实协议头长度/速率/权限先后层次决定CPU消耗：admission在分配Host前，组帧验长在protobuf前，外type/桶在业务解码前，路由权限在handler前。提前拒绝减少后层成本，但被允许的public login仍需独立昂贵认证并发预算。

## E. 对照当前真实源码

链路：accept/tryAcquire → Host → FrameProtocol → PacketPolicyChain → ArenaProtocol → Dispatcher认证检查 → Handler。ConnectionContext的acceptedAt在accept捕获，peer来自socket，connectionId是独立进程ID。

实际源码节选：[services/gateway/src/net/PacketRatePolicy.cpp](../../../services/gateway/src/net/PacketRatePolicy.cpp)，第 33 行起。

```cpp
    const auto now = m_now();
    if (now > m_last)
    {
        const double elapsed = std::chrono::duration<double>(
                                   now - m_last
        )
                                   .count();
        m_tokens = std::min(m_capacity, m_tokens + elapsed * m_rate);
        m_last = now;
    }
    if (m_tokens >= 1)
    {
        m_tokens -= 1;
        return PacketDecision::Continue;
    }
    context.rejections->record(RejectionReason::PacketRateExceeded);
    return m_exhausted;
}
```

实际源码节选：[services/gateway/app/main.cpp](../../../services/gateway/app/main.cpp)，第 361 行起。

```cpp
            policies.add<PacketRatePolicy>(200.0, 100.0);
            policies.add<PacketTypePolicy>(
                std::vector<std::uint16_t>{1}
            );
        };
    ConnectionHandlerFactory handlerFactory;
    if (protocol == "packet")
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "Admission|PacketPolicy|SecurityPolicy|ConnectionContext"
```

假时钟测桶突发/补充/倒退、分片不重复收费、多帧收费；未认证业务应返回UNAUTHENTICATED；global/IP计数精确。新增登录timer的待验收用例：持续ping仍在accept绝对deadline关闭、登录与timer同刻竞争只终结一次。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 按read收费为何可被绕过？
2. wire type白名单与MsgId权限差在哪？
3. 持续ping能否绕过当前idle？
4. 登录成功与超时同刻如何由owner保证唯一状态？

## H. 不依赖 AI 的实践任务

独立设计LoginDeadline策略原型，接口只用ConnectionChannel/Context和scheduler，不触碰socket。验收acceptedAt包含升级耗时，成功bind撤timer，stop后晚timer安全，持续ping不能续登录期限。

## I. 实现状态

- **已实现且有证据：** 连接token bucket、IP/global上限、外type白名单、路由认证与reason计数。
- **部分实现：** 登录过期状态API存在，生产自动登录deadline未见。
- **待实现方案：** C节第5步为候选设计，不是现有函数。
- **待验收：** 桶/白名单/认证当前回归已由本轮统一套件执行；缺失的生产登录timer及长期拒绝指标仍待实现/归档。

### 原计划阅读与个人训练边界

原理阅读：[JWT BCP RFC 8725](https://www.rfc-editor.org/rfc/rfc8725.html)：token 校验、alg/aud/iss/exp 与重放边界

成熟源码阅读：[Skynet service_gate.c](https://github.com/cloudwu/skynet/blob/master/service-src/service_gate.c)：追 gate 连接状态、缓冲与消息转发

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[连接治理](../05-Gateway与连接治理.md)。
