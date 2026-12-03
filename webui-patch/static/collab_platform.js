// ═══════════════════════════════════════════════════════════════════════════
// ArKon 多 Agent 协作面板（M6b）：委派链聚合视图。
// 数据走 /api/collab/status（async_delegations + sessions 只读投影）与
// /api/collab/delegations/<id>/stop（平台级手动中断）。CSS 复用 MCP/Harness
// 页的 mcp-* 类；全局 api() 成功直接返回 JSON 载荷、非 2xx 抛 Error。
// ═══════════════════════════════════════════════════════════════════════════

const _COLLAB = {
  status: null, loading: false,
  pollTimer: null,
  lastRefresh: null
};

async function _cApi(path, opts = {}) {
  try { return await api(path, opts); }
  catch (e) { return { error: (e && e.message) ? e.message : String(e) }; }
}

function _cEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}

function _cContainers() {
  return {
    side: document.getElementById('collabMainContent'),
    wide: document.getElementById('collabMainContentWide')
  };
}

// active→橙 / completed→绿 / failed→红 / 其他→灰
function _cDot(state) {
  const color = { running: '#f59e0b', finalizing: '#f59e0b', stalling: '#f59e0b', completed: '#22c55e', delivered: '#22c55e', failed: '#ef4444', interrupted: '#eab308', abandoned: '#6b7280' }[state] || '#6b7280';
  return '<span class="mcp-dot" style="background:' + color + '" title="' + _cEsc(state) + '"></span>';
}

function _cDuration(sec) {
  if (sec == null) return '-';
  if (sec < 90) return sec + 's';
  return Math.round(sec / 60) + 'm';
}

async function loadCollabStatus(force) {
  if (_COLLAB.loading) return;
  _COLLAB.loading = true;
  try {
    const res = await _cApi('/api/collab/status');
    if (res.error) throw new Error(res.error);
    _COLLAB.status = res;
    _COLLAB.lastRefresh = new Date();
    _cRender();
  } catch (e) {
    if (force) {
      const msg = '<div class="mcp-card"><div class="mcp-badge err">委派状态不可用</div>'
        + '<div class="mcp-muted" style="margin-top:8px">' + _cEsc(e.message || e) + '</div></div>';
      const els = _cContainers();
      [els.side, els.wide].forEach(function (el) { if (el) el.innerHTML = msg; });
    }
  } finally {
    _COLLAB.loading = false;
  }
}

// ── 渲染 ──
// 双容器职责拆分（对齐 MCP 页模式）：侧栏（窄）= 摘要数字 + 活跃委派紧凑列表；
// 主视图（宽）= 完整概览 + 委派链表格。
function _cRender() {
  const els = _cContainers();
  if (!els.side && !els.wide) return;
  const st = _COLLAB.status || {};
  const ov = st.overview || {};
  const rooms = ov.rooms || {};
  const delegations = st.delegations || [];
  const roomStat = rooms && rooms.rooms !== undefined
    ? '<div class="mcp-stat"><div class="mcp-stat-value">' + (rooms.active_discussions || 0) + ' / ' + (rooms.rooms || 0) + '</div><div class="mcp-stat-label">群聊讨论中 / 房间数</div></div>'
      + '<div class="mcp-stat"><div class="mcp-stat-value">' + (rooms.queued_turns || 0) + '</div><div class="mcp-stat-label">群聊待回复轮次</div></div>'
    : '';

  if (els.side) els.side.innerHTML = _cRenderSide(delegations, ov);

  const html =
    '<div class="mcp-card">'
    + '<div class="mcp-section-title">概览</div>'
    + '<div class="mcp-grid">'
    + '<div class="mcp-stat"><div class="mcp-stat-value">' + (ov.active || 0) + '</div><div class="mcp-stat-label">活跃委派</div></div>'
    + '<div class="mcp-stat"><div class="mcp-stat-value">' + (ov.total || 0) + '</div><div class="mcp-stat-label">委派总数（近 ' + delegations.length + ' 条投影）</div></div>'
    + roomStat
    + '<div class="mcp-stat"><div class="mcp-stat-value" style="font-size:13px;line-height:34px">' + (_COLLAB.lastRefresh ? _COLLAB.lastRefresh.toLocaleTimeString() : '-') + '</div><div class="mcp-stat-label">最后刷新</div></div>'
    + '</div>'
    + '<div class="mcp-muted" style="margin-top:8px">编排者-执行者拓扑（仅一层委派）：coordinator 会话经 delegate_task 委派 worker profile，此处聚合委派链与结果投递状态。</div>'
    + '</div>'
    + '<div class="mcp-card"><div class="mcp-section-title">委派链</div>'
    + '<div style="overflow-x:auto">'
    + _cRenderTable(delegations)
    + '</div></div>';
  els.wide.innerHTML = html;
}

// 侧栏紧凑视图：活跃委派摘要行（详情与中断操作在主视图）
function _cRenderSide(delegations, ov) {
  const actives = delegations.filter(function (d) { return d.active; });
  const rows = actives.length
    ? actives.map(function (d) {
        const targets = (d.targets || []).map(function (t) {
          return _cEsc(t.profile || t.goal.slice(0, 20));
        }).join('、') || '-';
        return '<div style="display:flex;align-items:center;gap:6px;padding:4px 0;border-bottom:1px solid var(--border, #2a2a2a)">'
          + _cDot(d.state) + '<span class="mcp-kv" style="flex:1;font-size:12px" title="' + _cEsc(d.delegation_id) + '">'
          + _cEsc(String(d.delegation_id || '').slice(0, 8)) + ' → ' + targets + '</span></div>';
      }).join('')
    : '<div class="mcp-muted">当前无活跃委派</div>';
  return '<div class="mcp-card">'
    + '<div class="mcp-section-title">协作概览</div>'
    + '<div class="mcp-kv">活跃委派 ' + (ov.active || 0) + ' · 总数 ' + (ov.total || 0) + '</div>'
    + '</div>'
    + '<div class="mcp-card"><div class="mcp-section-title">活跃委派链</div>' + rows
    + '<div class="mcp-muted" style="margin-top:6px">完整委派链与 Stop 操作请在右侧主视图查看。</div></div>';
}

function _cRenderTable(rows) {
  if (!rows.length) {
    return '<div class="mcp-muted">暂无委派记录 — 在 coordinator 会话中调用 delegate_task（background）后此处会出现委派链。</div>';
  }
  return '<table class="mcp-table"><tr><th>状态</th><th>委派</th><th>Coordinator</th><th>目标</th><th>耗时</th><th>Worker 会话</th><th>结果</th><th style="min-width:90px">操作</th></tr>'
    + rows.map(function (d) {
      const parent = d.parent || {};
      const targets = (d.targets || []).map(function (t) {
        return '<div class="mcp-kv">' + (t.profile ? '<b>' + _cEsc(t.profile) + '</b> ← ' : '') + _cEsc(t.goal.slice(0, 80)) + '</div>';
      }).join('') || '-';
      const children = (d.children || []).map(function (c) {
        return '<div class="mcp-kv" title="' + _cEsc(c.title) + '">' + _cEsc(c.profile || c.title.slice(0, 24))
          + ' · in ' + (c.input_tokens || 0) + ' · out ' + (c.output_tokens || 0)
          + (c.ended_at ? ' · 已结束' : ' · 运行中') + '</div>';
      }).join('') || '<span class="mcp-muted">无（同步委派或未落库）</span>';
      const summaries = (d.result_summaries || []).map(function (s) {
        return '<div class="mcp-kv" title="' + _cEsc(s) + '">' + _cEsc(s.slice(0, 90)) + '</div>';
      }).join('') || '<span class="mcp-muted">-</span>';
      const delivered = d.delivery_state && d.delivery_state !== 'pending'
        ? ' <span class="mcp-badge">' + _cEsc(d.delivery_state) + '</span>' : '';
      const stopBtn = d.active
        ? '<button class="mcp-btn danger" onclick="collabStopDelegation(\'' + _cEsc(d.delegation_id) + '\')">Stop</button>'
        : '<button class="mcp-btn" disabled>-</button>';
      return '<tr>'
        + '<td>' + _cDot(d.state) + _cEsc(d.state || '?') + delivered + '</td>'
        + '<td class="mcp-kv">' + _cEsc(d.delegation_id) + '</td>'
        + '<td><span title="' + _cEsc(parent.session_id) + '">' + _cEsc(parent.title || parent.session_id) + '</span>'
        + (parent.profile ? '<div class="mcp-kv">' + _cEsc(parent.profile) + '</div>' : '') + '</td>'
        + '<td style="max-width:260px">' + targets + '</td>'
        + '<td>' + _cDuration(d.duration_seconds) + '</td>'
        + '<td style="max-width:220px">' + children + '</td>'
        + '<td style="max-width:220px">' + summaries + '</td>'
        + '<td>' + stopBtn + '</td></tr>';
    }).join('') + '</table>';
}

// ── 手动中断 ──
function collabStopDelegation(delegationId) {
  if (!window.confirm('确认中断委派 ' + delegationId + '？子代理将在下一个迭代边界停止，部分结果仍会投递回 coordinator 会话。')) return;
  _cApi('/api/collab/delegations/' + encodeURIComponent(delegationId) + '/stop', {
    method: 'POST',
    body: JSON.stringify({})
  }).then(function (res) {
    if (res.error) {
      showToast('中断失败: ' + (res.error || ''), null, 'error');
    } else {
      showToast('已请求中断（' + (res.interrupted || 0) + ' 个运行中委派）');
    }
    setTimeout(loadCollabStatus, 1500);
  });
}

// ── 轮询：15s，仅面板可见时 ──
function _collabPollTick() {
  if (typeof _currentPanel !== 'undefined' && _currentPanel === 'collab'
    && !document.hidden && !_COLLAB.loading) {
    loadCollabStatus();
  }
}

(function () {
  if (_COLLAB.pollTimer) return;
  _COLLAB.pollTimer = setInterval(_collabPollTick, 15000);
})();
