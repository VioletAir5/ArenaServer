# Day28｜2026-10-31 周六｜Transactional outbox 与幂等消费者

[Day27](Day27.md) · [逐日目录](README.md) · [Day29](Day29.md)

## A. 当天工程目标

**原计划主线：** 结算事务同写 ledger+outbox；publisher 至少一次；consumer 按 event id 去重

**原计划硬验收：** 重复投递 100 次资产只变一次；崩溃点测试覆盖 commit 前后

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

Transactional outbox把业务写和待发布事件放同一数据库事务，解决“业务commit成功但消息未发”的双写窗口。发布可重复，consumer必须幂等；传输至少一次不等于端到端副作用恰好一次。[Debezium outbox说明](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html)。

event_id是事件身份，settlement_id是业务幂等身份，两者范围应明确；重发不能重新生成event_id。

## C. 需求拆解

**待实现方案：先保证账务，再接消息。**
1. 结算command含settlement_id/match_id/result_version/payload_hash/rewards；事务中claim settlement、变inventory、写ledger与outbox，全部commit或全部回滚。
2. outbox行保存event_id/aggregate_id/type/version/payload/available_at/attempts/claim_owner/claim_until/published_at；payload有版本和大小限额。
3. publisher用短事务领取一批（例如FOR UPDATE SKIP LOCKED并写租约），解锁后发送，确认后条件标published；崩溃租约到期可重领。
4. consumer事务先插processed(consumer_id,event_id)唯一键，只有首次成功才改派生状态，两者同commit，之后再ack。
5. permanent错误进可观察DLQ/人工处理，重试有上限与jitter；按aggregate排序要求另有sequence校验，不能假定多publisher全局有序。
6. 关闭先停领取、完成/释放已领批次；网络callback只持worker状态/弱owner，不形成Publisher↔任务强引用环。

## D. 核心实现原理

教学事务边界：

```sql
-- 候选结构与SQL，不是现有migration。
BEGIN;
-- claim settlement_id，若已存在检查payload_hash并返回原结果
-- update inventory; insert ledger;
-- insert outbox(event_id, aggregate_id, schema_version, payload)
COMMIT;
-- publisher发送在事务外；可能重发同一个event_id
```

publisher发送成功后崩溃、尚未来得及标published，恢复会重复，这是正确的至少一次行为。consumer若先ack后commit，崩溃就永久丢事件；若去重记录和副作用分事务，则可能记录已处理但副作用未发生，或反之重复。唯一约束是并发去重最终裁决，先SELECT不存在再INSERT不够。

不要把网络publish放持行锁的大事务里等待，慢broker会把DB连接/锁拖满。短领取租约能缩短锁时间，但有租约过期重复发送，必须由consumer幂等承受。替代CDC减少轮询但引入connector/日志保留运维；当前先选哪种尚无实现。

并发consumer插processed时唯一约束冲突会令本事务走明确duplicate路径，实际实现可用ON CONFLICT DO NOTHING RETURNING判断是否获得首次处理权；不能在insert失败后仍继续同一个已失败事务执行资产UPDATE。outbox event_id唯一只能防重复行，不限制重复网络投递，端到端仍靠consumer同事务去重。

## E. 对照当前真实源码

当前Settlement是domain生命周期模型，没有ledger/outbox/publisher/consumer或broker。RoomActor journal是模拟回放日志，不是数据库事务日志，也不能拿它证明业务结算持久性。

实际源码节选：[domain/include/arena/domain/Settlement.h](../../../domain/include/arena/domain/Settlement.h)，第 21 行起。

```cpp
    enum class Event : std::uint8_t
    {
        BeginApply,
        CommitConfirmed,
        RetryableFailure,
        RetryDue,
        PermanentFailure
    };
    static constexpr State initial = State::Pending;
    static constexpr OwnerService
```

实际源码节选：[services/room/include/room/RoomActor.h](../../../services/room/include/room/RoomActor.h)，第 115 行起。

```cpp
struct TickRecord
{
    /// Contiguous logical step reproduced by this record.
    std::uint64_t tick;
    /// Full authoritative roster sampled for this tick, sorted by
    /// PlayerId.
    std::vector<Member> members;
    /// Canonically sorted attempts; arrival order and timestamps are
    /// excluded.
    std::vector<Input> inputs;
    /// Expected state hash after applying this full cutoff.
    std::uint64_t checksum;
};
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "Lifecycle|RoomActor"
# 当前无outbox/broker/DB fixture，以上仅邻接模型验证
```

待实现后单事件重复100次资产只变一次，1万事件无丢失；commit前/后、publish前/后、ack前/后六点崩溃恢复。双publisher、乱序、poison message覆盖；backlog最终0、P99延迟≤5s，保存eventId三端SQL证据和DLQ样本。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. outbox为什么仍会重复发布？
2. consumer先ack会丢哪种情况？
3. processed和副作用为何同事务？
4. 短领取租约为何仍需要幂等？

## H. 不依赖 AI 的实践任务

独立画六崩溃点结果矩阵，再用内存持久模拟器执行重复/乱序事件。验收每一event_id消费副作用最多一次，已commit事件最终可见，poison不会阻塞全部队列；说明真实DB仍需额外集成验证。

## I. 实现状态

- **尚未实现：** 结算持久事务、outbox、publisher、幂等consumer与DLQ。
- **已实现且有证据：** Settlement纯模型与Room回放日志，不构成持久业务事实。
- **待实现方案：** 本页SQL/领取租约/processed结构。
- **待验收：** 六崩溃点、1万事件、重复100次与延迟门槛。

### 原计划阅读与个人训练边界

原理阅读：[Debezium Outbox Event Router](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html)：原子写、至少一次、消费幂等

成熟源码阅读：[Debezium outbox example](https://github.com/debezium/debezium-examples/tree/main/outbox)：沿 event id 追生产、投递、消费三端

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[业务服务](../09-游戏业务服务架构.md) · [技术债](../14-当前实现状态与技术债.md)。
