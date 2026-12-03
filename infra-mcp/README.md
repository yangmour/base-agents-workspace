# Infra MCP 使用说明

MySQL、RocketMQ 两个独立 stdio MCP。
每个服务支持多个命名连接，每个连接独立控制增删改查权限。客户端调用时必须指定 `connection`。

Redis、RabbitMQ、Elasticsearch 和 Nacos 由独立的厂商 MCP 客户端提供。本机的厂商客户端仍从共享的 `profiles.json` 读取连接信息，升级时请保留这些服务的配置和凭据引用。

- [安装与配置](#安装与配置)
- [客户端接入](#客户端接入)
- [连接权限与范围](#连接权限与范围)
- [工具调用](#工具调用)
- [MySQL 使用](#mysql-使用)
- [RocketMQ 使用](#rocketmq-使用)
- [输出限制与常见问题](#输出限制与常见问题)

## 安装与配置

需要 Python 3.12+ 和 uv。
在项目目录下安装客户端使用的命令，再创建连接配置。

```bash
uv tool install .
uv tool update-shell

config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/infra-mcp"
mkdir -p "$config_dir"
if [ ! -e "$config_dir/profiles.json" ]; then
  (umask 077 && cp profiles.example.json "$config_dir/profiles.json")
fi
```

编辑该目录下的 `profiles.json`，填写实际地址、连接名、凭据引用和权限。
密码使用 `password_env` 或 `password_file`。密码文件、令牌文件和 `ca_file` 的相对路径以配置文件所在目录为基准，也可使用绝对路径或 `~/`。
例如，`.secrets/mysql-password` 指向配置文件旁的 `.secrets` 目录。跨客户端共用时可使用这些私有文件引用。[配置示例](profiles.example.json)

客户端可调用 `infra-mcp mysql`。指定其他配置时传 `--config "$profile_file"`，或设置环境变量 `INFRA_MCP_CONFIG`。
将服务名替换为 `rocketmq` 即可启动相应服务。
手工启动后等待输入是 stdio 的正常状态。没有配置文件时，`list_connections` 返回 `configuration_needed: true`。

从源码运行时，在项目目录创建虚拟环境，再用项目启动脚本。

```bash
uv sync --frozen
./scripts/launch.sh mysql
```

`launch.sh` 从脚本位置定位项目，默认读取项目根目录的 `profiles.json`。可从示例复制一份，也可传 `--config`。
项目迁移后在新目录重建源码虚拟环境。已安装的工具从自己的环境运行。

## 客户端接入

三个客户端模板都通过 PATH 查找 `infra-mcp`，启动参数只需要服务名。
执行 `uv tool update-shell` 后打开新终端，用 `command -v infra-mcp` 检查。桌面客户端若使用独立的 PATH，可把该命令返回的实际路径填到客户端配置的 `command` 中。

### Codex

合并 [Codex TOML 模板](clients/codex.example.toml) 到 `~/.codex/config.toml`，或使用 CLI：

```bash
codex mcp list
for service in mysql rocketmq
do
  codex mcp add "infra-$service" -- infra-mcp "$service"
done
```

若已有同名注册，将原条目的启动命令换成模板中的命令。仍用原连接配置时，把它的路径作为 `--config` 参数传入。[官方说明](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

### Claude Code

跨项目使用用户级配置：

```bash
claude mcp list
for service in mysql rocketmq
do
  claude mcp add --transport stdio --scope user "infra-$service" -- infra-mcp "$service"
done
```

用户级配置保存在 `~/.claude.json`。仅对单个项目启用时，将
[JSON 模板](clients/mcp-servers.example.json) 的条目合并到该项目的 `.mcp.json`。
已有同名条目时更新其路径。[官方说明](https://code.claude.com/docs/en/mcp#user-scope)

### DeepSeek Harness（DSH）

使用 [DSH YAML 模板](clients/dsh.cordis.patch.yml)：

```bash
dsh web --patch "$(pwd -P)/clients/dsh.cordis.patch.yml"
```

长期启用时，将模板的 `insert` 合并到实际 `$DSH_HOME/cordis.patch.yml`；
仅对指定 profile 启用则合并到 `$DSH_HOME/profiles/<name>/cordis.patch.yml`，保留其他 patch。
DSH 使用 Cordis YAML，不直接读取通用 `mcpServers` JSON。[官方指南](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/mcp-memory.md)

DSH 会过滤继承环境中的凭据类变量。推荐使用 `password_file`；使用 `password_env` 时，
在对应 YAML 条目的 `config` 内显式传入同名变量，例如：

```yaml
env:
  INFRA_MYSQL_LOCAL_PASSWORD: !!js process.env.INFRA_MYSQL_LOCAL_PASSWORD
```

密码由启动 DSH 的环境提供。工具名称类似 `mcp__infra-mysql__read`。
[字段说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-client/README.md)

### 其他客户端

支持本地 stdio、可设置 `command` 和 `args` 的客户端，可参考
[JSON 模板](clients/mcp-servers.example.json)。外层配置格式以客户端要求为准。
仅支持远程 HTTP/SSE 的客户端不能直接加载现有 stdio 入口。
不同客户端需要不同权限时，分别准备配置文件并通过 `--config` 指定。

## 连接权限与范围

配置按服务分组，连接名可自定义。例如：

```json
{
  "profiles": {
    "mysql": {
      "dev": {
        "host": "127.0.0.1",
        "port": 3306,
        "username": "mcp-user",
        "password_file": ".secrets/mysql-password",
        "database": "app"
      },
      "prod-readonly": {
        "host": "mysql.example.invalid",
        "username": "mcp-reader",
        "password_file": ".secrets/mysql-reader-password",
        "database": "app",
        "tls": true,
        "permissions": {"read": true},
        "scope": {"databases": ["app"], "tables": ["app.*"]}
      }
    }
  }
}
```

- 默认只读。用 `"permissions": {"read": true}, "allow_after_approval": ["create", "update", "delete"]` 指定该连接可以申请的写操作。只读连接省略 `allow_after_approval`。部署到仍运行旧版本的环境时保留显式的只读 `permissions`。
- 每次写入会显示服务、连接、操作及参数。Mac 上由系统对话框提供「拒绝」和「允许本次」，默认选中「拒绝」。远程服务使用 MCP 确认表单，客户端必须把决定交给操作人。取消、超时（120 秒）或确认界面不可用时终止写入。每次重试重新确认。
- 旧配置中显式启用的写权限在新版中也需要逐次确认。`list_connections` 的 `permissions` 表示无需确认的权限，`allow_after_approval` 表示可逐次申请的权限。升级时也应把旧配置中的写权限移入新字段，使尚未重启的旧进程只能读。
- 配置每次调用重新读取；已开始执行的调用使用当次读取的权限。
- `check_connection` 需要 read；连接和操作清单只展示元数据。
- 权限控制 MCP 发出的操作，后端账号仍需实际权限；MCP 开关不会授予数据库或集群权限。

`scope` 可选，省略表示不限制，空列表表示全部拒绝，支持通配模式：

| 服务 | scope 字段 | 示例 |
|---|---|---|
| MySQL | databases、tables | `["app"]`、`["app.*"]`；表使用完整的库名.表名 |
| RocketMQ | topics、groups | `["app-*"]`、`["app-*"]` |

RocketMQ 的 Topic、消费组新增与修改同时要求 create 和 update 权限。

## 工具调用

先调用 `list_connections` 和 `list_operations` 发现连接、操作名称及参数，
再用 `check_connection` 检查指定连接。四个 CRUD 工具共用参数格式：

```json
{"connection":"连接名","operation":"操作名","arguments":{"参数名":"值"}}
```

| 服务 | read | create | update | delete |
|---|---|---|---|---|
| MySQL | list_databases、list_tables、describe_table、select_rows | insert_row | update_row | delete_row |
| RocketMQ | list_topics、get_topic、topic_stats、list_groups、get_group | create_topic、create_group、send_message | update_topic、update_group | delete_topic、delete_group |

## MySQL 使用

使用参数化单表 CRUD，不提供原始 SQL、DDL、联表、存储过程或文件导入导出。
仅支持 InnoDB 基础表，拒绝视图、其他引擎及系统库。表操作所用账号还需要 SELECT 权限。
`database` 可在参数中指定，省略时使用连接配置。库、表、列名只接受 `[A-Za-z_][A-Za-z0-9_$]{0,63}`。

依次调用 read、create、update、delete：

```json
{"connection":"dev","operation":"select_rows","arguments":{"table":"tasks","columns":["id","status"],"where":[{"column":"status","op":"eq","value":"pending"}],"order_by":[{"column":"id","direction":"asc"}],"limit":20}}
```

```json
{"connection":"dev","operation":"insert_row","arguments":{"table":"tasks","values":{"id":1001,"status":"pending"}}}
```

```json
{"connection":"dev","operation":"update_row","arguments":{"table":"tasks","key":{"id":1001},"values":{"status":"done"}}}
```

```json
{"connection":"dev","operation":"delete_row","arguments":{"table":"tasks","key":{"id":1001}}}
```

`key` 必须包含完整 PRIMARY KEY，不能缺列、多列、为 null 或布尔值；复合主键如 `{"tenant_id":42,"id":1001}`。
不允许修改主键。整数主键用整数，字符主键用字符串，DECIMAL 用整数或十进制定点字符串，浮点主键用数值；
DATE/TIME/DATETIME 用字符串，二进制主键仅支持 UTF-8 字符串可表示的值。
ENUM、SET、TIMESTAMP 或未知类型主键不支持修改/删除。无主键表可以查询、新增。

`where` 是最多 20 项的 AND 条件，支持 eq/ne/lt/lte/gt/gte/in/is_null/is_not_null；
`in` 接受 1–100 个标量，null 检查省略 value。limit 默认 100、最多 200，offset 最多 1000000。
使用返回的 `offset` 与 `has_more` 翻页；范围过滤可能产生空页，查询分页应指定唯一排序键。
业务值只接受 JSON 标量；字符串最多 64 KiB，整个参数最多 256 KiB，表最多 200 列。
JSON 列可传 JSON 字符串，DECIMAL 可传十进制字符串以保留精度。

每次写入独立提交，不提供跨工具事务、乐观版本检查或自动重试。
`affected_rows: 0` 也可能是新旧值相同；`outcome_unknown` 表示提交结果未确认，应查询核对后决定是否重试。
已有触发器和外键级联可能修改其他数据，不受 MCP 直接操作的 scope 保证。

## RocketMQ 使用

在 `profiles.rocketmq` 下添加连接。每个连接使用 RocketMQ Dashboard 2.1 的 HTTP 地址和确切的集群名。该 Dashboard 应只管理这个集群。

```json
{
  "profiles": {
    "rocketmq": {
      "local": {
        "url": "http://127.0.0.1:18082",
        "cluster": "MoxingLocal",
        "scope": {"topics": ["app-*"], "groups": ["app-*"]}
      }
    }
  }
}
```

使用本机或受信任内网的 Dashboard。此入口支持 Dashboard 无登录模式，也可沿用项目 HTTP 选项为受信任的反向代理提供认证。Dashboard 内置网页登录暂未接入。写请求会按 Dashboard 要求先取得 CSRF Cookie。

新增 Topic 和发送普通消息时分别调用 `create` 工具。发送的目标必须是已有的 `NORMAL` Topic。

```json
{"connection":"local","operation":"create_topic","arguments":{"topic":"app-test","read_queues":2,"write_queues":2,"permission":6,"message_type":"NORMAL"}}
```

```json
{"connection":"local","operation":"send_message","arguments":{"topic":"app-test","body":"hello","key":"sample-1","tag":"demo"}}
```

- `update_topic` 需要显式提供读写队列数、`permission`、`message_type` 和布尔值 `ordered`。先用 `get_topic` 查看现有值。Broker 会校验是否允许所请求的变更。
- 消费组使用 `group` 参数，可配置 `consume_enabled`、`ordered` 和 `retry_max_times`。`update_group` 保留未指定的字段。`list_groups` 使用 Dashboard 缓存，刚写入的配置以 `get_group` 回读为准。
- 删除消费组可能同时移除消费位点、重试队列和死信队列。多 Broker 写入可能部分成功，发生异常或收到 `outcome_unknown` 后先核对实际状态再重试。
- `list_topics`、`list_groups` 使用 `limit` 和 `offset` 翻页。系统 Topic 和消费组不在操作范围内。

## 输出限制与常见问题

- 公共选项：timeout 默认 10 秒、最大 120；max_items 默认 200；max_output_bytes 默认 131072；redact 默认 true。
- HTTP 服务和 MySQL 支持 max_response_bytes，默认 1 MiB、范围 1 KiB–16 MiB。
- HTTP 默认验证 TLS，可设置 ca_file；MySQL 使用 tls=true 启用 TLS，并验证证书与主机名。
- 返回 truncated=true 时，缩小字段或查询范围并从原游标/offset 重读，不要把截断结果当作完整页。
- password、token、api_key 等字段默认脱敏，字符串内部嵌入的秘密无法完整识别。
- permission_denied：检查连接的 CRUD 开关；scope_denied：检查资源名称及范围。
- missing_secret：检查 MCP 进程能否读取引用的环境变量或文件，DSH 需显式透传凭据环境变量。
- unknown_connection：先 list_connections，核对加载的配置文件及连接名。
- 网络超时或结果超限时先核对后端实际状态；客户端断开不保证立即取消服务端操作，写操作不自动重试。
