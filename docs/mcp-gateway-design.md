# ArKon MCP 统管网关与管理平台设计

> 状态：设计稿 v0.1（待评审）
> 关联：ArKon = 基于 Hermes Agent v0.22.5 + Hermes WebUI 的 agent 运行平台
> 目标读者：ArKon 项目组

## 1. 背景与目标

ArKon 定位为 agent 运行平台，多用户、多 profile、多 agent 并存。MCP（Model Context Protocol）是平台接入外部能力（企业内部系统、数据服务、工具链）的标准通道，必须由**平台统一集成与治理**，而非各 profile 各自为政。

**目标**：

1. 建立平台级 **MCP 网关**：所有 agent 只连接网关一个入口，upstream MCP server 由平台托管/代理
2. 建立 **MCP 注册中心**：server 注册、配置、密钥、版本在平台层统一管理
3. 建立 **治理能力**：探活健康监控、server 级与工具级授权、全量调用审计（三级等保）
4. 提供 **WebUI 管理页**：管理员在浏览器内完成注册、分配、探活、审计查看

**非目标**（本期）：

- 不在 Web 前端做 MCP server 开发 IDE（开发走 `hermes mcp` CLI + `optional-mcps/` 模板）
- 不改变 hermes agent 的 MCP 客户端实现（agent 侧零代码改动）

## 2. 现状分析

### 2.1 hermes agent 的 MCP 运行模型（代码事实）

| 事实 | 位置 |
|---|---|
| 配置源：每个 profile 的 `config.yaml` → `mcpServers` | `hermes_cli/mcp_config.py` |
| 传输协议：stdio / SSE / **Streamable HTTP**（含 header 认证、OAuth） | `tools/mcp_tool_transport.py:414,534,572` |
| 连接账本 per-profile 隔离，键 `(profile_home_key, name)` | `webui/api/mcp_runtime.py` |
| 配置写入有事务保护；WebUI 有 toggle/reload 端点 | `hermes_cli/mcp_config.py`、`/api/mcp/servers` |
| 会话级动态 MCP（editor MCP，最多 16 个，会话状态） | `gateway/session_local_mcp.py` |
| 内置模板库 | `optional-mcps/`（如 unreal-engine） |

### 2.2 WebUI 管理面现状与差距

- Settings 内 MCP 区块：**只读列表 + 开关 + 删除 + 工具清单搜索**；无新增/编辑表单；文案明示 "Edit config.yaml and restart Hermes"
- 无探活（WebUI 不启动、不探测 server）
- 无平台级注册中心、授权、审计

**结论**：管理功能半残 + 散配模型无法支撑平台化治理，需要网关模式重构。

### 2.3 业界参照

Claude Desktop / Cherry Studio 等：表单式 server 管理（三种传输 + env 编辑）+ 连接探活状态灯 + 工具浏览。企业 agent 平台（如阿里百炼、字节日 helm 类产品）普遍采用 **MCP 网关/Hub** 收口：统一注册、鉴权、审计、限流。ArKon 选择后者。

## 3. 总体架构

```
┌────────────────────────────  WebUI (现有容器)  ───────────────────────────┐
│  聊天 / Sessions / Settings …          │  ★ 新增：MCP 平台管理页            │
└───────────────────────────────────────┼──────────────────────────────────┘
                                        │ 控制面 REST（注册/授权/审计查询）
                                        ▼
┌──────────────────────  arkon-mcp-gateway（新容器）───────────────────────┐
│  数据面（MCP 协议）                  │  控制面（REST API）                  │
│  ├─ /mcp  Streamable HTTP 端点       │  ├─ /api/gateway/servers  注册 CRUD │
│  ├─ 会话/连接管理，per-profile token  │  ├─ /api/gateway/servers/{n}/health │
│  ├─ 工具聚合与命名空间 server.tool   │  ├─ /api/gateway/acl       授权管理 │
│  ├─ 工具级 ACL 拦截                  │  ├─ /api/gateway/audit     审计查询 │
│  └─ 全量审计中间件（append-only）    │  └─ /api/gateway/status    网关自检 │
└──────────────┬───────────────────────────────────────────────────────────┘
               │ upstream 连接
   ┌───────────┼───────────────────────┐
   ▼ stdio（网关托管子进程）     ▼ HTTP/SSE（反代）
┌──────────┐ ┌──────────┐      ┌──────────────────┐
│ 仿真数据  │ │ AD/LDAP  │ ...  │ 外部 MCP 服务     │
│ MCP server│ │ MCP server│      │（受出网策略管控）│
└──────────┘ └──────────┘      └──────────────────┘

agent 接入：各 profile 的 config.yaml 只保留一条 mcpServers 条目指向网关
（平台自动注入 + per-profile token），替换现散配模式。
```

## 4. 核心设计决策

### D1 对外协议：Streamable HTTP

hermes MCP 客户端原生支持（`streamablehttp_client`），带 header 鉴权。网关暴露标准 MCP Streamable HTTP 端点 `/mcp`，agent 侧**零改动**。兼容性回退：网关同时提供 SSE 端点（旧客户端）。

### D2 网关进程形态：独立容器

新服务 `arkon-mcp-gateway`（Python 3.12 + FastAPI + 官方 `mcp` SDK），独立于 WebUI 容器部署。理由：网关是数据面长驻服务，与 WebUI 生命周期、扩缩容、故障域解耦；WebUI 重启不应中断已建立的 MCP 会话。

### D3 upstream 连接模型

| upstream 类型 | 网关行为 |
|---|---|
| stdio | 网关托管子进程（fork + 长驻连接），崩溃自动重启，健康上报 |
| HTTP / SSE | 网关反代，连接复用（连接池），上游故障熔断 |

工具聚合命名空间：`{server_name}.{tool_name}`（server 名在注册中心全局唯一）；资源与 prompt 同规则。upstream 重名/冲突在注册时校验拒绝。

### D4 agent 接入方式：平台自动注入

平台按 profile 授权结果，事务写入该 profile 的 config.yaml——仅一条 `mcpServers` 条目指向网关（`type: http`，url 指向网关 `/mcp`，header 携带 per-profile token）。此后：

- profile 的 MCP 工具集 = 网关侧该 profile 被授权的（server, tool）集合的实时投影
- 授权变更经网关立即生效，**无需重启 agent**（网关在 tools/list 时按 token 过滤）
- 保留 hermes 会话级 editor MCP 能力不受影响（网关之外的部分照旧）

### D5 注册中心与存储：SQLite

沿用 hermes 技术栈（零新增中间件）。三张核心表 + 一张审计表（见 §5）。**密钥/env 加密存储**（AES-256-GCM，主密钥来自环境变量/密钥文件，等保要求），解密仅发生在网关进程内存。

### D6 授权模型

两级 ACL，主体为 profile（用户经 profile 归属）：

- **server 级**：profile ↔ server 的可用授权（分配/回收）
- **工具级**：可选 deny-list / allow-list，按 `{server}.{tool}` 粒度覆盖 server 级授权

默认拒绝（deny by default）：未显式授权的 server，profile 不可见。

### D7 审计：网关侧全量留痕

网关在数据面拦截所有 `tools/call`（及 `tools/list`、resources 读写）：

- 记录：时间、调用者（profile、用户、会话 ID）、目标 `{server}.{tool}`、参数（全量 JSON，超限截断+哈希）、结果状态、时延、网关决策（allow/deny）
- 存储：独立审计 SQLite（WAL 模式），**append-only**（应用层不提供 UPDATE/DELETE），按天滚动归档
- 查询：控制面 REST 分页查询 + 管理页审计视图（按 profile/server/tool/时间过滤）

### D8 管理页：WebUI 内新增一级页面

在 WebUI nav rail 新增「MCP 平台」入口（非 Settings 子面板），页面分区见 §7。前端沿用现有 vanilla JS 面板模式（panels.js），控制面 API 走 WebUI 后端反向代理至网关（复用 WebUI 的登录鉴权与 CSRF，避免二次认证）。

## 5. 数据模型（核心表）

```sql
-- MCP server 注册表
CREATE TABLE mcp_server (
  name        TEXT PRIMARY KEY,          -- 全局唯一，命名空间前缀
  transport   TEXT CHECK(transport IN ('stdio','http','sse')),
  command     TEXT,  args_json TEXT,     -- stdio
  url         TEXT,                      -- http/sse
  env_enc     BLOB,                      -- 加密的环境变量/密钥
  headers_enc BLOB,                      -- http/sse 认证头
  description TEXT,
  enabled     INTEGER DEFAULT 1,
  version     TEXT,
  created_at  TEXT, updated_at TEXT
);

-- 授权：profile ↔ server / tool
CREATE TABLE mcp_acl (
  id          INTEGER PRIMARY KEY,
  profile_key TEXT NOT NULL,             -- hermes profile_home_key
  server_name TEXT NOT NULL,
  tool_pattern TEXT DEFAULT '*',         -- '{server}.{tool}'，支持通配；'*' 全量
  effect      TEXT CHECK(effect IN ('allow','deny')),
  granted_by  TEXT, created_at TEXT,
  UNIQUE(profile_key, server_name, tool_pattern, effect)
);

-- 健康状态（网关内存为主，落库最近快照）
CREATE TABLE mcp_health (
  server_name TEXT PRIMARY KEY,
  status      TEXT CHECK(status IN ('healthy','degraded','down','disabled')),
  tool_count  INTEGER, latency_ms INTEGER, last_probe_at TEXT, detail TEXT
);

-- 调用审计（append-only）
CREATE TABLE mcp_audit (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          TEXT, profile_key TEXT, user_id TEXT, session_id TEXT,
  server_name TEXT, tool_name TEXT,
  args_json   TEXT,                      -- 超限截断 + args_hash
  args_hash   TEXT,
  decision    TEXT CHECK(decision IN ('allow','deny')),
  status      TEXT,                      -- ok / tool_error / gateway_error
  latency_ms  INTEGER
);
```

## 6. 控制面 API（WebUI 后端代理至网关，前缀 `/api/gateway`）

| 端点 | 方法 | 说明 |
|---|---|---|
| `/api/gateway/servers` | GET/POST | 列表（含健康快照）/ 注册 |
| `/api/gateway/servers/{name}` | GET/PATCH/DELETE | 详情（密钥脱敏）/ 更新 / 注销（先检查引用） |
| `/api/gateway/servers/{name}/health` | POST | 手动探活（tools/list 试连） |
| `/api/gateway/servers/{name}/tools` | GET | 该 server 工具清单（含 schema） |
| `/api/gateway/acl` | GET/POST/DELETE | 授权矩阵查询 / 授予 / 回收 |
| `/api/gateway/audit` | GET | 审计分页查询（多条件过滤） |
| `/api/gateway/status` | GET | 网关自检（版本、连接数、upstream 汇总） |
| `/api/gateway/profiles/{key}/config` | POST | 生成/下发该 profile 的 config.yaml 注入 |

## 7. 管理页 UI（WebUI「MCP 平台」页）

| 区块 | 内容 |
|---|---|
| 概览 | 网关状态卡（连接数、upstream 健康、今日调用量、deny 次数） |
| Server 注册表 | 列表（状态灯 healthy/degraded/down、传输类型、工具数、版本）、注册/编辑表单（三传输切换 + env 键值编辑器 + 连接测试按钮）、注销 |
| 工具清单 | 按 server 分组浏览 + 全局搜索（复用现有 mcpToolList 交互模式），标注 schema 摘要 |
| 授权矩阵 | 行=server/tool，列=profile；allow/deny 单元格点击切换；变更即时生效提示 |
| 审计日志 | 时间线表格，过滤条（profile/server/tool/decision/时间范围），导出 CSV |
| Profile 接入 | 各 profile 的网关接入状态（token 签发时间、config.yaml 注入状态、重注入按钮） |

## 8. 安全与等保映射（三级）

| 等保要求 | 本设计落点 |
|---|---|
| 身份鉴别 | 管理面复用 WebUI 认证（+AD/LDAP）；agent↔网关 per-profile token；upstream 密钥加密存储 |
| 访问控制 | 默认拒绝 + 两级 ACL；管理操作（注册/授权/注销）独立权限点，仅管理员角色 |
| 安全审计 | 网关全量审计、append-only、防篡改、按天归档、可导出 |
| 数据完整性 | config.yaml 注入走 hermes 事务写入；注册变更事务化 + 版本号 |
| 剩余风险 | 网关为单点（二期做高可用）；出网外部 MCP 需配合防火墙策略 |

## 9. 部署方案

- **Windows 本地（Docker Desktop）**：`deploy/compose.webui.windows.yml` 增加 `arkon-mcp-gateway` 服务（本地开发同样容器化），数据卷 `../runtime/gateway`
- **Ubuntu 服务器**：`deploy/compose.webui.yml` 同步增加；网关端口仅绑定 `127.0.0.1`（与 WebUI 同机，agent 走内网/容器网络访问），管理流量全部经 WebUI 反代
- 网关镜像独立构建：`deploy/gateway/Dockerfile`（Python slim + mcp SDK，无 Node 依赖）

## 10. 里程碑

| 阶段 | 内容 | 产出 |
|---|---|---|
| M1 网关 MVP | 数据面（Streamable HTTP + stdio/http upstream 聚合 + token 鉴权 + 探活）、注册中心、server 级 ACL、config 注入 | 可用网关容器 + 最小控制面 |
| M2 管理页 | WebUI「MCP 平台」页全部区块 + 审计（全量留痕 + 查询 + 导出） | 管理闭环 |
| M3 工具级治理 | 工具级 ACL 生效拦截、限流、密钥轮换、审计增强（参数哈希校验） | 等保达标 |
| M4 演进 | 网关高可用（多实例 + 状态外置）、连接池共享、外部 MCP 出网白名单联动 | 平台化 |

## 11. 开放问题（评审时定）

1. profile token 的吊销时效：即时（网关校验每次请求）vs 缓存 TTL——建议即时，网关本就是每次连接的必经点
2. 审计参数全量存储的体量与脱敏策略（密码类字段掩码规则）——需定敏感字段清单
3. WebUI 与网关之间控制面调用的服务间认证（本机容器网络内 token vs mTLS）——建议容器网络内共享 secret 起步
4. 仿真数据/AD/LDAP 等 ArKon 自有 MCP server 的清单与优先级（影响 M1 验收场景）
