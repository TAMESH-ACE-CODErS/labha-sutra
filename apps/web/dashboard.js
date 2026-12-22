(() => {
  const $ = (id) => document.getElementById(id);
  const state = { tenants: [], campaigns: [], templates: [], leads: [], report: null, mode: localStorage.getItem('labha_sutra_mode') || 'basic' };

  function apiKey() { return localStorage.getItem('labha_api_key') || 'labha-admin-dev-key'; }
  function headers(json = true) {
    const h = {}; if (json) h['Content-Type'] = 'application/json';
    const k = apiKey(); if (k) h['X-API-Key'] = k; return h;
  }
  async function api(path, opts = {}) {
    const res = await fetch(path, opts);
    const text = await res.text();
    let data; try { data = JSON.parse(text); } catch { data = text; }
    if (!res.ok) { const msg = (data && data.detail) ? data.detail : (typeof data === 'string' ? data : JSON.stringify(data)); throw new Error(msg || `HTTP ${res.status}`); }
    return data;
  }
  function esc(s) { return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function showBox(id, msg, kind) { const el=$(id); if(!el) return; el.textContent = typeof msg === 'string' ? msg : JSON.stringify(msg, null, 2); el.className = 'result-box ' + (kind || ''); }
  function selectedCampaignId() { return $('campaignSelect')?.value || ''; }
  function selectedTenantId() { return $('tenantSelect')?.value || ''; }
  function fmtINR(n){ return '₹' + Number(n||0).toLocaleString('en-IN'); }

  function setMode(mode) {
    state.mode = mode === 'advanced' ? 'advanced' : 'basic';
    localStorage.setItem('labha_sutra_mode', state.mode);
    document.body.classList.toggle('mode-basic', state.mode === 'basic');
    $('modeBasic').classList.toggle('active', state.mode === 'basic');
    $('modeAdvanced').classList.toggle('active', state.mode === 'advanced');
    $('modeLabel').textContent = state.mode === 'basic' ? 'Basic' : 'Advanced';
  }

  function switchView(name) {
    document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.view === name));
    document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
    const titles = {overview:'Overview', launch:'Quick Launch', workspace:'Sheets & Templates', analytics:'Analytics', plans:'Plans', admin:'Admin Hub'};
    $('pageTitle').textContent = titles[name] || 'Labha Sutra';
  }

  async function checkHealth() {
    const pill = $('healthPill');
    try { const d = await api('/health'); pill.classList.add('ok'); pill.classList.remove('bad'); $('healthText').textContent = `API healthy · v${d.version||'0.2.0'}`; }
    catch (e) { pill.classList.add('bad'); pill.classList.remove('ok'); $('healthText').textContent = 'API not reachable'; }
  }

  async function loadTenants() {
    const tenants = await api('/tenants');
    state.tenants = tenants;
    const sel = $('tenantSelect');
    sel.innerHTML = tenants.map(t => `<option value="${esc(t.id)}">${esc(t.name)} (${esc(t.plan_mode)})</option>`).join('') || '<option value="">No tenant</option>';
  }

  async function loadCampaigns() {
    const tenantId = selectedTenantId();
    const q = tenantId ? `?tenant_id=${encodeURIComponent(tenantId)}` : '';
    const items = await api('/campaigns' + q);
    state.campaigns = items;
    const sel = $('campaignSelect');
    const prev = sel.value;
    sel.innerHTML = '<option value="">Select a campaign…</option>' + items.map(c => `<option value="${esc(c.id)}">${esc(c.name)} · ${esc(c.channel)}</option>`).join('');
    if (items.find(c => c.id === prev)) sel.value = prev; else if (items[0]) sel.value = items[0].id;
    syncCampaignMeta();
    await Promise.all([loadTemplates(), refreshReport(), loadLeads(), loadOwnership(true)]);
  }

  function syncCampaignMeta() {
    const c = state.campaigns.find(x => x.id === selectedCampaignId());
    $('sideCampaign').textContent = c ? c.name : 'None';
    const id = selectedCampaignId();
    $('exportMd').href = id ? `/campaigns/${encodeURIComponent(id)}/leakage-report?format=markdown` : '#';
    if (c && $('sheetUrl') && !$('sheetUrl').value) $('sheetUrl').value = c.sheet_url || c.sheet_id || '';
  }

  async function createCampaign() {
    const tenantId = selectedTenantId();
    const name = $('campaignName').value.trim();
    const channel = $('campaignChannel').value;
    if (!tenantId) return showBox('importResult', 'Select a tenant first.', 'err');
    if (!name) return showBox('importResult', 'Campaign name is required.', 'err');
    const c = await api('/campaigns', { method:'POST', headers: headers(), body: JSON.stringify({ tenant_id: tenantId, name, channel, daily_limit:200, max_per_contact:3, column_ownership_json:{lead_uid:'BOT',status_color:'BOT',last_event_at:'BOT',notes:'USER',Name:'BOTH',Phone:'BOTH',Offer:'BOTH'} }) });
    $('campaignName').value = '';
    $('newCampaignRow').style.display = 'none';
    await loadCampaigns();
    $('campaignSelect').value = c.id; syncCampaignMeta();
    await Promise.all([loadTemplates(), refreshReport(), loadLeads(), loadOwnership(true)]);
    showBox('importResult', `Campaign created: ${c.name}`, 'ok');
  }

  async function importLeads() {
    const cid = selectedCampaignId(); if (!cid) return showBox('importResult', 'Select a campaign first.', 'err');
    const file = $('leadFile').files[0]; if (!file) return showBox('importResult', 'Choose a CSV or XLSX file first.', 'err');
    const fd = new FormData(); fd.append('file', file);
    const res = await fetch(`/campaigns/${encodeURIComponent(cid)}/leads/import`, { method:'POST', headers: { 'X-API-Key': apiKey() }, body: fd });
    const data = await res.json(); if (!res.ok) throw new Error(data.detail || JSON.stringify(data));
    showBox('importResult', `Imported ${data.imported} leads. Duplicates skipped: ${data.duplicates_skipped}. Total rows: ${data.rows_total}.`, 'ok');
    await Promise.all([refreshReport(), loadLeads(), loadOwnership(true)]);
  }

  async function loadTemplates() {
    const cid = selectedCampaignId();
    const sel = $('templateSelect');
    if (!cid) { sel.innerHTML = '<option value="">Select a campaign first</option>'; return; }
    const items = await api(`/templates?campaign_id=${encodeURIComponent(cid)}`);
    state.templates = items;
    sel.innerHTML = '<option value="">Select a template…</option>' + items.map(t => `<option value="${esc(t.id)}">${esc(t.name)} · ${esc(t.channel)}</option>`).join('');
  }

  async function saveTemplate() {
    const cid = selectedCampaignId(); if (!cid) return showBox('previewResult', 'Select a campaign first.', 'err');
    let fallback_map = {};
    try { fallback_map = JSON.parse($('tplFallbacks').value || '{}'); } catch { return showBox('previewResult', 'Fallbacks must be valid JSON.', 'err'); }
    const payload = { campaign_id: cid, name: $('tplName').value.trim() || 'Untitled', channel: $('tplChannel').value, body_template: $('tplBody').value, fallback_map };
    const t = await api('/templates', { method:'POST', headers: headers(), body: JSON.stringify(payload) });
    showBox('previewResult', `Template saved: ${t.name}`, 'ok');
    await loadTemplates(); $('templateSelect').value = t.id;
  }

  async function previewTemplate() {
    let fallback_map = {};
    try { fallback_map = JSON.parse($('tplFallbacks').value || '{}'); } catch { fallback_map = {Name:'there', Offer:'our services'}; }
    let rows = state.leads.slice(0,3).map(l => l.raw_columns_json || {});
    if (rows.length === 0) rows = [{Name:'Tamesh', Offer:'Labha Sutra'}, {Offer:'lead recovery'}, {Name:'Pratham', Offer:'follow-up automation'}];
    const data = await api('/templates/preview', { method:'POST', headers: headers(), body: JSON.stringify({ template_body: $('tplBody').value, fallback_map, rows }) });
    const out = data.previews.map((p, i) => `Preview ${i+1}\n${p.body}`).join('\n\n');
    showBox('previewResult', out || 'No preview.', 'ok');
  }

  async function sendCampaign() {
    const cid = selectedCampaignId(); const tid = $('templateSelect').value;
    if (!cid) return showBox('sendResult', 'Select a campaign first.', 'err');
    if (!tid) return showBox('sendResult', 'Save/select a template first.', 'err');
    const dry_run = $('dryRun').checked;
    const confirm = $('confirmSend') ? $('confirmSend').checked : false;
    const force = $('forceSend') ? $('forceSend').checked : false;
    const data = await api(`/campaigns/${encodeURIComponent(cid)}/send`, { method:'POST', headers: headers(), body: JSON.stringify({ template_id: tid, dry_run, confirm, force, limit: 200 }) });
    showBox('sendResult', data, (data.failed || 0) > 0 ? 'err' : 'ok');
    await Promise.all([refreshReport(), loadLeads()]);
  }

  function renderChart(report) {
    const lp = (report && report.lead_performance) || {};
    const items = [
      {label:'Green', value: lp.hot_green || 0, cls:'green'},
      {label:'Yellow', value: lp.warm_yellow || 0, cls:'yellow'},
      {label:'Red', value: lp.rejected_red || 0, cls:'red'},
      {label:'No status', value: Math.max(0, (lp.total_leads||0) - (lp.hot_green||0) - (lp.warm_yellow||0) - (lp.rejected_red||0)), cls:'neutral'}
    ];
    const max = Math.max(1, ...items.map(i=>i.value));
    $('statusChart').innerHTML = items.map(i => {
      const h = Math.round((i.value / max) * 160);
      return `<div class="chart-col"><div class="chart-val">${i.value}</div><div class="chart-bar-wrap"><div class="chart-bar ${i.cls==='yellow'?'yellow':i.cls==='red'?'red':i.cls==='neutral'?'neutral':''}" style="height:${h}px"></div></div><div class="chart-name">${esc(i.label)}</div></div>`;
    }).join('');
  }

  async function refreshReport() {
    const cid = selectedCampaignId();
    if (!cid) { resetKpis(); $('reportBox').textContent='Select a campaign to see the report.'; $('jsonBox').textContent='—'; $('statusChart').innerHTML='<div class="muted">No campaign selected.</div>'; $('recommendations').innerHTML='<div class="rec muted">Select a campaign to see recommendations.</div>'; return; }
    const report = await api(`/campaigns/${encodeURIComponent(cid)}/leakage-report`);
    state.report = report; renderKpis(report); renderChart(report);
    $('reportBox').textContent = formatReport(report);
    $('jsonBox').textContent = JSON.stringify(report, null, 2);
    $('exportMd').href = `/campaigns/${encodeURIComponent(cid)}/leakage-report?format=markdown`;
    const recs = report.recommendations || [];
    $('recommendations').innerHTML = recs.length ? recs.map(r => `<div class="rec">${esc(r)}</div>`).join('') : '<div class="rec muted">No recommendations.</div>';
  }

  function resetKpis() {
    ['kpiTotal','kpiUncontacted','aContacted','aReplied'].forEach(id=>{ if($(id)) $(id).textContent='0'; });
    ['kpiLeakage','aLeakage'].forEach(id=>{ if($(id)) $(id).textContent='₹0'; });
    if ($('kpiHotWarm')) $('kpiHotWarm').textContent = '0 / 0';
    if ($('aConv')) $('aConv').textContent = '0%';
  }
  function renderKpis(r) {
    const lp = r.lead_performance || {}; const ll = r.lead_leakage || {};
    $('kpiTotal').textContent = lp.total_leads ?? 0;
    $('kpiUncontacted').textContent = lp.uncontacted ?? 0;
    $('kpiHotWarm').textContent = `${lp.hot_green ?? 0} / ${lp.warm_yellow ?? 0}`;
    $('kpiLeakage').textContent = fmtINR(ll.estimated_leakage_value_inr || 0);
    $('aContacted').textContent = lp.contacted ?? 0;
    $('aReplied').textContent = lp.replied ?? 0;
    $('aConv').textContent = `${lp.conversion_rate_pct ?? 0}%`;
    $('aLeakage').textContent = fmtINR(ll.estimated_leakage_value_inr || 0);
  }
  function formatReport(r) {
    const lp = r.lead_performance || {}; const ll = r.lead_leakage || {};
    return [
      `Campaign: ${r.campaign?.name || ''}`,
      `Leads: ${lp.total_leads ?? 0} | Contacted: ${lp.contacted ?? 0} | Uncontacted: ${lp.uncontacted ?? 0}`,
      `Replied: ${lp.replied ?? 0} | Hot: ${lp.hot_green ?? 0} | Warm: ${lp.warm_yellow ?? 0} | Red: ${lp.rejected_red ?? 0}`,
      `Inactive no-reply: ${lp.inactive_no_reply ?? 0} | Human-locked: ${lp.human_lock ?? 0}`,
      `Conversion: ${lp.conversion_rate_pct ?? 0}%`,
      ``,
      `Estimated leakage: INR ${Number(ll.estimated_leakage_value_inr||0).toLocaleString('en-IN')}`,
      `Formula: ${ll.formula || ''}`,
      ``,
      `Recommendations:`,
      ...((r.recommendations||[]).map(x => `- ${x}`))
    ].join('\n');
  }

  async function loadLeads() {
    const cid = selectedCampaignId(); const body = $('leadsBody');
    if (!cid) { body.innerHTML = '<tr><td colspan="6" class="muted">Select a campaign.</td></tr>'; return; }
    const status = $('statusFilter').value;
    const q = status ? `?status_color=${encodeURIComponent(status)}` : '';
    const leads = await api(`/campaigns/${encodeURIComponent(cid)}/leads${q}`);
    state.leads = leads;
    if (!leads.length) { body.innerHTML = '<tr><td colspan="6" class="muted">No leads found.</td></tr>'; return; }
    body.innerHTML = leads.map(l => {
      const cols = l.raw_columns_json || {};
      const name = cols.Name || cols.name || cols.full_name || cols.company || cols.Company || '(no name)';
      const pillClass = l.status_color === 'GREEN' ? 'pill-green' : l.status_color === 'YELLOW' ? 'pill-yellow' : l.status_color === 'RED' ? 'pill-red' : 'pill-none';
      const statusLabel = l.status_color === 'NONE' ? 'None' : l.status_color;
      const last = l.last_event_at ? new Date(l.last_event_at).toLocaleString() : '—';
      return `<tr>
        <td>${esc(name)}</td>
        <td class="mono">${esc(l.normalized_phone || l.raw_phone || '')}</td>
        <td><span class="pill ${pillClass}">${esc(statusLabel)}</span></td>
        <td><span class="lock ${l.human_lock ? 'on':''}">${l.human_lock ? 'Locked' : 'Open'}</span></td>
        <td class="muted">${esc(last)}</td>
        <td><button class="mini-btn ${l.human_lock ? '' : 'danger'}" data-lock="${esc(l.lead_uid)}" data-next="${l.human_lock ? '0':'1'}">${l.human_lock ? 'Unlock' : 'Lock'}</button></td>
      </tr>`;
    }).join('');
    body.querySelectorAll('[data-lock]').forEach(btn => btn.addEventListener('click', async () => {
      const uid = btn.getAttribute('data-lock'); const next = btn.getAttribute('data-next') === '1';
      try { await api(`/leads/${encodeURIComponent(uid)}/lock`, { method:'PATCH', headers: headers(), body: JSON.stringify({ human_lock: next, status_color: next ? 'RED' : 'NONE' }) }); await loadLeads(); await refreshReport(); }
      catch(e){ alert(e.message); }
    }));
  }

  async function loadOwnership(silent) {
    const cid = selectedCampaignId(); const body = $('ownershipBody');
    if (!cid) { body.innerHTML = '<tr><td colspan="2" class="muted">Select a campaign.</td></tr>'; return; }
    try {
      const data = await api(`/campaigns/${encodeURIComponent(cid)}/ownership`);
      const map = data.column_ownership_json || {};
      const cols = Object.keys(map);
      if (!cols.length) { body.innerHTML = '<tr><td colspan="2" class="muted">Import leads to detect columns.</td></tr>'; return; }
      body.innerHTML = cols.map(col => {
        const v = (map[col] || 'BOTH').toUpperCase();
        return `<tr><td class="mono">${esc(col)}</td><td>
          <select class="owner-select" data-col="${esc(col)}">
            <option value="BOT" ${v==='BOT'?'selected':''}>BOT</option>
            <option value="USER" ${v==='USER'?'selected':''}>USER</option>
            <option value="BOTH" ${v==='BOTH'?'selected':''}>BOTH</option>
          </select></td></tr>`;
      }).join('');
      if (!silent) $('ownershipMsg').textContent = 'Loaded.';
    } catch(e) { if(!silent) $('ownershipMsg').textContent = e.message; }
  }

  async function saveOwnership() {
    const cid = selectedCampaignId(); if (!cid) return;
    const map = {};
    document.querySelectorAll('.owner-select').forEach(sel => { map[sel.getAttribute('data-col')] = sel.value; });
    await api(`/campaigns/${encodeURIComponent(cid)}/ownership`, { method:'PUT', headers: headers(), body: JSON.stringify({ column_ownership_json: map }) });
    $('ownershipMsg').textContent = 'Saved.';
  }

  async function loadScript() {
    const cid = selectedCampaignId(); if (!cid) return alert('Select a campaign first.');
    const res = await fetch(`/campaigns/${encodeURIComponent(cid)}/apps-script`);
    const text = await res.text();
    $('scriptBox').value = text;
  }
  async function copyScript() { const t = $('scriptBox').value; if (!t) return; await navigator.clipboard.writeText(t); const m=$('scriptMsg'); if(m) m.textContent='Copied.'; }
  function downloadScript() {
    const t = $('scriptBox').value || ''; const blob = new Blob([t], {type:'text/plain'});
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'Code.gs'; a.click(); URL.revokeObjectURL(a.href);
    const m=$('scriptMsg'); if(m) m.textContent='Downloaded Code.gs.';
  }
  function validateScript() {
    const t = $('scriptBox').value || '';
    const required = ['LABHA_API_BASE','LABHA_API_KEY','OWNERSHIP','setupTabs','onEdit','pushLock','syncColors'];
    const missing = required.filter(k => !t.includes(k));
    const msg = $('scriptMsg');
    if (!t.trim()) { if(msg) msg.textContent='Paste or generate a script first.'; return; }
    if (missing.length) { if(msg) msg.textContent='Missing: ' + missing.join(', '); msg.style.color = '#E7B9B3'; }
    else { if(msg) { msg.textContent='Looks good: required hooks found.'; msg.style.color = '#A7DCC8'; } }
  }

  function makeChannelDraft() {
    const body = $('channelDraft').value.trim(); if (!body) { showBox('channelDraftResult','Write a short value-first update first.','err'); return; }
    const draft = body + '\n\n— Erster Mond';
    showBox('channelDraftResult', `WHATSAPP CHANNEL DRAFT (manual publish)\n\n${draft}\n\n[Draft only. No auto-posting.]`, 'ok');
  }

  async function loadEvents() {
    const cid = selectedCampaignId(); const body = $('eventsBody');
    if (!cid) { body.innerHTML = '<tr><td colspan="4" class="muted">No campaign selected.</td></tr>'; return; }
    const events = await api(`/campaigns/${encodeURIComponent(cid)}/events`);
    if (!events.length) { body.innerHTML = '<tr><td colspan="4" class="muted">No events yet.</td></tr>'; return; }
    body.innerHTML = events.slice(0,20).map(e => {
      const t = e.created_at ? new Date(e.created_at).toLocaleString() : '—';
      return `<tr><td class="muted">${esc(t)}</td><td><span class="pill ${e.event_type==='SENT'?'pill-green':e.event_type==='FAILED'?'pill-red':e.event_type==='REPLIED'?'pill-green':e.event_type==='DRY_RUN'?'pill-none':'pill-yellow'}">${esc(e.event_type)}</span></td><td class="mono">${esc(e.channel||'—')}</td><td class="mono muted">${esc((e.lead_id||'').slice(0,8))}</td></tr>`;
    }).join('');
  }

  async function refreshAll() { await Promise.all([refreshReport(), loadLeads(), loadEvents()]); }

  // --- Admin / Plans ---
  function openAccessModal() { $('accessModal').classList.add('open'); $('accessModal').setAttribute('aria-hidden','false'); $('accessMsg').textContent=''; $('accessCode').value=''; setTimeout(()=>$('accessCode').focus(), 50); }
  function closeAccessModal() { $('accessModal').classList.remove('open'); $('accessModal').setAttribute('aria-hidden','true'); }

  async function submitAccess() {
    const code = $('accessCode').value || '';
    if (!code) { $('accessMsg').textContent = 'Enter your access code to continue.'; return; }
    $('accessMsg').textContent = 'Checking…';
    try {
      const res = await fetch('/api/admin/unlock', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({code}) });
      const data = await res.json().catch(()=> ({}));
      if (!res.ok) { $('accessMsg').textContent = data.detail || 'Unable to continue.'; return; }
      closeAccessModal();
      switchView('admin');
      await loadHub();
    } catch (e) { $('accessMsg').textContent = 'Unable to continue.'; }
  }

  async function loadHub() {
    try {
      const res = await fetch('/api/admin/hub', { credentials: 'same-origin' });
      const data = await res.json().catch(()=> ({}));
      if (!res.ok) { showHubLocked(); return; }
      renderHubGroup('erster_mond', data.groups?.erster_mond || []);
      renderHubGroup('personal', data.groups?.personal || []);
      renderHubGroup('clients', data.groups?.clients || []);
    } catch (e) { showHubLocked(); }
  }

  function showHubLocked() {
    ['erster_mond','personal','clients'].forEach(k => { const el = $('hub-'+k); if (el) el.innerHTML = '<tr><td colspan="6" class="muted">Locked.</td></tr>'; });
  }

  function renderHubGroup(key, items) {
    const el = $('hub-' + key); if (!el) return;
    if (!items.length) { el.innerHTML = '<tr><td colspan="6" class="muted">No campaigns yet.</td></tr>'; return; }
    el.innerHTML = items.map(c => {
      const plan = c.bundle_type === 'COMBINED_PLAN' ? 'Combined plan' : 'Automation only';
      const expiry = c.expires_at ? new Date(c.expires_at).toLocaleDateString() : 'No expiry';
      const billing = c.monthly_charge_inr ? `₹${Number(c.monthly_charge_inr).toLocaleString('en-IN')}/mo` : (c.owner_category === 'ERSTER_MOND' ? 'Internal' : '—');
      const owner = c.created_for || (c.owner_category === 'ERSTER_MOND' ? 'Erster Mond' : (c.owner_category === 'PERSONAL' ? 'Personal' : 'Client'));
      return `<tr>
        <td>${esc(c.name || '')}<div class="muted mono" style="font-size:11px;margin-top:4px">${esc((c.id||'').slice(0,8))}</div></td>
        <td>${esc(owner)}</td>
        <td>${esc(plan)}</td>
        <td><span class="pill ${c.status==='ACTIVE'?'pill-green':c.status==='PAUSED'?'pill-yellow':c.status==='EXPIRED'?'pill-red':'pill-none'}">${esc(c.status||'DRAFT')}</span></td>
        <td class="muted">${esc(expiry)}</td>
        <td class="mono">${esc(billing)}</td>
      </tr>`;
    }).join('');
  }

  async function adminLogout() {
    try { await fetch('/api/admin/logout', {method:'POST'}); } catch {}
    showHubLocked();
    switchView('overview');
  }

  function setAdminTab(key) {
    document.querySelectorAll('.admin-tab').forEach(b => b.classList.toggle('active', b.dataset.adminTab === key));
    document.querySelectorAll('.admin-pane').forEach(p => p.classList.toggle('active', p.id === 'admin-' + key));
  }

  async function calcPrice() {
    const channels = Array.from(document.querySelectorAll('.ch:checked')).map(x=>x.value);
    const body = { channels, daily_messages: Number($('pDaily').value||0), duration_days: Number($('pDays').value||0), contacts: Number($('pContacts').value||0) };
    try {
      const data = await api('/api/pricing/estimate', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) });
      $('pTotal').textContent = `₹${Number(data.total_estimate_inr||0).toLocaleString('en-IN')}`;
      const b = data.breakdown || {};
      $('pBreakdown').textContent = `Platform ₹${Number(b.platform_fee||0).toLocaleString('en-IN')} + messages ₹${Number(b.estimated_message_cost||0).toLocaleString('en-IN')} - discount ₹${Number(b.volume_discount||0).toLocaleString('en-IN')}`;
      $('priceMsg').textContent = (data.notes||[]).join(' ');
      $('priceMsg').className = 'result-box ok';
    } catch (e) { $('priceMsg').textContent = e.message; $('priceMsg').className='result-box err'; }
  }

  function bind() {
    document.querySelectorAll('.nav-item[data-view]').forEach(btn => btn.addEventListener('click', () => { switchView(btn.dataset.view); if (btn.dataset.view==='analytics' || btn.dataset.view==='overview') refreshAll().catch(console.error); }));
    $('modeBasic').addEventListener('click', () => setMode('basic'));
    $('modeAdvanced').addEventListener('click', () => setMode('advanced'));
    const plansBtn = $('plansBtn'); if (plansBtn) plansBtn.addEventListener('click', () => { switchView('plans'); calcPrice().catch(()=>{}); });
    const adminBtn = $('adminAccessBtn'); if (adminBtn) adminBtn.addEventListener('click', async () => {
      // if already authenticated, go straight to hub
      try { const r = await fetch('/api/admin/session', {credentials:'same-origin'}); const d = await r.json(); if (d.authenticated) { switchView('admin'); await loadHub(); return; } } catch {}
      openAccessModal();
    });
    const closeAccess = $('closeAccess'); if (closeAccess) closeAccess.addEventListener('click', closeAccessModal);
    const submitAccessBtn = $('submitAccess'); if (submitAccessBtn) submitAccessBtn.addEventListener('click', () => submitAccess());
    const accessCode = $('accessCode'); if (accessCode) accessCode.addEventListener('keydown', (e)=>{ if(e.key==='Enter') submitAccess(); });
    const accessModal = $('accessModal'); if (accessModal) accessModal.addEventListener('click', (e)=>{ if(e.target===accessModal) closeAccessModal(); });
    document.querySelectorAll('.admin-tab').forEach(btn => btn.addEventListener('click', ()=> setAdminTab(btn.dataset.adminTab)));
    const refreshHub = $('refreshHub'); if (refreshHub) refreshHub.addEventListener('click', ()=> loadHub());
    const adminLogoutBtn = $('adminLogout'); if (adminLogoutBtn) adminLogoutBtn.addEventListener('click', ()=> adminLogout());
    const calcPriceBtn = $('calcPrice'); if (calcPriceBtn) calcPriceBtn.addEventListener('click', ()=> calcPrice());
    const checkoutStub = $('checkoutStub'); if (checkoutStub) checkoutStub.addEventListener('click', ()=> { $('priceMsg').className='result-box ok'; $('priceMsg').textContent='Self-serve checkout is ready to connect (Razorpay/UPI). For now, contact Erster Mond to activate this setup.'; });
    $('refreshTenants').addEventListener('click', () => loadTenants().catch(e=>showBox('importResult',e.message,'err')));
    $('newCampaignBtn').addEventListener('click', () => { const r=$('newCampaignRow'); r.style.display = r.style.display==='none' ? 'block':'none'; });
    $('createCampaign').addEventListener('click', () => createCampaign().catch(e=>showBox('importResult',e.message,'err')));
    $('campaignSelect').addEventListener('change', () => { syncCampaignMeta(); Promise.all([loadTemplates(), refreshAll(), loadOwnership(true)]).catch(console.error); });
    $('importBtn').addEventListener('click', () => importLeads().catch(e=>showBox('importResult',e.message,'err')));
    $('previewBtn').addEventListener('click', () => previewTemplate().catch(e=>showBox('previewResult',e.message,'err')));
    $('saveTemplateBtn').addEventListener('click', () => saveTemplate().catch(e=>showBox('previewResult',e.message,'err')));
    $('sendBtn').addEventListener('click', () => sendCampaign().catch(e=>showBox('sendResult',e.message,'err')));
    $('refreshReportBtn').addEventListener('click', () => refreshReport().catch(e=>showBox('sendResult',e.message,'err')));
    $('refreshOverview').addEventListener('click', () => refreshAll().catch(console.error));
    $('refreshAnalytics').addEventListener('click', () => refreshAll().catch(console.error));
    $('reloadLeadsTable').addEventListener('click', () => loadLeads().catch(console.error));
    $('statusFilter').addEventListener('change', () => loadLeads().catch(console.error));
    $('loadOwnership').addEventListener('click', () => loadOwnership(false).catch(e=>{ $('ownershipMsg').textContent=e.message; }));
    $('saveOwnership').addEventListener('click', () => saveOwnership().catch(e=>{ $('ownershipMsg').textContent=e.message; }));
    $('loadScript').addEventListener('click', () => loadScript().catch(e=>alert(e.message)));
    $('copyScript').addEventListener('click', () => copyScript().catch(e=>alert(e.message)));
    $('downloadScript').addEventListener('click', downloadScript);
    const vs = $('validateScript'); if (vs) vs.addEventListener('click', validateScript);
    $('makeChannelDraft').addEventListener('click', makeChannelDraft);
    $('saveSheetBtn').addEventListener('click', async () => {
      const cid = selectedCampaignId(); if (!cid) return showBox('channelDraftResult','Select a campaign first.','err');
      const sheet_url = $('sheetUrl').value.trim();
      try {
        await api(`/campaigns/${encodeURIComponent(cid)}`, { method:'PATCH', headers: headers(), body: JSON.stringify({ sheet_url }) });
        showBox('channelDraftResult', 'Sheet reference saved to campaign.', 'ok');
        await loadCampaigns();
      } catch(e) { showBox('channelDraftResult', e.message, 'err'); }
    });
  }

  async function init() {
    setMode(state.mode);
    bind();
    await checkHealth();
    await loadTenants();
    await loadCampaigns();
    await refreshAll();
  }

  init().catch(e => { console.error(e); $('healthText').textContent = 'API not reachable. Start the server.'; $('healthPill').classList.add('bad'); });
})();
