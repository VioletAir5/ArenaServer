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
