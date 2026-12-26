<table-of-contents />


[手册首页](../README.md) · [计划—源码映射](../evidence/计划任务与源码映射.md) · [本轮验证](../evidence/验证记录.md)

原始计划含64个学习日；Day15后到Day16有日历间隔，按原计划日期保留，未把空白日自动补成课程。每页A–I独立设计和验收；未实现能力标作待实现方案。原计划附属外部阅读、面试卡和算法训练不被本教材自动判定完成。

<table header-row="true">
	<tr>
		<td>日期</td>
		<td>教程</td>
		<td>工程状态概括</td>
	</tr>
	<tr>
		<td>2026-09-27</td>
		<td>[Day01 冻结 ArenaServer 架构与仓库骨架](Day01.md)</td>
		<td>部分实现</td>
	</tr>
	<tr>
		<td>2026-09-28</td>
		<td>[Day02 epoll LT Echo 与连接上限](Day02.md)</td>
		<td>已实现；LT阶段已被ET替换</td>
	</tr>
	<tr>
		<td>2026-09-29</td>
		<td>[Day03 ET、partial I/O 与背压](Day03.md)</td>
		<td>已实现且有证据</td>
	</tr>
	<tr>
		<td>2026-09-30</td>
		<td>[Day04 Buffer 与长度帧 PacketCodec](Day04.md)</td>
		<td>已实现且有证据</td>
	</tr>
	<tr>
		<td>2026-10-01</td>
		<td>[Day05 跨线程唤醒与任务队列](Day05.md)</td>
		<td>已实现；量化门槛待验收</td>
	</tr>
	<tr>
		<td>2026-10-02</td>
		<td>[Day06 定时器与心跳](Day06.md)</td>
		<td>已实现；漂移门槛待验收</td>
	</tr>
	<tr>
		<td>2026-10-03</td>
		<td>[Day07 连接生命周期与优雅关闭](Day07.md)</td>
		<td>已实现且有证据</td>
	</tr>
	<tr>
		<td>2026-10-04</td>
		<td>[Day08 one-loop-per-thread 网络核 v0.1](Day08.md)</td>
		<td>部分实现；长时当前基线待测</td>
	</tr>
	<tr>
		<td>2026-10-05</td>
		<td>[Day09 用 ADR 决定自研 Reactor 与 Asio 的边界](Day09.md)</td>
		<td>已实现；ADR交付单独核对</td>
	</tr>
	<tr>
		<td>2026-10-06</td>
		<td>[Day10 Session 串行发送队列与取消](Day10.md)</td>
		<td>已实现且有证据</td>
	</tr>
	<tr>
		<td>2026-10-07</td>
		<td>[Day11 Protobuf 协议演进与兼容测试](Day11.md)</td>
		<td>已实现且有证据</td>
	</tr>
	<tr>
		<td>2026-10-08</td>
		<td>[Day12 WebSocket 入口与统一协议层](Day12.md)</td>
		<td>已实现；生产模式限制见日页</td>
	</tr>
	<tr>
		<td>2026-10-09</td>
		<td>[Day13 Gateway 鉴权前防线](Day13.md)</td>
		<td>部分实现；绝对登录期限缺失</td>
	</tr>
	<tr>
		<td>2026-10-10</td>
		<td>[Day14 路由表、错误模型与 correlation id](Day14.md)</td>
		<td>已实现本地分发；集中观测不完整</td>
	</tr>
	<tr>
		<td>2026-10-11</td>
		<td>[Day15 Gateway 里程碑 v0.2](Day15.md)</td>
		<td>部分实现；有历史报告，当前未重跑</td>
	</tr>
	<tr>
		<td>2026-10-19</td>
		<td>[Day16 领域模型与状态机](Day16.md)</td>
		<td>已实现且有证据（纯模型）</td>
	</tr>
	<tr>
		<td>2026-10-20</td>
		<td>[Day17 Auth 登录、踢旧与 session epoch](Day17.md)</td>
		<td>部分实现；JWT/epoch已有，生产密码未接</td>
	</tr>
	<tr>
		<td>2026-10-21</td>
		<td>[Day18 Lobby 在线 registry 与断线重连](Day18.md)</td>
		<td>已实现进程内presence/恢复</td>
	</tr>
	<tr>
		<td>2026-10-22</td>
		<td>[Day19 Matchmaker 公平匹配](Day19.md)</td>
		<td>已实现进程内配对；不自动开房</td>
	</tr>
	<tr>
		<td>2026-10-23</td>
		<td>[Day20 Room 单线程 Actor 与 fixed tick](Day20.md)</td>
		<td>已实现参考Room；量化门槛待测</td>
	</tr>
	<tr>
		<td>2026-10-24</td>
		<td>[Day21 Snapshot、输入日志与确定性重放](Day21.md)</td>
		<td>部分实现；内存replay有，CLI/持久工具缺</td>
	</tr>
	<tr>
		<td>2026-10-25</td>
		<td>[Day22 内存态垂直闭环 v0.3](Day22.md)</td>
		<td>部分实现；自动分房/对局/结算未闭环</td>
	</tr>
	<tr>
		<td>2026-10-26</td>
		<td>[Day23 PostgreSQL 数据模型与迁移](Day23.md)</td>
		<td>尚未实现</td>
	</tr>
	<tr>
		<td>2026-10-27</td>
		<td>[Day24 事务隔离、锁与重试](Day24.md)</td>
		<td>尚未实现；现有结算仅状态模型</td>
	</tr>
	<tr>
		<td>2026-10-28</td>
		<td>[Day25 libpqxx Repository 与连接池](Day25.md)</td>
		<td>尚未实现</td>
	</tr>
	<tr>
		<td>2026-10-29</td>
		<td>[Day26 Redis session、排行榜与 TTL](Day26.md)</td>
		<td>尚未实现Redis；进程内会话不等价</td>
	</tr>
	<tr>
		<td>2026-10-30</td>
		<td>[Day27 Cache-aside、singleflight 与雪崩保护](Day27.md)</td>
		<td>尚未实现</td>
	</tr>
	<tr>
		<td>2026-10-31</td>
		<td>[Day28 Transactional outbox 与幂等消费者](Day28.md)</td>
		<td>尚未实现</td>
	</tr>
	<tr>
		<td>2026-11-01</td>
		<td>[Day29 持久化闭环 v0.4](Day29.md)</td>
		<td>尚未实现</td>
	</tr>
	<tr>
		<td>2026-11-02</td>
		<td>[Day30 模块边界与进程拆分 ADR](Day30.md)</td>
		<td>部分实现；库边界有，多进程拆分未做</td>
	</tr>
	<tr>
		<td>2026-11-03</td>
		<td>[Day31 内部 RPC：deadline、budget 与取消](Day31.md)</td>
		<td>部分实现；本地deadline有，RPC未做</td>
	</tr>
	<tr>
		<td>2026-11-04</td>
		<td>[Day32 配置、服务发现与健康状态](Day32.md)</td>
		<td>部分实现；配置校验有，发现/ready未做</td>
	</tr>
	<tr>
		<td>2026-11-05</td>
		<td>[Day33 拆出 Gateway/Auth/Lobby](Day33.md)</td>
		<td>尚未实现多进程</td>
	</tr>
	<tr>
		<td>2026-11-06</td>
		<td>[Day34 Room 分片、route epoch 与迁移状态机](Day34.md)</td>
		<td>尚未实现路由迁移；成员代次不等价</td>
	</tr>
	<tr>
		<td>2026-11-07</td>
		<td>[Day35 Actor mailbox 上限与公平调度](Day35.md)</td>
		<td>部分实现；邮箱上限有，公平SLO未证</td>
	</tr>
	<tr>
		<td>2026-11-08</td>
		<td>[Day36 分布式版本 v0.5 与 supervisor](Day36.md)</td>
		<td>尚未实现</td>
	</tr>
	<tr>
		<td>2026-11-09</td>
		<td>[Day37 统一错误模型与结构化日志](Day37.md)</td>
		<td>部分实现；Typed Error/spdlog，非统一JSON</td>
	</tr>
	<tr>
		<td>2026-11-10</td>
		<td>[Day38 Prometheus 指标与 SLO](Day38.md)</td>
		<td>部分实现；内存统计有，Prometheus/SLO未做</td>
	</tr>
	<tr>
		<td>2026-11-11</td>
		<td>[Day39 OpenTelemetry 跨进程追踪](Day39.md)</td>
		<td>尚未实现跨进程trace</td>
	</tr>
	<tr>
		<td>2026-11-12</td>
		<td>[Day40 确定性单元与集成测试体系](Day40.md)</td>
		<td>部分实现；fake/单元有，容器体系未齐</td>
	</tr>
	<tr>
		<td>2026-11-13</td>
		<td>[Day41 PacketCodec 与协议状态机 fuzz](Day41.md)</td>
		<td>部分实现；codec测试/preset有，fuzz目标缺</td>
	</tr>
	<tr>
		<td>2026-11-14</td>
		<td>[Day42 TSan、崩溃恢复与优雅 drain](Day42.md)</td>
		<td>部分实现；网络drain/preset有，持久恢复缺</td>
	</tr>
	<tr>
		<td>2026-11-15</td>
		<td>[Day43 故障演练日 v0.6](Day43.md)</td>
		<td>尚未实现分布式故障演练</td>
	</tr>
	<tr>
		<td>2026-11-16</td>
		<td>[Day44 负载模型与容量假设](Day44.md)</td>
		<td>部分实现；局部负载，不是完整容量模型</td>
	</tr>
	<tr>
		<td>2026-11-17</td>
		<td>[Day45 固定到达率机器人与场景脚本](Day45.md)</td>
		<td>部分实现；Echo/协议脚本，完整bot缺</td>
	</tr>
	<tr>
		<td>2026-11-18</td>
		<td>[Day46 建立不可作弊的性能基线](Day46.md)</td>
		<td>部分实现；历史报告非当前完整基线</td>
	</tr>
	<tr>
		<td>2026-11-19</td>
		<td>[Day47 on-CPU/off-CPU profile 与火焰图](Day47.md)</td>
		<td>部分实现；历史工具入口，当前未profile</td>
	</tr>
	<tr>
		<td>2026-11-20</td>
		<td>[Day48 分配与序列化优化对照](Day48.md)</td>
		<td>部分实现；已有拷贝策略，优化对照未做</td>
	</tr>
	<tr>
		<td>2026-11-21</td>
		<td>[Day49 热点锁、分片与批处理](Day49.md)</td>
		<td>尚未完成证据驱动锁优化</td>
	</tr>
	<tr>
		<td>2026-11-22</td>
		<td>[Day50 性能报告与容量边界 v0.7](Day50.md)</td>
		<td>尚未实现完整容量报告</td>
	</tr>
	<tr>
		<td>2026-11-23</td>
		<td>[Day51 状态同步、帧同步与重连基线](Day51.md)</td>
		<td>部分实现；full snapshot/recovery，delta缺</td>
	</tr>
	<tr>
		<td>2026-11-24</td>
		<td>[Day52 AOI 空间索引](Day52.md)</td>
		<td>尚未实现AOI</td>
	</tr>
	<tr>
		<td>2026-11-25</td>
		<td>[Day53 聊天、限流与审计](Day53.md)</td>
		<td>尚未实现聊天；仅邻接限流</td>
	</tr>
	<tr>
		<td>2026-11-26</td>
		<td>[Day54 活动配置与 GM 安全边界](Day54.md)</td>
		<td>尚未实现</td>
	</tr>
	<tr>
		<td>2026-11-27</td>
		<td>[Day55 排行榜、赛季结算与分页](Day55.md)</td>
		<td>尚未实现</td>
	</tr>
	<tr>
		<td>2026-11-28</td>
		<td>[Day56 服务端权威校验与反作弊信号](Day56.md)</td>
		<td>部分实现输入校验；非完整反作弊</td>
	</tr>
	<tr>
		<td>2026-11-29</td>
		<td>[Day57 游戏后端 v0.9 全链路验收](Day57.md)</td>
		<td>尚未完成完整业务soak</td>
	</tr>
	<tr>
		<td>2026-11-30</td>
		<td>[Day58 非 root 多阶段 Docker 镜像](Day58.md)</td>
		<td>尚未实现Docker交付</td>
	</tr>
	<tr>
		<td>2026-12-01</td>
		<td>[Day59 Nginx/TLS 入口与边界限流](Day59.md)</td>
		<td>尚未实现TLS/Nginx部署</td>
	</tr>
	<tr>
		<td>2026-12-02</td>
		<td>[Day60 本地 CI、Sanitizer 与发布构建](Day60.md)</td>
		<td>部分实现本地preset；Release/CI/fuzz包未齐</td>
	</tr>
	<tr>
		<td>2026-12-03</td>
		<td>[Day61 C4、ADR、Runbook 与 README](Day61.md)</td>
		<td>部分实现资料；部署runbook待真实环境验证</td>
	</tr>
	<tr>
		<td>2026-12-04</td>
		<td>[Day62 C++/Linux/网络/数据库项目深挖](Day62.md)</td>
		<td>无法确认个人面试验收</td>
	</tr>
	<tr>
		<td>2026-12-05</td>
		<td>[Day63 系统设计模拟：百万在线游戏后端](Day63.md)</td>
		<td>无法确认个人白板验收</td>
	</tr>
	<tr>
		<td>2026-12-06</td>
		<td>[Day64 v1.0 发布、故障演示与投递材料](Day64.md)</td>
		<td>尚未实现v1.0完整发布</td>
	</tr>
</table>

## 子页面目录

<page url="Day01.md">
Day01｜2026-09-27 周日｜冻结 ArenaServer 架构与仓库骨架
</page>

<page url="Day02.md">
Day02｜2026-09-28 周一｜epoll LT Echo 与连接上限
</page>

<page url="Day03.md">
Day03｜2026-09-29 周二｜ET、partial I/O 与背压
</page>

<page url="Day04.md">
Day04｜2026-09-30 周三｜Buffer 与长度帧 PacketCodec
</page>

<page url="Day05.md">
Day05｜2026-10-01 周四｜跨线程唤醒与任务队列
</page>

<page url="Day06.md">
Day06｜2026-10-02 周五｜定时器与心跳
</page>

<page url="Day07.md">
Day07｜2026-10-03 周六｜连接生命周期与优雅关闭
</page>

<page url="Day08.md">
Day08｜2026-10-04 周日｜one-loop-per-thread 网络核 v0.1
</page>

<page url="Day09.md">
Day09｜2026-10-05 周一｜用 ADR 决定自研 Reactor 与 Asio 的边界
</page>

<page url="Day10.md">
Day10｜2026-10-06 周二｜Session 串行发送队列与取消
</page>

<page url="Day11.md">
Day11｜2026-10-07 周三｜Protobuf 协议演进与兼容测试
</page>

<page url="Day12.md">
Day12｜2026-10-08 周四｜WebSocket 入口与统一协议层
</page>

<page url="Day13.md">
Day13｜2026-10-09 周五｜Gateway 鉴权前防线
</page>

<page url="Day14.md">
Day14｜2026-10-10 周六｜路由表、错误模型与 correlation id
</page>

<page url="Day15.md">
Day15｜2026-10-11 周日｜Gateway 里程碑 v0.2
</page>

<page url="Day16.md">
Day16｜2026-10-19 周一｜领域模型与状态机
</page>

<page url="Day17.md">
Day17｜2026-10-20 周二｜Auth 登录、踢旧与 session epoch
</page>

<page url="Day18.md">
Day18｜2026-10-21 周三｜Lobby 在线 registry 与断线重连
</page>

<page url="Day19.md">
Day19｜2026-10-22 周四｜Matchmaker 公平匹配
</page>

<page url="Day20.md">
Day20｜2026-10-23 周五｜Room 单线程 Actor 与 fixed tick
</page>

<page url="Day21.md">
Day21｜2026-10-24 周六｜Snapshot、输入日志与确定性重放
</page>

<page url="Day22.md">
Day22｜2026-10-25 周日｜内存态垂直闭环 v0.3
</page>

<page url="Day23.md">
Day23｜2026-10-26 周一｜PostgreSQL 数据模型与迁移
</page>

<page url="Day24.md">
Day24｜2026-10-27 周二｜事务隔离、锁与重试
</page>

<page url="Day25.md">
Day25｜2026-10-28 周三｜libpqxx Repository 与连接池
</page>

<page url="Day26.md">
Day26｜2026-10-29 周四｜Redis session、排行榜与 TTL
</page>

<page url="Day27.md">
Day27｜2026-10-30 周五｜Cache-aside、singleflight 与雪崩保护
</page>

<page url="Day28.md">
Day28｜2026-10-31 周六｜Transactional outbox 与幂等消费者
</page>

<page url="Day29.md">
Day29｜2026-11-01 周日｜持久化闭环 v0.4
</page>

<page url="Day30.md">
Day30｜2026-11-02 周一｜模块边界与进程拆分 ADR
</page>

<page url="Day31.md">
Day31｜2026-11-03 周二｜内部 RPC：deadline、budget 与取消
</page>

<page url="Day32.md">
Day32｜2026-11-04 周三｜配置、服务发现与健康状态
</page>

<page url="Day33.md">
Day33｜拆出 Gateway/Auth/Lobby
</page>

<page url="Day34.md">
Day34｜Room 分片、route epoch 与迁移状态机
</page>

<page url="Day35.md">
Day35｜Actor mailbox 上限与公平调度
</page>

<page url="Day36.md">
Day36｜分布式版本 v0.5 与 supervisor
</page>

<page url="Day37.md">
Day37｜统一错误模型与结构化日志
</page>

<page url="Day38.md">
Day38｜Prometheus 指标与 SLO
</page>

<page url="Day39.md">
Day39｜OpenTelemetry 跨进程追踪
</page>

<page url="Day40.md">
Day40｜确定性单元与集成测试体系
</page>

<page url="Day41.md">
Day41｜PacketCodec 与协议状态机 fuzz
</page>

<page url="Day42.md">
Day42｜TSan、崩溃恢复与优雅 drain
</page>

<page url="Day43.md">
Day43｜故障演练日 v0.6
</page>

<page url="Day44.md">
Day44｜负载模型与容量假设
</page>

<page url="Day45.md">
Day45｜固定到达率机器人与场景脚本
</page>

<page url="Day46.md">
Day46｜建立不可作弊的性能基线
</page>

<page url="Day47.md">
Day47｜on-CPU/off-CPU profile 与火焰图
</page>

<page url="Day48.md">
Day48｜分配与序列化优化对照
</page>

<page url="Day49.md">
Day49｜热点锁、分片与批处理
</page>

<page url="Day50.md">
Day50｜性能报告与容量边界 v0.7
</page>

<page url="Day51.md">
Day51｜状态同步、帧同步与重连基线
</page>

<page url="Day52.md">
Day52｜AOI 空间索引
</page>

<page url="Day53.md">
Day53｜聊天、限流与审计
</page>

<page url="Day54.md">
Day54｜活动配置与 GM 安全边界
</page>

<page url="Day55.md">
Day55｜排行榜、赛季结算与分页
</page>

<page url="Day56.md">
Day56｜服务端权威校验与反作弊信号
</page>

<page url="Day57.md">
Day57｜游戏后端 v0.9 全链路验收
</page>

<page url="Day58.md">
Day58｜非 root 多阶段 Docker 镜像
</page>

<page url="Day59.md">
Day59｜Nginx/TLS 入口与边界限流
</page>

<page url="Day60.md">
Day60｜本地 CI、Sanitizer 与发布构建
</page>

<page url="Day61.md">
Day61｜C4、ADR、Runbook 与 README
</page>

<page url="Day62.md">
Day62｜C++/Linux/网络/数据库项目深挖
</page>

<page url="Day63.md">
Day63｜系统设计模拟：百万在线游戏后端
</page>

<page url="Day64.md">
Day64｜v1.0 发布、故障演示与投递材料
</page>
