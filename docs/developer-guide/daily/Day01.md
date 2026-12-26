# Day01｜2026-09-27 周日｜冻结 ArenaServer 架构与仓库骨架

[阅读指南](../00-项目阅读指南.md) · [逐日目录](README.md) · [Day02](Day02.md)

## A. 当天工程目标

**原计划主线：** 画 C4 容器图；建立 CMakePresets、src/tests/docs/bench；定义 Gateway、Auth、Lobby、Match、Room、Storage 边界与统一 PacketHeader

**原计划硬验收：** Debug/Release 都能一键构建；空服务启动、健康检查、CTest 全绿；提交 ADR-001

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

CMake target 是依赖与编译属性的单位，目录不是进程边界。PUBLIC 依赖传播到使用方，PRIVATE 只服务当前实现；Preset 固定编译器、缓存参数与构建目录。C4 容器图中的容器是部署单元，不能把静态库画成已部署服务。

协议头是外部 ABI。C++ struct 受 padding/本机字节序影响，不能直接发送结构体内存。先定义字节偏移，再实现显式编码，语言内存布局与线格式应分离。

## C. 需求拆解

1. 列服务责任：Gateway 管入口和路由，Auth 管凭证，Match 管排队，Room 管单写者模拟，Storage 管持久化，Lobby 管大厅语义。对每项分别标注“库、executable、运行进程”。
2. 从纯基础库开始建 DAG；shared 只能容纳复用基础设施，domain 的状态规则不应依赖 socket。输入源清单，输出可链接 target。
3. 定包头 magic4/length4/type2/requestId4/version1，写正常和错误字节序测试，再让服务使用它。
4. Debug/Release/sanitizer 使用独立 build 目录，先使空 main 链接，后装配配置、信号、listener。
5. ADR 记录选择、替代方案和退出条件；启动失败时验证已经构造的资源按逆序析构。

## D. 核心实现原理

当前根 CMake 设 C++23，并加入 shared、domain、auth、match、room、gateway、tests。ArenaServer 是 Gateway executable；Auth/Match/Room 目前作为库链接，Lobby/Storage 没有根 CMake 引入的运行 target。库能编译不证明独立服务能启动。

Presets 有 gcc15、gcc15-asan、gcc15-tsan，没有命名 Release preset。Release 使用独立 -B build-release；默认 UBSan 仍可能打开，性能报告应记该参数。把所有源塞同一库虽然简单，却无法用编译依赖发现业务直读网络对象的问题；当前 target 边界提供初步约束。

启动要先校验配置，建立 runtime，再装业务依赖，最后开放 listener；关闭逆序解除依赖。必需依赖尚未可用便开放监听会出现“可连接但无法服务”的窗口。

## E. 对照当前真实源码

调用链：根 CMakeLists → 服务 target → gateway/app/CMakeLists → main.cpp → backend ITcpServer → start/loop。PacketHeader 当前是15字节线格式，length计7字节metadata加payload，body上限4MiB；网关transport还有更小容量约束。

计划的六服务边界是目标，不代表六进程已部署；健康检查与ADR当日交付需要独立证据。

实际源码节选：[CMakeLists.txt](../../../CMakeLists.txt)，第 6 行起。

```cmake
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# Keep undefined-behavior checks by default. The TSan preset runs
# separately because UBSan vptr probes race inside the installed runtime.
option(ARENA_ENABLE_UBSAN "Enable undefined-behavior sanitizer" ON)

include(FetchContent)
```

实际源码节选：[shared/include/protocol/PacketHeader.hpp](../../../shared/include/protocol/PacketHeader.hpp)，第 26 行起。

```cpp
    static constexpr std::size_t kPrefixSize = kMagicSize +
                                               kLengthSize;
    static constexpr std::size_t kMetadataSize = kTypeSize +
                                                 kRequestIdSize +
                                                 kVersionSize;

    static constexpr std::size_t kHeaderSize = kPrefixSize +
                                               kMetadataSize;
    static constexpr std::uint32_t kMaxPacketSize = 4 * 1024 * 1024;
    static constexpr std::uint8_t kCurrentVersion = 1;
    static constexpr std::uint16_t kEchoRequest = 1;
    static constexpr std::uint16_t kEchoResponse = 2;
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
cmake --list-presets
cmake --preset gcc15
cmake --build --preset gcc15
ctest --preset gcc15
cmake -S . -B build-release -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=/usr/bin/gcc-15 -DCMAKE_CXX_COMPILER=/usr/bin/g++-15
cmake --build build-release -j4
ctest --test-dir build-release --output-on-failure
```

核对编译器和测试数量非零，再解释结果；可链接不能代替协议验证。启动的正常、无效配置、信号退出可检查ApplicationLifecycle测试。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. add_subdirectory(auth)为何不等于启动Auth？
2. 线格式为何不能用sizeof(PacketHeader)发送？
3. domain include Gateway头会破坏什么？
4. listener创建抛异常时哪些资源先释放？

## H. 不依赖 AI 的实践任务

独立画当前部署图与目标图，再设计一个不依赖网络的计算库target。验收：每个“已运行”节点能指出executable与入口；目标节点有标签；基础库不include网关头。只在独立练习目录验证，不修改业务。

## I. 实现状态

- **已实现且有证据：** C++23/CMake骨架、GCC15预置与统一包头。
- **部分实现：** 服务逻辑分层，主要仍是同进程库。
- **无法确认：** 当日ADR-001、六服务健康检查、原始Debug/Release全绿。
- **待验收：** 独立Release产物、干净环境与健康契约。

### 原计划阅读与个人训练边界

原理阅读：[CMake Presets](https://cmake.org/cmake/help/latest/manual/cmake-presets.7.html)：target、preset、依赖方向；[C4 Model](https://c4model.com/diagrams)：容器/组件视图

成熟源码阅读：[Envoy server.cc](https://github.com/envoyproxy/envoy/blob/main/source/server/server.cc)：只追 listener、dispatcher、admin 的启动顺序并画 1 张图

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[构建系统](../02-工程目录与构建系统.md)。
