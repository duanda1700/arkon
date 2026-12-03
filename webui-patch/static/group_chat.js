// ═══════════════════════════════════════════════════════════════════════════
// ArKon 群聊多 Agent 协作面板（M7a/M8a）：Hermes hosted room 接入层前端。
// 房间列表 + 聊天流（message.user / message.member / 系统事件）+ 建房表单
// （2-6 个 profile 成员，每个成员可选运行时：Hermes / CLI Agent 如 QwenCode）
// + @提及发送。turn 执行需模型凭据，queued 任务在聊天流中显示为「等待成员回复」。
// CSS 复用 mcp-* 类；全局 api() 成功直接返回 JSON 载荷、非 2xx 抛 Error。
// ═══════════════════════════════════════════════════════════════════════════

const _GC = {
  rooms: [], currentRoom: null,
  events: [], lastSeq: 0, pollTimer: null, polling: false,
  profiles: [], runtimes: [], formOpen: false, sending: false, settings: null
};

function _gcApi(path, opts = {}) {
  try { return api(path, opts); }
  catch (e) { return { error: (e && e.message) ? e.message : String(e) }; }
}

function _gcEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
  });
}

function _gcContainers() {
  return [document.getElementById('groupChatMainContent'), document.getElementById('groupChatMainContentWide')]
    .filter(Boolean);
}

function _gcTime(ts) {
  const t = Number(ts);
  if (!t) return '';
  return new Date(t * 1000).toLocaleTimeString();
}

// ── 数据 ──
async function loadGroupChat() {
  const res = await _gcApi('/api/group-chat/rooms');
  const st = await _gcApi('/api/group-chat/settings');
  if (!st.error) _GC.settings = st;
  if (res.error) {
    _gcContainers().forEach(function (el) {
      el.innerHTML = '<div class="mcp-card"><div class="mcp-badge err">群聊服务不可用</div>'
        + '<div class="mcp-muted" style="margin-top:8px">' + _gcEsc(res.error) + '</div></div>';
    });
    return;
  }
  _GC.rooms = res.rooms || [];
  if (_GC.currentRoom) {
    const still = _GC.rooms.find(function (r) { return r.room_id === _GC.currentRoom; });
    if (!still) _GC.currentRoom = null;
  }
  _gcRender();
}

async function loadGroupProfiles() {
  const res = await _gcApi('/api/group-chat/profiles');
  if (!res.error) {
    _GC.profiles = res.profiles || [];
    _GC.runtimes = res.runtimes || [];
  }
}

async function gcOpenRoom(roomId) {
  _GC.currentRoom = roomId;
  _GC.events = []; _GC.lastSeq = 0;
  _gcRender();
  await gcPollEvents();
}

async function gcPollEvents() {
  if (!_GC.currentRoom || _GC.polling) return;
  _GC.polling = true;
  try {
    const res = await _gcApi('/api/group-chat/rooms/' + encodeURIComponent(_GC.currentRoom)
      + '/events?since=' + _GC.lastSeq + '&limit=200');
    if (!res.error) {
      const rows = res.events || [];
      if (rows.length) {
        _GC.events = _GC.events.concat(rows);
        rows.forEach(function (e) { _GC.lastSeq = Math.max(_GC.lastSeq, Number(e.seq) || 0); });
        _gcRenderRoom();
      }
    }
  } finally { _GC.polling = false; }
}

async function gcSendText() {
  const input = document.getElementById('gcInput');
  if (!input || _GC.sending) return;
  const text = input.value.trim();
  if (!text || !_GC.currentRoom) return;
  _GC.sending = true;
  try {
    const res = await _gcApi('/api/group-chat/rooms/' + encodeURIComponent(_GC.currentRoom) + '/messages', {
      method: 'POST', body: JSON.stringify({ text: text, thread_id: 'main' })
    });
    if (res.error) { showToast('发送失败: ' + (res.error || ''), null, 'error'); }
    else { input.value = ''; await gcPollEvents(); }
  } finally { _GC.sending = false; }
}

async function gcCreateRoom() {
  const checked = (window._gcSelected || []).filter(Boolean);
  if (checked.length < 2 || checked.length > 6) { showToast('请选择 2-6 个成员 profile', null, 'error'); return; }
  const nameEl = document.getElementById('gcRoomName');
  const name = (nameEl && nameEl.value.trim()) || '协作群聊';
  const runtimeSel = window._gcRuntimeSel || {};
  const members = checked.map(function (p) {
    return { member_id: p, profile: p, handle: p,
      display_name: p === 'default' ? 'Coordinator' : p,
      runtime: runtimeSel[p] || 'hermes' };
  });
  const res = await _gcApi('/api/group-chat/rooms', { method: 'POST', body: JSON.stringify({ name: name, members: members }) });
  if (res.error) { showToast('创建失败: ' + (res.error || ''), null, 'error'); return; }
  _GC.formOpen = false; window._gcSelected = []; window._gcRuntimeSel = {};
  await loadGroupChat();
  if (res.room && res.room.room_id) gcOpenRoom(res.room.room_id);
  showToast('房间已创建');
}

async function gcDeleteRoom(roomId) {
  if (!window.confirm('解散房间 ' + roomId + '？聊天记录将被封存。')) return;
  const res = await _gcApi('/api/group-chat/rooms/' + encodeURIComponent(roomId) + '/delete', { method: 'POST', body: JSON.stringify({}) });
  if (res.error) { showToast('解散失败: ' + (res.error || ''), null, 'error'); return; }
  if (_GC.currentRoom === roomId) { _GC.currentRoom = null; _GC.events = []; }
  await loadGroupChat();
}

function gcToggleMember(name) {
  window._gcSelected = window._gcSelected || [];
  const i = window._gcSelected.indexOf(name);
  if (i >= 0) window._gcSelected.splice(i, 1); else window._gcSelected.push(name);
  const el = document.querySelector('[data-gc-profile="' + name + '"]');
  if (el) {
    const on = window._gcSelected.indexOf(name) >= 0;
    el.style.borderColor = on ? 'var(--accent, #6366f1)' : '';
    el.style.background = on ? 'rgba(99,102,241,0.08)' : '';
  }
  gcSyncRuntimes();
}

// ── M8a：每个选中成员的运行时选择（hermes / CLI Agent） ──
function _gcRuntimeLabel(id) {
  const row = (_GC.runtimes || []).find(function (r) { return r.id === id; });
  return row ? row.label : id;
}

function gcSetRuntime(profile, id) {
  window._gcRuntimeSel = window._gcRuntimeSel || {};
  window._gcRuntimeSel[profile] = id;
}

function gcSyncRuntimes() {
  const box = document.getElementById('gcFormRuntimes');
  if (!box) return;
  const sel = window._gcRuntimeSel || {};
  const options = (_GC.runtimes || []).filter(function (r) { return r.available; });
  box.innerHTML = (window._gcSelected || []).map(function (p) {
    const cur = sel[p] || 'hermes';
    const opts = options.map(function (r) {
      return '<option value="' + _gcEsc(r.id) + '"' + (r.id === cur ? ' selected' : '') + '>' + _gcEsc(r.label) + '</option>';
    }).join('');
    return '<label style="display:inline-flex;align-items:center;gap:4px;font-size:12px">'
      + _gcEsc(p) + ' <select class="mcp-input" style="width:auto;padding:2px 6px;font-size:12px" '
      + 'onchange="gcSetRuntime(\'' + _gcEsc(p) + '\', this.value)">' + opts + '</select></label>';
  }).join('') || '<span class="mcp-muted">未选择成员</span>';
}

function gcInsertMention(handle) {
  const input = document.getElementById('gcInput');
  if (!input) return;
  const cur = input.value;
  const at = cur.lastIndexOf('@');
  if (at >= 0 && cur.slice(at).match(/^@\S*$/)) {
    input.value = cur.slice(0, at) + '@' + handle + ' ';
  } else {
    input.value = (cur ? cur + ' ' : '') + '@' + handle + ' ';
  }
  input.focus();
}

// ── 渲染 ──
// 双容器职责拆分（对齐 MCP 页模式）：侧栏（窄）= 房间列表 + 新建表单；
// 主视图（宽）= 选中房间的完整聊天交互。不再把同一份内容灌进两个容器。
function _gcRender() {
  const side = document.getElementById('groupChatMainContent');
  const wide = document.getElementById('groupChatMainContentWide');
  if (side) side.innerHTML = _gcRenderSidebar();
  if (wide) wide.innerHTML = _gcRenderMain();
  if (_GC.currentRoom) _gcRenderRoom();
}

function _gcRenderSidebar() {
  let rooms;
  if (!_GC.rooms.length) {
    rooms = '<div class="mcp-muted" style="padding:8px 0">暂无房间 — 点击「新建房间」从 profile 成员创建群聊。</div>';
  } else {
    rooms = _GC.rooms.map(function (r) {
      const active = r.room_id === _GC.currentRoom;
      const members = (r.members || []).map(function (m) { return _gcEsc(m.display_name || m.handle || m.member_id); }).join('、');
      return '<div class="mcp-card" style="cursor:pointer;margin-bottom:8px;border:1px solid ' + (active ? 'var(--accent, #6366f1)' : 'var(--border, #333)') + '" onclick="gcOpenRoom(\'' + _gcEsc(r.room_id) + '\')">'
        + '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">'
        + '<div><b>' + _gcEsc(r.name || r.room_id) + '</b>'
        + (r.working ? ' <span class="mcp-badge">讨论中</span>' : '')
        + '<div class="mcp-kv">' + (r.members || []).length + ' 成员：' + members + '</div></div>'
        + '<button class="mcp-btn danger" onclick="event.stopPropagation();gcDeleteRoom(\'' + _gcEsc(r.room_id) + '\')">解散</button>'
        + '</div></div>';
    }).join('');
  }
  const form = _GC.formOpen ? _gcRenderForm() : '';
  return '<div class="mcp-card">'
    + '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px">'
    + '<div class="mcp-section-title" style="margin:0">房间</div>'
    + '<button class="mcp-btn" onclick="gcToggleForm()">' + (_GC.formOpen ? '取消' : '新建房间') + '</button>'
    + '</div>' + form + rooms + '</div>';
}

function _gcRenderMain() {
  if (!_GC.currentRoom) {
    return '<div class="mcp-card"><div class="mcp-muted" style="text-align:center;padding:16px 0">'
      + '从左侧选择房间开始群聊，或新建房间。</div></div>';
  }
  const room = _GC.rooms.find(function (r) { return r.room_id === _GC.currentRoom; });
  return '<div id="gcRoomView" data-room="' + _gcEsc(room ? (room.name || _GC.currentRoom) : _GC.currentRoom) + '"></div>';
}

function gcToggleForm() {
  _GC.formOpen = !_GC.formOpen;
  if (_GC.formOpen && !_GC.profiles.length) loadGroupProfiles().then(function () {
    _gcRender(); _gcRenderFormProfiles();
  });
  else { if (!_GC.formOpen) window._gcRuntimeSel = {}; _gcRender(); if (_GC.formOpen) _gcRenderFormProfiles(); }
}

function _gcRenderForm() {
  return '<div id="gcForm" class="mcp-card" style="margin-bottom:8px">'
    + '<div class="mcp-kv">房间名称</div>'
    + '<input id="gcRoomName" class="mcp-input" placeholder="协作群聊" style="width:100%;margin:4px 0 10px"/>'
    + '<div class="mcp-kv">成员（选 2-6 个 profile，每个 profile 即一个角色，人设来自其 SOUL.md）</div>'
    + '<div id="gcFormProfiles" style="display:flex;flex-wrap:wrap;gap:6px;margin:6px 0"><span class="mcp-muted">加载中...</span></div>'
    + '<div class="mcp-kv">成员运行时（Hermes = 内置引擎；CLI Agent 为异构引擎，如 QwenCode）</div>'
    + '<div id="gcFormRuntimes" style="display:flex;flex-wrap:wrap;gap:8px;margin:6px 0"><span class="mcp-muted">未选择成员</span></div>'
    + '<button class="mcp-btn" onclick="gcCreateRoom()">创建房间</button>'
    + '</div>';
}

function _gcRenderFormProfiles() {
  const box = document.getElementById('gcFormProfiles');
  if (!box) return;
  box.innerHTML = (_GC.profiles || []).map(function (p) {
    if (!p.eligible) return '';
    return '<button type="button" class="mcp-btn" data-gc-profile="' + _gcEsc(p.name) + '" onclick="gcToggleMember(\'' + _gcEsc(p.name) + '\')">' + _gcEsc(p.name) + '</button>';
  }).join('') || '<span class="mcp-muted">无可用 profile</span>';
  gcSyncRuntimes();
}

function _gcRenderRoom() {
  const view = document.getElementById('gcRoomView');
  if (!view || !_GC.currentRoom) return;
  const room = _GC.rooms.find(function (r) { return r.room_id === _GC.currentRoom; });
  const members = (room && room.members) || [];

  const stream = _GC.events.map(function (e) {
    const kind = e.kind, actor = e.actor || {}, payload = e.payload || {};
    if (kind === 'message.user') {
      return '<div style="margin:6px 0;text-align:right"><div class="mcp-kv" style="color:var(--muted)">' + _gcTime(e.ts) + ' · 用户</div>'
        + '<div style="display:inline-block;background:rgba(99,102,241,0.15);border-radius:8px;padding:6px 10px;max-width:85%;text-align:left;white-space:pre-wrap">' + _gcEsc(payload.text || '') + '</div></div>';
    }
    if (kind === 'message.member') {
      const name = actor.display_name || actor.profile || actor.id || 'member';
      return '<div style="margin:6px 0"><div class="mcp-kv" style="color:var(--muted)">' + _gcTime(e.ts) + ' · <b>' + _gcEsc(name) + '</b>' + (actor.profile ? ' (' + _gcEsc(actor.profile) + ')' : '') + '</div>'
        + '<div style="display:inline-block;background:var(--surface2, rgba(255,255,255,0.04));border-radius:8px;padding:6px 10px;max-width:85%;white-space:pre-wrap">' + _gcEsc(payload.text || '') + '</div></div>';
    }
    if (kind === 'turn.settled') return '';
    if (kind === 'room.activity') {
      const st = String(payload.status || ''), reason = String(payload.reason_code || '');
      if (st === 'settled' || st === 'bounded' || reason === 'max_rounds' || reason === 'max_messages' || reason === 'silent_round') {
        const label = { settled: '✅ 讨论已收敛', bounded: '🛑 达到讨论上限', max_rounds: '🛑 轮次上限', max_messages: '🛑 消息上限', silent_round: '讨论已收敛（本轮无人接话）' };
        const txt = label[reason] || label[st] || ('⏳ ' + (st || reason));
        return '<div class="mcp-kv" style="color:var(--muted);text-align:center;margin:4px 0">' + _gcEsc(txt) + '</div>';
      }
      if (st === 'task' || reason === 'member_turn') {
        return '<div class="mcp-kv" style="color:var(--muted);text-align:center">⏳ 等待成员回复（需模型凭据，vLLM 就绪后生效）</div>';
      }
      return '';
    }
    return '';
  }).join('') || '<div class="mcp-muted" style="text-align:center;padding:12px 0">暂无消息 — 发送一条并 @某个成员开始讨论</div>';

  const chips = members.map(function (m) {
    const badge = (m.runtime && m.runtime !== 'hermes')
      ? ' <span class="mcp-badge" style="font-size:10px;padding:1px 5px">' + _gcEsc(_gcRuntimeLabel(m.runtime)) + '</span>' : '';
    return '<button type="button" class="mcp-btn" style="font-size:11px;padding:2px 8px" onclick="gcInsertMention(\'' + _gcEsc(m.handle || m.member_id) + '\')">@' + _gcEsc(m.display_name || m.handle || m.member_id) + badge + '</button>';
  }).join(' ');
  const bounds = _GC.settings || {};
  const rules = bounds.max_rounds
    ? '<div class="mcp-kv" style="color:var(--muted);margin:4px 0">讨论规则：第 1 轮按 @提及选人（不提及 = 全体接话）；后续轮由成员互相 @ 引出；上限 ' + bounds.max_rounds + ' 轮 / ' + bounds.max_messages + ' 条成员消息，达到后自动收敛。</div>'
    : '';

  view.innerHTML = '<div class="mcp-card">'
    + '<div class="mcp-section-title">' + _gcEsc(room ? room.name : _GC.currentRoom) + '</div>'
    + '<div style="max-height:340px;overflow-y:auto;margin:8px 0">' + stream + '</div>'
    + rules
    + '<div style="margin:4px 0 6px">' + chips
    + ' <button type="button" class="mcp-btn" style="font-size:11px;padding:2px 8px" onclick="gcInsertMention(\'all\')" title="全体成员接话">@全体</button></div>'
    + '<div style="display:flex;gap:6px">'
    + '<input id="gcInput" class="mcp-input" style="flex:1" placeholder="输入消息，@成员 名字定向提问…" onkeydown="if(event.key===\'Enter\')gcSendText()"/>'
    + '<button class="mcp-btn" onclick="gcSendText()">发送</button>'
    + '</div></div>';
  const input = document.getElementById('gcInput');
  if (input) { input.focus(); input.scrollTop = input.scrollHeight; }
  const box = view.querySelector('div > div:nth-of-type(2)');
}

// ── 轮询：打开面板且选中房间时每 2.5s 增量拉取 ──
(function () {
  if (_GC.pollTimer) return;
  _GC.pollTimer = setInterval(function () {
    if (typeof _currentPanel !== 'undefined' && _currentPanel === 'groupchat'
      && !document.hidden && _GC.currentRoom) gcPollEvents();
  }, 2500);
})();
