<callout icon="📘" color="blue_bg">
	这是从本地已核验教材导入的Notion私人副本，章节与每日教程均可从下方直接打开。
	源码路径仍以本地ArenaServer仓库为定位依据；完整Markdown与原始日志的本地位置见“原始文件与离线备份”。
</callout>

<table-of-contents />


源码核验日期：**2026-10-25（Asia/Shanghai）**；当前基线：**b8f00ac5835d39ed681de31fca5c5d96a879414d**。

这套教材围绕当前真实实现讲原理、字段与不变量、关键函数、线程与寿命、失败路径、验证和独立开发。原计划决定学习目标，源码决定现状；文档完成不等于64天工程已经实现。

原Obsidian阅读位置：`ArenaServer/architecture/developer-guide/`。仓库的`docs/developer-guide/`保留编写与验证副本。原始计划和业务代码均不因本任务改变。

## 先知道当前能做什么

当前是网关进程加Auth/Match/Room库，已有分层Host/Transport、协议、JWT/在线、幂等匹配、20Hz参考Room与内存回放。生产密码适配仍不可用，匹配不会自动分配房间，完整Battle/结算、PG/Redis、gRPC与多进程恢复尚未接通。详情见[14 当前状态与技术债](14-当前实现状态与技术债.md)。

本次gcc15构建成功。593项非性能测试中591通过，两项fd耗尽因Sanitizer内部pipe失败；原配置复跑相同，独立关闭UBSan后同两项通过。**没有把这些结果合并成全绿。** 准确命令和原始证据见[验证记录](evidence/验证记录.md)。

## 阅读顺序与完整目录

<table header-row="true">
	<tr>
		<td>顺序</td>
		<td>章节</td>
		<td>学完应能解释</td>
	</tr>
	<tr>
		<td>1</td>
		<td>[00 项目阅读指南](00-项目阅读指南.md)</td>
		<td>如何按模式、线程、证据读工程</td>
	</tr>
	<tr>
		<td>2</td>
		<td>[01 整体架构与设计决策](01-整体架构与设计决策.md)</td>
		<td>当前分层、旧接口演进、替代方案</td>
	</tr>
	<tr>
		<td>3</td>
		<td>[02 工程目录与构建系统](02-工程目录与构建系统.md)</td>
		<td>target依赖、生成代码、preset与测试发现</td>
	</tr>
	<tr>
		<td>4</td>
		<td>[03 Linux与Reactor底层](03-Linux与Reactor底层.md)</td>
		<td>epoll、eventfd、timerfd与fd回收</td>
	</tr>
	<tr>
		<td>5</td>
		<td>[04 Transport与连接生命周期](04-Transport与连接生命周期.md)</td>
		<td>TCP/Asio/WS的读写、半关闭与取消</td>
	</tr>
	<tr>
		<td>6</td>
		<td>[05 Gateway与连接治理](05-Gateway与连接治理.md)</td>
		<td>Lease、Host、暂停原因、背压与drain</td>
	</tr>
	<tr>
		<td>7</td>
		<td>[06 协议编解码与消息分发](06-协议编解码与消息分发.md)</td>
		<td>Buffer/Codec/Envelope/Dispatcher、恶意输入</td>
	</tr>
	<tr>
		<td>8</td>
		<td>[07 认证与Session管理](07-认证与Session管理.md)</td>
		<td>JWT、三元组栅栏、踢旧、grace与重连</td>
	</tr>
	<tr>
		<td>9</td>
		<td>[08 RPC与服务间通信](08-RPC与服务间通信.md)</td>
		<td>当前异步边界和待实现CQ/deadline/cancel</td>
	</tr>
	<tr>
		<td>10</td>
		<td>[09 游戏业务服务架构](09-游戏业务服务架构.md)</td>
		<td>领域状态、ticket、Room tick与回放</td>
	</tr>
	<tr>
		<td>11</td>
		<td>[10 并发调度与线程安全](10-并发调度与线程安全.md)</td>
		<td>owner、邮箱、工作池、锁与退出</td>
	</tr>
	<tr>
		<td>12</td>
		<td>[11 测试性能与故障排查](11-测试性能与故障排查.md)</td>
		<td>最小复现、Sanitizer、gdb/perf与证据边界</td>
	</tr>
	<tr>
		<td>13</td>
		<td>[12 完整请求生命周期](12-完整请求生命周期.md)</td>
		<td>15个步骤的真实入口、线程、状态与释放</td>
	</tr>
	<tr>
		<td>14</td>
		<td>[13 独立功能开发指南](13-独立功能开发指南.md)</td>
		<td>八种扩展案例的接口、实现顺序、测试与调试</td>
	</tr>
	<tr>
		<td>15</td>
		<td>[14 当前实现状态与技术债](14-当前实现状态与技术债.md)</td>
		<td>哪些已落地、替换、部分或待实现</td>
	</tr>
</table>

然后按[64天逐日目录](daily/README.md)从Day01到Day64推进。每篇固定A–I：目标、前置、拆解、原理、源码、验收、自测、实践、状态。先独立写自己的接口/时序，再对照教程。

最后完成[独立开发练习](exercises/独立开发练习.md)。涉及缺失基础设施的练习均为待实现任务，未伪装成可直接运行的现有target。

## 事实索引与覆盖核验

- [项目事实索引](evidence/事实索引.md)：模块地图、真实计划位置、版本与重构证据。
- [64天计划—源码映射](evidence/计划任务与源码映射.md)：原目标、现有相关路径、实现与验收差距。
- [源码文件索引](evidence/源码文件索引.md)与[哈希清单（本地原始文件）](../../developer-guide/evidence/事实索引.md)：当前文件导航与基线。
- [原始每日计划提取（本地原始文件）](../../developer-guide/evidence/事实索引.md)：64天完整原文、字段、行号与原计划SHA256。
- [本轮验证记录](evidence/验证记录.md)：构建、593测试、两种配置的资源专项、未执行项。
- [静态核验结果（本地原始文件）](../../developer-guide/evidence/事实索引.md)、[片段与图表审查](evidence/审查结果.md)：结构/定位检查与人工复核边界。
- [任务范围与验收](evidence/任务边界与验收.md)：原始范围、约束和完成门槛。

文件与链接检查用于发现缺项，不能单独证明教学正确。实际源码节选与教学伪代码分别标注；代码行号会随后续版本变化，应按符号再定位。不同卷导致Vault中的真实WSL源码采用绝对文件链接，教程内部保持相对链接。

## 12项接手问题的检查入口

<table header-row="true">
	<tr>
		<td>必须能独立回答的问题</td>
		<td>阅读与实践证据</td>
	</tr>
	<tr>
		<td>为什么采用当前架构？</td>
		<td>01、Git两阶段重构diff；画职责/所有权图</td>
	</tr>
	<tr>
		<td>TCP字节经过哪些模块？</td>
		<td>03–06、12；手画真实函数链</td>
	</tr>
	<tr>
		<td>连接由谁持有、何时销毁？</td>
		<td>04–05、10；解释逻辑close与最终fd回收</td>
	</tr>
	<tr>
		<td>Reactor与Asio怎样统一？</td>
		<td>04；用FakeTransport复用同协议</td>
	</tr>
	<tr>
		<td>PacketCodec怎样处理拆粘包与恶意长度？</td>
		<td>06、Day04；独立性质测试</td>
	</tr>
	<tr>
		<td>Gateway怎样限制连接、内存、输出？</td>
		<td>05、10；区分各账本与未受限业务分配</td>
	</tr>
	<tr>
		<td>Session怎样避免重连竞态？</td>
		<td>07、Day17–18；旧lease释放不伤新绑定</td>
	</tr>
	<tr>
		<td>RPC怎样取消、超时和传播错误？</td>
		<td>08、Day31；说明当前缺口与候选call-state</td>
	</tr>
	<tr>
		<td>怎样扩展且保护分层？</td>
		<td>13八案例；自己提交接口与失败矩阵</td>
	</tr>
	<tr>
		<td>死锁、泄漏与偶发崩溃怎样定位？</td>
		<td>11；保留现场、提出可证伪假设</td>
	</tr>
	<tr>
		<td>64天每项工程怎样落地？</td>
		<td>daily全目录与映射；区分现有/待实现教程</td>
	</tr>
	<tr>
		<td>不依赖AI怎样继续？</td>
		<td>exercises；完成最小实现与真实扩展验收</td>
	</tr>
</table>

## 尚未解决的工程与验证问题

教材记录而未修复：真实首次密码登录、绝对登录期限、匹配分房、Battle/Settlement闭环、持久回放工具、数据库/缓存/outbox、RPC与部署恢复。native past-deadline调度与入队异常契约有静态边界需专门复现。

本轮未重跑ASan/TSan、Release、fuzz、长时chaos/soak与性能/分布式故障门槛；Mermaid的静态语法检查与真实UI渲染分别记录，不互相冒充。所有学习题、外部成熟源码阅读、知识卡和个人面试录音都需读者亲自完成。

## Notion附加导航

[事实索引与验证证据](../../developer-guide/evidence/事实索引.md)

[原始文件与离线备份](../../developer-guide/evidence/事实索引.md)

[已有ArenaServer 64天特训中心](../../developer-guide/README.md)

## 子页面目录

<page url="daily/README.md">
64天工程实现教程
</page>

<page url="exercises/README.md">
独立开发练习
</page>

<page url="../../developer-guide/evidence/事实索引.md">
事实索引与验证证据
</page>

<page url="../../developer-guide/evidence/事实索引.md">
原始文件与离线备份
</page>

<page url="00-项目阅读指南.md">
00 项目阅读指南：从能运行到能接手
</page>

<page url="01-整体架构与设计决策.md">
01 整体架构与设计决策
</page>

<page url="02-工程目录与构建系统.md">
02 工程目录与构建系统
</page>

<page url="03-Linux与Reactor底层.md">
03 Linux 与 Reactor 底层
</page>

<page url="04-Transport与连接生命周期.md">
04 Transport 与连接生命周期
</page>

<page url="05-Gateway与连接治理.md">
05 Gateway 与连接治理
</page>

<page url="06-协议编解码与消息分发.md">
06 协议编解码与消息分发
</page>

<page url="07-认证与Session管理.md">
07 认证与 Session 管理
</page>

<page url="08-RPC与服务间通信.md">
08 RPC 与服务间通信：当前边界及待实现教程
</page>

<page url="09-游戏业务服务架构.md">
09 游戏业务架构：领域、匹配、房间与未接通的部分
</page>

<page url="10-并发调度与线程安全.md">
10 并发调度与线程安全
</page>

<page url="11-测试性能与故障排查.md">
11 测试、性能与故障排查
</page>

<page url="12-完整请求生命周期.md">
12 完整请求生命周期：实际可跟踪路径
</page>

<page url="13-独立功能开发指南.md">
13 独立功能开发指南：从接口约束到回归证据
</page>

<page url="14-当前实现状态与技术债.md">
14 当前实现状态与技术债
</page>
