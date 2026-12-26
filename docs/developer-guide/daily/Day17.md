# Day17｜2026-10-20 周二｜Auth 登录、踢旧与 session epoch

[Day16](Day16.md) · [逐日目录](README.md) · [Day18](Day18.md)

## A. 当天工程目标

**原计划主线：** 实现密码摘要接口桩、JWT 校验、同账号踢旧、epoch 防旧连接误删新连接

**原计划硬验收：** 并发登录 100 次最终仅 1 个活跃 session；旧连接消息全部失效

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

认证（Authentication）证明身份，授权（Authorization）判断当前请求能否使用该身份。JWT签名正确只证明签发方认可claims，不证明它还是当前session。epoch是单调授权代次，用来fence旧连接；物理connectionId、逻辑sessionId、playerId三者不能混用。

密码摘要应使用专门密码哈希adapter而非普通快速hash；当前只有PasswordAccounts/PasswordDigest接口及Unavailable实现，不能把接口桩当生产密码库。JWT这里是严格HS256 profile，包含iss/aud/sub/epoch/iat/nbf/exp。

## C. 需求拆解

1. LoginAuthenticator检查account≤128/password≤1024，再调用accounts.find和digest.verify，区分InvalidCredentials与Unavailable，日志不记明文。
2. JwtTokens限制token≤4096、三段base64url、规范编码；验header alg/typ，HMAC常量时间比对，再验claims类型/issuer/audience/时间。
3. OnlineRegistry::install在mutex事务内核对resume或建立新逻辑session，准备token/lease成功后才替换旧记录。
4. 旧lease先atomic失效，kick在unlock后执行；ConnectionSession::bind只允许Pending绑定。
5. 断连release只按完整(player,connection,epoch)条件detach；旧连接延迟关闭不可能删新记录。

## D. 核心实现原理

攻击者控制alg不能决定验签算法；当前固定HS256并严格header字段。JWT JSON解析同时检查重复key与标量类型，避免同一token不同解析器解释不同。sub/epoch用十进制string避免JSON double丢64位精度；时间限制在精确整数范围。当前没有可配clock skew宽限，未来放宽必须明确安全窗口。

替换先完成可能抛异常的准备，再提交新state；日志失败不能反转已提交登录。Kicks先声明、lock后声明，栈逆序析构使early return时也先解锁再kick，避免kick重入registry死锁。kick只是请求owner关闭，不保留socket；atomic有效位让物理关闭延迟时旧请求立即失权。

并发100次登录最终只有最后提交者有有效lease，但最后一个网络响应不一定最早到；应读registry当前epoch而非按线程启动顺序判赢家。替代只删旧socket没有逻辑fence，会让已排队业务继续执行。

### 代次竞争的具体时序

设旧binding=(player7,connection100,epoch8)。新密码登录在registry锁内准备epoch9与新session，提交后先把旧lease.m_valid置false，再解锁并post kick。此时旧socket可能仍Connected，但旧ConnectionSession::binding/current已无效，Dispatcher的superseded检查拒绝旧业务。稍后旧断连release(epoch8)，detach比较三元组不匹配，保留epoch9。只按playerId删除会在这个窗口删新登录。

JWT恢复与密码替换有不同条件：恢复必须匹配**当前记录**的旧epoch与expiresAt并在grace内，成功再次旋转epoch，原token立即失效；两个连接并发拿同一token恢复只有先提交的能匹配，后者得到Superseded。密码重新验证则可替换当前会话并建立新逻辑session。不要把sessionId保留规则写成两种登录都相同。

ConnectionSession是owner亲和的被动元数据，没有socket；业务completion可能保留RequestMessage延长它的寿命，最终析构可能在业务线程，cleanup仅使用独立同步endpoint与lease。普通成员访问仍不能越owner。SessionLease::current通过atomic有效位和JWT wall expiry判定，调用方必须确保注入clock线程安全。这个例子说明“可跨线程析构”不等于“所有方法可跨线程”。

密码verify目前同步运行在连接handler，若未来用Argon2等高成本实现，不能直接在owner耗CPU；应加有界认证worker并以weak session/generation完成回owner。接口桩允许替换，不自动提供调度；这是接真实密码adapter时必须保护的性能边界。

## E. 对照当前真实源码

链路：ArenaProtocol → Dispatcher公共login → LoginHandler → LoginAuthenticator/JwtTokens → OnlineRegistry::install → session.bind → login response。主程序只有ARENA_JWT_KEY存在才装该registry；实际装的是UnavailablePasswordAccounts/Digest，因此冷启动不能密码登录。JWT resume必须已有匹配registry记录，也不能凭任意有效JWT创建首个玩家；可用账号由test host注入。

实际源码节选：[services/auth/src/JwtTokens.cpp](../../../services/auth/src/JwtTokens.cpp)，第 259 行起。

```cpp
    const auto header = parseObject(*headerText, 2);
    if (!header || stringField(*header, "alg") != "HS256" ||
        stringField(*header, "typ") != "JWT")
        return invalid();
    const auto expected = mac(token.substr(0, last), m_config.key);
    if (!expected)
        return std::unexpected(AuthError::Unavailable);
    if (CRYPTO_memcmp(expected->data(), signature->data(), 32) != 0)
        return invalid();
    const auto payload = parseObject(*payloadText, 7);
    if (!payload || stringField(*payload, "iss") != m_config.issuer ||
        stringField(*payload, "aud") != m_config.audience)
        return invalid();
    const auto sub = stringField(*payload, "sub");
    const auto epochText = stringField(*payload, "epoch");
```

实际源码节选：[services/gateway/src/net/OnlineRegistry.cpp](../../../services/gateway/src/net/OnlineRegistry.cpp)，第 344 行起。

```cpp
    const auto nextEpoch = m_state->epoch + 1;
    auto token = tokens.issue(player, nextEpoch);
    if (!token)
        return std::unexpected(token.error());
    const auto identity = resume ? found->second.snapshot.sessionId
                                 : arena::domain::SessionId{
                                       m_state->sessionId + 1
                                   };
    OnlineSnapshot snapshot{
        player,
        identity,
        connection,
        nextEpoch,
        Presence::Online,
        resume ? found->second.snapshot.roomId : std::nullopt,
        std::nullopt,
        resume ? found->second.snapshot.roomEpoch : 0
    };
    auto lease = std::shared_ptr<SessionLease>(new SessionLease(
        {player, connection, nextEpoch},
        token->claims.expiresAt,
        tokens.clock(),
        std::move(kick),
        weak_from_this()
    ));
    State::Entry replacement{
        snapshot,
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "Auth|Jwt|OnlineRegistry|AccountLoginTransport_"
```

验证错误签名/alg/iss/aud/过期/未来iat/重复key/非规范base64url，100并发install后只有一个current。保存旧lease，完成新install后旧release不得变新记录。测试host成功不等于主程序真实密码可用。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 签名正确为何还需registry epoch？
2. 为何sub/epoch用string？
3. Kicks为何必须先于lock声明？
4. 旧连接release如何不删新session？

## H. 不依赖 AI 的实践任务

独立实现测试PasswordAccounts/Digest adapter（只用于fixture），再构造100次并发登录与延迟旧断连。验收currentCount=1，新binding完整不变，旧业务拒绝；额外注入token issue失败，旧登录必须仍有效。

## I. 实现状态

- **已实现且有证据：** 密码接口桩、严格JWT签发验证、踢旧、epoch与条件detach。
- **部分实现：** 生产主程序密码adapter不可用；测试注入账号可证明逻辑链。
- **尚未实现：** 持久化账号和跨进程认证权威/密钥轮换完整方案。
- **待验收：** 本轮统一套件已在五种transport/worker组合通过100并发登录、唯一赢家与JWT恢复；独立ASan/TSan及生产密码adapter仍待补。

**本轮已执行的共享证据：** AccountLoginTransport_epoll_0、AccountLoginTransport_epoll_4、AccountLoginTransport_asio_0、AccountLoginTransport_asio_4、AccountLoginTransport_ws，均在 [CTest控制台](../evidence/ctest-console.log) 标记Passed；准确运行范围与两项fd耗尽例外见 [验证记录](../evidence/验证记录.md)。这不改变“本页未单独重跑命令”的说明。

### 原计划阅读与个人训练边界

原理阅读：[JWT BCP RFC 8725](https://www.rfc-editor.org/rfc/rfc8725.html)：短期令牌、clock skew、replay 与撤销策略

成熟源码阅读：[Nakama session_registry.go](https://github.com/heroiclabs/nakama/blob/master/server/session_registry.go)：追注册/移除/断开，提炼 generation 不变量

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[认证与Session](../07-认证与Session管理.md)。
