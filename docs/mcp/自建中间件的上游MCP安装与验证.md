# 自建中间件的上游 MCP 安装与验证

本工作区从开发机上的 Codex 访问两套环境：本地 Docker，以及通过端口转发访问的 `fn-k8s/develop`。后端继续自建，MCP 服务端使用各上游项目的实现。本文记录 2026-12-04 已验证的安装组合、连接配置和只读验收步骤。Jenkins 与 Kubernetes 是这套环境的运维入口，也列在文中。

## 1. 先确定连接哪套环境

| 服务 | 本地回环端口 | fn-k8s 转发到本机的端口 | MCP 访问的接口 |
|---|---|---|---|
| Redis | 6379、6380 | 16379 | Redis 协议，本次三个连接均选 DB 0 |
| RabbitMQ | 15672 | 25672 | Management HTTP API |
| Elasticsearch | 9200 | 19200 | Elasticsearch HTTP API |
| Nacos | 8848 | 18848 | 以 `/nacos` 为根路径的 v3 Admin API |
| RocketMQ Studio | 18082 | 18083 | Studio Web/API，服务端再访问 NameServer 和 Broker |
| MySQL | 按连接配置 | 13306 | MySQL 协议，远程库使用各自独立的地址 |

从 `case` 仓库根目录运行下列命令。已有转发时可直接检查状态；首次在新机器上使用前，先确认 kubeconfig 指向目标集群。

```bash
kubectl config current-context
./fn-local/forward.sh status
# 单独启动需要的转发，以 Redis 为例
./fn-local/forward.sh start redis
```

本地 Elasticsearch 的 Compose 文件、各 Service 的目标端口和转发恢复方法见 [fn-local 说明](../../fn-local/README.md)。Jenkins 通过 HTTPS 访问，Kubernetes MCP 使用 kubeconfig 直连 API Server。

## 2. 根据实际环境选择并试装 MCP

先确认本地和集群各自的服务版本、开放的 API 和认证方式，再选择上游客户端。Python 包交给 `uv` 解析依赖。候选客户端要用同一套凭据和权限配置分别连接两个环境，通过第 4 节的实际查询后，再用于日常注册。

### Python 客户端

下面用单独的候选目录试装，便于在已有 Codex 注册继续工作的情况下做验证。示例使用本机验证过的 Python 3.13 和 3.12；其他机器按所选上游包的 `Requires-Python` 选择解释器。

```bash
clients="$HOME/.local/share/official-mcp-clients"
install -d -m 700 "$clients"
candidate=$(mktemp -d "$clients/candidate.XXXXXXXX")

uv venv --python 3.13 "$candidate/redis"
uv pip install --python "$candidate/redis/bin/python" redis-mcp-server

uv venv --python 3.13 "$candidate/rabbitmq"
uv pip install --python "$candidate/rabbitmq/bin/python" \
  'git+https://github.com/amazon-mq/mcp-server-rabbitmq.git' 'mcp<2'

uv venv --python 3.13 "$candidate/nacos"
uv pip install --python "$candidate/nacos/bin/python" nacos-mcp-server 'mcp<2'

uv venv --python 3.12 "$candidate/mysql"
uv pip install --python "$candidate/mysql/bin/python" \
  'git+https://github.com/oracle/mcp.git#subdirectory=src/mysql-mcp-server'
```

**RabbitMQ 和 Nacos 为什么有 `mcp<2`？** 2026-12-04 全新环境默认解析到 Python MCP SDK 2.3.0。Amazon MQ 的实现仍导入 `mcp.server.fastmcp`，Nacos 仍调用旧版 `Server.list_tools`，两个进程都在 MCP 握手前失败。仅将 SDK 限在 2 以下，解析到 1.30.0 后，两套环境均通过。这一约束只适用于当前两款客户端；未来上游支持 2.x 后，可移除约束重新验收。[Amazon MQ 实现](https://github.com/amazon-mq/mcp-server-rabbitmq) · [Nacos 实现](https://github.com/nacos-group/nacos-mcp-server)

**让验收真正运行候选版本。** Redis、RabbitMQ、Nacos 使用第 3 节的启动脚本：复制一份现有 `launch.py` 作为候选入口，仅将其中对应的可执行文件改为上面候选环境里的 `redis/bin/redis-mcp-server`、`rabbitmq/bin/python`、`nacos/bin/python` 的**绝对路径**。保留原来的凭据、scope 和两个适配脚本路径。以独立的注册名（如 `redis-verify-fn`）测试，沿用原注册的工具白名单及写入确认设置。MySQL 可直接用候选解释器加载现有配置：

```bash
codex mcp add mysql-verify -- "$candidate/mysql/bin/python" \
  -I "$HOME/.config/official-mysql-mcp/launch.py"
```

该 MySQL 验收入口用于第 4 节的只读 `ping`。Oracle 将这个上游项目定位为概念验证。如需测试写操作，先按第 4 节为验收注册名配置相同的写入确认。验证通过后，可以把正式注册或启动脚本中的可执行路径指向已验证环境并保留该目录，再在新会话中重跑验收。需要移除上例临时注册时执行 `codex mcp remove mysql-verify`。

| 候选客户端 | 本机这次解析到的版本 | 通过的后端查询 |
|---|---|---|
| [Redis 官方 MCP](https://github.com/redis/mcp-redis) | 0.5.1 | 本地两个 Redis 及 fn-k8s 均通过 `dbsize` |
| [Amazon MQ 的 RabbitMQ MCP](https://github.com/amazon-mq/mcp-server-rabbitmq) | 4.0.0，SDK 1.30.0 | 本地 RabbitMQ 3.12.14 和集群 3.9.11 均通过 broker overview |
| [Nacos MCP](https://github.com/nacos-group/nacos-mcp-server) | 0.1.2，SDK 1.30.0 | 本地列 namespace 成功，集群返回指定 namespace 下的 `file` 服务 |
| [Oracle MySQL MCP](https://github.com/oracle/mcp/tree/main/src/mysql-mcp-server) | 1.0.8 | 工具发现包含增删改查；本地连接和集群连接 `infra/fn-k8s-mysql` 执行 `SELECT 1` 均返回 1 |

### 按服务端能力选择的客户端

| 服务 | 如何选择和安装 | 本环境的验收 |
|---|---|---|
| Elasticsearch | 先确认 Elasticsearch/Kibana 的版本与功能。Elastic 为 9.2+ 或 Serverless 提供 Agent Builder MCP；已有 stdio 集成仍可用官方 Docker 客户端。采用 stdio 时，按官方仓库选择镜像标签，执行 `docker pull docker.elastic.co/mcp/elasticsearch:<所选标签>`，将候选启动脚本里的镜像引用改成同一标签或其摘要，再连接 Docker Desktop 宿主机端口。Elastic 已将这个 stdio 项目标为弃用。[Elastic 维护状态与接入说明](https://github.com/elastic/mcp-server-elasticsearch) | 现用 stdio 客户端在本地与 fn-k8s 均成功执行 `list_indices` |
| RocketMQ | 根据 **Studio 服务端**选择支持其实例认证和 MCP API 的 `rmqctl`，同时匹配宿主机系统和 CPU。本项目部署的是已指定的 Studio 3.1.0，配套 `rmqctl` 可从对应发布版本安装，或在其 `rmqctl/` 目录用 go.mod 要求的工具链执行 `go build -o "$HOME/.local/bin/rmqctl" .`（先创建输出目录）。本地服务端入口是 `bash scripts/rocketmq/local.sh dashboard`（在包含该脚本的部署仓库根目录运行），集群清单在 `fn-devops/k8s/k8s-service-base/rocketmq-dashboard-pod.yaml`。[Apache 发布页](https://github.com/apache/rocketmq-dashboard/releases) · [当前 Studio 的 rmqctl 文档](https://github.com/apache/rocketmq-dashboard/blob/v3.1.0/rmqctl/README_zh.md) | 本地和集群都返回 `BROKER_ADMIN` 能力，并查询到 `broker-a` |
| Jenkins | 在“系统管理 → 插件管理”选取当前控制器核心和依赖插件能加载的 MCP Server 插件。出现 `Update required` 时按日志核对具体依赖，按需升级并重启控制器。插件加载后使用 `<Jenkins根URL>/mcp-server/mcp` 和用户名/API Token 进行 HTTP Basic 认证。[Jenkins 插件与版本要求](https://plugins.jenkins.io/mcp-server/) | 已部署的插件调用 `getStatus` 返回 `COMPLETED` |
| Kubernetes | 从 containers 项目的发布页选支持所需工具集并匹配宿主机 OS/CPU 的二进制，核对校验和，安装到 `$clients/kubernetes/kubernetes-mcp-server`。通过 `--version` 记录客户端版本，然后使用目标 kubeconfig 核验 API/RBAC。本机现用 macOS arm64 客户端 v0.1.3。[上游发布页](https://github.com/containers/kubernetes-mcp-server/releases) | fn-k8s 查询 `develop` namespace 返回 `Active` |

## 3. 导入连接并注册到 Codex

本机有两层配置。上游包提供 MCP 工具，用户目录中的启动脚本负责把已有连接转换成上游参数，并保留本环境的权限约束。**新机器需要一并恢复这些启动脚本和私有配置**；仅安装上一节的包不能还原本机注册。恢复时使用目标机器的绝对路径，密码、API Key、Token、带证书的 kubeconfig 单独存放在用户目录。

| 入口 | 配置来源和启动要点 |
|---|---|
| Redis | `~/.config/infra-mcp/profiles.json` 的 `profiles.redis`。启动脚本传 `--host --port --db`，用户名按需传入，私有密码文件的内容通过 `REDIS_PWD` 交给进程。现有 Codex 注册对写工具单独配置确认。 |
| RabbitMQ | 同文件的 `profiles.rabbitmq`。使用 Management URL、用户名、密码文件和 vhost。恢复 `rabbit_entry.py`，它对管理读取限定 vhost `/`，本次验收使用 broker overview。 |
| Elasticsearch | 同文件的 `profiles.elasticsearch`。本地使用限定 `test-*` 的 API Key（`$clients/es-local.key`），集群使用其连接账号。容器内的 `ES_URL` 使用 `host.docker.internal` 加**宿主机端口**；验收时两端均查询 `test-*`。 |
| Nacos | 同文件的 `profiles.nacos`。恢复 `nacos_entry.py`，其使用用户名和密码文件登录、续取 access token，并限制集群侧可访问的 namespace。本地可列 namespace；集群使用获准的 namespace、group 和服务名。 |
| RocketMQ | 恢复 `$clients/launch-rmqctl.py` 和 `~/.config/rocketmq-studio/{local,fn-k8s}/` 中各自的 `rmqctl.yaml`、私有 `server.env`。在对应 Studio 的实例列表中确认实例 ID，并与启动器传入的 `--instance-id` 对齐。当前集群实例为 `fn-k8s`。启动器读取实例签名密钥，以 `rmqctl --config … --context … --instance-id … mcp stdio` 启动。网页登录使用独立的管理员口令。 |
| Kubernetes | 恢复 `$clients/kubernetes/server.toml` 和专用的 `fn-k8s.kubeconfig`，配置中的 kubeconfig 路径使用绝对路径。当前只配置 fn-k8s，工具集为 `core`、`helm`，按已有选择使用管理员权限。验收只列一个 namespace。 |
| Jenkins | 注册名 `jenkins-official`，URL 和认证头配置在私有 Codex 配置中。新机器使用有相应 Jenkins 权限的账号签发 API Token。 |
| MySQL | 从 `~/.config/infra-mcp/profiles.json` 的 `profiles.mysql` 和 `~/.codex/skills/readonly-mysql/profiles.json` 的 `profiles` 导入。官方配置位于 `~/.config/official-mysql-mcp/`，见下方字段映射。 |

四个通用服务使用 `$clients/launch.py <服务> <连接名>`。Codex 中每个环境有独立注册，注册名见第 4 节。换机时可从私有客户端配置迁移对应的 `[mcp_servers.<名称>]` 段，连同 `enabled_tools` 和各工具的 `approval_mode` 一起恢复。以下为新建**只读验收入口**的 TOML 示例；将占位路径换成第 2 节候选启动脚本的实际绝对路径。

```toml
[mcp_servers.redis-verify-fn]
command = "/绝对路径/候选启动脚本/launch.py"
args = ["redis", "fn-k8s-redis"]
enabled_tools = ["dbsize"]
```

其他三个入口的注册示例（已注册的机器可直接验收）：

```bash
clients="$HOME/.local/share/official-mcp-clients"
codex mcp add kubernetes-fn-k8s -- \
  "$clients/kubernetes/kubernetes-mcp-server" --config "$clients/kubernetes/server.toml"
for context in local fn-k8s; do
  codex mcp add "rocketmq-studio-$context" -- \
    "$(command -v python3)" -I "$clients/launch-rmqctl.py" "$context"
done
```

Jenkins 可在私有 Codex TOML 中配置下列内容。示例通过环境变量提供认证头，启动 Codex 的进程要能读取它；其值为 `Basic ` 加 `用户名:API Token` 的 Base64 编码。将示例地址替换为实际 Jenkins 根地址，保留可能存在的路径前缀。

```toml
[mcp_servers.jenkins-official]
url = "https://jenkins.example.invalid/mcp-server/mcp"
env_http_headers = { Authorization = "JENKINS_MCP_AUTHORIZATION" }
```

**MySQL 导入字段**

| 旧配置 | Oracle 配置及处理 |
|---|---|
| 来源、连接名 | `connections.json` 的 `server_infos` 以 `infra/<原名>` 或 `readonly/<原名>` 为键。不同来源的同名连接通过前缀区分。 |
| `host`、`port`、`username` 或 `user`、`database` | 分别映射为 `host`、`port`、`user`、`database`。原来未选择默认库的连接保留空库名。 |
| `password_file`、TLS、超时 | 官方条目用 `password_env` 引用环境变量；`credential-references.json` 保存密码文件路径与传输选项。`launch.py` 在启动时读取私有文件，设置 `MYSQL_MCP_CONFIG`，对原先要求 TLS 的连接开启证书和主机名校验。 |
| 旧工具的 SQL 权限 | 两个来源的连接都开放表级增删改查；`readonly/` 是导入来源标签。可操作的库、表和行由当前数据库账号授权决定。写操作按 Codex 工具配置逐次确认。 |

恢复好上述三个 MySQL 用户文件后，新机器可把已验收的候选解释器注册为正式入口（在第 2 节设置了 `candidate` 的同一终端执行）：

```bash
codex mcp add mysql-official -- \
  "$candidate/mysql/bin/python" \
  -I "$HOME/.config/official-mysql-mcp/launch.py"
codex mcp list
```

## 4. 在 MCP 客户端做验收

### 在 DeepSeek Harness（DSH）扫描和安装

先按第 2、3 节在同一台开发机安装上游程序、恢复私有连接并注册到 Codex。启动一次 DSH Desktop 以创建 `desktop` profile。从本仓库根目录运行：

```sh
uv run --no-project --python '>=3.11' --with PyYAML python tools/dsh-mcp/install.py
uv run --no-project --python '>=3.11' --with PyYAML python tools/dsh-mcp/install.py --apply
```

第一条只扫描并列出名称。第二条把启用的连接注册到 DSH 内置 MCP 管理器，同时迁移同名的旧客户端条目。已有 Python 3.11+ 和 PyYAML 时也可以直接用该 Python 运行脚本。默认读取 `~/.codex/config.toml`，写入 `~/.dsh/profiles/desktop/`。自定义目录使用 `CODEX_HOME`、`DSH_HOME`，其他已有 profile 可用 `--profile <名称>`。本机配置包含连接参数和认证信息，应保存在用户私有目录。

重新打开对应的 DSH profile，在 MCP 管理界面查看各服务的连接状态和发现的工具。安装范围包括下表的 14 个中间件及运维入口，以及已配置的 4 个阿里云入口。DSH 使用以下短名，其他服务沿用 Codex 注册名：

| Codex 注册名 | DSH 名称 |
|---|---|
| `elasticsearch-official-local-elasticsearch` | `es-local-elasticsearch` |
| `elasticsearch-official-fn-k8s-elasticsearch` | `es-fn-k8s-elasticsearch` |
| `rabbitmq-official-fn-k8s-rabbitmq` | `rabbitmq-fn-k8s-rabbitmq` |

在 DSH 新会话中输入“调用 `mysql-official` 的 `ping`，连接 ID 是 `infra/fn-k8s-mysql`，显示实际结果”，检查返回的行是否为 `[[1]]`。再让 DSH 调用 `redis-official-local` 的 `dbsize` 检查本地连接。其余入口按下表逐项验证。脚本同步工具允许列表、禁用列表及逐次确认策略；MySQL 写入权限仍取决于具体连接的数据库账号。Codex 注册或策略变化后，再次扫描并执行 `--apply`。

2026-12-04 从本机 Desktop 配置启动 DSH 管理器验收，18 个入口均显示 `connected` 并列出工具。实调通过的有集群 MySQL 的 `ping`、本地 MySQL 的 `select_rows`、本地 Redis 的 `dbsize`、本地 RocketMQ 的实例能力和 Broker 查询，以及阿里云 SLS 的项目列表。MySQL 共发现 7 个工具，写入确认策略也已验证。

### 验证上游 MCP 入口

Codex 和 DSH 均只验收已安装的上游 MCP。每个注册入口执行一次能访问目标后端的只读调用；同时部署在本地和集群的服务分别验证。新开 Codex 会话，指定下表中的注册名、工具和参数。例如：“调用 `mysql-official` 的 `ping`，参数为 `{"connection_id":"infra/fn-k8s-mysql"}`，返回查询结果。” `codex mcp list` 只能核对注册；以下调用会实际访问后端。Redis 返回 0、ES 返回空索引列表均是有效结果。

| 服务与 Codex 注册名 | 只读调用 | 本次观测或通过条件 |
|---|---|---|
| Redis：`redis-official-local`、`redis-official-local-dev`、`redis-official-fn-k8s-redis` | 三个入口各调用 `dbsize {}` | 三个入口均返回非负整数 |
| RabbitMQ：`rabbitmq-official-local`、`rabbitmq-official-fn-k8s-rabbitmq` | `rabbitmq_broker_get_overview {}` | 分别返回 Broker 版本 3.12.14、3.9.11 |
| ES：`elasticsearch-official-local-elasticsearch`、`elasticsearch-official-fn-k8s-elasticsearch` | `list_indices {"index_pattern":"test-*"}` | 两端都成功返回 0 个匹配索引 |
| Nacos：`nacos-official-local` | `list_namespaces {}` | 返回 `code=0`，包含 `public` |
| Nacos：`nacos-official-fn-k8s-nacos` | `get_service {"namespaceId":"<已授权的 namespace ID>","groupName":"DEFAULT_GROUP","serviceName":"file"}` | 返回 `code=0` 和服务名 `file`。namespace ID 从集群连接的 `scope.namespaces` 取值 |
| RocketMQ：`rocketmq-studio-local`、`rocketmq-studio-fn-k8s` | 对各自实例先调用 `rmq.instance.capabilities`（参数 `instanceId`），确认包含 `BROKER_ADMIN` 后调用 `rmq.broker.list`（参数 `clusterName`） | 本地和集群均返回 `broker-a`。本地参数取自 Studio 的实例列表和集群列表，集群侧使用 `fn-k8s / DefaultCluster` |
| Kubernetes：`kubernetes-fn-k8s` | `namespaces_list {"fieldSelector":"metadata.name=develop","limit":1}` | 返回 `develop`，状态 `Active` |
| Jenkins：`jenkins-official` | `getStatus {}` | 返回 `COMPLETED` 和控制器状态 |
| MySQL：`mysql-official` | 分别用 `infra/local-dev` 和 `infra/fn-k8s-mysql` 作为 `connection_id` 调用 `ping` | 本地和集群均返回 `[[1]]`，记为一个官方 MCP 入口通过 |

2026-12-04 通过 Codex 实测，上表 14 个上游 MCP 入口的只读调用全部通过。另有 4 个阿里云官方入口通过了各自的列表查询。调用参数见[阿里云 MCP 安装与验收](./阿里云-MCP-安装与验收.md#验证四个阿里云官方-mcp-入口)。

**MySQL 增删改查验收**。注册名为 `mysql-official`。本机启动器在 Oracle MCP 上发布下列四个参数化工具，同时保留 `ping`、`readonly_columns`、`readonly_query`；后两项沿用原有生产只读查询配置。新会话中应能发现全部七个工具。

| 操作 | 工具 | 参数和返回值 |
|---|---|---|
| 查 | `select_rows` | 指定 `connection_id`、`table`，可传 `database`、`columns`、等值条件 `where` 和 `limit`。检查返回的列名、行和截断标记。 |
| 增 | `insert_row` | `values` 指定新行的列和值。返回 `affected_rows`，有自增主键时还会返回 `last_insert_id`。 |
| 改 | `update_rows` | `values` 指定新值，`where` 指定非空等值条件。匹配多行时会修改多行。 |
| 删 | `delete_rows` | `where` 指定非空等值条件。匹配多行时会删除多行。 |

四项操作均可显式指定 `database`，省略时使用连接默认库。写入示例统一使用有测试表的本地连接，按主键筛选。先插入一条标记记录，再修改、查询、删除，最后用相同条件查询应返回空行集。此前已通过 `mysql-official` 在两个本地连接完成上述流程，并清理了测试表。生产库写权限以数据库实际授权为准。

换机恢复时，将以下段落与 `mysql-official` 注册一起导入 Codex 私有 TOML：

```toml
[mcp_servers.mysql-official.tools.insert_row]
approval_mode = "prompt"

[mcp_servers.mysql-official.tools.update_rows]
approval_mode = "prompt"

[mcp_servers.mysql-official.tools.delete_rows]
approval_mode = "prompt"
```

## 5. 从失败结果定位问题

- **客户端没有列出工具**：核对目标注册的可执行文件、绝对路径、启动参数及工具白名单。stdio 进程会等待 MCP 客户端握手，在终端直接启动时可能没有输出。
- **只有集群连接失败**：先运行 `./fn-local/forward.sh status`，再检查对应 Service、专用 kubeconfig 与 API Server 的连接。确认目标端口后重跑同一个 MCP 工具。
- **MySQL 2005 / 2003**：2005 先从开发机核对主机名和 DNS；2003 先核对目标端口、网络路径、VPN 或访问白名单。恢复后重新执行 `ping`，以返回 `1` 为准。
- **401 / 403 或超出范围**：核对 Jenkins API Token、Nacos namespace、RabbitMQ vhost 或 ES API Key 的索引范围。私有凭据轮换后重新启动对应 MCP，让它重新读取凭据。
- **RocketMQ 的 Broker 可读，但监控面板提示 Prometheus URL 未配置**：这是 Studio 的指标数据源配置。Broker 的 MCP 验收与监控面板分别记录，后者需单独验证 Prometheus 查询。
- **本地 RocketMQ 的 MCP 返回 403**：检查 18082 的控制台是否为 Studio。运行 `bash scripts/rocketmq/local.sh dashboard` 前，先核对部署仓库当前分支的 Compose 清单。Studio 3.1.0 配置包含 `studio-server` 和 Nginx 控制台代理。仍使用 Dashboard 2.1.0 的分支会把端口切回旧控制台。本机切回 Studio 后，DSH 已查询到本地集群的 `broker-a`。
