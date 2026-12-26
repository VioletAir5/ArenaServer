# Day21｜2026-10-24 周六｜Snapshot、输入日志与确定性重放

[Day20](Day20.md) · [逐日目录](README.md) · [Day22](Day22.md)

## A. 当天工程目标

**原计划主线：** 保存初始快照+ordered inputs；实现 replay tool 和 desync 报告

**原计划硬验收：** 100 场随机对局实时/回放 checksum 全相同；差异能定位到 tick

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

快照必须包含未来输入会用到的完整状态，不仅坐标，还含sequence/最后控制/member fence/tick/incarnation/config。重放需记录每tick完整cutoff，包含空tick与拒绝输入，否则无法解释相同序号冲突。checksum要显式字段序列化，不能hash struct原始内存（padding/端序不稳定）。

## C. 需求拆解

1. Snapshot按PlayerId规范排序，整数坐标、last sequence/control与membership齐全；checksumVersion=1。
2. TickRecord保存连续tick、当tick完整roster、规范inputs、预期checksum；historyTicks默认200限制日志。
3. 滚动时把被淘汰首条after snapshot作为新checkpoint，再弹记录，使剩余日志自包含。
4. replay先验config/checkpoint/hash/连续tick/roster/输入排序与规模，再重建Actor并逐条step比较。
5. **待实现方案：** 持久日志schema应保存formatVersion/checksumVersion/config/checkpoint/records及完整性校验；离线CLI输出首差tick与规范state diff，截断文件报InvalidLog，不静默恢复。

## D. 核心实现原理

RoomActor按显式little-endian整数做FNV-1a64，排除wall clock、对象地址、unordered_map迭代与未初始化padding。FNV适合检测desync，不是防恶意篡改的密码学签名；安全归档需额外完整性机制。当前无随机模拟，未来RNG必须把seed和生成器状态入快照。

step先在working上算，准备result、JournalEntry、滚动checkpoint的可能分配，再push日志与noexcept move提交。这样bad_alloc不能产生“状态更新但日志缺一条”的半提交。重放逐tick验hash能定位第一不一致，但当前ReplayError只给InvalidLog/ChecksumMismatch，没有首差tick/state diff。

输入到达顺序改变但同一cutoff可规范化得到同结果；输入跨tick移动则应发现不同。替代只保存成功输入会丢冲突上下文，重放可能错误接受原本应拒绝的控制。

### 日志完整性与首次差异

单看最终checksum不足以定位错误，还可能因状态后来碰巧收敛掩盖中间差异；每个tick都应比较。当前replay遇首个checksum不符就返回ChecksumMismatch，但没有附tick。候选诊断扩展应返回结构{error,recordIndex,tick,expected,actual,canonicalDiff}，不能靠日志字符串让调用者解析；保持现有replay纯验证接口也可由外部工具逐prefix定位。

checkpoint中的incarnation、roomId、tick和player/member/last控制全部参与未来hash或输入判定；只导出坐标会把重复控制当新输入。config中positionLimit影响clamp和hash，必须一起保存；historyTicks影响日志窗口但不应悄悄改模拟语义。跨版本工具要先检查checksumVersion，不能拿新算法误报旧日志作弊。

RoomActor::replay在调用者线程构造临时Actor，因此重放可以在独立worker，但不能直接在该worker调用活RoomService::replayLog（它要求management owner）。先由owner导出owning ReplayLog副本，再交诊断worker；代价是复制有界日志，收益是模拟owner不被离线分析阻塞。

## E. 对照当前真实源码

实际有RoomActor::replayLog/replay与RoomService::replayLog owner导出，日志在内存有界保留。未见完整独立离线replay executable、文件持久化格式或详细desync报告；不能把replay函数存在等同Day21全目标完成。

实际源码节选：[services/room/src/RoomActor.cpp](../../../services/room/src/RoomActor.cpp)，第 432 行起。

```cpp
    if (state.journal.size() == state.config.historyTicks)
        checkpoint.emplace(state.journal.front().after);
    state.journal.push_back(std::move(entry));
    state.current = std::move(working);
    if (checkpoint)
    {
        state.checkpoint = std::move(*checkpoint);
        state.journal.pop_front();
    }
    return result;
}
```

实际源码节选：[services/room/src/RoomActor.cpp](../../../services/room/src/RoomActor.cpp)，第 504 行起。

```cpp
        auto tick = actor.step(record.members, record.inputs);
        if (tick.snapshot.checksum != record.checksum)
            return std::unexpected(ReplayError::ChecksumMismatch);
        result.checksums.push_back(tick.snapshot.checksum);
        result.snapshot = std::move(tick.snapshot);
    }
    return result;
}

```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "RoomActor|RoomService"
```

用固定seed生成100场×1万输入，实时与回放每tick比较；重排同cutoff、改插入序/时钟不应偏差，跨tick/截断/重复记录/改版本应明确失败。诊断台要求首差tick100%报告、快照后续1万tick和回放≤实时20%，当前详细报告与CLI仍待做。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 快照为何必须含lastDx/lastDy？
2. 空tick与拒绝attempt为何都入日志？
3. 滚动checkpoint怎样保持自包含？
4. FNV hash能否证明日志没被攻击者篡改？

## H. 不依赖 AI 的实践任务

独立写replay诊断wrapper，输入ReplayLog副本，逐前缀重放定位首差tick并输出两份规范PlayerState。验收改第37tick仅报37，日志截断与checksum错误分类不同，不能修改RoomActor让坏日志通过。

## I. 实现状态

- **已实现且有证据：** 有界滚动快照/输入日志、canonical checksum与内存重放。
- **部分实现：** 独立replay工具、持久格式、首差tick/state diff未见。
- **待验收：** 本轮统一套件已通过32个seed×1000tick独立模型/排列/滚动重放属性测试；100场×1万输入、续跑1万tick、20%耗时与详细desync诊断仍待验收。

**本轮已执行的共享证据：** RoomActorPropertyTest.FixedSeedLogsMatchIndependentModelAcrossRosterAndArrivalPermutations，均在 [CTest控制台](../evidence/ctest-console.log) 标记Passed；准确运行范围与两项fd耗尽例外见 [验证记录](../evidence/验证记录.md)。这不改变“本页未单独重跑命令”的说明。

### 原计划阅读与个人训练边界

原理阅读：序列化版本、随机种子、外部输入清单；[Proto3 Guide](https://protobuf.dev/programming-guides/proto3/)

成熟源码阅读：[Nakama runtime_lua_match_core.go](https://github.com/heroiclabs/nakama/blob/master/server/runtime_lua_match_core.go)：列出 match core 中影响确定性的输入/输出边界

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[业务架构](../09-游戏业务服务架构.md) · [测试诊断](../11-测试性能与故障排查.md)。
