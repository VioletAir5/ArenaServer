<table-of-contents />


计划日期：2026-11-30；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day57](Day57.md) · [Day59](Day59.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：编写 builder/runtime stages、固定依赖、健康检查、非 root、最小运行文件。

交付判据：干净机器 build/run；镜像不含编译器/源码/密钥；启动失败可诊断。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

多阶段构建（multi-stage build）只把最终需要的二进制、动态库、CA/运行资源复制到runtime。构建成功不等于runtime依赖完整；C++动态链接的glibc/libstdc++/OpenSSL/protobuf等需与builder ABI匹配。固定基础镜像digest与依赖版本才能复现。

容器不是虚拟机；PID1信号、非root UID、只读目录和namespace内监听地址都会改变运行行为。EXPOSE或发布端口不能让绑定容器127.0.0.1的socket从宿主访问。健康检查要区分进程活着、监听ready与业务依赖ready。

原计划底层阅读：[Docker multi-stage builds](https://docs.docker.com/build/building/multi-stage/)：stage、cache、COPY 边界和 PID 1。

原计划成熟源码阅读：[Moby Dockerfile](https://github.com/moby/moby/blob/master/Dockerfile)：观察多 stage、缓存 mount 与运行目标。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **文本｜charconv 无区域设置转换**（C58）— 速览：from_chars/to_chars 提供无分配、无 locale 的数值文本转换，并通过指针与错误码报告消费范围；口述：①from_chars 如何区分非法参数和超范围？②ArenaServer 解析数值配置如何避免流式 IO 开销？；深挖：[cppreference from_chars](https://en.cppreference.com/w/cpp/utility/from_chars.html)
  - [ ] ⭐ **资源控制｜rlimit 进程资源上限**（L58）— 速览：资源限制为进程设定软硬上限，软上限可在权限允许范围调整，触限行为因资源类型而异；口述：①RLIMIT_NOFILE 与系统级 fd 上限如何共同作用？②ArenaServer 启动时怎样校验连接容量所需限制？；深挖：[getrlimit(2)](https://man7.org/linux/man-pages/man2/getrlimit.2.html)
  - [ ] **网络｜临时端口与主动连接耗尽**（N58）— 速览：主动连接由本地地址、端口和远端二元组唯一标识；大量短连接会占用临时端口并积累 TIME_WAIT，复用长连接通常比盲目扩大端口范围更有效；口述：①同一源 IP 到同一后端最多并发连接受什么限制？②ArenaServer 压测机出现 cannot assign requested address 时如何定位并改造连接模型？；深挖：[Linux ip-sysctl — ip_local_port_range](https://docs.kernel.org/networking/ip-sysctl.html)
  - [ ] **体系结构/系统｜容量规划与饱和信号**（S58）— 速览：容量规划应从到达率、服务时间、并发、资源饱和点与安全余量推导，并以真实流量形状验证；CPU 平均值不是唯一瓶颈，队列、内存、fd 和下游配额同样关键；口述：①吞吐不再上升但延迟增加说明什么？②ArenaServer 上线前如何由在线人数、消息频率和 fan-out 推导 Gateway 数量？；深挖：[Google SRE Book — Software Engineering in SRE](https://sre.google/sre-book/software-engineering-in-sre/)
  - [ ] **算法与数据结构｜空间哈希网格**（A58）— 速览：把坐标映射到固定单元，仅检查邻格可降低均匀场景近邻查询成本；口述：①格子尺寸怎样影响候选数？②AOI遇到热点聚集如何退化？；深挖：[Spatial Hashing Paper](https://doi.org/10.2312/SCA03/061-070)
  - [ ] **数据库｜Redis对象编码**（D58）— 速览：同一逻辑类型会按元素数量和大小选择紧凑或通用编码，跨阈值后内存与CPU特征突变；口述：①为何小Hash省内存？②如何压测背包对象跨阈值成本？；深挖：[Redis Memory Optimization](https://redis.io/docs/latest/operate/oss_and_stack/management/optimization/memory-optimization/)
  - [ ] **分布式系统进阶｜热点分片**（X58）— 速览：均匀键数不等于均匀负载，需拆热点、随机前缀或隔离重请求；口述：①如何在线识别热点？②超级房间怎样单独扩容？；深挖：[DynamoDB Sharding](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/bp-partition-key-sharding.html)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 42）：C42 / L42 / N42 / S42 / A42 / D42 / X42；第2组（Day 26）：C26 / L26 / N26 / S26 / A26 / D26 / X26；第3组（Day 10）：C10 / L10 / N10 / S10 / A10 / D10 / X10。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：双指针与滑动窗口，4题）**：1. [3 Longest Substring Without Repeating Characters](https://leetcode.cn/problems/longest-substring-without-repeating-characters/)（Medium）　2. [11 Container With Most Water](https://leetcode.cn/problems/container-with-most-water/)（Medium）　3. [15 3Sum](https://leetcode.cn/problems/3sum/)（Medium）　4. [42 Trapping Rain Water](https://leetcode.cn/problems/trapping-rain-water/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>盘点真实运行依赖</td>
		<td>RuntimeManifest</td>
		<td>binary、ldd库、配置/CA</td>
		<td>构建产物 → 最小文件清单</td>
		<td>先验证现有ArenaServer路径与启动模式，排除测试host</td>
	</tr>
	<tr>
		<td>设计builder</td>
		<td>Dockerfile builder（待建）</td>
		<td>固定工具链/缓存/依赖</td>
		<td>源码 → Release产物</td>
		<td>当前无Release preset；先补可复现release流程</td>
	</tr>
	<tr>
		<td>设计runtime</td>
		<td>Dockerfile runtime（待建）</td>
		<td>非rootUID、只读程序目录</td>
		<td>产物 → 最小镜像</td>
		<td>不复制整个repo/build/cache；无密钥/编译器</td>
	</tr>
	<tr>
		<td>解决监听与信号</td>
		<td>ContainerRuntimeContract</td>
		<td>bind地址、端口、entrypoint</td>
		<td>容器 → 可连接与SIGTERM</td>
		<td>main当前127.0.0.1，bridge暴露需未来可配置地址</td>
	</tr>
	<tr>
		<td>无缓存和安全验证</td>
		<td>ImageAcceptance</td>
		<td>SBOM、扫描、大小、health</td>
		<td>新机器 → build/run证据</td>
		<td>镜像<200MB是目标；不能省库或忽略critical来凑</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

从服务入口倒推镜像内容。当前ArenaServer默认epoll/raw，认证与Room相关路径需asio handshake并配置JWT key；真实密码adapter仍Unavailable。镜像health若只TCP连raw端口，不能证明login成功。随机UID运行还要确认任何日志、临时目录和状态文件权限，不能在失败时退回root。

最容易忽略的是main把监听地址固定127.0.0.1，Docker bridge的端口转发目标是容器网卡地址；单加-p或EXPOSE不能解决。正式容器化先让代码支持受控bind地址或采用明确同namespace代理/网络模式并解释边界。本次任务禁止改业务代码，所以此处是待实现前置，不提供一个声称已工作的Dockerfile。

多阶段只复制选定产物的机制见[Docker Multi-stage builds](https://docs.docker.com/build/building/multi-stage/)（本轮核对）。runtime只COPY明确产物和必须库，构建secret用临时安全机制不写层；即使最后删文件，先前层仍可能含它。构建凭证不应经ARG/ENV写入镜像，参见[Docker Build secrets](https://docs.docker.com/build/building/secrets/)（本轮核对）。exec形式ENTRYPOINT让应用接收SIGTERM，验证现有drain在期限内完成，不能先杀PID1；具体shell/exec差异见[Dockerfile ENTRYPOINT](https://docs.docker.com/reference/dockerfile/#entrypoint)（本轮核对）。替代方案基于发行版runtime库最容易维护但体积稍大；极简scratch需处理动态链接/CA/时区，不能只追求大小。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
builder:
  pinBaseDigestAndCompilerDependencies()
  configureIsolatedReleaseBuild()
  buildAndTest()
  collectBinaryAndRuntimeDependencies()
runtime:
  copyOnlyApprovedFiles()
  setNonRootUser()
  configureWritableTmpAndReadOnlyRootfs()
  execArenaServerWithExplicitMode()
accept:
  noCacheBuild(); inspectLayers(); verifyBindAndHealth()
  sendSIGTERM(); verifyDrain(); scanSBOMAndSecrets()
```

本日主调用链（未来组件是待实现设计）：

```plain text
固定builder → Release build/test → 运行依赖清单 → 最小runtime COPY → 非root/只读 → 地址可达/health → SIGTERM → 扫描/无缓存复跑
```

失败时序与恢复：镜像成功启动且health在容器内通过，宿主连不上：检查main的127.0.0.1绑定与namespace，而不是关闭防火墙或改root。另一个失败是漏libssl导致动态加载器退出，应保存stderr与依赖清单，不能用sleep掩盖。

## E. 对照当前真实源码

- `services/gateway/app/main.cpp`：启动模式、loopback地址、信号处理、JWT环境
- `services/gateway/app/CMakeLists.txt`：唯一ArenaServer可执行目标
- `services/auth/README.md`：密码adapter占位与JWT模式限制
- `CMakePresets.json`：当前无Release命名preset/镜像构建

实际源码节选，来自 services/gateway/app/main.cpp 第 468 行附近；以符号为长期定位入口：

```c++
                admission
            );
        std::unique_ptr<OnlineRegistryMaintenance> upkeep;
        if (online)
            upkeep = std::make_unique<OnlineRegistryMaintenance>(
                online,
                connectionScheduler(loop)
            );
        if (matcher)
            matcher->start(connectionScheduler(loop));
        if (rooms)
            rooms->start(connectionScheduler(loop));
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'TcpServerTest|MessageDrainTransport' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>可复现构建</td>
		<td>新环境无缓存</td>
		<td>固定依赖且build/run100%可重复</td>
	</tr>
	<tr>
		<td>权限/内容</td>
		<td>非root随机UID+只读rootfs</td>
		<td>无编译器/源码/密钥，必须目录明确</td>
	</tr>
	<tr>
		<td>网络/health</td>
		<td>宿主与容器内分别连接</td>
		<td>区分loopback与发布端口，业务ready如实</td>
	</tr>
	<tr>
		<td>信号/安全</td>
		<td>SIGTERM、缺库/CA、扫描</td>
		<td>可诊断失败，critical=0，大小目标<200MB</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 58。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	干净机器无缓存 build/run 100%；runtime 镜像不含编译器/源码/密钥；非 root UID；镜像目标<200 MB；CVE critical=0；healthcheck 失败能定位。
</callout>

- [ ] **验收工具**：docker build --no-cache；dive；Trivy；hadolint；docker history/inspect；syft；cosign 可选。
- [ ] **高风险问题**：动态库缺失；时区/证书缺失；PID1 不转信号；只读目录权限；秘密进入 layer；构建缓存掩盖依赖；架构不匹配。
- [ ] **诊断 SOP**：no-cache 构建→inspect 用户/entrypoint→ldd 查依赖→非 root+只读 FS 运行→SIGTERM 验证→dive/history 查 layer→Trivy 扫描→修复并复验。
- [ ] **故障注入**：删除 CA/时区、只读 rootfs、随机 UID、SIGTERM、注入错误配置、搜索历史 layer 中假 secret。
- [ ] **必须保存的证据**：保存构建日志、镜像 SBOM/大小、dive 截图、Trivy/hadolint、非 root/信号/健康检查结果。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. EXPOSE为什么不能修复容器内loopback监听？
2. 当前哪个启动模式才接认证/Room handler？
3. 最后一层删除secret能否保证前层没有？
4. PID1、exec入口与现有SIGTERM drain有何关系？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：从现有CMake/入口写RuntimeManifest，列出实际二进制、库、模式和loopback限制。扩展练习：先设计可配置bind接口与Release产物契约，再写多阶段Dockerfile；在实现前不能宣称docker build/run可用，之后验收非root/只读/SIGTERM/无缓存和完整SBOM。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>Linux服务可执行与SIGTERM路径</td>
		<td>已实现且有证据</td>
		<td>ArenaServer main / app target</td>
	</tr>
	<tr>
		<td>Dockerfile/runtime镜像/容器health</td>
		<td>尚未实现</td>
		<td>当前未提供本日镜像目标</td>
	</tr>
	<tr>
		<td>可配置外部bind / Release preset</td>
		<td>尚未实现</td>
		<td>main当前loopback；只有Debug/sanitizer presets</td>
	</tr>
	<tr>
		<td>镜像大小/CVE/新机器门槛</td>
		<td>无法确认</td>
		<td>本次未使用Docker或扫描工具</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
