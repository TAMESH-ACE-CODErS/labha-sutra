(() => {
  const $ = (id) => document.getElementById(id);
  const state = {
    tenants: [], campaigns: [], templates: [], leads: [], report: null,
    health: null, preflight: null, tracking: null, ranSend: false,
    previewReady: false, mode: localStorage.getItem('labha_sutra_mode') || 'basic',
    editingTemplateId: null, attachments: [], inlineImages: [],
    outreachItems: [], outreachSelected: new Set(),
  };

  function apiKey() { return localStorage.getItem('labha_api_key') || ''; }
  function headers(json = true) {
    const h = {}; if (json) h['Content-Type'] = 'application/json';
    const k = apiKey(); if (k) h['X-API-Key'] = k; return h;
  }
  async function api(path, opts = {}) {
    const res = await fetch(path, opts);
    const text = await res.text();
    let data; try { data = JSON.parse(text); } catch { data = text; }
    if (!res.ok) { throw new Error(formatApiError(data) || `HTTP ${res.status}`); }
    return data;
  }
  function formatApiError(err) {
    if (err == null) return 'Unknown error';
    if (typeof err === 'string') return err;
    if (err instanceof Error) return formatApiError(err.message || err.detail || String(err));
    const d = err?.detail ?? err?.message ?? err;
    if (typeof d === 'string') return d;
    if (Array.isArray(d)) return d.map(x => x?.msg || x?.message || JSON.stringify(x)).filter(Boolean).join('; ') || 'Request failed';
    if (d && typeof d === 'object') {
      if (typeof d.msg === 'string') return d.msg;
      try { return JSON.stringify(d); } catch { return 'Request failed'; }
    }
    return String(d);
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
  function fmtSendResult(r) {
    if (!r) return 'No result.';
    if (typeof r === 'string') return r;
    const parts = [];
    if (r.summary_text) parts.push(r.summary_text, '');
    const n = (k) => (r[k] ?? 0);
    parts.push(`Attempted: ${n('attempted')} | Sent: ${n('sent')} | Mock sent: ${n('mock_sent')} | Dry run: ${n('dry_run')} | Skipped: ${n('skipped')} | Failed: ${n('failed')}`);
    if (n('invalid_phone_count')) parts.push(`Invalid phones: ${n('invalid_phone_count')}`);
    if (n('not_on_whatsapp_count')) parts.push(`Not on WhatsApp: ${n('not_on_whatsapp_count')}`);
    if (n('blocked_daily_cap')) parts.push(`Blocked by daily cap: ${n('blocked_daily_cap')}`);
    if (n('skipped_opt_out')) parts.push(`Skipped (opt-out): ${n('skipped_opt_out')}`);
    if (n('skipped_stopped')) parts.push(`Skipped (stopped): ${n('skipped_stopped')}`);
    if (r.blocked) parts.push(`Blocked: ${r.blocked}${r.local_time_ist ? ' @ ' + r.local_time_ist + ' IST' : ''}`);
    if (r.error_reason) parts.push(`Error: ${r.error_reason}`);
    if (r.job_id) parts.push(`Job: ${r.job_id}`);
    const lc = r.leak_counters || {};
    if (lc.unreached_failed_send_leaks != null) parts.push(`Unreached / Failed Send Leaks: ${lc.unreached_failed_send_leaks}`);
    if (Array.isArray(r.details) && r.details.length) {
      const lines = r.details.slice(0, 12).map(d => `- ${d.lead_uid || ''}: ${d.status || d.event_type || ''}${d.error_reason ? ' ? ' + d.error_reason : (d.reason ? ' ? ' + d.reason : '')}`);
      if (r.details.length > 12) lines.push(`- ... (${r.details.length - 12} more)`);
      parts.push('', 'Details:', ...lines);
    }
    if (Array.isArray(r.warnings) && r.warnings.length) parts.push('', 'Warnings:', ...r.warnings.map(w => `- ${w}`));
    return parts.join('\n');
  }

  // International country dial codes (default IN +91). Compact list used by all phone inputs.
  const COUNTRY_CODES = [
    ['IN','India','+91'],['US','United States','+1'],['GB','United Kingdom','+44'],['AE','UAE','+971'],['AU','Australia','+61'],['CA','Canada','+1'],
    ['SG','Singapore','+65'],['DE','Germany','+49'],['FR','France','+33'],['NL','Netherlands','+31'],['SA','Saudi Arabia','+966'],['QA','Qatar','+974'],
    ['BH','Bahrain','+973'],['KW','Kuwait','+965'],['OM','Oman','+968'],['PK','Pakistan','+92'],['BD','Bangladesh','+880'],['LK','Sri Lanka','+94'],
    ['NP','Nepal','+977'],['BT','Bhutan','+975'],['MY','Malaysia','+60'],['ID','Indonesia','+62'],['PH','Philippines','+63'],['TH','Thailand','+66'],
    ['VN','Vietnam','+84'],['JP','Japan','+81'],['KR','South Korea','+82'],['CN','China','+86'],['HK','Hong Kong','+852'],['TW','Taiwan','+886'],
    ['NZ','New Zealand','+64'],['ZA','South Africa','+27'],['NG','Nigeria','+234'],['KE','Kenya','+254'],['EG','Egypt','+20'],['IL','Israel','+972'],
    ['TR','Turkey','+90'],['RU','Russia','+7'],['UA','Ukraine','+380'],['PL','Poland','+48'],['ES','Spain','+34'],['IT','Italy','+39'],['PT','Portugal','+351'],
    ['SE','Sweden','+46'],['NO','Norway','+47'],['DK','Denmark','+45'],['FI','Finland','+358'],['IE','Ireland','+353'],['CH','Switzerland','+41'],
    ['AT','Austria','+43'],['BE','Belgium','+32'],['GR','Greece','+30'],['RO','Romania','+40'],['CZ','Czechia','+420'],['HU','Hungary','+36'],
    ['BR','Brazil','+55'],['MX','Mexico','+52'],['AR','Argentina','+54'],['CL','Chile','+56'],['CO','Colombia','+57'],['PE','Peru','+51'],
    ['AF','Afghanistan','+93'],['AL','Albania','+355'],['DZ','Algeria','+213'],['AD','Andorra','+376'],['AO','Angola','+244'],['AG','Antigua and Barbuda','+1268'],
    ['AM','Armenia','+374'],['AZ','Azerbaijan','+994'],['BS','Bahamas','+1242'],['BB','Barbados','+1246'],['BY','Belarus','+375'],['BZ','Belize','+501'],
    ['BJ','Benin','+229'],['BO','Bolivia','+591'],['BA','Bosnia and Herzegovina','+387'],['BW','Botswana','+267'],['BN','Brunei','+673'],['BG','Bulgaria','+359'],
    ['BF','Burkina Faso','+226'],['BI','Burundi','+257'],['KH','Cambodia','+855'],['CM','Cameroon','+237'],['CV','Cape Verde','+238'],['CF','Central African Republic','+236'],
    ['TD','Chad','+235'],['KM','Comoros','+269'],['CG','Congo','+242'],['CD','Congo (DRC)','+243'],['CR','Costa Rica','+506'],['CI','Cote d\'Ivoire','+225'],
    ['HR','Croatia','+385'],['CU','Cuba','+53'],['CY','Cyprus','+357'],['DJ','Djibouti','+253'],['DM','Dominica','+1767'],['DO','Dominican Republic','+1809'],
    ['EC','Ecuador','+593'],['SV','El Salvador','+503'],['GQ','Equatorial Guinea','+240'],['ER','Eritrea','+291'],['EE','Estonia','+372'],['SZ','Eswatini','+268'],
    ['ET','Ethiopia','+251'],['FJ','Fiji','+679'],['GA','Gabon','+241'],['GM','Gambia','+220'],['GE','Georgia','+995'],['GH','Ghana','+233'],
    ['GD','Grenada','+1473'],['GT','Guatemala','+502'],['GN','Guinea','+224'],['GW','Guinea-Bissau','+245'],['GY','Guyana','+592'],['HT','Haiti','+509'],
    ['HN','Honduras','+504'],['IS','Iceland','+354'],['IR','Iran','+98'],['IQ','Iraq','+964'],['JM','Jamaica','+1876'],['JO','Jordan','+962'],
    ['KZ','Kazakhstan','+7'],['KI','Kiribati','+686'],['XK','Kosovo','+383'],['KG','Kyrgyzstan','+996'],['LA','Laos','+856'],['LV','Latvia','+371'],
    ['LB','Lebanon','+961'],['LS','Lesotho','+266'],['LR','Liberia','+231'],['LY','Libya','+218'],['LI','Liechtenstein','+423'],['LT','Lithuania','+370'],
    ['LU','Luxembourg','+352'],['MO','Macau','+853'],['MG','Madagascar','+261'],['MW','Malawi','+265'],['MV','Maldives','+960'],['ML','Mali','+223'],
    ['MT','Malta','+356'],['MH','Marshall Islands','+692'],['MR','Mauritania','+222'],['MU','Mauritius','+230'],['FM','Micronesia','+691'],['MD','Moldova','+373'],
    ['MC','Monaco','+377'],['MN','Mongolia','+976'],['ME','Montenegro','+382'],['MA','Morocco','+212'],['MZ','Mozambique','+258'],['MM','Myanmar','+95'],
    ['NA','Namibia','+264'],['NR','Nauru','+674'],['NI','Nicaragua','+505'],['NE','Niger','+227'],['MK','North Macedonia','+389'],['PA','Panama','+507'],
    ['PG','Papua New Guinea','+675'],['PY','Paraguay','+595'],['PS','Palestine','+970'],['RW','Rwanda','+250'],['KN','Saint Kitts and Nevis','+1869'],['LC','Saint Lucia','+1758'],
    ['VC','Saint Vincent and the Grenadines','+1784'],['WS','Samoa','+685'],['SM','San Marino','+378'],['ST','Sao Tome and Principe','+239'],['SN','Senegal','+221'],['RS','Serbia','+381'],
    ['SC','Seychelles','+248'],['SL','Sierra Leone','+232'],['SK','Slovakia','+421'],['SI','Slovenia','+386'],['SB','Solomon Islands','+677'],['SO','Somalia','+252'],
    ['SS','South Sudan','+211'],['SD','Sudan','+249'],['SR','Suriname','+597'],['SY','Syria','+963'],['TJ','Tajikistan','+992'],['TZ','Tanzania','+255'],
    ['TL','Timor-Leste','+670'],['TG','Togo','+228'],['TO','Tonga','+676'],['TT','Trinidad and Tobago','+1868'],['TN','Tunisia','+216'],['TM','Turkmenistan','+993'],
    ['TV','Tuvalu','+688'],['UG','Uganda','+256'],['UY','Uruguay','+598'],['UZ','Uzbekistan','+998'],['VU','Vanuatu','+678'],['VA','Vatican City','+379'],
    ['VE','Venezuela','+58'],['YE','Yemen','+967'],['ZM','Zambia','+260'],['ZW','Zimbabwe','+263']
  ];
  function flagEmoji(iso2) {
    const code = String(iso2 || '').toUpperCase();
    if (code.length !== 2) return '??';
    return String.fromCodePoint(127397 + code.charCodeAt(0), 127397 + code.charCodeAt(1));
  }
  function _countryOptionLabel(iso, name, dial) {
    return `${flagEmoji(iso)} ${iso} ${dial} ${name}`;
  }
  function _countryRank(entry, q) {
    const [iso, name, dial] = entry;
    const nameL = name.toLowerCase();
    const isoL = iso.toLowerCase();
    const dialDigits = String(dial || '').replace(/\D/g, '');
    if (!q) return 99;
    if (/^[0-9+]+$/.test(q)) { // digits: match dial code
      const qd = q.replace(/\D/g, '');
      if (!qd) return 99;
      if (dialDigits === qd) return 0;
      if (dialDigits.startsWith(qd)) return 1;
      if (dialDigits.includes(qd)) return 2;
      return 99;
    }
    // letters: match country name/iso
    const ql = q.toLowerCase();
    if (nameL.startsWith(ql) || isoL.startsWith(ql)) return 0;
    const words = nameL.split(/[\s()'-]+/).filter(Boolean);
    if (words.some(w => w.startsWith(ql))) return 1;
    if (nameL.includes(ql) || isoL.includes(ql)) return 2;
    return 99;
  }
  function _reorderCountrySelect(sel, query) {
    const cur = sel.value || '+91';
    const ranked = COUNTRY_CODES.map((entry, idx) => ({ entry, idx, rank: _countryRank(entry, query) }));
    ranked.sort((a, b) => (a.rank - b.rank) || (a.idx - b.idx));
    sel.innerHTML = ranked.map(({ entry: [iso, name, dial] }) =>
      `<option value="${esc(dial)}" data-iso="${esc(iso)}" data-name="${esc(name)}"${dial === cur ? ' selected' : ''}>${esc(_countryOptionLabel(iso, name, dial))}</option>`
    ).join('');
    if (cur && ![...sel.options].some(o => o.value === cur)) {
      const opt = document.createElement('option'); opt.value = cur; opt.textContent = `?? ${cur}`; opt.selected = true; sel.prepend(opt);
    } else {
      sel.value = cur;
    }
    // when typing, jump selection to the best match (top ranked != 99)
    if (query) {
      const best = ranked.find(r => r.rank < 99);
      if (best) sel.value = best.entry[2];
    } else {
      sel.value = cur;
    }
  }
  function installCountryTypeahead(sel) {
    if (!sel || sel.dataset.ccTypeahead === '1') return;
    sel.dataset.ccTypeahead = '1';
    let buffer = '';
    let timer = null;
    const clear = () => { buffer = ''; if (timer) { clearTimeout(timer); timer = null; } };
    const bump = () => { if (timer) clearTimeout(timer); timer = setTimeout(clear, 1500); };
    sel.addEventListener('blur', clear);
    sel.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { clear(); _reorderCountrySelect(sel, ''); return; }
      if (e.key === 'Backspace') {
        if (buffer) { buffer = buffer.slice(0, -1); bump(); _reorderCountrySelect(sel, buffer); e.preventDefault(); }
        return;
      }
      if (e.key.length === 1 && /[a-zA-Z0-9+]/.test(e.key)) {
        buffer += e.key;
        bump();
        _reorderCountrySelect(sel, buffer);
        e.preventDefault(); // prevent native typeahead conflict
        return;
      }
      // allow ArrowUp/Down/Enter/Tab/default select behavior
    });
  }
  function populateCountrySelects(defaultCode) {
    const def = defaultCode || '+91';
    document.querySelectorAll('select.country-select').forEach(sel => {
      const cur = sel.value || def;
      sel.innerHTML = COUNTRY_CODES.map(([iso,name,dial]) =>
        `<option value="${esc(dial)}" data-iso="${esc(iso)}" data-name="${esc(name)}"${dial===cur || (cur==='+91'&&iso==='IN'&&dial==='+91')?' selected':''}>${esc(_countryOptionLabel(iso, name, dial))}</option>`
      ).join('');
      if (cur && ![...sel.options].some(o => o.value === cur)) {
        const opt = document.createElement('option'); opt.value = cur; opt.textContent = `?? ${cur}`; opt.selected = true; sel.prepend(opt);
      } else {
        sel.value = cur;
      }
      installCountryTypeahead(sel);
    });
  }
  function countryCodeFor(selId) { const el = $(selId); return (el && el.value) ? el.value : '+91'; }

  const TYPE_META = {
    OUTREACH: {label:'Cold Outreach', cls:'type-outreach'},
    SUPPORT: {label:'Support', cls:'type-support'},
    FEEDBACK: {label:'Feedback', cls:'type-feedback'},
    FOLLOW_UP: {label:'Follow-up', cls:'type-followup'},
    CUSTOM: {label:'Custom', cls:'type-custom'},
  };
  function typeBadge(type) {
    const m = TYPE_META[String(type||'OUTREACH').toUpperCase()] || {label:type||'Custom', cls:'type-custom'};
    return `<span class="pill type-pill ${esc(m.cls)}">${esc(m.label)}</span>`;
  }
  function statusBadge(status) {
    const s = String(status||'DRAFT').toUpperCase();
    const cls = {ACTIVE:'st-active',PAUSED:'st-paused',DRAFT:'st-draft',COMPLETED:'st-completed',EXPIRED:'st-paused',ARCHIVED:'st-draft'}[s] || 'st-draft';
    return `<span class="pill status-pill ${cls}">${esc(s)}</span>`;
  }

  const TIER_RANK = { basic: 0, advanced: 1, expert: 2 };
  function applyTierVisibility() {
    const rank = TIER_RANK[state.mode] ?? 0;
    document.querySelectorAll('[data-min-tier]').forEach(el => {
      const need = TIER_RANK[el.dataset.minTier] ?? 0;
      el.style.display = rank >= need ? '' : 'none';
    });
    // Nav: keep Manual Test Send + Follow-Up primary view visible in all modes.
    const navMin = { outreach: 1, demos: 1, analytics: 1, admin: 2, testing: 0, trackers: 0, roadmap: 0, overview: 0, workspace: 0, quickSend: 0 };
    document.querySelectorAll('.nav-item[data-view]').forEach(btn => {
      const need = navMin[btn.dataset.view] ?? 0;
      btn.style.display = rank >= need ? '' : 'none';
    });
    if (rank < (navMin[state.currentView] ?? 0)) switchView('workspace');
  }
  function setMode(mode) {
    state.mode = ['basic','advanced','expert'].includes(mode) ? mode : 'basic';
    localStorage.setItem('labha_sutra_mode', state.mode);
    document.body.classList.toggle('mode-basic', state.mode === 'basic');
    document.body.dataset.mode = state.mode;
    [['modeBasic','basic'],['modeAdvanced','advanced'],['modeExpert','expert']].forEach(([id,m]) => $(id)?.classList.toggle('active', state.mode === m));
    $('modeLabel').textContent = state.mode[0].toUpperCase() + state.mode.slice(1);
    const hints = { basic: 'Basic: essentials to launch a pitch fast.', advanced: 'Advanced: filters, queue, demos, analytics and export.', expert: 'Expert: raw HTML, pacing, rotation, SMTP/provider and diagnostics.' };
    const hint = $('modeHint'); if (hint) hint.textContent = hints[state.mode];
    applyTierVisibility();
    populateCountrySelects('+91');
  }

  function switchView(name) {
    document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.view === name));
    document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
    const titles = {
      roadmap: '4-Step Roadmap', overview: 'Overview', workspace: 'Sheets & Templates',
      outreach: 'Multi-Channel Outreach Queue',
      quickSend: 'Quick Single Send',
      demos: 'Demos & Competitors',
      analytics: 'Analytics', plans: 'Plans', admin: 'Admin Hub',
      testing: 'Module 1 · Manual Test Send',
      trackers: 'Module 3 · Forms & Progress Tracker',
    };
    $('pageTitle').textContent = titles[name] || 'Labha Sutra';
    if (name === 'outreach') loadOutreach().catch(console.error);
    if (name === 'quickSend') loadQuickSend().catch(console.error);
    if (name === 'demos') loadDemosRegistry().catch(console.error);
    if (name === 'admin') loadHub().catch(console.error);
    if (name === 'testing') loadTestAllowlist().catch(e => showBox('testResult', e.message, 'err'));
    if (name === 'trackers') loadTrackers().catch(e => showBox('trackersResult', e.message, 'err'));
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
    const waLive = waMode === 'LIVE';
    const waState = wa.state || (waLive ? 'LINKED' : ((wa.reachable === false) ? 'OFFLINE' : 'REACHABLE'));
    const waOffline = !waLive && waState === 'OFFLINE';
    const emReady = emMode === 'SMTP READY' || emMode === 'RESEND READY';
    const waLine = $('waStatusLine');
    if (waLine) waLine.textContent = waLive ? `WhatsApp: LIVE (${wa.provider_label || 'WAHA / Evolution / Cloud API'})` : (waOffline ? 'WhatsApp: WAHA OFFLINE' : 'WhatsApp: MOCK / DRY_RUN');
    const waDet = $('gatewayDetail'); if (waDet) waDet.textContent = wa.detail || '';
    const waWarn = $('waWarning'); if (waWarn) waWarn.textContent = waLive ? (wa.detail || 'Live WhatsApp gateway connected.') : (wa.warning || (waOffline ? 'WAHA is not running. Start Docker Desktop and run run.bat to auto-start WAHA on port 3000.' : 'No real WhatsApp gateway connected ? messages will NOT arrive on phones.'));
    const waCard = $('waGatewayCard');
    if (waCard) { waCard.classList.toggle('is-ok', waLive); waCard.classList.toggle('is-warn', !waLive && !waOffline); waCard.classList.toggle('is-bad', waOffline); }
    const waBadge = $('waStatusBadge'); if (waBadge) { waBadge.textContent = waLive ? 'CONNECTED' : (waOffline ? 'WAHA OFFLINE' : 'ACTION NEEDED'); waBadge.className = 'gw-badge ' + (waLive ? 'ok' : (waOffline ? 'bad' : 'warn')); }
    const waDot = $('waStatusDot'); if (waDot) waDot.className = 'status-dot ' + (waLive ? 'ok' : (waOffline ? 'bad' : 'warn'));
    const waQrBtn = $('waOpenQrModalBtn'); if (waQrBtn) { waQrBtn.hidden = false; waQrBtn.textContent = waLive ? 'WhatsApp connected' : (waOffline ? 'Start WAHA' : 'Scan QR'); }
    // legacy id safety
    const legacyQr = $('waQrBtn'); if (legacyQr) { legacyQr.hidden = !((wa.provider || '').toLowerCase() === 'waha' && !waLive); }

    const emLine = $('emailStatusLine'); if (emLine) emLine.textContent = `Email: ${emMode}`;
    const emDet = $('emailDetail'); if (emDet) emDet.textContent = em.detail || '';
    const emWarn = $('emailWarning'); if (emWarn) emWarn.textContent = emReady ? (em.detail || 'Email gateway is ready.') : (em.warning || 'Email is not connected. Messages will not be delivered.');
    const emCard = $('emailGatewayCard');
    if (emCard) { emCard.classList.toggle('is-ok', emReady); emCard.classList.toggle('is-bad', !emReady); }
    const emBadge = $('emailStatusBadge'); if (emBadge) { emBadge.textContent = emReady ? 'READY' : 'NOT CONNECTED'; emBadge.className = 'gw-badge ' + (emReady ? 'ready' : 'bad'); }
    const emDot = $('emailStatusDot'); if (emDot) emDot.className = 'status-dot ' + (emReady ? 'ready' : 'bad');
    const emailCfgBtn = $('emailConfigBtn');
    if (emailCfgBtn) { emailCfgBtn.hidden = false; emailCfgBtn.textContent = emReady ? 'Manage Email' : 'Connect Gmail'; }
    const qbfWa = $('qbfWa'); if (qbfWa) { qbfWa.textContent = waLive ? 'CONNECTED' : (waOffline ? 'OFFLINE' : 'ACTION NEEDED'); qbfWa.className = 'qbf-pill ' + (waLive ? 'ok' : (waOffline ? 'bad' : 'warn')); }
    const qbfEm = $('qbfEmail'); if (qbfEm) { qbfEm.textContent = emReady ? 'READY' : 'NOT CONNECTED'; qbfEm.className = 'qbf-pill ' + (emReady ? 'ok' : 'bad'); }

    const pol = d.sending_policy || {};
    const emPol = pol.email || {};
    if ($('polEmailMeterText')) {
      const sent = emPol.sent_today ?? '?';
      const cap = emPol.effective_cap ?? emPol.daily_cap ?? '?';
      $('polEmailMeterText').textContent = `Email sent today: ${sent} / ${cap}`;
      const bar = $('polEmailMeterBar');
      if (bar && typeof sent === 'number' && cap) bar.style.width = Math.min(100, Math.round(sent / cap * 100)) + '%';
      $('polSenderText').textContent = `Dedicated sender: ${emPol.sender || '?'}`;
      const prov = emPol.provider || d.email_provider || 'gmail_smtp';
      const provLabel = emPol.provider_label || (prov === 'resend' ? 'Resend' : 'Gmail SMTP');
      if ($('polProviderText')) $('polProviderText').textContent = `Active provider: ${provLabel}`;
      document.querySelectorAll('input[name="emailProvider"]').forEach(r => { r.checked = (r.value === prov); });
      const w = emPol.warmup || {};
      $('polWarmupText').textContent = w.enabled ? `Warm-up: ${w.stage} (day ${w.day_index}) ? effective cap ${cap}/day` : `Warm-up off ? cap ${cap}/day`;
      const pacing = pol.pacing || {};
      const intervals = pol.intervals || {};
      state.intervals = intervals;
      const emI = intervals.email || {min_delay_sec: pacing.min_delay_sec ?? 30, max_delay_sec: pacing.max_delay_sec ?? 90};
      const waI = intervals.whatsapp || {min_delay_sec: 45, max_delay_sec: 120};
      $('polPacingText').textContent = `Pacing: randomized X?Y (no fixed interval, no bursts)`;
      _setIntervalInputs('email', emI.min_delay_sec, emI.max_delay_sec);
      _setIntervalInputs('whatsapp', waI.min_delay_sec, waI.max_delay_sec);
      _renderIntervalSummary();
      refreshIntervalEstimate();
      const waPol = pol.whatsapp || {};
      $('polWaText').textContent = `WhatsApp sent today: ${waPol.sent_today ?? '?'}${waPol.daily_limit ? ` / ${waPol.daily_limit}` : ''} ? Email today: ${pol.email?.sent_today ?? '?'}`;
      $('polOptOutText').textContent = `Opt-outs on suppression list: ${pol.suppressions_count ?? '?'} (auto-skipped as SKIPPED_OPT_OUT)`;
      $('polWarnings').innerHTML = (pol.warnings || []).map(x => `<div class="lint-warn">${esc(x)}</div>`).join('');
    }
    const hint = $('sendGateHint');
    if (hint) hint.textContent = waLive ? 'Live gateway connected. Dry Run still simulates; Send Live sends for real.' : 'No real WhatsApp gateway connected ? messages will NOT arrive on phones. Send Live will require explicit confirmation and report the failure.';
    updateStepChecks();
  }

  let _wahaPollTimer = null;
  let _wahaPollErrors = 0;
  let _wahaModalOpen = false;
  const _wahaAbortControllers = new Set();
  let _wahaBusy = 0;

  function _abortAllWahaRequests() {
    for (const c of _wahaAbortControllers) { try { c.abort(); } catch {} }
    _wahaAbortControllers.clear();
  }
  function _newWahaAbortController() {
    const c = new AbortController();
    _wahaAbortControllers.add(c);
    return c;
  }
  function _releaseWahaAbortController(c) { _wahaAbortControllers.delete(c); }
  function _wahaBeginAction() { _wahaBusy += 1; _stopWahaPoll(); }
  function _wahaEndAction() { _wahaBusy = Math.max(0, _wahaBusy - 1); }
  function _setWahaActionButtons(disabled, resetLabel, disconnectLabel) {
    [['wahaQrResetBtn', resetLabel, 'Reset & New QR'], ['waResetBtn', resetLabel, 'Reset & New QR'],
     ['wahaQrDisconnectBtn', disconnectLabel, 'Disconnect'], ['waDisconnectBtn', disconnectLabel, 'Disconnect'],
     ['wahaQrRefreshBtn', null, 'Refresh QR'], ['wahaSessionStartBtn', null, null]].forEach(([id, label, dflt]) => {
      const b = $(id); if (!b) return;
      b.disabled = !!disabled;
      if (label !== null && label !== undefined) b.textContent = label;
      else if (!disabled && dflt && (id === 'wahaQrRefreshBtn')) b.textContent = dflt;
    });
  }

  function _setWahaStatus(msg, tone) {
    const el = $('wahaQrStatus');
    if (!el) return;
    el.textContent = msg;
    el.className = `status-note ${tone || 'muted'}`;
  }

  function _showWahaQr(qr) {
    const img = $('wahaQrImage');
    const ph = $('wahaQrPlaceholder');
    if (!img || !ph) return;
    if (qr && String(qr).startsWith('data:image')) {
      img.src = qr;
      img.hidden = false;
      ph.hidden = true;
      ph.textContent = 'QR code will appear here.';
    } else {
      img.removeAttribute('src');
      img.hidden = true;
      ph.hidden = false;
    }
  }

  function _stopWahaPoll() {
    if (_wahaPollTimer) { clearInterval(_wahaPollTimer); _wahaPollTimer = null; }
  }

  function closeWahaQrModal() {
    _wahaModalOpen = false;
    _stopWahaPoll();
    _abortAllWahaRequests();
    const m = $('wahaQrModal');
    if (m) m.hidden = true;
  }

  async function refreshWahaQr(startSession, forceRestart = false, _internal = false) {
    const startBtn = $('wahaSessionStartBtn');
    const setStartLabel = (label) => { if (startBtn) startBtn.textContent = label; };
    if (!_internal) _abortAllWahaRequests();
    const ctrl = _newWahaAbortController();
    const sig = { signal: ctrl.signal };
    try {
      _setWahaStatus(forceRestart ? 'Restarting WhatsApp session…' : (startSession ? 'Starting WhatsApp engine…' : 'Refreshing QR…'), 'muted');
      if (startSession) {
        const url = '/api/gateways/waha/session/start' + (forceRestart ? '?force_restart=true' : '');
        const started = await api(url, { method: 'POST', headers: headers(false), body: JSON.stringify({ force_restart: !!forceRestart }), ...sig });
        const st = started?.status || {};
        if (String(st.status).toUpperCase() === 'WORKING') {
          _showWahaQr(null);
          $('wahaQrPlaceholder').textContent = 'WhatsApp is already connected.';
          $('wahaQrPlaceholder').hidden = false;
          _setWahaStatus('WhatsApp is connected. No QR scan needed.', 'ok');
          setStartLabel('Start session');
          await checkHealth();
          return;
        }
        // Give WAHA time to move STARTING -> SCAN_QR_CODE before fetching QR.
        await new Promise(r => setTimeout(r, 2000));
        if (ctrl.signal.aborted) return;
      }
      const data = await api('/api/gateways/waha/qr', { headers: headers(false), ...sig });
      const st = data?.status || {};
      const state = String(st.status || data?.state || '').toUpperCase();
      if (state === 'WORKING') {
        _showWahaQr(null);
        $('wahaQrPlaceholder').textContent = 'WhatsApp is already connected.';
        $('wahaQrPlaceholder').hidden = false;
        _setWahaStatus('WhatsApp is connected. No QR scan needed.', 'ok');
        setStartLabel('Start session');
        _stopWahaPoll();
        await checkHealth();
        return;
      }
      if (data?.qr) {
        _showWahaQr(data.qr);
        _setWahaStatus(data.detail || 'Scan this QR with WhatsApp → Linked Devices.', 'muted');
        setStartLabel('Start session');
      } else if (state === 'FAILED' || data?.needs_restart) {
        _showWahaQr(null);
        $('wahaQrPlaceholder').textContent = 'Session failed. Restart it to generate a new QR.';
        $('wahaQrPlaceholder').hidden = false;
        _setWahaStatus(data?.detail || "WAHA session failed. Click Restart session to reset it.", 'err');
        setStartLabel('Restart session');
        if (startSession && !forceRestart) {
          // auto-recover once when modal/start flow hits FAILED
          setStartLabel('Restarting…');
          await new Promise(r => setTimeout(r, 500));
          if (ctrl.signal.aborted) return;
          return await refreshWahaQr(true, true, true);
        }
      } else if (state === 'STARTING') {
        _showWahaQr(null);
        $('wahaQrPlaceholder').textContent = 'Starting WhatsApp engine… QR will appear shortly.';
        $('wahaQrPlaceholder').hidden = false;
        _setWahaStatus('Starting WhatsApp engine... retrying QR', 'warn');
        setStartLabel('Start session');
      } else {
        _showWahaQr(null);
        $('wahaQrPlaceholder').textContent = (st.exists === false)
          ? 'Session not started yet. Click Start session.'
          : 'QR not available yet. Click Refresh QR.';
        $('wahaQrPlaceholder').hidden = false;
        const msg = data?.detail || st?.detail || 'QR not available right now.';
        _setWahaStatus(msg, 'warn');
        setStartLabel('Start session');
      }
      _wahaPollErrors = 0;
    } catch (e) {
      if (e?.name === 'AbortError' || ctrl.signal.aborted) return;
      _showWahaQr(null);
      $('wahaQrPlaceholder').textContent = 'Could not load QR.';
      $('wahaQrPlaceholder').hidden = false;
      _setWahaStatus(`Could not reach WAHA: ${formatApiError(e)}`, 'err');
    } finally {
      _releaseWahaAbortController(ctrl);
    }
  }

  async function pollWahaStatus() {
    if (!_wahaModalOpen || _wahaBusy > 0) return;
    try {
      const data = await api('/api/gateways/waha/status', { headers: headers(false) });
      const st = data?.status || {};
      const state = String(st.status || '').toUpperCase();
      _wahaPollErrors = 0;
      if (state === 'WORKING') {
        _showWahaQr(null);
        $('wahaQrPlaceholder').textContent = 'WhatsApp is connected.';
        $('wahaQrPlaceholder').hidden = false;
        _setWahaStatus('Connected. WhatsApp session is WORKING.', 'ok');
        const startBtn = $('wahaSessionStartBtn'); if (startBtn) startBtn.textContent = 'Start session';
        _stopWahaPoll();
        await checkHealth();
        return;
      }
      if (_wahaModalOpen) {
        const startBtn = $('wahaSessionStartBtn');
        if (state === 'FAILED') {
          _setWahaStatus("WAHA session failed. Click Restart session to reset it.", 'err');
          if (startBtn) startBtn.textContent = 'Restart session';
        } else {
          const detail = st.detail || `Session status: ${st.status || 'unknown'}`;
          const cur = $('wahaQrStatus');
          if (cur && !cur.textContent.includes('Connected')) _setWahaStatus(`${detail} Waiting for scan…`, st.reachable === false ? 'warn' : 'muted');
          if (startBtn && startBtn.textContent === 'Restart session') startBtn.textContent = 'Start session';
        }
      }
    } catch (e) {
      if (e?.name === 'AbortError' || _wahaBusy > 0) return;
      _wahaPollErrors += 1;
      if (_wahaPollErrors >= 20) {
        _stopWahaPoll();
        _setWahaStatus('WAHA is unreachable after repeated checks. Fix WAHA, then click Refresh QR.', 'err');
      }
    }
  }

  async function openWahaQrModal(opts = {}) {
    const m = $('wahaQrModal');
    if (!m) return;
    m.hidden = false;
    _wahaModalOpen = true;
    _wahaPollErrors = 0;
    _stopWahaPoll();
    const startBtn = $('wahaSessionStartBtn'); if (startBtn) startBtn.textContent = 'Start session';
    const autoStart = opts.autoStart !== false;
    if (autoStart) {
      const gw = (state.health && state.health.gateways && state.health.gateways.whatsapp) || {};
      if (gw.state === 'OFFLINE' || gw.reachable === false) {
        _showWahaQr(null);
        const ph = $('wahaQrPlaceholder'); if (ph) { ph.textContent = 'WAHA is not running.'; ph.hidden = false; }
        _setWahaStatus('WAHA is offline. Start Docker Desktop, then run run.bat (auto-starts WAHA on port 3000).', 'err');
      } else {
        try {
          const st = await api('/api/gateways/waha/status', { headers: headers(false) });
          const s = String((st && st.status && st.status.status) || '').toUpperCase();
          if (s === 'SCAN_QR_CODE' || s === 'WORKING') await refreshWahaQr(false, false, true);
          else await refreshWahaQr(true);
        } catch (e) {
          if (e?.name !== 'AbortError') await refreshWahaQr(true);
        }
      }
    } else {
      _setWahaStatus('Ready.', 'muted');
    }
    const gw2 = (state.health && state.health.gateways && state.health.gateways.whatsapp) || {};
    const offline = gw2.state === 'OFFLINE' || gw2.reachable === false;
    if (_wahaModalOpen && !_wahaPollTimer && !offline) _wahaPollTimer = setInterval(() => { pollWahaStatus().catch(() => {}); }, 3000);
  }

  async function disconnectWahaQr() {
    if (!window.confirm('Unlink this WhatsApp session? You will need to scan a new QR to reconnect.')) return;
    _wahaBeginAction();
    _abortAllWahaRequests();
    _setWahaActionButtons(true, null, 'Disconnecting...');
    _setWahaStatus('Unlinking WhatsApp session...', 'warn');
    try {
      const data = await api('/api/gateways/waha/session/disconnect', { method: 'POST', headers: headers(false), body: JSON.stringify({ revoke: true }) });
      _showWahaQr(null);
      const ph = $('wahaQrPlaceholder'); if (ph) { ph.textContent = 'WhatsApp unlinked. Click Reset & New QR or Start session to reconnect.'; ph.hidden = false; }
      _setWahaStatus(data?.detail || 'WhatsApp session unlinked.', data?.ok ? 'warn' : 'err');
      const startBtn = $('wahaSessionStartBtn'); if (startBtn) startBtn.textContent = 'Start session';
      await checkHealth();
    } catch (e) {
      if (e?.name === 'AbortError') return;
      _setWahaStatus(`Disconnect failed: ${formatApiError(e)}`, 'err');
    } finally {
      _setWahaActionButtons(false, null, null);
      _wahaEndAction();
      if (_wahaModalOpen && !_wahaPollTimer) _wahaPollTimer = setInterval(() => { pollWahaStatus().catch(() => {}); }, 3000);
    }
  }

  async function resetWahaQr() {
    _wahaBeginAction();
    _abortAllWahaRequests();
    _setWahaActionButtons(true, 'Resetting...', 'Disconnect');
    _setWahaStatus('Revoking stale session...', 'warn');
    try {
      const data = await api('/api/gateways/waha/session/reset', { method: 'POST', headers: headers(false), body: JSON.stringify({}) });
      if (!data?.ok) {
        _setWahaStatus(data?.detail || 'Reset failed. Try again.', 'err');
        await checkHealth();
        return;
      }
      _setWahaStatus('Generating fresh QR...', 'muted');
      await checkHealth();
      await refreshWahaQr(false, false, true);
    } catch (e) {
      if (e?.name === 'AbortError') return;
      _setWahaStatus(`Reset failed: ${formatApiError(e)}`, 'err');
    } finally {
      _setWahaActionButtons(false, null, null);
      _wahaEndAction();
      if (_wahaModalOpen && !_wahaPollTimer) _wahaPollTimer = setInterval(() => { pollWahaStatus().catch(() => {}); }, 3000);
    }
  }

  function _setGmailConfigMsg(msg, kind) {
    const el = $('gmailConfigMsg'); if (!el) return;
    el.textContent = msg || '';
    el.className = `gateway-inline-msg ${kind || ''}`.trim();
  }
  function _syncEmailMethodUi(method) {
    const m = method || 'gmail_app_password';
    [['emailMethodGmail','gmail_app_password'],['emailMethodResend','resend'],['emailMethodCustom','custom_smtp'],['emailMethodMock','mock']].forEach(([id, key]) => {
      const el = $(id); if (el) el.hidden = (m !== key);
    });
    const testBtn = $('gmailConfigTestBtn');
    if (testBtn) testBtn.textContent = m === 'mock' ? 'Check Mock Mode' : (m === 'resend' ? 'Verify Resend Key' : 'Test Connection');
  }
  function _emailPayload() {
    const method = $('emailMethodSelect')?.value || 'gmail_app_password';
    return {
      method,
      gmail_user: ($('gmailConfigUser')?.value || '').trim(),
      gmail_app_password: ($('gmailConfigPassword')?.value || '').trim(),
      smtp_host: ($('smtpHost')?.value || '').trim(),
      smtp_port: Number($('smtpPort')?.value || 587),
      smtp_user: ($('smtpUser')?.value || '').trim(),
      smtp_password: ($('smtpPassword')?.value || '').trim(),
      resend_api_key: ($('resendApiKey')?.value || '').trim(),
      resend_from_email: ($('resendFromEmail')?.value || '').trim(),
    };
  }
  async function openGmailConfigModal() {
    const m = $('gmailConfigModal'); if (!m) return;
    m.hidden = false;
    _setGmailConfigMsg('Loading saved settings…', '');
    try {
      const data = await api('/api/gateways/email/config', { headers: headers(false) });
      const method = data.method || ((data.provider === 'resend') ? 'resend' : (data.provider === 'mock' ? 'mock' : 'gmail_app_password'));
      if ($('emailMethodSelect')) $('emailMethodSelect').value = method;
      if ($('gmailConfigUser')) $('gmailConfigUser').value = data.gmail_user || '';
      if ($('smtpHost')) $('smtpHost').value = data.smtp_host || 'smtp.gmail.com';
      if ($('smtpPort')) $('smtpPort').value = String(data.smtp_port || 587);
      if ($('smtpUser')) $('smtpUser').value = data.smtp_user || data.gmail_user || '';
      if ($('resendFromEmail')) $('resendFromEmail').value = data.resend_from_email || '';
      ['gmailConfigPassword','smtpPassword','resendApiKey'].forEach(id => { const el=$(id); if (el) el.value=''; });
      _syncEmailMethodUi(method);
      _setGmailConfigMsg(data.detail || (data.configured ? 'Configured.' : 'Not configured yet.'), data.configured ? 'ok' : '');
    } catch (e) {
      _syncEmailMethodUi($('emailMethodSelect')?.value || 'gmail_app_password');
      _setGmailConfigMsg(e.message, 'err');
    }
  }
  function closeGmailConfigModal() {
    const m = $('gmailConfigModal'); if (m) m.hidden = true;
    ['gmailConfigPassword','smtpPassword','resendApiKey'].forEach(id => { const el=$(id); if (el) el.value=''; });
  }
  async function testGmailConfig() {
    const payload = _emailPayload();
    if (payload.method === 'gmail_app_password') {
      if (!payload.gmail_user) { _setGmailConfigMsg('Enter Gmail address first.', 'err'); return; }
      if (!payload.gmail_app_password) { _setGmailConfigMsg('Enter the 16-character App Password to test (or save first).', 'err'); return; }
    } else if (payload.method === 'custom_smtp') {
      if (!payload.smtp_host || !payload.smtp_user) { _setGmailConfigMsg('SMTP host and username are required.', 'err'); return; }
      if (!payload.smtp_password) { _setGmailConfigMsg('Enter SMTP password to test (or save first).', 'err'); return; }
    } else if (payload.method === 'resend') {
      if (!payload.resend_api_key) { _setGmailConfigMsg('Enter Resend API key to verify (or save first).', 'err'); return; }
      if (!payload.resend_from_email) { _setGmailConfigMsg('Enter verified sender email.', 'err'); return; }
    }
    _setGmailConfigMsg(payload.method === 'resend' ? 'Verifying Resend key…' : (payload.method === 'mock' ? 'Checking mock mode…' : 'Testing SMTP connection…'), '');
    const data = await api('/api/gateways/email/test', { method:'POST', headers: headers(), body: JSON.stringify(payload) });
    _setGmailConfigMsg(data.detail || (data.ok ? 'Connection OK.' : 'Check failed.'), data.ok ? 'ok' : 'err');
  }
  async function saveGmailConfig() {
    const payload = _emailPayload();
    if (payload.method === 'gmail_app_password') {
      if (!payload.gmail_user || !payload.gmail_app_password) { _setGmailConfigMsg('Gmail address and 16-character App Password are required.', 'err'); return; }
    } else if (payload.method === 'custom_smtp') {
      if (!payload.smtp_host || !payload.smtp_user || !payload.smtp_password) { _setGmailConfigMsg('SMTP host, username, and password are required.', 'err'); return; }
    } else if (payload.method === 'resend') {
      if (!payload.resend_api_key || !payload.resend_from_email) { _setGmailConfigMsg('Resend API key and verified sender email are required.', 'err'); return; }
    }
    _setGmailConfigMsg('Saving…', '');
    const data = await api('/api/gateways/email/config', { method:'POST', headers: headers(), body: JSON.stringify(payload) });
    ['gmailConfigPassword','smtpPassword','resendApiKey'].forEach(id => { const el=$(id); if (el) el.value=''; });
    _setGmailConfigMsg(data.detail || 'Saved.', 'ok');
    await loadHealth();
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

  function renderCampaignHub() {
    const el = $('campaignHub'); if (!el) return;
    const items = state.campaigns || [];
    if (!items.length) { el.innerHTML = '<div class="muted">No campaigns yet. Create one above ? it gets its own dashboard, leads, templates and metrics.</div>'; return; }
    el.innerHTML = `<div class="campaign-hub-grid">${items.map(c => {
      const st = (c.stats||{});
      const active = c.id === selectedCampaignId();
      return `<div class="campaign-card ${active?'is-active':''}" data-cid="${esc(c.id)}">
        <div class="campaign-card-top">
          <div class="campaign-card-title">${esc(c.name||'Untitled')}</div>
          <div class="campaign-card-badges">${typeBadge(c.campaign_type)} ${statusBadge(c.status)} <span class="pill channel-pill ch-${esc(String(c.channel||'WHATSAPP').toLowerCase())}">${esc(c.channel||'')}</span></div>
        </div>
        <div class="campaign-card-desc muted">${esc(c.description||'No description')}</div>
        <div class="campaign-card-metrics">
          <span><strong>${Number(st.leads||0)}</strong> leads</span>
          <span><strong>${Number(st.sent||0)}</strong> sent</span>
          <span><strong>${Number(st.replies||0)}</strong> replies</span>
          <span><strong>${Number(st.failed_or_skipped||0)}</strong> failed/skipped</span>
        </div>
        <div class="campaign-card-actions">
          <button class="btn btn-ghost btn-sm" data-cact="open" data-cid="${esc(c.id)}">Open Dashboard</button>
          <button class="btn btn-ghost btn-sm" data-cact="toggle" data-cid="${esc(c.id)}">${String(c.status).toUpperCase()==='ACTIVE'?'Pause':'Start'}</button>
          <button class="btn btn-ghost btn-sm" data-cact="edit" data-cid="${esc(c.id)}">Edit</button>
          <button class="btn btn-ghost btn-sm" data-cact="delete" data-cid="${esc(c.id)}" style="color:#fda4a4">Delete</button>
        </div>
      </div>`;
    }).join('')}</div>`;
    el.querySelectorAll('[data-cact]').forEach(btn => btn.addEventListener('click', async (e) => {
      e.preventDefault();
      const id = btn.getAttribute('data-cid');
      const act = btn.getAttribute('data-cact');
      const c = (state.campaigns||[]).find(x=>x.id===id);
      if (!c) return;
      try {
        if (act === 'open') {
          $('campaignSelect').value = id; syncCampaignMeta();
          await Promise.all([loadTemplates(), refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadOwnership(true)]);
          renderCampaignHub();
          document.getElementById('step-3')?.scrollIntoView({behavior:'smooth', block:'start'});
        } else if (act === 'toggle') {
          const next = String(c.status).toUpperCase()==='ACTIVE' ? 'PAUSED' : 'ACTIVE';
          await api(`/campaigns/${encodeURIComponent(id)}/status?status=${encodeURIComponent(next)}`, {method:'PATCH', headers: headers()});
          await loadCampaigns();
        } else if (act === 'edit') {
          const name = prompt('Campaign name:', c.name || '');
          if (name === null) return;
          const type = prompt('Type (OUTREACH/SUPPORT/FEEDBACK/FOLLOW_UP/CUSTOM):', c.campaign_type || 'OUTREACH');
          if (type === null) return;
          const desc = prompt('Description (optional):', c.description || '');
          if (desc === null) return;
          const cc = prompt('Default country code (e.g. +91, +1, +44):', c.default_country_code || '+91');
          if (cc === null) return;
          await api(`/campaigns/${encodeURIComponent(id)}`, {method:'PATCH', headers: headers(), body: JSON.stringify({name: name.trim()||c.name, campaign_type:(type||'OUTREACH').toUpperCase(), description: desc, default_country_code: (cc||'+91').trim()})});
          await loadCampaigns();
        } else if (act === 'delete') {
          const ok = confirm(`Delete campaign "${c.name}"?\n\nThis removes the campaign and its leads/events/logs. This cannot be undone.`);
          if (!ok) return;
          await api(`/campaigns/${encodeURIComponent(id)}`, {method:'DELETE', headers: headers()});
          if (selectedCampaignId() === id) { $('campaignSelect').value = ''; }
          await loadCampaigns();
          showBox('importResult', `Campaign deleted: ${c.name}`, 'ok');
        }
      } catch (err) { alert(formatApiError(err)); }
    }));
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
    renderCampaignHub();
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
    if (c) setRotationMode((c.config_json || {}).rotation_mode || 'single');
  }

  async function createCampaign() {
    const tenantId = selectedTenantId();
    const name = (($('campaignName')?.value || $('qcCampaignName')?.value || '')).trim();
    const channel = $('campaignChannel')?.value || 'WHATSAPP';
    const campaign_type = $('campaignType')?.value || 'OUTREACH';
    const default_country_code = countryCodeFor('campaignCountry') || countryCodeFor('qcCampaignCountry') || '+91';
    const description = $('campaignDescription')?.value?.trim() || '';
    if (!tenantId) return showBox('importResult', 'Select a tenant first.', 'err');
    if (!name) return showBox('importResult', 'Campaign name is required.', 'err');
    const c = await api('/campaigns', { method:'POST', headers: headers(), body: JSON.stringify({
      tenant_id: tenantId, name, channel, campaign_type, default_country_code, description,
      daily_limit: 200, max_per_contact: 3,
      column_ownership_json: {lead_uid:'BOT', status_color:'BOT', last_event_at:'BOT', notes:'USER', Name:'BOTH', Phone:'BOTH', Email:'BOTH', Objective:'BOTH'},
    }) });
    if ($('campaignName')) $('campaignName').value = '';
    if ($('campaignDescription')) $('campaignDescription').value = '';
    if ($('newCampaignRow')) $('newCampaignRow').style.display = 'none';
    await loadCampaigns();
    $('campaignSelect').value = c.id; syncCampaignMeta(); renderCampaignHub();
    await Promise.all([loadTemplates(), refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadOwnership(true)]);
    showBox('importResult', `Campaign created: ${c.name} (${c.campaign_type || campaign_type})`, 'ok');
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
    const parts = [];
    if (data.summary_text) parts.push(data.summary_text);
    parts.push(`Imported ${data.imported} leads from ${data.source}.`, `Duplicates skipped: ${data.duplicates_skipped}.`, `Rows: ${data.rows_total}.`);
    if (data.invalid_format_count) parts.push(`Invalid/missing contacts skipped: ${data.invalid_format_count} (logged, not imported as valid).`);
    if (Array.isArray(data.invalid_rows) && data.invalid_rows.length) parts.push('Examples: ' + data.invalid_rows.slice(0,5).map(x=>`${x.phone||x.email||'row'} ? ${x.reason}`).join(' | '));
    await afterLeadsChanged(parts.join(' '), 'ok');
  }

  async function importFromSheet() {
    const cid = selectedCampaignId(); if (!cid) return showBox('importResult', 'Select a campaign first.', 'err');
    const sheet_url = $('sheetUrl').value.trim();
    if (!sheet_url) return showBox('importResult', 'Paste a public Google Sheet URL or ID first.', 'err');
    const data = await api(`/campaigns/${encodeURIComponent(cid)}/leads/from-sheet`, {
      method: 'POST', headers: headers(), body: JSON.stringify({ sheet_url }),
    });
    const msg = (data.summary_text ? data.summary_text + ' ' : '') + `Google Sheet imported: ${data.imported} leads. Duplicates skipped: ${data.duplicates_skipped}. Invalid/skipped: ${data.invalid_format_count || 0}.`;
    await afterLeadsChanged(msg, 'ok');
  }

  function phoneCheck(cc, raw) {
    const text = (raw || '').trim();
    const digits = text.replace(/\D/g, '');
    if (!text) return { ok: false, msg: 'Enter a phone number.' };
    if (text.startsWith('+')) {
      if (/^\+?\d{7,15}$/.test(text.replace(/[\s\-().]/g,''))) return { ok: true, msg: '? Valid international E.164 number' };
      return { ok: false, msg: '? Invalid international number (use + and 7-15 digits)' };
    }
    const code = (cc || '+91').trim();
    if (code === '+91') {
      let d = digits;
      if (d.startsWith('91') && d.length === 12) d = d.slice(2);
      if (d.startsWith('0') && d.length === 11) d = d.slice(1);
      if (/^[6-9]\d{9}$/.test(d)) return { ok: true, msg: '? Valid India mobile (+91)' };
      if (!/^\d+$/.test(d)) return { ok: false, msg: '? Digits only' };
      return { ok: false, msg: `? India requires 10-digit mobile starting 6-9 (got ${d.length} digits)` };
    }
    const ccDigits = code.replace(/\D/g,'');
    let local = digits;
    if (local.startsWith('0') && local.length > 6) local = local.slice(1);
    const total = ccDigits.length + local.length;
    if (/^\d{4,14}$/.test(local) && total >= 8 && total <= 15) return { ok: true, msg: `? Valid for ${code} (E.164-ready)` };
    return { ok: false, msg: `? Enter 4-14 local digits for ${code} (total E.164 length 8-15)` };
  }

  function updateSinglePhoneValidation() {
    const el = $('singlePhoneValid');
    if (!el) return;
    const phone = ($('singlePhone')?.value || '').trim();
    if (!phone) { el.textContent = 'Default: India (+91). Pick any country code, or type an E.164 number like +14155551234.'; el.className = 'muted'; el.title = ''; return; }
    const cc = countryCodeFor('singleCountryCode');
    const r = phoneCheck(cc, phone);
    el.textContent = r.msg; el.className = r.ok ? 'muted ok' : 'muted err'; el.title = r.msg;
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
      const qbfCount = $('qbfCount'); if (qbfCount) qbfCount.textContent = '0 valid / 0 skipped';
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
    const qbfCount = $('qbfCount'); if (qbfCount) { const skipped = (c.invalid_format||0) + (c.duplicate||0) + (c.suppressed||0); qbfCount.textContent = `${c.valid_mobile||0} valid / ${skipped} skipped`; }
    const issues = d.issues || [];
    set('pfIssues', issues.length
      ? issues.slice(0, 8).map(i => `${i.status} · ${i.phone || '(no phone)'} · ${i.error_reason}`).join('\n')
      : 'No invalid, duplicate or suppressed rows.');
    if (d.intervals) { state.intervals = d.intervals; _renderIntervalSummary(); }
    refreshIntervalEstimate(d.target_count ?? d.counts?.valid_mobile ?? 0);
    updateStepChecks();
  }

  function updateEditorBanner(name) {
    const banner = $('editorBanner');
    if (banner) { banner.hidden = !name; if (name) $('editorName').textContent = name; }
    const btn = $('saveTemplateBtn');
    if (btn) btn.textContent = name ? 'Update template' : 'Save template';
  }

  function renderAttachments() {
    const el = $('tplAttachments'); if (!el) return;
    if (!state.attachments.length) {
      el.innerHTML = '<span class="muted">No attachments. WhatsApp/Email can send images, PDF and files.</span>';
      return;
    }
    el.innerHTML = state.attachments.map((a, i) => `<span class="attach-chip">${esc(a.filename || a.url)} <button type="button" class="mini-btn danger" data-att-del="${i}">Remove</button></span>`).join('');
    el.querySelectorAll('[data-att-del]').forEach(b => b.addEventListener('click', () => {
      state.attachments.splice(Number(b.getAttribute('data-att-del')), 1);
      renderAttachments();
    }));
  }

  function updateBodyMeta() {
    const el = $('tplBodyMeta'); if (!el) return;
    const v = $('tplBody')?.value || '';
    const unicode = /[^\x00-\x7F]/.test(v);
    const per = unicode ? 70 : 160;
    const seg = v ? Math.max(1, Math.ceil(v.length / per)) : 0;
    el.textContent = `${v.length} characters · ~${seg} message segment(s)${unicode ? ' (Unicode)' : ''}`;
  }

  function setTestChannelDefault(emailEnabled) {
    if ($('tplTestChannel')) $('tplTestChannel').value = emailEnabled ? 'EMAIL' : 'WHATSAPP';
  }

  function clearTemplateEditor() {
    state.editingTemplateId = null;
    state.attachments = [];
    if ($('tplName')) $('tplName').value = '';
    if ($('tplBody')) $('tplBody').value = '';
    if ($('tplNiche')) $('tplNiche').value = 'general';
    if ($('tplWeight')) $('tplWeight').value = 100;
    if ($('tplWeightRange')) $('tplWeightRange').value = 100;
    if ($('tplSequenceStep')) $('tplSequenceStep').value = 1;
    if ($('tplIsActive')) $('tplIsActive').checked = true;
    if ($('tplSubject')) $('tplSubject').value = '';
    if ($('tplHtmlBody')) $('tplHtmlBody').value = '';
    if ($('tplPreheader')) $('tplPreheader').value = '';
    if ($('tplIncludeSignature')) $('tplIncludeSignature').checked = true;
    if ($('tplInlineImages')) $('tplInlineImages').value = '';
    if ($('tplTestEmail')) $('tplTestEmail').value = '';
    setTestChannelDefault(true);
    if ($('tplTestConfirm')) $('tplTestConfirm').checked = false;
    state.inlineImages = [];
    renderInlineImages(); renderPreviewFrame('tplPreviewFrame', '');
    if ($('tplOptOutFooter')) $('tplOptOutFooter').checked = true;
    const lintEl = $('tplLintResults'); if (lintEl) lintEl.innerHTML = '';
    if ($('isGlobalCheck')) $('isGlobalCheck').checked = false;
    document.querySelectorAll('.ch').forEach(cb => { cb.checked = ['WHATSAPP', 'EMAIL'].includes(cb.value); });
    if ($('templateSelect')) $('templateSelect').value = '';
    renderAttachments(); updateEditorBanner(null); updateBodyMeta(); updateChannelFields(); updateWeightTotal();
    state.previewReady = false; updateStepChecks();
    showBox('previewResult', 'New template — fill the form, optionally attach files, then Save.', 'ok');
  }

  async function uploadAttachments() {
    const input = $('tplFiles');
    const files = Array.from(input?.files || []);
    if (!files.length) return;
    for (const f of files) {
      const fd = new FormData(); fd.append('file', f);
      const res = await fetch('/templates/attachments', { method: 'POST', headers: headers(false), body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Upload failed for ${f.name}`);
      state.attachments.push({ kind: data.kind || 'document', url: data.url,
        filename: data.original_filename || data.filename, mime: data.mime, size: data.size, caption: '' });
    }
    input.value = '';
    renderAttachments();
    showBox('previewResult', `${files.length} attachment(s) ready — Save/Update the template to keep them.`, 'ok');
  }

  function updateChannelFields() {
    const checked = new Set(Array.from(document.querySelectorAll('#step-2 .ch:checked')).map(x => x.value));
    const show = (id, on) => { const el = $(id); if (el) el.hidden = !on; };
    show('emailFields', checked.has('EMAIL'));
    show('waFields', checked.has('WHATSAPP') || checked.has('WHATSAPP_CHANNEL'));
    show('mediaFields', checked.has('WHATSAPP') || checked.has('WHATSAPP_CHANNEL') || checked.has('EMAIL'));
    show('rotationFields', checked.has('WHATSAPP') || checked.has('WHATSAPP_CHANNEL') || checked.has('EMAIL'));
  }

  function normalizeNiche(v) {
    const s = String(v || 'general').trim().toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9_-]/g, '');
    return s || 'general';
  }

  function computeWeightGroupTotal() {
    const primary = Array.from(document.querySelectorAll('#step-2 .ch:checked')).map(x => x.value)[0] || 'WHATSAPP';
    const niche = normalizeNiche($('tplNiche')?.value);
    const current = parseInt($('tplWeight')?.value || '100', 10) || 0;
    let total = ($('tplIsActive')?.checked === false) ? 0 : current;
    for (const t of state.templates || []) {
      if (t.id === state.editingTemplateId || t.is_active === false || t.deleted_at) continue;
      if (String(t.channel || '').toUpperCase() !== primary) continue;
      if (normalizeNiche(t.niche) !== niche) continue;
      total += parseInt(t.weight_pct ?? 100, 10) || 0;
    }
    return total;
  }

  function updateWeightTotal() {
    const el = $('tplWeightTotal'); if (!el) return;
    const total = computeWeightGroupTotal();
    el.textContent = `(group total: ${total}% ${total === 100 ? '✓' : '✗ must be 100%'})`;
    el.style.color = total === 100 ? 'var(--accent)' : 'var(--danger)';
  }

  function setRotationMode(mode) {
    const m = mode || 'single';
    ['rotationMode', 'sendRotationMode'].forEach(id => { const el = $(id); if (el) el.value = m; });
  }

  function applyTemplate(t) {
    if (!t) return;
    const channels = (t.channels_json && t.channels_json.length) ? t.channels_json : (t.channel ? [t.channel] : ['WHATSAPP']);
    document.querySelectorAll('.ch').forEach(cb => { cb.checked = channels.includes(cb.value); });
    $('tplBody').value = t.body_template || '';
    if ($('tplName')) $('tplName').value = t.name || '';
    if ($('tplFallbacks')) $('tplFallbacks').value = JSON.stringify(t.fallback_map || {}, null, 0);
    if ($('tplNiche')) $('tplNiche').value = t.niche || 'general';
    if ($('tplWeight')) $('tplWeight').value = t.weight_pct ?? 100;
    if ($('tplWeightRange')) $('tplWeightRange').value = t.weight_pct ?? 100;
    if ($('tplSequenceStep')) $('tplSequenceStep').value = t.sequence_step ?? 1;
    if ($('tplIsActive')) $('tplIsActive').checked = t.is_active !== false;
    if ($('tplSubject')) $('tplSubject').value = t.subject || '';
    if ($('tplHtmlBody')) $('tplHtmlBody').value = t.html_body || '';
    if ($('tplPreheader')) $('tplPreheader').value = t.preheader || '';
    if ($('tplIncludeSignature')) $('tplIncludeSignature').checked = t.include_signature !== false;
    const tplChannels = Array.isArray(t.channels_json) && t.channels_json.length ? t.channels_json : [t.channel || 'EMAIL'];
    setTestChannelDefault(tplChannels.map(c => String(c).toUpperCase()).includes('EMAIL'));
    if ($('tplTestConfirm')) $('tplTestConfirm').checked = false;
    state.inlineImages = Array.isArray(t.inline_images_json) ? t.inline_images_json.map(x => ({ ...x })) : [];
    renderInlineImages(); renderPreviewFrame('tplPreviewFrame', '');
    if ($('tplOptOutFooter')) $('tplOptOutFooter').checked = t.opt_out_footer !== false;
    if ($('isGlobalCheck')) $('isGlobalCheck').checked = Boolean(t.is_global);
    state.editingTemplateId = t.id;
    state.attachments = (t.attachments_json && t.attachments_json.length)
      ? t.attachments_json.map(a => ({ ...a }))
      : (t.media_url ? [{ kind: 'image', url: t.media_url, filename: (t.media_url.split('/').pop() || 'media'), mime: '', size: 0, caption: '' }] : []);
    renderAttachments(); updateEditorBanner(t.name); updateBodyMeta(); updateChannelFields(); updateWeightTotal();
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
    const qbf = $('qbfTemplate');
    if (qbf) { qbf.innerHTML = '<option value="">Use selected template</option>' + options.map(t => `<option value="${esc(t.id)}">${esc(t.name)} - ${esc(t.channel || (t.channels_json||[]).join(', '))}</option>`).join(''); if (sel.value) qbf.value = sel.value; }
    applyTemplate(options[0] || null);
    await renderTemplateLibrary();
    updateStepChecks();
  }

  async function renderTemplateLibrary() {
    const term = ($('templateSearch')?.value || '').trim();
    const showDeleted = Boolean($('showDeletedCheck')?.checked);
    const params = new URLSearchParams();
    if (term) params.set('search', term);
    const searchField = $('templateSearchField')?.value;
    if (searchField && searchField !== 'any') params.set('field', searchField);
    const chFilter = Array.from(document.querySelectorAll('.ch-filter:checked')).map(x => x.value);
    if (chFilter.length) params.set('channels', chFilter.join(','));
    if ($('filterMatchAll')?.checked) params.set('match_all', 'true');
    if ($('filterGlobalOnly')?.checked) params.set('global_only', 'true');
    if ($('filterCampaignOnly')?.checked) {
      params.set('campaign_only', 'true');
      const cid = selectedCampaignId();
      if (cid) params.set('campaign_id', cid);
    }
    if ($('filterHasAttachments')?.checked) params.set('has_attachments', 'true');
    if ($('filterHasSubject')?.checked) params.set('has_subject', 'true');

    if (showDeleted) params.set('include_deleted', 'true');
    const qs = params.toString();
    let items;
    try {
      items = await api(`/templates${qs ? '?' + qs : ''}`);
    } catch(e) { items = []; }
    const el = $('templateCards');
    if (!el) return;
    const resultCount = $('templateResultCount');
    if (resultCount) resultCount.textContent = `Showing ${items.length} template(s)`;
    if (!items.length) { el.innerHTML = '<div class="rec muted">No templates found.</div>'; return; }
    el.innerHTML = items.map(t => {
      const trashed = Boolean(t.deleted_at);
      const attCount = (t.attachments_json || []).length || (t.media_url ? 1 : 0);
      const actions = trashed
        ? `<button class="btn btn-ghost btn-sm" data-restore="${esc(t.id)}">Restore</button>
           <button class="btn btn-ghost btn-sm danger-text" data-permanent="${esc(t.id)}">Delete forever</button>`
        : `<button class="btn btn-ghost btn-sm" data-use="${esc(t.id)}">Use in This Campaign</button>
           <button class="btn btn-ghost btn-sm" data-edit="${esc(t.id)}">Edit</button>
           <button class="btn btn-ghost btn-sm" data-rename="${esc(t.id)}">Rename</button>
           <button class="btn btn-ghost btn-sm" data-archive="${esc(t.id)}">Move to Trash</button>`;
      return `<div class="tpl-card">
          <div class="tpl-name">${esc(t.name)}</div>
          <div class="tpl-meta muted mono">${esc(((t.channels_json && t.channels_json.length) ? t.channels_json.join(', ') : (t.channel || 'WHATSAPP')))}${t.is_global ? ' · GLOBAL' : ''}${attCount ? ` · ${attCount} attachment(s)` : ''}${t.created_at ? ' · ' + esc(new Date(t.created_at).toLocaleDateString()) : ''}${trashed ? ' · TRASHED' : ''}</div>
          <div class="tpl-body muted">${esc((t.body_template||'').slice(0,120))}</div>
          ${t.subject ? `<div class="tpl-meta muted">Subject: ${esc(t.subject)}</div>` : ''}
          <div class="inline">${actions}</div>
        </div>`;
    }).join('');
    const find = (id) => items.find(x => x.id === id);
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
    el.querySelectorAll('[data-edit]').forEach(btn => btn.addEventListener('click', () => {
        const t = find(btn.getAttribute('data-edit')); if (!t) return;
        $('templateSelect').value = t.id; applyTemplate(t);
        $('step-2')?.scrollIntoView({ behavior: 'smooth' });
    }));
    el.querySelectorAll('[data-rename]').forEach(btn => btn.addEventListener('click', async () => {
        const t = find(btn.getAttribute('data-rename')); if (!t) return;
        const name = prompt('Rename template:', t.name);
        if (!name || !name.trim() || name.trim() === t.name) return;
        try {
            await api(`/templates/${encodeURIComponent(t.id)}`, { method:'PATCH', headers: headers(), body: JSON.stringify({ name: name.trim() }) });
            showBox('previewResult', `Renamed to "${name.trim()}".`, 'ok');
            await loadTemplates();
        } catch(e) { alert(e.message); }
    }));
    el.querySelectorAll('[data-archive]').forEach(btn => btn.addEventListener('click', async () => {
        const t = find(btn.getAttribute('data-archive')); if (!t) return;
        if (!window.confirm(`Move "${t.name}" to Trash? It won't be listed or sent, but you can restore it.`)) return;
        try {
            await api(`/templates/${encodeURIComponent(t.id)}`, { method:'DELETE', headers: headers(false) });
            if (state.editingTemplateId === t.id) clearTemplateEditor();
            await loadTemplates();
        } catch(e) { alert(e.message); }
    }));
    el.querySelectorAll('[data-restore]').forEach(btn => btn.addEventListener('click', async () => {
        const tid = btn.getAttribute('data-restore');
        try {
            await api(`/templates/${encodeURIComponent(tid)}/restore`, { method:'POST', headers: headers() });
            await loadTemplates();
        } catch(e) { alert(e.message); }
    }));
    el.querySelectorAll('[data-permanent]').forEach(btn => btn.addEventListener('click', async () => {
        const t = find(btn.getAttribute('data-permanent')); if (!t) return;
        const typed = prompt(`Delete "${t.name}" FOREVER? This cannot be undone and removes its uploaded files.\nType the template name exactly to confirm:`);
        if (typed !== t.name) { if (typed !== null) alert('Name did not match — nothing deleted.'); return; }
        try {
            await api(`/templates/${encodeURIComponent(t.id)}?permanent=true`, { method:'DELETE', headers: headers(false) });
            if (state.editingTemplateId === t.id) clearTemplateEditor();
            await loadTemplates();
        } catch(e) { alert(e.message); }
    }));
  }

  async function saveTemplate() {
    const cid = selectedCampaignId(); if (!cid) return showBox('previewResult', 'Select a campaign first.', 'err');
    let fallback_map = {};
    try { fallback_map = JSON.parse($('tplFallbacks').value || '{}'); } catch { return showBox('previewResult', 'Fallbacks must be valid JSON.', 'err'); }
    const channels = Array.from(document.querySelectorAll('#step-2 .ch:checked')).map(x=>x.value);
    if (!channels.length) return showBox('previewResult', 'Select at least one channel.', 'err');
    if ($('rotationMode')?.value === 'weighted') {
      const total = computeWeightGroupTotal();
      if (total !== 100 && !window.confirm(`Weighted pool for this channel × niche totals ${total}% (must be 100%). Save anyway?`)) return;
    }
    const lint = await updateTemplateLint().catch(() => null);
    if (lint && lint.risk === 'high' && !window.confirm(`HIGH spam risk:\n${(lint.warnings || []).map(w => '- ' + w.message).join('\n')}\n\nSave this template anyway?`)) return;
    const editingId = state.editingTemplateId;
    if (editingId) {
      const current = state.templates.find(x => x.id === editingId);
      if (current && current.is_global && !window.confirm(`"${current.name}" is a GLOBAL template. Updating it changes it in every campaign. Continue?`)) return;
    }
    const payload = {
      name: $('tplName').value.trim() || 'Untitled',
      channels, is_global: $('isGlobalCheck') ? $('isGlobalCheck').checked : false,
      body_template: $('tplBody').value, fallback_map,
      attachments: (channels.includes('WHATSAPP') || channels.includes('EMAIL')) ? state.attachments : [],
      niche: normalizeNiche($('tplNiche')?.value),
      weight_pct: parseInt($('tplWeight')?.value || '100', 10) || 0,
      sequence_step: Math.max(1, parseInt($('tplSequenceStep')?.value || '1', 10) || 1),
      is_active: Boolean($('tplIsActive')?.checked),
      subject: channels.includes('EMAIL') ? ($('tplSubject')?.value.trim() || null) : null,
      html_body: ($('tplHtmlBody')?.value.trim() ? $('tplHtmlBody').value : null),
      preheader: ($('tplPreheader')?.value.trim() || null),
      include_signature: Boolean($('tplIncludeSignature')?.checked),
      opt_out_footer: Boolean($('tplOptOutFooter')?.checked),
    };
    let t;
    if (editingId) {
      t = await api(`/templates/${encodeURIComponent(editingId)}`, { method:'PATCH', headers: headers(), body: JSON.stringify(payload) });
      showBox('previewResult', `Template updated: ${t.name}`, 'ok');
    } else {
      t = await api('/templates', { method:'POST', headers: headers(), body: JSON.stringify({ ...payload, campaign_id: cid }) });
      showBox('previewResult', `Template saved: ${t.name}`, 'ok');
    }
    await loadTemplates();
    $('templateSelect').value = t.id; applyTemplate(t);
  }

  let lintTimer = null;
  async function updateTemplateLint() {
    const el = $('tplLintResults'); if (!el) return null;
    const body = $('tplBody')?.value || '';
    const html = $('tplHtmlBody')?.value || '';
    const subject = document.querySelector('#step-2 .ch[value="EMAIL"]')?.checked ? ($('tplSubject')?.value || '') : '';
    if (!body.trim() && !subject.trim() && !html.trim()) { el.innerHTML = ''; state.lastLint = null; return null; }
    try {
      const data = await api('/templates/lint', { method:'POST', headers: headers(), body: JSON.stringify({
        subject, body_template: body, html_body: html,
        channels: Array.from(document.querySelectorAll('#step-2 .ch:checked')).map(x => x.value),
        opt_out_footer_enabled: Boolean($('tplOptOutFooter')?.checked),
      }) });
      state.lastLint = data;
      el.innerHTML = `<div class="lint-risk risk-${esc(data.risk)}">Spam risk: ${esc(String(data.risk).toUpperCase())}</div>`
        + (data.warnings || []).map(w => `<div class="lint-warn">${esc(w.message)}</div>`).join('');
      return data;
    } catch(e) {
      el.innerHTML = `<div class="lint-warn">Lint unavailable: ${esc(e.message)}</div>`;
      return null;
    }
  }
  function scheduleLint() {
    if (lintTimer) clearTimeout(lintTimer);
    lintTimer = setTimeout(() => updateTemplateLint().catch(console.error), 400);
  }

  async function previewTemplate() {
    let fallback_map = {};
    try { fallback_map = JSON.parse($('tplFallbacks').value || '{}'); } catch { fallback_map = {Name:'there'}; }
    const first = state.leads[0];
    const rows = first
      ? [first.raw_columns_json || {}]
      : [{ Name: 'Tamesh Bhave', Phone: '+917020536632', Objective: 'Cold demo pitch', Offer: 'Erster Mond services' }];
    const label = rows[0].Name || rows[0].name || 'sample row';
    const data = await api('/templates/preview', { method:'POST', headers: headers(), body: JSON.stringify({ template_body: $('tplBody').value, html_body: ($('tplHtmlBody')?.value.trim() ? $('tplHtmlBody').value : null), include_signature: Boolean($('tplIncludeSignature')?.checked), fallback_map, rows, subject: $('tplSubject')?.value || null, opt_out_footer_enabled: Boolean($('tplOptOutFooter')?.checked) }) });
    const body = data.previews?.[0]?.body || 'No preview.';
    renderPreviewFrame('tplPreviewFrame', data.previews?.[0]?.html || '');
    showBox('previewResult', `Live 1-row preview (${label})\n\n${body}`, 'ok');
    state.previewReady = true;
    updateStepChecks();
  }

  async function refreshWaStatus() {
    const el = $('waConnectStatus'); if (!el) return;
    try {
      const d = await api('/api/gateways/waha/status', { headers: headers(false) });
      const st = d.status || d || {};
      const state = st.status || st.state || 'unknown';
      const detail = st.detail || d.detail || state;
      el.textContent = `Session "${st.session || 'default'}" — ${state}${detail && detail !== state ? ` · ${detail}` : ''}`;
      const msg = $('waQrMsg'); if (msg && state) msg.textContent = state === 'WORKING' ? 'WhatsApp is connected.' : detail;
    } catch(e) { el.textContent = 'WhatsApp status unavailable: ' + e.message; }
  }

  async function stopWaSession() {
    if (!window.confirm('Stop the WhatsApp session? You will need to scan the QR code again to reconnect.')) return;
    try {
      const d = await api('/whatsapp/session/stop', { method:'POST', headers: headers(), body: JSON.stringify({}) });
      if ($('waQrMsg')) $('waQrMsg').textContent = d.detail || 'Session stopped.';
      await refreshWaStatus();
      await loadHealth();
    } catch(e) { if ($('waQrMsg')) $('waQrMsg').textContent = e.message; }
  }

  async function loadSendPreview(opts = {}) {
    const cid = selectedCampaignId();
    const tid = opts.template_id || $('templateSelect')?.value;
    if (!cid) return showBox('sendResult', 'Select a campaign first.', 'err');
    if (!tid) return showBox('sendResult', 'Save/select a template first.', 'err');
    const mode = opts.rotation_mode || $('sendRotationMode')?.value || 'single';
    try {
      const data = await api(`/campaigns/${encodeURIComponent(cid)}/send/preview`, {
        method: 'POST', headers: headers(),
        body: JSON.stringify({ template_id: tid, rotation_mode: mode, lead_uids: opts.lead_uids || null }),
      });
      state.previewAssignments = data.assignments || [];
      state.previewMeta = { template_id: tid, rotation_mode: data.rotation_mode, lead_uids: opts.lead_uids || null };
      if (data.intervals) { state.intervals = data.intervals; _renderIntervalSummary(); }
      state.previewCount = data.target_count ?? data.count ?? 0;
      refreshIntervalEstimate(state.previewCount);
      if (data.estimated_batch_duration && $('intervalEstimate')) {
        const d = data.estimated_batch_duration;
        const it = data.active_interval || {};
        $('intervalEstimate').textContent = `Estimated batch time: ${d.label || (_fmtDur(d.estimated_total_sec))} · ${(it.channel||data.channel||'').toUpperCase()} ${it.min_delay_sec ?? ''}–${it.max_delay_sec ?? ''}s`;
      }
      $('sendRotationWarnings').innerHTML = (data.warnings || []).map(w => `<div class="lint-warn">${esc(w)}</div>`).join('');
      $('sendPreviewBody').innerHTML = (data.rows || []).map(r => `<tr>
        <td>${esc(r.name || r.lead_uid)}</td><td>${esc(r.niche || '')}</td>
        <td>${esc(r.template_name || '—')}</td>
        <td class="mono" style="font-size:11px">${r.demo_url ? `<a href="${esc(r.demo_url)}" target="_blank" rel="noreferrer">${esc(r.demo_url)}</a>` : '—'}</td>
        <td style="font-size:11px">${esc(r.competitor_name || '')}${r.competitor_summary ? `<div class="muted">${esc(r.competitor_summary)}</div>` : ''}</td>
        <td style="font-size:11px">${esc((r.warnings || []).join('; ') || '—')}</td></tr>`).join('')
        || '<tr><td colspan="6" class="muted">No leads in preview.</td></tr>';
      $('sendPreviewWrap').hidden = false;
      showBox('sendResult', `Dry Run preview: ${data.count} lead(s) with locked template/demo assignments. Review, then Confirm & Send Live.`, 'ok');
      $('sendPreviewWrap').scrollIntoView({ behavior: 'smooth' });
    } catch(e) { showBox('sendResult', e.message, 'err'); }
  }

  async function runSend(live, opts = {}) {
    const cid = selectedCampaignId(); const tid = opts.template_id || $('templateSelect').value;
    showGatewayError('');
    if (!cid) return showBox('sendResult', 'Select a campaign first.', 'err');
    if (!tid) return showBox('sendResult', 'Save/select a template first.', 'err');
    // Always show preview first (no re-roll). Real send only happens from the preview confirm button.
    if (!opts.fromPreview) { await loadSendPreview({ ...opts, _wantLive: live }); return; }
    const waMode = state.health?.whatsapp_mode || state.health?.gateways?.whatsapp_mode || 'MOCK';
    const mockDetail = 'No real WhatsApp gateway connected — messages will NOT arrive on phones';
    if (live && waMode !== 'LIVE') {
      showGatewayError(`No live WhatsApp gateway connected — message was NOT sent to the phone. Connect WAHA / Evolution / Meta Cloud API before sending live (see README.md).`);
      const ok = window.confirm(`${mockDetail}\n\nSend Live will NOT deliver any message and will be logged as a failed/mock send. Continue anyway?`);
      if (!ok) return showBox('sendResult', 'Live send cancelled — no messages attempted.', 'err');
    }
    if (live) {
      try {
        const pol = await api(`/sending/policy?campaign_id=${encodeURIComponent(cid)}&template_id=${encodeURIComponent(tid)}${opts.lead_uids?.length ? `&lead_uids=${encodeURIComponent(opts.lead_uids.join(','))}` : ''}`);
        const target = pol.target_count ?? 0;
        const remaining = pol.email?.remaining ?? '—';
        const mins = Math.round((pol.estimated_duration_sec || 0) / 60);
        const risk = pol.lint?.risk || 'low';
        if (pol.exceeds_daily_cap) {
          const override = state.mode === 'advanced' && Boolean($('overrideCapSend')?.checked);
          if (!override) {
            const msg = `Daily email cap exceeded: this batch targets ${target} emails but only ${remaining} remain today (sent ${pol.email?.sent_today}/${pol.email?.effective_cap}).\n\nSwitch to Advanced mode and tick "Override daily cap" to send anyway.`;
            showGatewayError(msg);
            return showBox('sendResult', msg, 'err');
          }
        }
        let msg = `Pre-flight check (Send Live)\n• Target: ${target} recipient(s)\n• Remaining daily cap: ${remaining} (sent today: ${pol.email?.sent_today ?? '—'})\n• Estimated paced duration: ~${mins} min\n• Skipped opt-outs: ${pol.skipped_opt_outs ?? 0}\n• Spam risk: ${risk.toUpperCase()}`;
        if (risk === 'high') msg += `\n\nHIGH spam risk:\n${(pol.lint.warnings || []).map(w => '- ' + w.message).join('\n')}`;
        if (!window.confirm(msg + '\n\nContinue with Send Live?')) return showBox('sendResult', 'Live send cancelled at pre-flight — nothing sent.', 'err');
      } catch(e) {
        showGatewayError(e.message);
        return showBox('sendResult', `Pre-flight policy check failed: ${e.message}`, 'err');
      }
    }
    const confirm = live ? true : Boolean($('confirmSend')?.checked);
    const force = Boolean($('forceSend')?.checked);
    let data = await api(`/campaigns/${encodeURIComponent(cid)}/send`, {
      method:'POST', headers: headers(),
      body: JSON.stringify({ template_id: tid, dry_run: !live, confirm, force, limit: 200, override_daily_cap: Boolean($('overrideCapSend')?.checked), lead_uids: opts.lead_uids || null, rotation_mode: opts.rotation_mode || $('sendRotationMode')?.value || null, template_ids: opts.template_ids || null, assignments: opts.assignments || null }),
    });
    if (data.job_id && data.status === 'running') {
      showBox('sendResult', `Live send running in background (job ${data.job_id}). Randomized X–Y pacing is active...`, 'ok');
      startSendCountdown(data.job_id);
      state.ranSend = true;
      let finished = false;
      for (let i = 0; i < 600 && !finished; i++) {
        await new Promise(r => setTimeout(r, 3000));
        const job = await api(`/send/jobs/${encodeURIComponent(data.job_id)}`).catch(() => null);
        if (!job) continue;
        if (job.status === 'done') { data = job.result; finished = true; stopSendCountdown(); break; }
        if (job.status === 'failed' || job.status === 'error') { stopSendCountdown(); showBox('sendResult', `Paced send failed: ${job.error || 'unknown error'}`, 'err'); return; }
        if (i % 5 === 0) await refreshTracking().catch(() => {});
      }
      if (!finished) {
        showBox('sendResult', `Send still running (job ${data.job_id}). It continues in the background ? refresh tracking shortly.`, 'ok');
        await Promise.all([refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadEvents()]);
        updateStepChecks();
        return;
      }
    }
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

  const LEAK_CALC_DEFAULTS = { dealValue: 5000, recurring: 0, months: 1, bookingRate: 10, closeRate: 25 };
  function leakCalcKey(cid) { return `labha_leak_calc_${cid || 'none'}`; }
  function loadLeakCalc(cid) {
    try { return { ...LEAK_CALC_DEFAULTS, ...(JSON.parse(localStorage.getItem(leakCalcKey(cid)) || '{}') || {}) }; }
    catch { return { ...LEAK_CALC_DEFAULTS }; }
  }
  function saveLeakCalc(cid, cfg) { try { localStorage.setItem(leakCalcKey(cid), JSON.stringify(cfg)); } catch {} }
  function readLeakCalcInputs() {
    const n = (id, d) => { const v = Number($(id)?.value); return Number.isFinite(v) ? v : d; };
    return {
      dealValue: Math.max(0, n('calcDealValue', 5000)),
      recurring: Math.max(0, n('calcRecurring', 0)),
      months: Math.max(1, Math.round(n('calcMonths', 1))),
      bookingRate: Math.min(100, Math.max(0, n('calcBookingRate', 10))),
      closeRate: Math.min(100, Math.max(0, n('calcCloseRate', 25))),
    };
  }
  function writeLeakCalcInputs(cfg) {
    const set = (id, v) => { if ($(id)) $(id).value = String(v); };
    set('calcDealValue', cfg.dealValue); set('calcRecurring', cfg.recurring); set('calcMonths', cfg.months);
    set('calcBookingRate', cfg.bookingRate); set('calcCloseRate', cfg.closeRate);
  }
  function calcLeakageFigures(uncontacted, cfg) {
    const perClient = cfg.dealValue + (cfg.recurring * cfg.months);
    const meetings = uncontacted * (cfg.bookingRate / 100);
    const deals = meetings * (cfg.closeRate / 100);
    return { perClient, meetings, deals, leakage: deals * perClient, maxPotential: uncontacted * perClient };
  }
  function applyLeakageCalc(report) {
    const cid = selectedCampaignId();
    const cfg = readLeakCalcInputs();
    saveLeakCalc(cid, cfg);
    const lp = report?.lead_performance || {}; const ll = report?.lead_leakage || {};
    const uncontacted = Number(lp.uncontacted ?? ll.uncontacted_leads ?? 0) || 0;
    const f = calcLeakageFigures(uncontacted, cfg);
    const money = v => `?${Math.round(v).toLocaleString('en-IN')}`;
    const set = (id, v) => { if ($(id)) $(id).textContent = v; };
    set('kpiLeakage', money(f.leakage));
    set('ovLeakage', money(f.leakage));
    set('aLeakage', money(f.leakage));
    set('leakMaxPotential', `Max potential (100% close): ${money(f.maxPotential)}`);
    set('leakCalcSub', `Projected from ${uncontacted} uncontacted lead${uncontacted === 1 ? '' : 's'} (not a guarantee)`);
    set('leakCalcStats', `Value/client ${money(f.perClient)} ? Meetings ${f.meetings.toFixed(1)} ? Deals ${f.deals.toFixed(2)}`);
    return f;
  }
  function syncLeakCalcToCampaign() {
    writeLeakCalcInputs(loadLeakCalc(selectedCampaignId()));
    applyLeakageCalc(state.report || null);
  }

  function formatReport(r) {
    const lp = r.lead_performance || {}; const ll = r.lead_leakage || {};
    const f = applyLeakageCalc(r);
    return [
      `Campaign: ${r.campaign?.name || ''}`,
      `Leads: ${lp.total_leads ?? 0} | Contacted: ${lp.contacted ?? 0} | Uncontacted: ${lp.uncontacted ?? 0}`,
      `Replied: ${lp.replied ?? 0} | Hot: ${lp.hot_green ?? 0} | Warm: ${lp.warm_yellow ?? 0} | Red: ${lp.rejected_red ?? 0}`,
      `Inactive no-reply: ${lp.inactive_no_reply ?? 0} | Human-locked: ${lp.human_lock ?? 0}`,
      `Unreached / Failed Send Leaks: ${ll.unreached_failed_send_leaks ?? 0}`,
      `Failed sends: ${ll.failed_count ?? 0} | Invalid phone: ${ll.invalid_phone_count ?? 0} | Not on WhatsApp: ${ll.not_on_whatsapp_count ?? 0}`,
      `Conversion: ${lp.conversion_rate_pct ?? 0}%`,
      ``,
      `Estimated leakage (calculator): INR ${Math.round(f.leakage).toLocaleString('en-IN')}`,
      `Max potential (100% close): INR ${Math.round(f.maxPotential).toLocaleString('en-IN')}`,
      `Formula: Leakage = Uncontacted ? Booking% ? Close% ? (Setup + Recurring?Months)`,
      `Calculator: setup INR ${readLeakCalcInputs().dealValue}, recurring INR ${readLeakCalcInputs().recurring}/mo ? ${readLeakCalcInputs().months} mo, booking ${readLeakCalcInputs().bookingRate}%, close ${readLeakCalcInputs().closeRate}%`,
      `Legacy backend estimate (sum of deal values): INR ${Number(ll.estimated_leakage_value_inr || 0).toLocaleString('en-IN')}`,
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
      applyLeakageCalc(null);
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
      body.innerHTML = '<tr><td colspan="6" class="muted">Select a campaign to see live lead status.</td></tr>';
      updateStepChecks(); return;
    }
    const d = await api(`/campaigns/${encodeURIComponent(cid)}/tracking`);
    state.tracking = d;
    if (!d.rows.length) {
      body.innerHTML = '<tr><td colspan="6" class="muted">No leads yet. Add leads in Step 3.</td></tr>';
      updateStepChecks(); return;
    }
    body.innerHTML = d.rows.map(r => {
      const color = r.row_color || '';
      const attr = color ? ` data-row-color="${esc(color)}"` : '';
      const cls = ['FAILED','INVALID_PHONE','NOT_ON_WHATSAPP'].includes(r.event_type) ? 'pill-red'
        : ['DRY_RUN','MOCK_SENT','SKIPPED_OPT_OUT'].includes(r.event_type) ? 'pill-yellow'
        : ['SENT','DELIVERED','REPLIED'].includes(r.event_type) ? 'pill-green' : 'pill-none';
      return `<tr>
        <td${attr}>${esc(r.name)}</td>
        <td${attr} class="mono">${esc(r.phone || '')}</td>
        <td${attr}>${esc(r.objective || '')}</td>
        <td${attr} style="font-size:11px">${esc(r.template_name || '—')}${r.demo_url ? `<div class="mono muted">${esc(r.demo_url)}</div>` : ''}</td>
        <td${attr}><span class="pill ${cls}">${esc(r.event_type)}</span></td>
        <td${attr} class="mono" style="font-size:11px">${esc(r.error_reason || '—')}</td>
      </tr>`;
    }).join('');
    updateStepChecks();
  }

  let outreachSearchTimer = null;

  async function copyTextToClipboard(text) {
    try { await navigator.clipboard.writeText(text); return true; }
    catch(e) {
      const ta = document.createElement('textarea');
      ta.value = text; document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); } catch(_) {}
      ta.remove(); return true;
    }
  }

  function outreachTextFor(item, channel) {
    const m = item.messages || {};
    if (channel === 'EMAIL') return `${m.email?.subject || ''}\n\n${m.email?.body || ''}`;
    if (channel === 'WHATSAPP') return m.whatsapp?.body || '';
    if (channel === 'INSTAGRAM') return m.instagram?.dm || '';
    if (channel === 'LINKEDIN') return m.linkedin?.note || '';
    if (channel === 'CALL') return (m.call?.script || []).join('\n');
    return '';
  }

  function outreachSentBadge(item, channel) {
    const st = item.touches?.[channel]?.status;
    if (st === 'SENT' || st === 'DONE') return ' <span class="pill pill-green">Sent</span>';
    if (st === 'CANCELLED') return ' <span class="pill pill-red">Cancelled</span>';
    return '';
  }

  function populateOutreachTemplateSelects() {
    const fill = (selId, channel, keepLabel) => {
      const sel = $(selId); if (!sel) return;
      const current = sel.value;
      const opts = state.templates.filter(t => ((t.channels_json && t.channels_json.length) ? t.channels_json : [t.channel]).includes(channel));
      sel.innerHTML = `<option value="">${keepLabel}</option>` + opts.map(t => `<option value="${esc(t.id)}">${esc(t.name)}</option>`).join('');
      if (current && opts.some(t => t.id === current)) sel.value = current;
    };
    fill('outreachEmailTpl', 'EMAIL', 'Built-in default (copy-only)');
    fill('outreachWhatsappTpl', 'WHATSAPP', 'Built-in default (copy-only)');
  }

  function updateOutreachSelectedCount() {
    const el = $('outreachSelectedCount');
    if (el) el.textContent = `${state.outreachSelected.size} selected`;
  }

  function outreachCard(item) {
    const l = item.lead; const m = item.messages || {}; const stopped = item.stop_reason;
    const uid = esc(l.lead_uid);
    const tierPill = l.tier ? `<span class="tier-pill tier-${esc(l.tier)}">${esc(l.tier)}</span> <span class="muted">${l.score ?? ''}</span>` : '<span class="muted">UNSCORED</span>';
    const dis = stopped ? 'disabled' : '';
    const touchBtn = (channel, label) => {
      const st = item.touches?.[channel]?.status;
      const sent = st === 'SENT' || st === 'DONE';
      return `<button class="btn btn-ghost btn-sm" data-oc="mark-sent" data-uid="${uid}" data-channel="${channel}" ${dis}>${sent ? 'Sent — Undo' : label}</button>`;
    };
    const igUrl = l.instagram_url || ''; const liUrl = l.linkedin_url || '';
    return `<div class="outreach-card">
      <div class="inline" style="justify-content:space-between">
        <div>
          <label class="check-inline"><input type="checkbox" data-select="${uid}" ${state.outreachSelected.has(l.lead_uid) ? 'checked' : ''} ${stopped ? 'disabled' : ''} /></label>
          <strong>${esc(l.raw_columns_json?.Name || l.raw_columns_json?.name || l.lead_uid)}</strong> ${tierPill}
          ${l.needs_intervention ? '<span class="flag-intervention">INTERVENTION</span>' : ''}
          <div class="muted mono" style="font-size:12px">${esc(l.normalized_phone || l.raw_phone || '')} · ${esc(l.email || '')} · Owner: ${esc(l.owner || 'Unassigned')}</div>
        </div>
        <div class="inline">
          ${l.demo_url ? `<a class="btn btn-ghost btn-sm" href="${esc(l.demo_url.startsWith('http') ? l.demo_url : 'https://' + l.demo_url)}" target="_blank" rel="noreferrer">Open Demo</a>` : ''}
          ${stopped ? '' : `<button class="btn btn-ghost btn-sm danger-text" data-oc="stop" data-uid="${uid}">Mark STOP / DNC</button>`}
        </div>
      </div>
      ${stopped ? `<div class="lint-warn">Stopped (${esc(stopped)}) — no further touches on any channel. The operator handles this lead personally.</div>` : ''}
      <div class="field" style="margin-top:10px">
        <label>Tailored opening line ${l.opening_line_source ? `<span class="muted">(${esc(l.opening_line_source)})</span>` : ''}</label>
        <textarea data-opening="${uid}" rows="2">${esc(l.opening_line || '')}</textarea>
        <div class="inline" style="margin-top:6px"><button class="btn btn-ghost btn-sm" data-oc="regen" data-uid="${uid}">Regenerate opening line</button>
        ${l.observation ? `<span class="muted" style="font-size:12px">Observation: ${esc(l.observation)}</span>` : ''}</div>
      </div>
      <div class="oc-grid">
        <div class="oc-block"><div class="oc-head">Email (Gmail / Resend)${outreachSentBadge(item, 'EMAIL')}</div>
          <pre class="msg-pre">${esc(m.email?.subject || '')}\n${esc(m.email?.body || '')}</pre>
          <div class="inline"><button class="btn btn-ghost btn-sm" data-oc="copy" data-uid="${uid}" data-channel="EMAIL">Copy</button>
          <button class="btn btn-primary btn-sm" data-oc="send-email" data-uid="${uid}" ${dis}>Send Email</button></div></div>
        <div class="oc-block"><div class="oc-head">WhatsApp (WAHA)${outreachSentBadge(item, 'WHATSAPP')}</div>
          <pre class="msg-pre">${esc(m.whatsapp?.body || '')}</pre>
          <div class="inline"><button class="btn btn-ghost btn-sm" data-oc="copy" data-uid="${uid}" data-channel="WHATSAPP">Copy</button>
          <button class="btn btn-primary btn-sm" data-oc="send-whatsapp" data-uid="${uid}" ${dis}>Send WhatsApp</button></div></div>
        <div class="oc-block"><div class="oc-head">Instagram DM (manual)${outreachSentBadge(item, 'INSTAGRAM')}</div>
          <pre class="msg-pre">${esc(m.instagram?.dm || '')}</pre>
          <div class="inline"><button class="btn btn-ghost btn-sm" data-oc="open-profile" data-uid="${uid}" data-channel="INSTAGRAM" ${igUrl ? '' : 'disabled title="No Instagram_URL imported"'}>Copy DM &amp; Open Profile</button>
          ${touchBtn('INSTAGRAM', 'Mark Sent')}</div>
          ${igUrl ? '' : '<div class="muted" style="font-size:12px;margin-top:4px">No Instagram_URL in import.</div>'}</div>
        <div class="oc-block"><div class="oc-head">LinkedIn Note (manual)${outreachSentBadge(item, 'LINKEDIN')}</div>
          <pre class="msg-pre">${esc(m.linkedin?.note || '')}</pre>
          <div class="inline"><button class="btn btn-ghost btn-sm" data-oc="open-profile" data-uid="${uid}" data-channel="LINKEDIN" ${liUrl ? '' : 'disabled title="No LinkedIn_URL imported"'}>Copy Note &amp; Open Profile</button>
          ${touchBtn('LINKEDIN', 'Mark Sent')}</div>
          ${liUrl ? '' : '<div class="muted" style="font-size:12px;margin-top:4px">No LinkedIn_URL in import.</div>'}</div>
        <div class="oc-block"><div class="oc-head">Cold Call${outreachSentBadge(item, 'CALL')}</div>
          <ol style="margin:4px 0 8px 18px;font-size:12px;line-height:1.7">${(m.call?.script || []).map(s => `<li>${esc(s)}</li>`).join('')}</ol>
          <div class="inline"><select data-call-outcome="${uid}">
            <option value="">Call outcome…</option>
            ${['No Answer', 'Callback', 'Interested', 'Not Interested'].map(o => `<option value="${o}" ${item.touches?.CALL?.outcome === o ? 'selected' : ''}>${o}</option>`).join('')}
          </select><button class="btn btn-ghost btn-sm" data-oc="call-save" data-uid="${uid}">Save Outcome</button></div></div>
      </div>
    </div>`;
  }

  async function sendViaOutreach(channel, uids) {
    const tplId = channel === 'EMAIL' ? $('outreachEmailTpl')?.value : $('outreachWhatsappTpl')?.value;
    if (!tplId) { alert(`Pick a saved ${channel === 'EMAIL' ? 'Email' : 'WhatsApp'} template above first (automated sends need a template; built-in text is copy-only).`); return; }
    await runSend(true, { template_id: tplId, lead_uids: uids });
    await loadOutreach();
  }

  async function loadOutreach() {
    const wrap = $('outreachCards'); if (!wrap) return;
    populateOutreachTemplateSelects();
    const cid = selectedCampaignId();
    if (!cid) { wrap.innerHTML = '<div class="rec muted">Select a campaign in Step 3 (Campaigns &amp; Leads) first.</div>'; return; }
    const params = new URLSearchParams();
    if ($('outreachTier')?.value) params.set('tier', $('outreachTier').value);
    if ($('outreachSearch')?.value.trim()) params.set('q', $('outreachSearch').value.trim());
    if ($('outreachOnlyPending')?.checked) params.set('only_pending', 'true');
    if ($('outreachEmailTpl')?.value) params.set('email_template_id', $('outreachEmailTpl').value);
    if ($('outreachWhatsappTpl')?.value) params.set('whatsapp_template_id', $('outreachWhatsappTpl').value);
    if ($('outreachMinScore')?.value) params.set('min_score', $('outreachMinScore').value);
    if ($('outreachTag')?.value.trim()) params.set('tag', $('outreachTag').value.trim());
    if ($('outreachNiche')?.value.trim()) params.set('niche', $('outreachNiche').value.trim());
    if ($('outreachCity')?.value.trim()) params.set('city', $('outreachCity').value.trim());
    const data = await api(`/campaigns/${encodeURIComponent(cid)}/outreach-queue?${params.toString()}`);
    state.outreachItems = data.items || [];
    const validUids = new Set(state.outreachItems.map(i => i.lead.lead_uid));
    state.outreachSelected = new Set([...state.outreachSelected].filter(u => validUids.has(u)));
    updateOutreachSelectedCount();
    wrap.innerHTML = state.outreachItems.length
      ? state.outreachItems.map(outreachCard).join('')
      : '<div class="rec muted">No leads to show. Import leads in Step 3 — columns Demo_URL, Observation, Instagram_URL and LinkedIn_URL power this queue.</div>';
    wrap.querySelectorAll('[data-select]').forEach(cb => cb.addEventListener('change', () => {
      const u = cb.getAttribute('data-select');
      if (cb.checked) state.outreachSelected.add(u); else state.outreachSelected.delete(u);
      updateOutreachSelectedCount();
    }));
    wrap.querySelectorAll('[data-opening]').forEach(ta => ta.addEventListener('change', async () => {
      const uid = ta.getAttribute('data-opening');
      try { await api(`/leads/${encodeURIComponent(uid)}/outreach/opening-line`, { method:'POST', headers: headers(), body: JSON.stringify({ opening_line: ta.value }) }); }
      catch(e) { alert(e.message); }
    }));
    wrap.querySelectorAll('[data-oc]').forEach(btn => btn.addEventListener('click', async () => {
      const uid = btn.getAttribute('data-uid'); const act = btn.getAttribute('data-oc'); const channel = btn.getAttribute('data-channel');
      const item = state.outreachItems.find(i => i.lead.lead_uid === uid);
      try {
        if (act === 'copy') { await copyTextToClipboard(outreachTextFor(item, channel)); btn.textContent = 'Copied ✓'; setTimeout(() => { btn.textContent = 'Copy'; }, 1500); }
        else if (act === 'open-profile') {
          await copyTextToClipboard(outreachTextFor(item, channel));
          const url = channel === 'INSTAGRAM' ? item.lead.instagram_url : item.lead.linkedin_url;
          if (url) window.open(url.startsWith('http') ? url : 'https://' + url, '_blank');
        } else if (act === 'mark-sent') {
          const st = item.touches?.[channel]?.status;
          const sent = !(st === 'SENT' || st === 'DONE');
          await api(`/leads/${encodeURIComponent(uid)}/outreach/touch`, { method:'POST', headers: headers(), body: JSON.stringify({ channel, sent }) });
          await loadOutreach();
        } else if (act === 'send-email') { await sendViaOutreach('EMAIL', [uid]); }
        else if (act === 'send-whatsapp') { await sendViaOutreach('WHATSAPP', [uid]); }
        else if (act === 'stop') {
          if (!window.confirm('Mark this lead STOP / DO_NOT_CONTACT? All remaining touches on every channel will stop.')) return;
          await api(`/leads/${encodeURIComponent(uid)}/outreach/stop`, { method:'POST', headers: headers(), body: JSON.stringify({}) });
          await loadOutreach(); await loadLeads().catch(() => {}); await refreshAlerts().catch(() => {});
        } else if (act === 'regen') {
          await api(`/leads/${encodeURIComponent(uid)}/outreach/opening-line`, { method:'POST', headers: headers(), body: JSON.stringify({ regenerate: true }) });
          await loadOutreach();
        } else if (act === 'call-save') {
          const sel = btn.closest('.outreach-card')?.querySelector('[data-call-outcome]');
          const outcome = sel?.value || '';
          if (!outcome) { alert('Choose a call outcome first.'); return; }
          await api(`/leads/${encodeURIComponent(uid)}/outreach/touch`, { method:'POST', headers: headers(), body: JSON.stringify({ channel: 'CALL', outcome }) });
          await loadOutreach(); await refreshAlerts().catch(() => {});
        }
      } catch(e) { alert(e.message); }
    }));
  }

  async function loadDemosRegistry() {
    const d = await api('/demos/registry');
    state.registry = d.registry || { version: 1, niches: {} };
    state.demoState = d.demo_state || {};
    renderDemosTab();
  }

  function demoRowHtml(demo) {
    const d = demo || { name: '', url: '', highlight_feature: '', active: true };
    return `<div class="oc-block" data-demo-row><div class="oc-grid">
      <div class="field"><label>Name</label><input data-f="name" value="${esc(d.name || '')}" /></div>
      <div class="field"><label>URL</label><input data-f="url" value="${esc(d.url || '')}" /></div>
      <div class="field"><label>Highlight feature</label><input data-f="highlight_feature" value="${esc(d.highlight_feature || '')}" /></div>
      <label class="check-inline"><input type="checkbox" data-f="active" ${d.active === false ? '' : 'checked'} /> Active in rotation</label>
    </div><button class="btn btn-ghost btn-sm danger-text" data-demo-remove type="button">Remove demo</button></div>`;
  }

  function competitorRowHtml(comp) {
    const c = comp || { city: '', competitor_name: '', website_url: '', rating_or_reviews: '', what_they_have: '', gap_line: '', active: true };
    const field = (f, label, v) => `<div class="field"><label>${label}</label><input data-f="${f}" value="${esc(v || '')}" /></div>`;
    return `<div class="oc-block" data-comp-row><div class="oc-grid">
      ${field('city', 'City', c.city)}${field('competitor_name', 'Competitor name', c.competitor_name)}
      ${field('website_url', 'Website URL', c.website_url)}${field('rating_or_reviews', 'Rating / reviews', c.rating_or_reviews)}
      ${field('what_they_have', 'What they have', c.what_they_have)}${field('gap_line', 'Gap line (pressure angle)', c.gap_line)}
      <label class="check-inline"><input type="checkbox" data-f="active" ${c.active === false ? '' : 'checked'} /> Active</label>
    </div><button class="btn btn-ghost btn-sm danger-text" data-comp-remove type="button">Remove competitor</button></div>`;
  }

  function renderDemosTab() {
    const mount = $('demosRegistryMount'); if (!mount) return;
    const niches = state.registry?.niches || {};
    const dl = $('nicheList');
    if (dl) dl.innerHTML = Object.keys(niches).map(n => `<option value="${esc(n)}"></option>`).join('');
    if (!Object.keys(niches).length) { mount.innerHTML = '<div class="rec muted">Registry is empty — add a niche via Excel import or contact support.</div>'; return; }
    mount.innerHTML = Object.entries(niches).map(([niche, entry]) => `
      <div class="channel-panel" data-niche-card="${esc(niche)}">
        <div class="channel-panel-head">${esc(entry.label || niche)} (${esc(niche)}) · last used demo index: ${state.demoState?.[niche] ?? '—'}</div>
        <h4 style="margin:8px 0 6px">Live demos (alternated per lead)</h4>
        <div data-demos-for="${esc(niche)}">${(entry.demos || []).map(demoRowHtml).join('') || '<div class="muted">No demos yet.</div>'}</div>
        <button class="btn btn-ghost btn-sm" data-add-demo="${esc(niche)}" type="button">+ Add demo</button>
        <h4 style="margin:14px 0 6px">Competitors</h4>
        <div data-comps-for="${esc(niche)}">${(entry.competitors || []).map(competitorRowHtml).join('') || '<div class="muted">No competitors yet.</div>'}</div>
        <button class="btn btn-ghost btn-sm" data-add-comp="${esc(niche)}" type="button">+ Add competitor</button>
      </div>`).join('');
  }

  function collectDemosRegistryFromDom() {
    const niches = {};
    document.querySelectorAll('[data-niche-card]').forEach(card => {
      const niche = card.getAttribute('data-niche-card');
      const demos = [];
      card.querySelectorAll('[data-demo-row]').forEach(row => {
        const get = (f) => row.querySelector(`[data-f="${f}"]`);
        demos.push({ name: get('name')?.value.trim() || '', url: get('url')?.value.trim() || '',
                     highlight_feature: get('highlight_feature')?.value.trim() || '',
                     active: Boolean(get('active')?.checked) });
      });
      const competitors = [];
      card.querySelectorAll('[data-comp-row]').forEach(row => {
        const get = (f) => row.querySelector(`[data-f="${f}"]`);
        competitors.push({ city: get('city')?.value.trim() || '', competitor_name: get('competitor_name')?.value.trim() || '',
                           website_url: get('website_url')?.value.trim() || '', rating_or_reviews: get('rating_or_reviews')?.value.trim() || '',
                           what_they_have: get('what_they_have')?.value.trim() || '', gap_line: get('gap_line')?.value.trim() || '',
                           active: Boolean(get('active')?.checked) });
      });
      niches[niche] = { label: niche, demos: demos.filter(d => d.name || d.url), competitors: competitors.filter(cn => cn.competitor_name) };
    });
    return { version: 1, niches };
  }

  async function refreshAlerts() {
    const el = $('alertBanner'); if (!el) return;
    try {
      const alerts = await api('/alerts?status=OPEN&limit=20');
      state.alerts = alerts;
      if (!alerts.length) { el.hidden = true; el.innerHTML = ''; return; }
      el.hidden = false;
      el.innerHTML = `<strong>${alerts.length} open alert(s)</strong> — ${esc(alerts[0].title)}${alerts.length > 1 ? ` (+${alerts.length - 1} more)` : ''} <button type="button" class="mini-btn" id="alertBannerBtn">Review leads</button>`;
      $('alertBannerBtn')?.addEventListener('click', () => {
        const f = $('filterIntervention'); if (f) f.checked = true;
        loadLeads().catch(console.error);
        $('step-3')?.scrollIntoView({ behavior: 'smooth' });
      });
    } catch(e) { el.hidden = true; }
  }

  async function loadLeads() {
    const cid = selectedCampaignId(); const body = $('leadsBody');
    if (!cid) { body.innerHTML = '<tr><td colspan="8" class="muted">Select a campaign.</td></tr>'; return; }
    const params = new URLSearchParams();
    params.set('sort', 'priority');  // needs-intervention + highest score first
    if ($('statusFilter')?.value) params.set('status_color', $('statusFilter').value);
    if ($('tierFilter')?.value) params.set('tier', $('tierFilter').value);
    if ($('ownerFilter')?.value) params.set('owner', $('ownerFilter').value);
    if ($('filterIntervention')?.checked) params.set('needs_intervention', 'true');
    if ($('leadMinScore')?.value) params.set('min_score', $('leadMinScore').value);
    if ($('leadTag')?.value.trim()) params.set('tag', $('leadTag').value.trim());
    if ($('leadNiche')?.value.trim()) params.set('niche', $('leadNiche').value.trim());
    if ($('leadCity')?.value.trim()) params.set('city', $('leadCity').value.trim());
    const leads = await api(`/campaigns/${encodeURIComponent(cid)}/leads?${params.toString()}`);
    state.leads = leads;
    if (!leads.length) { body.innerHTML = '<tr><td colspan="8" class="muted">No leads found.</td></tr>'; return; }
    const tierClass = (t) => ({ HOT: 'tier-HOT', WARM: 'tier-WARM', COLD: 'tier-COLD', DO_NOT_CONTACT: 'tier-DO_NOT_CONTACT' }[t] || 'tier-COLD');
    body.innerHTML = leads.map(l => {
      const cols = l.raw_columns_json || {};
      const name = cols.Name || cols.name || cols.full_name || cols.company || cols.Company || '(no name)';
      const pillClass = l.status_color === 'GREEN' ? 'pill-green' : l.status_color === 'YELLOW' ? 'pill-yellow' : l.status_color === 'RED' ? 'pill-red' : 'pill-none';
      const statusLabel = l.status_color === 'NONE' ? 'None' : l.status_color;
      const last = l.last_event_at ? new Date(l.last_event_at).toLocaleString() : '—';
      const ownerOpts = ['Unassigned', 'Tamesh', 'Pratham'].map(o => `<option value="${o}" ${l.owner === o ? 'selected' : ''}>${o}</option>`).join('');
      const tierCell = l.tier
        ? `<span class="tier-pill ${tierClass(l.tier)}">${esc(l.tier)}</span> <span class="muted">${l.score ?? ''}</span>`
        : '<span class="muted">UNSCORED</span>';
      const flag = l.needs_intervention ? '<span class="flag-intervention">INTERVENTION</span>' : '';
      const takeoverBtn = l.needs_intervention
        ? `<button class="mini-btn" data-takeover="${esc(l.lead_uid)}">Take Over</button>` : '';
      return `<tr>
        <td>${esc(name)}${flag}</td>
        <td class="mono">${esc(l.normalized_phone || l.raw_phone || '')}</td>
        <td>${tierCell}</td>
        <td><select class="owner-select" data-owner-lead="${esc(l.lead_uid)}">${ownerOpts}</select></td>
        <td><span class="pill ${pillClass}">${esc(statusLabel)}</span></td>
        <td><span class="lock ${l.human_lock ? 'on':''}">${l.human_lock ? 'Locked' : 'Open'}</span></td>
        <td class="muted">${esc(last)}</td>
        <td><button class="mini-btn ${l.human_lock ? '' : 'danger'}" data-lock="${esc(l.lead_uid)}" data-next="${l.human_lock ? '0':'1'}">${l.human_lock ? 'Unlock' : 'Lock'}</button> ${takeoverBtn}</td>
      </tr>`;
    }).join('');
    body.querySelectorAll('[data-lock]').forEach(btn => btn.addEventListener('click', async () => {
      const uid = btn.getAttribute('data-lock'); const next = btn.getAttribute('data-next') === '1';
      try { await api(`/leads/${encodeURIComponent(uid)}/lock`, { method:'PATCH', headers: headers(), body: JSON.stringify({ human_lock: next, status_color: next ? 'RED' : 'NONE' }) }); await loadLeads(); await refreshReport(); }
      catch(e){ alert(e.message); }
    }));
    body.querySelectorAll('[data-owner-lead]').forEach(sel => sel.addEventListener('change', async () => {
      const uid = sel.getAttribute('data-owner-lead');
      try { await api(`/leads/${encodeURIComponent(uid)}/owner`, { method:'PATCH', headers: headers(), body: JSON.stringify({ owner: sel.value }) }); }
      catch(e){ alert(e.message); await loadLeads(); }
    }));
    body.querySelectorAll('[data-takeover]').forEach(btn => btn.addEventListener('click', async () => {
      const uid = btn.getAttribute('data-takeover');
      const row = btn.closest('tr');
      const owner = row?.querySelector('[data-owner-lead]')?.value || 'Unassigned';
      if (owner === 'Unassigned') { alert('Pick Tamesh or Pratham in the Owner column first, then Take Over.'); return; }
      if (!window.confirm(`Take over this lead as ${owner}? Automated follow-ups pause for this lead.`)) return;
      try {
        await api(`/leads/${encodeURIComponent(uid)}/takeover`, { method:'POST', headers: headers(), body: JSON.stringify({ owner }) });
        await loadLeads(); await refreshAlerts(); await refreshReport();
      } catch(e){ alert(e.message); }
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
        : e.event_type==='DRY_RUN'||e.event_type==='MOCK_SENT'||e.event_type==='SKIPPED_OPT_OUT' ? 'pill-yellow' : 'pill-none';
      return `<tr><td class="muted">${esc(t)}</td><td><span class="pill ${cls}">${esc(e.event_type)}</span></td><td class="mono">${esc(e.channel||'—')}</td><td class="mono muted">${esc((e.lead_id||'').slice(0,8))}</td></tr>`;
    }).join('');
  }

  async function refreshAll() { await Promise.all([refreshPreflight(), refreshTracking(), refreshReport(), loadLeads(), loadEvents()]); }

  // --- Admin / Plans ---
  async function fetchTimeout(url, opts = {}, ms = 5000) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), ms);
    try { return await fetch(url, { ...opts, signal: ctrl.signal }); }
    finally { clearTimeout(timer); }
  }

  async function loadHub() {
    try {
      const res = await fetchTimeout('/api/admin/hub', { credentials: 'same-origin', headers: headers(false) });
      const data = await res.json().catch(()=> ({}));
      if (!res.ok) { showHubError(data.detail || `Unable to load Admin Hub (HTTP ${res.status}).`); return; }
      renderHubGroup('erster_mond', data.groups?.erster_mond || []);
      renderHubGroup('personal', data.groups?.personal || []);
      renderHubGroup('clients', data.groups?.clients || []);
    } catch (e) {
      showHubError(e.name === 'AbortError' ? 'Admin Hub request timed out. Is the API server running?' : 'Unable to load Admin Hub.');
    }
  }

  function showHubError(message) {
    ['erster_mond','personal','clients'].forEach(k => { const el = $('hub-'+k); if (el) el.innerHTML = `<tr><td colspan="6" class="muted">${esc(message)}</td></tr>`; });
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

  // --- Module 1: manual testing sandbox ---
  let _testContacts = [];
  let _testSelected = new Set();
  function _normContact(c, idx=0) {
    if (Array.isArray(c)) return { id: String(idx), name: c[1] || '', phone: c[0] || '', email: c[2] || '' };
    return { id: String(c.id || idx), name: c.name || '', phone: c.phone || '', email: c.email || '' };
  }
  function _contactLabel(c){ return c.name || c.phone || c.email || 'Contact'; }
  function _updateTestSendBtn() {
    const n = _testSelected.size;
    const b = $('testLiveBtn'); if (b) b.textContent = `Send Test to ${n} selected`;
    const c = $('testSelectedCount'); if (c) c.textContent = `${n} selected`;
  }
  function _renderTestContacts() {
    const box = $('testContactsList'); if (!box) return;
    if (!_testContacts.length) { box.innerHTML = '<div class="muted tiny">No test contacts yet. Add one above.</div>'; _updateTestSendBtn(); return; }
    box.innerHTML = _testContacts.map(c => {
      const checked = _testSelected.has(c.id) ? 'checked' : '';
      const badges = [c.phone ? '<span class="ch-badge phone">Phone</span>' : '', c.email ? '<span class="ch-badge email">Email</span>' : ''].join('');
      return `<label class="test-contact-row">
        <input type="checkbox" class="tc-sel" data-id="${esc(c.id)}" ${checked} />
        <span class="tc-name">${esc(_contactLabel(c))}</span>
        <span class="tc-meta mono">${esc(c.phone || '')}${c.phone && c.email ? ' ? ' : ''}${esc(c.email || '')}</span>
        <span class="tc-badges">${badges}</span>
        <button type="button" class="tc-del" data-del="${esc(c.id)}" title="Remove">?</button>
      </label>`;
    }).join('');
    box.querySelectorAll('.tc-sel').forEach(cb => cb.addEventListener('change', () => {
      if (cb.checked) _testSelected.add(cb.dataset.id); else _testSelected.delete(cb.dataset.id);
      _updateTestSendBtn();
    }));
    box.querySelectorAll('.tc-del').forEach(btn => btn.addEventListener('click', async (e) => {
      e.preventDefault();
      const id = btn.dataset.del;
      try { await api(`/api/test/allowlist/${encodeURIComponent(id)}`, { method:'DELETE', headers: headers() }); _testSelected.delete(id); await loadTestAllowlist(); }
      catch (err) { showBox('testResult', err.message, 'err'); }
    }));
    const all = $('testSelectAll'); if (all) all.checked = _testContacts.length > 0 && _testSelected.size === _testContacts.length;
    _updateTestSendBtn();
  }
  async function loadTestAllowlist() {
    const data = await api('/test/allowlist', { headers: headers(false) });
    _testContacts = (data.contacts || []).map(_normContact);
    const valid = new Set(_testContacts.map(c => c.id));
    _testSelected = new Set([..._testSelected].filter(id => valid.has(id)));
    if (_testSelected.size === 0) _testContacts.forEach(c => _testSelected.add(c.id)); // default select all
    $('allowlistCount').textContent = `${_testContacts.length} contact${_testContacts.length===1?'':'s'}`;
    const opts = _testContacts.map(c => `<option value="${esc(c.id)}">${esc(_contactLabel(c))}${c.phone ? ' ? '+esc(c.phone) : ''}${c.email ? ' ? '+esc(c.email) : ''}</option>`).join('');
    const tplSel = $('tplTestContact'); if (tplSel) tplSel.innerHTML = opts || '<option value="">No contacts</option>';
    _renderTestContacts();
    return data;
  }
  async function addTestContact() {
    const name = $('testName')?.value.trim() || '';
    const rawPhone = $('testPhone')?.value.trim() || '';
    const cc = countryCodeFor('testCountryCode');
    const phone = rawPhone ? (rawPhone.startsWith('+') ? rawPhone : (cc + rawPhone.replace(/\D/g,''))) : '';
    const email = $('testEmail')?.value.trim() || '';
    if (!name && !phone && !email) { showBox('testResult', 'Enter a name, phone or email.', 'err'); return; }
    const contacts = _testContacts.map(c => ({ name:c.name, phone:c.phone, email:c.email }));
    contacts.push({ name, phone, email });
    try {
      const data = await api('/test/allowlist', { method:'PUT', headers: headers(), body: JSON.stringify({ contacts }) });
      $('testName').value = ''; $('testPhone').value = ''; $('testEmail').value = '';
      $('allowlistMsg').textContent = `Saved ${data.contacts.length} contact(s).`;
      _testSelected = new Set((data.contacts || []).map(c => String(c.id)));
      await loadTestAllowlist();
      showBox('testResult', 'Contact added. Select contacts and run a dry-run test.', 'ok');
    } catch (e) { $('allowlistMsg').textContent = e.message; showBox('testResult', e.message, 'err'); }
  }
  async function saveTestAllowlist() { return addTestContact(); } // compat
  async function runTestSend(live) {
    const ids = [..._testSelected];
    const hint = $('testSendHint');
    if (!ids.length) {
      if (hint) { hint.textContent = 'Blocked: select at least one allowlisted test contact.'; hint.className = 'text-bad'; }
      showBox('testResult', 'Select at least one test contact.', 'err');
      return;
    }
    const channel = $('testChannel').value;
    const channels = channel === 'BOTH' ? ['WHATSAPP', 'EMAIL'] : [channel];
    const confirmed = !!$('testConfirm')?.checked;
    if (live && !confirmed) {
      const msg = 'Live send blocked: tick "I confirm this live test send..." first. Use Dry Run to simulate without sending.';
      if (hint) { hint.textContent = msg; hint.className = 'text-bad'; }
      showBox('testResult', msg, 'err');
      return;
    }
    const confirm = live && confirmed;
    if (hint) { hint.textContent = confirm ? 'Sending live test...' : 'Running dry run (no network send)...'; hint.className = 'muted'; }
    const outputs = [];
    for (const id of ids) {
      const c = _testContacts.find(x => x.id === id); if (!c) continue;
      for (const ch of channels) {
        const body = {
          recipient_ids: [id], name: c.name, phone: c.phone || '', email: c.email || '',
          channel: ch, message: $('testMessage').value.trim() || 'Hi [Name], this is a test from Erster Mond.',
          dry_run: !confirm, confirm,
        };
        try {
          const r = await api('/test/send', { method:'POST', headers: headers(), body: JSON.stringify(body) });
          const row = r.results ? r.results[0] : r;
          outputs.push({ contact: _contactLabel(c), channel: ch, status: row?.status || r.status, event_type: row?.event_type || r.event_type, dry_run_effective: row?.dry_run_effective ?? r.dry_run_effective, error_reason: row?.error_reason || r.error_reason || row?.detail || null });
        } catch (e) { outputs.push({ contact: _contactLabel(c), channel: ch, status:'ERROR', error_reason: formatApiError(e) }); }
      }
    }
    const sent = outputs.filter(o => ['SENT','DELIVERED','MOCK_SENT'].includes(String(o.status||o.event_type||'').toUpperCase())).length;
    const dry = outputs.filter(o => o.dry_run_effective || String(o.status||'').toUpperCase()==='DRY_RUN').length;
    const failed = outputs.filter(o => ['FAILED','ERROR'].includes(String(o.status||'').toUpperCase())).length;
    const skipped = outputs.filter(o => { const s = String(o.status||'').toUpperCase(); return s.includes('SKIP') || s.includes('INVALID') || s.includes('BLOCK'); }).length;
    const summary = `Completed: ${sent} sent, ${dry} dry-run, ${skipped} skipped, ${failed} failed (view details).`;
    const lines = outputs.map(o => `${o.contact} [${o.channel}] -> ${o.status || o.event_type || 'UNKNOWN'}${o.error_reason ? ` | ${o.error_reason}` : ''}`);
    const detail = outputs.length === 1 ? outputs[0] : { count: outputs.length, results: outputs };
    if (hint) {
      hint.textContent = failed ? `${summary} ${lines[0] || ''}`.trim() : summary;
      hint.className = failed ? 'text-bad' : (sent ? 'text-good' : 'muted');
    }
    showBox('testResult', summary + "\n" + lines.join("\n") + "\n\n" + JSON.stringify(detail, null, 2), failed ? 'err' : 'ok');
  }
  // --- Module 3: Forms & Progress Tracker ---
  async function loadTrackers() {
    const data = await api('/trackers', { headers: headers(false) });
    const rows = data.trackers || [];
    const tbody = $('trackersBody');
    if (!tbody) return;
    tbody.innerHTML = rows.length ? rows.map(t => {
      const contact = [esc(t.normalized_phone || t.phone || ''), esc(t.email || '')].filter(Boolean).join(' / ');
      const statusOpts = ['PENDING','CLAIMED_SUBMITTED','VERIFIED','MISSED','BOOKED','OPTED_OUT']
        .map(s => `<option value="${s}"${s === t.status ? ' selected' : ''}>${s}</option>`).join('');
      return `<tr data-tracker-id="${esc(t.id)}">
        <td><strong>${esc(t.name)}</strong>${t.appointment_at ? `<div class="muted mono" style="font-size:11px">${esc(t.appointment_at)}</div>` : ''}</td>
        <td class="muted">${contact}</td>
        <td>${esc(t.owner)}</td>
        <td><select class="tr-status" style="min-width:150px">${statusOpts}</select></td>
        <td class="muted">${esc(t.notes || '')}</td>
        <td class="inline">
          <button class="mini-btn tr-save" type="button">Save</button>
          <a class="mini-btn" href="/trackers/${encodeURIComponent(t.id)}/calendar.ics" download>.ics</a>
          <button class="mini-btn tr-stop" type="button">STOP</button>
        </td></tr>`;
    }).join('') : '<tr><td colspan="6" class="muted">No trackers yet.</td></tr>';
    return data;
  }

  async function createTracker() {
    const appointment = $('trAppointment').value;
    const payload = {
      name: $('trName').value.trim(), phone: $('trPhone').value.trim(), email: $('trEmail').value.trim(),
      owner: $('trOwner').value, status: $('trStatus').value, notes: $('trNotes').value.trim(),
      reminder_channel: $('trReminderChannel').value,
      appointment_at: appointment ? new Date(appointment).toISOString() : null,
    };
    if (!payload.name) { showBox('trackersResult', 'Name is required.', 'err'); return; }
    const data = await api('/trackers', { method: 'POST', headers: headers(), body: JSON.stringify(payload) });
    ['trName','trPhone','trEmail','trNotes','trAppointment'].forEach(id => { if ($(id)) $(id).value = ''; });
    showBox('trackersResult', JSON.stringify(data.tracker, null, 2), 'ok');
    await loadTrackers();
  }

  async function updateTrackerStatus(tr, btn) {
    const status = tr.querySelector('.tr-status').value;
    const notes = tr.querySelector('.tr-status').closest('tr').children[4]?.textContent?.trim() || '';
    const id = tr.dataset.trackerId;
    const data = await api(`/trackers/${encodeURIComponent(id)}/status`, {
      method: 'POST', headers: headers(), body: JSON.stringify({ status, notes, actor: 'operator' })
    });
    showBox('trackersResult', JSON.stringify(data.tracker, null, 2), 'ok');
    await loadTrackers();
  }

  async function stopTracker(tr) {
    const data = await api(`/trackers/${encodeURIComponent(tr.dataset.trackerId)}/stop`, { method: 'POST', headers: headers(false) });
    showBox('trackersResult', JSON.stringify(data, null, 2), 'ok');
    await loadTrackers();
  }

  async function runTrackerReminders(live) {
    const ids = Array.from(document.querySelectorAll('#trackersBody tr[data-tracker-id]')).map(r => r.dataset.trackerId);
    if (!ids.length) { showBox('trackersResult', 'No trackers to remind.', 'err'); return; }
    const confirm = live && $('trReminderConfirm').checked;
    const data = await api('/trackers/reminders', {
      method: 'POST', headers: headers(), body: JSON.stringify({ tracker_ids: ids, dry_run: !confirm, confirm })
    });
    showBox('trackersResult', JSON.stringify(data, null, 2), 'ok');
    if (data.job_id) pollTrackerJob(data.job_id);
  }

  async function pollTrackerJob(jobId) {
    for (let i = 0; i < 180; i++) {
      await new Promise(r => setTimeout(r, 2000));
      try {
        const job = await api(`/trackers/jobs/${encodeURIComponent(jobId)}`, { headers: headers(false) });
        const wait = job.waiting ? ` · waiting ${job.next_delay_sec}s` : '';
        showBox('trackersResult', `Reminder job ${job.status}${wait}\n` + JSON.stringify(job.result || job.error || '', null, 2), 'ok');
        if (job.status !== 'running') break;
      } catch (e) { showBox('trackersResult', e.message, 'err'); break; }
    }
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

  // --- Quick Single Send + HTML composer helpers ---
  let _signatureSnippets = null;
  async function getSignatureSnippets() {
    if (!_signatureSnippets) _signatureSnippets = await api('/templates/signature');
    return _signatureSnippets;
  }
  function renderPreviewFrame(id, html) {
    const frame = $(id); if (!frame) return;
    if (html) {
      frame.srcdoc = html;
      frame.hidden = false;
    } else {
      // Avoid about:blank/srcdoc-churn noise; sandbox remains strict.
      frame.hidden = true;
      frame.removeAttribute('srcdoc');
    }
  }
  function renderInlineImages() {
    const el = $('tplInlineImageList'); if (!el) return;
    const imgs = state.inlineImages || [];
    el.innerHTML = imgs.length
      ? imgs.map(img => `<div>• ${esc(img.filename || img.cid)} (<code>cid:${esc(img.cid)}</code>)</div>`).join('')
      : 'No inline images yet. Save the template first, then upload PNG/JPG/WEBP images (max 5 MB).';
  }
  async function uploadInlineImages() {
    const input = $('tplInlineImages'); const files = Array.from(input?.files || []);
    if (!files.length) return;
    const tid = state.editingTemplateId;
    if (!tid) { input.value = ''; showBox('previewResult', 'Save the template first, then upload inline images.', 'err'); return; }
    const warnings = [];
    for (const f of files) {
      const fd = new FormData(); fd.append('file', f);
      const res = await fetch(`/templates/${encodeURIComponent(tid)}/images`, { method: 'POST', headers: headers(false), body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Upload failed for ${f.name}`);
      state.inlineImages.push(data.image);
      (data.warnings || []).forEach(w => warnings.push(w));
    }
    input.value = ''; renderInlineImages();
    showBox('previewResult', `Inline image(s) uploaded${warnings.length ? ' — ' + warnings.join(' ') : ''}. Reference them as <img src="cid:..."> in HTML source.`, warnings.length ? '' : 'ok');
  }
  async function insertColdTouch() {
    const snip = await getSignatureSnippets();
    const ta = $('tplHtmlBody'); if (!ta) return;
    ta.value = (ta.value.trim() ? ta.value.rstrip() + '\n' : '') + (snip.cold_touch_html || '');
    // Cold Touch #1 is already a compact single-link signature; avoid appending the full signature too.
    if ($('tplIncludeSignature')) $('tplIncludeSignature').checked = false;
    scheduleLint();
  }
  async function sendTemplateTest() {
    const tid = state.editingTemplateId;
    if (!tid) { showBox('previewResult', 'Save the template before sending a test.', 'err'); return; }
    if (!_testContacts.length) await loadTestAllowlist();
    const id = $('tplTestContact')?.value || '';
    const c = _testContacts.find(x => String(x.id) === String(id)) || _testContacts[0];
    if (!c) { showBox('previewResult', 'Save at least one allowlisted test contact in Module 1 ? Testing first.', 'err'); return; }
    const templateChannels = Array.from(document.querySelectorAll('#step-2 .ch:checked')).map(x => x.value);
    const channel = $('tplTestChannel')?.value || (templateChannels.includes('EMAIL') ? 'EMAIL' : (templateChannels[0] || 'EMAIL'));
    const confirm = Boolean($('tplTestConfirm')?.checked);
    const email = channel === 'EMAIL' ? ($('tplTestEmail')?.value.trim() || c.email || '') : (c.email || '');
    const r = await api('/test/send', { method: 'POST', headers: headers(), body: JSON.stringify({
      recipient_ids: [c.id], name: c.name, phone: c.phone || '', email, channel, template_id: tid, confirm, dry_run: !confirm,
    }) });
    const row = r.results ? r.results[0] : r;
    showBox('previewResult', `Send Test to Myself (${channel}${(row?.dry_run_effective ?? r.dry_run_effective) ? ' ? dry run' : ' ? live'}): ${row?.status || row?.event_type || r.status || 'done'}\nSubject: ${row?.subject || r.subject || ''}\n\n${row?.body || r.body || ''}`, 'ok');
  }
  function quickPayload() {
    return {
      name: $('qsName')?.value.trim() || '',
      channel: $('qsChannel')?.value || 'EMAIL',
      country_code: $('qsCountryCode')?.value.trim() || '+91',
      phone: $('qsPhone')?.value.trim() || '',
      email: $('qsEmail')?.value.trim() || null,
      niche: $('qsNiche')?.value.trim() || null,
      demo_url: $('qsDemoUrl')?.value.trim() || null,
      template_id: $('qsTemplate')?.value || null,
      subject: $('qsSubject')?.value.trim() || null,
      body: $('qsBody')?.value || null,
      html_body: $('qsHtmlBody')?.value.trim() ? $('qsHtmlBody').value : null,
      include_signature: Boolean($('qsIncludeSignature')?.checked),
    };
  }
  function renderQuickPreview(data) {
    const lines = [
      `Channel: ${data.channel}`, `Niche: ${data.niche}`,
      `Demo: ${data.demo_name || '—'} ${data.demo_url || ''}`,
      `Validation: phone ${data.valid_phone ? 'OK' : (data.phone_error || 'missing')} · email ${data.valid_email ? 'OK (' + data.normalized_email + ')' : 'missing'}`,
      data.suppressed ? 'SUPPRESSED: recipient is on the opt-out list' : 'Suppression: clear',
      data.quiet_hours ? `Quiet hours now (${data.local_time_ist} IST)` : `Outside quiet hours (${data.local_time_ist} IST)`,
      data.live_blocked ? `Live blocked: ${(data.blocking_reasons || []).join('; ')}` : 'Live preflight: clear',
      data.unresolved?.length ? `Unresolved placeholders: ${data.unresolved.join(', ')}` : '',
      '', data.subject ? `Subject: ${data.subject}` : '', '', data.body || '',
    ].filter(Boolean);
    showBox('qsPreviewText', lines.join('\n'), data.live_blocked ? 'err' : 'ok');
    renderPreviewFrame('qsPreviewFrame', data.html || '');
  }
  async function loadQuickSend() {
    const sel = $('qsTemplate'); if (!sel) return;
    let items = state.templates;
    if (!items.length) { try { items = await api('/templates'); state.templates = items; } catch { items = []; } }
    const current = sel.value;
    sel.innerHTML = '<option value="">One-off message</option>' + (items || []).filter(t => !t.deleted_at).map(t =>
      `<option value="${esc(t.id)}">${esc(t.name)} · ${esc((t.channel || 'EMAIL').toUpperCase())}${t.niche ? ' · ' + esc(t.niche) : ''}</option>`).join('');
    if (current) sel.value = current;
  }
  async function previewQuickSend() {
    const data = await api('/api/outreach/quick-send/preview', { method: 'POST', headers: headers(), body: JSON.stringify(quickPayload()) });
    renderQuickPreview(data); return data;
  }
  async function runQuickSend(live) {
    const payload = quickPayload();
    const confirm = live && Boolean($('qsConfirm')?.checked);
    payload.dry_run = !confirm; payload.confirm = confirm; payload.force = Boolean($('qsForce')?.checked);
    if (live && !confirm) showBox('qsResult', 'Live send needs the "Confirm live send" checkbox — running as Dry Run instead.', '');
    const r = await api('/api/outreach/quick-send', { method: 'POST', headers: headers(), body: JSON.stringify(payload) });
    const meta = `Quick send (${r.channel}) · ${r.dry_run_effective ? 'DRY RUN' : 'LIVE'} · campaign ${r.campaign_id} · lead ${r.lead_uid}${r.lead_updated ? ' (updated existing lead)' : ''}${r.demo_url ? '\nDemo: ' + r.demo_url : ''}`;
    showBox('qsResult', `${meta}\n\n${fmtSendResult(r.dispatch)}`, 'ok');
  }

  function bind() {
    document.querySelectorAll('.nav-item[data-view]').forEach(btn => btn.addEventListener('click', () => {
      switchView(btn.dataset.view);
      if (['analytics','overview','roadmap'].includes(btn.dataset.view)) refreshAll().catch(console.error);
    }));
    document.querySelectorAll('.nav-group-label[data-nav-jump]').forEach(btn => btn.addEventListener('click', () => {
      const view = btn.dataset.navJump; if (view) { switchView(view); if (['analytics','overview','roadmap'].includes(view)) refreshAll().catch(console.error); }
    }));
    $('modeBasic').addEventListener('click', () => setMode('basic'));
    $('modeAdvanced').addEventListener('click', () => setMode('advanced'));
    $('modeExpert')?.addEventListener('click', () => setMode('expert'));
    const plansBtn = $('plansBtn'); if (plansBtn) plansBtn.addEventListener('click', () => { switchView('plans'); calcPrice().catch(()=>{}); });
    document.querySelectorAll('.admin-tab').forEach(btn => btn.addEventListener('click', ()=> setAdminTab(btn.dataset.adminTab)));
    const refreshHub = $('refreshHub'); if (refreshHub) refreshHub.addEventListener('click', ()=> loadHub());
    $('addTestContactBtn')?.addEventListener('click', addTestContact);
    $('testSelectAll')?.addEventListener('change', (e) => { _testContacts.forEach(c => e.target.checked ? _testSelected.add(c.id) : _testSelected.delete(c.id)); _renderTestContacts(); });
    const testDryBtn = $('testDryRunBtn'); if (testDryBtn) testDryBtn.addEventListener('click', () => runTestSend(false).catch(e=>showBox('testResult', e.message, 'err')));
    const testLiveBtn = $('testLiveBtn'); if (testLiveBtn) testLiveBtn.addEventListener('click', () => runTestSend(true).catch(e=>showBox('testResult', e.message, 'err')));
    const trCreateBtn = $('trCreateBtn'); if (trCreateBtn) trCreateBtn.addEventListener('click', () => createTracker().catch(e=>showBox('trackersResult', e.message, 'err')));
    const trReload = $('trackersReloadBtn'); if (trReload) trReload.addEventListener('click', () => loadTrackers().catch(e=>showBox('trackersResult', e.message, 'err')));
    const trExport = $('trackersExportBtn'); if (trExport) trExport.addEventListener('click', async () => {
      try {
        const res = await fetch('/trackers/export.csv', { headers: headers(false) });
        if (!res.ok) throw new Error(`Export failed (${res.status})`);
        const a = document.createElement('a'); a.href = URL.createObjectURL(await res.blob());
        a.download = 'labha-trackers.csv'; a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      } catch (e) { showBox('trackersResult', e.message, 'err'); }
    });
    const trDry = $('trReminderDryBtn'); if (trDry) trDry.addEventListener('click', () => runTrackerReminders(false).catch(e=>showBox('trackersResult', e.message, 'err')));
    const trLive = $('trReminderLiveBtn'); if (trLive) trLive.addEventListener('click', () => runTrackerReminders(true).catch(e=>showBox('trackersResult', e.message, 'err')));
    const trBody = $('trackersBody'); if (trBody) trBody.addEventListener('click', (ev) => {
      const tr = ev.target.closest('tr[data-tracker-id]'); if (!tr) return;
      if (ev.target.closest('.tr-save')) updateTrackerStatus(tr, ev.target).catch(e=>showBox('trackersResult', e.message, 'err'));
      if (ev.target.closest('.tr-stop')) stopTracker(tr).catch(e=>showBox('trackersResult', e.message, 'err'));
    });
    const calcPriceBtn = $('calcPrice'); if (calcPriceBtn) calcPriceBtn.addEventListener('click', ()=> calcPrice());
    const checkoutStub = $('checkoutStub'); if (checkoutStub) checkoutStub.addEventListener('click', ()=> { $('priceMsg').className='result-box ok'; $('priceMsg').textContent='Self-serve checkout is ready to connect (Razorpay/UPI). For now, contact Erster Mond to activate this setup.'; });

    $('refreshTenants').addEventListener('click', () => loadTenants().catch(e=>showBox('importResult',e.message,'err')));
    $('newCampaignBtn').addEventListener('click', () => { const r=$('newCampaignRow'); r.style.display = r.style.display==='none' ? 'block':'none'; });
    $('createCampaign').addEventListener('click', () => createCampaign().catch(e=>showBox('importResult',e.message,'err')));
    $('qcCreateCampaign')?.addEventListener('click', async () => {
      try {
        const tenant = selectedTenantId(); if (!tenant) { alert('Select a tenant first.'); return; }
        const name = ($('qcCampaignName')?.value || '').trim() || 'Untitled Campaign';
        const channel = $('qcCampaignChannel')?.value || 'WHATSAPP';
        const campaign_type = $('qcCampaignType')?.value || 'OUTREACH';
        const default_country_code = countryCodeFor('qcCampaignCountry') || '+91';
        const c = await api('/campaigns', {method:'POST', headers: headers(), body: JSON.stringify({tenant_id: tenant, name, channel, campaign_type, default_country_code, status:'DRAFT'})});
        if ($('qcCampaignName')) $('qcCampaignName').value = '';
        await loadCampaigns();
        if (c?.id && $('campaignSelect')) { $('campaignSelect').value = c.id; $('campaignSelect').dispatchEvent(new Event('change')); }
        const msg = `Created campaign: ${name} (${campaign_type})`;
        if ($('qcCampaignMsg')) $('qcCampaignMsg').textContent = msg;
        showBox('importResult', msg, 'ok');
      } catch(e) { if ($('qcCampaignMsg')) $('qcCampaignMsg').textContent = formatApiError(e); showBox('importResult', formatApiError(e), 'err'); }
    });
    $('editCampaignBtn')?.addEventListener('click', async () => {
      const id = selectedCampaignId(); const c = (state.campaigns||[]).find(x=>x.id===id); if(!c) return alert('Select a campaign first.');
      const name = prompt('Campaign name:', c.name||''); if(name===null) return;
      const type = prompt('Type (OUTREACH/SUPPORT/FEEDBACK/FOLLOW_UP/CUSTOM):', c.campaign_type||'OUTREACH'); if(type===null) return;
      const desc = prompt('Description (optional):', c.description||''); if(desc===null) return;
      const cc = prompt('Default country code (e.g. +91, +1, +44):', c.default_country_code||'+91'); if(cc===null) return;
      await api(`/campaigns/${encodeURIComponent(id)}`, {method:'PATCH', headers: headers(), body: JSON.stringify({name:name.trim()||c.name, campaign_type:(type||'OUTREACH').toUpperCase(), description:desc, default_country_code:(cc||'+91').trim()})});
      await loadCampaigns();
    });
    $('pauseCampaignBtn')?.addEventListener('click', async () => {
      const id = selectedCampaignId(); const c = (state.campaigns||[]).find(x=>x.id===id); if(!c) return alert('Select a campaign first.');
      const next = String(c.status).toUpperCase()==='ACTIVE' ? 'PAUSED' : 'ACTIVE';
      await api(`/campaigns/${encodeURIComponent(id)}/status?status=${encodeURIComponent(next)}`, {method:'PATCH', headers: headers()});
      await loadCampaigns();
    });
    $('deleteCampaignBtn')?.addEventListener('click', async () => {
      const id = selectedCampaignId(); const c = (state.campaigns||[]).find(x=>x.id===id); if(!c) return alert('Select a campaign first.');
      if(!confirm(`Delete campaign "${c.name}"?\n\nThis removes the campaign and its leads/events/logs. This cannot be undone.`)) return;
      await api(`/campaigns/${encodeURIComponent(id)}`, {method:'DELETE', headers: headers()});
      if ($('campaignSelect')) $('campaignSelect').value='';
      await loadCampaigns(); showBox('importResult', `Campaign deleted: ${c.name}`, 'ok');
    });
    $('leakCalcToggle')?.addEventListener('click', () => {
      const box = $('leakCalc'); if (!box) return;
      const open = box.hasAttribute('hidden');
      if (open) { box.removeAttribute('hidden'); $('leakCalcToggle').textContent = 'Hide calculator'; }
      else { box.setAttribute('hidden', ''); $('leakCalcToggle').textContent = 'Edit calculator'; }
    });
    ['calcDealValue','calcRecurring','calcMonths','calcBookingRate','calcCloseRate'].forEach(id => {
      $(id)?.addEventListener('input', () => applyLeakageCalc(state.report || null));
    });
    $('campaignSelect').addEventListener('change', () => { state.ranSend = false; syncCampaignMeta(); syncLeakCalcToCampaign(); refreshAll().then(()=>loadOwnership(true)).catch(console.error); });
    $('tenantSelect').addEventListener('change', () => loadCampaigns().catch(console.error));

    $('templateSelect').addEventListener('change', () => { const t = state.templates.find(x=>x.id===$('templateSelect').value); if (t) applyTemplate(t); const qbf=$('qbfTemplate'); if (qbf) qbf.value = $('templateSelect').value || ''; });
    $('templateSearch').addEventListener('input', () => renderTemplateLibrary().catch(console.error));
    $('refreshTemplates').addEventListener('click', () => loadTemplates().catch(e=>showBox('previewResult',e.message,'err')));
    $('previewBtn').addEventListener('click', () => previewTemplate().catch(e=>showBox('previewResult',e.message,'err')));
    $('saveTemplateBtn').addEventListener('click', () => saveTemplate().catch(e=>showBox('previewResult',e.message,'err')));
    if ($('cancelEditBtn')) $('cancelEditBtn').addEventListener('click', () => clearTemplateEditor());
    if ($('tplBody')) $('tplBody').addEventListener('input', () => { updateBodyMeta(); scheduleLint(); });
    if ($('tplSubject')) $('tplSubject').addEventListener('input', () => scheduleLint());
    if ($('tplOptOutFooter')) $('tplOptOutFooter').addEventListener('change', () => scheduleLint());
    document.querySelectorAll('.ch').forEach(cb => cb.addEventListener('change', () => { updateChannelFields(); scheduleLint(); }));
    if ($('tplFiles')) $('tplFiles').addEventListener('change', () => uploadAttachments().catch(e=>showBox('previewResult',e.message,'err')));
    if ($('tplHtmlBody')) $('tplHtmlBody').addEventListener('input', () => scheduleLint());
    if ($('tplIncludeSignature')) $('tplIncludeSignature').addEventListener('change', () => scheduleLint());
    if ($('tplColdTouchBtn')) $('tplColdTouchBtn').addEventListener('click', () => insertColdTouch().catch(e=>showBox('previewResult',e.message,'err')));
    if ($('tplInlineImages')) $('tplInlineImages').addEventListener('change', () => uploadInlineImages().catch(e=>showBox('previewResult',e.message,'err')));
    if ($('tplSendTestBtn')) $('tplSendTestBtn').addEventListener('click', () => sendTemplateTest().catch(e=>showBox('previewResult',e.message,'err')));
    const qsPreviewBtn = $('qsPreviewBtn'); if (qsPreviewBtn) qsPreviewBtn.addEventListener('click', () => previewQuickSend().catch(e=>showBox('qsPreviewText',e.message,'err')));
    const qsDryBtn = $('qsDryRunBtn'); if (qsDryBtn) qsDryBtn.addEventListener('click', () => runQuickSend(false).catch(e=>showBox('qsResult',e.message,'err')));
    const qsLiveBtn = $('qsLiveBtn'); if (qsLiveBtn) qsLiveBtn.addEventListener('click', () => runQuickSend(true).catch(e=>showBox('qsResult',e.message,'err')));
    if ($('qsTemplate')) $('qsTemplate').addEventListener('change', () => { const t = (state.templates || []).find(x => x.id === $('qsTemplate').value); if (t && t.channel) $('qsChannel').value = t.channel; });
    const showDeletedEl = $('showDeletedCheck');
    if (showDeletedEl) showDeletedEl.addEventListener('change', () => renderTemplateLibrary().catch(console.error));
    document.querySelectorAll('.ch-filter, #filterMatchAll, #filterGlobalOnly, #filterCampaignOnly, #filterHasAttachments, #filterHasSubject, #filterHasSmsDlt, #templateSearchField')
      .forEach(el => el.addEventListener('change', () => renderTemplateLibrary().catch(console.error)));
    const resetFiltersBtn = $('resetTemplateFilters');
    if (resetFiltersBtn) resetFiltersBtn.addEventListener('click', () => {
      document.querySelectorAll('.ch-filter').forEach(cb => { cb.checked = false; });
      ['filterMatchAll', 'filterGlobalOnly', 'filterCampaignOnly', 'filterHasAttachments', 'filterHasSubject', 'filterHasSmsDlt']
        .forEach(id => { const elx = $(id); if (elx) elx.checked = false; });
      const fld = $('templateSearchField'); if (fld) fld.value = 'any';
      renderTemplateLibrary().catch(console.error);
    });
    document.querySelectorAll('.var-chip').forEach(b => b.addEventListener('click', () => {
      const ta = $('tplBody'); if (!ta) return;
      ta.value = (ta.value ? ta.value.replace(/\s*$/, ' ') : '') + b.getAttribute('data-var');
      ta.focus(); updateBodyMeta();
    }));
    if ($('waStopBtn')) $('waStopBtn').addEventListener('click', () => stopWaSession().catch(e => { if ($('waQrMsg')) $('waQrMsg').textContent = e.message; }));
    if ($('waStatusBtn')) $('waStatusBtn').addEventListener('click', () => refreshWaStatus().catch(() => {}));
    const outreachSearchEl = $('outreachSearch');
    if (outreachSearchEl) outreachSearchEl.addEventListener('input', () => {
      if (outreachSearchTimer) clearTimeout(outreachSearchTimer);
      outreachSearchTimer = setTimeout(() => loadOutreach().catch(console.error), 400);
    });
    ['outreachTier', 'outreachOnlyPending', 'outreachEmailTpl', 'outreachWhatsappTpl', 'outreachMinScore', 'outreachTag', 'outreachNiche', 'outreachCity'].forEach(id => {
      const elx = $(id);
      if (elx) elx.addEventListener('change', () => loadOutreach().catch(console.error));
    });
    if ($('outreachReloadBtn')) $('outreachReloadBtn').addEventListener('click', () => loadOutreach().catch(console.error));
    const outreachGenBtn = $('outreachGenerateBtn');
    if (outreachGenBtn) outreachGenBtn.addEventListener('click', async () => {
      const cid = selectedCampaignId(); if (!cid) return alert('Select a campaign in Step 3 first.');
      const orig = outreachGenBtn.textContent;
      try {
        outreachGenBtn.textContent = 'Generating…'; outreachGenBtn.disabled = true;
        await api(`/campaigns/${encodeURIComponent(cid)}/outreach/generate`, { method:'POST', headers: headers(), body: JSON.stringify({}) });
        for (let i = 0; i < 12; i++) {
          await new Promise(r => setTimeout(r, 2000));
          await loadOutreach().catch(() => {});
          const pending = (state.outreachItems || []).some(it => !it.lead.opening_line);
          if (!pending) break;
        }
      } catch(e) { alert(e.message); }
      outreachGenBtn.textContent = orig; outreachGenBtn.disabled = false;
    });
    if ($('outreachBulkEmail')) $('outreachBulkEmail').addEventListener('click', async () => {
      if (!state.outreachSelected.size) return alert('Select at least one lead first.');
      await sendViaOutreach('EMAIL', [...state.outreachSelected]);
    });
    if ($('outreachBulkWa')) $('outreachBulkWa').addEventListener('click', async () => {
      if (!state.outreachSelected.size) return alert('Select at least one lead first.');
      await sendViaOutreach('WHATSAPP', [...state.outreachSelected]);
    });
    if ($('waWebhookBtn')) $('waWebhookBtn').addEventListener('click', async () => {
      const msg = $('waQrMsg');
      try {
        const d = await api('/whatsapp/session/webhooks', { method:'POST', headers: headers(), body: JSON.stringify({}) });
        if (msg) msg.textContent = d.detail || 'Webhook registration attempted.';
      } catch(e) { if (msg) msg.textContent = e.message; }
    });
    ['tplWeight', 'tplWeightRange'].forEach(id => {
      const el = $(id);
      if (el) el.addEventListener('input', () => {
        const other = $(id === 'tplWeight' ? 'tplWeightRange' : 'tplWeight');
        if (other) other.value = el.value;
        updateWeightTotal();
      });
    });
    if ($('tplNiche')) $('tplNiche').addEventListener('input', () => updateWeightTotal());
    ['rotationMode', 'sendRotationMode'].forEach(id => {
      const el = $(id);
      if (el) el.addEventListener('change', async () => {
        setRotationMode(el.value);
        if (id === 'rotationMode') {
          const camp = state.campaigns.find(x => x.id === selectedCampaignId());
          if (camp) {
            try {
              await api(`/campaigns/${encodeURIComponent(camp.id)}`, { method:'PATCH', headers: headers(),
                body: JSON.stringify({ config_json: { ...(camp.config_json || {}), rotation_mode: el.value } }) });
              camp.config_json = { ...(camp.config_json || {}), rotation_mode: el.value };
            } catch(e) { alert(e.message); }
          }
        }
      });
    });
    if ($('confirmPreviewSend')) $('confirmPreviewSend').addEventListener('click', async () => {
      await runSend(true, { fromPreview: true, assignments: state.previewAssignments || [],
        template_id: state.previewMeta?.template_id, rotation_mode: state.previewMeta?.rotation_mode,
        lead_uids: state.previewMeta?.lead_uids || null });
    });
    const demosMount = $('demosRegistryMount');
    if (demosMount) demosMount.addEventListener('click', (ev) => {
      const addDemo = ev.target.closest('[data-add-demo]');
      const addComp = ev.target.closest('[data-add-comp]');
      const rmDemo = ev.target.closest('[data-demo-remove]');
      const rmComp = ev.target.closest('[data-comp-remove]');
      if (addDemo) {
        const host = demosMount.querySelector(`[data-demos-for="${CSS.escape(addDemo.getAttribute('data-add-demo'))}"]`);
        host?.insertAdjacentHTML('beforeend', demoRowHtml(null));
      } else if (addComp) {
        const host = demosMount.querySelector(`[data-comps-for="${CSS.escape(addComp.getAttribute('data-add-comp'))}"]`);
        host?.insertAdjacentHTML('beforeend', competitorRowHtml(null));
      } else if (rmDemo) { rmDemo.closest('[data-demo-row]')?.remove(); }
      else if (rmComp) { rmComp.closest('[data-comp-row]')?.remove(); }
    });
    if ($('demosSaveBtn')) $('demosSaveBtn').addEventListener('click', async () => {
      const msg = $('demosMsg');
      try {
        const data = collectDemosRegistryFromDom();
        await api('/demos/registry', { method:'PUT', headers: headers(), body: JSON.stringify(data) });
        if (msg) msg.textContent = 'Registry saved.';
        await loadDemosRegistry();
      } catch(e) { if (msg) msg.textContent = e.message; }
    });
    if ($('demosExportBtn')) $('demosExportBtn').addEventListener('click', async () => {
      try {
        const res = await fetch('/demos/registry.xlsx', { headers: headers(false) });
        if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Export failed (${res.status})`);
        const blob = await res.blob();
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob); a.download = 'businesses_and_demos.xlsx'; a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      } catch(e) { alert(e.message); }
    });
    if ($('demosImportFile')) $('demosImportFile').addEventListener('change', async (ev) => {
      const f = ev.target.files?.[0]; if (!f) return;
      try {
        const fd = new FormData(); fd.append('file', f);
        const res = await fetch('/demos/registry/import', { method:'POST', headers: headers(false), body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || `Import failed (${res.status})`);
        await loadDemosRegistry();
        const msg = $('demosMsg'); if (msg) msg.textContent = 'Registry imported.';
      } catch(e) { alert(e.message); }
      ev.target.value = '';
    });

    // Sending interval controls
    if ($('applyIntervalsBtn')) $('applyIntervalsBtn').addEventListener('click', applyIntervals);
    if ($('intervalInfoBtn')) $('intervalInfoBtn').addEventListener('click', () => showIntervalInfo(true));
    if ($('intervalInfoClose')) $('intervalInfoClose').addEventListener('click', () => showIntervalInfo(false));
    if ($('intervalInfoModal')) $('intervalInfoModal').addEventListener('click', (e) => { if (e.target === $('intervalInfoModal')) showIntervalInfo(false); });
    document.querySelectorAll('.interval-preset').forEach(btn => {
      btn.addEventListener('click', () => {
        const ch = btn.getAttribute('data-channel');
        const minV = parseInt(btn.getAttribute('data-min'), 10);
        const maxV = parseInt(btn.getAttribute('data-max'), 10);
        _setIntervalInputs(ch, minV, maxV);
        refreshIntervalEstimate();
      });
    });
    ['emailMinDelay','emailMaxDelay','waMinDelay','waMaxDelay'].forEach(id => {
      const el = $(id); if (el) el.addEventListener('input', () => { _refreshIntervalWarnings(); refreshIntervalEstimate(); });
    });
    if ($('templateSelect')) $('templateSelect').addEventListener('change', () => refreshIntervalEstimate());
    ['tierFilter', 'ownerFilter', 'filterIntervention', 'leadMinScore', 'leadTag', 'leadNiche', 'leadCity'].forEach(id => {
      const elx = $(id);
      if (elx) elx.addEventListener('change', () => loadLeads().catch(console.error));
    });
    const exportBtn = $('exportExcelBtn');
    if (exportBtn) exportBtn.addEventListener('click', async () => {
      const cid = selectedCampaignId(); if (!cid) return alert('Select a campaign first.');
      try {
        const res = await fetch(`/campaigns/${encodeURIComponent(cid)}/export.xlsx`, { headers: headers(false) });
        if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Export failed (${res.status})`);
        const blob = await res.blob();
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `labha-${cid.slice(0, 8)}-export.xlsx`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      } catch(e) { alert(e.message); }
    });
    const exportCsvBtn = $('exportCsvBtn');
    if (exportCsvBtn) exportCsvBtn.addEventListener('click', async () => {
      const cid = selectedCampaignId(); if (!cid) return alert('Select a campaign first.');
      try {
        const res = await fetch(`/campaigns/${encodeURIComponent(cid)}/export.csv`, { headers: headers(false) });
        if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Export failed (${res.status})`);
        const blob = await res.blob();
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `labha-${cid.slice(0, 8)}-export.csv`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      } catch(e) { alert(e.message); }
    });
    const qbfExportCsv = $('qbfExportCsv'); if (qbfExportCsv) qbfExportCsv.addEventListener('click', () => $('exportCsvBtn')?.click());
    const qbfExportXlsx = $('qbfExportXlsx'); if (qbfExportXlsx) qbfExportXlsx.addEventListener('click', () => { const b=$('exportExcelBtn')||$('exportXlsxBtn'); if (b) b.click(); });
    const qbfTemplate = $('qbfTemplate'); if (qbfTemplate) qbfTemplate.addEventListener('change', () => { const v=qbfTemplate.value; if (v && $('templateSelect')) { $('templateSelect').value=v; $('templateSelect').dispatchEvent(new Event('change')); } });
    const qbfRunBtn = $('qbfRunBtn'); if (qbfRunBtn) qbfRunBtn.addEventListener('click', async () => {
      const dry = $('qbfDryRun') ? $('qbfDryRun').checked : true;
      const tid = ($('qbfTemplate') && $('qbfTemplate').value) || ($('templateSelect') && $('templateSelect').value) || '';
      if (tid && $('templateSelect')) $('templateSelect').value = tid;
      try { await runSend(!dry, { template_id: tid || undefined }); }
      catch(e){ showGatewayError(e.message); showBox('sendResult', e.message, 'err'); }
    });
    refreshAlerts().catch(() => {});
    setInterval(() => refreshAlerts().catch(() => {}), 30000);
    document.querySelectorAll('input[name="emailProvider"]').forEach(r => r.addEventListener('change', async () => {
      if (!r.checked) return;
      try {
        await api('/sending/policy/provider', { method:'POST', headers: headers(), body: JSON.stringify({ provider: r.value }) });
        await checkHealth();
      } catch(e) { showGatewayError(e.message); }
    }));
    updateBodyMeta(); renderAttachments(); updateChannelFields(); refreshWaStatus().catch(() => {});

    const waOpenQrModalBtn = $('waOpenQrModalBtn');
    const waScanQrBtn = $('waScanQrBtn');
    [waOpenQrModalBtn, waScanQrBtn].forEach(btn => { if (btn) btn.addEventListener('click', () => { openWahaQrModal().catch(e => _setWahaStatus(formatApiError(e), 'err')); }); });
    const waQrClose = $('wahaQrClose'); if (waQrClose) waQrClose.addEventListener('click', closeWahaQrModal);
    const waQrRefreshBtn = $('wahaQrRefreshBtn'); if (waQrRefreshBtn) waQrRefreshBtn.addEventListener('click', () => { refreshWahaQr(false).catch(e => { if (e?.name !== 'AbortError') _setWahaStatus(formatApiError(e), 'err'); }); });
    const wahaSessionStartBtn = $('wahaSessionStartBtn'); if (wahaSessionStartBtn) wahaSessionStartBtn.addEventListener('click', () => {
      const force = (wahaSessionStartBtn.textContent || '').toLowerCase().includes('restart');
      refreshWahaQr(true, force).catch(e => { if (e?.name !== 'AbortError') _setWahaStatus(formatApiError(e), 'err'); });
    });
    const wahaQrDisconnectBtn = $('wahaQrDisconnectBtn'); if (wahaQrDisconnectBtn) wahaQrDisconnectBtn.addEventListener('click', () => { disconnectWahaQr().catch(e => { if (e?.name !== 'AbortError') _setWahaStatus(formatApiError(e), 'err'); }); });
    const wahaQrResetBtn = $('wahaQrResetBtn'); if (wahaQrResetBtn) wahaQrResetBtn.addEventListener('click', () => { resetWahaQr().catch(e => { if (e?.name !== 'AbortError') _setWahaStatus(formatApiError(e), 'err'); }); });
    const waDisconnectBtn = $('waDisconnectBtn'); if (waDisconnectBtn) waDisconnectBtn.addEventListener('click', async () => { if ($('wahaQrModal')?.hidden) await openWahaQrModal({ autoStart: false }).catch(() => {}); disconnectWahaQr().catch(e => { if (e?.name !== 'AbortError') _setWahaStatus(formatApiError(e), 'err'); }); });
    const waResetBtn = $('waResetBtn'); if (waResetBtn) waResetBtn.addEventListener('click', async () => { if ($('wahaQrModal')?.hidden) await openWahaQrModal({ autoStart: false }).catch(() => {}); resetWahaQr().catch(e => { if (e?.name !== 'AbortError') _setWahaStatus(formatApiError(e), 'err'); }); });
    const wahaQrModal = $('wahaQrModal'); if (wahaQrModal) wahaQrModal.addEventListener('click', (e) => { if (e.target === wahaQrModal) closeWahaQrModal(); });

    const emailConfigBtn = $('emailConfigBtn');
    if (emailConfigBtn) emailConfigBtn.addEventListener('click', () => { openGmailConfigModal().catch(e => _setGmailConfigMsg(e.message, 'err')); });
    const gmailConfigClose = $('gmailConfigClose'); if (gmailConfigClose) gmailConfigClose.addEventListener('click', closeGmailConfigModal);
    const gmailConfigCancelBtn = $('gmailConfigCancelBtn'); if (gmailConfigCancelBtn) gmailConfigCancelBtn.addEventListener('click', closeGmailConfigModal);
    const gmailConfigModal = $('gmailConfigModal'); if (gmailConfigModal) gmailConfigModal.addEventListener('click', (e) => { if (e.target === gmailConfigModal) closeGmailConfigModal(); });
    const gmailConfigTestBtn = $('gmailConfigTestBtn'); if (gmailConfigTestBtn) gmailConfigTestBtn.addEventListener('click', () => { testGmailConfig().catch(e => _setGmailConfigMsg(e.message, 'err')); });
    const gmailConfigSaveBtn = $('gmailConfigSaveBtn'); if (gmailConfigSaveBtn) gmailConfigSaveBtn.addEventListener('click', () => { saveGmailConfig().catch(e => _setGmailConfigMsg(e.message, 'err')); });
    const emailMethodSelect = $('emailMethodSelect'); if (emailMethodSelect) emailMethodSelect.addEventListener('change', () => { _syncEmailMethodUi(emailMethodSelect.value); });

    window.addEventListener('beforeunload', () => { _stopWahaPoll(); });
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      closeWahaQrModal();
      closeGmailConfigModal();
      const intervalModal = $('intervalInfoModal'); if (intervalModal) intervalModal.hidden = true;
    });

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


  // --- Sending intervals (randomized X-Y pacing) ---
  function _intVal(id, fallback) {
    const v = parseInt($(id)?.value, 10);
    return Number.isFinite(v) ? v : fallback;
  }
  function _setIntervalInputs(which, minV, maxV) {
    if (which === 'email') {
      if ($('emailMinDelay')) $('emailMinDelay').value = minV;
      if ($('emailMaxDelay')) $('emailMaxDelay').value = maxV;
    } else {
      if ($('waMinDelay')) $('waMinDelay').value = minV;
      if ($('waMaxDelay')) $('waMaxDelay').value = maxV;
    }
    _refreshIntervalWarnings();
  }
  function _refreshIntervalWarnings() {
    const pairs = [['email', _intVal('emailMinDelay',30), _intVal('emailMaxDelay',90), 'emailIntervalWarn'],
                   ['whatsapp', _intVal('waMinDelay',45), _intVal('waMaxDelay',120), 'waIntervalWarn']];
    for (const [, minV, maxV, warnId] of pairs) {
      const el = $(warnId); if (!el) continue;
      const risky = minV < 30 || maxV < 30;
      el.hidden = !risky;
      el.textContent = minV < 10 ? 'Invalid (<10s)' : (risky ? 'Amber: fast (<30s)' : '');
    }
  }
  function _fmtDur(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(sec/60), s = sec % 60;
    if (m <= 0) return `${s}s`;
    if (s === 0) return `${m} min`;
    return `${m}m ${s}s`;
  }
  function _estimateBatchLabel(count, minD, maxD) {
    const n = Math.max((Number(count)||0) - 1, 0);
    if ((Number(count)||0) <= 1) return `${Number(count)||0} lead${Number(count)==1?'':'s'} ? under 1 min`;
    const lo = minD*n, hi = maxD*n, avg = Math.round(((minD+maxD)/2)*n);
    return `${count} leads ? ${_fmtDur(lo)}?${_fmtDur(hi)} (avg ${_fmtDur(avg)})`;
  }
  function _currentIntervalForSelectedChannel() {
    // prefer template channel if known, else whatsapp
    const tid = $('templateSelect')?.value;
    const t = (state.templates||[]).find(x => x.id === tid);
    const ch = ((t?.channel) || 'WHATSAPP').toUpperCase();
    if (ch === 'EMAIL') return { channel:'EMAIL', min:_intVal('emailMinDelay',30), max:_intVal('emailMaxDelay',90) };
    return { channel:'WHATSAPP', min:_intVal('waMinDelay',45), max:_intVal('waMaxDelay',120) };
  }
  function refreshIntervalEstimate(targetCount) {
    const el = $('intervalEstimate'); if (!el) return;
    const count = Number.isFinite(Number(targetCount)) ? Number(targetCount) : (state.preflight?.target_count ?? state.previewCount ?? null);
    const it = _currentIntervalForSelectedChannel();
    if (count === null || count === undefined) {
      el.textContent = `Estimated batch time: select campaign/template (Email ${_intVal('emailMinDelay',30)}–${_intVal('emailMaxDelay',90)}s ? WhatsApp ${_intVal('waMinDelay',45)}?${_intVal('waMaxDelay',120)}s)`;
      return;
    }
    el.textContent = `Estimated batch time: ${_estimateBatchLabel(count, it.min, it.max)} · ${it.channel} ${it.min}–${it.max}s`;
  }
  async function loadIntervals() {
    try {
      const d = await api('/sending/intervals');
      const email = d.email || (d.intervals && d.intervals.email) || {};
      const wa = d.whatsapp || (d.intervals && d.intervals.whatsapp) || {};
      if (email.min_delay_sec != null) _setIntervalInputs('email', email.min_delay_sec, email.max_delay_sec);
      if (wa.min_delay_sec != null) _setIntervalInputs('whatsapp', wa.min_delay_sec, wa.max_delay_sec);
      state.intervals = d.intervals || {email, whatsapp: wa};
      _renderIntervalSummary();
      refreshIntervalEstimate();
      return d;
    } catch (e) {
      console.warn('loadIntervals failed', e);
    }
  }
  function _renderIntervalSummary() {
    const el = $('polIntervalText'); if (!el) return;
    const e = state.intervals?.email || {};
    const w = state.intervals?.whatsapp || {};
    const emin = e.min_delay_sec ?? _intVal('emailMinDelay',30), emax = e.max_delay_sec ?? _intVal('emailMaxDelay',90);
    const wmin = w.min_delay_sec ?? _intVal('waMinDelay',45), wmax = w.max_delay_sec ?? _intVal('waMaxDelay',120);
    el.textContent = `Send intervals: Email ${emin}?${emax}s ? WhatsApp ${wmin}?${wmax}s (randomized)`;
  }
  async function applyIntervals() {
    const msg = $('intervalSaveMsg');
    const payload = {
      email_min_delay_sec: _intVal('emailMinDelay',30),
      email_max_delay_sec: _intVal('emailMaxDelay',90),
      whatsapp_min_delay_sec: _intVal('waMinDelay',45),
      whatsapp_max_delay_sec: _intVal('waMaxDelay',120),
    };
    // client-side validation (server also validates)
    for (const [label, minV, maxV] of [['Email',payload.email_min_delay_sec,payload.email_max_delay_sec],['WhatsApp',payload.whatsapp_min_delay_sec,payload.whatsapp_max_delay_sec]]) {
      if (minV < 10) { if (msg) msg.textContent = `${label}: min must be >= 10s.`; return; }
      if (maxV < minV) { if (msg) msg.textContent = `${label}: max must be >= min.`; return; }
      if (maxV > 600) { if (msg) msg.textContent = `${label}: max must be <= 600s.`; return; }
    }
    try {
      if (msg) msg.textContent = 'Saving...';
      const d = await api('/sending/intervals', { method:'POST', headers: headers(), body: JSON.stringify(payload) });
      state.intervals = d.intervals || state.intervals;
      if (d.email) _setIntervalInputs('email', d.email.min_delay_sec, d.email.max_delay_sec);
      if (d.whatsapp) _setIntervalInputs('whatsapp', d.whatsapp.min_delay_sec, d.whatsapp.max_delay_sec);
      _renderIntervalSummary(); refreshIntervalEstimate();
      const warns = [...(d.email?.warnings||[]), ...(d.whatsapp?.warnings||[])];
      if (msg) msg.textContent = warns.length ? `Saved. Warning: ${warns.join(' ')}` : 'Saved. Applies to the next live send.';
    } catch (e) {
      if (msg) msg.textContent = e.message;
    }
  }
  function showIntervalInfo(show) {
    const m = $('intervalInfoModal'); if (!m) return;
    m.hidden = !show;
  }
  let _countdownTimer = null;
  function stopSendCountdown() {
    if (_countdownTimer) { clearInterval(_countdownTimer); _countdownTimer = null; }
    const el = $('sendCountdown'); if (el) { el.hidden = true; el.textContent = ''; }
  }
  function startSendCountdown(jobId) {
    stopSendCountdown();
    const el = $('sendCountdown'); if (!el) return;
    el.hidden = false;
    const tick = async () => {
      try {
        const job = await api(`/send/jobs/${encodeURIComponent(jobId)}`);
        const minD = job.min_delay_sec ?? job.send_interval?.min_delay_sec ?? _intVal('emailMinDelay',30);
        const maxD = job.max_delay_sec ?? job.send_interval?.max_delay_sec ?? _intVal('emailMaxDelay',90);
        if (job.status === 'done' || job.status === 'failed' || job.status === 'error') {
          stopSendCountdown();
          if (job.status === 'done' && job.result) {
            showBox('sendResult', fmtSendResult(job.result), 'ok');
            await refreshTracking().catch(()=>{});
          } else if (job.error) {
            showBox('sendResult', job.error, 'err');
          }
          return;
        }
        if (job.waiting && job.next_send_at) {
          const remaining = Math.max(0, Math.round(Number(job.next_send_at) - (Date.now()/1000)));
          el.textContent = `Next message in ${remaining}s (randomized between ${minD}–${maxD}s)...`;
        } else {
          const sent = job.sent_live ?? job.result?.sent ?? 0;
          el.textContent = `Sending live... ${sent} sent so far (randomized ${minD}–${maxD}s between messages).`;
        }
      } catch (e) {
        el.textContent = `Live send running... (status poll failed: ${e.message})`;
      }
    };
    tick();
    _countdownTimer = setInterval(tick, 1000);
  }

  async function init() {
    setMode(state.mode);
    bind();
    await checkHealth();
    await loadTenants();
    await loadCampaigns();
    syncLeakCalcToCampaign();
    loadHub().catch(() => {});
    loadDemosRegistry().catch(() => {});
    loadIntervals().catch(() => {});
    await refreshAll();
    updateStepChecks();
  }

  init().catch(e => { console.error(e); $('healthText').textContent = 'API not reachable. Start the server.'; $('healthPill').classList.add('bad'); });
})();
