# Day15｜2026-10-11 周日｜Gateway 里程碑 v0.2

[Day14](Day14.md) · [逐日目录](README.md) · [Day16](Day16.md)

## A. 当天工程目标

**原计划主线：** 做 30 分钟 chaos run：随机断连、畸形包、慢读、重连；完成威胁清单

**原计划硬验收：** 0 crash/0 leak；P99、RSS、连接峰值和拒绝数入报告；打 v0.2 tag

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

chaos run是受控地混入断连、畸形包、慢读等失败，观察不变量；不是随机跑一会儿没崩就通过。soak观察时间趋势，RSS不回落未必泄漏（分配器缓存），需看稳定平台/活对象/fd/队列。Sanitizer分别找内存与数据竞争，不能互相替代。

## C. 需求拆解

1. 先冻结负载配置：backend/worker/profile/连接峰值/seed/持续时间/编译参数，输出目录不可覆盖旧证据。
2. 分别确认正常帧、恶意帧、断连、慢读、重连能独立触发预期，再混合，避免错误客户端根本没打到服务。
3. 每秒记录活连接/拒绝原因/fd/RSS/吞吐与延迟，分配停止后等待grace，看资源是否归基线。
4. 保存服务日志、live.json、metrics.csv、summary.json与退出码；失败样本带seed和最小输入。
5. ADR补五条失败路径及owner/资源归还位置；tag前确认产物对应commit，不自动给当前状态补历史tag。

## D. 核心实现原理

当前ChaosRun.py默认1800秒、seed=20261011、peak-connections64，要求duration≥10；输出目录exist_ok=False保护历史。短CTest ChaosRun_WebSocketFraming主要验证压测器本身组帧，不能替代30分钟验收。

量化必须区分客户端失败与服务策略拒绝：非法包关闭是成功防御，合法业务超时则另计。P99要注明采样对象、样本量与是否包含失败，否则只统计成功快请求会掩盖尾部。

随机混合适合探索，固定seed最小回归适合修复。生产式无限负载会耗尽资源并影响工作环境，本任务仅给复现实验，不擅自跑长压测。

## E. 对照当前真实源码

测试入口：[ChaosRun.py](../../../tests/gateway/net/ChaosRun.py)、[ChaosTestProfile.h](../../../tests/gateway/net/ChaosTestProfile.h)与三个test host。3893123已拆分Host/Protocol/Dispatcher，b8f00ac进一步收敛控制接口；当前装配已不同于旧v0.2，历史v0.2报告不能无校验当成当前性能。

实际源码节选：[tests/gateway/net/ChaosRun.py](../../../tests/gateway/net/ChaosRun.py)，第 539 行起。

```python
    parser.add_argument("--binary-dir", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--duration", type=float, default=1800)
    parser.add_argument("--seed", type=int, default=20261011)
    parser.add_argument("--peak-connections", type=int, default=64)
    args = parser.parse_args()
    assert args.duration >= 10
    assert 1 <= args.peak_connections <= 80
```

实际源码节选：[services/gateway/include/net/ConnectionHost.h](../../../services/gateway/include/net/ConnectionHost.h)，第 27 行起。

```cpp
    static constexpr std::size_t kMaxPostedActions = 256;
    /** @brief Composes a transport with protocol callbacks on its
     * owner. */
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "ChaosRun_WebSocketFraming|ApplicationLifecycle|MessageDrain"
# 以下是独立选择执行的30分钟实验，输出目录必须尚不存在
python3 tests/gateway/net/ChaosRun.py --binary-dir build/tests/gateway/net --output /tmp/arena-chaos-day15-new --duration 1800 --seed 20261011 --peak-connections 64
```

先检查summary完成的workload时长是否达到1800秒，再检查每profile正常与攻击分支均有样本；资源峰值、退出后回收、P99/拒绝数入报告。未有LSan/TSan/ASan各自报告不能写0 leak/0 race。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 随机run与固定seed回归各解决什么？
2. RSS平台为何不等于无泄漏？
3. 非法包断开应算成功还是失败？
4. 短framing CTest为何不能代替soak？

## H. 不依赖 AI 的实践任务

独立选一个失败样本（半包后RST/回调里close/慢读），写最小确定性复现。验收每次触发同一分支，说明最后强owner与timer，资源归零，再把它加入混合run。

## I. 实现状态

- **已实现且有证据：** chaos harness、profile、WS framing回归与指标文件输出逻辑。
- **无法确认：** 本轮30分钟0 crash/0 leak、完整威胁清单、v0.2 tag与历史性能。
- **边界：** 短测试不证明长期稳定性，当前分层后的容量需重新测。

### 原计划阅读与个人训练边界

原理阅读：复习 [Asio Cancellation](https://www.boost.org/latest/doc/html/boost_asio/overview/model/cancellation.html) + [Proto3 Guide](https://protobuf.dev/programming-guides/proto3/)，把 5 个失败路径写入 ADR

成熟源码阅读：[Beast websocket_server_async.cpp](https://github.com/boostorg/beast/blob/develop/example/websocket/server/async/websocket_server_async.cpp) + [Skynet service_gate.c](https://github.com/cloudwu/skynet/blob/master/service-src/service_gate.c)：对照关闭、背压与未认证攻击面

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[测试与故障排查](../11-测试性能与故障排查.md)。
