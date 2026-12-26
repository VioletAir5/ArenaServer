<table-of-contents />


计划日期：2026-12-01；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day58](Day58.md) · [Day60](Day60.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：配置 TLS、WebSocket upgrade、超时、body/frame 限制、limit_req。

交付判据：代理后 trace/request id 保留；慢连接/突发有上限；上游 P99 不被隐藏。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Nginx HTTP反向代理处理WebSocket握手，Upgrade之后是长连接字节转发；limit_req限制HTTP请求率，不会自动限制升级后的每条聊天/战斗帧。原始Arena TCP不是HTTP，不能把它直接放进HTTP proxy_pass；若要转发raw TCP需独立stream路径。

TLS终止保护客户端到入口，入口到Gateway是否可信/加密要另定义。X-Forwarded-For、request_id、traceparent来自客户端时不可信，只有来自受控代理的清洗字段才可采用。连接对端地址在代理后可能全部变成Nginx，现有per-IP限制可能因此误伤。

原计划底层阅读：[Nginx reverse proxy](https://docs.nginx.com/nginx/admin-guide/web-server/reverse-proxy/)：proxy headers、timeouts、access control。

原计划成熟源码阅读：[Nginx limit_req module](https://github.com/nginx/nginx/blob/master/src/http/modules/ngx_http_limit_req_module.c)：追 key、共享状态、burst/delay/nodelay。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **范围｜ranges 视图惰性求值**（C59）— 速览：range view 通常非拥有且惰性组合，底层范围寿命和迭代器类别决定管道是否安全可复用；口述：①dangling 类型解决了什么问题？②ArenaServer 管理命令过滤流水线如何避免捕获短命对象？；深挖：[cppreference ranges](https://en.cppreference.com/w/cpp/ranges.html)
  - [ ] **隔离｜Linux capabilities**（L59）— 速览：capabilities 将 root 权限拆为独立能力集合，进程执行文件时按 permitted、effective、inheritable 等规则转换；口述：①CAP_NET_BIND_SERVICE 能最小化哪类权限？②ArenaServer 绑定低端口后如何丢弃不再需要的能力？；深挖：[capabilities(7)](https://man7.org/linux/man-pages/man7/capabilities.7.html)
  - [ ] ⭐ **网络｜RSS、RPS 与多核收包**（N59）— 速览：RSS 用网卡哈希把流量分到硬件队列，RPS 在软件层把包导向 CPU；队列、IRQ、应用线程和 NUMA 若布局不当，会产生跨核迁移与热点；口述：①RSS 为什么通常保持同一流落在同一队列？②ArenaServer one-loop-per-thread 如何对齐 NIC 队列、CPU 与连接分配？；深挖：[Linux Scaling in the Networking Stack](https://docs.kernel.org/networking/scaling.html)
  - [ ] **体系结构/系统｜自动扩缩容与控制回路**（S59）— 速览：自动扩缩容是带采样延迟和执行延迟的反馈控制；只按 CPU 阈值会滞后于突发，需结合队列、并发、预测、冷启动和稳定窗口避免抖动；口述：①扩容冷启动为何可能让控制器持续过量扩容？②ArenaServer Match/Lobby/Room 三类服务应选哪些不同指标和缩容保护？；深挖：[Kubernetes Horizontal Pod Autoscaling](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)
  - [ ] **算法与数据结构｜四叉树**（A59）— 速览：递归划分二维空间适应稀疏分布，但频繁移动会触发拆分合并；口述：①何时优于均匀网格？②大地图AOI怎样设最大深度？；深挖：[NIST Quadtree](https://xlinux.nist.gov/dads/HTML/quadtree.html)
  - [ ] **数据库｜Redis复制与故障转移**（D59）— 速览：复制默认异步，Sentinel负责监控选主但故障窗口仍可能丢已确认写；口述：①脑裂时会怎样？②Session epoch如何抵御旧主写？；深挖：[Redis Replication](https://redis.io/docs/latest/operate/oss_and_stack/management/replication/)
  - [ ] **分布式系统进阶｜全局唯一ID**（X59）— 速览：时间+节点+序列可无协调生成趋势递增ID，但要处理时钟回拨和节点ID冲突；口述：①Snowflake位宽如何定？②多机房战报ID怎样生成？；深挖：[Snowflake](https://blog.x.com/engineering/en_us/a/2010/announcing-snowflake)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 43）：C43 / L43 / N43 / S43 / A43 / D43 / X43；第2组（Day 27）：C27 / L27 / N27 / S27 / A27 / D27 / X27；第3组（Day 11）：C11 / L11 / N11 / S11 / A11 / D11 / X11。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：链表、栈与队列，4题）**：1. [2 Add Two Numbers](https://leetcode.cn/problems/add-two-numbers/)（Medium）　2. [19 Remove Nth Node From End](https://leetcode.cn/problems/remove-nth-node-from-end-of-list/)（Medium）　3. [23 Merge k Sorted Lists](https://leetcode.cn/problems/merge-k-sorted-lists/)（Hard）　4. [25 Reverse Nodes in k-Group](https://leetcode.cn/problems/reverse-nodes-in-k-group/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
- [ ] **收尾**：更新 README/ADR/性能或故障证据，写三句复盘：今天交付、最大风险、明天第一步。
</toggle>

## C. 需求拆解

按表中顺序落地。新增接口均为**待实现教学设计**；已存在的名称在 E 节给出依据。

<table header-row="true">
	<tr>
		<td>解决问题</td>
		<td>类 / 函数边界</td>
		<td>数据结构</td>
		<td>输入 → 输出</td>
		<td>实现顺序与边界</td>
	</tr>
	<tr>
		<td>明确两种入口</td>
		<td>IngressTopology</td>
		<td>HTTPS/WS 与raw TCP独立路由</td>
		<td>客户端协议 → 对应listener</td>
		<td>认证WS当前asio handshake；不伪称raw TCP可用HTTP代理</td>
	</tr>
	<tr>
		<td>固定TLS与升级</td>
		<td>Nginx配置（待建）</td>
		<td>证书链、TLS版本、Upgrade映射</td>
		<td>HTTPS握手 → WS隧道</td>
		<td>HTTP1.1升级头与Origin策略对齐；证书不入repo</td>
	</tr>
	<tr>
		<td>设置多层界限</td>
		<td>IngressLimits</td>
		<td>header/body/握手timeout、连接数</td>
		<td>慢连接/突发 → 拒绝</td>
		<td>limit_req只管握手请求；WS消息继续由应用限大小/率</td>
	</tr>
	<tr>
		<td>传递可信元数据</td>
		<td>ProxyIdentityContract</td>
		<td>可信代理、清洗IP/trace/request</td>
		<td>代理元数据 → 网关审计</td>
		<td>当前Gateway未解析XFF/PROXY身份，需新增契约</td>
	</tr>
	<tr>
		<td>分解延迟与验证</td>
		<td>IngressAcceptance</td>
		<td>request/upstream timing、状态码</td>
		<td>端到端 → 入口与上游差</td>
		<td>保留499/502/timeout；30分钟WS和10倍突发</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前Beast WebSocketServer已经有Origin验证、HTTP升级与消息/输出大小限制，main不做TLS；部署Nginx可终止TLS但不能改变现有应用对真实IP和trace metadata的理解。若所有连接peer变成代理地址，AdmissionController每IP默认100会把正常用户聚在同配额，不能简单信任任意XFF解决；应有可信源限定、清洗规则、adapter解析与测试。

超时有不同含义：握手/header读取限制防慢连接，proxy_read_timeout常是两次读取间隔而非整会话寿命，应用heartbeat与idle timeout要协调，避免正常安静WS被切断。[proxy_read_timeout官方说明](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_read_timeout)确认其衡量连续两次读取间隔，非整个响应总时间（本轮核对）。client_max_body_size不是WS解压后消息上限，升级后继续依赖应用frame/message limits；HTTP limit_req也不是聊天速率限制。这由HTTP请求限流与升级后隧道的不同边界推导：本轮核对了[Nginx limit_req](https://nginx.org/en/docs/http/ngx_http_limit_req_module.html)与[WebSocket proxying](https://nginx.org/en/docs/http/websocket.html)；Upgrade和Connection需显式传给上游。

延迟记录同时保存入口request time与upstream time，结合客户端E2E，解释TLS握手、排队、上游等待与发送慢peer。只看平均upstream会漏499/502和握手失败。替代方案应用内TLS减少代理hop但增加adapter/证书热更复杂度；当前优先明确边界，不能把未来配置当作已跑通入口。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
onHttpUpgrade(request):
  terminateTLSWithValidatedCertificatePolicy()
  enforceHandshakeAndConnectionBudgets()
  replaceUntrustedIdentityHeadersUnderTrustedProxyPolicy()
  preserveOrCreateBoundedCorrelationContext()
  proxyWebSocketToConfiguredGateway()
afterUpgrade:
  applicationEnforcesPerMessageSizeAndRate()
measureClientE2EAndIngressUpstreamTimingsSeparately()
```

本日主调用链（未来组件是待实现设计）：

```plain text
客户端TLS → Nginx握手/限流 → WS Upgrade → Beast Origin/大小校验 → Arena协议 → 应用限流 → 回包；raw TCP为另一路
```

失败时序与恢复：10倍突发时握手limit_req正常，但单WS连接持续发海量帧仍压垮应用。需要PacketRatePolicy和业务配额继续工作；入口拒绝不应把连接全转发后才排队。伪造XFF测试必须证明未经信任的客户端无法换IP逃过限流。

## E. 对照当前真实源码

- `services/gateway/src/net/WebSocketServer.cpp`：实际WebSocket状态与kMaxMessageBytes/kMaxQueuedBytes
- `services/gateway/app/main.cpp`：asio handshake监听TCP/WS，当前无TLS配置
- `services/gateway/src/net/AdmissionController.cpp`：按接入peer IP计数；代理后语义要重新设计
- `services/gateway/src/net/PacketRatePolicy.cpp`：升级后应用帧限速仍必要

实际源码节选，来自 services/gateway/src/net/WebSocketServer.cpp 第 46 行附近；以符号为长期定位入口：

```c++
using Error = boost::system::error_code;

constexpr std::size_t kMaxMessageBytes = 256 * 1024 + 8;
constexpr std::size_t kMaxQueuedBytes = 1024 * 1024;
constexpr auto kCloseTimeout = std::chrono::seconds(5);

class WebSocketConnection final
    : public ITransport,
      public std::enable_shared_from_this<WebSocketConnection>
{
    enum class State
    {
        ReadingHttp,
        Upgrading,
        Open,
        Draining,
        ClosePendingWrite,
        CloseHandshake,
        Closed
    };
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'WebSocket|PacketPolicyTest|AdmissionControllerTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>TLS/升级</td>
		<td>先建配置后nginx -t和握手检查</td>
		<td>TLS1.2/1.3，弱套件0，WS30分钟</td>
	</tr>
	<tr>
		<td>界限</td>
		<td>慢header/body、10倍burst和WS内洪泛</td>
		<td>超时/队列有界，HTTP与消息限流各生效</td>
	</tr>
	<tr>
		<td>身份</td>
		<td>伪造XFF、trace/request头</td>
		<td>只有可信代理清洗值进入身份边界</td>
	</tr>
	<tr>
		<td>延迟</td>
		<td>上游500ms与客户端慢读</td>
		<td>入口/上游/E2E差可解释，错误码不隐藏</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 59。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	TLS 1.2/1.3；弱套件 0；WebSocket 连续 30 分钟；突发 10× 下游仍有界；慢连接不超过超时；代理后 trace/request_id 贯通≥99.9%；入口/上游 P99 差可解释。
</callout>

- [ ] **验收工具**：nginx -t；curl -vk；openssl s_client；testssl.sh；wrk/k6；slowhttptest；tcpdump；Nginx access/upstream timing。
- [ ] **高风险问题**：WebSocket upgrade 头丢失；超时不一致；限流 key 错误误伤；慢连接耗尽 worker；TLS 配置/证书链错；499/502 被平均值掩盖。
- [ ] **诊断 SOP**：nginx -t→s_client 验证链/协议→access log 分解 request/upstream time→ss 看连接→tcpdump 握手→压慢连接/突发→调整 timeout/limit→重跑。
- [ ] **故障注入**：慢头/慢 body、10× burst、上游 500 ms、证书过期副本、断开 WebSocket、伪造 X-Forwarded-For。
- [ ] **必须保存的证据**：保存 TLS 扫描、nginx -t、状态码/P99、连接数、trace 贯通率、慢连接与限流报告。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 为什么limit_req不能限制升级后的每个Arena消息？
2. 当前per-IP配额在Nginx后会发生什么变化？
3. raw Arena TCP为什么不能直接用HTTP proxy_pass？
4. proxy超时、应用idle与heartbeat怎样避免误断？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：画HTTPS/WS与raw TCP两条入口图，在每层标身份、字节、连接和时间上限。扩展练习：设计可信代理元数据接口和伪造XFF测试，约束只能受控源启用；再建Nginx配置并验证TLS/升级/慢连接，配置不存在前不要复制命令假装已验证。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>Beast WS升级 / Origin / 消息界限</td>
		<td>已实现且有证据</td>
		<td>WebSocketServer.cpp</td>
	</tr>
	<tr>
		<td>Nginx/TLS部署和可信代理元数据</td>
		<td>尚未实现</td>
		<td>当前无相应配置/解析契约</td>
	</tr>
	<tr>
		<td>30分钟WS/10倍突发/99.9%关联</td>
		<td>无法确认</td>
		<td>本次未使用Nginx或TLS扫描工具</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
