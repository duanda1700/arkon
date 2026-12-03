// ═══════════════════════════════════════════════════════════════════════════
// ArKon Harness 运行时管理页（M5a）：WebUI runtime 徽章 + 多 profile gateway
// 状态卡片 + Start/Stop/Restart。数据走 /api/harness/status 与
// /api/harness/profiles/<name>/gateway/<action>（M5b 日志抽屉另行加入）。
// 注意：全局 api() 成功时直接返回 JSON 载荷，非 2xx 时抛 Error——统一经
// _hApi() 封装为 {error} 对象后再做判断。CSS 复用 MCP 平台页的 mcp-* 类。
// ═══════════════════════════════════════════════════════════════════════════

const _HARNESS = {
  status: null, loading: false, loadedOnce: false,
  busy: {},                 // profile -> true（操作进行中）
  pollTimer: null,
  lastRefresh: null
};

async function _hApi(path, opts = {}) {
  try { return await api(path, opts); }
  catch (e) { return { error: (e && e.message) ? e.message : String(e) }; }
}

function _hEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}

// running→绿 / stale→黄 / stopped→灰 / external→蓝
function _hDotHtml(state, fresh) {
  const color = { running: '#22c55e', stale: '#eab308', stopped: '#6b7280', external: '#3b82f6' }[state] || '#6b7280';
  const title = state + (fresh === false ? ' (state file stale)' : '');
  return '<span class="mcp-dot" style="background:' + color + '" title="' + _hEsc(title) + '"></span>';
}

function _hStateLabel(row) {
  if (row.state === 'running') return row.fresh ? 'running' : 'running (stale)';
  if (row.state === 'external') return 'external';
  return row.state || 'unknown';
}

async function loadHarnessStatus(force) {
  const els = _hContainers();
  if (_HARNESS.loading) return;
  _HARNESS.loading = true;
  try {
    const res = await _hApi('/api/harness/status');
    if (res.error) throw new Error(res.error);
    _HARNESS.status = res;
    _HARNESS.lastRefresh = new Date();
    _HARNESS.loadedOnce = true;
    _hRender();
  } catch (e) {
    if (force) {
      const msg = '<div class="mcp-card"><div class="mcp-badge err">状态不可用</div>'
        + '<div class="mcp-muted" style="margin-top:8px">' + _hEsc(e.message || e) + '</div></div>';
      [els.side, els.wide].forEach(function (el) { if (el) el.innerHTML = msg; });
    }
  } finally {
    _HARNESS.loading = false;
  }
}

// 双容器职责拆分（对齐 MCP 页模式）：侧栏（窄）= 概览摘要 + profile 紧凑列表；
// 主视图（宽）= 完整概览 + 带操作的 Profiles 表格。
function _hContainers() {
  return {
    side: document.getElementById('harnessMainContent'),
    wide: document.getElementById('harnessMainContentWide')
  };
}

// ── 渲染 ──
function _hRender() {
  const els = _hContainers();
  if (!els.side && !els.wide) return;
  const st = _HARNESS.status || {};
  const profiles = st.profiles || [];
  const runtime = st.runtime || {};
  const running = profiles.filter(function (p) { return p.state === 'running'; }).length;
  const managed = profiles.filter(function (p) { return p.managed; }).length;

  const driftBadge = runtime.runtime_drift
    ? '<span class="mcp-badge err" title="' + _hEsc(runtime.detail || '') + '">runtime drift — 需重启 WebUI</span>'
    : (runtime.revision ? '<span class="mcp-badge ok">runtime ok</span>' : '<span class="mcp-badge">revision 未知</span>');

  if (els.side) els.side.innerHTML = _hRenderSide(profiles, running, managed, driftBadge);
  if (els.wide) {
    const html =
      '<div class="mcp-card">'
      + '<div class="mcp-section-title">概览</div>'
      + '<div class="mcp-grid">'
      + '<div class="mcp-stat"><div class="mcp-stat-value">' + _hEsc(runtime.revision || '-') + '</div><div class="mcp-stat-label">WebUI Runtime</div></div>'
      + '<div class="mcp-stat"><div class="mcp-stat-value">' + running + ' / ' + profiles.length + '</div><div class="mcp-stat-label">Gateway Running</div></div>'
      + '<div class="mcp-stat"><div class="mcp-stat-value">' + managed + ' / ' + profiles.length + '</div><div class="mcp-stat-label">可管理（WebUI 本地 CLI）</div></div>'
      + '<div class="mcp-stat"><div class="mcp-stat-value" style="font-size:13px;line-height:34px">' + (_HARNESS.lastRefresh ? _HARNESS.lastRefresh.toLocaleTimeString() : '-') + '</div><div class="mcp-stat-label">最后刷新</div></div>'
      + '</div>'
      + '<div style="margin-top:10px">' + driftBadge
      + (runtime.runtime_drift && runtime.detail ? '<div class="mcp-muted" style="margin-top:6px">' + _hEsc(runtime.detail) + '</div>' : '')
      + '</div></div>'
      + '<div class="mcp-card"><div class="mcp-section-title">Profiles</div>'
      + '<div style="overflow-x:auto">'
      + _hRenderProfiles(profiles)
      + '</div></div>';
    els.wide.innerHTML = html;
  }
}

// 侧栏紧凑视图：运行数摘要 + profile 状态行（无操作按钮，操作在主视图）
function _hRenderSide(profiles, running, managed, driftBadge) {
  const rows = profiles.map(function (p) {
    return '<div style="display:flex;align-items:center;gap:6px;padding:4px 0;border-bottom:1px solid var(--border, #2a2a2a)">'
      + '<span style="flex:1;font-size:12px">' + _hDotHtml(p.state, p.fresh) + ' <b>' + _hEsc(p.name) + '</b></span>'
      + (p.name === (_HARNESS.status || {}).active_profile ? '<span class="mcp-badge ok">active</span>' : '')
      + (p.state === 'running' ? '<span class="mcp-kv">运行中</span>' : '<span class="mcp-kv" style="color:var(--muted)">' + _hStateLabel(p) + '</span>')
      + '</div>';
  }).join('') || '<div class="mcp-muted">暂无 profile</div>';
  return '<div class="mcp-card">'
    + '<div class="mcp-section-title">Gateway 状态</div>'
    + '<div class="mcp-kv">运行中 ' + running + ' / ' + profiles.length + ' · 可管理 ' + managed + ' / ' + profiles.length + '</div>'
    + '<div style="margin-top:6px">' + driftBadge + '</div>'
    + '</div>'
    + '<div class="mcp-card"><div class="mcp-section-title">Profiles</div>' + rows
    + '<div class="mcp-muted" style="margin-top:6px">Start/Stop/Restart 操作请在右侧主视图进行。</div></div>';
}

function _hRenderProfiles(profiles) {
  if (!profiles.length) return '<div class="mcp-muted">暂无 profile</div>';
  const activeName = (_HARNESS.status || {}).active_profile || '';
  return '<table class="mcp-table"><tr><th>状态</th><th>Profile</th><th>PID</th><th>状态文件</th><th>Active Agents</th><th style="min-width:200px">操作</th></tr>'
    + profiles.map(function (p) {
      const isBusy = !!_HARNESS.busy[p.name];
      const canStart = p.managed && p.state !== 'running' && p.state !== 'external';
      const canStop = p.managed && p.state === 'running';
      const canRestart = p.managed && p.state !== 'external';
      const btn = function (label, enabled, fn, cls) {
        if (!enabled) return '<button class="mcp-btn" disabled>' + label + '</button>';
        if (isBusy) return '<button class="mcp-btn" disabled>…</button>';
        return '<button class="mcp-btn ' + (cls || '') + '" onclick="' + fn + '(\'' + _hEsc(p.name) + '\')">' + label + '</button>';
      };
      const badge = p.name === activeName ? '<span class="mcp-badge ok">✱ active</span>'
        : (p.is_default ? '<span class="mcp-badge">default</span>' : '');
      const managedBadge = p.managed ? '' : '<span class="mcp-badge">外部托管</span>';
      const stateFile = p.updated_at
        ? '<span class="mcp-kv">' + _hEsc(String(p.updated_at).replace('T', ' ')) + '</span>' + (p.fresh ? '' : ' <span class="mcp-badge">stale</span>')
        : '-';
      const hint = (!p.managed && p.start_command)
        ? '<div class="mcp-muted" style="font-size:11px;margin-top:4px">CLI: ' + _hEsc(p.start_command) + '</div>' : '';
      return '<tr>'
        + '<td>' + _hDotHtml(p.state, p.fresh) + _hStateLabel(p) + managedBadge + '</td>'
        + '<td><span style="font-weight:600">' + _hEsc(p.name) + '</span>' + badge + hint + '</td>'
        + '<td>' + (p.pid != null ? p.pid : '-') + '</td>'
        + '<td>' + stateFile + '</td>'
        + '<td>' + (p.active_agents != null ? p.active_agents : '-') + '</td>'
        + '<td style="white-space:nowrap">'
        + btn('Start', canStart, 'harnessGatewayStart')
        + btn('Stop', canStop, 'harnessGatewayStop', 'danger')
        + btn('Restart', canRestart, 'harnessGatewayRestart')
        + '</td></tr>';
    }).join('') + '</table>';
}

// ── 生命周期操作 ──
function harnessGatewayAction(profile, action, confirmText) {
  if (_HARNESS.busy[profile]) return;
  if (confirmText && !window.confirm(confirmText)) return;
  _HARNESS.busy[profile] = true;
  _hRender();
  _hApi('/api/harness/profiles/' + encodeURIComponent(profile) + '/gateway/' + action, {
    method: 'POST',
    body: JSON.stringify({})
  }).then(function (res) {
    if (res.error) {
      showToast('gateway ' + action + ' 失败: ' + (res.error || ''), null, 'error');
    } else if (res.status === 'in_progress') {
      showToast('gateway ' + action + ' 进行中，等待状态收敛');
    } else {
      showToast('gateway ' + action + ' 已完成');
    }
  }).catch(function () {
    showToast('gateway ' + action + ' 失败', null, 'error');
  }).finally(function () {
    _HARNESS.busy[profile] = false;
    setTimeout(loadHarnessStatus, 1500);   // 操作后主动刷新，等待状态收敛
    setTimeout(loadHarnessStatus, 4000);
  });
}

function harnessGatewayStart(profile) {
  harnessGatewayAction(profile, 'start');
}
function harnessGatewayStop(profile) {
  harnessGatewayAction(profile, 'stop', '确认停止 profile「' + profile + '」的 gateway？');
}
function harnessGatewayRestart(profile) {
  harnessGatewayAction(profile, 'restart', '确认重启 profile「' + profile + '」的 gateway？');
}

// ── 轮询：15s，仅面板可见时 ──
function _harnessPollTick() {
  if (typeof _currentPanel !== 'undefined' && _currentPanel === 'harness'
    && !document.hidden && !_HARNESS.loading) {
    loadHarnessStatus();
  }
}

// defer 加载完成即启动定时器；tick 内部自行判断面板是否可见
(function () {
  if (_HARNESS.pollTimer) return;
  _HARNESS.pollTimer = setInterval(_harnessPollTick, 15000);
})();
