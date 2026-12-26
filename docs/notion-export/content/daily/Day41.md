<table-of-contents />


计划日期：2026-11-13；源码核验日期：2026-10-25（Asia/Shanghai）。[课程目录](README.md) · [手册首页](../README.md) · [Day40](Day40.md) · [Day42](Day42.md)

<callout icon="📘" color="blue_bg">
	**阅读边界**
	原计划日期与勾选只说明学习安排。E、I 节以当前源码为事实；标注“待实现”的接口、伪代码、指标和演练均是后续开发方案。本文不声称运行了该日验收。
</callout>

## A. 当天工程目标

原计划主线：接入 libFuzzer + ASan/UBSan；准备 seed corpus、dictionary、回归样本。

交付判据：至少 1 亿 exec 或规定时长 0 crash；发现样本最小化并固化。先检查前几天的依赖是否真实存在；目录占位或设计图不能充当运行中的服务。实现后要能从输入追到提交、拒绝分支与资源释放。

## B. 前置知识

覆盖引导 fuzz（coverage-guided fuzzing）用执行路径反馈选择变异，不等于生成随机字节再检查“不 crash”。目标应纯、可重复、一次调用不残留全局状态，并且断言分配上界、解析进展及 round-trip 性质。

ASan 检查特定内存错误，UBSan 检查选定未定义行为，二者都不是逻辑正确性证明。崩溃语料、hang 和 OOM 要分开归因；随机切片只能在有 oracle 时说明解码与分片无关，不能只靠运行次数宣称安全。

原计划底层阅读：[LLVM libFuzzer](https://llvm.org/docs/LibFuzzer.html) + [AddressSanitizer](https://clang.llvm.org/docs/AddressSanitizer.html)：corpus、coverage、sanitizer 限制。

原计划成熟源码阅读：[libFuzzer FuzzerLoop.cpp](https://github.com/llvm/llvm-project/blob/main/compiler-rt/lib/fuzzer/FuzzerLoop.cpp)：理解变异循环、崩溃保存与最小化。这些是原计划的外部阅读入口；所列成熟项目原文件本轮未逐行审读，不能当作已经完成源码阅读的证据。本篇 D 节另行标注本轮核对过的官方语义来源。读后画不超过 12 个节点的调用链，标出 owner 与一个失败点，再说明只迁移哪项机制及其测试。

<toggle>
原计划的七张新卡、周期复习与算法训练

以下保留当天学习任务；完成工程教程不自动完成这些练习。
  - [ ] **并发｜原子等待与通知**（C41）— 速览：atomic::wait 在值未变化时阻塞并允许伪唤醒式循环检查，notify_one/all 用于唤醒等待者而无须条件变量；口述：①为什么 wait 仍需重新检查值？②ArenaServer 轻量状态机如何用 atomic wait 降低空转？；深挖：[cppreference atomic wait](https://en.cppreference.com/w/cpp/atomic/atomic/wait.html)
  - [ ] **网络｜TCP半关闭**（L41）— 速览：shutdown 可关闭单向发送或接收，read 返回0表示对端有序关闭发送方向；口述：①close 与 shutdown 的差异是什么？②ArenaServer 如何处理客户端 FIN 后仍待发送的响应？；深挖：[shutdown(2)](https://man7.org/linux/man-pages/man2/shutdown.2.html)
  - [ ] **网络｜HTTP/1.1 持久连接与流水线局限**（N41）— 速览：持久连接复用 TCP 降低握手成本，但同一连接上的响应顺序约束会造成队头阻塞；很多实现不使用 pipelining，而以连接池并发；口述：①HTTP/1.1 keep-alive 与 pipelining 有何区别？②ArenaServer 管理 API 的连接池过小为何会放大慢请求影响？；深挖：[RFC 9112 — HTTP/1.1](https://www.rfc-editor.org/rfc/rfc9112.html)
  - [ ] **体系结构/系统｜分位数、直方图与聚合**（S41）— 速览：P99 不是平均值的倍数，也不能由各实例 P99 求平均得到全局 P99；可聚合直方图需统一桶边界并承担精度与基数成本；口述：①为什么两个服务的 P99 不能直接相加？②ArenaServer 按接口和区域记录延迟时如何控制 label 基数并保留尾部精度？；深挖：[Prometheus Histograms and Summaries](https://prometheus.io/docs/practices/histograms/)
  - [ ] **算法与数据结构｜FFT卷积**（A41）— 速览：卷积在频域转为逐点乘法，把多项式乘法从平方级降为O(n log n)，需处理舍入误差；口述：①为何补零避免循环卷积？②离线统计组队分数和分布何时可用？；深挖：[FFT Paper](https://www.ams.org/journals/mcom/1965-19-090/S0025-5718-1965-0178586-1/)
  - [ ] ⭐ **数据库｜分区表**（D41）— 速览：分区裁剪减少扫描，但分区不是跨节点分片且受唯一键规则约束；口述：①何时不能提升性能？②战斗日志按月分区如何归档？；深挖：[MySQL Partitioning](https://dev.mysql.com/doc/refman/8.4/en/partitioning.html)
  - [ ] **分布式系统进阶｜Request Collapsing**（X41）— 速览：把同键并发请求合并或微批处理可减少下游负载，但增加等待和失败共享；口述：①批窗口怎样选？②玩家资料查询如何合并？；深挖：[AWS Caching Challenges](https://aws.amazon.com/builders-library/caching-challenges-and-strategies/)
  - [ ] **必做复习（16学习日周期，仅卡号）**：第1组（Day 25）：C25 / L25 / N25 / S25 / A25 / D25 / X25；第2组（Day 9）：C09 / L09 / N09 / S09 / A09 / D09 / X09。只看编号盲答定义、边界和项目落点；卡住再回知识卡。
- [ ] **LeetCode（主题：设计数据结构，4题）**：1. [146 LRU Cache](https://leetcode.cn/problems/lru-cache/)（Medium）　2. [284 Peeking Iterator](https://leetcode.cn/problems/peeking-iterator/)（Medium）　3. [355 Design Twitter](https://leetcode.cn/problems/design-twitter/)（Medium）　4. [432 All Oone Data Structure](https://leetcode.cn/problems/all-oone-data-structure/)（Hard）。前2题独立完成，后2题可限时训练；每题写复杂度与一个易错边界。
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
		<td>选择最小入口</td>
		<td>LLVMFuzzerTestOneInput（待建）</td>
		<td>输入 span、每轮新 PacketCodec</td>
		<td>任意字节 → 状态/帧</td>
		<td>不用真实网络/时钟；限制输入和回调工作</td>
	</tr>
	<tr>
		<td>建立性质 oracle</td>
		<td>DecodeProperty</td>
		<td>同字节不同分片、frame owning副本</td>
		<td>流 → 相同帧序列/终态</td>
		<td>callback payload view 当场复制，不留悬垂 span</td>
	</tr>
	<tr>
		<td>加入状态机脚本</td>
		<td>ProtocolFuzzDriver</td>
		<td>feed/stop/throw/reenter 操作码</td>
		<td>操作序列 → 明确结果</td>
		<td>无效/Stopped 为终态；预期重入异常独立验证</td>
	</tr>
	<tr>
		<td>配置 sanitizer 构建</td>
		<td>新 clang-fuzz CMake target</td>
		<td>fuzzer/address/undefined 标志</td>
		<td>目标 → 插桩二进制</td>
		<td>当前 GCC preset 不能直接当 libFuzzer target</td>
	</tr>
	<tr>
		<td>语料与回归闭环</td>
		<td>CorpusManager</td>
		<td>magic/边界长度/深递归 seed</td>
		<td>失败样本 → 最小 corpus</td>
		<td>每个 crash 独立复现并固定回归；不能删除未解释失败</td>
	</tr>
</table>

每完成一行，先用最小输入证明输出和拒绝语义，再接下一层。异常不能转为默认成功；拒绝前后要核对状态未被部分修改。

## D. 核心实现原理

PacketCodec::feed 当前按 magic、prefix、完整 header、body 分阶段追加，先检查长度再补齐数据，保留至多一条未完整帧。fuzz 应打这些状态跃迁：输入在每个长度字节前截断；bodyLength=0/metadata-1/max/max+1/UINT32_MAX；多个完整帧后接非法帧；空 feed；终态后继续 feed。另给 EnvelopeCodec 纯解析入口，验证总字节与递归上限，不将网络状态和 protobuf 递归混成一个难以最小化的大目标。

性质一是同一有效字节串按任意边界分片，输出 owning payload 和 header 序列相同。性质二是 callback false 后不得继续交付同次余下帧。性质三是抛异常使 decoder Invalid 并重抛，后续不再成功。每次 callback 临时 view 只在返回前有效，fuzzer 自己若保存该 view 会制造 harness UAF。

新增目标需明确 Clang 与 C++23 标准库组合、依赖及 -fsanitize=fuzzer,address,undefined；原 GCC ASan preset 仅提供回归环境。先跑小语料 smoke，再扩展2小时/1亿exec，限制单样本时间与 RSS，并保存编译器、命令、corpus hash。替代方案 AFL 类进程级 fuzz 对状态隔离更强，但执行开销与输入边界不同，不能拿不同目标 exec/s 直接比较。

以下为**待实现教学性伪代码**，不是仓库已有函数签名，不能直接粘贴编译：

```plain text
fuzz(bytes):
  bounded = bytes.first(min(size, inputLimit))
  a = decodeAllAtOnceWithOwningFrameCopies(bounded)
  b = decodeWithSeededChunkBoundaries(bounded)
  assert a.frames == b.frames
  assert a.terminalStatus == b.terminalStatus
  assert decoder.pendingBytes <= configuredFrameBound
  exerciseCallbackFalseAndExpectedExceptionSeparately()
```

本日主调用链（未来组件是待实现设计）：

```plain text
libFuzzer 变异字节 → 新建 decoder → 分片 feed → owning 帧副本 oracle → 断言终态/界限 → 保存最小失败样本
```

失败时序与恢复：长度字段恶意取 UINT32_MAX；若 harness 先按它分配 buffer，崩溃发生在测试而非被测入口。只传原始有界 span，交给 decoder 先验证。遇 hang 固定输入与 timeout 单独复现，确认每次循环消费字节、消费帧或退出，不能把“多等一分钟”当修复。

## E. 对照当前真实源码

- `shared/src/protocol/PacketCodec.cpp`：feed 的阶段 target、长度上限、reentry guard 和终态
- `shared/src/protocol/EnvelopeCodec.cpp`：CodedInputStream 总字节和递归上限
- `tests/shared/protocol/PacketCodecTest.cpp`：现有例子回归；不是 libFuzzer harness
- `CMakePresets.json`：已有 ASan/UBSan，无 libFuzzer preset

实际源码节选，来自 shared/src/protocol/PacketCodec.cpp 第 87 行附近；以符号为长期定位入口：

```c++
                        &networkLength,
                        m_input.peek() + PacketHeader::kMagicSize,
                        sizeof(networkLength)
                    );
                    const auto bodyLength = ::ntohl(networkLength);
                    if (bodyLength > m_maxBodySize)
                    {
                        return m_status = FrameDecodeStatus::Invalid;
                    }
                    target = size < PacketHeader::kHeaderSize
                                 ? PacketHeader::kHeaderSize
                                 : PacketHeader::kPrefixSize +
                                       bodyLength;
                }
                if (size == target &&
```

沿调用方读回入口，再沿结果读到完成回调。节选只证明局部机制存在；完整交付范围见 I 节，不能据此推导独立进程、持久化或全链路性能已经实现。

## F. 验收与测试

下列命令在 **WSL Ubuntu、仓库根目录** 执行，要求 /usr/bin/g++-15 和工程依赖可用；引用的 preset 与测试族真实存在。本篇编写时未单独执行它们，实际结果查看[本轮统一验证记录](../evidence/验证记录.md)与[验证章节](../11-测试性能与故障排查.md)。统一结果不自动证明本日长时间门槛已达标。

```bash
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15 -R 'PacketCodecTest|EnvelopeCodecTest|PacketHeaderCodecTest' --output-on-failure
```

这些测试是现有机制回归，不能证明待实现功能完成。不存在的 RPC、数据库、bot、fuzz 或发布脚本须先创建目标和配置，不能直接运行。下方工具清单来自原诊断台，需先安装并准备隔离环境；本次仅阅读要求，没有执行其中的故障注入。

<table header-row="true">
	<tr>
		<td>场景</td>
		<td>如何构造</td>
		<td>必须断言</td>
	</tr>
	<tr>
		<td>分片等价</td>
		<td>合法多帧按每字节/随机分片</td>
		<td>帧内容和顺序相同，pending有界</td>
	</tr>
	<tr>
		<td>终态</td>
		<td>非法magic/length、callback false</td>
		<td>不交付余下数据，不恢复成功</td>
	</tr>
	<tr>
		<td>生命周期</td>
		<td>callback 抛错/重入/保存副本</td>
		<td>明确异常和Invalid，副本不悬垂</td>
	</tr>
	<tr>
		<td>资源</td>
		<td>极大长度、深递归、不前进语料</td>
		<td>单样本<100ms、RSS<256MB，无未解释hang/OOM</td>
	</tr>
</table>

### 原始工程诊断台：量化门槛与 SOP

来源：Obsidian 原始 `learn/游戏服务器/01-工程诊断台-Day20-64.md` 的 Day 41。以下保留原门槛，不代表达标；缺失依赖须先补齐。

<callout icon="📘" color="blue_bg">
	**量化验收指标**
	PacketCodec/状态机连续 fuzz≥2 小时或≥1 亿 exec；0 未解释 crash/hang/OOM；单样本 RSS<256 MB、耗时<100 ms；每个发现均最小化并进入回归 corpus。
</callout>

- [ ] **验收工具**：libFuzzer；ASan/UBSan；-timeout/-rss_limit_mb；llvm-cov；afl-tmin/llvm-reduce；gdb；corpus merge。
- [ ] **高风险问题**：长度整数溢出；越界/UAF；解析无限循环；递归栈溢出；状态爆炸 OOM；异常样本未持久化。
- [ ] **诊断 SOP**：先按 crash/hang/OOM 分类→复现固定 seed→ASan/UBSan 定位→最小化样本→检查循环进度/长度上限→修复→加入 corpus→重新长跑。
- [ ] **故障注入**：dictionary 加边界长度、截断帧、嵌套消息、重复字段、0/UINT32_MAX；专门构造 parser 不前进样本。
- [ ] **必须保存的证据**：保存 fuzz 命令、exec/s、覆盖率、0 crash 终报，或每个 crash 的最小样本/栈/回归测试。
- [ ] **当日口述**：3 分钟说明故障现象、缩小范围、根因、修复和防复发；必须指出一个可观测信号、一个定位工具、一个回归测试。


## G. 当天掌握程度自测

1. feed 为什么不能把整个传入块都先追加到 buffer？
2. 当前回调 payload 的有效期到什么时候？
3. 一亿 exec 0 crash 为什么仍不能证明协议状态机正确？
4. GCC ASan preset 与 libFuzzer target 的区别是什么？

每题应说出状态变化与反例，源码流程题给出真实符号；未来能力应明确说“待实现”，再解释不变量。

## H. 不依赖 AI 的实践任务

最小练习：手写一个以不同分片喂相同流的性质测试，覆盖callback false和异常后终态；不要直接保存 span。扩展练习：新建独立 Clang fuzz target 与 corpus，限定单样本资源并保存 crash 最小化过程。只有创建 target 后才使用 libFuzzer 参数运行；本仓库当前不存在可直接执行的 fuzz 二进制。

附接口草图、所有权图、一个正常例、两个失败例及原始测试结果。本次文档任务没有修改这些运行代码，也没有替你完成练习。

## I. 实现状态

<table header-row="true">
	<tr>
		<td>原计划工作项 / 前置机制</td>
		<td>截至核验日状态</td>
		<td>证据 / 差距</td>
	</tr>
	<tr>
		<td>PacketCodec / EnvelopeCodec 防御解析</td>
		<td>已实现且有证据</td>
		<td>feed、字节/递归上限与现有GTest</td>
	</tr>
	<tr>
		<td>ASan/UBSan preset</td>
		<td>已实现且有证据</td>
		<td>CMakePresets.json 的 gcc15-asan</td>
	</tr>
	<tr>
		<td>libFuzzer harness / dictionary / corpus闭环</td>
		<td>尚未实现</td>
		<td>当前构建未注册这些目标</td>
	</tr>
	<tr>
		<td>2小时或1亿exec与资源门槛</td>
		<td>无法确认</td>
		<td>本次未执行长跑fuzz</td>
	</tr>
</table>

“已实现”只指表中机制；量化目标、外部源码阅读产出、录音、标签和原计划复选框仍需独立证据。测试源码存在不等于此次运行或达到性能门槛。
