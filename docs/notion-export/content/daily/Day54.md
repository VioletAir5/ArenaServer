<table-of-contents />


计划日期：2026-11-26；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day53](Day53.md) · [Day55](Day55.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：实现版本化活动配置、定时开关、GM RBAC、审批/审计桩。

交付判据：坏配置不能发布；回滚立即生效；GM 命令幂等且全审计。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

配置发布是把一组互相约束的参数原子换成不可变快照，逐字段更新会产生混合版本。Schema只验证形状，语义校验还要验证时间窗口、奖励预算和引用存在。活动日历用UTC或明确时区的实时时钟，超时/退避用单调时钟，不能互换。

GM RBAC要区分身份、角色、作用域、审批与具体命令参数；普通玩家JWT并不自动授予管理权限。幂等键须作用于命令与批准版本，审计是操作前后可对账的证据；break-glass也要有受限范围与过期。

原计划底层阅读：配置快照、时钟、权限最小化、break-glass。

原计划成熟源码阅读：[Skynet service_mgr.lua](https://github.com/cloudwu/skynet/blob/master/service/service_mgr.lua)：对照服务管理接口，区分控制面与数据面。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **异步｜packaged_task 与可调用对象结果**（C54）— 速览：packaged_task 把可调用对象与 future 共享状态连接，可移动但不可复制，并将异常存入结果状态；口述：①packaged_task 与 async 的控制权有何差异？②ArenaServer 工作池怎样包装带返回值的任务？；深挖：[cppreference packaged_task](https://en.cppreference.com/w/cpp/thread/packaged_task.html)
  - [ ] **同步｜pthread互斥锁类型**（L54）— 速览：普通、错误检查、递归和健壮互斥锁语义不同，默认类型不承诺用法错误检测；口述：①robust mutex 的 EOWNERDEAD 如何恢复？②ArenaServer 共享内存锁适合哪种类型？；深挖：[pthread_mutex_lock(3)](https://man7.org/linux/man-pages/man3/pthread_mutex_lock.3p.html)
  - [ ] **网络｜IP Anycast 与就近入口路由**（N54）— 速览：Anycast 让多个站点宣告同一地址，由路由系统把客户端送往拓扑上更优的实例；路由收敛会改变落点，因此它适合无状态入口或具重连能力的会话，不保证应用级粘性；口述：①Anycast 与 DNS 地理调度在故障切换和缓存粒度上有何差异？②ArenaServer 全球 Gateway 使用 Anycast 时，BGP 路由变化导致长连接断开后如何安全重连并恢复 session epoch？；深挖：[RFC 4786 — Operation of Anycast Services](https://www.rfc-editor.org/rfc/rfc4786.html)
  - [ ] **体系结构/系统｜配置原子发布与回滚**（S54）— 速览：配置应具版本、校验、分阶段发布和原子切换，读取路径使用不可变快照可避免半更新；配置“加载成功”不代表业务语义安全；口述：①为什么逐字段修改共享配置会产生混合版本？②ArenaServer 活动配置怎样预校验、灰度、记录生效版本并一键回滚？；深挖：[etcd API Guarantees](https://etcd.io/docs/v3.6/learning/api_guarantees/)
  - [ ] ⭐ **算法与数据结构｜Count-Min Sketch**（A54）— 速览：多行哈希计数取最小值，只会高估；误差由宽度深度概率控制；口述：①为何取最小？②怎样发现高频协议而限制内存？；深挖：[Count-Min Sketch](https://dimacs.rutgers.edu/~graham/pubs/papers/cm-full.pdf)
  - [ ] **数据库｜事务型Outbox**（D54）— 速览：业务行与事件同事务写入，relay至少一次发布，因此消费者仍需幂等；口述：①为何不用先写库再发MQ？②ArenaServer事件表如何清理？；深挖：[Debezium Outbox](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html)
  - [ ] **分布式系统进阶｜Singleflight**（X54）— 速览：相同键并发miss合并为一次加载，需限制等待、错误共享和热点键资源；口述：①与缓存锁区别？②配置冷启动怎样防击穿？；深挖：[Go singleflight](https://pkg.go.dev/golang.org/x/sync/singleflight)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 38）：C38 / L38 / N38 / S38 / A38 / D38 / X38；第2组（Day 22）：C22 / L22 / N22 / S22 / A22 / D22 / X22；第3组（Day 6）：C06 / L06 / N06 / S06 / A06 / D06 / X06。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：字符串与 Trie，4题）**：1. [211 Add and Search Words](https://leetcode.cn/problems/design-add-and-search-words-data-structure/)（Medium）　2. [421 Maximum XOR](https://leetcode.cn/problems/maximum-xor-of-two-numbers-in-an-array/)（Medium）　3. [677 Map Sum Pairs](https://leetcode.cn/problems/map-sum-pairs/)（Medium）　4. [1268 Search Suggestions](https://leetcode.cn/problems/search-suggestions-system/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>定义配置快照</td>
		<td>ActivityConfigSnapshot</td>
		<td>version/schema/hash/window</td>
		<td>原文 → immutable snapshot</td>
		<td>先语法再语义，拒绝反转时间和超预算奖励</td>
	</tr>
	<tr>
		<td>影子加载与原子发布</td>
		<td>ConfigPublisher</td>
		<td>当前/候选shared_ptr<const></td>
		<td>候选 → active version</td>
		<td>单次原子指针替换；请求固定持一版本</td>
	</tr>
	<tr>
		<td>灰度与回滚</td>
		<td>ConfigRollout</td>
		<td>目标群、epoch、lastGood</td>
		<td>版本异常 → 新发布动作</td>
		<td>回滚也有新发布序号；旧schema可能不兼容</td>
	</tr>
	<tr>
		<td>GM授权链</td>
		<td>GmCommandAuthorizer</td>
		<td>RBAC表、scope、approval</td>
		<td>身份+命令 → allowed/deny</td>
		<td>执行时复查权限；降权后重放要拒绝</td>
	</tr>
	<tr>
		<td>幂等与审计</td>
		<td>GmCommandLedger</td>
		<td>command_id、参数hash、result</td>
		<td>重复命令 → 同结果或冲突</td>
		<td>审计与副作用事务性；相同key不同参数不能复用</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

配置读线程先获取一个shared_ptr<const Snapshot>并在整个请求持有；发布者离线构造/校验新对象后原子替换指针。atomic<shared_ptr>只保证指针发布，不让Snapshot内部可变字段自动线程安全。每个事件日志带config version/hash，才能解释灰度期间为什么两名玩家结果不同。

回滚不是把版本号倒回旧值，否则迟到配置推送可能重新覆盖。可用单调publish epoch指向旧内容hash；新请求得到恢复后的内容，已经开始的请求按固定版本完成或按契约取消。活动开关临界点定义闭开区间[start,end)，以明确时区转成UTC；定时器只做唤醒，实际执行再核对时间与版本。

GM命令链应为验身份→验scope/权限→验审批→验参数→幂等→副作用+审计提交。令牌过期、角色降权都应在执行点有效；审批是对具体参数hash，不是一次审批任意改数。当前OnlineRegistry session fencing可借鉴身份代数，但没有GM权限/活动发布。替代方案shared_mutex保护整个快照简单，但读取持锁跨IO会拖慢写者；不可变快照更适合读多写少且需要版本一致的路径。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
candidate = parseAndValidateSchemaAndSemantics(raw)
shadowCheck(candidate)
publish(epoch+1, sharedImmutable(candidate))
handleGm(command, identity):
  verifyCurrentRoleScopeAndApprovalHash()
  old = ledger.find(command.id)
  if old and old.parametersHash!=hash(command): rejectConflict()
  elif old: return old.result
  else: transaction(applySideEffect, insertAuditAndIdempotency)
rollback -> publish(epoch+1, previousGoodContent)
```

本日主调用链（未来组件是待实现设计）：

```plain text
配置输入 → schema/语义 → shadow → immutable原子切换 → 请求固定版本；GM身份 → 权限/审批 → 参数hash幂等 → 副作用+审计
```

失败时序与恢复：审批后攻击者改rewardAmount却沿用command_id，若只查key就可能把授权内容替换。幂等记录存参数hash并比较，不同内容返回Conflict。配置发布中crash只应看到旧或新完整快照，不出现半数玩家读混合字段。

## E. 对照当前真实源码

- `services/gateway/app/main.cpp`：positiveLimit/listenerPort为当前启动环境配置，尚非热发布
- `services/gateway/src/net/OnlineRegistry.cpp`：现有SessionBinding fencing可作身份校验前置
- `services/auth/include/auth/JwtTokens.h`：现有JWT凭证不等同GM RBAC授权
- `services/storage/README.md`：无GM命令事务ledger与审计存储

实际源码节选，来自 services/gateway/app/main.cpp 第 50 行附近；以符号为长期定位入口：

```c++
std::size_t positiveLimit(const char* name, std::size_t fallback)
{
    const auto* configured = std::getenv(name);
    if (!configured)
        return fallback;
    const std::string_view text(configured);
    std::size_t result = 0;
    const auto parsed = std::from_chars(
        text.data(),
        text.data() + text.size(),
        result
    );
    if (parsed.ec != std::errc{} ||
        parsed.ptr != text.data() + text.size() || result == 0)
        throw std::invalid_argument(
            std::string(name) + " must be a positive integer"
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'AuthSessionTest|OnlineRegistryTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>坏配置</td>
		<td>缺字段、引用错误、窗口反转</td>
		<td>100%拒发布，旧快照不变</td>
	</tr>
	<tr>
		<td>并发版本</td>
		<td>1万读线程/请求与切换</td>
		<td>单请求一版本，零race，≤30秒回滚</td>
	</tr>
	<tr>
		<td>权限</td>
		<td>未授权/过期/降权后重放</td>
		<td>100%拒绝且审计完整</td>
	</tr>
	<tr>
		<td>幂等</td>
		<td>同命令100次与同key异参数</td>
		<td>副作用一次，参数冲突明确拒绝</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 54。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	坏配置 100% 阻止发布；版本切换/回滚≤30 秒；1 万并发读 0 race；GM 未授权请求 100% 拒绝；命令重复 100 次副作用仅一次；审计不可缺项。
</callout>

- [ ] **验收工具**：CUE/JSON Schema；RBAC table tests；TSan；OpenTelemetry；Prometheus config_version；审计 SQL；OPA 可选。
- [ ] **高风险问题**：定时边界/时区错误；配置部分发布；GM 越权；幂等键碰撞；回滚旧配置不兼容；审批与执行循环依赖。
- [ ] **诊断 SOP**：先验 schema+语义→生成 diff→影子加载→原子切换→监控版本→失败回滚；GM 依次验身份/权限/审批/幂等/审计。
- [ ] **故障注入**：缺字段、时间窗口反转、发布中 crash、重复 GM 命令、过期 token、角色降级后重放请求。
- [ ] **必须保存的证据**：保存配置校验矩阵、切换/回滚时间线、RBAC 测试、幂等 SQL、审计完整率。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 启动环境变量校验为何不是活动热发布？
2. atomic shared_ptr能否保护对象内部可变map？
3. 回滚为什么还应增加publish epoch？
4. 审批为什么必须绑定命令参数hash？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：写ActivityConfig语义validator，测试[start,end)与UTC转换，坏配置保持旧快照。扩展练习：用fake ledger设计GM execute接口，保存参数hash、授权版本、结果与审计；验收同key异参数冲突、角色降权后重放拒绝和发布crash的旧/新完整性。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>启动参数校验 / JWT与session前置</td>
		<td>已实现且有证据</td>
		<td>main配置解析、JwtTokens、OnlineRegistry</td>
	</tr>
	<tr>
		<td>活动热发布 / GM RBAC / ledger审计</td>
		<td>尚未实现</td>
		<td>当前无对应控制面服务</td>
	</tr>
	<tr>
		<td>30秒回滚/1万并发/100次幂等</td>
		<td>无法确认</td>
		<td>需要实现与量化报告</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
