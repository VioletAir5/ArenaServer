# Day32｜2026-11-04 周三｜配置、服务发现与健康状态

[Day31](Day31.md) · [逐日目录](README.md) · [Day33](Day33.md)

## A. 当天工程目标

**原计划主线：** 实现静态发现+原子配置快照；区分 alive/ready；配置校验失败不发布

**原计划硬验收：** 无效配置不影响旧版本；下线节点先 not-ready 再 drain；有版本号

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

不可变配置快照（immutable snapshot）把一组相互关联字段一起发布，避免读者看到新port配旧limit。generation用于识别版本；checksum说明内容，不能只靠文件mtime。alive表示进程基本活着，ready表示可接新请求；draining可仍alive但ready=false。

静态发现也是服务发现：有受版本管理的Endpoint列表、健康/下线语义和选址规则；不是把地址散落常量。

## C. 需求拆解

**待实现方案，当前仅启动环境配置。**
1. Config含version/endpoints/limits/timeouts/auth key reference；解析raw→typed→跨字段校验，构造完整const对象后再发布。
2. std::atomic<std::shared_ptr<const Config>>保存current，读者一次load并在整个请求持snapshot；reload单owner，验证失败保留旧版本。
3. 不可热改的listener port/owner线程数标requiresRestart，动态quota降低规定对现有连接是否追杀，不能只换数值忽略对象已捕获旧值。
4. ServiceDirectory持Endpoint{id,address,generation,ready,draining}快照，选择时拒新分配给not-ready节点，在途Call持原endpoint至终局。
5. health接口分别alive/ready，shutdown先not-ready→传播摘流→拒新请求→drain在途→deadline force stop，配置回滚也是新generation发布。
6. 文件reload若采用watch/HUP，先完整写临时文件再rename，防半写；watch debounce防自触发循环，回调弱持owner，stop撤监听。

## D. 核心实现原理

候选C++23片段（教学伪代码，不是现有Config类）：

```cpp
std::atomic<std::shared_ptr<const Config>> current;
auto candidate = parseAndValidate(bytes); // 失败不碰current
if (candidate)
    current.store(std::make_shared<const Config>(std::move(*candidate)),
                  std::memory_order_release);
auto snapshot = current.load(std::memory_order_acquire);
// 同一请求只读snapshot；不再各字段单独load新版本。
```

atomic shared_ptr保证句柄发布/寿命，Config成员必须不可变；把mutable容器藏const指针里仍可竞态。不能只热换配置指针就以为已有AdmissionController的const Limits自动变；必须区分“未来请求读取新快照”与“活对象策略重建/更新”。

ready=false后到负载均衡摘流有传播时间，服务本地也要拒新业务。下线节点先drain而不是立即销毁连接池，避免在途RPC拿悬空资源。替代每读加shared_mutex可原地更新，但跨字段一致性与读锁开销/阻塞更复杂。

## E. 对照当前真实源码

main目前读取ARENA_* env并校验正数/端口冲突/部分上限，失败return2，属于启动配置。未见原子热快照、服务发现目录或HTTP/gRPC health端点；信号退出不能等同动态ready摘流。ApplicationLifecycle_invalid可验证启动拒绝，不证明reload保持旧版本。

实际源码节选：[services/gateway/app/main.cpp](../../../services/gateway/app/main.cpp)，第 340 行起。

```cpp
        if (protocol == "handshake" && tcpPort == wsPort)
            throw std::invalid_argument(
                "ARENA_TCP_PORT and ARENA_WS_PORT must differ"
            );
        admission = std::make_shared<AdmissionController>(
            AdmissionController::Limits{
                positiveLimit("ARENA_MAX_CONNECTIONS", 1000),
                positiveLimit("ARENA_MAX_CONNECTIONS_PER_IP", 100)
```

实际源码节选：[services/gateway/src/net/AdmissionController.cpp](../../../services/gateway/src/net/AdmissionController.cpp)，第 22 行起。

```cpp
    const Limits limits;
    mutable std::mutex mutex;
    Snapshot counters;
    std::unordered_map<std::uint32_t, std::size_t> perIp;
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "ApplicationLifecycle|AdmissionController|EventLoopThread"
# 当前无health端点与reload命令，不能把curl localhost假定为可用
```

待实现诊断台要求无效配置100%拒且旧快照服务，1万并发读0race；ready=false后1秒摘流、10秒drain、30秒回滚。注入半写/越界/缺字段、1000次reload、自触发callback及摘流并发流量，保存version/checksum/流量时间线与TSan。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. atomic shared_ptr为何不能保护可变Config成员？
2. 为何一个请求只load一次快照？
3. 换quota快照为何不会自动更新现有controller？
4. alive与ready在drain时分别是什么？

## H. 不依赖 AI 的实践任务

独立实现无网络配置发布器，两个字段有不变量low<high；1万读者循环load、reload注入1000份有效/无效输入。验收从不见混合字段，无效版本不发布，旧snapshot直到最后读者放手才析构；再设计ready/drain时序表。

## I. 实现状态

- **部分实现：** 启动env解析、范围/端口校验与无效配置退出测试。
- **尚未实现：** 热配置原子快照、静态发现目录、alive/ready端点与摘流回滚。
- **待实现方案：** Config/Directory/health接口与代码均教学设计。
- **待验收：** 并发读/reload/摘流/回滚量化门槛。

### 原计划阅读与个人训练边界

原理阅读：配置 snapshot、generation、发布/回滚；健康不等于进程存在

成熟源码阅读：[Skynet service_mgr.lua](https://github.com/cloudwu/skynet/blob/master/service/service_mgr.lua)：观察服务启动、查询和失败传播

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[服务间通信](../08-RPC与服务间通信.md) · [独立开发](../13-独立功能开发指南.md)。
