# 64天工程实现教程

[手册首页](../README.md) · [计划—源码映射](../evidence/计划任务与源码映射.md) · [本轮验证](../evidence/验证记录.md)

原始计划含64个学习日；Day15后到Day16有日历间隔，按原计划日期保留，未把空白日自动补成课程。每页A–I独立设计和验收；未实现能力标作待实现方案。原计划附属外部阅读、面试卡和算法训练不被本教材自动判定完成。

| 日期 | 教程 | 工程状态概括 |
| --- | --- | --- |
| 2026-09-27 | [Day01 冻结 ArenaServer 架构与仓库骨架](Day01.md) | 部分实现 |
| 2026-09-28 | [Day02 epoll LT Echo 与连接上限](Day02.md) | 已实现；LT阶段已被ET替换 |
| 2026-09-29 | [Day03 ET、partial I/O 与背压](Day03.md) | 已实现且有证据 |
| 2026-09-30 | [Day04 Buffer 与长度帧 PacketCodec](Day04.md) | 已实现且有证据 |
| 2026-10-01 | [Day05 跨线程唤醒与任务队列](Day05.md) | 已实现；量化门槛待验收 |
| 2026-10-02 | [Day06 定时器与心跳](Day06.md) | 已实现；漂移门槛待验收 |
| 2026-10-03 | [Day07 连接生命周期与优雅关闭](Day07.md) | 已实现且有证据 |
| 2026-10-04 | [Day08 one-loop-per-thread 网络核 v0.1](Day08.md) | 部分实现；长时当前基线待测 |
| 2026-10-05 | [Day09 用 ADR 决定自研 Reactor 与 Asio 的边界](Day09.md) | 已实现；ADR交付单独核对 |
| 2026-10-06 | [Day10 Session 串行发送队列与取消](Day10.md) | 已实现且有证据 |
| 2026-10-07 | [Day11 Protobuf 协议演进与兼容测试](Day11.md) | 已实现且有证据 |
| 2026-10-08 | [Day12 WebSocket 入口与统一协议层](Day12.md) | 已实现；生产模式限制见日页 |
| 2026-10-09 | [Day13 Gateway 鉴权前防线](Day13.md) | 部分实现；绝对登录期限缺失 |
| 2026-10-10 | [Day14 路由表、错误模型与 correlation id](Day14.md) | 已实现本地分发；集中观测不完整 |
| 2026-10-11 | [Day15 Gateway 里程碑 v0.2](Day15.md) | 部分实现；有历史报告，当前未重跑 |
| 2026-10-19 | [Day16 领域模型与状态机](Day16.md) | 已实现且有证据（纯模型） |
| 2026-10-20 | [Day17 Auth 登录、踢旧与 session epoch](Day17.md) | 部分实现；JWT/epoch已有，生产密码未接 |
| 2026-10-21 | [Day18 Lobby 在线 registry 与断线重连](Day18.md) | 已实现进程内presence/恢复 |
| 2026-10-22 | [Day19 Matchmaker 公平匹配](Day19.md) | 已实现进程内配对；不自动开房 |
| 2026-10-23 | [Day20 Room 单线程 Actor 与 fixed tick](Day20.md) | 已实现参考Room；量化门槛待测 |
| 2026-10-24 | [Day21 Snapshot、输入日志与确定性重放](Day21.md) | 部分实现；内存replay有，CLI/持久工具缺 |
| 2026-10-25 | [Day22 内存态垂直闭环 v0.3](Day22.md) | 部分实现；自动分房/对局/结算未闭环 |
| 2026-10-26 | [Day23 PostgreSQL 数据模型与迁移](Day23.md) | 尚未实现 |
| 2026-10-27 | [Day24 事务隔离、锁与重试](Day24.md) | 尚未实现；现有结算仅状态模型 |
| 2026-10-28 | [Day25 libpqxx Repository 与连接池](Day25.md) | 尚未实现 |
| 2026-10-29 | [Day26 Redis session、排行榜与 TTL](Day26.md) | 尚未实现Redis；进程内会话不等价 |
| 2026-10-30 | [Day27 Cache-aside、singleflight 与雪崩保护](Day27.md) | 尚未实现 |
| 2026-10-31 | [Day28 Transactional outbox 与幂等消费者](Day28.md) | 尚未实现 |
| 2026-11-01 | [Day29 持久化闭环 v0.4](Day29.md) | 尚未实现 |
| 2026-11-02 | [Day30 模块边界与进程拆分 ADR](Day30.md) | 部分实现；库边界有，多进程拆分未做 |
| 2026-11-03 | [Day31 内部 RPC：deadline、budget 与取消](Day31.md) | 部分实现；本地deadline有，RPC未做 |
| 2026-11-04 | [Day32 配置、服务发现与健康状态](Day32.md) | 部分实现；配置校验有，发现/ready未做 |
| 2026-11-05 | [Day33 拆出 Gateway/Auth/Lobby](Day33.md) | 尚未实现多进程 |
| 2026-11-06 | [Day34 Room 分片、route epoch 与迁移状态机](Day34.md) | 尚未实现路由迁移；成员代次不等价 |
| 2026-11-07 | [Day35 Actor mailbox 上限与公平调度](Day35.md) | 部分实现；邮箱上限有，公平SLO未证 |
| 2026-11-08 | [Day36 分布式版本 v0.5 与 supervisor](Day36.md) | 尚未实现 |
| 2026-11-09 | [Day37 统一错误模型与结构化日志](Day37.md) | 部分实现；Typed Error/spdlog，非统一JSON |
| 2026-11-10 | [Day38 Prometheus 指标与 SLO](Day38.md) | 部分实现；内存统计有，Prometheus/SLO未做 |
| 2026-11-11 | [Day39 OpenTelemetry 跨进程追踪](Day39.md) | 尚未实现跨进程trace |
| 2026-11-12 | [Day40 确定性单元与集成测试体系](Day40.md) | 部分实现；fake/单元有，容器体系未齐 |
| 2026-11-13 | [Day41 PacketCodec 与协议状态机 fuzz](Day41.md) | 部分实现；codec测试/preset有，fuzz目标缺 |
| 2026-11-14 | [Day42 TSan、崩溃恢复与优雅 drain](Day42.md) | 部分实现；网络drain/preset有，持久恢复缺 |
| 2026-11-15 | [Day43 故障演练日 v0.6](Day43.md) | 尚未实现分布式故障演练 |
| 2026-11-16 | [Day44 负载模型与容量假设](Day44.md) | 部分实现；局部负载，不是完整容量模型 |
| 2026-11-17 | [Day45 固定到达率机器人与场景脚本](Day45.md) | 部分实现；Echo/协议脚本，完整bot缺 |
| 2026-11-18 | [Day46 建立不可作弊的性能基线](Day46.md) | 部分实现；历史报告非当前完整基线 |
| 2026-11-19 | [Day47 on-CPU/off-CPU profile 与火焰图](Day47.md) | 部分实现；历史工具入口，当前未profile |
| 2026-11-20 | [Day48 分配与序列化优化对照](Day48.md) | 部分实现；已有拷贝策略，优化对照未做 |
| 2026-11-21 | [Day49 热点锁、分片与批处理](Day49.md) | 尚未完成证据驱动锁优化 |
| 2026-11-22 | [Day50 性能报告与容量边界 v0.7](Day50.md) | 尚未实现完整容量报告 |
| 2026-11-23 | [Day51 状态同步、帧同步与重连基线](Day51.md) | 部分实现；full snapshot/recovery，delta缺 |
| 2026-11-24 | [Day52 AOI 空间索引](Day52.md) | 尚未实现AOI |
| 2026-11-25 | [Day53 聊天、限流与审计](Day53.md) | 尚未实现聊天；仅邻接限流 |
| 2026-11-26 | [Day54 活动配置与 GM 安全边界](Day54.md) | 尚未实现 |
| 2026-11-27 | [Day55 排行榜、赛季结算与分页](Day55.md) | 尚未实现 |
| 2026-11-28 | [Day56 服务端权威校验与反作弊信号](Day56.md) | 部分实现输入校验；非完整反作弊 |
| 2026-11-29 | [Day57 游戏后端 v0.9 全链路验收](Day57.md) | 尚未完成完整业务soak |
| 2026-11-30 | [Day58 非 root 多阶段 Docker 镜像](Day58.md) | 尚未实现Docker交付 |
| 2026-12-01 | [Day59 Nginx/TLS 入口与边界限流](Day59.md) | 尚未实现TLS/Nginx部署 |
| 2026-12-02 | [Day60 本地 CI、Sanitizer 与发布构建](Day60.md) | 部分实现本地preset；Release/CI/fuzz包未齐 |
| 2026-12-03 | [Day61 C4、ADR、Runbook 与 README](Day61.md) | 部分实现资料；部署runbook待真实环境验证 |
| 2026-12-04 | [Day62 C++/Linux/网络/数据库项目深挖](Day62.md) | 无法确认个人面试验收 |
| 2026-12-05 | [Day63 系统设计模拟：百万在线游戏后端](Day63.md) | 无法确认个人白板验收 |
| 2026-12-06 | [Day64 v1.0 发布、故障演示与投递材料](Day64.md) | 尚未实现v1.0完整发布 |
