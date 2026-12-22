(() => {
  const $ = (id) => document.getElementById(id);
  const state = { tenants: [], campaigns: [], templates: [], leads: [], report: null };

  function apiKey() { return $('apiKey').value.trim(); }
  function headers(json = true) {
    const h = {};
    if (json) h['Content-Type'] = 'application/json';
    const k = apiKey();
    if (k) h['X-API-Key'] = k;
    return h;
  }
  async function api(path, opts = {}) {
    const res = await fetch(path, opts);
    const text = await res.text();
    let data;
    try { data = JSON.parse(text); } catch { data = text; }
    if (!res.ok) {
      const msg = (data && data.detail) ? data.detail : (typeof data === 'string' ? data : JSON.stringify(data));
      throw new Error(msg || `HTTP ${res.status}`);
    }
    return data;
  }
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  }
  function showBox(id, msg, kind) {
    const el = $(id);
    el.textContent = typeof msg === 'string' ? msg : JSON.stringify(msg, null, 2);
    el.className = 'result-box ' + (kind || 'muted');
  }
  function selectedCampaignId() { return $('campaignSelect').value; }
  function selectedTenantId() { return $('tenantSelect').value; }

  async function checkHealth() {
    const pill = $('healthPill');
    try {
      const d = await api('/health');
      pill.classList.add('ok'); pill.classList.remove('bad');
      $('healthText').textContent = `API healthy · ${d.service}`;
    } catch (e) {
      pill.classList.add('bad'); pill.classList.remove('ok');
      $('healthText').textContent = 'API not reachable';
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
    sel.innerHTML = '<option value="">Select a campaign…</option>' + items.map(c => `<option value="${esc(c.id)}">${esc(c.name)} · ${esc(c.channel)} · ${esc(c.status)}</option>`).join('');
    if (items.find(c => c.id === prev)) sel.value = prev;
    else if (items[0]) sel.value = items[0].id;
    syncCampaignMeta();
    await loadTemplates();
    await refreshReport();
    await loadLeads();
  }

  function syncCampaignMeta() {
    const c = state.campaigns.find(x => x.id === selectedCampaignId());
    $('campaignMeta').textContent = c ? `ID: ${c.id} · Status: ${c.status} · Channel: ${c.channel} · Daily limit: ${c.daily_limit} · Max/contact: ${c.max_per_contact}` : 'No campaign selected.';
    const id = selectedCampaignId();
    $('exportMd').href = id ? `/campaigns/${encodeURIComponent(id)}/leakage-report?format=markdown` : '#';
  }

  async function createCampaign() {
    const tenantId = selectedTenantId();
    const name = $('campaignName').value.trim();
    const channel = $('campaignChannel').value;
    if (!tenantId) return showBox('importResult', 'Create/select a tenant first.', 'err');
    if (!name) return showBox('importResult', 'Campaign name is required.', 'err');
    const c = await api('/campaigns', { method:'POST', headers: headers(), body: JSON.stringify({ tenant_id: tenantId, name, channel, daily_limit:200, max_per_contact:3 }) });
    $('campaignName').value = '';
    await loadCampaigns();
    $('campaignSelect').value = c.id;
    syncCampaignMeta();
    await loadTemplates();
    await refreshReport();
    showBox('importResult', `Campaign created: ${c.name} (${c.id})`, 'ok');
  }

  async function importLeads() {
    const cid = selectedCampaignId();
    if (!cid) return showBox('importResult', 'Select a campaign first.', 'err');
    const file = $('leadFile').files[0];
    if (!file) return showBox('importResult', 'Choose a CSV or XLSX file first.', 'err');
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(`/campaigns/${encodeURIComponent(cid)}/leads/import`, { method:'POST', headers: { 'X-API-Key': apiKey() }, body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || JSON.stringify(data));
    showBox('importResult', `Imported ${data.imported} leads. Duplicates skipped: ${data.duplicates_skipped}. Total rows: ${data.rows_total}.`, 'ok');
    await refreshReport();
    await loadLeads();
  }

  async function loadTemplates() {
    const cid = selectedCampaignId();
    if (!cid) { $('templateSelect').innerHTML = '<option value="">Select a campaign first</option>'; return; }
    const items = await api(`/templates?campaign_id=${encodeURIComponent(cid)}`);
    state.templates = items;
    $('templateSelect').innerHTML = items.map(t => `<option value="${esc(t.id)}">${esc(t.name)} · ${esc(t.channel)}</option>`).join('') || '<option value="">No templates yet</option>';
  }

  async function saveTemplate() {
    const cid = selectedCampaignId();
    if (!cid) return showBox('previewResult', 'Select a campaign first.', 'err');
    let fallback_map = {};
    try { fallback_map = JSON.parse($('tplFallbacks').value || '{}'); } catch { return showBox('previewResult', 'Fallbacks must be valid JSON.', 'err'); }
    const payload = {
      campaign_id: cid,
      name: $('tplName').value.trim() || 'Untitled',
      channel: $('tplChannel').value,
      body_template: $('tplBody').value,
      fallback_map
    };
    const t = await api('/templates', { method:'POST', headers: headers(), body: JSON.stringify(payload) });
    showBox('previewResult', `Template saved: ${t.name} (${t.id})`, 'ok');
    await loadTemplates();
    $('templateSelect').value = t.id;
  }

  async function previewTemplate() {
    let fallback_map = {};
    try { fallback_map = JSON.parse($('tplFallbacks').value || '{}'); } catch { return showBox('previewResult', 'Fallbacks must be valid JSON.', 'err'); }
    // use first 3 leads if available, else sample rows
    let rows = state.leads.slice(0,3).map(l => l.raw_columns_json || {});
    if (rows.length === 0) rows = [{Name:'Tamesh', Offer:'Labha Sutra'}, {Offer:'lead recovery'}, {Name:'Pratham', Offer:'follow-up automation'}];
    const data = await api('/templates/preview', { method:'POST', headers: headers(), body: JSON.stringify({ template_body: $('tplBody').value, fallback_map, rows }) });
    const out = data.previews.map((p, i) => `--- Preview ${i+1} ---\n${p.body}`).join('\n\n');
    showBox('previewResult', out || 'No preview.', 'ok');
  }

  async function sendCampaign() {
    const cid = selectedCampaignId();
    const tid = $('templateSelect').value;
    if (!cid) return showBox('sendResult', 'Select a campaign first.', 'err');
    if (!tid) return showBox('sendResult', 'Save/select a template first.', 'err');
    const dry_run = $('dryRun').checked;
    const confirm = $('confirmSend').checked;
    const data = await api(`/campaigns/${encodeURIComponent(cid)}/send`, {
      method:'POST', headers: headers(),
      body: JSON.stringify({ template_id: tid, dry_run, confirm, limit: 200 })
    });
    showBox('sendResult', data, (data.failed || 0) > 0 ? 'err' : 'ok');
    await refreshReport();
    await loadLeads();
  }

  async function refreshReport() {
    const cid = selectedCampaignId();
    if (!cid) { $('reportBox').textContent = 'Load a campaign to see the report.'; resetKpis(); return; }
    const report = await api(`/campaigns/${encodeURIComponent(cid)}/leakage-report`);
    state.report = report;
    renderKpis(report);
    $('reportBox').textContent = formatReport(report);
    $('exportMd').href = `/campaigns/${encodeURIComponent(cid)}/leakage-report?format=markdown`;
  }

  function resetKpis() {
    $('kpiTotal').textContent = '0';
    $('kpiUncontacted').textContent = '0';
    $('kpiNoReply').textContent = '0';
    $('kpiLeakage').textContent = '₹0';
  }
  function renderKpis(r) {
    const lp = r.lead_performance || {};
    const ll = r.lead_leakage || {};
    $('kpiTotal').textContent = lp.total_leads ?? 0;
    $('kpiUncontacted').textContent = lp.uncontacted ?? 0;
    $('kpiNoReply').textContent = lp.inactive_no_reply ?? 0;
    const v = Number(ll.estimated_leakage_value_inr || 0);
    $('kpiLeakage').textContent = '₹' + v.toLocaleString('en-IN');
  }
  function formatReport(r) {
    const lp = r.lead_performance || {}; const ll = r.lead_leakage || {};
    return [
      `Campaign: ${r.campaign?.name || ''}`,
      `Leads: ${lp.total_leads ?? 0} | Contacted: ${lp.contacted ?? 0} | Uncontacted: ${lp.uncontacted ?? 0}`,
      `Replied: ${lp.replied ?? 0} | Hot: ${lp.hot_green ?? 0} | Warm: ${lp.warm_yellow ?? 0} | Red: ${lp.rejected_red ?? 0}`,
      `Inactive no-reply: ${lp.inactive_no_reply ?? 0} | Human-locked: ${lp.human_lock ?? 0}`,
      `Conversion: ${lp.conversion_rate_pct ?? 0}%`,
      '',
      `Estimated leakage: INR ${Number(ll.estimated_leakage_value_inr||0).toLocaleString('en-IN')}`,
      `Formula: ${ll.formula || ''}`,
      '',
      'Recommendations:',
      ...((r.recommendations||[]).map(x => `- ${x}`))
    ].join('\n');
  }

  async function loadLeads() {
    const cid = selectedCampaignId();
    const body = $('leadsBody');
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
      return `<tr>
        <td>${esc(name)}</td>
        <td>${esc(l.normalized_phone || l.raw_phone || '')}</td>
        <td>${esc(l.email || '')}</td>
        <td><span class="pill ${pillClass}">${esc(statusLabel)}</span></td>
        <td><span class="lock ${l.human_lock ? 'on':''}">${l.human_lock ? 'Locked' : 'Open'}</span></td>
        <td><button class="mini-btn ${l.human_lock ? '' : 'danger'}" data-lock="${esc(l.lead_uid)}" data-next="${l.human_lock ? '0':'1'}">${l.human_lock ? 'Unlock' : 'Lock'}</button></td>
      </tr>`;
    }).join('');

    body.querySelectorAll('[data-lock]').forEach(btn => {
      btn.addEventListener('click', async () => {
        const uid = btn.getAttribute('data-lock');
        const next = btn.getAttribute('data-next') === '1';
        try {
          await api(`/leads/${encodeURIComponent(uid)}/lock`, { method:'PATCH', headers: headers(), body: JSON.stringify({ human_lock: next, status_color: next ? 'RED' : 'NONE' }) });
          await loadLeads();
          await refreshReport();
        } catch (e) { alert(e.message); }
      });
    });
  }

  async function init() {
    await checkHealth();
    await loadTenants();
    await loadCampaigns();
  }

  // events
  $('refreshTenants').addEventListener('click', () => loadTenants().catch(e=>alert(e.message)));
  $('createCampaign').addEventListener('click', () => createCampaign().catch(e=>showBox('importResult', e.message, 'err')));
  $('campaignSelect').addEventListener('change', () => { syncCampaignMeta(); loadTemplates().then(refreshReport).then(loadLeads).catch(e=>alert(e.message)); });
  $('importBtn').addEventListener('click', () => importLeads().catch(e=>showBox('importResult', e.message, 'err')));
  $('loadLeadsBtn').addEventListener('click', () => loadLeads().catch(e=>alert(e.message)));
  $('reloadLeadsTable').addEventListener('click', () => loadLeads().catch(e=>alert(e.message)));
  $('statusFilter').addEventListener('change', () => loadLeads().catch(e=>alert(e.message)));
  $('saveTemplateBtn').addEventListener('click', () => saveTemplate().catch(e=>showBox('previewResult', e.message, 'err')));
  $('previewBtn').addEventListener('click', () => previewTemplate().catch(e=>showBox('previewResult', e.message, 'err')));
  $('sendBtn').addEventListener('click', () => sendCampaign().catch(e=>showBox('sendResult', e.message, 'err')));
  $('refreshReportBtn').addEventListener('click', () => refreshReport().catch(e=>showBox('sendResult', e.message, 'err')));

  init().catch(e => {
    console.error(e);
    $('healthText').textContent = 'API not reachable. Start the server.';
    $('healthPill').classList.add('bad');
  });
})();
