# Kubernetes 上的 ELK 日志采集配置盘点

**结论**　从零建设 Kubernetes 日志和可观测性平台，优先用 Elastic 官方推荐的 OpenTelemetry 采集方案，ECK 管理 ES 与 Kibana。若只需要文件和容器日志，官方 Filebeat 直写 ES 是组件更少的选择。两条路线都可取消独立 Logstash、定制 Filebeat 程序、逐服务路径清单和 Kibana 令牌脚本。第六节给出官方架构、四种组件组合及资源测算。

本文核对 `fn-devops` 当前工作树中的 YAML、镜像构建文件、部署脚本和相关消费者。未读取实际集群、镜像内程序或 PVC 内容。表中行号对应本次查看的文件。单独标出官方文档能确认的默认值，未标“默认”的参数均按显式设置列出。版本基线为镜像标签 8.6.0，目标方案另按兼容矩阵选版。

| 清单 | 行数 | K8s 对象 | 直接可数的配置 | 定制程度 |
|---|---:|---:|---|---|
| [Filebeat](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/filebeat-pod.yaml) | 301 | 2 | 5 个输入、45 条路径表达式、6 个数据集、1 个外置程序 | 很高，已涉及程序行为 |
| [Logstash](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/logstash-pod.yaml) | 285 | 5 | 2 个输入、2 段 Ruby、3 处指纹计算、9 项运行设置 | 高，决定数据语义 |
| [Kibana](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/kibana-pod.yaml) | 268 | 8 | 配置文件 7 项，启动时再追加 1 项，另有 3 个加密键 | 界面配置少，凭据自动化多 |
| [Elasticsearch](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/elasticsearch-pod.yaml) | 149 | 4 | 10 个环境变量、3 个初始化容器、镜像额外装 2 个插件 | 中等，主要在部署层 |
| **合计** | **1,003** | **19** | **4 个主镜像均为项目构建标签** | |

**如何理解“官方”**　19 个对象全部使用原生 Kubernetes 资源类型。`ConfigMap`、`Secret`、`Deployment`、`StatefulSet`、`DaemonSet`、`Service`、`Ingress`、RBAC 均为标准机制。4 份清单的组合、地址、权限、脚本和业务规则由项目维护。官方插件也能承载大量定制逻辑，所以按 YAML 行数计算“官方占比”会产生误导。

## 一、Filebeat

[采集配置 L10–185](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/filebeat-pod.yaml#L10) 及 [DaemonSet L187–301](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/filebeat-pod.yaml#L187)。官方基础能力见 [8.6 filestream](https://www.elastic.co/guide/en/beats/filebeat/8.6/filebeat-input-filestream.html)、[多行解析](https://www.elastic.co/guide/en/beats/filebeat/8.6/multiline-examples.html)、[内部队列](https://www.elastic.co/guide/en/beats/filebeat/8.6/configuring-internal-queue.html) 和 [Logstash 输出](https://www.elastic.co/guide/en/beats/filebeat/8.6/logstash-output.html)。

### 1. 五个输入与各自的规则

| 行 | 输入 | 官方机制 | 本项目具体行为 |
|---|---|---|---|
| 18–53 | `higress-container-logs` | `filestream`、软链、排除文件、容器解码、多行、`dissect`、`add_fields` | 读 `higress-system` 下当前和轮转日志，排除 gzip。识别时间戳、klog、JSON、logfmt、panic 等首行，其他行并入上一条。上限 2,048 行、5 秒，单条配置 128 KiB。按路径提取命名空间、Pod、UID、容器和文件名，标记 `higress.log`。 |
| 55–125 | `develop-container-logs` | 同上，另用条件分支、正则及 YAML 锚点 | 38 条路径限定工作负载。先解析 Docker/CRI，再按异常类、`at`、`Caused by`、`Suppressed`、省略栈和空行合并。`max_lines: 0` 及超限行为须以实际程序验证。按容器名分为下表三类。 |
| 126–146 | `middleware-files` | 递归路径、复用多行规则、`drop_event`、`dissect` | 读取 Nacos、RocketMQ Broker 和 NameServer 文件。排除 gz、zip、bz2、xz 及 `plugin-control-connection.log`。仅对 Broker 的 `watermark.log` 丢弃九类队列长度与慢耗时均为 0 的标准行。按目录提取服务及实例，标记 `middleware.log`。 |
| 147–157 | `higress-access` | 文件通配、排除、字段提取与补充 | 读 `/var/log/higress-access/higress-system_*/access.log*`，排除 gzip，补容器名 `higress-gateway`，标记 `higress.access`，JSON 留给 Logstash。 |
| 158–169 | `mysql-slow-log` | 文件采集、标签、字段提取 | 期望 `/var/log/middleware/mysql/*/mysql/slow-*.ndjson`，加 `mysql`、`slowlog` 标签和 `mysql.slowlog` 数据集。预切分与原子发布由上游负责，此处不解析原始慢查询。 |

**38 条路径逐组核对**　共 8 条指定容器的路径，另有 30 条按 Pod 前缀匹配任意容器的路径。前缀可能重叠，表达式个数不等于服务数或实际命中数。

| 行 | Pod 或容器匹配项 | 数据集 |
|---|---|---|
| 59–61 | `ai-tools-collection`、`base-admin-web`、`weixin-bot-admin` 各自主容器 | `application.frontend` |
| 62 | `deploy-transform` 主容器 | `application.backend` |
| 63–66 | 上述四个 Pod 的 `nginx` 容器 | `application.frontend` |
| 67–76 | `elasticsearch`、`elasticsearch-exporter`、`filebeat`、`grafana`、`jenkins`、`kafka`、`kafka-ui`、`kibana`、`loki`、`logstash` | 默认 `middleware.log` |
| 77–86 | `mongodb`、`mysql`、`mysqld-exporter`、`nacos`、`nexus`、`postgres`、`rabbitmq`、`rabbitmq-exporter`、`redis`、`redis-exporter` | 默认 `middleware.log` |
| 87–96 | `rocketmq-dashboard`、`rocketmq-studio`、`sentinel-dashboard`、`ollama`、`openclaw`、`rustfs`、`cli-proxy-api`、`rocketmq-broker`、`rocketmq-namesrv`、`application-log-retention` | 默认 `middleware.log` |

分类依据是 L115–125 的容器名，其他 Pod 中名为 `nginx` 的容器也会归入前端。`application.backend` 在这条规则中只明确匹配 `deploy-transform`，并不代表全部 Java 应用。

### 2. 哪些是官方参数，哪些依赖本地实现

| 行 | 设置 | 判断及简化方式 |
|---|---|---|
| 11–14、256–264 | `http.enabled`、`127.0.0.1:5066`、`trustpilot/beat-exporter` 的 9479 端口 | HTTP 统计接口是官方功能，Prometheus 转换侧车为第三方。删除前替换监控指标。 |
| 22–32、97–101 | `prospector.scanner.symlinks`、`exclude_files`、`container.stream: all`、`format: auto` | 标准选项。当前只扫 `/var/log/pods`，挂载 Docker 软链目标，避免又扫 `/var/log/containers`。 |
| 25–26 | `max_bytes` 与 `message_max_bytes` 并列为 131072 | [8.6.0 filestream 源码](https://github.com/elastic/beats/blob/v8.6.0/filebeat/input/filestream/config.go#L66)使用 `message_max_bytes`，默认 10 MiB。不要把另一个名字视为可互换。官方超出字节上限会丢弃超出部分。 |
| 32、40、101、108、128 | `partial_limit` 分别为 32 KiB、1 MiB，`flush_on_limit: true`，`plain_fragment_bytes: 1 MiB` | 这三个键在 8.6 标准文档中没有对应保证。结合 L230 注释及程序挂载，按定制依赖处理。换官方程序前测试长 CRI 分片、多行超限、超长普通文本能否完整还原。 |
| 35–42、103–109、135 | `multiline`、`pattern`、`negate`、`match`、`max_lines`、`timeout` | 参数属于官方能力，两个正则和限值由项目维护。8.6 默认最多 500 行，不能以进程成功启动代替完整性测试。 |
| 170–174 | `queue.disk` 为 1 GB，分段 64 MB，读写预取均 16 | 官方磁盘队列，显式调小。8.6 默认分段为总容量的 1/10，读写预取分别为 512、2,048。 |
| 175–180 | 节点名由 `NODE_NAME` 注入，缺失命名空间时用 `${ns}` | 官方处理器，本地回填规则。改用 K8s 元数据发现时需要相应 RBAC，保留原路径解析可以少授 API 权限。 |
| 181–185 | `service-logstash:5044`、`bulk_max_size: 16`、`pipelining: 0` | 官方输出，默认分别为 2,048 和 2。这里禁用异步流水发送。 |
| 187–228、295–301 | DaemonSet、节点选择器、容忍、资源、root、`imagePullPolicy: Never` | 标准 K8s 机制，但目前只匹配 `k8s-master`，依赖预装镜像。多节点时应覆盖实际产生日志的节点。 |
| 201、230–234、266–269 | 哈希注解、`logging-filebeat-binaries` PVC、`subPath` 挂载到 `/usr/share/filebeat/filebeat` | **最高维护成本**。程序由 PVC 提供，单改镜像标签仍会被覆盖。 |
| 235–255、270–294 | ConfigMap、`/data/filebeat-data`、Pod 日志、`/vol1/docker/containers`、Higress、`/var/log/xiwen/${ns}/middleware`、时区 | 全部为本机路径约定。数据目录中包含采集位点和队列，新采集器不会自动继承旧位点。 |

## 二、Logstash

[数据管道 L10–128](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/logstash-pod.yaml#L10) 使用现成的 `http`、`beats`、`mutate`、`json`、`date`、`ruby`、`grok`、`fingerprint`、`uuid`、`elasticsearch` 插件。未见插件源码。以下判断、字段约定和 Ruby 代码均由项目维护。

| 行 | 项目 | 当前行为与取舍 |
|---|---|---|
| 11–18 | 双入口 | HTTP 5043、Beats 5044。已知 Filebeat 直连内部 5044，移除前确认 5043 是否另有调用方。 |
| 20–22 | 服务名 | 缺少 `service.name` 时复制 `kubernetes.container.name`，可由采集器或入库管道补齐。 |
| 24–29 | JSON | 只尝试解析以左花括号开头的正文，放入 `payload`。成功后原文移到 `@metadata.source_line` 参与指纹计算，失败打 `json_unparsed`。已有查询依赖嵌套的 `payload.*`。 |
| 30–35 | Higress 时间和 Trace | `start_time` 解析 ISO8601，失败加标签。仅接受非全零的 32 位小写十六进制 `trace_id`。 |
| 36–46 | Ruby ① | 检查 `forwarded_traceparent` 的版本、Trace 一致性、非零 Span 和有效上游，才补 `span.id` 及 `trace.flags`。仅保留 Trace 搜索可精简这部分，要求精确关联 Span 时须保留等价判断。 |
| 47–60 | Ruby ② | 慢查询优先用 `native_time`，异常时标记 `mysql_slowlog_time_invalid`。只有原字段缺失时才走 UNIX `timestamp` 分支。 |
| 61–73 | 中间件文件时间 | 限 `middleware.log`、无 `stream` 且有正文的事件。按行首时间与四种格式处理，无时区时使用上海时间。避免重写普通容器运行时提供的时间。 |
| 74–84、120 | 五种日索引路由 | `develop` 中前端、后端、Higress、其余分别进入 `logs-develop-application-frontend-v2-*`、`logs-develop-application-backend-v2-*`、`logs-develop-higress-v2-*`、`logs-develop-middleware-v2-*`。其他命名空间统一 `logs-platform-*`。日期后缀为 `yyyy.MM.dd`。 |
| 85–91 | 慢日志指纹 | 将服务、Pod UID、慢日志事件 ID、分块序号组合做 SHA-256，作为文档 ID。 |
| 92–112 | 其他文件指纹 | 路径和偏移存在时，取节点、Pod UID、文件 ID 或路径、偏移、原始 JSON 行或普通正文做 SHA-256。 |
| 113–115 | 无稳定来源时回退 | 生成 UUID。指纹只在目标索引和输入组合保持一致时有助于重放去重，UUID 回退不能跨重放去重。 |
| 117–128 | ES 输出 | 自定 `document_id`，`manage_template: false`、`ilm_enabled: false` 表示该输出不负责管理模板和 ILM。不能据此判断集群有无保留策略。`dlq_custom_codes: [413]` 把过大请求列入死信处理。 |

[运行配置 L138–147](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/logstash-pod.yaml#L138) 的 9 个字段都是官方运行参数，详见 [Logstash 8.6 设置](https://www.elastic.co/guide/en/logstash/8.6/logstash-settings-file.html) 和 [ES 输出插件](https://www.elastic.co/docs/reference/logstash/plugins/plugins-outputs-elasticsearch)。

| 设置 | 当前值 | 用途或默认值 |
|---|---|---|
| `http.host` | `0.0.0.0` | 管理 API 的监听地址，与管道 HTTP 5043 分开。 |
| `pipeline.workers` | 1 | 单工作线程。 |
| `pipeline.ordered` | true | 强制保持管道顺序。 |
| `pipeline.batch.size` | 16 | 小批处理。 |
| `queue.type` | persisted | 默认 memory，当前写盘。 |
| `queue.max_bytes` | 1 GB | 与 8.6 的 1 GB 默认队列容量一致。 |
| `queue.checkpoint.writes` | 64 | 默认 1,024，当前更频繁地写检查点。 |
| `dead_letter_queue.enable` | true | 默认 false，当前启用死信。 |
| `dead_letter_queue.max_bytes` | 256 MB | 默认 1,024 MB。 |

**部署部分**　[L149–285](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/logstash-pod.yaml#L149) 采用无头 Service、单副本 Deployment、Recreate、固定节点、15 秒退出等待、60 秒宽限期、512 MiB JVM 堆、256 MiB 直接内存上限、TCP 探针、两份配置挂载和 `/data/logstash-develop`。ES 目标固定到 `develop` 的 HTTP 9200，复用 `elastic` 管理账号，建议改为独立最小权限写入凭据。Higress Ingress 把 `/a` 指向 HTTP 5043，`/` 指向 Beats 5044。[标准 HTTP Ingress](https://kubernetes.io/docs/concepts/services-networking/ingress/) 不能直接代理 Beats TCP，集群内部采集无须此入口。

## 三、Kibana

[配置文件 L49–66](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/kibana-pod.yaml#L49) 可以逐项拆成下表。参考 [8.6 容器默认值](https://www.elastic.co/guide/en/kibana/8.6/docker.html) 和 [Kibana 设置](https://www.elastic.co/guide/en/kibana/8.6/settings.html)。

| 行 | 设置 | 判断 |
|---|---|---|
| 58 | `server.name: kibana` | 标准项，项目指定名称。 |
| 59 | `server.host: 0.0.0.0` | 与 Docker 默认一致。整份替换配置文件时仍需保证监听地址正确。 |
| 60 | `i18n.locale: zh-CN` | 标准中文本地化，建议保留。 |
| 62 | `elasticsearch.hosts` | 手写 `develop` 内的 HTTP 服务地址，可由 ECK 关联生成。 |
| 63 | `xpack.reporting.roles.enabled: false` | 报表权限模式选择，升级时据实际报表权限复核。 |
| 64–65 | `xpack.task_manager.unsafe.exclude_task_types` | 排除 `Fleet-Usage-Sender`，注释说明是 8.6.0 规避任务报错。新环境直接使用默认行为。 |
| 66 | `server.ssl.enabled: false` | 与 8.6 默认值一致，仅描述 Kibana 监听端。 |
| 159 | `elasticsearch.serviceAccountToken` | 官方认证参数，值由项目脚本动态写入，不在上述 7 个静态设置中。 |

| 行 | 部署和凭据 | 可精简项 |
|---|---|---|
| 1–32 | ServiceAccount、Role、RoleBinding | 为初始化脚本授予 `kibana-secret` 的 get、patch。ECK 管理关联后可一起撤下。 |
| 35–46、186–202 | Secret 和三个变量 | 分别用于会话、加密保存对象、报表。文件内有直接写入的值。ECK 可生成或从外部 Secret 注入，新环境使用新密钥。 |
| 69–97、171–185 | 单副本、滚动更新、固定 `develop`、15 秒退出等待、资源限制 | K8s 通用参数和本地部署决策。按新环境设置容量与对外访问。 |
| 98–170 | root 初始化容器声明环境、等待 ES、验证旧令牌、按 Pod UID 建令牌、写回 Secret、生成配置并修改属主 | **主要定制**。同一 ECK 管理的 ES 和 Kibana 可用 `elasticsearchRef` 替代。 |
| 203–229 | 5601、源配置、临时目录、投射 K8s 令牌与 CA | 投射令牌仅供初始化容器访问 K8s API，主容器通过生成文件取得 ES 令牌。去掉脚本后这些中间卷可随之简化。 |
| 231–268 | NodePort 和 Higress Ingress | 对外入口按需保留。若只用网关，可使用内部 Service 配合 Ingress。 |

对应官方机制见 [Kibana 关联 ES](https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s/k8s-kibana-es) 和 [ECK 安全设置及默认加密键](https://www.elastic.co/docs/deploy-manage/security/k8s-secure-settings)。

## 四、Elasticsearch

[StatefulSet 及服务 L1–149](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/elasticsearch-pod.yaml#L1) 没有处理日志内容。下面 10 个环境变量都对应 ES 设置或镜像支持的启动参数。参见 [8.6 安全设置](https://www.elastic.co/guide/en/elasticsearch/reference/8.6/security-settings.html)。

| 行 | 变量 | 作用与判断 |
|---|---|---|
| 77–78 | `node.name` | 手工指定为 `localhost`。 |
| 79–80 | `cluster.name` | 手工指定为 `develop-cluster`。 |
| 81–82 | `discovery.type` | `single-node` 单节点。注释掉的 `discovery.seed_hosts` 未计入。 |
| 85–86 | `ES_JAVA_OPTS` | Xms、Xmx 均 1 GiB。 |
| 87–88 | `xpack.security.enabled` | true，与 8.6 默认一致。 |
| 89–90 | `xpack.security.transport.ssl.enabled` | 显式启用节点间传输层 TLS。 |
| 91–92 | `xpack.security.transport.ssl.verification_mode` | `certificate` 校验证书。 |
| 93–94 | `xpack.security.transport.ssl.keystore.path` | 指向镜像内的 P12 文件。 |
| 95–96 | `xpack.security.transport.ssl.truststore.path` | 使用同一 P12。 |
| 97–101 | `ELASTIC_PASSWORD` | 取自 L3–9 的 Secret，源清单中是字面值。 |

| 行 | K8s 标准能力 | 本地做法与建议 |
|---|---|---|
| 12–38 | StatefulSet、initContainer | 单副本固定 `k8s-master`，启动前递归修改目录属主为 1000。新建时优先用 StorageClass 与 PVC。 |
| 39–43 | 特权初始化 | 设置宿主机 `vm.max_map_count=262144`。按目标 ES 版本配置节点，避免每个 Pod 重复修改。[ECK 虚拟内存要求](https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s/virtual-memory) |
| 44–48 | 另一个特权初始化 | `ulimit -n 65536` 只改变该 shell 的进程限制，不会传给另一个容器内的 ES 进程。按[容器运行要求](https://www.elastic.co/docs/deploy-manage/deploy/self-managed/install-elasticsearch-docker-prod)在运行时配置并核对。 |
| 49–75、102–109 | 用户、探针、资源、卷 | UID 1000，9200 TCP 启动及就绪探针，CPU 100m–500m、内存 1–2 GiB。`/nfs/${ns}/elasticsearchdata` 使用 hostPath，目录名本身不能证明后端类型。 |
| 112–149 | ClusterIP、Higress Ingress | 9200 为客户端 API，9300 为节点通信。清单里 Kibana 和 Logstash 走 HTTP 9200。新建仅给 Kibana 配入口，ES 默认集群内 HTTPS。 |

**镜像层**　[ES Dockerfile](/Users/mia/Desktop/dev/code/case/fn-devops/dockerfiles/ELK/8.6.0/es/Dockerfile#L8) 复制证书并安装第三方拼音和 IK 插件。新日志集群默认不用。另三份 [Filebeat](/Users/mia/Desktop/dev/code/case/fn-devops/dockerfiles/ELK/8.6.0/filebeat/Dockerfile)、[Logstash](/Users/mia/Desktop/dev/code/case/fn-devops/dockerfiles/ELK/8.6.0/logstash/Dockerfile)、[Kibana](/Users/mia/Desktop/dev/code/case/fn-devops/dockerfiles/ELK/8.6.0/kibana/Dockerfile) 主要处理时区、用户或端口。统一用官方镜像，展示时区留给查询界面。

## 五、现状中可以直接舍弃的假设

下面的发现说明旧规则从哪里来。全新设计无需重建这些依赖。

- **存在两条写入路线。** [OTel Collector L10–42](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/observability/otel-collector.yaml#L10) 已将应用 OTLP 日志写到 `logs-otel-application-*`，Trace 单独发到 SkyWalking。Filebeat 另读 stdout 和文件。新方案给每类事件指定一个来源。
- **MySQL 侧车没有在相关清单中体现。** [MySQL L92–93](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/mysql-pod.yaml#L92) 声明原始 `slow.log`，与 Filebeat 预期的 NDJSON 不同。新设计直接用原生慢日志。
- **中间件存在多套来源。** [Nacos L138–142、213](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/nacos/nacos-pod3.0.yaml#L138) 和 [RocketMQ L255–258、311](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/rocketmq-pod.yaml#L255) 启用了 OTLP，日志卷指向 `/nfs/...`。Filebeat 期望的 `/var/log/xiwen/...` 目录在这些清单中没有对应关系。无需复刻该目录树。
- **查询端也有定制。** [Higress](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/higress/README.md#L209) 有 Loki、ES 两套访问日志查询，[验收脚本](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/higress/scripts/monitoring.sh#L64) 依赖旧索引、`event.dataset` 和 `payload.response_code`。[admin](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/server/README.md#L213) 依赖读别名和事件 ID。新系统用新字段重建需要的查询，旧视图和别名可取消。
- **部署存在额外耦合。** [启动脚本 L328–381](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/k8s-bootstrap.sh#L328) 手工重启组件，还用 Filebeat 开关控制 [JVM 堆转储清理](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/k8s-service-base/application-log-retention.yaml#L1)。该 CronJob 只清理 hprof。日志保留交给 ES 生命周期策略。旧 [Filebeat 指标服务](/Users/mia/Desktop/dev/code/case/fn-devops/k8s/observability/exporters.yaml#L149) 改为监控采集器自己的失败、队列和积压指标。

## 六、全新搭建怎么选

### Elastic 官方推荐的自建 Kubernetes 架构

Elastic 在[基础设施日志与指标指南](https://www.elastic.co/docs/solutions/observability/infra-and-hosts)中推荐从 Elastic OpenTelemetry 开始。以下是[自建和 ECK 的官方采集路径](https://www.elastic.co/docs/solutions/observability/get-started/opentelemetry/start-with-otel)及 [Kubernetes 默认拓扑](https://www.elastic.co/docs/reference/edot-collector/config/default-config-k8s)。从 [Elastic Agent 9.5](https://www.elastic.co/docs/release-notes/elastic-agent) 起，EDOT Collector 已集成到 Elastic Agent 的 OpenTelemetry 模式。

    每个目标节点
      容器 stdout / stderr → filelog ─┐
      应用日志、链路、指标 → OTLP ────┴→ 节点采集器（DaemonSet）─┐
                                                              ├─ OTLP → Gateway → Elasticsearch ← Kibana 查询
    集群指标、K8s 事件 ─────────────────→ 集群采集器 ───────────┘

- **采集端**由 OpenTelemetry Operator 和官方配套 Helm values 部署。节点采集器补 Kubernetes 元数据并分批发往网关。集群采集器用于集群级指标和事件，单纯读 Pod 日志不依赖这一角色。
- **网关**集中处理、汇总与导出。对自建环境，日志由 Gateway 的 Elasticsearch exporter 写入 ES。网关本身不会自动复现旧 Ruby、死信队列或 SHA-256 规则。需要断网恢复时按目标设置持久队列。
- **存储与检索**由 ECK 管理 ES、Kibana、服务关联和 TLS。ECK 与 OpenTelemetry Operator 分工不同，均不在日志数据转发路径上。
- **业务约定**为每类事件指定唯一来源。Java 应用可用 OTLP，前端、Nginx 和 Higress 走 stdout/stderr。Nacos 与 RocketMQ 从 OTLP 和控制台中选一个。MySQL 慢查询单独读取原始文件，若要求预制 SQL 解析和仪表盘，优先评估 MySQL 集成。JSON 解析、排除重复源、保留期和容量仍需配置。

这套方案不用额外部署独立 Filebeat 或 Logstash。若目标只限日志且希望减少常驻组件，可选择下方 Filebeat 直写方案。两条路径不应重复采同一条日志。

### 留或去掉 Filebeat、Logstash 的差别

| 采集链路 | 哪一层读文件 | 获得的能力 | 代价和适用条件 |
|---|---|---|---|
| 官方 Filebeat → ES | 每个目标节点的 Filebeat | 容器解析、位点、K8s 元数据、磁盘队列、重试，可用官方模块和 ES ingest pipeline | 每个节点都要访问 ES。没有独立的集中队列和 Logstash 死信队列。适合主要做容器和文件日志搜索。 |
| Filebeat → Logstash → ES | 同上 | 额外集中处理、多目的地输出、独立持久队列、单独检查和重放部分失败事件 | 多一次转发和一套 JVM 服务。适合复杂转换、ES 访问需集中隔离或确有死信处置流程的系统。 |
| 只保留集中式 Logstash | 需上游另外提供推送或挂载 | 可接收主动上报的 HTTP 等输入 | 现有单个 Deployment 没有各节点日志目录，直接删掉 Filebeat 会断掉全部 5 个文件输入。 |
| Elastic OpenTelemetry 节点采集器 → Gateway → ES | DaemonSet 中的 `filelog` | 同一体系采集容器日志、接收 OTLP 并补充 Kubernetes 元数据 | 无须单独跑 Filebeat 和 Logstash，但仍有采集器、网关及相应管理组件。不能仅凭组件名判断内存更省。 |

**从声明的资源看**　按当前 1 个目标节点、1 个 Logstash 副本计算。Filebeat 主容器请求 25m CPU 和 100 MiB 内存，exporter 请求 10m 和 32 MiB，Logstash 请求 100m 和 768 MiB，合计 135m 和 900 MiB。移除 Logstash 可减少 100m 和 768 MiB 的调度请求，约占这三者内存请求的 85%。未计算 ES、Kibana 和替代组件。实际消耗及处理能力须实测。

**用故障场景判断是否保留 Logstash。** ES 暂停接收时，直写方案可以依靠 Filebeat 本地磁盘队列等待恢复。加 Logstash 后还可以在中心存一层，当前分别配了 1 GB，与节点数、写入速率和序列化开销有关。映射错误或过大的事件属于另一类问题，反复重试未必解决。若必须单独取回失败事件，需安排失败事件存放和重放。现有配置对 HTTP 413 明确走 Logstash 死信。稳定文档 ID 是另外的业务逻辑，即使保留 Logstash 也不会自动获得跨重放去重。参见 [持久队列](https://www.elastic.co/docs/reference/logstash/persistent-queues)、[死信队列](https://www.elastic.co/docs/reference/logstash/dead-letter-queues) 和 [Filebeat 去重](https://www.elastic.co/docs/reference/beats/filebeat/filebeat-deduplication)。

### 仅采日志时的精简方案（官方支持）

1. **部署**　使用 [ECK Operator 与 eck-stack](https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s/managing-deployments-using-helm-chart) 部署 ES、Kibana。选同一受支持的 9.x 补丁版本，按 [ECK 兼容矩阵](https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s) 匹配 K8s。只显式指定容量、[PVC](https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s/volume-claim-templates)、资源、Kibana 中文和对外入口。使用 [ECK 默认认证与 TLS](https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s/accessing-services)，取消静态 P12、管理员密码字面量和令牌脚本。
2. **节点采集**　用 [ECK Beat 资源](https://www.elastic.co/docs/deploy-manage/deploy/cloud-on-k8s/quickstart-beats) 通过 `elasticsearchRef` 关联 ES。输入按 [Filebeat 当前 Kubernetes 指南](https://www.elastic.co/docs/reference/beats/filebeat/running-on-kubernetes) 使用 `filestream` 配合 `container` 解析器、`add_kubernetes_metadata`。用命名空间和少量 [Pod 注解](https://www.elastic.co/docs/reference/beats/filebeat/configuration-autodiscover-hints) 限制范围与选择解析方式。不要逐一登记服务名。只读一套容器日志路径，持久化位点，有断网缓冲要求时开启 `queue.disk`。
3. **应用和网关**　业务程序优先一条事件一行 JSON，异常栈放在字符串字段中。Higress 用[官方 JSON 访问日志](https://higress.cn/docs/latest/ops/log/)并输出到容器标准输出。仅对 JSON 来源开启解码。Trace、Span 由源端提供，缺失时不猜测。若某应用已经主动发送 OTLP 日志，就排除该应用的重复 stdout 采集。
4. **文件例外**　Nacos、RocketMQ 优先采用控制台输出。确需独立文件时只为实际目录配置输入。MySQL 使用 [Filebeat MySQL 模块](https://www.elastic.co/docs/reference/beats/filebeat/filebeat-module-mysql) 的 `slowlog`、`var.paths` 和配套解析管道。将慢日志单独放入采集器可只读访问的目录，无需暴露整个数据库数据目录。取消 NDJSON 切块侧车、定制哈希二进制和 Ruby。
5. **存储与查询**　使用 [Filebeat Elasticsearch 输出](https://www.elastic.co/docs/reference/beats/filebeat/elasticsearch-output)、官方模板和数据流。按服务、命名空间、容器和数据集筛选，按容量与保留目标配置 ILM 删除阶段。无需自建 v2 日索引、旧别名和兼容字段。只在有明确需求的少数来源使用 [ES ingest 处理器](https://www.elastic.co/docs/reference/ingest-processor)。

### 采用官方架构的部署入口和其他选择

- **希望同时统一应用 OTLP 和节点日志**　使用 [Elastic OpenTelemetry 官方 Kubernetes 部署](https://www.elastic.co/docs/solutions/observability/get-started/opentelemetry/use-cases/kubernetes/deployment)。按 [版本矩阵](https://www.elastic.co/docs/solutions/observability/get-started/opentelemetry/use-cases/kubernetes/prerequisites-compatibility) 选择兼容的 `opentelemetry-kube-stack` 版本，使用与 Stack 同版本的 Elastic values 文件。应用使用 OTLP，节点用 `filelog`，日志由 Gateway 的 Elasticsearch exporter 写入 ES。通过 [Collector 的 JSON 解析和排除规则](https://www.elastic.co/docs/reference/edot-collector/config/configure-logs-collection) 避免重复，默认使用 [`logs-*.otel-*` 数据流](https://www.elastic.co/docs/reference/opentelemetry/data-streams)，显式设定删除期限。按需要配置[持久发送队列](https://opentelemetry.io/docs/collector/resiliency/)。这条路线适合接受更多标准组件来换取统一管理的团队。
- **希望通过界面管理多类采集策略**　可选 [Fleet 管理的 Elastic Agent](https://www.elastic.co/docs/reference/fleet/beats-agent-comparison)，配 [Kubernetes 容器日志](https://www.elastic.co/docs/reference/integrations/kubernetes/container-logs) 和 [MySQL 集成](https://www.elastic.co/docs/reference/integrations/mysql)。管理面增加 Fleet Server，适合集中管策略和集成包的场景。
- **希望进一步减少自运维**　保留 Elasticsearch 和 Kibana 可选 Elastic Cloud Hosted 的托管 OTLP 入口。可接受更换查询后端时，[阿里云 SLS 与 LoongCollector](https://help.aliyun.com/zh/sls/collect-kubernetes-cluster-text-logs-daemonset) 支持自建 K8s 和 ACK，改用 SLS 检索，另需评估日志出网及费用。

**新系统验收**　验证新 Pod 无须改采集清单、每条测试日志仅入库一次、容器重启和轮转后能续读、长异常栈符合预期限值、Higress 状态码可按字段查询、慢 SQL 能按事件查询、ES 短时不可用后能补发，以及到期数据确实删除。旧索引、旧文档 ID 和旧字段名均不作为验收条件。
