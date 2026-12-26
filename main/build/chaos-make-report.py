import collections,csv,hashlib,json,math,platform,shutil,statistics
from pathlib import Path
base=Path("build/chaos-20261011-v02-final")
s=json.loads((base/"summary.json").read_text())
manifest=json.loads((base/"manifest.json").read_text())
assert s["status"]=="passed" and s["workload_seconds"]>=1800
hosts=s["hosts"]
assert len(hosts)==6 and all(h["exit_code"]==0 and not h["diagnostics"] for h in hosts)
metrics=list(csv.DictReader((base/"metrics.csv").open()))
dest=Path("docs/reports")
dest.mkdir(exist_ok=True)
for source,target in (("summary.json","v0.2-chaos-20261011.json"),
                       ("metrics.csv","v0.2-chaos-20261011-metrics.csv"),
                       ("manifest.json","v0.2-chaos-20261011-manifest.json")):
    shutil.copyfile(base/source,dest/target)
counts=collections.Counter()
rejections=collections.Counter()
for h in hosts:
    counts.update(h["counts"])
    rejections.update(h["rejections"])
table=["| Host | 连接数/已打开 | 健康响应数 | RTT P50 / P99 ms | Connect/Upgrade P99 ms | RSS初始 / 峰值 / drained MiB | 连接峰值（FD增量） | 拒绝事件 |",
       "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
trends=["| Host | 20–25min RSS中位 MiB | 25–30min RSS中位 MiB | 差值 MiB |","| --- | ---: | ---: | ---: |"]
for h in hosts:
    table.append(f"| {h['name']} | {h['counts']['connections_opened']} | {h['counts']['healthy_replies']} | {h['healthy_rtt_p50_ms']:.1f} / {h['healthy_rtt_p99_ms']:.1f} | {h['connect_p99_ms']:.1f} | {h['rss_start_mib']:.2f} / {h['rss_peak_mib']:.2f} / {h['rss_last_mib']:.2f} | {h['connections_peak_sampled']} | {sum(h['rejections'].values())} |")
    def median(start,end):
        values=[float(r["rss_mib"]) for r in metrics if r["host"]==h["name"] and start<=float(r["elapsed_s"])<end]
        return statistics.median(values)
    before,after=median(1200,1500),median(1500,1800)
    trends.append(f"| {h['name']} | {before:.2f} | {after:.2f} | {after-before:+.2f} |")
reason_table=["| 原因 | 六宿主累计事件数 |","| --- | ---: |"]
for reason,value in sorted(rejections.items()):
    reason_table.append(f"| {reason} | {value} |")
coverage=["| 注入 | 已执行次数 |","| --- | ---: |"]
for key,value in sorted(counts.items()):
    if key.startswith("scenario_"):
        coverage.append(f"| {key[9:]} | {value} |")
baselines="、".join(f"{h['name']}={h['baseline_fd']}" for h in hosts)
jsonhash=hashlib.sha256((dest/"v0.2-chaos-20261011.json").read_bytes()).hexdigest()
csvhash=hashlib.sha256((dest/"v0.2-chaos-20261011-metrics.csv").read_bytes()).hexdigest()
text=f"""# v0.2：30分钟 TCP/WS chaos 报告

## 验收

**PASS：0 crash / 0 detected leak。** 最终完整工作窗口 **{s['workload_seconds']:.3f} 秒**（要求≥1800秒），{s['rounds']}轮；六宿主各{ s['rounds']}次FD恢复，全部退出0，ASan/UBSan/LeakSanitizer诊断0，callback_failure=0。未强杀或关闭泄漏检查。连接峰值阶段六宿主共{ s['aggregate_connections_peak_sampled']}条；健康响应{counts['healthy_replies']}，重连{counts['reconnections']}，随机RST{counts['rst_disconnects']}，截断FIN{counts['truncated_fin']}，慢读周期{counts['slow_no_read_cycles']}。

开始：{s['started_at']}；最终采集/退出：{s['updated_at']}（Asia/Shanghai）。工作窗口不包含之前的准备/失败尝试；最后一批次完整结束可能略超过1800秒。

0 leak表示本次受测路径的逐轮FD恢复及正常退出时LSan未发现泄漏，不是RSS必须回到初始值或对所有输入/调度的证明。

## 版本、环境、profile

- 受测源码提交：{manifest['tested_source_commit']}；后续提交仅为威胁清单/报告。原用户基线d5cf131。
- {manifest['compiler']}，Python {manifest['python']}，WSL Linux {manifest['kernel']}，loopback。
- epoll/Asio TCP各4workers；WS base owner strand。每种两profile，共六个插桩宿主：chaos=默认Envelope Ping/Unavailable Login；chaos_packet=二进制echo测试。
- 每连接Backpressure(512KiB高/256KiB低，5s慢读)、TokenBucket(200突发/100包每秒)、outer type1白名单。输出1MiB硬界；默认每TCP宿主1000连接、WS宿主100连接；峰值64/host未达到容量上限。
- ASAN_OPTIONS={manifest['asan_options']}；UBSAN_OPTIONS={manifest['ubsan_options']}。
- seed={s['seed']}固定负载选择/数据，线程与网络调度仍不确定。未修改内核网络参数、RLIMIT、ASan quarantine或生产实现。

## P99、RSS、连接峰值与拒绝数

{chr(10).join(table)}

RTT从客户端发送到完整响应读取/核对，成功请求全程0.1ms直方图取99%累计位置，数值为bin上界（≤0.1ms量化误差）。TCP connect与WS HTTP Upgrade耗时另列。拒绝/慢读超时不混入成功RTT。包含客户端Python调度/WS masking、TCP分片与Nagle/ACK、ASan和六进程竞争；不是服务端内部耗时或无插桩性能SLO。本轮没有P99阈值硬门槛。

RSS为/proc VmRSS/VmHWM，峰值是内核进程历史峰；drained是在全部peer关闭、FD恢复后、宿主退出前的RSS。ASan隔离和分配器保留页可以抬高它。连接数来自FD减各host稳定基线，显式峰值平台确认全部accept；1Hz采样仍可能漏掉更短峰。FD基线：{baselines}。

### 后半程RSS趋势

{chr(10).join(trends)}

此趋势与LSan/FD证据共同解释；未以RSS上升单独判泄漏，也未清缓存美化结果。

### 服务端原子拒绝计数

{chr(10).join(reason_table)}

合计 **{sum(rejections.values())} 个拒绝事件**。这是Feature/decoder/router语义计数，包含不关闭连接的Typed UnknownMessage；不能解释成去重连接数。TCP/WS共享注册与counter实现，但每个独立宿主进程单独汇总。

WS另一边界客户端证据：HTTP Origin403={counts['origin_rejected']}、close1003(text)={counts['ws_close_1003']}、close1009(size)={counts['ws_close_1009']}；应用策略close1008={counts['ws_close_1008']}。前三者不进入上述八原因counter，因此分列；1008与应用拒绝重叠，不能相加去重。

## 随机注入覆盖

{chr(10).join(coverage)}

每轮健康请求与异常同时执行；RST位置、截断位置、nonce、payload长度/数据和场景顺序由seed随机。慢读使用合法64KiB echo包、缩小客户端接收缓冲、不读6.2秒；退出时三个packet profile要求SlowClient>0。Burst合并512包验证完整帧限流早于业务。Envelope包含malformed与24层递归Error；未知MsgId999返回1001并保留request id。WS额外坏Origin、text和超长message。

## 失败尝试与修复

预检1通过后，第一次正式尝试约56秒被ws-chaos_packet响应不匹配截断；该次不计30分钟。最小探针发送4096-byte payload：服务端合法分为4096-byte binary frame＋15-byte continuation，合并后与期望4111-byte Packet一致。根因是测试客户端把frame当message。修复为read_ws_message重组continuation（含ping/pong、总量界），4KiB/64KiB真实网络回归和第二次六宿主短程预检通过，再从零开始最终完整窗口。生产WebSocket实现没有改动。修复提交51aaeff。

## 威胁清单与未覆盖项

[14项威胁清单](../security/threats-v0.2.md)列出来源、已有机制、本轮证据及开放项。真实认证/授权、零输入登录期限、共享IP/总资源准入、TLS和生产日志资源策略仍未实现；v0.2是传输/协议验收里程碑。未做本轮TSan、外网/跨机、OOM/SIGKILL、满FD或全输入fuzz；既有epoll满FD/UBSan内部pipe冲突不被此结果覆盖。未运行本次全仓测试。

## 复现与原始证据

~~~bash
cd /home/wzt/ArenaServer
cmake --build build-asan --target arena_tcp_server_test_host arena_asio_tcp_server_test_host arena_websocket_test_host -j 2
python3 -B tests/gateway/net/ChaosRun.py --binary-dir build-asan/tests/gateway/net --duration 1800 --peak-connections 64 --seed 20261011 --output build/chaos-new-unused-directory
~~~

- [完整统计JSON](v0.2-chaos-20261011.json)，SHA256 {jsonhash}
- [RSS/FD原始时间序列CSV](v0.2-chaos-20261011-metrics.csv)，SHA256 {csvhash}
- [环境、命令与二进制SHA256](v0.2-chaos-20261011-manifest.json)
- 本机原始日志：build/chaos-20261011-v02-final/*.log（各最多3×5MiB）；driver日志同目录外*-driver.log。轮转保留计数/诊断，不假装所有请求原始文本永久保留。
- 初次失败与预检数据分别保存在build/chaos-20261011-v02、build/chaos-smoke-20261011-01/02，未覆盖。
"""
(dest/"v0.2-chaos-20261011.md").write_text(text)
print("REPORT:",s["workload_seconds"],s["rounds"],counts["healthy_replies"],sum(rejections.values()))
print(chr(10).join(table))
print(chr(10).join(trends))
