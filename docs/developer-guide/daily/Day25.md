# Day25｜2026-10-28 周三｜libpqxx Repository 与连接池

[Day24](Day24.md) · [逐日目录](README.md) · [Day26](Day26.md)

## A. 当天工程目标

**原计划主线：** 封装 Account/Match Repository、transaction boundary、池获取超时

**原计划硬验收：** 断库/池满/commit 失败测试可重复；无连接泄漏；业务层不拼 SQL

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

Repository把业务查询契约和SQL细节分开，transaction boundary必须位于完整业务原子操作外层。libpqxx以transaction对象执行SQL；作用域结束未commit会放弃事务，commit异常需区分确定失败与结果不明。[libpqxx事务类](https://libpqxx.readthedocs.io/latest/group__transactions.html)。

连接不是线程安全“共享管道”，一个lease同一时刻交一个worker独占。池限制连接数而非无限吸收请求；acquire也必须deadline和队列界限。

## C. 需求拆解

**以下为待实现候选接口，仓库无这些类：**
1. Pool::tryAcquire(deadline) → expected<ConnectionLease,PoolError>；Lease move-only，析构归还健康连接或丢弃坏连接；pool close拒新获取并唤醒waiters。
2. UnitOfWork拥有lease与transaction，AccountRepository/MatchRepository只借同一transaction；跨repository写由外层一次commit，不能各自commit。
3. Repository参数采用strong IDs/value command和参数化SQL，返回owning DTO，不暴露pqxx::row/field寿命给网络回调。
4. pool mutex只保护idle/active/waiters，解锁后connect/query/commit；坏连接重建要有退避和并发限制。
5. 用固定有界DB worker池运行阻塞操作，完成回ConnectionChannel.poster；上游过期后结果丢弃，但DB已提交不能回滚。
6. stop先拒新任务/取消等待，等在途事务终结再销毁pool；连接资源最后由持有lease的worker归还。

## D. 核心实现原理

推荐嵌套寿命（教学伪代码）：

```cpp
// 候选接口，不是当前仓库代码。
auto lease = pool.tryAcquire(deadline);
if (!lease) return PoolBusy;
UnitOfWork work(std::move(*lease));
auto account = accounts.find(work.transaction(), accountName);
auto result = matches.save(work.transaction(), command);
work.commit(); // DTO在提交结果明确后才交付
```

事务必须先于lease销毁，lease又先于pool最终销毁；pool本身需共享state或有join保证，不能保存指向已析构pool的裸归还函数。归还析构noexcept，连接损坏时关掉并减active，不能因检查网络抛异常。

池满立即或期限内拒绝是保护DB，不是系统失败。替代每请求新建连接简单但握手成本和连接风暴大；PgBouncer可外置池，却不能代替应用任务界限和transaction ownership。当前未选择具体libpqxx版本，实际参数绑定API应按将来锁定版本实现，避免抄过期调用。

连接及其transaction/cursor应视作同一线程安全域，应用负责避免并发冲突；官方未为这些对象提供自动互斥。[libpqxx线程安全](https://libpqxx.readthedocs.io/latest/thread-safety.html)。本页建议独占lease比在每个SQL调用外零散加锁更容易保证完整事务串行。结果集可以是不可变值，但仍建议Repository转换为业务DTO，避免接口泄漏数据库类型与转换异常。

## E. 对照当前真实源码

当前Auth的PasswordAccounts是可接Repository的端口，LoginAuthenticator仅调用find/verify；main仍装Unavailable适配器。Storage README无实现，根CMake未find_package libpqxx；不能给虚构Repository源码链接。

实际源码节选：[services/auth/src/LoginAuthenticator.cpp](../../../services/auth/src/LoginAuthenticator.cpp)，第 29 行起。

```cpp
    auto record = m_accounts->find(account);
    if (!record)
        return std::unexpected(record.error());
    if (record->digest.empty() || record->digest.size() > 4096)
        return std::unexpected(AuthError::Unavailable);
    const auto verified = m_digest->verify(password, record->digest);
    if (!verified)
        return std::unexpected(verified.error());
    if (!*verified)
        return std::unexpected(AuthError::InvalidCredentials);
    return record->playerId;
}
} // namespace service::auth
```

实际源码节选：[services/storage/README.md](../../../services/storage/README.md)，第 5 行起。

```text
This directory is reserved for the storage container in docs/architecture/workspace.dsl. Add its own CMake target, executable, and tests when implementation begins.
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "Auth|ThreadPool"
# 当前无libpqxx/Pool测试target，先确认未来采用的依赖版本
cmake --build --preset gcc15
```

现有Auth/ThreadPool只守邻接契约。待实现池32连接/500并发30分钟：acquire P99≤50ms、池满100%deadline内失败、断库5秒内抑制风暴、结束active=0。acquire/query/commit各抛异常与服务反复构造销毁1000次，保存FD/LSan及SQL计数。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. transaction为何不能比lease活得久？
2. 两个Repository各commit怎样破坏原子性？
3. 为何pool锁内不能connect/query？
4. 上游超时后DB提交是否还可能成功？

## H. 不依赖 AI 的实践任务

独立用FakeConnection实现容量2池，注入acquire/query/commit异常与stop。验收lease move-only、active最终0、等待者被唤醒、stop后不借新连接、归还不触碰已销毁pool。

## I. 实现状态

- **尚未实现：** libpqxx Repository、UnitOfWork、连接池与DB worker装配。
- **已实现且有证据：** PasswordAccounts可替换端口与基础线程池，不等于数据库能力。
- **待实现方案：** 本页接口/伪代码供后续设计。
- **待验收：** 32连接/500并发/30分钟和全部异常资源回收。

### 原计划阅读与个人训练边界

原理阅读：阅读 libpqxx transactions；明确 commit/abort/exception 生命周期

成熟源码阅读：[libpqxx connection.cxx](https://github.com/jtv/libpqxx/blob/master/src/connection.cxx) + [libpqxx transaction_base.cxx](https://github.com/jtv/libpqxx/blob/master/src/transaction_base.cxx)：追连接失效与事务析构路径

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[独立开发](../13-独立功能开发指南.md) · [技术债](../14-当前实现状态与技术债.md)。
