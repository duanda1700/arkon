// ═══════════════════════════════════════════════════════════════════════════
// ArKon MCP 平台管理页（M2 新增）：概览 / Server 注册表 / 工具清单 / 授权矩阵 /
// 审计日志 / Profile 接入。控制面走 /api/mcp-platform/*（WebUI 反代至网关）。
// 注意：全局 api() 成功时直接返回 JSON 载荷，非 2xx 时抛 Error——统一经
// _mcpApi() 封装为 {error} 对象后再做判断。
// ═══════════════════════════════════════════════════════════════════════════

const _MCP = {
  tab:'overview', status:null, servers:[], profiles:[], acl:[],
  audit:null, auditFilters:{profile:'',server:'',tool:'',decision:'',limit:100}, auditOffset:0,
  toolsCache:{}, toolsFilter:'', formOpen:false, formName:null, lastToken:null,
  aclEd:{profile:'',server:'',tools:null,loading:false}
};

async function _mcpApi(path,opts={}){
  try{ return await api(path,opts); }
  catch(e){ return {error:(e&&e.message)?e.message:String(e)}; }
}

function _mcpEsc(s){
  return String(s==null?'':s).replace(/[&<>"']/g,function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
  });
}

function _mcpDotCls(h){
  const st=h&&h.status?h.status:'unknown';
  return 'mcp-dot '+st;
}

async function loadMcpPlatform(){
  const listEl=document.getElementById('mcpServerList');
  const content=document.getElementById('mcpMainContent');
  try{
    const [statusRes, serversRes]=await Promise.all([
      _mcpApi('/api/mcp-platform/status'),
      _mcpApi('/api/mcp-platform/servers')
    ]);
    if(statusRes.error) throw new Error(statusRes.error);
    if(serversRes.error) throw new Error(serversRes.error);
    _MCP.status=statusRes;
    _MCP.servers=(serversRes.servers||[]);
    _MCP.toolsCache={};
  }catch(e){
    if(content) content.innerHTML='<div class="mcp-card"><div class="mcp-badge err">网关不可达</div><div class="mcp-muted" style="margin-top:8px">'+_mcpEsc(e.message||e)+'</div></div>';
    if(listEl) listEl.innerHTML='<div style="color:var(--muted);font-size:12px">网关不可达</div>';
    return;
  }
  _mcpRenderServerList();
  _mcpRenderTab();
}

function _mcpRenderServerList(){
  const el=document.getElementById('mcpServerList');
  if(!el) return;
  if(!_MCP.servers.length){
    el.innerHTML='<div style="color:var(--muted);font-size:12px">暂无注册的 MCP server。点右上 + 注册。</div>';
    return;
  }
  el.innerHTML=_MCP.servers.map(function(s){
    const h=s.health||{};
    return '<div class="workspaces-item" style="cursor:pointer;display:flex;align-items:center;gap:8px;padding:8px 10px" onclick="mcpSwitchTab(\'servers\')">'
      +'<span class="'+_mcpDotCls(h)+'"></span>'
      +'<div style="flex:1;min-width:0"><div style="font-size:13px;font-weight:600">'+_mcpEsc(s.name)+(s.enabled?'':' <span class="mcp-badge">停用</span>')+'</div>'
      +'<div style="font-size:11px;color:var(--muted)">'+_mcpEsc(s.transport)+' · '+((h.tool_count!=null)?h.tool_count:'-')+' 工具</div></div>'
      +'</div>';
  }).join('');
}

function mcpSwitchTab(tab){
  _MCP.tab=tab;
  document.querySelectorAll('#mcpTabs .mcp-tab').forEach(function(b){
    b.classList.toggle('active', b.dataset.mcpTab===tab);
  });
  _mcpRenderTab();
}

function _mcpRenderTab(){
  const el=document.getElementById('mcpMainContent');
  if(!el) return;
  if(_MCP.tab==='overview') return _mcpRenderOverview(el);
  if(_MCP.tab==='servers') return _mcpRenderServers(el);
  if(_MCP.tab==='tools') return _mcpRenderTools(el);
  if(_MCP.tab==='acl') return _mcpRenderAcl(el);
  if(_MCP.tab==='audit') return _mcpRenderAudit(el);
  if(_MCP.tab==='profiles') return _mcpRenderProfiles(el);
}

// ── 概览 ──
function _mcpRenderOverview(el){
  const st=_MCP.status||{};
  const servers=_MCP.servers||[];
  const healthy=servers.filter(function(s){return s.health&&s.health.status==='healthy';}).length;
  const connected=(st.servers||[]).filter(function(s){return s.connected;}).length;
  const audit=st.audit||{};
  el.innerHTML=
    '<div class="mcp-grid">'
    +'<div class="mcp-stat"><div class="mcp-stat-value">'+servers.length+'</div><div class="mcp-stat-label">注册 Server</div></div>'
    +'<div class="mcp-stat"><div class="mcp-stat-value">'+healthy+'</div><div class="mcp-stat-label">健康 Server</div></div>'
    +'<div class="mcp-stat"><div class="mcp-stat-value">'+connected+'</div><div class="mcp-stat-label">已连接 upstream</div></div>'
    +'<div class="mcp-stat"><div class="mcp-stat-value">'+(audit.today||0)+'</div><div class="mcp-stat-label">今日调用量</div></div>'
    +'<div class="mcp-stat"><div class="mcp-stat-value" style="color:'+(audit.denied?'#ef4444':'inherit')+'">'+(audit.denied||0)+'</div><div class="mcp-stat-label">累计 deny 次数</div></div>'
    +'<div class="mcp-stat"><div class="mcp-stat-value">'+(st.profiles_with_token||0)+'</div><div class="mcp-stat-label">已接入 Profile</div></div>'
    +'</div>'
    +'<div class="mcp-card"><div class="mcp-section-title">网关</div>'
    +'<div class="mcp-muted">服务：<span class="mcp-kv">'+_mcpEsc(st.service||'-')+' v'+_mcpEsc(st.version||'-')+'</span>'
    +' · 运行 <span class="mcp-kv">'+Math.floor((st.uptime_s||0)/60)+'</span> 分钟'
    +' · 管理面鉴权：'+(st.admin_auth?'已启用':'<span style="color:#eab308">未启用</span>')
    +' · 审计总量 <span class="mcp-kv">'+(audit.total||0)+'</span></div></div>'
    +'<div class="mcp-card"><div class="mcp-section-title">Server 健康</div>'
    +(servers.length?'<table class="mcp-table"><tr><th>状态</th><th>名称</th><th>传输</th><th>工具数</th><th>时延</th><th>最近探活</th></tr>'
      +servers.map(function(s){
        const h=s.health||{};
        return '<tr><td><span class="'+_mcpDotCls(h)+'"></span>'+(h.status||'unknown')+'</td>'
          +'<td>'+_mcpEsc(s.name)+'</td><td>'+_mcpEsc(s.transport)+'</td>'
          +'<td>'+(h.tool_count!=null?h.tool_count:'-')+'</td>'
          +'<td>'+(h.latency_ms!=null?h.latency_ms+'ms':'-')+'</td>'
          +'<td class="mcp-kv">'+_mcpEsc((h.last_probe_at||'-').replace('T',' '))+'</td></tr>';
      }).join('')+'</table>'
      :'<div class="mcp-muted">暂无注册 server</div>')
    +'</div>';
}

// ── Server 注册表 ──
function _mcpRenderServers(el){
  if(_MCP.formOpen) return _mcpRenderServerForm(el);
  const servers=_MCP.servers||[];
  el.innerHTML=
    '<div class="mcp-toolbar"><button class="mcp-btn primary" onclick="mcpOpenServerForm()">+ 注册 Server</button>'
    +'<button class="mcp-btn" onclick="loadMcpPlatform()">刷新</button></div>'
    +(servers.length?'<div class="mcp-card"><table class="mcp-table"><tr><th>状态</th><th>名称</th><th>传输</th><th>目标</th><th>工具数</th><th>启停</th><th style="width:220px">操作</th></tr>'
      +servers.map(function(s){
        const h=s.health||{};
        const target=s.transport==='stdio'?_mcpEsc(s.command||''):_mcpEsc(s.url||'');
        return '<tr>'
          +'<td><span class="'+_mcpDotCls(h)+'"></span>'+(h.status||'unknown')+'</td>'
          +'<td style="font-weight:600">'+_mcpEsc(s.name)+'<br><span class="mcp-muted" style="font-weight:400">'+_mcpEsc(s.description||'')+'</span></td>'
          +'<td><span class="mcp-badge">'+_mcpEsc(s.transport)+'</span>'+(s.enabled?'':'<span class="mcp-badge">停用</span>')+'</td>'
          +'<td class="mcp-kv">'+(target||'-')+'</td>'
          +'<td>'+(h.tool_count!=null?h.tool_count:'-')+'</td>'
          +'<td><button class="mcp-btn" onclick="mcpToggleServer(\''+_mcpEsc(s.name)+'\')">'+(s.enabled?'停用':'启用')+'</button></td>'
          +'<td><button class="mcp-btn" onclick="mcpProbe(\''+_mcpEsc(s.name)+'\',this)">探活</button> '
          +'<button class="mcp-btn" onclick="mcpOpenServerForm(\''+_mcpEsc(s.name)+'\')">编辑</button> '
          +'<button class="mcp-btn" onclick="mcpViewServerTools(\''+_mcpEsc(s.name)+'\')">工具</button> '
          +'<button class="mcp-btn danger" onclick="mcpDeleteServer(\''+_mcpEsc(s.name)+'\')">注销</button></td>'
          +'</tr>';
      }).join('')+'</table></div>'
      :'<div class="mcp-card"><div class="mcp-muted">暂无注册 server。stdio server 在网关容器内托管运行；http/sse server 由网关反代。</div></div>');
}

function _mcpParseKv(text){
  const out={};
  String(text||'').split('\n').forEach(function(line){
    line=line.trim();
    if(!line) return;
    const i=line.indexOf('=');
    if(i>0) out[line.slice(0,i).trim()]=line.slice(i+1).trim();
  });
  return out;
}

function mcpOpenServerForm(name){
  _MCP.formOpen=true;
  _MCP.formName=name||null;
  if(_MCP.tab!=='servers') mcpSwitchTab('servers');
  else _mcpRenderTab();
}

function mcpCloseServerForm(){ _MCP.formOpen=false; _MCP.formName=null; _mcpRenderTab(); }

function _mcpRenderServerForm(el){
  const editing=_MCP.formName;
  const cur=editing?(_MCP.servers.find(function(s){return s.name===editing;})||{}):{};
  el.innerHTML=
    '<div class="mcp-card"><div class="mcp-section-title">'+(editing?'编辑 Server：'+_mcpEsc(editing):'注册新 Server')+'</div>'
    +'<div class="mcp-form-row"><div><label class="mcp-label">名称（全局唯一，作为工具前缀 {server}.{tool}）</label>'
    +'<input class="mcp-input" id="mcpFName" value="'+_mcpEsc(cur.name||'')+'" '+(editing?'disabled':'')+' placeholder="如 simulation-data"></div>'
    +'<div><label class="mcp-label">传输类型</label>'
    +'<select class="mcp-input" id="mcpFTransport">'
    +'<option value="stdio"'+(cur.transport==='stdio'?' selected':'')+'>stdio（网关托管子进程）</option>'
    +'<option value="http"'+(cur.transport==='http'?' selected':'')+'>http（Streamable HTTP 反代）</option>'
    +'<option value="sse"'+(cur.transport==='sse'?' selected':'')+'>sse（反代）</option>'
    +'</select></div></div>'
    +'<div class="mcp-form-row" id="mcpFStdioRow"><div><label class="mcp-label">启动命令（stdio）</label>'
    +'<input class="mcp-input" id="mcpFCommand" value="'+_mcpEsc(cur.command||'')+'" placeholder="如 python"></div>'
    +'<div><label class="mcp-label">参数（空格分隔）</label>'
    +'<input class="mcp-input" id="mcpFArgs" value="'+_mcpEsc((cur.args||[]).join(' '))+'" placeholder="如 /opt/arkon/echo_server.py"></div></div>'
    +'<div class="mcp-form-row" id="mcpFUrlRow"><div style="max-width:520px"><label class="mcp-label">URL（http/sse）</label>'
    +'<input class="mcp-input" id="mcpFUrl" value="'+_mcpEsc(cur.url||'')+'" placeholder="http://host:port/mcp"></div></div>'
    +'<div class="mcp-form-row"><div><label class="mcp-label">环境变量（每行 KEY=VALUE，AES-256-GCM 加密存储）</label>'
    +'<textarea class="mcp-input" id="mcpFEnv" rows="3" placeholder="API_KEY=xxx">'+_mcpEsc(cur.env_text||'')+'</textarea></div>'
    +'<div><label class="mcp-label">认证头（每行 KEY=VALUE）</label>'
    +'<textarea class="mcp-input" id="mcpFHeaders" rows="3" placeholder="Authorization=Bearer xxx">'+_mcpEsc(cur.headers_text||'')+'</textarea></div></div>'
    +'<div class="mcp-form-row"><div><label class="mcp-label">描述</label>'
    +'<input class="mcp-input" id="mcpFDesc" value="'+_mcpEsc(cur.description||'')+'"></div>'
    +'<div style="flex:0 0 auto;display:flex;align-items:flex-end"><label style="font-size:12.5px;display:flex;gap:6px;align-items:center"><input type="checkbox" id="mcpFEnabled" style="accent-color:var(--accent)" '+(cur.enabled!==false?'checked':'')+'>启用</label></div></div>'
    +'<div style="display:flex;gap:8px;margin-top:6px">'
    +'<button class="mcp-btn primary" id="mcpFSaveBtn" onclick="mcpSaveServerForm()">'+(editing?'保存修改':'注册')+'</button>'
    +'<button class="mcp-btn" onclick="mcpCloseServerForm()">取消</button></div>'
    +'<div class="mcp-muted" id="mcpFormMsg" style="margin-top:8px"></div></div>';
  // 编辑时 env/headers 为脱敏字段不回填：留空 = 不修改
  _mcpSyncFormRows();
}

function _mcpSyncFormRows(){
  const t=document.getElementById('mcpFTransport');
  if(!t) return;
  const stdio=document.getElementById('mcpFStdioRow');
  const urlRow=document.getElementById('mcpFUrlRow');
  if(stdio) stdio.style.display=t.value==='stdio'?'':'none';
  if(urlRow) urlRow.style.display=t.value==='stdio'?'none':'';
}

document.addEventListener('change',function(e){
  if(e.target&&e.target.id==='mcpFTransport') _mcpSyncFormRows();
});

async function mcpSaveServerForm(){
  const g=function(id){return document.getElementById(id);};
  const name=(g('mcpFName').value||'').trim();
  const transport=g('mcpFTransport').value;
  const payload={name:name,transport:transport};
  if(transport==='stdio'){
    payload.command=(g('mcpFCommand').value||'').trim();
    payload.args=(g('mcpFArgs').value||'').trim().split(/\s+/).filter(Boolean);
  }else{
    payload.url=(g('mcpFUrl').value||'').trim();
  }
  const envText=g('mcpFEnv').value||'';
  const headersText=g('mcpFHeaders').value||'';
  payload.description=(g('mcpFDesc').value||'').trim();
  payload.enabled=g('mcpFEnabled').checked;
  if(!name){ showToast('名称必填'); return; }
  if(transport==='stdio'&&!payload.command){ showToast('stdio 必须填启动命令'); return; }
  if(transport!=='stdio'&&!payload.url){ showToast('http/sse 必须填 URL'); return; }
  const btn=g('mcpFSaveBtn');
  btn.disabled=true;
  try{
    let res;
    if(_MCP.formName){
      if(envText.trim()) payload.env=_mcpParseKv(envText);
      if(headersText.trim()) payload.headers=_mcpParseKv(headersText);
      res=await _mcpApi('/api/mcp-platform/servers/'+encodeURIComponent(_MCP.formName),{method:'PATCH',body:JSON.stringify(payload)});
    }else{
      payload.env=_mcpParseKv(envText);
      payload.headers=_mcpParseKv(headersText);
      res=await _mcpApi('/api/mcp-platform/servers',{method:'POST',body:JSON.stringify(payload)});
    }
    if(res.error){ showToast(res.error); btn.disabled=false; return; }
    _MCP.formOpen=false;_MCP.formName=null;
    await loadMcpPlatform();
    const probeRes=await _mcpApi('/api/mcp-platform/servers/'+encodeURIComponent(name)+'/health',{method:'POST',timeoutMs:60000});
    if(!probeRes.error) showToast('已保存，探活：'+probeRes.status+'（'+(probeRes.tool_count||0)+' 工具）');
    else showToast('已保存，探活失败：'+probeRes.error);
  }catch(e){
    showToast('Error: '+e.message);
    btn.disabled=false;
  }
}

async function mcpToggleServer(name){
  const s=_MCP.servers.find(function(x){return x.name===name;});
  if(!s) return;
  const res=await _mcpApi('/api/mcp-platform/servers/'+encodeURIComponent(name),{method:'PATCH',body:JSON.stringify({enabled:!s.enabled})});
  if(res.error){ showToast(res.error); return; }
  showToast(s.enabled?'已停用':'已启用');
  await loadMcpPlatform();
}

async function mcpProbe(name,btn){
  if(btn){btn.disabled=true;btn.textContent='探活中…';}
  const res=await _mcpApi('/api/mcp-platform/servers/'+encodeURIComponent(name)+'/health',{method:'POST',timeoutMs:60000});
  if(btn){btn.disabled=false;btn.textContent='探活';}
  if(!res.error) showToast(name+' → '+res.status+'（'+(res.tool_count||0)+' 工具，'+res.latency_ms+'ms）');
  else showToast('探活失败：'+res.error);
}

async function mcpDeleteServer(name){
  if(!confirm('确定注销 server "'+name+'"？其 ACL 授权将一并删除。')) return;
  let res=await _mcpApi('/api/mcp-platform/servers/'+encodeURIComponent(name)+'?force=false',{method:'DELETE'});
  if(res.error&&String(res.error).indexOf('referenced')!==-1){
    if(!confirm('该 server 已有 profile 授权。强制注销并回收全部授权？')) return;
    res=await _mcpApi('/api/mcp-platform/servers/'+encodeURIComponent(name)+'?force=true',{method:'DELETE'});
  }
  if(res.error){ showToast(res.error); return; }
  showToast('已注销');
  await loadMcpPlatform();
}

// ── 工具清单 ──
function mcpViewServerTools(name){
  mcpSwitchTab('tools');
  _MCP.toolsFilter=name;
  _mcpRenderTools(document.getElementById('mcpMainContent'));
}

function _mcpRenderTools(el){
  el.innerHTML=
    '<div class="mcp-toolbar"><input class="mcp-input" style="max-width:300px" id="mcpToolsSearch" placeholder="全局搜索工具名/描述…" value="'+_mcpEsc(_MCP.toolsFilter)+'">'
    +'<button class="mcp-btn" onclick="loadMcpPlatform()">刷新</button></div>'
    +'<div id="mcpToolsBody"><div class="mcp-muted">Loading…</div></div>';
  const search=document.getElementById('mcpToolsSearch');
  if(search) search.oninput=function(){_MCP.toolsFilter=this.value;_mcpRenderToolsGroups();};
  _mcpRenderToolsGroups();
}

function _mcpToolMatches(t,kw){
  return !kw||String(t.name||'').toLowerCase().indexOf(kw)!==-1||String(t.description||'').toLowerCase().indexOf(kw)!==-1;
}

function _mcpRenderToolsGroups(){
  const body=document.getElementById('mcpToolsBody');
  if(!body) return;
  const servers=_MCP.servers||[];
  const kw=(_MCP.toolsFilter||'').toLowerCase();
  let html='';
  const pending=[];
  servers.forEach(function(s){
    if(!s.enabled) return;
    const cached=_MCP.toolsCache[s.name];
    if(cached){ html+=_mcpToolsGroupHtml(s,cached,kw); }
    else pending.push(s.name);
  });
  if(!servers.length) html='<div class="mcp-card"><div class="mcp-muted">暂无注册 server</div></div>';
  body.innerHTML=html||'<div class="mcp-muted">Loading…</div>';
  if(!pending.length) return;
  Promise.all(pending.map(function(name){
    return _mcpApi('/api/mcp-platform/servers/'+encodeURIComponent(name)+'/tools',{timeoutMs:60000})
      .then(function(res){ _MCP.toolsCache[name]=res.error?{error:res.error}:(res.tools||[]); });
  })).then(function(){
    if(_MCP.tab!=='tools') return;
    const b=document.getElementById('mcpToolsBody');
    if(!b) return;
    let h='';
    servers.forEach(function(s){
      if(!s.enabled) return;
      h+=_mcpToolsGroupHtml(s,_MCP.toolsCache[s.name],(_MCP.toolsFilter||'').toLowerCase());
    });
    b.innerHTML=h;
  });
}

function _mcpToolsGroupHtml(s,tools,kw){
  let inner;
  if(!tools){ inner='<div class="mcp-muted">Loading…</div>'; }
  else if(tools.error){ inner='<div class="mcp-badge err">获取失败：'+_mcpEsc(tools.error)+'</div>'; }
  else{
    const list=tools.filter(function(t){return _mcpToolMatches(t,kw);});
    inner=list.length?'<table class="mcp-table"><tr><th>工具（命名空间）</th><th>说明</th><th>schema 摘要</th></tr>'
      +list.map(function(t){
        const props=Object.keys((t.inputSchema&&t.inputSchema.properties)||{});
        return '<tr><td style="font-weight:600;font-family:ui-monospace,monospace">'+_mcpEsc(t.name)+'</td>'
          +'<td class="mcp-muted">'+_mcpEsc(t.description||'')+'</td>'
          +'<td class="mcp-kv">'+(props.length?_mcpEsc(props.join(', ')):'(无参数)')+'</td></tr>';
      }).join('')+'</table>'
      :'<div class="mcp-muted">'+(kw?'无匹配工具':'无工具')+'</div>';
  }
  return '<div class="mcp-card"><div class="mcp-section-title"><span class="'+_mcpDotCls(s.health)+'"></span>'+_mcpEsc(s.name)+' <span class="mcp-badge">'+_mcpEsc(s.transport)+'</span></div>'+inner+'</div>';
}

// ── 授权矩阵 ──
async function _mcpLoadAclData(){
  const [profilesRes, aclRes]=await Promise.all([
    _mcpApi('/api/mcp-platform/profiles'),
    _mcpApi('/api/mcp-platform/acl')
  ]);
  _MCP.profiles=profilesRes.error?[]:(profilesRes.profiles||[]);
  _MCP.acl=aclRes.error?[]:(aclRes.acl||[]);
  if(profilesRes.error) showToast(profilesRes.error);
}

// 与网关 acl.py 对齐：fnmatch 通配（* 与 ?），deny 优先，模式兼容裸名/全名
function _mcpGlobMatch(pattern,name){
  if(!pattern) return false;
  if(pattern==='*') return true;
  const re=new RegExp('^'+pattern
    .replace(/[.+^${}()|[\]\\]/g,'\\$&')
    .replace(/\*/g,'[\\s\\S]*')
    .replace(/\?/g,'[\\s\\S]')+'$');
  return re.test(name);
}

function _mcpPatternHits(pattern,serverName,tool){
  return _mcpGlobMatch(pattern,tool)||_mcpGlobMatch(pattern,serverName+'.'+tool);
}

function _mcpToolVerdict(rules,serverName,tool){
  const hit=function(effect){
    return rules.some(function(r){return r.effect===effect&&_mcpPatternHits(r.tool_pattern,serverName,tool);});
  };
  if(hit('deny')) return 'deny';
  if(hit('allow')) return 'allow';
  return 'none'; // 默认拒绝
}

// 单元格状态：all=server 级全量授权 / partial:N=工具级 N 条 / none=未授权
function _mcpCellState(profileKey,serverName){
  const rules=_MCP.acl.filter(function(r){
    return r.profile_key===profileKey&&r.server_name===serverName;
  });
  if(!rules.length) return 'none';
  if(rules.some(function(r){return r.effect==='allow'&&(r.tool_pattern||'*')==='*';})) return 'all';
  const nAllow=rules.filter(function(r){return r.effect==='allow';}).length;
  return nAllow?('partial:'+nAllow):'none';
}

function _mcpRenderAcl(el){ _mcpRenderAclAsync(el); }

async function _mcpRenderAclAsync(el){
  el.innerHTML='<div class="mcp-muted">Loading…</div>';
  await _mcpLoadAclData();
  if(_MCP.tab!=='acl') return;
  _mcpRenderAclTable(el);
}

function _mcpAclGranted(profileKey,serverName){
  return _MCP.acl.some(function(r){
    return r.profile_key===profileKey&&r.server_name===serverName&&r.effect==='allow';
  });
}

function _mcpRenderAclTable(el){
  const servers=_MCP.servers||[];
  const profiles=_MCP.profiles||[];
  let nRules=0;
  servers.forEach(function(s){
    profiles.forEach(function(p){
      if(_mcpCellState(p.profile_key,s.name)!=='none') nRules++;
    });
  });
  const ed=_MCP.aclEd;
  el.innerHTML=
    '<div class="mcp-card"><div class="mcp-muted">默认拒绝（deny by default）：未显式授权的 server 对 profile 不可见。单元格点击切换 server 级授权（tool_pattern=*）；<b>✓ = 全部工具授权，N 条 = 工具级授权</b>。工具级细粒度管理见下方编辑器，变更经网关即时生效、无需重启 agent。</div></div>'
    +'<div class="mcp-card"><div class="mcp-section-title">授权矩阵（'+nRules+' 项授权）</div>'
    +(servers.length&&profiles.length?'<div style="overflow-x:auto"><table class="mcp-table"><tr><th>Server / Profile</th>'
      +profiles.map(function(p){return '<th>'+_mcpEsc(p.name)+(p.is_active?' ✱':'')+'</th>';}).join('')
      +'</tr>'
      +servers.map(function(s){
        return '<tr><td style="font-weight:600">'+_mcpEsc(s.name)+(s.enabled?'':' <span class="mcp-badge">停用</span>')+'</td>'
          +profiles.map(function(p){
            const state=_mcpCellState(p.profile_key,s.name);
            let cell;
            if(state==='all') cell='<span style="color:#22c55e;font-weight:700">✓</span>';
            else if(state.indexOf('partial:')===0) cell='<span style="color:var(--accent);font-weight:600">'+state.split(':')[1]+' 条</span>';
            else cell='<span style="color:var(--muted)">·</span>';
            return '<td style="cursor:pointer;text-align:center" title="点击切换 server 级授权" onclick="mcpToggleAcl(\''+_mcpEsc(p.profile_key)+'\',\''+_mcpEsc(p.name)+'\',\''+_mcpEsc(s.name)+'\',this)">'+cell+'</td>';
          }).join('')+'</tr>';
      }).join('')+'</table></div>'
      :'<div class="mcp-muted">'+(servers.length?'暂无 profile':'暂无 server')+'</div>')
    +'</div>'
    +_mcpAclEditorHtml(servers,profiles)
    +'<div class="mcp-card"><div class="mcp-section-title">授权明细</div>'
    +(_MCP.acl.length?'<table class="mcp-table"><tr><th>Profile</th><th>Server</th><th>工具模式</th><th>效果</th><th>授予时间</th><th></th></tr>'
      +_MCP.acl.map(function(r){
        return '<tr><td class="mcp-kv">'+_mcpEsc(r.profile_key)+'</td><td>'+_mcpEsc(r.server_name)+'</td>'
          +'<td class="mcp-kv">'+_mcpEsc(r.tool_pattern||'*')+'</td>'
          +'<td>'+(r.effect==='allow'?'<span class="mcp-badge ok">allow</span>':'<span class="mcp-badge err">deny</span>')+'</td>'
          +'<td class="mcp-kv">'+_mcpEsc((r.created_at||'').replace('T',' '))+'</td>'
          +'<td><button class="mcp-btn danger" onclick="mcpRevokeAcl('+Number(r.id)+')">回收</button></td></tr>';
      }).join('')+'</table>'
      :'<div class="mcp-muted">暂无授权记录</div>')
    +'</div>';
}

// ── 工具级授权编辑器 ──
function _mcpAclEditorHtml(servers,profiles){
  const ed=_MCP.aclEd;
  const selProfile=profiles.map(function(p){
    return '<option value="'+_mcpEsc(p.profile_key)+'"'+(ed.profile===p.profile_key?' selected':'')+'>'
      +_mcpEsc(p.name)+(p.is_active?' ✱':'')+'</option>';
  }).join('');
  const selServer=servers.map(function(s){
    return '<option value="'+_mcpEsc(s.name)+'"'+(ed.server===s.name?' selected':'')+'>'
      +_mcpEsc(s.name)+(s.enabled?'':'（停用）')+'</option>';
  }).join('');
  return '<div class="mcp-card"><div class="mcp-section-title">工具级授权编辑器</div>'
    +'<div class="mcp-toolbar">'
    +'<select class="mcp-input" style="max-width:220px" id="mcpAclEdProfile" onchange="mcpAclEdProfileChange(this.value)">'
    +(selProfile||'<option value="">选择 Profile…</option>')+'</select>'
    +'<select class="mcp-input" style="max-width:220px" id="mcpAclEdServer" onchange="mcpAclEdServerChange(this.value)">'
    +(selServer||'<option value="">选择 Server…</option>')+'</select>'
    +'</div>'
    +'<div id="mcpAclEdBody">'+_mcpAclEditorBodyHtml()+'</div></div>';
}

function _mcpAclEditorBodyHtml(){
  const ed=_MCP.aclEd;
  if(!ed.profile||!ed.server) return '<div class="mcp-muted">选择 Profile 与 Server 后管理其工具级授权。</div>';
  const rules=_MCP.acl.filter(function(r){
    return r.profile_key===ed.profile&&r.server_name===ed.server;
  });
  let html='';
  if(ed.loading||!ed.tools){
    html+='<div class="mcp-muted">Loading 工具清单…</div>';
  }else if(ed.tools.error){
    html+='<div class="mcp-badge err">工具清单获取失败：'+_mcpEsc(ed.tools.error)+'</div>';
  }else{
    const tools=ed.tools.tools||[];
    html+='<table class="mcp-table"><tr><th>判定</th><th>工具</th><th>说明</th><th style="width:190px">操作</th></tr>'
      +(tools.length?tools.map(function(t){
        const verdict=_mcpToolVerdict(rules,ed.server,t.name);
        const badge=verdict==='allow'?'<span class="mcp-badge ok">允许</span>'
          :verdict==='deny'?'<span class="mcp-badge err">拒绝</span>'
          :'<span class="mcp-badge">默认拒绝</span>';
        const acts=[];
        if(verdict!=='allow') acts.push('<button class="mcp-btn" onclick="mcpAclAllowTool(\''+_mcpEsc(t.name)+'\')">允许</button>');
        if(verdict!=='deny') acts.push('<button class="mcp-btn danger" onclick="mcpAclDenyTool(\''+_mcpEsc(t.name)+'\')">拒绝</button>');
        acts.push('<button class="mcp-btn" onclick="mcpAclRemoveToolRules(\''+_mcpEsc(t.name)+'\')">还原</button>');
        return '<tr><td>'+badge+'</td>'
          +'<td style="font-family:ui-monospace,monospace;font-weight:600">'+_mcpEsc(t.name)+'</td>'
          +'<td class="mcp-muted">'+_mcpEsc(t.description||'')+'</td>'
          +'<td>'+acts.join(' ')+'</td></tr>';
      }).join(''):'<tr><td colspan="4" class="mcp-muted">该 server 无工具</td></tr>')
      +'</table>';
  }
  html+='<div class="mcp-toolbar" style="margin-top:10px">'
    +'<input class="mcp-input" style="max-width:260px" id="mcpAclEdPattern" placeholder="工具模式，如 echo_* 或 echo.*">'
    +'<select class="mcp-input" style="max-width:110px" id="mcpAclEdEffect"><option value="allow">allow</option><option value="deny">deny</option></select>'
    +'<button class="mcp-btn primary" onclick="mcpAclAddPattern()">添加规则</button></div>';
  html+='<div style="margin-top:10px"><div class="mcp-section-title" style="font-size:12px">当前规则（'+rules.length+' 条）</div>'
    +(rules.length?'<table class="mcp-table"><tr><th>模式</th><th>效果</th><th>授予时间</th><th></th></tr>'
      +rules.map(function(r){
        return '<tr><td class="mcp-kv">'+_mcpEsc(r.tool_pattern||'*')+'</td>'
          +'<td>'+(r.effect==='allow'?'<span class="mcp-badge ok">allow</span>':'<span class="mcp-badge err">deny</span>')+'</td>'
          +'<td class="mcp-kv">'+_mcpEsc((r.created_at||'').replace('T',' '))+'</td>'
          +'<td><button class="mcp-btn danger" onclick="mcpRevokeAcl('+Number(r.id)+')">撤销</button></td></tr>';
      }).join('')+'</table>'
      :'<div class="mcp-muted">该 profile 对此 server 尚无规则（整体不可见）</div>')+'</div>';
  return html;
}

function mcpAclEdProfileChange(v){
  _MCP.aclEd.profile=v;
  _MCP.aclEd.tools=null;
  const body=document.getElementById('mcpAclEdBody');
  if(body) body.innerHTML=_mcpAclEditorBodyHtml();
}

function mcpAclEdServerChange(v){
  _MCP.aclEd.server=v;
  _MCP.aclEd.tools=null;
  const body=document.getElementById('mcpAclEdBody');
  if(body) body.innerHTML=_mcpAclEditorBodyHtml();
  if(!v) return;
  _MCP.aclEd.loading=true;
  _mcpApi('/api/mcp-platform/servers/'+encodeURIComponent(v)+'/tools',{timeoutMs:60000}).then(function(res){
    _MCP.aclEd.loading=false;
    _MCP.aclEd.tools=res.error?{error:res.error}:res;
    const el=document.getElementById('mcpMainContent');
    if(el&&_MCP.tab==='acl'){
      const b=document.getElementById('mcpAclEdBody');
      if(b) b.innerHTML=_mcpAclEditorBodyHtml();
    }
  });
}

async function _mcpAclEdRefresh(){
  await _mcpLoadAclData();
  const el=document.getElementById('mcpMainContent');
  if(el&&_MCP.tab==='acl') _mcpRenderAclTable(el);
}

// 该工具名对应的精确专属规则（裸名或全名相等）；宽通配（如 *）不属于单个工具，不参与"还原"
function _mcpToolRuleIds(rules,serverName,tool){
  const exact=[tool,serverName+'.'+tool];
  return rules.filter(function(r){
    return exact.indexOf(r.tool_pattern||'*')!==-1;
  }).map(function(r){return r.id;});
}

async function mcpAclAllowTool(tool){
  const ed=_MCP.aclEd;
  const rules=_MCP.acl.filter(function(r){
    return r.profile_key===ed.profile&&r.server_name===ed.server;
  });
  // deny 优先：先撤销命中该工具的 deny 规则，再加 allow
  const denyIds=rules.filter(function(r){
    return r.effect==='deny'&&_mcpPatternHits(r.tool_pattern,ed.server,tool);
  }).map(function(r){return r.id;});
  for(const id of denyIds){
    const res=await _mcpApi('/api/mcp-platform/acl/'+id,{method:'DELETE'});
    if(res.error){ showToast(res.error); return; }
  }
  if(!rules.some(function(r){
    return r.effect==='allow'&&_mcpPatternHits(r.tool_pattern,ed.server,tool);
  })){
    const res=await _mcpApi('/api/mcp-platform/acl',{method:'POST',body:JSON.stringify({
      profile_key:ed.profile,server_name:ed.server,tool_pattern:tool,effect:'allow',granted_by:'webui-tool-editor'
    })});
    if(res.error){ showToast(res.error); return; }
  }
  showToast(ed.server+'.'+tool+' → 允许（即时生效）');
  await _mcpAclEdRefresh();
}

async function mcpAclDenyTool(tool){
  const ed=_MCP.aclEd;
  const rules=_MCP.acl.filter(function(r){
    return r.profile_key===ed.profile&&r.server_name===ed.server;
  });
  if(rules.some(function(r){
    return r.effect==='deny'&&_mcpPatternHits(r.tool_pattern,ed.server,tool);
  })) return; // 已有 deny 命中，幂等
  const res=await _mcpApi('/api/mcp-platform/acl',{method:'POST',body:JSON.stringify({
    profile_key:ed.profile,server_name:ed.server,tool_pattern:tool,effect:'deny',granted_by:'webui-tool-editor'
  })});
  if(res.error){ showToast(res.error); return; }
  showToast(ed.server+'.'+tool+' → 拒绝（即时生效）');
  await _mcpAclEdRefresh();
}

async function mcpAclRemoveToolRules(tool){
  const ed=_MCP.aclEd;
  const rules=_MCP.acl.filter(function(r){
    return r.profile_key===ed.profile&&r.server_name===ed.server;
  });
  const ids=_mcpToolRuleIds(rules,ed.server,tool);
  for(const id of ids){
    const res=await _mcpApi('/api/mcp-platform/acl/'+id,{method:'DELETE'});
    if(res.error){ showToast(res.error); return; }
  }
  showToast(ed.server+'.'+tool+' 已还原为默认拒绝');
  await _mcpAclEdRefresh();
}

async function mcpAclAddPattern(){
  const g=function(id){return document.getElementById(id);};
  const pattern=g('mcpAclEdPattern')?g('mcpAclEdPattern').value.trim():'';
  const effect=g('mcpAclEdEffect')?g('mcpAclEdEffect').value:'allow';
  if(!pattern){ showToast('工具模式必填'); return; }
  const ed=_MCP.aclEd;
  const res=await _mcpApi('/api/mcp-platform/acl',{method:'POST',body:JSON.stringify({
    profile_key:ed.profile,server_name:ed.server,tool_pattern:pattern,effect:effect,granted_by:'webui-tool-editor'
  })});
  if(res.error){ showToast(res.error); return; }
  showToast('已添加 '+effect+' '+pattern+'（即时生效）');
  await _mcpAclEdRefresh();
}

async function mcpToggleAcl(profileKey,profileName,serverName,cell){
  if(cell){cell.style.opacity='0.5';}
  try{
    const rules=_MCP.acl.filter(function(r){
      return r.profile_key===profileKey&&r.server_name===serverName;
    });
    const allRule=rules.find(function(r){
      return r.effect==='allow'&&(r.tool_pattern||'*')==='*';
    });
    if(allRule){
      // 回收 server 级授权（工具级规则保留，但默认拒绝下无 allow 即不可见）
      const res=await _mcpApi('/api/mcp-platform/acl/'+allRule.id,{method:'DELETE'});
      if(res.error){ showToast(res.error); if(cell)cell.style.opacity=''; return; }
      showToast('已回收 '+profileName+' → '+serverName+'（server 级；工具级规则保留）');
    }else{
      const res=await _mcpApi('/api/mcp-platform/acl',{method:'POST',body:JSON.stringify({
        profile_key:profileKey,server_name:serverName,tool_pattern:'*',effect:'allow',granted_by:'webui'
      })});
      if(res.error){ showToast(res.error); if(cell)cell.style.opacity=''; return; }
      showToast('已授权 '+profileName+' → '+serverName+'（即时生效）');
    }
    await _mcpAclEdRefresh();
  }catch(e){ showToast('Error: '+e.message); }
}

async function mcpRevokeAcl(id){
  const res=await _mcpApi('/api/mcp-platform/acl/'+id,{method:'DELETE'});
  if(res.error){ showToast(res.error); return; }
  await _mcpAclEdRefresh();
}

// ── 审计日志 ──
function _mcpRenderAudit(el){
  const f=_MCP.auditFilters;
  el.innerHTML=
    '<div class="mcp-toolbar">'
    +'<input class="mcp-input" style="max-width:170px" id="mcpAuditProfile" placeholder="profile 过滤" value="'+_mcpEsc(f.profile)+'">'
    +'<input class="mcp-input" style="max-width:150px" id="mcpAuditServer" placeholder="server 过滤" value="'+_mcpEsc(f.server)+'">'
    +'<input class="mcp-input" style="max-width:150px" id="mcpAuditTool" placeholder="tool 过滤" value="'+_mcpEsc(f.tool)+'">'
    +'<select class="mcp-input" style="max-width:110px" id="mcpAuditDecision">'
    +'<option value="">全部决策</option><option value="allow"'+(f.decision==='allow'?' selected':'')+'>allow</option><option value="deny"'+(f.decision==='deny'?' selected':'')+'>deny</option>'
    +'</select>'
    +'<select class="mcp-input" style="max-width:90px" id="mcpAuditLimit">'
    +[50,100,200,500].map(function(n){return '<option value="'+n+'"'+(f.limit===n?' selected':'')+'>'+n+' 条</option>';}).join('')
    +'</select>'
    +'<button class="mcp-btn primary" onclick="mcpAuditQuery()">查询</button>'
    +'<button class="mcp-btn" onclick="mcpAuditCsv()">导出 CSV</button>'
    +'</div>'
    +'<div id="mcpAuditBody"><div class="mcp-muted">Loading…</div></div>';
  mcpAuditQuery();
}

function mcpAuditQuery(){
  const g=function(id){const e=document.getElementById(id);return e?e.value.trim():'';};
  _MCP.auditFilters={profile:g('mcpAuditProfile'),server:g('mcpAuditServer'),tool:g('mcpAuditTool'),decision:g('mcpAuditDecision'),limit:Number(g('mcpAuditLimit'))||100};
  _MCP.auditOffset=0;
  _mcpAuditLoad();
}

async function _mcpAuditLoad(){
  const el=document.getElementById('mcpAuditBody');
  if(!el) return;
  const f=_MCP.auditFilters;
  const qs='profile_key='+encodeURIComponent(f.profile)+'&server_name='+encodeURIComponent(f.server)
    +'&tool_name='+encodeURIComponent(f.tool)+'&decision='+encodeURIComponent(f.decision)
    +'&limit='+f.limit+'&offset='+_MCP.auditOffset;
  const res=await _mcpApi('/api/mcp-platform/audit?'+qs);
  if(res.error){ el.innerHTML='<div class="mcp-card"><div class="mcp-badge err">'+_mcpEsc(res.error)+'</div></div>'; return; }
  _MCP.audit=res;
  _mcpRenderAuditTable(el);
}

function _mcpRenderAuditTable(el){
  const data=_MCP.audit||{total:0,items:[]};
  const items=data.items||[];
  const offset=_MCP.auditOffset;
  const limit=_MCP.auditFilters.limit;
  el.innerHTML=
    '<div class="mcp-muted" style="margin-bottom:8px">共 '+data.total+' 条，当前 '+offset+'–'+(offset+items.length)+'</div>'
    +(items.length?'<div class="mcp-card" style="overflow-x:auto"><table class="mcp-table">'
      +'<tr><th>时间</th><th>Profile</th><th>Server.Tool</th><th>决策</th><th>状态</th><th>时延</th><th>参数</th><th>args_hash</th></tr>'
      +items.map(function(r){
        const deny=r.decision==='deny';
        return '<tr>'
          +'<td class="mcp-kv">'+_mcpEsc((r.ts||'').replace('T',' '))+'</td>'
          +'<td class="mcp-kv">'+_mcpEsc(r.profile_key||'')+'</td>'
          +'<td style="font-family:ui-monospace,monospace">'+_mcpEsc(r.server_name)+'.'+_mcpEsc(r.tool_name)+'</td>'
          +'<td>'+(deny?'<span class="mcp-badge err">deny</span>':'<span class="mcp-badge ok">allow</span>')+'</td>'
          +'<td>'+(r.status==='ok'?'<span class="mcp-badge ok">ok</span>':'<span class="mcp-badge err">'+_mcpEsc(r.status)+'</span>')+'</td>'
          +'<td>'+(r.latency_ms!=null?r.latency_ms+'ms':'-')+'</td>'
          +'<td class="mcp-kv" style="max-width:260px">'+_mcpEsc(r.args_json||'')+'</td>'
          +'<td class="mcp-kv">'+_mcpEsc((r.args_hash||'').slice(0,8))+'</td>'
          +'</tr>';
      }).join('')+'</table></div>'
      +'<div style="display:flex;gap:8px;margin-top:10px">'
      +'<button class="mcp-btn" '+(offset<=0?'disabled':'')+' onclick="_mcpAuditPage(-1)">上一页</button>'
      +'<button class="mcp-btn" '+(offset+items.length>=data.total?'disabled':'')+' onclick="_mcpAuditPage(1)">下一页</button>'
      +'</div>'
      :'<div class="mcp-card"><div class="mcp-muted">无审计记录</div></div>');
}

function _mcpAuditPage(dir){
  _MCP.auditOffset=Math.max(0,_MCP.auditOffset+dir*_MCP.auditFilters.limit);
  _mcpAuditLoad();
}

function mcpAuditCsv(){
  const items=(_MCP.audit&&_MCP.audit.items)||[];
  if(!items.length){ showToast('当前无数据可导出'); return; }
  const cols=['id','ts','profile_key','user_id','session_id','server_name','tool_name','args_json','args_hash','decision','status','latency_ms'];
  const esc=function(v){return '"'+String(v==null?'':v).replace(/"/g,'""')+'"';};
  const csv='\ufeff'+cols.join(',')+'\n'+items.map(function(r){return cols.map(function(c){return esc(r[c]);}).join(',');}).join('\n');
  const blob=new Blob([csv],{type:'text/csv;charset=utf-8'});
  const a=document.createElement('a');
  a.href=URL.createObjectURL(blob);
  a.download='arkon-mcp-audit-'+new Date().toISOString().slice(0,10)+'.csv';
  document.body.appendChild(a);a.click();a.remove();
}

// ── Profile 接入 ──
function _mcpRenderProfiles(el){ _mcpRenderProfilesAsync(el); }

async function _mcpRenderProfilesAsync(el){
  el.innerHTML='<div class="mcp-muted">Loading…</div>';
  const res=await _mcpApi('/api/mcp-platform/profiles');
  if(res.error){ el.innerHTML='<div class="mcp-card"><div class="mcp-badge err">'+_mcpEsc(res.error)+'</div></div>'; return; }
  _MCP.profiles=res.profiles||[];
  if(_MCP.tab!=='profiles') return;
  const last=_MCP.lastToken;
  el.innerHTML=
    (last?'<div class="mcp-card" style="border-color:var(--accent)"><div class="mcp-section-title">已签发 token：'+_mcpEsc(last.profile)+'</div>'
      +'<div class="mcp-kv" id="mcpTokenText" style="word-break:break-all;font-size:12px">'+_mcpEsc(last.token)+'</div>'
      +'<div style="display:flex;gap:8px;margin-top:8px"><button class="mcp-btn" onclick="mcpCopyToken()">复制</button></div>'
      +'<div class="mcp-muted" style="margin-top:6px">明文仅此一次展示；网关侧只存哈希与密文。请立即注入对应 profile 的 config.yaml。</div></div>':'')
    +'<div class="mcp-card"><div class="mcp-muted">接入模型：profile 的 config.yaml 只保留一条 mcp_servers.arkon-gateway 条目；其工具集 = 网关侧授权投影，授权变更即时生效。</div></div>'
    +'<div class="mcp-card"><div class="mcp-section-title">Profile 接入状态</div>'
    +(_MCP.profiles.length?'<table class="mcp-table"><tr><th>Profile</th><th>profile_key</th><th>Token</th><th>config.yaml 注入</th><th style="width:200px">操作</th></tr>'
      +_MCP.profiles.map(function(p){
        const tok=p.token;
        return '<tr><td style="font-weight:600">'+_mcpEsc(p.name)+(p.is_active?' <span class="mcp-badge ok">活跃</span>':'')+(p.is_default?' <span class="mcp-badge">默认</span>':'')+'</td>'
          +'<td class="mcp-kv" style="max-width:220px;word-break:break-all">'+_mcpEsc(p.profile_key)+'</td>'
          +'<td>'+(tok?'<span class="mcp-badge ok">已签发</span><br><span class="mcp-muted">'+_mcpEsc((tok.rotated_at||tok.created_at||'').replace('T',' '))+'</span>':'<span class="mcp-muted">未签发</span>')+'</td>'
          +'<td>'+(p.injected?'<span class="mcp-badge ok">已注入</span>':'<span class="mcp-badge">未注入</span>')+'</td>'
          +'<td><button class="mcp-btn" onclick="mcpIssueToken(\''+_mcpEsc(p.name)+'\',\''+_mcpEsc(p.profile_key)+'\',this)">'+(tok?'重签 token':'签发 token')+'</button> '
          +'<button class="mcp-btn primary" onclick="mcpInjectProfile(\''+_mcpEsc(p.name)+'\',this)">'+(p.injected?'重注入':'注入')+'</button></td></tr>';
      }).join('')+'</table>'
      :'<div class="mcp-muted">暂无 profile</div>')
    +'</div>';
}

async function mcpIssueToken(profileName,profileKey,btn){
  if(btn){btn.disabled=true;}
  try{
    const res=await _mcpApi('/api/mcp-platform/profiles/token',{method:'POST',body:JSON.stringify({profile_key:profileKey})});
    if(res.error){ showToast(res.error); }
    else{
      _MCP.lastToken={profile:profileName,token:res.token};
      showToast('token 已签发（旧 token 立即失效）');
      const el=document.getElementById('mcpMainContent');
      if(el&&_MCP.tab==='profiles') _mcpRenderProfilesAsync(el);
    }
  }catch(e){ showToast('Error: '+e.message); }
  if(btn){btn.disabled=false;}
}

function mcpCopyToken(){
  const el=document.getElementById('mcpTokenText');
  if(el&&navigator.clipboard){ navigator.clipboard.writeText(el.textContent).then(function(){showToast('已复制');}); }
}

async function mcpInjectProfile(profileName,btn){
  if(btn){btn.disabled=true;btn.textContent='注入中…';}
  try{
    const res=await _mcpApi('/api/mcp-platform/profiles/inject',{method:'POST',body:JSON.stringify({profile_name:profileName})});
    if(res.error){ showToast(res.error); }
    else{ showToast('已写入 '+profileName+' 的 config.yaml（agent 侧重载后生效）'); _MCP.lastToken=null; }
  }catch(e){ showToast('Error: '+e.message); }
  if(btn){btn.disabled=false;btn.textContent='注入';}
  const el=document.getElementById('mcpMainContent');
  if(el&&_MCP.tab==='profiles') _mcpRenderProfilesAsync(el);
}
