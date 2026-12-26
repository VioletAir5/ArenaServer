<table-of-contents />


计划日期：2026-12-06；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day63](Day63.md) · [独立开发指南](../13-独立功能开发指南.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：干净环境部署；现场演示压测、Room crash、恢复、幂等结算；整理简历两版。

交付判据：Release tag、演示视频、性能报告、架构图、README、面试题库齐全。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

发布是把可追溯源码、二进制、配置schema、依赖和验证证据绑定成一个不可变交付物。标签只是命名，不证明测试、性能或故障恢复达标；tag后再改产物会使证据失效。密钥通过运行配置安全注入，不进入镜像/录像/简历材料。

现场演示检验可重复性，三次成功都要保存完整部署、压测、故障、恢复、资产核对与清理记录。游戏服务端版简历突出tick/同步/权威状态，通用后端版突出生命周期/有界资源/幂等；二者用相同事实，不放大规模。

原计划底层阅读：复盘 [Docker multi-stage builds](https://docs.docker.com/build/building/multi-stage/) + [C4 Model](https://c4model.com/diagrams)；写 90 天后续演进而非临时加功能。

原计划成熟源码阅读：[Envoy overload_manager_impl.cc](https://github.com/envoyproxy/envoy/blob/main/source/server/overload_manager_impl.cc) + [Envoy drain_manager_impl.cc](https://github.com/envoyproxy/envoy/blob/main/source/server/drain_manager_impl.cc)：最终检查过载与关闭；打 v1.0 tag。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] ⭐ **工程｜模块与头文件边界**（C64）— 速览：C++模块通过显式导出和导入减少文本包含耦合，但宏与传统头文件仍需边界治理；口述：①模块接口单元导出什么？②ArenaServer 核心协议库迁移模块要评估哪些构建约束？；深挖：[cppreference modules](https://en.cppreference.com/w/cpp/language/modules.html)
  - [ ] **时间｜单调时钟与实时时钟**（L64）— 速览：CLOCK_MONOTONIC 不受墙钟跳变影响，超时测量应优先使用单调时钟而非 CLOCK_REALTIME；口述：①NTP校时会怎样影响不同clock？②ArenaServer 定时器截止时间为何应使用单调时间？；深挖：[clock_gettime(2)](https://man7.org/linux/man-pages/man2/clock_gettime.2.html)
  - [ ] **网络｜DDoS 放大与入口分层防护**（N64）— 速览：无连接、可伪造源地址且响应远大于请求的 UDP 服务容易被反射放大；防护应结合源验证、边缘清洗、无状态挑战、速率限制与容量隔离；口述：①放大系数和反射分别利用了什么？②ArenaServer UDP 探测/战斗入口如何避免成为放大器并在攻击时保护已建立会话？；深挖：[BCP 38 / RFC 2827 — Network Ingress Filtering](https://www.rfc-editor.org/rfc/rfc2827.html)
  - [ ] **体系结构/系统｜Universal Scalability Law 与扩展极限**（S64）— 速览：USL 在并行开销之外显式考虑争用和一致性协调成本，解释增加节点后吞吐先增后降；拟合模型只能辅助定位，仍需用 profile 和对照实验确认机制；口述：①Amdahl 定律与 USL 的关注点有何不同？②ArenaServer 压测从 8 到 16 线程吞吐下降时如何区分锁争用、缓存一致性和共享下游瓶颈？；深挖：[Gunther — A General Theory of Computational Scalability](https://arxiv.org/abs/0808.1431)
  - [ ] **算法与数据结构｜工作窃取调度**（A64）— 速览：工作线程从本地端操作、空闲时窃取他端，降低竞争并平衡不规则任务；口述：①为何两端操作减少冲突？②ArenaServer后台任务怎样避免饿死网络线程？；深挖：[Work Stealing Paper](https://dl.acm.org/doi/10.1145/324133.324234)
  - [ ] **数据库｜Redis延迟诊断**（D64）— 速览：SLOWLOG记录命令执行时间而不含网络等待，Latency Monitor按事件追踪尖峰，两者需结合系统指标；口述：①慢日志为何看不到排队全貌？②如何定位大Key阻塞？；深挖：[Redis Latency Monitoring](https://redis.io/docs/latest/operate/oss_and_stack/management/optimization/latency-monitor/)
  - [ ] **分布式系统进阶｜形式化验证**（X64）— 速览：状态机规范与不变量模型检查可发现罕见交错，但模型抽象和实现映射仍需审查；口述：①安全与活性区别？②Room迁移协议怎样写TLA+不变量？；深挖：[TLA+ at Amazon](https://lamport.azurewebsites.net/tla/formal-methods-amazon.pdf)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 48）：C48 / L48 / N48 / S48 / A48 / D48 / X48；第2组（Day 32）：C32 / L32 / N32 / S32 / A32 / D32 / X32；第3组（Day 16）：C16 / L16 / N16 / S16 / A16 / D16 / X16。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：二分查找与答案二分，4题）**：1. [33 Search in Rotated Sorted Array](https://leetcode.cn/problems/search-in-rotated-sorted-array/)（Medium）　2. [34 First and Last Position](https://leetcode.cn/problems/find-first-and-last-position-of-element-in-sorted-array/)（Medium）　3. [74 Search a 2D Matrix](https://leetcode.cn/problems/search-a-2d-matrix/)（Medium）　4. [153 Find Minimum in Rotated Array](https://leetcode.cn/problems/find-minimum-in-rotated-sorted-array/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
- [ ] **LeetCode 周赛**：参加 [Weekly Contest](https://leetcode.cn/contest/)，赛后 60 分钟内补完未过题；周赛题不替代上面的 4 道 Medium/Hard，将至少 1 个技巧加入错题本。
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
		<td>汇总发布门</td>
		<td>ReleaseGateManifest</td>
		<td>source SHA/dirty diff/build/schema/evidence</td>
		<td>候选 → pass/blocked</td>
		<td>缺Docker/Storage/full chain时明确阻断v1.0完成</td>
	</tr>
	<tr>
		<td>干净部署与smoke</td>
		<td>FreshDeploymentRecipe</td>
		<td>依赖检查、配置模板、health</td>
		<td>新机器 → ≤15分钟可用</td>
		<td>不依赖开发者cache；当前loopback/密码stub须说明</td>
	</tr>
	<tr>
		<td>三次可重复demo</td>
		<td>DemoScenario</td>
		<td>固定输入、随机故障选择、cleanup</td>
		<td>三轮 → 全成功证据</td>
		<td>覆盖safe capacity、Room crash与旧epoch/重复事件</td>
	</tr>
	<tr>
		<td>资产与恢复核验</td>
		<td>ReleaseInvariantCheck</td>
		<td>ledger、event id、route、FD/RSS</td>
		<td>故障后 → 不变量报告</td>
		<td>MTTD≤60s、恢复≤10s，结算100次只变一次</td>
	</tr>
	<tr>
		<td>材料与后续90天</td>
		<td>PortfolioBundle</td>
		<td>报告/图/README/视频/两版简历</td>
		<td>同一manifest → 有效链接</td>
		<td>只写可复现数字；未来路线按风险/测量触发，不临时加功能</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

此日文档是未来release checklist与教程，不授权本次自动创建tag、发布镜像或修改源码。首先对Day33–63依赖做逐项证据审查：当前没有服务间RPC、PG/Redis结算、delta/AOI/聊天/赛季、Docker/Nginx与全链路bot，因此不能由“手册写完”推导工程v1.0已完成。已有网络/认证/匹配/Room局部能力可以真实展示，材料需明确范围。

候选固定后生成manifest含commit、工作树diff、编译器/flags、配置hash（不含密钥）、镜像digest、schema、原始测试/性能/fault报告索引。tag与产物hash一致性在部署前核验；如果候选变更，重新出产物并重跑受影响门，不继续沿用旧报告。录像要脱敏JWT/key/玩家数据。

demo顺序为部署→smoke→safe capacity压测→随机Room故障→runbook恢复→旧epoch拒绝→同一结算event重放100次→资产差异核验→清理。当前Room内存replay不能在kill-9后恢复，未来需完成持久checkpoint与owner授权。材料最后写90天演进，列明确未实现与验证触发，不为赶发布日期插入未审查功能。替代方案发布范围受限的预览版更诚实，但不能把它替代原v1.0全部门槛。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
candidate = freezeImmutableSourceBuildConfigSchema()
for requiredGate in fullOriginalScope:
  requireAuthoritativeEvidence(requiredGate)
if anyMissing: reportBlockedItemsWithoutClaimingRelease()
else:
  repeat3FreshDeployAndRandomFaultDemo()
  verifySafeCapacityAndRecoveryTimeline()
  replaySameSettlement100Times(); assertAssetDeltaOnce()
  validateAllLinksAndHashes()
  prepareReleaseAndTwoFactConsistentResumes()
record90DayRoadmapFromRemainingMeasuredRisks()
```

本日主调用链（未来组件是待实现设计）：

```plain text
完整需求证据门 → 固定候选manifest → 干净部署 → smoke/压测 → 随机故障 → runbook恢复 → 幂等/资产 → 三轮复现 → 链接hash → 发布材料
```

失败时序与恢复：第一次demo成功，第二次在Room crash后恢复丢掉last_seq，重试控制或结算再次生效。不能只交第一次视频；保存第二轮失败的checkpoint/事件与hash，修复恢复协议并从三轮重新验收。任何录制含JWT密钥的片段应重新脱敏录制，不上传泄漏材料。

## E. 对照当前真实源码

- `services/gateway/app/main.cpp`：当前可启动单进程与真实模式/配置限制
- `services/room/src/RoomActor.cpp`：现有本地replay与无持久化边界
- `services/storage/README.md`：真实资产结算尚未实现
- `CMakePresets.json`：发布Release/pipeline仍有缺口
- `docs/reports/v0.2-chaos-20261011.md`：已有演练报告可按真实范围展示，不能替代v1.0门槛

实际源码节选，来自 services/gateway/app/main.cpp 第 389 行附近；以符号为长期定位入口：

```c++
                    service::auth::JwtTokens>(std::move(jwt));
                online = std::make_shared<OnlineRegistry>(
                    onlineConfig
                );
                service::match::QueueConfig matchConfig;
                matchConfig.maxQueued = positiveLimit(
                    "ARENA_MATCH_MAX_QUEUED",
                    1024
                );
                matchConfig.maxTickets = positiveLimit(
                    "ARENA_MATCH_MAX_TICKETS",
                    4096
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'RoomActorTest|RoomTransport|MatchmakingTransport|MessageDrainTransport' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>部署一致</td>
		<td>新环境三次校验manifest/hash</td>
		<td>≤15分钟，产物与source一致，无secret</td>
	</tr>
	<tr>
		<td>随机故障</td>
		<td>Room kill/旧epoch/重复outbox随机选</td>
		<td>MTTD≤60s、恢复≤10s、无双owner</td>
	</tr>
	<tr>
		<td>资产幂等</td>
		<td>同一结算重放100次</td>
		<td>资产只变一次，ledger与outbox一致</td>
	</tr>
	<tr>
		<td>交付材料</td>
		<td>逐链接/视频/报告/图/简历</td>
		<td>全部有效，同一证据口径，三次demo全成功</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 64。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	干净环境≤15 分钟部署；demo 脚本 3 次全成功；压测达到 safe capacity；Room crash MTTD≤60 秒、恢复≤10 秒；重复结算 100 次资产只变一次；全部交付物链接有效。
</callout>

- [ ] **验收工具**：release tag；Docker Compose；Trivy；k6；chaos script；Prometheus/Jaeger；SQL invariant；link checker；sha256sum。
- [ ] **高风险问题**：发布物与源码不一致；配置/密钥泄漏；demo 偶然成功；tag 后修改；故障注入未清理；恢复脚本非幂等；简历指标不可复现。
- [ ] **诊断 SOP**：校验 tag/hash→全新环境部署→跑 smoke→压测→注入 Room crash→按 runbook 恢复→重复结算→核对资产/指标→清理环境→逐链接验收。
- [ ] **故障注入**：现场随机选择 Room kill、Redis 延迟、旧 epoch 消息、重复 outbox；不允许预先固定唯一故障路径。
- [ ] **必须保存的证据**：保存 tag/hash、3 次 demo 录像、部署/压测原始数据、故障时间线、资产 SQL、性能报告、架构图、README、简历两版。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 手册完成、tag存在与工程v1.0完成分别证明什么？
2. 当前Room replay为什么还不足以现场演示kill-9恢复？
3. 两版简历怎样改变叙事而不改变事实和规模？
4. 发布候选变更后哪些证据必须重新跑？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：用当前真实能力制作只读交付manifest，列出可以展示的网络/Room行为与尚缺的v1.0门。扩展练习：待全部实现后独立从新环境录三次完整demo，按hash核对源码/产物，随机故障并重放结算；本次文档工作不替你创建发布tag或伪造视频/性能结论。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>当前网络/Auth库/Match/Room局部基础</td>
		<td>已实现且有证据</td>
		<td>本篇E链接与对应手册专题</td>
	</tr>
	<tr>
		<td>v1.0完整依赖/发布流水线/持久恢复</td>
		<td>尚未实现</td>
		<td>原计划全范围仍有明确工程缺口</td>
	</tr>
	<tr>
		<td>tag/三次demo/两版简历/全部证据包</td>
		<td>无法确认</td>
		<td>本任务不创建release；需实际发布验收产物</td>
	</tr>
	<tr>
		<td>本日教程与90天演进方法</td>
		<td>已实现且有证据</td>
		<td>本篇提供步骤/门槛；不是发布完成声明</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
