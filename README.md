# ArenaServer

ArenaServer 是 Linux 上的多人对战后端。当前业务链路包含密码登录、会话与重连、MMR 匹配、20 Hz 对局、回放和 PostgreSQL 幂等结算。Match 作为模块运行在 Lobby 进程内。两份默认 Room worker 分别计算各自分配的房间。

## 跑一场正常演示

需要 GCC/G++ 15、CMake 3.23+、C++ Boost、Protobuf 编译器及开发库、OpenSSL 3 开发库、spdlog、Python 3.10+ 与 venv，以及可以用普通用户启动的 PostgreSQL 和 Redis 服务端工具。请在 Linux 或 WSL 的 Linux 文件系统内构建。

~~~bash
cmake --preset gcc15-release -B build-demo -DBUILD_TESTING=OFF
cmake --build build-demo --parallel 4 \
    --target ArenaAuth ArenaLobby ArenaRoom ArenaServer

python3 -m venv .cache/demo-venv
.cache/demo-venv/bin/python -m pip install \
    -r services/storage/requirements.txt -r shared/runtime/requirements.txt
.cache/demo-venv/bin/python tests/lobby/V09Soak.py \
    --build-dir build-demo --pg-bin "$(pg_config --bindir)" \
    --redis-bin "$(command -v redis-server)" \
    --output .cache/demo --seconds 30 --matches 1
~~~

演示在独立目录启动临时 PostgreSQL、Redis 和六个 ArenaServer 进程。它使用测试账号走完整对局、正常断开后重连、聊天、结算、资产核对和赛季奖励，结束时回收临时进程。首行 JSON 给出报告路径。同目录的 `matches.csv` 保留对局明细，`samples.jsonl` 保留RPC、tick 和进程资源的采样记录。

单场演示验收使用 `functional_smoke_passed`。正式长跑的 `soak_gates_passed` 对应两小时、至少 1000 场及其性能和资源门槛。

## 启动自己的实例

先在明确指向目标数据库的环境中运行 `python -m services.storage.migrate up`。用 `tools/runtime/RunServices.py --help` 查看启动参数。状态和日志目录由当前用户拥有，权限为 `0700`。需要显式提供 `PGHOST`、`PGPORT`、`PGDATABASE`、`PGUSER`、PostgreSQL 认证，以及互不相同的 `ARENA_STORAGE_AUTH_TOKEN`、`ARENA_STORAGE_LOBBY_TOKEN`、`ARENA_AUTH_TOKEN`、`ARENA_LOBBY_TOKEN`、`ARENA_ROOM_TOKEN` 和 `ARENA_JWT_KEY`。凭据通过运行环境或私有挂载传入。

| 进程 | 默认业务端口 | 默认控制端口 | 持有状态 |
| --- | --- | --- | --- |
| Gateway | TCP 8888、WS 8889 | 18888 | 连接、请求生命周期和被动会话视图 |
| Lobby | 7102 | 17102 | 会话、匹配、路由和房间权威日志 |
| Auth | 7101 | 17101 | 凭据验证、身份签发 |
| Room-a / Room-b | 7103 / 7104 | 17103 / 17104 | 分配房间的本地工作缓存和有界执行队列 |
| Storage | 7105 | 17105 | 数据库连接池、Repository 和事务 |

控制端口提供 `/health/alive` 和 `/health/ready`。设置 `ARENA_METRICS=1` 可以从同一控制端口读取 `/metrics`。宿主进程默认将 Gateway 业务面绑定到回环地址。

## 容器和 TLS 入口

~~~bash
docker build --target runtime -t arena:local .
docker build --target migrations -t arena-migrations:local .
~~~

迁移镜像接受 `up`、`status`、`down`。使用受保护的运行时环境文件运行迁移和应用镜像。应用镜像使用 UID/GID `10001`。为 `/var/lib/arena/state` 和 `/var/lib/arena/log` 挂载由该用户拥有的 `0700` 持久目录，再启用只读根文件系统。桥接部署可以将容器的 WS `8889` 映射到宿主的 `127.0.0.1:8889`。其余私有 RPC 和控制端口留在容器内。

[入口配置](deploy/nginx/arena.conf) 在 `8443` 提供 TLS，转发 `/ws` 到同宿主的 `127.0.0.1:8889`。将配置与 `tls/fullchain.pem`、`tls/privkey.pem` 放在同一个运行目录，使用 `nginx -p "$NGINX_PREFIX/" -c arena.conf`。通过 supervisor 的 `--gateway-ws-origin` 指定浏览器页面的来源。入口检查升级请求，Gateway 继续限制 WebSocket 消息和队列。`arena-access.jsonl` 保存入口和上游各阶段耗时。

## 本地验证

~~~bash
tools/ci/check.sh all
~~~

命令按 Debug、ASan、TSan、Release 的独立 preset 构建和运行 CTest。ASan 路径加入 60 秒编解码器 smoke，Release 用独立重建比对可执行文件和 RPC 描述符的 SHA-256，匹配后生成 `.cache/ci/arena-linux-<arch>.tar.gz`。`ARENA_FORMAT_BASE` 可指定格式检查的 Git 基线，默认是 `HEAD^`。

[架构提案](docs/architecture/README.md)、[Lobby 持久化与恢复](services/lobby/README.md)、[Room 执行所有权](services/room/README.md)、[Storage 事务](services/storage/README.md) 和 [指标规则](deploy/prometheus/arena.rules.yml) 分别提供各自的实现背景。
