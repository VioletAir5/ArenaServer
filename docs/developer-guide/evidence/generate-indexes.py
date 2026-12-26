"""Generate navigational indexes from the read plan and current source manifest."""
from pathlib import Path
import json, re, hashlib
BASE=Path(__file__).resolve().parents[1]
ROOT=BASE.parents[1]
plan=json.loads((BASE/"evidence/plan-days.json").read_text(encoding="utf-8-sig"))
rows={
1:("部分实现","CMakeLists.txt;CMakePresets.json;shared/include/protocol/PacketHeader.hpp"),
2:("已实现；LT阶段已被ET替换","services/gateway/src/net/Accptor.cpp;services/gateway/src/net/TcpConnection.cpp;shared/src/os/FileDescriptor.cpp"),
3:("已实现且有证据","services/gateway/src/net/TcpConnection.cpp;services/gateway/src/net/BackpressureFeature.cpp"),
4:("已实现且有证据","shared/src/protocol/Buffer.cpp;shared/src/protocol/PacketCodec.cpp;tests/shared/protocol/PacketCodecTest.cpp"),
5:("已实现；量化门槛待验收","services/gateway/src/net/EventLoop.cpp;tests/gateway/net/EventLoopTest.cpp"),
6:("已实现；漂移门槛待验收","services/gateway/src/net/TimerQueue.cpp;tests/gateway/net/TimerQueueTest.cpp"),
7:("已实现且有证据","services/gateway/src/net/ConnectionHost.cpp;tests/gateway/net/ConnectionOwnershipTest.cpp"),
8:("部分实现；长时当前基线待测","services/gateway/src/net/EventLoopThreadPool.cpp;services/gateway/src/net/TcpServer.cpp"),
9:("已实现；ADR交付单独核对","services/gateway/include/net/ITransport.h;services/gateway/src/net/AsioTcpServer.cpp"),
10:("已实现且有证据","services/gateway/src/net/AsioConnect.cpp;tests/gateway/net/AsioConnectTest.cpp"),
11:("已实现且有证据","shared/proto/envelope.proto;shared/src/protocol/EnvelopeCodec.cpp;tests/shared/protocol/EnvelopeCodecTest.cpp"),
12:("已实现；生产模式限制见日页","services/gateway/src/net/WebSocketServer.cpp;tests/gateway/net/WebSocketIntegrationTest.py"),
13:("部分实现；绝对登录期限缺失","services/gateway/src/net/AdmissionController.cpp;services/gateway/src/net/PacketRatePolicy.cpp;services/gateway/src/net/PacketTypePolicy.cpp"),
14:("已实现本地分发；集中观测不完整","services/gateway/src/net/ArenaProtocol.cpp;services/gateway/src/net/RequestDispatcher.cpp"),
15:("部分实现；有历史报告，当前未重跑","tests/gateway/net/ChaosRun.py;docs/reports/v0.2-chaos-20261011.md"),
16:("已实现且有证据（纯模型）","shared/include/state/OwnedStateMachine.h;domain/include/arena/domain/Entity.h;tests/domain/LifecycleTest.cpp"),
17:("部分实现；JWT/epoch已有，生产密码未接","services/auth/src/JwtTokens.cpp;services/auth/src/LoginAuthenticator.cpp;services/gateway/src/net/OnlineRegistry.cpp"),
18:("已实现进程内presence/恢复","services/gateway/src/net/OnlineRegistry.cpp;services/gateway/src/net/OnlineRegistryMaintenance.cpp"),
19:("已实现进程内配对；不自动开房","services/match/src/MatchQueue.cpp;services/gateway/src/net/MatchmakingService.cpp"),
20:("已实现参考Room；量化门槛待测","services/room/src/RoomActor.cpp;services/gateway/src/net/RoomService.cpp"),
21:("部分实现；内存replay有，CLI/持久工具缺","services/room/src/RoomActor.cpp;tests/room/RoomActorTest.cpp"),
22:("部分实现；自动分房/对局/结算未闭环","services/gateway/app/main.cpp;services/gateway/src/net/MatchmakingService.cpp;services/gateway/src/net/RoomService.cpp"),
23:("尚未实现","services/storage/README.md"),
24:("尚未实现；现有结算仅状态模型","domain/include/arena/domain/Settlement.h;services/storage/README.md"),
25:("尚未实现","services/auth/include/auth/LoginAuthenticator.h;services/storage/README.md"),
26:("尚未实现Redis；进程内会话不等价","services/gateway/src/net/OnlineRegistry.cpp;services/storage/README.md"),
27:("尚未实现","services/storage/README.md"),
28:("尚未实现","domain/include/arena/domain/Settlement.h;services/storage/README.md"),
29:("尚未实现","services/storage/README.md;services/gateway/app/main.cpp"),
30:("部分实现；库边界有，多进程拆分未做","CMakeLists.txt;services/gateway/CMakeLists.txt;services/gateway/app/main.cpp"),
31:("部分实现；本地deadline有，RPC未做","services/gateway/src/net/RequestDispatcher.cpp;services/gateway/include/net/MessageRegistry.h"),
32:("部分实现；配置校验有，发现/ready未做","services/gateway/app/main.cpp"),
33:("尚未实现多进程","services/gateway/app/main.cpp;CMakeLists.txt"),
34:("尚未实现路由迁移；成员代次不等价","services/gateway/include/net/OnlineRegistry.h;services/room/include/room/RoomActor.h"),
35:("部分实现；邮箱上限有，公平SLO未证","services/gateway/src/net/RoomService.cpp;services/gateway/src/net/MatchmakingService.cpp"),
36:("尚未实现","services/gateway/app/main.cpp"),
37:("部分实现；Typed Error/spdlog，非统一JSON","services/gateway/src/net/RequestDispatcher.cpp;services/gateway/src/net/MessageRegistry.cpp"),
38:("部分实现；内存统计有，Prometheus/SLO未做","services/gateway/include/net/RejectionCounters.h;services/match/include/match/MatchQueue.h"),
39:("尚未实现跨进程trace","services/gateway/src/net/RequestDispatcher.cpp"),
40:("部分实现；fake/单元有，容器体系未齐","tests/room/RoomServiceTest.cpp;tests/gateway/net/ConnectionHostTestSupport.h"),
41:("部分实现；codec测试/preset有，fuzz目标缺","shared/src/protocol/PacketCodec.cpp;CMakePresets.json"),
42:("部分实现；网络drain/preset有，持久恢复缺","services/gateway/src/net/ConnectionHost.cpp;services/gateway/src/net/RequestDispatcher.cpp;CMakePresets.json"),
43:("尚未实现分布式故障演练","tests/gateway/net/ChaosRun.py"),
44:("部分实现；局部负载，不是完整容量模型","tests/gateway/net/TcpServerChurnMonitor.py;tests/gateway/net/ChaosRun.py"),
45:("部分实现；Echo/协议脚本，完整bot缺","tests/gateway/net/TcpServerChurnMonitor.py;tests/match/MatchmakingIntegrationTest.py"),
46:("部分实现；历史报告非当前完整基线","docs/reports/v0.2-chaos-20261011.md;CMakePresets.json"),
47:("部分实现；历史工具入口，当前未profile","tools/gateway_inspect/capture.py"),
48:("部分实现；已有拷贝策略，优化对照未做","services/room/src/RoomActor.cpp;shared/src/protocol/EnvelopeCodec.cpp"),
49:("尚未完成证据驱动锁优化","services/gateway/src/net/OnlineRegistry.cpp"),
50:("尚未实现完整容量报告","docs/reports/v0.2-chaos-20261011.md"),
51:("部分实现；full snapshot/recovery，delta缺","services/room/include/room/RoomActor.h;services/gateway/src/net/RoomHandler.cpp"),
52:("尚未实现AOI","services/room/src/RoomActor.cpp"),
53:("尚未实现聊天；仅邻接限流","services/gateway/src/net/PacketRatePolicy.cpp"),
54:("尚未实现","services/gateway/app/main.cpp"),
55:("尚未实现","domain/include/arena/domain/Settlement.h"),
56:("部分实现输入校验；非完整反作弊","services/room/src/RoomActor.cpp"),
57:("尚未完成完整业务soak","tests/room/RoomIntegrationTest.py"),
58:("尚未实现Docker交付","CMakeLists.txt;CMakePresets.json"),
59:("尚未实现TLS/Nginx部署","services/gateway/src/net/WebSocketServer.cpp"),
60:("部分实现本地preset；Release/CI/fuzz包未齐","CMakePresets.json;tests/CMakeLists.txt"),
61:("部分实现资料；部署runbook待真实环境验证","docs/architecture/README.md;AGENTS.md"),
62:("无法确认个人面试验收","services/gateway/src/net/ConnectionHost.cpp"),
63:("无法确认个人白板验收","domain/README.md"),
64:("尚未实现v1.0完整发布","services/gateway/app/main.cpp;services/storage/README.md")
}
lines=["# 64天计划任务与源码映射","","每行的现状只概括工程主线，量化/长时/个人训练仍以日页F、I的逐项证据为准。当前路径是相关实现或明确的邻接参考，不把一个README占位当实现。原始主线和硬验收全文保存在[plan-days.json](plan-days.json)。","",
"| 日页与原计划题目 | 原始主线工程 | 当前相关源码 / 邻接参考 | 现状摘要 |",
"| --- | --- | --- | --- |"]
nav=["# 64天工程实现教程","","[手册首页](../README.md) · [计划—源码映射](../evidence/计划任务与源码映射.md) · [本轮验证](../evidence/验证记录.md)","","原始计划含64个学习日；Day15后到Day16有日历间隔，按原计划日期保留，未把空白日自动补成课程。每页A–I独立设计和验收；未实现能力标作待实现方案。原计划附属外部阅读、面试卡和算法训练不被本教材自动判定完成。","",
"| 日期 | 教程 | 工程状态概括 |","| --- | --- | --- |"]
for d in plan["days"]:
 n=d["day"]; status,paths=rows[n]
 date=d["heading"].split(" ",1)[0]; title=d["heading"].split("｜",2)[-1]
 refs=[]
 for name in paths.split(";"):
  p=ROOT/name
  if not p.exists(): raise FileNotFoundError(name)
  refs.append("["+name+"](../../../"+name+")")
 goal=d["fields"].get("主线工程",{}).get("text","").replace("|"," / ")
 lines.append(f"| [Day{n:02d} {title}](../daily/Day{n:02d}.md) | {goal} | {'；'.join(refs)} | {status} |")
 nav.append(f"| {date} | [Day{n:02d} {title}](Day{n:02d}.md) | {status} |")
lines += ["","## 每日验收边界","","已有代码、测试源码、本轮测试输出、历史负载报告和未来量化门槛分别记录。Day22当前不完整；Day23后的相邻已有机制不能用来证明PG/Redis/RPC已落地。Day62/63个人演示只能由读者产出验证。"]
(BASE/"evidence/计划任务与源码映射.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
(BASE/"daily/README.md").write_text("\n".join(nav)+"\n",encoding="utf-8")
inventory=json.loads((BASE/"evidence/source-inventory.json").read_text(encoding="utf-8-sig"))
chapters={
 "shared/src/os":"03-Linux与Reactor底层.md","shared/include/os":"03-Linux与Reactor底层.md",
 "shared/src/concurrent":"10-并发调度与线程安全.md","shared/include/concurrent":"10-并发调度与线程安全.md",
 "shared/include/state":"09-游戏业务服务架构.md","shared/":"06-协议编解码与消息分发.md",
 "domain/":"09-游戏业务服务架构.md","services/auth/":"07-认证与Session管理.md",
 "services/match/":"09-游戏业务服务架构.md","services/room/":"09-游戏业务服务架构.md",
 "services/gateway/app/":"12-完整请求生命周期.md","services/gateway/":"01-整体架构与设计决策.md",
 "services/lobby/":"14-当前实现状态与技术债.md","services/storage/":"14-当前实现状态与技术债.md",
 "tests/":"11-测试性能与故障排查.md","tools/":"11-测试性能与故障排查.md"
}
idx=["# 当前源码、构建、测试与工具文件索引","","本清单覆盖作者维护的当前文件，不包含build生成代码或第三方依赖。它是导航与版本证据，逐文件列出不意味着每个函数都逐行讲解；核心机制按专题和日页展开。所有行数/SHA256详见[source-inventory.json](source-inventory.json)。","",
"| 当前路径 | 行数 | 解释入口 |","| --- | --- | --- |"]
for f in inventory["files"]:
 path=f["path"]
 chapter=next((ch for prefix,ch in chapters.items() if path.startswith(prefix)),"02-工程目录与构建系统.md")
 idx.append(f"| [{path}](../../../{path}) | {f['lines']} | [{chapter[:-3]}](../{chapter}) |")
(BASE/"evidence/源码文件索引.md").write_text("\n".join(idx)+"\n",encoding="utf-8")
diagnostic=Path(r"C:\Users\wuzhitao\Documents\Obsidian Vault\learn\游戏服务器\01-工程诊断台-Day20-64.md")
manifest={"plan":{"path":plan["path"],"sha256":plan["sha256"]},"diagnostics":{"path":str(diagnostic),"sha256":hashlib.sha256(diagnostic.read_bytes()).hexdigest()},"daily_count":64,"code_files":len(inventory["files"])}
(BASE/"evidence/plan-source-manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
print(json.dumps(manifest,ensure_ascii=False,indent=2))
