# ArKon — 多 Agent 协作平台

基于 Hermes Agent v0.22.5（commit `bf0203a794a0`）+ Hermes WebUI 的企业级二开，
把单 Agent 对话系统扩展为 **MCP 统管网关 + 多 Agent 群聊协作**平台。

## 里程碑

| 里程碑 | 内容 |
|---|---|
| M1 | ArKon MCP 统管网关：数据面 `/mcp`（per-profile token、审计、限流）+ 控制面 `/api/gateway` |
| M2 | WebUI MCP 平台管理页：MCP server 注册/健康探测/凭据管理 |
| M3 | Hermes Harness：gateway 进程生命周期管理（start/stop/restart、drift 检测） |
| M4 | 协作编排：coordinator → worker 的 `delegate_task` 一层委派拓扑与状态聚合 |
| M5 | WebUI Harness 管理面板 + runtime drift 治理 |
| M7a | 群聊多 Agent 协作面板：hosted room 创建/@提及消息/事件流 |
| M7b | 讨论编排边界：轮次/消息预算（ARKON_ROOM_MAX_ROUNDS/MESSAGES） |
| M7c | turn 执行闭环：driver worker loop + 每 turn 独立子进程执行（`ARKON_ROOM_EXECUTION=1`） |
| M8a | 成员异构运行时：per-member runtime 分发（Hermes 桥 / QwenCode CLI），runtime 注册表 + sidecar 映射 |

## 目录结构

```
webui-patch/     # WebUI 补丁镜像构建目录（全部二开代码）
  api/           #   mcp_platform.py / harness_platform.py / collab_platform.py / group_chat.py
  static/        #   对应前端 JS + index.html
  Dockerfile     #   官方镜像 + 补丁 + Node20/QwenCode
deploy/
  compose.webui.windows.yml   # Windows Docker Desktop 部署（当前使用）
  compose.webui.yml           # Ubuntu 22.04 部署
  gateway/       # ArKon MCP 网关源码（FastAPI + SQLite）
docs/
  mcp-gateway-design.md       # 网关设计文档
dev.ps1           # Windows 本地开发启动脚本
```

上游源码（`hermes-agent/`、`hermes-webui/`）不入库，本地 clone 后按上游版本锁定；
`runtime/` 为运行时数据（含密钥与用户数据），已 gitignore。

## 部署（Windows Docker Desktop）

```powershell
cd deploy
docker compose -f compose.webui.windows.yml up -d --build
```

- WebUI: http://127.0.0.1:8787
- MCP 网关控制面: http://127.0.0.1:9200/api/gateway（请求头 `x-admin-token`）
- 群聊执行闭环需模型服务：两处 config.yaml（`runtime/data/` 与 `runtime/data/profiles/worker1/`）
  的 `base_url`/`model` + compose 的 `ARKON_QWEN_*`（QwenCode 成员）指向实际端点

## 安全提醒

`compose.webui.windows.yml` 中 `ARKON_GATEWAY_ADMIN_TOKEN` 为演示值；
生产部署务必改为环境变量注入或密钥管理服务，且不要提交真实 token。
