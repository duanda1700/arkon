# ArKon WebUI 补丁镜像：在官方镜像基础上注入 MCP 平台管理页补丁。
# 补丁写入 /apptoo（init 脚本每次启动 rsync /apptoo → /app），
# 因此重启 / 重建容器后补丁依然生效。
FROM ghcr.io/nesquena/hermes-webui:latest

COPY api/mcp_platform.py /apptoo/api/mcp_platform.py
COPY api/routes.py /apptoo/api/routes.py
COPY api/harness_platform.py /apptoo/api/harness_platform.py
COPY api/collab_platform.py /apptoo/api/collab_platform.py
COPY api/group_chat.py /apptoo/api/group_chat.py
COPY static/index.html /apptoo/static/index.html
COPY static/panels.js /apptoo/static/panels.js
COPY static/mcp_platform.js /apptoo/static/mcp_platform.js
COPY static/harness_platform.js /apptoo/static/harness_platform.js
COPY static/collab_platform.js /apptoo/static/collab_platform.js
COPY static/group_chat.js /apptoo/static/group_chat.js

# ArKon M8a：QwenCode CLI 异构成员运行时（Node 20 + @qwen-code/qwen-code）。
# Debian trixie 源自带 Node 20.x；apt/npm 换国内镜像避免 TLS 超时导致构建失败。
RUN set -eux; \
    sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends nodejs npm; \
    rm -rf /var/lib/apt/lists/*; \
    npm install -g @qwen-code/qwen-code --registry=https://registry.npmmirror.com; \
    qwen --version
