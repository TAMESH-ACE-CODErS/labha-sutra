(() => {
  const $ = (id) => document.getElementById(id);
  const state = {
    tenants: [], campaigns: [], templates: [], leads: [], report: null,
    health: null, preflight: null, tracking: null, ranSend: false,
    previewReady: false, mode: localStorage.getItem('labha_sutra_mode') || 'basic',
  };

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
  function showBox(id, msg, kind) {
    const el = $(id); if (!el) return;
    el.textContent = typeof msg === 'string' ? msg : JSON.stringify(msg, null, 2);
    el.className = 'result-box ' + (kind || '');
  }
  function showGatewayError(msg) {
    const el = $('gatewayError'); if (!el) return;
    if (!msg) { el.hidden = true; el.textContent = ''; return; }
    el.hidden = false; el.textContent = msg;
  }
  function selectedCampaignId() { return $('campaignSelect')?.value || ''; }
  function selectedTenantId() { return $('tenantSelect')?.value || ''; }
  function fmtINR(n) { return '₹' + Number(n || 0).toLocaleString('en-IN'); }

  function setMode(mode) {
    state.mode = mode === 'advanced' ? 'advanced' : 'basic';
    localStorage.setItem('labha_sutra_mode', state.mode);
    document.body.classList.toggle('mode-basic', state.mode === 'basic');
    $('modeBasic').classList.toggle('active', state.mode === 'basic');
    $('modeAdvanced').classList.toggle('active', state.mode === 'advanced');
    $('modeLabel').textContent = state.mode === 'basic' ? 'Basic' : 'Advanced';
    const hint = $('modeHint');
    if (hint) hint.textContent = state.mode === 'basic'
      ? 'Basic shows the essential 4-step path only.'
      : 'Advanced reveals fallbacks, Apps Script, JSON diagnostics and force options.';
  }

  function switchView(name) {
    document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.view === name));
    document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
    const titles = {
      roadmap: '4-Step Roadmap', overview: 'Overview', workspace: 'Sheets & Templates',
      analytics: 'Analytics', plans: 'Plans', admin: 'Admin Hub',
    };
    $('pageTitle').textContent = titles[name] || 'Labha Sutra';
  }

  // Sequential 4-step checkbox roadmap: auto-check only when real evidence exists.
  function updateStepChecks() {
    const done = {
      1: Boolean(state.health),
      2: Boolean(state.templates.length && state.previewReady),
      3: Boolean(state.preflight && state.preflight.counts && state.preflight.counts.valid_mobile > 0),
      4: Boolean(state.ranSend && state.tracking && state.report),
    };
    for (let i = 1; i <= 4; i++) {
      const cb = $('checkStep' + i);
      const pill = $('stepState' + i);
      if (cb) cb.checked = done[i];
      if (pill) { pill.textContent = done[i] ? 'Complete' : 'Pending'; pill.classList.toggle('done', done[i]); }
    }
  }

  function renderGatewayBanner(d) {
    state.health = d;
    const gw = d.gateways || {};
    const wa = gw.whatsapp || {};
    const em = gw.email || {};
    const waMode = d.whatsapp_mode || gw.whatsapp_mode || wa.mode || 'MOCK';
    const emMode = d.email_mode || gw.email_mode || em.mode || 'MOCK';
    const banner = $('gatewayBanner');
    const live = waMode === 'LIVE';
    banner.classList.toggle('live', live);
    banner.classList.toggle('warn', !live);
    $('waStatusLine').textContent = live
      ? `WHATSAPP: LIVE (${wa.provider_label || 'WAHA / Evolution / Cloud API'})`
      : 'WHATSAPP: MOCK / DRY_RUN';
    $('waWarning').textContent = live
      ? (wa.detail || 'Live WhatsApp gateway connected.')
      : (wa.warning || 'No real WhatsApp gateway connected — messages will NOT arrive on phones');
    $('gatewayDetail').textContent = wa.detail || '';
    $('emailStatusLine').textContent = `EMAIL: ${emMode}`;
    $('emailDetail').textContent = em.detail || '';
    document.querySelector('.gw-email').classList.toggle('gw-ready', emMode === 'SMTP READY');
    const hint = $('sendGateHint');
    if (hint) hint.textContent = live
      ? 'Live gateway connected. Dry Run still simulates; Send Live sends for real.'
      : 'No real WhatsApp gateway connected — messages will NOT arrive on phones. Send Live will require explicit confirmation and report the failure.';
    updateStepChecks();
  }

  async function checkHealth() {
    const pill = $('healthPill');
    try {
      const d = await api('/health');
      pill.classList.add('ok'); pill.classList.remove('bad');
      $('healthText').textContent = `API healthy · v${d.version || '0.2.0'}`;
      renderGatewayBanner(d);
    } catch (e) {
      pill.classList.add('bad'); pill.classList.remove('ok');
      $('healthText').textContent = 'API not reachable';
      showGatewayError('API not reachable — cannot verify gateway status. Start the server with run.bat / run.sh.');
    }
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
    await Promise.all([loadTemplates(), refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadOwnership(true)]);
  }

  function syncCampaignMeta() {
    const c = state.campaigns.find(x => x.id === selectedCampaignId());
    $('sideCampaign').textContent = c ? c.name : 'None';
    const id = selectedCampaignId();
    const href = id ? `/campaigns/${encodeURIComponent(id)}/leakage-report?format=markdown` : '#';
    if ($('exportMd')) $('exportMd').href = href;
    if ($('exportMdAnalytics')) $('exportMdAnalytics').href = href;
    if (c && $('sheetRef') && !$('sheetRef').value) $('sheetRef').value = c.sheet_url || c.sheet_id || '';
  }

  async function createCampaign() {
    const tenantId = selectedTenantId();
    const name = $('campaignName').value.trim();
    const channel = $('campaignChannel').value;
    if (!tenantId) return showBox('importResult', 'Select a tenant first.', 'err');
    if (!name) return showBox('importResult', 'Campaign name is required.', 'err');
    const c = await api('/campaigns', { method:'POST', headers: headers(), body: JSON.stringify({
      tenant_id: tenantId, name, channel, daily_limit: 200, max_per_contact: 3,
      column_ownership_json: {lead_uid:'BOT', status_color:'BOT', last_event_at:'BOT', notes:'USER', Name:'BOTH', Phone:'BOTH', Email:'BOTH', Objective:'BOTH'},
    }) });
    $('campaignName').value = '';
    $('newCampaignRow').style.display = 'none';
    await loadCampaigns();
    $('campaignSelect').value = c.id; syncCampaignMeta();
    await Promise.all([loadTemplates(), refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadOwnership(true)]);
    showBox('importResult', `Campaign created: ${c.name}`, 'ok');
  }

  async function afterLeadsChanged(message, kind) {
    showBox('importResult', message, kind || 'ok');
    await Promise.all([refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadOwnership(true), loadEvents()]);
    updateStepChecks();
  }

  async function importLeads() {
    const cid = selectedCampaignId(); if (!cid) return showBox('importResult', 'Select a campaign first.', 'err');
    const file = $('leadFile').files[0]; if (!file) return showBox('importResult', 'Choose a CSV, XLSX or XLS file first.', 'err');
    const fd = new FormData(); fd.append('file', file);
    const res = await fetch(`/campaigns/${encodeURIComponent(cid)}/leads/import`, { method:'POST', headers: { 'X-API-Key': apiKey() }, body: fd });
    const data = await res.json(); if (!res.ok) throw new Error(data.detail || JSON.stringify(data));
    const parts = [`Imported ${data.imported} leads from ${data.source}.`, `Duplicates skipped: ${data.duplicates_skipped}.`, `Rows: ${data.rows_total}.`];
    if (data.invalid_format_count) parts.push(`INVALID_PHONE logged: ${data.invalid_format_count} (never marked sent).`);
    await afterLeadsChanged(parts.join(' '), 'ok');
  }

  async function importFromSheet() {
    const cid = selectedCampaignId(); if (!cid) return showBox('importResult', 'Select a campaign first.', 'err');
    const sheet_url = $('sheetUrl').value.trim();
    if (!sheet_url) return showBox('importResult', 'Paste a public Google Sheet URL or ID first.', 'err');
    const data = await api(`/campaigns/${encodeURIComponent(cid)}/leads/from-sheet`, {
      method: 'POST', headers: headers(), body: JSON.stringify({ sheet_url }),
    });
    await afterLeadsChanged(`Google Sheet imported: ${data.imported} leads. Duplicates skipped: ${data.duplicates_skipped}. Invalid phone: ${data.invalid_format_count}.`, 'ok');
  }

  function phoneCheck(cc, raw) {
    const text = (raw || '').trim();
    const digits = text.replace(/\D/g, '');
    if (text.startsWith('+')) {
      if (/^\d{8,15}$/.test(digits)) return { ok: true, msg: '✓ Valid international number' };
      return { ok: false, msg: '✗ Invalid international number (8-15 digits after +)' };
    }
    if (cc === '+91') {
      let d = digits;
      if (d.startsWith('91') && d.length === 12) d = d.slice(2);
      if (d.startsWith('0') && d.length === 11) d = d.slice(1);
      if (/^\d{10}$/.test(d) && /^[6-9]/.test(d)) return { ok: true, msg: '✓ Valid (+91 10-digit mobile)' };
      if (!/^\d+$/.test(d)) return { ok: false, msg: '✗ Digits only' };
      return { ok: false, msg: `✗ India requires 10-digit mobile starting 6-9 (got ${d.length} digits)` };
    }
    const expected = { '+1': 10, '+44': 10, '+971': 9 }[cc] || 0;
    if (expected && digits.length === expected) return { ok: true, msg: `✓ Valid for ${cc}` };
    return { ok: false, msg: `✗ ${cc} requires ${expected || 'a valid number of'} digits (got ${digits.length})` };
  }

  function updateSinglePhoneValidation() {
    const el = $('singlePhoneValid');
    if (!el) return;
    const phone = ($('singlePhone')?.value || '').trim();
    if (!phone) { el.textContent = 'Enter the phone number (digits only).'; el.className = 'muted'; el.title = ''; return; }
    const res = phoneCheck($('singleCountryCode')?.value || '+91', phone);
    el.textContent = res.msg;
    el.title = res.msg;
    el.className = res.ok ? 'ok' : 'bad';
  }

  async function addSingleLead() {
    const cid = selectedCampaignId(); if (!cid) return showBox('importResult', 'Select a campaign first.', 'err');
    const payload = {
      name: $('singleName').value.trim(),
      phone: ($('singlePhone')?.value || '').trim().replace(/\D/g, ''),
      country_code: $('singleCountryCode')?.value || '+91',
      email: $('singleEmail').value.trim() || null,
      objective: $('singleObjective').value.trim() || null,
    };
    if (!payload.phone) return showBox('importResult', 'Phone is required.', 'err');
    const data = await api(`/campaigns/${encodeURIComponent(cid)}/leads/single`, {
      method: 'POST', headers: headers(), body: JSON.stringify(payload),
    });
    if (!data.ok) {
      await afterLeadsChanged(`${data.error_reason} — logged as ${data.event?.event_type || 'INVALID_PHONE'}. Fix the number before running automation.`, 'err');
      return;
    }
    $('singleName').value = ''; $('singlePhone').value = ''; $('singleEmail').value = ''; $('singleObjective').value = '';
    await afterLeadsChanged(`Lead added & validated: ${data.name} · ${data.normalized_phone} (${data.validation_status}).`, 'ok');
  }

  async function refreshPreflight() {
    const cid = selectedCampaignId();
    const set = (id, v) => { if ($(id)) $(id).textContent = v; };
    if (!cid) {
      set('pfTotal', '0 rows'); set('pfValid', 0); set('pfInvalid', 0); set('pfDuplicate', 0); set('pfSuppressed', 0);
      set('pfIssues', 'Select a campaign to see validation results.'); state.preflight = null; updateStepChecks(); return;
    }
    const d = await api(`/campaigns/${encodeURIComponent(cid)}/preflight`);
    state.preflight = d;
    const c = d.counts || {};
    set('pfTotal', `${d.total_rows} rows`);
    set('pfValid', c.valid_mobile || 0);
    set('pfInvalid', c.invalid_format || 0);
    set('pfDuplicate', c.duplicate || 0);
    set('pfSuppressed', c.suppressed || 0);
    const issues = d.issues || [];
    set('pfIssues', issues.length
      ? issues.slice(0, 8).map(i => `${i.status} · ${i.phone || '(no phone)'} · ${i.error_reason}`).join('\n')
      : 'No invalid, duplicate or suppressed rows.');
    updateStepChecks();
  }

  function applyTemplate(t) {
    if (!t) return;
    const channels = (t.channels_json && t.channels_json.length) ? t.channels_json : (t.channel ? [t.channel] : ['WHATSAPP']);
    document.querySelectorAll('.ch').forEach(cb => { cb.checked = channels.includes(cb.value); });
    $('tplBody').value = t.body_template || '';
    if ($('tplName')) $('tplName').value = t.name || '';
    if ($('tplFallbacks')) $('tplFallbacks').value = JSON.stringify(t.fallback_map || {}, null, 0);
    if ($('isGlobalCheck')) $('isGlobalCheck').checked = Boolean(t.is_global);
    state.previewReady = false;
    updateStepChecks();
  }

  async function loadTemplates() {
    const cid = selectedCampaignId();
    const sel = $('templateSelect');
    let items = [];
    try { items = await api('/templates'); } catch(e) { items = []; }
    state.templates = items;
    // Select list: campaign templates first, then global ones
    let options = [];
    const seen = new Set();
    for (const t of items) { if (t.campaign_id === cid && !seen.has(t.id)) { seen.add(t.id); options.push(t); } }
    for (const t of items) { if (t.is_global && !seen.has(t.id)) { seen.add(t.id); options.push(t); } }
    sel.innerHTML = '<option value="">Select a template…</option>' + options.map(t => `<option value="${esc(t.id)}">${esc(t.name)} · ${esc(t.channel || (t.channels_json||[]).join(', '))}</option>`).join('');
    if (options[0]) sel.value = options[0].id;
    applyTemplate(options[0] || null);
    await renderTemplateLibrary();
    updateStepChecks();
  }

  async function renderTemplateLibrary() {
    const term = ($('templateSearch')?.value || '').trim();
    let items;
    try {
      items = term ? await api(`/templates?search=${encodeURIComponent(term)}`) : await api('/templates');
    } catch(e) { items = []; }
    const el = $('templateCards');
    if (!el) return;
    if (!items.length) { el.innerHTML = '<div class="rec muted">No templates found.</div>'; return; }
    el.innerHTML = items.map(t => `
        <div class="tpl-card">
          <div class="tpl-name">${esc(t.name)}</div>
          <div class="tpl-meta muted mono">${esc(((t.channels_json && t.channels_json.length) ? t.channels_json.join(', ') : (t.channel || 'WHATSAPP')))}${t.is_global ? ' · GLOBAL' : ''}</div>
          <div class="tpl-body muted">${esc((t.body_template||'').slice(0,120))}</div>
          <div class="inline">
            <button class="btn btn-ghost btn-sm" data-use="${esc(t.id)}">Use in This Campaign</button>
          </div>
        </div>`).join('');
    el.querySelectorAll('[data-use]').forEach(btn => btn.addEventListener('click', async () => {
        const tid = btn.getAttribute('data-use');
        const cid = selectedCampaignId();
        if (!cid) { alert('Select a campaign first.'); return; }
        try {
            const data = await api(`/templates/${encodeURIComponent(tid)}/use`, { method:'POST', headers: headers(), body: JSON.stringify({ campaign_id: cid }) });
            alert(data.already_in_campaign ? 'Template already in this campaign.' : 'Template copied to this campaign.');
            await loadTemplates();
        } catch(e) { alert(e.message); }
    }));
  }

  async function saveTemplate() {
    const cid = selectedCampaignId(); if (!cid) return showBox('previewResult', 'Select a campaign first.', 'err');
    let fallback_map = {};
    try { fallback_map = JSON.parse($('tplFallbacks').value || '{}'); } catch { return showBox('previewResult', 'Fallbacks must be valid JSON.', 'err'); }
    const channels = Array.from(document.querySelectorAll('.ch:checked')).map(x=>x.value);
    if (!channels.length) return showBox('previewResult', 'Select at least one channel.', 'err');
    const payload = {
      campaign_id: cid, name: $('tplName').value.trim() || 'Untitled',
      channels, is_global: $('isGlobalCheck') ? $('isGlobalCheck').checked : false,
      body_template: $('tplBody').value, fallback_map,
    };
    const t = await api('/templates', { method:'POST', headers: headers(), body: JSON.stringify(payload) });
    showBox('previewResult', `Template saved: ${t.name}`, 'ok');
    await loadTemplates();
    $('templateSelect').value = t.id; applyTemplate(t);
  }

  async function previewTemplate() {
    let fallback_map = {};
    try { fallback_map = JSON.parse($('tplFallbacks').value || '{}'); } catch { fallback_map = {Name:'there'}; }
    const first = state.leads[0];
    const rows = first
      ? [first.raw_columns_json || {}]
      : [{ Name: 'Tamesh Bhave', Phone: '+917020536632', Objective: 'Cold demo pitch', Offer: 'Erster Mond services' }];
    const label = rows[0].Name || rows[0].name || 'sample row';
    const data = await api('/templates/preview', { method:'POST', headers: headers(), body: JSON.stringify({ template_body: $('tplBody').value, fallback_map, rows }) });
    const body = data.previews?.[0]?.body || 'No preview.';
    showBox('previewResult', `Live 1-row preview (${label})\n\n${body}`, 'ok');
    state.previewReady = true;
    updateStepChecks();
  }

  async function runSend(live) {
    const cid = selectedCampaignId(); const tid = $('templateSelect').value;
    showGatewayError('');
    if (!cid) return showBox('sendResult', 'Select a campaign first.', 'err');
    if (!tid) return showBox('sendResult', 'Save/select a template first.', 'err');
    const waMode = state.health?.whatsapp_mode || state.health?.gateways?.whatsapp_mode || 'MOCK';
    const mockDetail = 'No real WhatsApp gateway connected — messages will NOT arrive on phones';
    if (live && waMode !== 'LIVE') {
      showGatewayError(`No live WhatsApp gateway connected — message was NOT sent to the phone. Connect WAHA / Evolution / Meta Cloud API before sending live (see README.md).`);
      const ok = window.confirm(`${mockDetail}\n\nSend Live will NOT deliver any message and will be logged as a failed/mock send. Continue anyway?`);
      if (!ok) return showBox('sendResult', 'Live send cancelled — no messages attempted.', 'err');
    }
    const confirm = live ? true : Boolean($('confirmSend')?.checked);
    const force = Boolean($('forceSend')?.checked);
    const data = await api(`/campaigns/${encodeURIComponent(cid)}/send`, {
      method:'POST', headers: headers(),
      body: JSON.stringify({ template_id: tid, dry_run: !live, confirm, force, limit: 200 }),
    });
    const bad = (data.failed || 0) + (data.invalid_phone_count || 0) + (data.not_on_whatsapp_count || 0);
    const firstErr = (data.details || []).find(d => d.error_reason)?.error_reason;
    const summary = [
      `Status: sent=${data.sent || 0} · dry_run=${data.dry_run || 0} · mock_sent=${data.mock_sent || 0} · failed=${data.failed || 0}`,
      firstErr ? `error_reason: ${firstErr}` : '',
      JSON.stringify(data, null, 2),
    ].filter(Boolean).join('\n\n');
    showBox('sendResult', summary, bad > 0 || firstErr ? 'err' : 'ok');
    const detailErr = (data.details || []).find(d => d.error_reason && /GATEWAY_ERROR|MOCK_SENT|FAILED/.test(d.error_reason));
    if (detailErr || (data.gateway_detail && /unreachable|no linked/i.test(data.gateway_detail))) {
      showGatewayError(detailErr ? detailErr.error_reason : data.gateway_detail);
    }
    state.ranSend = true;
    await Promise.all([refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadEvents()]);
    updateStepChecks();
  }

  function renderChart(report) {
    const lp = (report && report.lead_performance) || {};
    const items = [
      {label:'Green', value: lp.hot_green || 0, cls:'green'},
      {label:'Yellow', value: lp.warm_yellow || 0, cls:'yellow'},
      {label:'Red', value: lp.rejected_red || 0, cls:'red'},
      {label:'No status', value: Math.max(0, (lp.total_leads||0) - (lp.hot_green||0) - (lp.warm_yellow||0) - (lp.rejected_red||0)), cls:'neutral'},
    ];
    const max = Math.max(1, ...items.map(i => i.value));
    $('statusChart').innerHTML = items.map(i => {
      const h = Math.round((i.value / max) * 160);
      return `<div class="chart-col"><div class="chart-val">${i.value}</div><div class="chart-bar-wrap"><div class="chart-bar ${i.cls === 'green' ? '' : i.cls}" style="height:${h}px"></div></div><div class="chart-name">${esc(i.label)}</div></div>`;
    }).join('');
  }

  function formatReport(r) {
    const lp = r.lead_performance || {}; const ll = r.lead_leakage || {};
    return [
      `Campaign: ${r.campaign?.name || ''}`,
      `Leads: ${lp.total_leads ?? 0} | Contacted: ${lp.contacted ?? 0} | Uncontacted: ${lp.uncontacted ?? 0}`,
      `Replied: ${lp.replied ?? 0} | Hot: ${lp.hot_green ?? 0} | Warm: ${lp.warm_yellow ?? 0} | Red: ${lp.rejected_red ?? 0}`,
      `Inactive no-reply: ${lp.inactive_no_reply ?? 0} | Human-locked: ${lp.human_lock ?? 0}`,
      `Unreached / Failed Send Leaks: ${ll.unreached_failed_send_leaks ?? 0}`,
      `Failed sends: ${ll.failed_count ?? 0} | Invalid phone: ${ll.invalid_phone_count ?? 0} | Not on WhatsApp: ${ll.not_on_whatsapp_count ?? 0}`,
      `Conversion: ${lp.conversion_rate_pct ?? 0}%`,
      ``,
      `Estimated leakage: INR ${Number(ll.estimated_leakage_value_inr || 0).toLocaleString('en-IN')}`,
      `Formula: ${ll.formula || ''}`,
      ``,
      `Recommendations:`,
      ...((r.recommendations || []).map(x => `- ${x}`)),
    ].join('\n');
  }

  function renderKpis(r) {
    const lp = r.lead_performance || {}; const ll = r.lead_leakage || {};
    const set = (id, v) => { if ($(id)) $(id).textContent = v; };
    set('kpiLeakage', fmtINR(ll.estimated_leakage_value_inr || 0));
    set('kpiUncontacted', lp.uncontacted ?? 0);
    set('kpiTotal', lp.total_leads ?? 0);
    set('kpiReplies', `${lp.replied ?? 0} replies`);
    set('leakUnreached', ll.unreached_failed_send_leaks ?? 0);
    set('leakUnreachedSub', `Failed ${ll.failed_count ?? 0} · Invalid phone ${ll.invalid_phone_count ?? 0} · Not on WhatsApp ${ll.not_on_whatsapp_count ?? 0}`);
    set('ovLeakage', fmtINR(ll.estimated_leakage_value_inr || 0));
    set('ovTotal', lp.total_leads ?? 0);
    set('ovUncontacted', lp.uncontacted ?? 0);
    set('ovHotWarm', `${lp.hot_green ?? 0} / ${lp.warm_yellow ?? 0}`);
    set('aContacted', lp.contacted ?? 0);
    set('aReplied', lp.replied ?? 0);
    set('aConv', `${lp.conversion_rate_pct ?? 0}%`);
    set('aLeakage', fmtINR(ll.estimated_leakage_value_inr || 0));
  }

  async function refreshReport() {
    const cid = selectedCampaignId();
    if (!cid) {
      state.report = null;
      if ($('statusChart')) $('statusChart').innerHTML = '<div class="muted">No campaign selected.</div>';
      if ($('recommendations')) $('recommendations').innerHTML = '<div class="rec muted">Select a campaign to see recommendations.</div>';
      if ($('jsonBox')) $('jsonBox').textContent = '—';
      if ($('reportBox')) $('reportBox').textContent = 'Load a campaign to see the analysis.';
      if ($('analyticsReportBox')) $('analyticsReportBox').textContent = 'Load a campaign to see the report.';
      if ($('leakUnreached')) $('leakUnreached').textContent = '0';
      updateStepChecks();
      return;
    }
    const report = await api(`/campaigns/${encodeURIComponent(cid)}/leakage-report`);
    state.report = report;
    renderKpis(report);
    if ($('statusChart')) renderChart(report);
    const txt = formatReport(report);
    if ($('reportBox')) $('reportBox').textContent = txt;
    if ($('analyticsReportBox')) $('analyticsReportBox').textContent = txt;
    if ($('jsonBox')) $('jsonBox').textContent = JSON.stringify(report, null, 2);
    const recs = report.recommendations || [];
    if ($('recommendations')) $('recommendations').innerHTML = recs.length
      ? recs.map(r => `<div class="rec">${esc(r)}</div>`).join('')
      : '<div class="rec muted">No recommendations.</div>';
    updateStepChecks();
  }

  async function refreshTracking() {
    const cid = selectedCampaignId();
    const body = $('trackingBody');
    if (!cid) {
      state.tracking = null;
      body.innerHTML = '<tr><td colspan="5" class="muted">Select a campaign to see live lead status.</td></tr>';
      updateStepChecks(); return;
    }
    const d = await api(`/campaigns/${encodeURIComponent(cid)}/tracking`);
    state.tracking = d;
    if (!d.rows.length) {
      body.innerHTML = '<tr><td colspan="5" class="muted">No leads yet. Add leads in Step 3.</td></tr>';
      updateStepChecks(); return;
    }
    body.innerHTML = d.rows.map(r => {
      const color = r.row_color || '';
      const attr = color ? ` data-row-color="${esc(color)}"` : '';
      const cls = ['FAILED','INVALID_PHONE','NOT_ON_WHATSAPP'].includes(r.event_type) ? 'pill-red'
        : ['DRY_RUN','MOCK_SENT'].includes(r.event_type) ? 'pill-yellow'
        : ['SENT','DELIVERED','REPLIED'].includes(r.event_type) ? 'pill-green' : 'pill-none';
      return `<tr>
        <td${attr}>${esc(r.name)}</td>
        <td${attr} class="mono">${esc(r.phone || '')}</td>
        <td${attr}>${esc(r.objective || '')}</td>
        <td${attr}><span class="pill ${cls}">${esc(r.event_type)}</span></td>
        <td${attr} class="mono" style="font-size:11px">${esc(r.error_reason || '—')}</td>
      </tr>`;
    }).join('');
    updateStepChecks();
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
    if (missing.length) { if(msg) { msg.textContent='Missing: ' + missing.join(', '); msg.style.color = '#E7B9B3'; } }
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
      const cls = e.event_type==='SENT'||e.event_type==='DELIVERED'||e.event_type==='REPLIED' ? 'pill-green'
        : e.event_type==='FAILED'||e.event_type==='INVALID_PHONE'||e.event_type==='NOT_ON_WHATSAPP' ? 'pill-red'
        : e.event_type==='DRY_RUN'||e.event_type==='MOCK_SENT' ? 'pill-yellow' : 'pill-none';
      return `<tr><td class="muted">${esc(t)}</td><td><span class="pill ${cls}">${esc(e.event_type)}</span></td><td class="mono">${esc(e.channel||'—')}</td><td class="mono muted">${esc((e.lead_id||'').slice(0,8))}</td></tr>`;
    }).join('');
  }

  async function refreshAll() { await Promise.all([refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadEvents()]); }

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
        <td>${esc(owner)}</td><td>${esc(plan)}</td>
        <td><span class="pill ${c.status==='ACTIVE'?'pill-green':c.status==='PAUSED'?'pill-yellow':c.status==='EXPIRED'?'pill-red':'pill-none'}">${esc(c.status||'DRAFT')}</span></td>
        <td class="muted">${esc(expiry)}</td><td class="mono">${esc(billing)}</td>
      </tr>`;
    }).join('');
  }

  async function adminLogout() {
    try { await fetch('/api/admin/logout', {method:'POST'}); } catch {}
    showHubLocked();
    switchView('roadmap');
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
    document.querySelectorAll('.nav-item[data-view]').forEach(btn => btn.addEventListener('click', () => {
      switchView(btn.dataset.view);
      if (['analytics','overview','roadmap'].includes(btn.dataset.view)) refreshAll().catch(console.error);
    }));
    $('modeBasic').addEventListener('click', () => setMode('basic'));
    $('modeAdvanced').addEventListener('click', () => setMode('advanced'));
    const plansBtn = $('plansBtn'); if (plansBtn) plansBtn.addEventListener('click', () => { switchView('plans'); calcPrice().catch(()=>{}); });
    const adminBtn = $('adminAccessBtn'); if (adminBtn) adminBtn.addEventListener('click', async () => {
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
    $('campaignSelect').addEventListener('change', () => { state.ranSend = false; syncCampaignMeta(); refreshAll().then(()=>loadOwnership(true)).catch(console.error); });
    $('tenantSelect').addEventListener('change', () => loadCampaigns().catch(console.error));

    $('templateSelect').addEventListener('change', () => { const t = state.templates.find(x=>x.id===$('templateSelect').value); if (t) applyTemplate(t); });
    $('templateSearch').addEventListener('input', () => renderTemplateLibrary().catch(console.error));
    $('refreshTemplates').addEventListener('click', () => loadTemplates().catch(e=>showBox('previewResult',e.message,'err')));
    $('previewBtn').addEventListener('click', () => previewTemplate().catch(e=>showBox('previewResult',e.message,'err')));
    $('saveTemplateBtn').addEventListener('click', () => saveTemplate().catch(e=>showBox('previewResult',e.message,'err')));

    $('importBtn').addEventListener('click', () => importLeads().catch(e=>showBox('importResult',e.message,'err')));
    $('importSheetBtn').addEventListener('click', () => importFromSheet().catch(e=>showBox('importResult',e.message,'err')));
    $('singleLeadBtn').addEventListener('click', () => addSingleLead().catch(e=>showBox('importResult',e.message,'err')));
    $('singlePhone').addEventListener('input', () => {
      const el = $('singlePhone');
      const clean = el.value.replace(/[^\d+]/g, '').replace(/(?!^)\+/g, '');
      if (clean !== el.value) el.value = clean;
      updateSinglePhoneValidation();
    });
    $('singleCountryCode').addEventListener('change', () => updateSinglePhoneValidation());

    $('dryRunBtn').addEventListener('click', () => runSend(false).catch(e=>{ showGatewayError(e.message); showBox('sendResult', e.message, 'err'); }));
    $('sendLiveBtn').addEventListener('click', () => runSend(true).catch(e=>{ showGatewayError(e.message); showBox('sendResult', e.message, 'err'); }));
    $('refreshTracking').addEventListener('click', () => refreshTracking().catch(console.error));
    $('refreshReportBtn').addEventListener('click', () => refreshReport().catch(console.error));
    $('refreshAnalysisJson').addEventListener('click', () => refreshReport().catch(console.error));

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
      const sheet_url = $('sheetRef').value.trim();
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
    updateStepChecks();
  }

  init().catch(e => { console.error(e); $('healthText').textContent = 'API not reachable. Start the server.'; $('healthPill').classList.add('bad'); });
})();
