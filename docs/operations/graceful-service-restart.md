# 多进程服务正常重启 runbook

生产启动器为每个角色保存独立的进程和就绪探针。单个子进程正常退出后，supervisor 按退避和全局重启预算替换该角色。Storage 在本验收中一直运行，到对局结束后继续使用同一个 PostgreSQL 写入结算、奖励和 outbox。

## 运行正常验收

准备包含项目 Storage 依赖的 Python 环境和本地 PostgreSQL 工具。以下命令从仓库根目录执行。若工具未加入系统安装位置，可以在配置时提供 `ARENA_POSTGRES_BIN` 和 `ARENA_POSTGRES_SHARE`。

```sh
cmake -S . -B build -DARENA_ENABLE_POSTGRES_TESTS=ON -DARENA_POSTGRES_TEST_PYTHON=/path/to/venv/bin/python
cmake --build build --target ArenaAuth ArenaRoom ArenaLobby ArenaServer
ctest --test-dir build --output-on-failure -R '^SupervisedPlannedRestartAcceptance$'
```

测试使用临时私有数据库和本机端口，并启动真实的 Storage、Auth、两个 Room worker、Lobby 和 Gateway。两个客户端分别通过 TCP 和 WebSocket 进入同一局。测试先轮换 Auth、Lobby、Gateway 和旁路 Room，最后轮换当前承载该局的 Room worker。发送 `SIGTERM` 前，测试用 pidfd 固定进程身份，并核对父进程和启动时间。

## 读取报告

报告位于构建目录下的 `tests/lobby/supervised-planned-restart-report.json`。同目录的 `supervised-planned-restart-report-logs/` 保存 supervisor 生命周期和每一代服务的日志。

- `planned_restarts` 记录旧 PID、新 PID、旧进程退出码、替代进程就绪时间和业务恢复时间。业务恢复从发送停机信号计时，直到两个客户端恢复相同 session 和房间，收到新输入以及重复输入的处理结果。每个角色的业务恢复时限为 10 秒。
- 活动 Room worker 的记录包含新旧 owner epoch。旧 epoch 通过 Lobby 的迁移控制 RPC 验证，期望在发出停机信号后 30 秒内返回冲突。规范路由必须指向已通过真实 RPC 识别的 worker。
- `settlement`、`assets_consistent` 和 `settlement_outbox_unique` 分别记录 PostgreSQL 结算、两位玩家各一次奖励，以及唯一 outbox。客户端在结算后应解除房间绑定。
- `restart_budget_peak` 记录 supervisor 的 60 秒滚动窗口中已接纳的重启次数。五次轮换都应各替换一个角色，其他进程 PID 保持一致。
- `stop_counters` 和 `graceful_stop_generations` 验证已结束的角色释放 RPC、WAL、连接池和工作队列。报告同时记录私有数据库清理结果和父进程 FD 数。

恢复失败时，先定位最后一条 `started`、`unexpected_exit` 或 `recovered` 事件。子进程就绪后仍需等 Gateway 看到依赖恢复。Room 的规范 owner 来自 Lobby 的路由状态，进程日志可用于核对物理 worker。结算以 PostgreSQL 确认的结果、奖励和 outbox 为准。

这套流程测量计划内停机。Day36 的强杀恢复及随机重启矩阵需要独立的故障验收证据。
