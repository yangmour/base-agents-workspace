# fn-local：从本机穿透到 fn 集群内部服务的本地转发配置

fn 的基础服务（MySQL / Redis / RabbitMQ / Nacos / Elasticsearch）都只部署在 Kubernetes
集群内部（`develop` 命名空间，ClusterIP），本机不能直连。本目录用 `kubectl port-forward`
把它们映射到本机回环端口，再配合 [infra-mcp](../infra-mcp/profiles.json) 里的
`fn-k8s-*` 连接使用。

## 端口映射

| 连接名 | 本机端口 | 集群 Service | 容器端口 |
|---|---|---|---|
| `fn-k8s-mysql` | 127.0.0.1:13306 | `develop/service-mysql` | 3306 |
| `fn-k8s-redis` | 127.0.0.1:16379 | `develop/service-redis` | 6379 |
| `fn-k8s-rabbitmq` | 127.0.0.1:25672 | `develop/service-rabbitmq` | 15672（管理 API） |
| `fn-k8s-nacos` | 127.0.0.1:18848 | `develop/service-nacos` | 8848（Nacos v3 Admin API） |
| `fn-k8s-elasticsearch` | 127.0.0.1:19200 | `develop/service-elasticsearch` | 9200 |
| `rocketmq-studio-fn-k8s` | 127.0.0.1:18083 | `develop/service-rocketmq-dashboard` | 8082（Studio） |

只监听 `127.0.0.1`，不对外暴露；没有账号口令落在本目录。

所有映射都通过 **Kubernetes Service 层**（`kubectl port-forward svc/<service>`）进入集群，
由 Service 的 Endpoints 选到后端 Pod，不直连 Pod IP、不写死业务 Pod 名；Service 后面的
Pod 重建/漂移不影响本地端口。

### 与「Service DNS 直连」的区别

fn 的 Java 服务在集群内用 `service-mysql.develop:3306` 这类 Service DNS 访问；
本机若想直接使用同样写法，需要 KtConnect 隧道处于连接状态（`sudo ktctl connect -n develop`），
让 `service-*.develop` 解析并路由到集群。当前机器上 KtConnect 未连接（`127.0.0.1:10053`
没有 DNS 监听，残留的 `/etc/resolver/kt.*.local` 解析到的是代理的假 IP，TCP 建立后立即被断开），
所以这里采用 port-forward 到 Service 的方式。等 `ktctl connect` 起来后，可以把
`infra-mcp/profiles.json` 里 `fn-k8s-*` 的 `host` 换成 `service-*.develop`、端口换成 3306/6379/15672/8848/9200，
无需改 MCP 侧代码。

## 使用

```bash
cd fn-local

./forward.sh start          # 启动全部转发（会等待端口就绪）
./forward.sh start redis    # 只启动一个
./forward.sh ensure         # 检查并修复异常转发
./forward.sh status         # 查看状态
./forward.sh logs           # 查看各转发日志
./forward.sh restart        # 重启
./forward.sh stop           # 停止全部
```

前置条件：`kubectl` 可用，且 kubeconfig 能访问目标集群。
默认使用 kubectl 当前 context 和 `develop` 命名空间，可用环境变量覆盖：

```bash
FN_KUBECONFIG=~/.kube/config FN_CONTEXT=kubernetes-admin@kubernetes FN_NAMESPACE=develop ./forward.sh start
```

转发守护进程每次断开后等待 2 秒再连接。控制脚本需要 Python 3.9+、`kubectl`、`lsof` 和 `ps`。启动和重启先做限时 API 探测，失败时保留已有进程。唤醒后运行 `./forward.sh ensure` 可校验监听进程和服务协议，单项失败会继续检查其他服务，最后返回非零退出码。状态目录中的文件锁协调手工操作和定时任务。

macOS 在本目录执行 `python3 install-agent.py` 安装当前用户的 LaunchAgent。它记录安装时选定的 context，登录后及每隔 60 秒执行检查，自动恢复转发。`./forward.sh stop [服务名]` 会暂停对应服务的定时恢复，显式执行 `start` 或 `ensure` 可重新启用。查看调度结果用 `launchctl print "gui/$(id -u)/com.xiwen.fn-local.forward"`。卸载时先运行 `launchctl bootout "gui/$(id -u)/com.xiwen.fn-local.forward"`，再移除 `~/Library/LaunchAgents/com.xiwen.fn-local.forward.plist`。

## 账号口令来源

`infra-mcp/.secrets/fn-k8s-*.password`（600，只被 infra-mcp 读取，不提交 Git）。取值来自
[fn-devops](../fn-devops) 的部署清单与集群 Secret：

| 连接 | 来源 |
|---|---|
| `fn-k8s-mysql` | `fn-devops/k8s/k8s-service-base/mysql-pod.yaml` 的 `mysql-creds/root-password` |
| `fn-k8s-redis` | `fn-devops/k8s/k8s-service-base/redis-pod.yaml` 的 `redis-creds/redis-password` |
| `fn-k8s-rabbitmq` | `fn-devops/k8s/k8s-service-base/rabbitmq-pod.yaml` 的 `RABBITMQ_DEFAULT_USER/PASS` |
| `fn-k8s-nacos` | 集群 Secret `develop/nacos-client-credentials` |
| `fn-k8s-elasticsearch` | `fn-devops/k8s/k8s-service-base/elasticsearch-pod.yaml` 的 `elasticsearch-bootstrap/ELASTIC_PASSWORD` |
| `rocketmq-studio-fn-k8s` | 集群 Secret `develop/rocketmq-studio-server`，网页使用管理员登录，rmqctl 使用实例签名密钥 |

口令更新后只需改写对应的 `.secrets` 文件，infra-mcp 每次调用都会重新读取。

## RocketMQ Studio

`./forward.sh start rocketmq` 将 `127.0.0.1:18083` 转发到集群内的 Studio 网页及 API，健康检查使用 `/readyz`。集群网页也可通过 [HTTPS 管理入口](https://rocketmq-ui.xiwen.dpdns.org) 访问。

Codex 中的 `rocketmq-studio-local` 和 `rocketmq-studio-fn-k8s` 运行 Apache 的 `rmqctl mcp stdio`。本地实例为 `moxing-local`，集群实例为 `fn-k8s`。客户端配置保存在 `~/.config/rocketmq-studio/{local,fn-k8s}/`，管理员口令和签名密钥保存在各自的私有 `server.env`。更新实例密钥时须同步更新客户端。[Apache Studio 3.1.0](https://github.com/apache/rocketmq-dashboard/releases/tag/v3.1.0)

## 与本地开发栈的区别

| 环境 | 连接名 | 说明 |
|---|---|---|
| 本地 Docker 栈 | `local`、`local-dev`、`local-root`、`local-moxing` | `java-base-module/本地开发/dev.sh start` 起的 MySQL/Redis/RabbitMQ/Nacos |
| fn 集群 | `fn-k8s-mysql`、`fn-k8s-redis`、`fn-k8s-rabbitmq`、`fn-k8s-nacos`、`fn-k8s-elasticsearch`、`rocketmq-studio-fn-k8s` | 本目录转发的集群内部服务 |

两套连接同时存在、互不影响；每个连接有独立的 CRUD 权限和资源 scope，可在
`infra-mcp/profiles.json` 里按需收紧。

## 说明

- `kubectl port-forward` 依赖 API Server 连接，本机休眠或网络切换后转发会断开，守护循环会重连；
  长时间不用建议 `./forward.sh stop`。
- 该目录只做转发，不修改集群资源；集群侧的账号权限仍由后端账号本身决定。

## fn-k8s 的 MCP 连接

Codex 和 DSH desktop 通过本机 stdio 入口 `kubernetes-fn-k8s` 连接集群。该入口运行 containers 项目发布的 `kubernetes-mcp-server`，使用只含 fn-k8s 上下文的管理员 kubeconfig。客户端配置和凭据保存在用户目录。管理员证书轮换后需要同步更新专用 kubeconfig。[上游项目](https://github.com/containers/kubernetes-mcp-server)

## 本地 Elasticsearch

`local-elasticsearch` 指向 `127.0.0.1:9200`，MCP 索引范围为 `test-*`。从本目录用 `docker compose -f elasticsearch.compose.yml up -d` 启动，用 `docker compose -f elasticsearch.compose.yml stop` 停止。数据在独立的 Docker 命名卷中。首次部署在 `../infra-mcp/.secrets/local-elasticsearch.password` 准备私有口令文件，并在本地连接使用对应的 `password_file`。该容器和集群 ES 的转发端口 19200 可同时使用。
