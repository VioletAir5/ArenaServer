<table-of-contents />


## 设计背景：密码正确不等于连接仍有权操作

认证（Authentication）证明身份；会话授权（Session authority）决定当前哪个连接可代表该身份。若只在登录成功时把bool设true，旧连接的异步任务在新登录后仍可执行，旧断开还可能删除新会话。

本项目用三层对象：owner线程上的ConnectionSession，跨线程可检查撤销的SessionLease，以及互斥量保护的OnlineRegistry。domain::Session是独立教学/领域状态机，不是一个socket包装器。旧网络SessionManager已删除，不要把同名历史类放进当前链路。

源码：`services/gateway/include/net/ConnectionContext.h`、`services/gateway/include/net/OnlineRegistry.h`、`services/gateway/src/net/LoginHandler.cpp`、`services/auth/src/JwtTokens.cpp`。

## 字段、所有权和不变量

<table header-row="true">
	<tr>
		<td>类型/字段</td>
		<td>含义</td>
		<td>不变量</td>
	</tr>
	<tr>
		<td>ConnectionContext.connectionId/peer/acceptedAt</td>
		<td>物理连接、不可信客户端无法替换的peer、accept时间</td>
		<td>const；id非0且不等于fd</td>
	</tr>
	<tr>
		<td>ConnectionSession.m_owner</td>
		<td>构造线程</td>
		<td>公开状态访问先requireOwner</td>
	</tr>
	<tr>
		<td>m_loginState</td>
		<td>Pending/Authenticated/Expired</td>
		<td>只允许Pending的一次登录决策</td>
	</tr>
	<tr>
		<td>m_binding</td>
		<td>shared SessionLease</td>
		<td>shared延寿，不允许外线程改Session</td>
	</tr>
	<tr>
		<td>CloseEndpoint.mutex/post</td>
		<td>持久投递句柄</td>
		<td>安装一次；cleanup后失效；回调锁外调用</td>
	</tr>
	<tr>
		<td>SessionBinding</td>
		<td>playerId/connectionId/epoch</td>
		<td>三元组必须完整相等</td>
	</tr>
	<tr>
		<td>SessionLease.m_valid</td>
		<td>原子授权撤销</td>
		<td>release-store；current acquire-load</td>
	</tr>
	<tr>
		<td>OnlineSnapshot.sessionId</td>
		<td>逻辑会话</td>
		<td>合法JWT恢复保留；密码替换重建</td>
	</tr>
	<tr>
		<td>roomEpoch</td>
		<td>成员代次</td>
		<td>真正进出/换房变化；与auth epoch不同</td>
	</tr>
	<tr>
		<td>State.players/rooms</td>
		<td>玩家与room双索引</td>
		<td>单锁事务保持互相一致</td>
	</tr>
	<tr>
		<td>graceDeadline/expiresAt</td>
		<td>steady断线期限/墙钟JWT到期</td>
		<td>两种时间语义分别校验，不相互替代</td>
	</tr>
</table>

Registry默认最多100000保留玩家、10000非空roster、64成员/房；Detached也占限额，防断线重连把内存上限绕开。初始化epoch/sessionId取随机种子再递增，降低重启身份误复用，但它不是持久化跨进程全局epoch权威。

ConnectionSession持有lease，Registry的当前Entry也持有active lease；lease只弱持Registry，不持socket。cleanup先清关闭投递端点，再release lease并设Expired。最终Session可在业务线程释放，此时没有活跃owner访问者，cleanup只触达独立同步的端点和Registry；不能因此允许任意外线程调用loginState/binding。

## 密码适配与生产入口限制

`services/auth/src/LoginAuthenticator.cpp`先限制account≤128、password≤1024且非空，再查PasswordAccounts；digest为空或大于4096返回Unavailable，PasswordDigest::verify为false返回InvalidCredentials，适配器错误分类透传。

这是可注入接口，不是内置安全密码数据库/KDF。main装配UnavailablePasswordAccounts与UnavailablePasswordDigest；本次测试里的内存账号与摘要fixture只验证控制流。主线下一步应在独立阻塞/CPU工作池接真实账户与强密码摘要，不能把同步KDF塞进I/O线程。

## JwtTokens::verify 逐步走查

JwtTokens::verify由登录handler的JWT分支调用，输入完整token字符串，返回expected<TokenClaims,AuthError>。它是同步函数，在当前handler调用线程执行，没有内部任务投递与Registry锁。

1. token总长最多4096，要求恰好两处分隔点。
2. base64url分别限制header512、payload2048、signature32，重编码验证规范表示，拒绝padding与非零残余位。
3. header必须是恰好两个字段的扁平JSON，alg=HS256、typ=JWT；算法不会由输入自由选择。
4. 对原始header.payload计算HMAC-SHA256；OpenSSL错误返回Unavailable，固定32字节签名用CRYPTO_memcmp比较。
5. payload必须恰好7字段，iss/aud匹配配置。双JSON解析器分别检查重复键与标量类型，拒绝嵌套和字段混淆。
6. sub/epoch为规范非零十进制字符串，避免JSON double丢失64位整数。
7. iat/nbf/exp是受2^53−1上限约束的非负整数；检查未来签发、尚未生效、已到期、时间排序与最长lifetime。
8. 成功返回拥有值的claims，仍需Registry安装/恢复校验。有效签名不自动创建在线记录。

中间字符串、JSON对象和集合会分配内存，大小先受输入限制；配置对象不可变，注入clock必须线程安全。这里的m_now来自应用契约，不是C++自动保证。

项目限制算法、验证issuer/audience的方向与[JWT最佳实践RFC8725](https://www.rfc-editor.org/info/rfc8725/)一致。此链接解释通用原则；上述精确字段与上限是项目实现事实。

## install：把并发登录变成一个提交点

重点实现：`services/gateway/src/net/OnlineRegistry.cpp:303`。

调用方LoginHandler已验证密码或token，将player、connectionId、可选resume claims、JwtTokens和持久kick句柄传入。id必须非0、kick有效、Registry必须由shared_ptr管理，否则抛invalid_argument。

实际源码节选：

```c++
// services/gateway/src/net/OnlineRegistry.cpp：sameBinding
return left.playerId == right.playerId &&
       left.connectionId == right.connectionId &&
       left.epoch == right.epoch;
```

这是旧close不能误伤新记录的核心，不可简化为playerId相同。

<table header-row="true">
	<tr>
		<td>阶段</td>
		<td>操作与状态</td>
		<td>分配、同步与失败</td>
	</tr>
	<tr>
		<td>准备</td>
		<td>Kicks先构造，再unique_lock；检查stopped</td>
		<td>逆序析构保证先解锁后踢线</td>
	</tr>
	<tr>
		<td>校验</td>
		<td>prune当前player；恢复必须记录存在且epoch/expiry相等</td>
		<td>不扫描全部玩家；容量满才全量prune</td>
	</tr>
	<tr>
		<td>构造</td>
		<td>签发nextEpoch token、准备snapshot/lease/replacement</td>
		<td>多处分配/HMAC；提交前失败保留旧有效状态</td>
	</tr>
	<tr>
		<td>提交</td>
		<td>插入或撤销旧lease并替换Entry；更新epoch/sessionId</td>
		<td>Registry单锁串行化；只操作值与原子，不改外线程Session</td>
	</tr>
	<tr>
		<td>返回</td>
		<td>解锁、尽力日志、返回SessionGrant</td>
		<td>日志失败不回滚提交；Kicks在锁外调用旧端点</td>
	</tr>
</table>

恢复保留sessionId、roomId、roomEpoch，但更换物理connectionId、auth epoch与token。密码替换新建逻辑session并删除旧roster成员。未完成物理踢线前，旧lease已原子失效，Dispatcher与业务owner再次检查就能拒绝旧请求。

## 完整登录与重连时序

```mermaid
sequenceDiagram
    participant IO as 连接owner
    participant Route as LoginHandler
    participant Auth as Password/JWT
    participant Reg as OnlineRegistry
    participant Old as 旧连接poster
    IO->>Route: 已解码LoginRequest
    Route->>Auth: authenticate或verify
    Auth-->>Route: 已验证PlayerId/claims
    Route->>Reg: install(player, connection, resume, kick)
    Reg->>Reg: 锁内校验/准备/提交并撤销旧lease
    Reg-->>Old: 解锁后请求close
    Reg-->>Route: lease/token/snapshot
    Route->>IO: session.bind(lease)
    Route-->>IO: complete(LoginResponse)
    Note over IO: Dispatcher回到owner检查仍有效后编码发送
```

JWT恢复窗口采用steady_clock grace，token到期采用墙钟。detach只处理完全匹配且Online的绑定，第一次设connectionId=0、Detached、graceDeadline；重复detach不延长期限。旧lease.release晚于新install时，sameBinding失败，无副作用。

OnlineRegistryMaintenance每100ms清理过期记录，不依赖客户端继续发包；查询/恢复本身也判断期限，所以定时器延迟不扩大授权窗口。roomMembers返回拥有副本并按PlayerId排序，worker不持有内部Entry指针。

## 边界与竞态

- 两个并发密码登录：锁串行提交，最后提交的lease有效。物理close延迟无妨；业务提交前仍要查当前绑定。
- JWT已签名但Registry无记录：恢复拒绝。冷启动main没有真实密码入口，因此不能凭空完成首个生产登录。
- close与bind交错：owner串行执行Session状态；跨线程只有持久post，关闭后邮箱拒绝晚到动作；bind前lease被另一次登录撤销会返回false并release。
- 旧Session析构：release携带旧三元组，不能删除新绑定。
- grace边界：now≥deadline拒绝；重复断开不能刷新；token先到期时即使grace未到也失效。
- clock注入抛异常：detach捕获并移除记录，避免永久Online；注入clock禁止重入Registry，否则会在同一非递归mutex上死锁。
- 当前密码handler同步执行，若未来DB/KDF慢会阻塞worker；必须先提取拥有的请求与值身份，再跨线程，不能在后台访问ConnectionSession。
- 已提交业务成功但响应晚到/断开：Dispatcher能抑制回包，不会撤销动作；幂等由业务另行保证。

### 授权检查的线性化边界

原子撤销保证后续观察失效的lease不能授权；它不回滚已经通过授权检查的业务。RoomService在tick cutoff读取一份roster，再对本批次授权与step；Registry的新登录可在取完快照后并发提交。两者没有共同事务，因此不能承诺“install返回的那一刻起，早已接纳的旧输入绝不会进入当前tick”。当前应按授权观察点与tick截断理解；若产品要求更强的撤销提交语义，需要管理owner上的fence更新/确认协议并测试交错，而非再加一个atomic bool。

## 测试与复现

重点看tests/auth/AuthSessionTest.cpp、OnlineRegistryTest.cpp、OnlineRegistryMaintenanceTest.cpp、OnlineProtocolTest.cpp及两个Python集成脚本。测试含替换/恢复、epoch、旧释放、边界clock、roster/容量与transport组合；查看具体断言后再解释覆盖。

```bash
ctest --test-dir build -R 'Auth|Online|AccountLogin' --output-on-failure
```

本轮统一gcc15套件结果与命令在[验证记录](evidence/验证记录.md)。测试fixture能验证链路，不能证明真实密码KDF/数据库已接入；本轮未执行密码安全评估、密钥轮换、跨进程会话与时间漂移演练。

最小故障测试：固定墙钟与steady clock，安装A、恢复B、调用A.release；断言B epoch未变、在线数1、房间仍在。再把steady推进到grace恰好边界，断言恢复拒绝，而不是sleep等结果。

## 独立实现能力

自测：为什么JWT签名验证与会话epoch都需要？sessionId、connectionId、roomEpoch分别保护哪一层？为什么Kicks要先于lock局部变量构造？为什么把用户名放token后不能信任LoginRequest.account覆盖sub？

最小练习：不看实现，写一个只含install/detach的内存权威，支持三元组条件释放与假时钟，测试旧释放不影响新绑定。

工程扩展：给密码适配器接异步账户查找和摘要工作池，约束是owner线程只绑定lease，所有回调通过poster，停止后不访问Session，明文/摘要/token均不入日志；验收覆盖超时、重复完成、断开和新登录抢占。不变量是单一有效lease、双索引一致、期限不延长、回调锁外执行。
