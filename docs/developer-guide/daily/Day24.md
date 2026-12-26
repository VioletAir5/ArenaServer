# Day24｜2026-10-27 周二｜事务隔离、锁与重试

[Day23](Day23.md) · [逐日目录](README.md) · [Day25](Day25.md)

## A. 当天工程目标

**原计划主线：** 实现资产转移并发测试；处理 serialization/deadlock；写 retry budget

**原计划硬验收：** 100 并发转账资产守恒；失败可分类；重试有上限和 jitter

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

MVCC让读取看到版本，不自动防所有业务异常。锁住要更新的行可序列化冲突写，统一锁顺序减少死锁。Serializable仍可能要求应用重试整个事务；Read Committed每语句快照不同，先读后写不能假设无人修改。[PostgreSQL隔离级别](https://www.postgresql.org/docs/current/transaction-iso.html)。

重试分“已明确回滚”与“提交结果未知”：后者可能已成功，不能盲再扣款。幂等operation_id把重试变成取同一结果。

## C. 需求拆解

**待实现方案：资产转移由Storage owner完成。**
1. TransferCommand包含operation_id/from/to/asset/amount/payload_hash/deadline；Result含committed/replayed/balance版本或typed error，禁止负amount/同账户/溢出。
2. 一事务先插operation幂等记录，冲突时检查payload_hash并返回原结果；相同key不同参数返回Conflict。
3. 按(player_id,asset_id)升序SELECT FOR UPDATE两行，验证余额足够，再一减一增；写ledger与operation结果同commit。
4. SQLSTATE 40001/40P01候选重试，整个transaction重新建，最多3次（明确总尝试数定义），指数退避+jitter且不超deadline。
5. 连接错误/commit确认丢失返回OutcomeUnknown，按operation_id另查状态；不要自动换key重做。
6. 业务worker执行阻塞SQL，网络owner只接完成；等待池/锁/退避共享原请求剩余预算。

## D. 核心实现原理

教学事务流程，不是现有SQL实现：

```text
BEGIN
  claim operation_id + immutable payload_hash
  lock min(accountA, accountB)
  lock max(accountA, accountB)
  validate amount / sufficient funds / overflow
  debit A; credit B
  append ledger; store operation result
COMMIT
```

没有统一锁顺序时，A→B与B→A互相等；即使排序仍可能与其他事务/索引产生deadlock，因此保留分类重试。retry必须重做所有读写，不能仅重发失败UPDATE；旧读值已失效。退避时释放transaction与pool lease，避免睡眠占连接。

数据库锁与应用mutex不能交叉持有：不能握pool mutex执行query，也不能在DB锁内等待网络owner回调。替代余额乐观version CAS可减少锁等待，但冲突要重读重算；选择依业务争用而非只追最弱/最强隔离。

本页策略是建议，不宣称资产守恒已由当前domain Settlement保证。

重试分类应对照SQLSTATE而非错误文本；40001与40P01的可重试含义、必须重做全部事务逻辑见[PostgreSQL重试说明](https://www.postgresql.org/docs/current/mvcc-serialization-failure-handling.html)。23505可能是永久业务冲突，也可能与生成key竞态有关，不能全部无脑重试。计划面试训练中的MySQL/InnoDB与本日PG工程是两个上下文，不能套用MySQL默认隔离级别、AUTO_INCREMENT或特有锁语义。

## E. 对照当前真实源码

当前没有wallet/ledger/repository/PG事务。OwnedStateMachine的expectedRevision只保护进程内实体状态，不能解决多个进程更新数据库的lost update；RequestDispatcher超时同样不会回滚未来DB事务。

实际源码节选：[shared/include/state/OwnedStateMachine.h](../../../shared/include/state/OwnedStateMachine.h)，第 121 行起。

```cpp
        if (expectedRevision != m_revision)
            return std::unexpected(TransitionError::StaleRevision);
        for (const auto rule : Definition::rules)
        {
            if (rule.from != m_state || rule.event != event)
                continue;
```

实际源码节选：[services/gateway/src/net/RequestDispatcher.cpp](../../../services/gateway/src/net/RequestDispatcher.cpp)，第 112 行起。

```cpp
        if (ConnectionClock::now() >= entry.deadline)
            result = std::unexpected(arena::protocol::ERR_TIMEOUT);
        respond(channel, entry.metadata, std::move(result));
        notifyDrained();
    }
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "Lifecycle|MessageDispatch"
# 数据库并发/SQLSTATE测试尚无可执行target；需要先实现隔离测试fixture
psql --version
```

现有测试不能证明资产守恒。待实现后100并发互转×1000轮，总额恒定无负数；人为反序锁产生deadlock，注入50%序列化失败验证最多3次与jitter；commit前后断链检查OutcomeUnknown。诊断台P99事务≤100ms、失败无部分写须留SQLSTATE分布/等待图。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. revision能否替代DB事务？
2. 为何重试整个事务而非单条SQL？
3. commit后断网为何不能判失败？
4. 退避时为何释放pool lease？

## H. 不依赖 AI 的实践任务

独立写两连接锁交错实验，先稳定复现A→B/B→A，再改统一顺序。验收记录死锁图与SQLSTATE，重试保持同operation_id，相同key不同参数拒绝，前后余额守恒。

## I. 实现状态

- **尚未实现：** DB资产事务、隔离级别选择、SQLSTATE重试与预算。
- **已实现且有证据：** 内存revision与请求deadline，仅作为相邻约束。
- **待实现方案：** TransferCommand/幂等表/OutcomeUnknown是候选契约。
- **待验收：** 100并发×1000轮、P99和故障分类。

### 原计划阅读与个人训练边界

原理阅读：[PostgreSQL Transaction Isolation](https://www.postgresql.org/docs/current/transaction-iso.html)：MVCC、write skew、显式锁与死锁

成熟源码阅读：[PostgreSQL isolation specs](https://github.com/postgres/postgres/tree/master/src/test/isolation/specs)：仿写一个 permutation isolation test

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[并发调度](../10-并发调度与线程安全.md) · [技术债](../14-当前实现状态与技术债.md)。
