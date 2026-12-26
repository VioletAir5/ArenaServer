# Day 44 负载模型与容量假设

采用 dab039d 的单 Gateway、单 Lobby、两个 Room worker、Auth、Storage 和独立 PostgreSQL 拓扑。本页数字用于配置负载，实际容量以压测和可用资源量为准。Day 35 的 1000 普通房和热点 10 万条/秒单独验收。

## 输入与来源

| 项目 | 输入 | 来源 |
| --- | --- | --- |
| 峰值 CCU | DAU × 60 分钟 ÷ 1440 分钟 × 2.4 | 60 分钟是平均每天在线时长，2.4 是峰均比，均为假设 |
| 战斗与房间 | 40% 在线玩家在战斗，每房 2 人，一局 120 秒 | 并发占比及局长是模型假设。两人对局见 tests/lobby/LobbyProcessIntegrationTest.py 的 unchanged_journey。120 秒对应 ARENA_BATTLE_TICKS=2400，代码默认 100 tick |
| 调度 | 20 tick/秒 | services/lobby/src/LobbyAuthority.cpp 的 tickPeriod 为 50 ms |
| 读写负载 | 每名战斗玩家 2、5 或 10 次输入/秒。战斗查询 0.25 次/人/秒，其他查询 0.04 次/人/秒。每局另计 2 次入队、2 次结算查询 | 负载假设 |
| 登录与重连 | 每在线玩家分别 0.01、0.005 次/秒。重叠连接预留 10%，单个来源 IP 计划不超过 30 条连接 | 负载假设 |
| 网关 | 1000 连接/进程，100 连接/IP，64 个在途业务 RPC | services/gateway/app/main.cpp 与 services/gateway/app/StartupLimits.h 默认值 |
| Lobby 与 Storage | 128 房/Lobby，4 个池连接/Storage | services/lobby/app/main.cpp、tools/runtime/RunServices.py 和 services/storage/server.py 默认值 |
| CPU | 总量 4 vCPU，基线 0.25 核，公开请求 240 µs、tick 430 µs、SQL 1000 µs CPU | 整栈供给与增量成本假设 |
| RSS | 总量 1024 MiB，基线 256 MiB，每连接 64 KiB，每房 256 KiB | 含 PostgreSQL 的整栈预算和增量假设 |
| 带宽 | 总量 100 Mbit/s。公开往返每次输入 250 B、查询 800 B、其他 720 B。公开往返字节 ×3 覆盖业务内部往返，另计 960 B/tick 与 1024 B/SQL | 字节及供给假设。shared/include/protocol/PacketHeader.hpp 定义 15 B 的应用帧头 |
| 数据库 | 总量 1000 SQL 语句/秒，登录和重连各 3 条 SQL，一局 8 条 SQL、2 个事务，事务平均占池 8 ms | 供给及成本假设，SQL 语句和事务分开计数 |
| 平均请求时间 | 输入 9 ms，查询/入队 8 ms，登录/重连 50 ms | 计算平均在途量的假设，P99 另行验收 |
| 安全线 | 任一资源最多占供给的 70% | Notion Day 44 |

## 三档稳定态

| 档位 | DAU | 峰值 CCU | 房间 | 输入/s | tick/s | 读占比 | CPU 核 | RSS MiB | Mbit/s | 连接 | SQL/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 低峰 | 500 | 50 | 10 | 40 | 200 | 13.5% | 0.350 | 261.94 | 1.938 | 55 | 2.92 |
| 常态 | 2000 | 200 | 40 | 400 | 800 | 5.9% | 0.709 | 279.75 | 9.192 | 220 | 11.67 |
| 峰值候选 | 4000 | 400 | 80 | 1600 | 1600 | 3.1% | 1.359 | 303.50 | 23.184 | 440 | 23.33 |

峰值候选占用房间 62.5%、连接 44.0%、CPU 34.0%、RSS 29.6%、链路 23.2%、SQL QPS 2.3%。在当前假设下，三档满足 70% 安全线，房间最接近安全线。实际容量仍需在选定拓扑上采集。

按 Little 定律逐类求和 L = ΣλW，峰值 Gateway→Lobby 平均在途约 15.12 个，Storage 平均占池约 0.059 个连接。分别与 64 和 4 的边界比较。平均值不能代表瞬时突发、分片不均或 P99。

## 校准与停止

- 开环按预定单调时钟发送，不等待上次回包。用 Day 45 Bot 的固定 seed 复测，分别记录计划、实际发包、服务接收、最终持久化 ACK 和客户端回包。固定到达率误差上限 2%，缺样数单独报。
- 闭环按实际回包推进登录、匹配、对局、重连和结算。逐会话验证状态，记录 P50/P95/P99 及拒绝或丢样。
- 每档先稳定 2 分钟，再测 5 分钟。时长为试验配置。任一资源超过 70%、发包率误差超出 2%、指标不可用、出现无法解释的拒绝或资产不一致即停止升档。
- 沿用 deploy/prometheus/arena.rules.yml 的 30 秒窗口和至少 20 个样本。最终持久化 ACK 从原计划 tick 计时，P99 上限 10 ms。服务端和客户端 RPC 分别至少 99% 在 100 ms 和 200 ms 内，正常 RPC 非 OK 率上限 2%。无有效 ACK 不能判定达标，Day 35 软件准入与本机持久化延迟反例继续保留。

## 复算

以下程序使用 Python 标准库，输出每档的流量和预算利用率。

```python
import json
from math import ceil

capacity = dict(cpu_cores=4, rss_mib=1024, network_mbit_s=100,
                gateway_connections=1000, connections_per_ip=100,
                rooms=128, gateway_lobby_inflight=64, storage_loans=4, sql_s=1000)

def project(name, dau, input_rate):
    ccu = ceil(dau * 60 / 1440 * 2.4)
    active = ceil(ccu * 0.4)
    rooms = ceil(active / 2)
    connections = (ccu * 110 + 99) // 100
    matches = rooms / 120
    auth = ccu * (0.01 + 0.005)
    inputs = active * input_rate
    reads = active * 0.25 + (ccu - active) * 0.04 + 2 * matches
    joins = 2 * matches
    writes = inputs + auth + joins
    ticks = rooms * 20
    sql = auth * 3 + matches * 8
    external_bytes = inputs * 250 + reads * 800 + (auth + joins) * 720
    demand = dict(
        cpu_cores=0.25 + ((reads + writes) * 240 + ticks * 430 + sql * 1000) / 1_000_000,
        rss_mib=256 + (connections * 64 + rooms * 256) / 1024,
        network_mbit_s=(external_bytes * 3 + ticks * 960 + sql * 1024) * 8 / 1_000_000,
        gateway_connections=connections, connections_per_ip=30, rooms=rooms,
        gateway_lobby_inflight=inputs * 0.009 + (reads + joins) * 0.008 + auth * 0.050,
        storage_loans=(auth + matches * 2) * 0.008, sql_s=sql,
    )
    ratios = {metric: value / capacity[metric] for metric, value in demand.items()}
    return dict(name=name, dau=dau, ccu=ccu, input_s=inputs, tick_s=ticks,
                reads_s=reads, writes_s=writes, read_fraction=reads / (reads + writes),
                demand=demand, ratios=ratios)

if __name__ == "__main__":
    cases = [project("低峰", 500, 2), project("常态", 2000, 5), project("峰值候选", 4000, 10)]
    assert [r["ccu"] for r in cases] == [50, 200, 400]
    assert [r["input_s"] for r in cases] == [40, 400, 1600]
    assert [r["tick_s"] for r in cases] == [200, 800, 1600]
    assert all(max(r["ratios"].values()) <= 0.70 for r in cases)
    print(json.dumps(dict(capacity=capacity, cases=cases), ensure_ascii=False, indent=2))
```
