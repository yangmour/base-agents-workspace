# 在 Codex 安装阿里云 MCP

适用于 macOS 上的 Codex Desktop 和 CLI。按本文配置后，可以在 Codex 中查询 SLS 日志、RDS MySQL 性能、ACK 工作负载和云 RocketMQ 实例。本文按 2026-12-04 本机已启用的工具范围编写，示例地域为乌兰察布（`cn-wulanchabu`）。

| Codex 中的名称 | 官方发行包 | 本机范围 |
|---|---|---|
| `alibabacloud-sls` | `alibabacloud-sls-mcp-proxy@latest` | 11 项：Project、Logstore、MetricStore、日志检索、上下文、直方图及告警查询等。工具数可能随代理升级变化 |
| `alibabacloud-rds` | `alibabacloud-rds-openapi-mcp-server` | 6 项：实例列表、实例详情、RDS 性能、DAS 指标、慢日志、SQL 洞察统计 |
| `alibabacloud-ack` | `alibabacloud-ack-mcp-server` | 集群列表和只读 `kubectl`；调用 `ack_kubectl` 需在 Codex 确认 |
| `alibabacloud-rocketmq` | `alibaba-cloud-ops-mcp-server` | 阿里云官方 CloudOps MCP，仅启用云 RocketMQ 5.x 的 `ROCKETMQ_ListInstances` |

## 1. 准备工具和身份

先安装 Codex、阿里云 CLI、uv、Python 3.12 和 kubectl。在终端确认这些命令都能找到，记下 `uvx` 和 `python3.12` 的绝对路径，填写第 4 节配置时会用到。

```sh
command -v codex aliyun uv uvx python3.12 kubectl
```

**SLS** 的新机器可按官方流程创建独立的 OAuth profile。首次使用时可能需要 RAM 管理员先完成 OAuth 应用授权。如果已有能实际查询 SLS 的 profile，可以直接沿用；当前机器的代理使用 `--profile sls`。[SLS 安装与 OAuth 授权](https://help.aliyun.com/zh/sls/sls-mcp-server)

```sh
aliyun configure --mode OAuth --profile sls-oauth
```

**RDS、ACK 和云 RocketMQ** 共用阿里云 CLI 中名为 `sls` 的 AK profile。这个名字只是本地配置名。新机器在自己的终端交互输入 RAM 身份的 AK/SK；已有该 profile 的机器可直接复用。凭证保存在用户目录，避免将其复制到项目、聊天或 Codex 的 TOML 配置中。

```sh
# 仅首次创建时执行
aliyun configure --mode AK --profile sls
```

按实际查询范围授权：SLS 需要目标 Project 的读取权限；RDS 查询和 DAS 指标分别需要对应产品的读取权限；ACK 列集群使用 RAM 权限，查 Pod 还需要取得该集群访问凭证、连通 API Server，并具备目标命名空间的 Kubernetes RBAC 读权限；云 RocketMQ 需要实例列表查询权限。

## 2. 安装官方发行包

SLS 使用官方推荐的 `uvx …@latest`，可在注册前用 `--version` 下载代理并查看版本。其余三个发行包各自安装到独立的 uv 环境，使用 `--upgrade` 选择与 Python 3.12 和包依赖兼容的最新稳定版。以后升级也执行同一组命令。

```sh
export UV_TOOL_BIN_DIR="$HOME/.local/bin"
uvx alibabacloud-sls-mcp-proxy@latest --version
uv tool install --upgrade --python 3.12 alibabacloud-rds-openapi-mcp-server
uv tool install --upgrade --python 3.12 alibabacloud-ack-mcp-server
uv tool install --upgrade --python 3.12 alibaba-cloud-ops-mcp-server
```

本机曾在 RDS 4.0.1 配合 Python MCP SDK 2.x 时遇到 `No module named 'mcp.server.fastmcp'`。如果当前安装也报这个错误，对 RDS 单独加上 SDK 兼容范围，官方 RDS 发行包仍由 uv 选择版本：

```sh
uv tool install --upgrade --python 3.12 --with 'mcp<2' alibabacloud-rds-openapi-mcp-server
```

## 3. 为三个本地服务准备启动器

本机原配置为三个服务分别保存了启动器。新机器可用下面的共用版本：它在启动时读取指定的 AK profile，并按各官方程序要求设置环境变量。ACK 显式启用只读模式，RocketMQ 只注册实例列表工具。SLS 代理会自己读取 CLI profile，无需经过启动器。

新机器执行下面整段命令一次。如果已经安装过这份启动器，先核对现有文件再决定是否更新。

```sh
mkdir -p "$HOME/.local/share/codex-mcp/aliyun"
cat > "$HOME/.local/share/codex-mcp/aliyun/launch.py" <<'PY'
import json
import os
import sys
from pathlib import Path

home = Path.home()
service = sys.argv[1]
profile_name = os.environ.get("ALIYUN_MCP_PROFILE", "sls")
config = json.loads((home / ".aliyun/config.json").read_text())
profile = next((p for p in config["profiles"] if p["name"] == profile_name), {})
if profile.get("mode") != "AK" or not all(
    profile.get(key) for key in ("access_key_id", "access_key_secret")
):
    raise SystemExit(f"Expected an AK profile named {profile_name!r} in ~/.aliyun/config.json")

os.umask(0o077)
os.chdir(Path(__file__).resolve().parent)
env = os.environ.copy()
env.pop("ALIBABA_CLOUD_SECURITY_TOKEN", None)
if service == "ack":
    binary = "alibabacloud-ack-mcp-server"
    args = ["--transport", "stdio", "--no-allow-write", "--region", "cn-wulanchabu"]
    env.update(ACCESS_KEY_ID=profile["access_key_id"], ACCESS_KEY_SECRET=profile["access_key_secret"])
    env["PATH"] = "/usr/local/bin:/opt/homebrew/bin:" + os.defpath
    env["FASTMCP_LOG_LEVEL"] = "WARNING"
elif service in {"rds", "rocketmq"}:
    env.update(ALIBABA_CLOUD_ACCESS_KEY_ID=profile["access_key_id"],
               ALIBABA_CLOUD_ACCESS_KEY_SECRET=profile["access_key_secret"])
    if service == "rds":
        binary = "alibabacloud-rds-openapi-mcp-server"
        args = []
        env.update(SERVER_TRANSPORT="stdio", MCP_TOOLSETS="rds")
    else:
        binary = "alibaba-cloud-ops-mcp-server"
        args = ["--transport", "stdio", "--visible-tools", "ROCKETMQ_ListInstances"]
else:
    raise SystemExit(f"Unknown MCP service: {service}")

program = str(home / ".local/bin" / binary)
os.execve(program, [program, *args], env)
PY
```

## 4. 注册到 Codex

在 `~/.codex/config.toml` 中合并下面四段。已有同名服务时编辑原段即可。将所有 `<UVX>`、`<PYTHON312>` 替换为第 1 节查到的绝对路径，将 `<HOME>` 替换为自己的用户目录绝对路径。Codex 直接执行这些参数，TOML 中填写完整路径。

```toml
[mcp_servers.alibabacloud-sls]
command = "<UVX>"
args = ["alibabacloud-sls-mcp-proxy@latest", "--profile", "sls-oauth"]

[mcp_servers.alibabacloud-sls.env]
PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
SSL_CERT_FILE = "/etc/ssl/cert.pem"

[mcp_servers.alibabacloud-rds]
command = "<PYTHON312>"
args = ["-I", "<HOME>/.local/share/codex-mcp/aliyun/launch.py", "rds"]
startup_timeout_sec = 30
enabled_tools = [
  "describe_db_instances", "describe_db_instance_attribute",
  "describe_db_instance_performance", "describe_monitor_metrics",
  "describe_slow_log_records", "describe_sql_insight_statistic"
]

[mcp_servers.alibabacloud-ack]
command = "<PYTHON312>"
args = ["-I", "<HOME>/.local/share/codex-mcp/aliyun/launch.py", "ack"]
startup_timeout_sec = 45
enabled_tools = ["list_clusters", "ack_kubectl"]

[mcp_servers.alibabacloud-ack.tools.ack_kubectl]
approval_mode = "prompt"

[mcp_servers.alibabacloud-rocketmq]
command = "<PYTHON312>"
args = ["-I", "<HOME>/.local/share/codex-mcp/aliyun/launch.py", "rocketmq"]
startup_timeout_sec = 90
enabled_tools = ["ROCKETMQ_ListInstances"]
```

SLS 的 `--profile` 应与自己的登录配置一致。如果 `aliyun` 或 `kubectl` 安装在其他目录，把对应目录加入上面的 SLS 或 ACK `PATH`。SLS 示例使用本机 macOS 的 CA 文件路径；其他机器应核对该文件存在，或指定其受信任的 CA bundle。

### 同步到 DeepSeek Harness（DSH）

在 DSH Desktop 的 MCP 管理器中添加上述四个官方入口，复用同一台机器上的启动器和阿里云 CLI 身份，并核对工具访问策略。重新打开 profile 后，在 DSH 会话里指定 `alibabacloud-ack` 调用 `list_clusters` 查询已授权地域的集群，或指定 `alibabacloud-rds` 调用 `describe_db_instances` 查询该地域的实例。字段对应关系见 [DSH 配置和验证](./自建中间件的上游MCP安装与验证.md#在-deepseek-harnessdsh配置和验证)。

使用官方 SLS stdio 代理时，如未显式指定协议头，可在 DSH 的启动参数末尾依次添加 `--headers` 和 `MCP-Protocol-Version=2025-11-25`。这解决了 DSH 打开长订阅后等待工具列表超时的问题。可在会话里调用 `sls_list_projects {"size":1}` 验证。

### 验证四个阿里云官方 MCP 入口

在客户端指定下表中的注册名，使用已授权的账号和地域各执行一次只读查询。成功返回列表即通过，空列表也是有效结果。

| 官方注册名 | 验收调用 |
|---|---|
| `alibabacloud-sls` | `sls_list_projects {"size":1}` |
| `alibabacloud-rds` | `describe_db_instances {"region_id":"cn-wulanchabu"}` |
| `alibabacloud-ack` | `list_clusters {"page_size":1}` |
| `alibabacloud-rocketmq` | `ROCKETMQ_ListInstances {"RegionId":"cn-wulanchabu","pageSize":10}` |

## 5. 核对实际安装版本

```sh
uvx --offline alibabacloud-sls-mcp-proxy@latest --version
uv tool list
```

第一条输出第 2 节下载到本机的 SLS 代理版本；第二条列出持久安装的 uv 工具及其版本。确认列表中有 `alibabacloud-rds-openapi-mcp-server`、`alibabacloud-ack-mcp-server` 和 `alibaba-cloud-ops-mcp-server`，记录这四个包实际显示的版本即可。

## 6. 常见问题

| 现象 | 处理 |
|---|---|
| Codex 提示程序不存在或服务启动超时 | 用 `codex mcp get <服务名>` 核对 command、args 和超时时间。检查 uv 工具可执行文件是否安装在第 2 节约定的目录。SLS 代理可在第 2 节预先下载 |
| 云 RocketMQ 能列实例，工具中没有 Topic 查询 | 当前安装只开放 `ROCKETMQ_ListInstances`。自建 Apache RocketMQ Studio 使用独立的 MCP 配置 |

若只需移除某个 Codex 条目，执行 `codex mcp remove <服务名>`。例如 `codex mcp remove alibabacloud-ack` 只移除本地注册，阿里云集群及其他 MCP 仍可使用。

官方参考：[Codex MCP 配置](https://developers.openai.com/codex/mcp/) · [阿里云 SLS MCP](https://help.aliyun.com/zh/sls/sls-mcp-server) · [RDS MCP](https://github.com/aliyun/alibabacloud-rds-openapi-mcp-server) · [ACK MCP](https://github.com/aliyun/alibabacloud-ack-mcp-server) · [CloudOps 工具白名单](https://github.com/aliyun/alibaba-cloud-ops-mcp-server/blob/master/README_mcp_args.md)
