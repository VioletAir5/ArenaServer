<table-of-contents />


计划日期：2026-12-03；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day60](Day60.md) · [Day62](Day62.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：补 Context/Container/关键 Component、时序图、5 篇 ADR、部署/故障 runbook。

交付判据：陌生同学 30 分钟可启动并演示；所有图与实际端口/进程一致。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

C4不同视图回答不同问题：Context说明外部用户与系统边界，Container说明可独立运行部署的进程/存储，Component说明进程内职责。把链接到同一进程的C++库画成已部署Container会误导故障域和调用成本。

ADR记录当时上下文、候选方案、选择和后果，不是把最终架构图复制五次。Runbook是给不知道系统细节的人按条件执行的诊断流程，需要入口信号、只读检查、最小可逆缓解、验证、回滚/升级；不能只写“重启服务”。

原计划底层阅读：[C4 Model](https://c4model.com/diagrams)：视图受众；MADR：Context/Decision/Consequences。

原计划成熟源码阅读：[Envoy server.cc](https://github.com/envoyproxy/envoy/blob/main/source/server/server.cc)：用真实初始化顺序校验启动图。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **设计｜类型擦除**（C61）— 速览：类型擦除以统一运行期接口隐藏具体类型，可在模板实例化规模、值语义和间接调用间权衡；口述：①std::function 的类型擦除成本来自哪里？②ArenaServer 如何设计可替换任务对象？；深挖：[cppreference function](https://en.cppreference.com/w/cpp/utility/functional/function.html)
  - [ ] **可观测性｜procfs进程指标**（L61）— 速览：procfs 暴露进程、线程、fd和内存等内核视图，但读取是瞬时快照且字段语义需按文档解释；口述：①RSS、VmSize 与 PSS 有何差异？②ArenaServer 内存上涨如何从 smaps_rollup 入手？；深挖：[proc(5)](https://man7.org/linux/man-pages/man5/proc.5.html)
  - [ ] **网络｜抓包、校验和卸载与观测陷阱**（N61）— 速览：主机抓包可能在校验和由网卡补全前看到“错误校验和”，也可能因 GRO/GSO 看到与线上帧不同的大包；分析必须结合抓包位置和 offload 设置；口述：①为什么 tcpdump 在发送端显示 bad checksum 未必是真故障？②ArenaServer 排查重传时应在哪些节点抓包并如何对齐时间？；深挖：[Linux ethtool netlink documentation](https://docs.kernel.org/networking/ethtool-netlink.html)
  - [ ] **体系结构/系统｜Linux Capabilities 与最小权限**（S61）— 速览：capability 把传统 root 权限拆分为可独立授予的能力集合；容器以非 root 运行仍应删除不需要的 capability，避免高权限系统调用扩大逃逸影响；口述：①绑定低端口为何可能涉及 CAP_NET_BIND_SERVICE？②ArenaServer Gateway 监听 443 时如何借助前置代理而不是授予完整 root？；深挖：[capabilities(7)](https://man7.org/linux/man-pages/man7/capabilities.7.html)
  - [ ] ⭐ **算法与数据结构｜外部排序**（A61）— 速览：内存生成有序段后多路归并，I/O次数由内存与归并路数主导；口述：①为何选择多路归并？②离线排行结算怎样处理超内存日志？；深挖：[NIST External Sort](https://xlinux.nist.gov/dads/HTML/externalSort.html)
  - [ ] **数据库｜Redis Lua原子性**（D61）— 速览：脚本在服务器串行原子执行但不能回滚，长脚本会阻塞其他请求；口述：①脚本报错后已执行写会怎样？②库存扣减脚本如何限时？；深挖：[Redis Scripting](https://redis.io/docs/latest/develop/programmability/eval-intro/)
  - [ ] **分布式系统进阶｜Runbook自动化**（X61）— 速览：Runbook应把触发条件、诊断证据、可逆动作和升级路径编码化，自动化前先保证幂等与护栏；口述：①何时不该自动修复？②房间节点过载处置如何演练？；深挖：[Google SRE Automation](https://sre.google/sre-book/automation-at-google/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 45）：C45 / L45 / N45 / S45 / A45 / D45 / X45；第2组（Day 29）：C29 / L29 / N29 / S29 / A29 / D29 / X29；第3组（Day 13）：C13 / L13 / N13 / S13 / A13 / D13 / X13。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：图搜索与最短路，4题）**：1. [127 Word Ladder](https://leetcode.cn/problems/word-ladder/)（Hard）　2. [133 Clone Graph](https://leetcode.cn/problems/clone-graph/)（Medium）　3. [200 Number of Islands](https://leetcode.cn/problems/number-of-islands/)（Medium）　4. [332 Reconstruct Itinerary](https://leetcode.cn/problems/reconstruct-itinerary/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>导出当前事实</td>
		<td>RuntimeInventory</td>
		<td>进程/端口/env/target/owner</td>
		<td>源码与运行态 → 表</td>
		<td>main和CMake优先；目标设计另标planned</td>
	</tr>
	<tr>
		<td>绘当前视图</td>
		<td>CurrentC4Model</td>
		<td>一个ArenaServer进程及内嵌库</td>
		<td>真实结构 → 图</td>
		<td>Asio/epoll是可选后端，WS仅特定模式；不画服务间RPC已通</td>
	</tr>
	<tr>
		<td>写五项ADR</td>
		<td>DecisionRecord</td>
		<td>context/options/decision/consequences</td>
		<td>真实取舍 → ADR</td>
		<td>例如owner、协议、准入、session fencing、tick；历史日期有证据才写</td>
	</tr>
	<tr>
		<td>写五个runbook</td>
		<td>FailureRunbook</td>
		<td>信号/检查/动作/验证/回滚</td>
		<td>故障 → 可执行流程</td>
		<td>区分已有场景与PG/Redis等未来依赖，不给不存在命令</td>
	</tr>
	<tr>
		<td>盲测与维护</td>
		<td>DocumentationAcceptance</td>
		<td>30分钟记录、链接/符号检查</td>
		<td>新读者 → 启动demo</td>
		<td>先不用作者口头补充；图/端口/owner逐项核对</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

当前docs/architecture/README明确是target proposal，其中对Room范围的叙述可能滞后于现有RoomActor；真实当前图应从CMake target和main初始化顺序重建。ArenaServer直接链接auth/match/room库，Lobby和Storage无运行服务，不能画成六进程已经部署。main默认epoll/raw，asio handshake才接协议认证及TCP/WS；ARENA_TCP_PORT/ARENA_WS_PORT默认8888/8889且监听loopback，文档必须准确。

五篇ADR可围绕稳定ConnectionId而非fd、owner线程析构、Host与transport分层、共享接入lease、Room cutoff确定性等真实设计写；候选取舍要说明没有选择的代价，而不是泛说“提高性能”。新增ADR描述当前观察与建议，不能捏造一个早期会议或历史决定。

Runbook选择当前可触发的五类故障：启动配置错误、连接上限拒绝、协议非法、慢peer输出积压、SIGTERM drain卡住。每条先只读定位owner/队列/状态，再按已确认根因缓解。PG/Redis/证书故障可提供未来runbook模板，但不能拿它们满足当前可照做五份。替代方案单一大README便于搜索却不易跟踪职责与证据，手册主题页+日课+ADR互链更适合接手维护。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
inventory = traceCmakeTargetsAndMainInitialization()
compareWithObservedProcessesPortsAndModes()
drawCurrentViewSeparatelyFromTargetProposal()
for decision in fiveEvidenceBackedTradeoffs:
  writeContextOptionsDecisionConsequencesAndSource()
for incident in fiveCurrentFailureModes:
  writeReadOnlyDiagnosisReversibleActionVerificationRollback()
freshReaderFollowREADMEWithoutAuthorHints(30_minutes)
fixAmbiguitiesThenRepeatBlindTest()
```

本日主调用链（未来组件是待实现设计）：

```plain text
CMake/源码事实 → 当前运行清单 → C4层次视图 → ADR取舍 → 失败runbook → 新读者盲测 → 链接/符号复核
```

失败时序与恢复：图中写Gateway→Auth gRPC，实际main直接调用auth库；读者kill“Auth进程”找不到目标。修正Container边界并把未来六服务图标planned，启动说明列真实模式；不为了让图正确而偷偷新增进程或修改代码。

## E. 对照当前真实源码

- `docs/architecture/README.md`：目标设计proposal，部分条目与新Room代码有时差
- `docs/architecture/workspace.dsl`：原目标C4源，不自动成为当前事实
- `services/gateway/app/main.cpp`：当前启动顺序/模式/端口/owner
- `CMakeLists.txt`：当前实际targets与依赖方向

实际源码节选，来自 services/gateway/app/main.cpp 第 305 行附近；以符号为长期定位入口：

```c++
int main(int argc, char** argv)
{
    const std::string_view backend = argc >= 2 ? argv[1] : "epoll";
    const std::string_view protocol = argc >= 3 ? argv[2] : "raw";
    if (argc > 4 || (backend != "epoll" && backend != "asio") ||
        (protocol != "raw" && protocol != "packet" &&
         protocol != "handshake") ||
        (protocol == "handshake" && backend != "asio") ||
        (argc == 4 && protocol != "handshake"))
    {
        std::cerr << "Usage: ArenaServer [epoll|asio] "
                     "[raw|packet|handshake] [ws-origin]\n";
        return 2;
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'TcpServerTest|RoomServiceTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>运行对图</td>
		<td>进程/端口/owner逐项对照</td>
		<td>100%一致，目标范围清楚标注</td>
	</tr>
	<tr>
		<td>盲启动</td>
		<td>新读者仅看README计时</td>
		<td>30分钟内启动并演示，歧义留记录</td>
	</tr>
	<tr>
		<td>ADR</td>
		<td>审查至少5份</td>
		<td>上下文/候选/决策/后果/源锚点齐全</td>
	</tr>
	<tr>
		<td>runbook</td>
		<td>触发5个当前真实故障</td>
		<td>按文档可诊断/缓解/回归，链接有效</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 61。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	陌生同学仅按 README 30 分钟内启动并完成 demo；C4 中进程/端口/数据 owner 与运行时 100% 对齐；≥5 ADR 含上下文/决策/后果；5 个关键故障 runbook 可照做。
</callout>

- [ ] **验收工具**：Structurizr/PlantUML；docker compose config；ss -lntp；link checker；Vale/markdownlint；fresh-machine test。
- [ ] **高风险问题**：文档漂移；图中循环依赖未暴露；runbook 命令破坏性/缺回滚；端口/环境变量遗漏；只有 happy path；知识只在脑中。
- [ ] **诊断 SOP**：从运行态自动导出进程/端口→逐项对图→新环境照 README 计时→故意触发 runbook 故障→记录歧义→修文档→再让第二次盲测。
- [ ] **故障注入**：删本地缓存/环境变量；改一个端口；模拟 Redis down/Room crash/证书错；要求仅看文档恢复。
- [ ] **必须保存的证据**：保存 30 分钟盲测录像/记录、运行态对照表、link checker、5 个 runbook 演练和 ADR 清单。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. C++库何时不能在当前C4图画成独立Container？
2. 当前目标架构文档哪条Room描述需要对照源码复核？
3. 如何区分ADR真实历史与今天的观察性决策记录？
4. runbook除“重启”之外必须提供哪些证据与步骤？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：不看目标图，从main独立画一个真实当前启动图，标8888/8889、loopback、启动模式和线程owner。扩展练习：选择一个慢客户端故障写runbook，交给另一名开发者盲执行；记录30分钟测试中的所有口头补充并补回文档，不把作者随时解释视为验收通过。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>当前源码/CMake/目标架构源</td>
		<td>已实现且有证据</td>
		<td>main、root CMake、workspace.dsl</td>
	</tr>
	<tr>
		<td>本手册当前事实与教学说明</td>
		<td>部分实现</td>
		<td>阅读本日关联章节，最终以主控整体验证为准</td>
	</tr>
	<tr>
		<td>≥5 ADR / 5个runbook / 30分钟盲测</td>
		<td>无法确认</td>
		<td>需按实际交付与读者演练独立审查</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
