<table-of-contents />


计划日期：2026-12-02；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day59](Day59.md) · [Day61](Day61.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：统一 format→build→test→fuzz smoke→package 命令；Release 可复现。

交付判据：新 checkout 一条命令全绿；Debug/Release/ASan/TSan preset 独立。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

Preset固定生成器、编译器、选项和binaryDir，configure/build/test preset是相互关联的不同阶段。不同sanitizer必须隔离目录，ASan与TSan不应混成一个编译目标。测试过滤器是覆盖范围的一部分，不能把过滤后的绿等同全套绿。

可复现构建需记录依赖、时间戳、路径、locale和linker行为；两个hash不同先查差异来源，不能直接断言代码不同或构建不安全。CI每步有timeout、失败产物和明确exit code，新checkout验证能发现增量缓存掩盖的问题。

原计划底层阅读：[CMake Presets](https://cmake.org/cmake/help/latest/manual/cmake-presets.7.html) + [CTest](https://cmake.org/cmake/help/latest/manual/ctest.1.html)：preset、test label、install/package。

原计划成熟源码阅读：[prometheus-cpp CMakeLists.txt](https://github.com/jupp0r/prometheus-cpp/blob/master/CMakeLists.txt)：比较成熟项目 build/test/install 与 workflow 同源。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **设计｜CRTP 静态多态**（C60）— 速览：CRTP 在编译期复用接口和实现，避免虚调用但增加耦合、模板实例化与二进制体积；口述：①CRTP 如何访问派生类实现？②ArenaServer 高频策略接口何时值得以静态多态替代虚函数？；深挖：[cppreference CRTP](https://en.cppreference.com/w/cpp/language/crtp.html)
  - [ ] **安全｜seccomp过滤系统调用**（L60）— 速览：seccomp filter 通过BPF规则限制系统调用及参数，策略应在初始化完成后最小化开放面；口述：①seccomp 能否按路径过滤 open？②ArenaServer worker 如何制定最小系统调用白名单？；深挖：[seccomp(2)](https://man7.org/linux/man-pages/man2/seccomp.2.html)
  - [ ] **网络｜eBPF/XDP 数据平面**（N60）— 速览：XDP 在驱动早期运行受验证的 eBPF 程序，可低成本丢弃、重定向或统计数据包；它适合入口防护和快速路径，但复杂业务仍应留在用户态服务；口述：①XDP 与 tc/BPF 的挂载位置有什么差异？②ArenaServer 遭 UDP flood 时怎样用 XDP 限制攻击而不把玩家身份逻辑塞进内核？；深挖：[Linux XDP Documentation](https://docs.kernel.org/networking/af_xdp.html)
  - [ ] ⭐ **体系结构/系统｜容器镜像分层与可复现构建**（S60）— 速览：镜像层按内容寻址复用，多阶段构建可减少运行镜像中的编译工具；固定依赖摘要、非 root 用户和最小基底有助于可复现与降低攻击面；口述：①为什么仅写 `latest` 不能保证发布可重复？②ArenaServer C++ 镜像如何分离构建/运行阶段并保留必要符号与 CA 证书？；深挖：[Docker Documentation — Multi-stage builds](https://docs.docker.com/build/building/multi-stage/)
  - [ ] **算法与数据结构｜R树**（A60）— 速览：R树以最小包围矩形组织空间对象，重叠会增加多路径搜索；口述：①分裂策略影响什么？②障碍物范围查询如何使用R树？；深挖：[R-tree Paper](https://dl.acm.org/doi/10.1145/971697.602266)
  - [ ] **数据库｜Redis Cluster槽位**（D60）— 速览：16384槽映射到节点，multi-key命令通常要求同槽，可用hash tag共置相关键；口述：①MOVED与ASK区别？②同房间键怎样共槽？；深挖：[Redis Cluster Spec](https://redis.io/docs/latest/operate/oss_and_stack/reference/cluster-spec/)
  - [ ] **分布式系统进阶｜指标标签基数**（X60）— 速览：高基数标签使时序数量乘法增长并放大内存与查询成本，玩家ID不应直接作指标标签；口述：①如何估算series数？②ArenaServer如何关联单玩家故障而不污染指标？；深挖：[Prometheus Naming](https://prometheus.io/docs/practices/naming/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 44）：C44 / L44 / N44 / S44 / A44 / D44 / X44；第2组（Day 28）：C28 / L28 / N28 / S28 / A28 / D28 / X28；第3组（Day 12）：C12 / L12 / N12 / S12 / A12 / D12 / X12。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：二叉树与 BST，4题）**：1. [102 Level Order Traversal](https://leetcode.cn/problems/binary-tree-level-order-traversal/)（Medium）　2. [105 Build Tree from Traversals](https://leetcode.cn/problems/construct-binary-tree-from-preorder-and-inorder-traversal/)（Medium）　3. [124 Binary Tree Maximum Path Sum](https://leetcode.cn/problems/binary-tree-maximum-path-sum/)（Hard）　4. [199 Right Side View](https://leetcode.cn/problems/binary-tree-right-side-view/)（Medium）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>盘点现有preset</td>
		<td>BuildMatrix</td>
		<td>gcc15/asan/tsan与目录</td>
		<td>配置 → 独立构建</td>
		<td>当前gcc15是Debug/UBSan，TSan过滤网络；Release缺失</td>
	</tr>
	<tr>
		<td>定义一键入口</td>
		<td>LocalCiRunner（待建）</td>
		<td>阶段DAG、timeout、日志路径</td>
		<td>新checkout → stage结果</td>
		<td>format check不能自动改代码；失败立即保存产物</td>
	</tr>
	<tr>
		<td>补Release/package</td>
		<td>ReleaseBuildContract</td>
		<td>优化flags、install manifest</td>
		<td>源码 → 发布包</td>
		<td>当前无install/package；不能直接宣称cpack可用</td>
	</tr>
	<tr>
		<td>fuzz smoke门</td>
		<td>FuzzSmokeStage</td>
		<td>target/corpus/60秒预算</td>
		<td>已建harness → 终报</td>
		<td>Day41目标缺失时CI应阻断或显式未启用，不能绿色跳过</td>
	</tr>
	<tr>
		<td>验证独立与复现</td>
		<td>ReproducibilityCheck</td>
		<td>四目录、hash、依赖锁</td>
		<td>两次clean → 差异报告</td>
		<td>不删用户build；新临时目录做clean实验</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

现有gcc15、gcc15-asan、gcc15-tsan已分配build/build-asan/build-tsan，且TSan关闭UBSan并有test filter。该filter主要网络owner/transport测试，RoomActor和大部分业务测试不在默认TSan范围内；后续全测试目标必须扩充/说明不支持项，不能以现有过滤preset代表Day42全域验证。

[CMake Presets官方手册](https://cmake.org/cmake/help/latest/manual/cmake-presets.7.html)区分configure/build/test/package/workflow阶段（本轮核对）；本项目文件schema version=4，不能直接复制最新手册高版本字段而不检查本地CMake兼容性。新本地CI应该以同一个脚本供本机和远程workflow调用，阶段输出结构化结果：format-check→configure→build→test→fuzz-smoke→package。每步标not-run/skipped/failed/passed；缺fuzz目标和Release preset时报告未完成，不让空测试集返回成功掩盖缺失。给测试和整个阶段双层timeout，端口类测试按现有RUN_SERIAL策略安排，不能盲目并行。

连续构建hash不一致时检查__DATE__/__TIME__、绝对debug路径、archive顺序、build-id、依赖下载与环境；用差异证据解释而非删除所有调试信息。新checkout也要记录依赖获取的网络约束。替代方案手工逐条命令容易开始但易漂移；一键脚本应在流程稳定后建立，不是把十条未验证命令塞进shell然后称CI完成。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
matrix = [debug, release, asanUbsan, tsan]
for config in matrix:
  requireIsolatedBinaryDirectory(config)
  configureWithPinnedDependencies()
  buildWithTimeoutAndSavedLog()
  runDeclaredScopeWithNoEmptySuccess()
requireFuzzTargetAndRunSmokeAtLeast60Seconds()
packageOnlyVerifiedReleaseManifest()
rebuildCleanAndCompareBinaryHashesOrExplainDiff()
```

本日主调用链（未来组件是待实现设计）：

```plain text
新checkout → format-check → 四preset独立configure/build → 各范围CTest → fuzz60秒 → Release package → hash比较 → 产物归档
```

失败时序与恢复：某次ASan残留flags混入Release目录导致产物“部署后需要libasan”。独立binaryDir与manifest检查发现依赖异常，clean复跑验证；不能通过在runtime临时装全部sanitizer库把错误Release产物掩盖。

## E. 对照当前真实源码

- `CMakePresets.json`：真实三组preset、binaryDir、TSan filter
- `CMakeLists.txt`：C++23、UBSan默认与当前target树；无install/package主流程
- `tests/gateway/net/CMakeLists.txt`：网络测试timeout/RUN_SERIAL/label策略
- `tests/room/CMakeLists.txt`：Room测试与transport集成目标

实际源码节选，来自 CMakePresets.json 第 27 行附近；以符号为长期定位入口：

```json
            "name": "gcc15",
            "displayName": "GCC 15 Debug",
            "inherits": "gcc15-base",
            "binaryDir": "${sourceDir}/build"
        },
        {
            "name": "gcc15-asan",
            "displayName": "GCC 15 ASan / UBSan",
            "inherits": "gcc15-base",
            "binaryDir": "${sourceDir}/build-asan",
            "cacheVariables": {
                "CMAKE_CXX_FLAGS": "-fsanitize=address,undefined -fno-omit-frame-pointer",
                "CMAKE_EXE_LINKER_FLAGS": "-fsanitize=address,undefined"
            }
        },
        {
            "name": "gcc15-tsan",
            "displayName": "GCC 15 TSan",
            "inherits": "gcc15-base",
            "binaryDir": "${sourceDir}/build-tsan",
            "cacheVariables": {
                "CMAKE_CXX_FLAGS": "-fsanitize=thread -fno-omit-frame-pointer -g",
                "CMAKE_EXE_LINKER_FLAGS": "-fsanitize=thread -no-pie",
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'PacketCodecTest|RoomActorTest|MessageDrainTransport' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>clean可复现</td>
		<td>新checkout及两个临时build目录</td>
		<td>不依赖已有cache，一键全阶段记录</td>
	</tr>
	<tr>
		<td>隔离</td>
		<td>四preset轮流build</td>
		<td>flags/产物目录不污染，TSan不与ASan混用</td>
	</tr>
	<tr>
		<td>失败收敛</td>
		<td>卡住测试/端口冲突/race</td>
		<td>timeout生效，日志与失败artifact保存</td>
	</tr>
	<tr>
		<td>发布</td>
		<td>连续Release构建+fuzz60秒</td>
		<td>hash一致或差异有据，CI≤15分钟</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 60。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	新 checkout 一条命令成功；Debug/Release/ASan/TSan 四 preset 全独立；单测全绿；fuzz smoke≥60 秒；Release 连续构建二进制 hash 一致或差异有说明；CI≤15 分钟。
</callout>

- [ ] **验收工具**：CMakePresets；CTest；clang-format/tidy；ASan/UBSan/TSan；libFuzzer；diffoscope；ccache stats；SBOM。
- [ ] **高风险问题**：preset 互相污染；只在增量构建通过；Sanitizer 组合错误；测试死循环拖死 CI；环境未固定；并行测试端口冲突；非确定构建。
- [ ] **诊断 SOP**：干净目录构建→逐 preset→给每步 timeout→失败保存 log/artifact→diffoscope 查不可复现→随机并行测试→固定依赖/时间戳→再次 clean build。
- [ ] **故障注入**：删 build 缓存、随机测试顺序、卡住一个测试、制造 data race、两个测试抢端口、变更时区。
- [ ] **必须保存的证据**：保存一键命令日志、四 preset 结果、timeout 证明、fuzz smoke、diffoscope/哈希、CI 时长。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. 现有TSan preset实际过滤了哪些测试？
2. configurePreset与testPreset的名字相同是否表示同一操作？
3. 没有注册fuzz目标时CI应该如何表示？
4. hash不同应先查哪些非语义构建输入？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：列出现有三preset的编译器、flags、目录与测试过滤差异。扩展练习：写只检查不改代码的本地CI stage模型，含缺Release/fuzz目标失败、阶段timeout和artifact保存；在独立分支补齐目标后才做新checkout一键≤15分钟验收。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>Debug/ASan/TSan独立preset</td>
		<td>已实现且有证据</td>
		<td>CMakePresets.json；TSan当前范围有限</td>
	</tr>
	<tr>
		<td>Release preset / 一键CI / package</td>
		<td>尚未实现</td>
		<td>当前未注册Release和发布安装流程</td>
	</tr>
	<tr>
		<td>libFuzzer60秒smoke</td>
		<td>尚未实现</td>
		<td>Day41harness仍待创建</td>
	</tr>
	<tr>
		<td>四preset/二次hash/15分钟报告</td>
		<td>无法确认</td>
		<td>本次统一gcc15结果不能代替该发布门</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
