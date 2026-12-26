<table-of-contents />


[Day19](Day19.md) · [逐日目录](README.md) · [Day21](Day21.md)

## A. 当天工程目标

**原计划主线：** 实现 Room mailbox、单线程 owner、20Hz tick、输入序号和每 tick checksum

**原计划硬验收：** 并发输入不会并发改状态；相同输入日志得到相同 checksum

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

Actor单写者把并发输入先转消息，只有固定owner修改room。20Hz意味着逻辑步长50ms，不是每个callback真实耗时都50ms。fixed-rate按绝对deadline推进，过载需要有界catch-up避免追帧风暴。输入sequence检重复/缺口，incarnation检room实例，membership epoch检离开重入。

## C. 需求拆解

1. RoomService提供线程安全input/snapshot mailbox，限制总1024/每room256，返回false表示未接受且不会回调。
2. 管理owner每50ms截取batch：锁内swap并清pendingRooms，锁外按room分组；一份cutoff处理完再交付结果。
3. 从OnlineRegistry取当前roster，校验transport binding/session/roomEpoch/incarnation，禁止旧room输入跨实例。
4. RoomActor::step先验证规模/roster，按player/member/sequence规范排序，冲突同序号全部拒绝；只连续sequence可更新整数坐标。
5. 新状态/日志/result分配全准备好再提交，原子更新tick/checksum；异常不留下半tick。确认后才回复输入。
6. tick最多补4步，超出跳过wall slots并记数，但逻辑tick连续；下次deadline重新对齐。

## D. 核心实现原理

无锁RoomActor的安全来自“构造、调用、销毁均management owner”，并非shared_ptr神奇保证。mailbox mutex只保护发布，不能在锁内执行actor/业务completion，否则阻塞网络producer并产生重入死锁。RoomService的completion可发回连接poster，连接关闭后由dispatcher丢弃，actor已提交不回滚。

确定性要求输入顺序与线程到达顺序分离。当前规范排序、整数网格、完整roster与输入记录，让同cutoff产生同checksum；并发到达跨cutoff本来可能不同，应回放实际cutoff日志而非假设网络时序确定。

默认maxCatchUp4避免长暂停后无限补帧，代价是wall时间不再完全等于模拟时间。10万tick在20Hz需5000秒，不能与30分钟混为一个已完成门槛。

### 当前Actor的创建条件与输入判定

Room roster存在不等于Actor已存在。RoomService::stepRoom只有本cutoff里存在已授权snapshot请求且actor容量允许时才惰性创建；直接向尚无Actor的room发input会业务失败。机器人应先join roster，再snapshot拿incarnation/membership epoch，再从sequence1发input。不是任意客户端指定roomId就自动创建可控制状态。

<table header-row="true">
	<tr>
		<td>输入情况</td>
		<td>当前核心结果</td>
		<td>状态影响</td>
	</tr>
	<tr>
		<td>sequence等于上次且控制相同</td>
		<td>Duplicate</td>
		<td>不移动</td>
	</tr>
	<tr>
		<td>同序号但控制不同</td>
		<td>Conflict</td>
		<td>不移动</td>
	</tr>
	<tr>
		<td>sequence跳过next</td>
		<td>Gap</td>
		<td>不消耗缺失序号，允许补发</td>
	</tr>
	<tr>
		<td>membership/session不匹配</td>
		<td>NotMember/Stale等typed结果或网关拒绝</td>
		<td>不移动</td>
	</tr>
	<tr>
		<td>dx/dy越[-1,1]或sequence0</td>
		<td>Invalid</td>
		<td>不更新序号</td>
	</tr>
	<tr>
		<td>正确next与member</td>
		<td>Applied</td>
		<td>clamp移动并更新last控制</td>
	</tr>
</table>

同一tick相同member/sequence的冲突attempt全部Conflict，而不是“先到者赢”；规范排序排除了网络到达顺序。相同duplicate最多应用一次，结果数组按原调用者次序返回，record按规范次序保存，两者次序不可混用。

roster空时删除Actor；未来同roomId重新创建必须获得新incarnation。Detached仍在roster，恢复不丢坐标/sequence；真正leave/rejoin改变roomEpoch，reconcile重置该membership状态。Actor核心无socket、wall clock或外部RNG，service层才负责截止采样与授权。

## E. 对照当前真实源码

链路：RoomHandler → RoomService::input → synchronized pending → timer tick → step batch → stepRoom → RoomActor::step → completion → owner poster → reply。当前是简单整数移动reference simulation，不能描述为完整战斗系统。

实际源码节选：`services/gateway/src/net/RoomService.cpp`，第 394 行起。

```c++
            pending.swap(batch);
            pendingRooms.clear();
        }
        try
        {
            std::map<
```

实际源码节选：`services/gateway/src/net/RoomService.cpp`，第 464 行起。

```c++
            while (running && deadline <= now &&
                   advanced < config.maxCatchUp)
            {
                deadline = after(deadline, tickInterval);
                step();
                ++advanced;
                now = config.now();
            }
            if (running && deadline <= now)
            {
                const auto overdue = now - deadline;
                const auto slots = overdue / tickInterval + 1;
                counts.skippedWallSlots += static_cast<std::uint64_t>(
                    slots
                );
                deadline = after(
                    now,
                    tickInterval - overdue % tickInterval
                );
            }
            if (running)
                arm();
        }
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "RoomActor|RoomService|RoomTransport_"
```

先假时钟验证50ms cutoff、最大4步catch-up、逻辑tick无跳号、mailbox总/单room界限和stop settle once。并发100客户端提交只owner写。诊断台门槛另需20Hz30分钟、10万tick、P99执行≤10ms/调度≤5ms、固定seed重放100%，本轮均不据短测试认定。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 输入ack为何在step后而非入队时？
2. 跳wall slot为何不能跳logical tick？
3. room incarnation与roomEpoch各防什么？
4. completion失败能否回滚已提交tick？

## H. 不依赖 AI 的实践任务

独立给RoomService假scheduler注入400ms暂停，并同时提交重复/缺口/离开重入输入。验收最多4补步、skippedWallSlots增加、tick连续、旧epoch拒绝、每个接受命令最终回调一次。

## I. 实现状态

- **已实现且有证据：** 有界mailbox、management单owner、20Hz绝对调度、有界catch-up、序号/fence与checksum。
- **部分实现：** reference整数模拟，非完整Battle运行。
- **待验收：** 当前Actor/Service/transport回归已由本轮统一套件执行通过；诊断台30分钟/10万tick/并发100与P99门槛、独立Sanitizer报告仍待验收。

### 原计划阅读与个人训练边界

原理阅读：[cppreference chrono](https://en.cppreference.com/w/cpp/chrono) + [Skynet Actor model](https://github.com/cloudwu/skynet/wiki/Actor)：fixed timestep、漂移补偿、mailbox 上限

成熟源码阅读：[Nakama match_handler.go](https://github.com/heroiclabs/nakama/blob/master/server/match_handler.go) + [Skynet skynet_timer.c](https://github.com/cloudwu/skynet/blob/master/skynet-src/skynet_timer.c)：比较 match loop 与分层时间轮

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[业务架构](../09-游戏业务服务架构.md) · [并发调度](../10-并发调度与线程安全.md)。
