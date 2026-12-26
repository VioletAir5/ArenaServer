# Day30｜2026-11-02 周一｜模块边界与进程拆分 ADR

[Day29](Day29.md) · [逐日目录](README.md) · [Day31](Day31.md)

## A. 当天工程目标

**原计划主线：** 根据依赖图切 Gateway/Auth/Lobby/Room/Storage；定义 API 与数据 owner

**原计划硬验收：** 禁止跨服务直读表；每个接口有 timeout/error/idempotency 字段；ADR-003

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

逻辑模块边界、编译target边界与进程边界是三件事。拆进程增加序列化、网络失败、时钟与部署成本；不能把函数调用改RPC后仍假设共享事务。数据owner负责最终校验与变更，其他服务拿DTO或调用API，不跨服务直读表。

## C. 需求拆解

**以下为拆分待实现方案。**
1. 从真实include/target/runtime调用图找owner：Gateway物理连接，Auth凭证/授权权威，Lobby presence/party，Match ticket，Room actor，Storage账务/持久事实。
2. 对每跨边界接口列request/response、owner、deadline、error、idempotency key、取消/结果未知语义；只传值和ID，不传shared_ptr/回调/裸fd。
3. 先抽in-process端口适配器并写契约测试，保持当前功能；再引入RPC adapter，用同一契约套件比较。
4. 同步链限制深度，事件用于可最终一致的派生更新；资产事务留Storage，不让Gateway拼SQL。
5. CMake/include边界lint检服务实现互依赖与shared反向依赖，运行依赖图检查同步环；图无环不等于数据无隐式耦合。
6. ADR-003列分步迁移/回滚/兼容窗口与退出标准；每一步可独立部署后才切流。

## D. 核心实现原理

当前库依赖示意：

```mermaid
flowchart LR
  App[ArenaServer进程] --> Gateway[arena_gateway]
  Gateway --> Auth[arena_auth]
  Gateway --> Match[arena_match]
  Gateway --> Room[arena_room]
  Gateway --> Shared[arena_shared]
  Storage[Storage占位]
  Lobby[Lobby占位]
```

Gateway当前直接持OnlineRegistry/MatchmakingService/RoomService，服务库虽拆target仍同进程。OnlineRegistry把presence与授权绑定在一个锁权威，拆Auth/Lobby时不能各维护半份互不一致状态；需明确租约/epoch owner与原子变更协议。

共享proto可作为契约，shared不能变业务杂物箱。比如MessageRegistry是Gateway请求机制，不因被两个服务用就直接搬shared；先辨语义是否真通用。替代“先部署六进程再补一致性”会同时扩大故障面与未定义行为，建议先接口缝再进程。

## E. 对照当前真实源码

实际arena_gateway PUBLIC链接arena_auth/arena_match/arena_room，ArenaServer仅链接arena_gateway；Lobby/Storage README明确无实现。文档架构图中的未来容器不能当当前运行图。

实际源码节选：[services/gateway/CMakeLists.txt](../../../services/gateway/CMakeLists.txt)，第 12 行起。

```cmake
target_link_libraries(arena_gateway PUBLIC
    arena_shared
    arena_auth
    arena_match
    arena_room
    Boost::boost
    Threads::Threads
    spdlog::spdlog
)

```

实际源码节选：[services/lobby/README.md](../../../services/lobby/README.md)，第 3 行起。

```text
Target components: PresenceManager, FriendManager, PartyManager, ChatHandler. No implementation exists yet.

This directory is reserved for the lobby container in docs/architecture/workspace.dsl. Add its own CMake target, executable, and tests when implementation begins.
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
cmake --graphviz=/tmp/arena-day30-deps.dot build
ctest --test-dir build --output-on-failure -R "ApplicationLifecycle|OnlineProtocol|MatchmakingService|RoomService"
```

生成编译target图只覆盖编译依赖，不能当RPC或数据流全图。待实现边界lint/契约后诊断台要求SCC=0、100%API声明owner/deadline/error/idempotency；故意跨服务include/直读表/同步环必须被门禁检出，当前无该自动门禁。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 为何库拆分不等于进程拆分？
2. Auth/Lobby拆开会影响哪个原子权威？
3. RPC DTO为何不能带shared_ptr？
4. CMake DAG为何不能证明运行无环？

## H. 不依赖 AI 的实践任务

独立为Match allocation画端口契约与错误表，比较本地adapter和未来RPC adapter。验收每个超时/取消/重复调用都有可观测终局，服务实现头不泄漏到调用者，旧版本契约兼容窗口明确。

## I. 实现状态

- **部分实现：** Auth/Match/Room编译库和Gateway Host分层已有。
- **尚未实现：** 六服务独立进程、数据owner契约、边界lint和ADR-003完整落地。
- **待实现方案：** 本页拆分步骤与API门禁。
- **待验收：** 运行SCC/跨服务直表检查与故障域演示。

### 原计划阅读与个人训练边界

原理阅读：康威边界、数据所有权、同步/异步调用取舍；[C4 Model](https://c4model.com/diagrams)

成熟源码阅读：[Envoy cluster_manager_impl.cc](https://github.com/envoyproxy/envoy/blob/main/source/common/upstream/cluster_manager_impl.cc)：只看 host set、pool、节点移除 draining

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[整体架构](../01-整体架构与设计决策.md) · [服务间通信](../08-RPC与服务间通信.md)。
