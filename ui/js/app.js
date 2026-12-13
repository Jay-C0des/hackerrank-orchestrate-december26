(() => {
  'use strict';
  const $ = (selector, root = document) => root.querySelector(selector);
  const app = $('#app');
  const state = { attentionOnly:false, showAllActions:false, benchmark: null, mode: 'benchmark', page: 'overview', selected: null, selectedClient: '', search: '', campaignQuery: '', client: 'all', objective: 'all', sort: 'name', imported: null, preview: null, fileText: '', fileName: '', storageError: '' };
  const number = (n, digits = 0) => n == null || !Number.isFinite(Number(n)) ? 'Unavailable' : new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(Number(n));
  const money = n => n == null || !Number.isFinite(Number(n)) ? 'Unavailable' : new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }).format(Number(n));
  const sumKnown = values => values.length && values.every(v => typeof v === 'number' && Number.isFinite(v)) ? values.reduce((sum, v) => sum + v, 0) : null;
  const pct = n => n == null || !Number.isFinite(Number(n)) ? 'Unavailable' : `${number(n, 2)}%`;
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const activeData = () => state.mode === 'benchmark' ? state.benchmark : state.imported;
  const campaigns = () => state.mode === 'benchmark' ? (state.benchmark?.campaigns || []) : importAggregates();
  const allCases = () => state.mode === 'benchmark' ? campaigns().flatMap(c => c.cases) : [];
  const IMPORT_DB = 'adwise-workspaces';
  const IMPORT_STORE = 'imports';
  function openImportDatabase() {
    return new Promise((resolve, reject) => {
      if (!window.indexedDB) { reject(new Error('IndexedDB is unavailable in this browser.')); return; }
      const request = indexedDB.open(IMPORT_DB, 1);
      let settled=false;
      const timeout=setTimeout(()=>{settled=true;reject(new Error('Timed out while opening browser storage. Close other AdWise tabs and try again.'));},5000);
      request.onupgradeneeded = () => { if (!request.result.objectStoreNames.contains(IMPORT_STORE)) request.result.createObjectStore(IMPORT_STORE); };
      request.onsuccess = () => { if(settled){request.result.close();return;}settled=true;clearTimeout(timeout);resolve(request.result); };
      request.onerror = () => { if(settled)return;settled=true;clearTimeout(timeout);reject(request.error || new Error('Could not open browser storage.')); };
      request.onblocked = () => { if(settled)return;settled=true;clearTimeout(timeout);reject(new Error('Browser storage is blocked by another AdWise tab.')); };
    });
  }
  async function readImportedWorkspace() {
    const database = await openImportDatabase();
    try {
      const saved = await new Promise((resolve, reject) => {
        const tx = database.transaction(IMPORT_STORE, 'readonly');
        const request = tx.objectStore(IMPORT_STORE).get('current');
        request.onsuccess = () => resolve(request.result || null);
        request.onerror = () => reject(request.error || new Error('Could not read the imported workspace.'));
      });
      if (saved && Array.isArray(saved.rows)) return saved;
      // Migrate a previous version once; do not leave the dataset in localStorage.
      const legacy = localStorage.getItem('adwise-imported');
      if (!legacy) return null;
      const parsed = JSON.parse(legacy);
      if (!parsed || !Array.isArray(parsed.rows)) { localStorage.removeItem('adwise-imported'); return null; }
      await writeImportedWorkspace(parsed);
      localStorage.removeItem('adwise-imported');
      return parsed;
    } finally { database.close(); }
  }
  async function writeImportedWorkspace(value) {
    const database = await openImportDatabase();
    try {
      await new Promise((resolve, reject) => {
        const tx = database.transaction(IMPORT_STORE, 'readwrite');
        tx.objectStore(IMPORT_STORE).put(value, 'current');
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error || new Error('Browser storage rejected the imported data.'));
        tx.onabort = () => reject(tx.error || new Error('Browser storage could not save the imported data.'));
      });
    } finally { database.close(); }
  }
  async function removeImportedWorkspace() {
    const database = await openImportDatabase();
    try {
      await new Promise((resolve, reject) => {
        const tx = database.transaction(IMPORT_STORE, 'readwrite');
        tx.objectStore(IMPORT_STORE).delete('current');
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error || new Error('Could not remove the imported workspace.'));
        tx.onabort = () => reject(tx.error || new Error('Could not remove the imported workspace.'));
      });
    } finally { database.close(); }
  }
  function saveWorkspaceMode(mode) { try { localStorage.setItem('adwise-mode', mode); } catch {} }
  function setWorkspaceMode(mode) { if(mode==='imported'&&!state.imported)return; state.mode=mode;saveWorkspaceMode(mode);state.client='all';state.objective='all';state.campaignQuery='';state.attentionOnly=false;state.showAllActions=false;state.sort='name';navigate('overview'); }
  const setTheme = theme => { document.documentElement.dataset.theme = theme; try { localStorage.setItem('adwise-theme', theme); } catch { toast('Theme changed, but this browser could not save the preference.'); } $('#theme-toggle').textContent = theme === 'dark' ? '☀' : '◐'; $('#theme-toggle').setAttribute('aria-label', `Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`);  };
  let savedTheme = null;
  try { savedTheme = localStorage.getItem('adwise-theme'); } catch {}
  setTheme(savedTheme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
  $('#year').textContent = new Date().getFullYear();
  document.querySelectorAll('.nav-list a,.sidebar-bottom>a').forEach(a => { const label=a.textContent.trim(); a.setAttribute('aria-label',label); a.title=label; });
  $('#theme-toggle').addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
  $('#mobile-menu').addEventListener('click', e => { if (innerWidth <= 760) $('#sidebar').classList.toggle('open'); else { $('#sidebar').classList.toggle('collapsed'); document.body.classList.toggle('sidebar-collapsed'); } e.currentTarget.setAttribute('aria-expanded',String(innerWidth<=760?$('#sidebar').classList.contains('open'):!$('#sidebar').classList.contains('collapsed'))); });
  document.addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.matches('label[for="import-file"]')){e.preventDefault();$('#import-file')?.click();}});
  document.addEventListener('click', e => {
    if (e.target.closest('#review-recommendations')) { state.attentionOnly = true; navigate('campaigns'); }
    if (e.target.closest('#show-all-campaigns')) { state.attentionOnly = false; navigate('campaigns'); }
    const nav = e.target.closest('[data-page]');
    if (nav) { e.preventDefault(); navigate(nav.dataset.page); }
    const open = e.target.closest('[data-campaign]');
    if (open) { e.preventDefault(); state.selected = open.dataset.campaign; state.detailCase = null; navigate('campaign-detail'); }
    const clientOpen = e.target.closest('[data-client]');
    if (clientOpen) { state.selectedClient = clientOpen.dataset.client; navigate('client-detail'); }
    if (e.target.closest('#view-all-attention')) { state.showAllActions = true; render(); }
    if (e.target.closest('#show-fewer-actions')) { state.showAllActions = false; render(); }
  });
  document.addEventListener('change', e => {
    if (e.target.id === 'client-filter') { state.client = e.target.value; render(); }
    if (e.target.id === 'objective-filter') { state.objective = e.target.value; render(); }
    if (e.target.id === 'sort-filter') { state.sort = e.target.value; render(); }
    if (e.target.id === 'workspace-select') setWorkspaceMode(e.target.value);
    if (e.target.id === 'import-file') loadImportFile(e.target.files?.[0]);
    if (e.target.id === 'mapping-form') e.preventDefault();
  });
  document.addEventListener('input', e => { if (e.target.id === 'campaign-filter') { state.campaignQuery = e.target.value.toLowerCase(); updateCampaignRows(); } });
  document.addEventListener('click', e => {
    if (e.target.closest('#confirm-import')) confirmImport();
    if (e.target.closest('#cancel-import')) { state.preview = null; render(); }
    if (e.target.closest('#clear-import') && window.confirm('Clear the imported CSV from this browser?')) clearImport();
    if (e.target.closest('#export-campaigns')) exportCampaigns();
    if (e.target.closest('#export-recommendations')) exportRecommendations();
  });

  function navigate(page) {
    if (page === 'settings' || page === 'reports') page = 'data';
    if (['clients','performance','experiments'].includes(page)) page = 'campaigns';
    state.page = page;
    if (page === 'campaign-detail' && !state.selected) page = state.page = 'campaigns';
    location.hash = page === 'campaign-detail' ? `campaigns/${encodeURIComponent(state.selected)}` : page === 'client-detail' ? `clients/${encodeURIComponent(state.selectedClient)}` : page;
    syncNavigation(page);
    render();
  }
  function syncNavigation(page) {
    $('#page-name').textContent = ({ overview: 'Overview', 'client-detail': 'Client details', campaigns: 'Campaigns', 'campaign-detail': 'Campaign recommendation', data: 'Data & Reports' })[page] || 'Overview';
    const navPage = ['client-detail','campaign-detail'].includes(page) ? 'campaigns' : page;
    document.querySelectorAll('.nav-list a').forEach(a => a.classList.toggle('active', a.dataset.page === navPage));
    $('#sidebar').classList.remove('open');
    $('#mobile-menu').setAttribute('aria-expanded',String(innerWidth>760?!$('#sidebar').classList.contains('collapsed'):false));
  }
  function setModeHeader() {
    const mode = state.mode === 'benchmark' ? 'Benchmark' : 'Imported Data';
    $('#mode-chip').textContent = mode;
  }
  const pageTitles = { overview: ['Overview', 'A clear view of campaign decisions and the evidence behind them.'], campaigns: ['Campaigns', 'Review objectives, budgets, recommendations, and evidence.'], data: ['Data & Reports', 'Choose a workspace, import a CSV, or export a report.'] };
  function heading(title, subtitle, action = '') { return `<div class="page-heading"><div><div class="eyebrow">${state.mode === 'benchmark' ? 'SYNTHETIC DATA WORKSPACE' : 'SEPARATE CSV WORKSPACE'}</div><h1>${esc(title)}</h1><p class="page-subtitle">${esc(subtitle)}</p></div>${action ? `<div class="heading-actions">${action}</div>` : ''}</div>`; }
  function metric(label, value, foot, icon) { return `<article class="metric-card"><div class="metric-top"><span>${esc(label)}</span>${icon?`<span class="metric-symbol">${icon}</span>`:''}</div><div class="metric-value">${esc(value)}</div><div class="metric-foot">${foot}</div></article>`; }
  function campaignAttention(c) {
    const cases=c.cases||[];
    if(c.issues>0 || cases.some(k=>(k.decision_metrics||[]).some(d=>d.secondary?.meets_limit===false)))return {rank:0,label:'Quality check failed',description:'A measured quality limit was not met.'};
    if(cases.some(k=>(k.decision_metrics||[]).some(d=>[null,'pending','partial_window','projected','unavailable'].includes(d.primary?.status)||[null,'pending','partial_window','projected','unavailable'].includes(d.secondary?.status))))return {rank:1,label:'Evidence pending',description:'Some measurements are unresolved or unavailable.'};
    if(!c.recommendations || !cases.some(k=>(k.allocations||[]).length))return {rank:2,label:'No supported placement',description:'The available plan does not support additional spending.'};
    return {rank:3,label:'Recommendation ready',description:'Review the proposed allocation and supporting rationale.'};
  }
  function overview() {
    const items=campaigns(), imported=state.mode==='imported';
    if(imported)return importedOverview();
    const attention=items.map(c=>({campaign:c,...campaignAttention(c)})).sort((a,b)=>a.rank-b.rank||a.campaign.name.localeCompare(b.campaign.name));
    const needs=attention.filter(x=>x.rank<3).length;
    const allocation=sumKnown(items.map(c=>c.allocated)),unallocated=sumKnown(items.map(c=>c.unallocated));
    const actions=state.showAllActions?attention.filter(x=>x.rank<3):attention.slice(0,3);
    return `${heading('Overview','Here is what needs a look across your campaigns.',`<span class="source-label">${esc(state.benchmark.notice)}</span>`)}<div class="grid metric-grid">${metric('Campaigns analysed',number(items.length),'Campaigns in this benchmark','')}${metric('Campaigns requiring attention',number(needs),'Failed, unresolved, or unsupported decisions','')}${metric('Recommended spending',money(allocation),'From available recommendation records','')}${metric('Budget held back',money(unallocated),'Held back in the source plans','')}</div><div class="panel next-actions"><div class="panel-header"><div><h2>Your next actions</h2><p>Start with failed quality checks and unresolved evidence.</p></div><button class="btn btn-primary" id="review-recommendations">Review recommendations</button></div>${actions.length?`<div class="action-list">${actions.map(x=>`<div class="action-row"><div><strong>${esc(x.campaign.name)}</strong><span class="campaign-client">${esc(x.campaign.client)} · <strong>${esc(x.label)}</strong> · ${esc(x.description)}</span></div><a class="btn btn-sm" href="#campaigns/${encodeURIComponent(x.campaign.id)}" data-campaign="${esc(x.campaign.id)}">Review campaign</a></div>`).join('')}</div>${needs>3?(state.showAllActions?'<button class="btn" id="show-fewer-actions">Show fewer</button>':`<button class="btn" id="view-all-attention">View all ${number(needs)} campaigns requiring attention</button>`):''}`:empty('All caught up','There are no benchmark campaign decisions to review.')}</div>`;
  }
  function empty(title, text) { return `<div class="empty-state"><h3>${esc(title)}</h3><div>${esc(text)}</div></div>`; }
  function clientDetailPage() {
    const client=state.selectedClient;
    const items=campaigns().filter(c=>c.client===client);
    if(!items.length)return `${heading('Client not found','This client is not present in the selected workspace.')}<button class="btn" data-page="campaigns">Back to Campaigns</button>`;
    const imported=state.mode==='imported';
    const spend=imported?sumField(items.flatMap(c=>c.rows||[]),'spend'):null;
    const cases=items.flatMap(c=>c.cases||[]);
    const decisions=imported?[]:cases.flatMap(c=>c.decision_metrics||[]);
    const primary=decisions.filter(d=>d.primary?.value!=null).length;
    const allocations=imported?null:sumKnown(items.map(c=>c.allocated));
    const cards=items.map(c=>`<article class="campaign-card client-campaign"><div><div class="campaign-title"><a class="table-link" data-campaign="${esc(c.id)}">${esc(c.name)}</a></div><div class="campaign-client">${imported?`${number(c.rows.length)} imported row(s)`: `${number(c.cases.length)} scored decision(s)`}</div></div><div class="client-foot"><span>${imported?money(c.budget)+' imported spend':money(c.allocated)+' recommended'}</span><a class="table-link" data-campaign="${esc(c.id)}">Open →</a></div></article>`).join('');
    return `${heading(client,`${number(items.length)} associated campaign(s)`, '<button class="btn btn-sm" data-page="clients">← Clients</button>')}<div class="grid metric-grid">${metric('Campaigns',number(items.length),'From the selected workspace','▤')}${metric(imported?'Imported spend':'Request budget',money(imported?spend:sumKnown(items.map(c=>c.budget))),imported?'Sum of mapped spend values':'Sum of scored request budgets','◎')}${metric(imported?'Imported rows':'Recommended allocation',number(imported?cases.length:allocations,imported?0:2),imported?'CSV rows associated with this client':'From the generated recommendation output','↗')}${metric('Primary metric records',imported?'Unavailable':number(primary),imported?'Not derived from imported CSVs':'Rows with a reported primary value','⌁')}</div><div class="grid client-campaign-list">${cards}</div>${imported?'<div class="quality-item section-gap">Imported Data. Client names come from the mapped CSV column; when absent, rows use the “Imported workspace” label.</div>':''}`;
  }
  function campaignPage() {
    const imported=state.mode==='imported';
    let items=campaigns().filter(c=>(!state.client||state.client==='all'||c.client===state.client)&&(!state.objective||state.objective==='all'||c.cases.some(k=>k.objective===state.objective))&&(!state.campaignQuery||`${c.name} ${c.client}`.toLowerCase().includes(state.campaignQuery))&&(!state.attentionOnly||(state.mode==='benchmark'&&campaignAttention(c).rank<3)));
    items.sort((a,b)=>state.sort==='budget'?(b.budget||0)-(a.budget||0):a.name.localeCompare(b.name));
    const clients=[...new Set(campaigns().map(c=>c.client).filter(Boolean))].sort(),objectives=[...new Set(allCases().map(c=>c.objective).filter(Boolean))].sort();
    const rows=items.map(c=>campaignRow(c,imported)).join('');
    return `${heading('Campaigns',imported?'Explore descriptive results from your CSV. No recommendation is generated for imported data.':'Search campaigns and open a decision to understand its recommendation.')}<div class="filters"><label class="sr-only" for="campaign-filter">Search campaigns or clients</label><input id="campaign-filter" class="control filter-search" type="search" value="${esc(state.campaignQuery)}" placeholder="Search campaigns or clients"><details class="campaign-filter-details"><summary>Filters</summary><div class="filters filter-options"><label class="sr-only" for="client-filter">Filter by client</label><select class="control" id="client-filter"><option value="all">All clients</option>${clients.map(c=>`<option value="${esc(c)}" ${state.client===c?'selected':''}>${esc(c)}</option>`).join('')}</select>${imported?'':`<label class="sr-only" for="objective-filter">Filter by objective</label><select class="control" id="objective-filter"><option value="all">All objectives</option>${objectives.map(o=>`<option value="${esc(o)}" ${state.objective===o?'selected':''}>${esc(o.replaceAll('_',' '))}</option>`).join('')}</select>`}<label class="sr-only" for="sort-filter">Sort campaigns</label><select class="control" id="sort-filter"><option value="name" ${state.sort==='name'?'selected':''}>Sort: name</option><option value="budget" ${state.sort==='budget'?'selected':''}>Sort: ${imported?'spend':'budget'}</option></select>${state.attentionOnly?'<button class="btn" id="show-all-campaigns">Show all campaigns</button>':''}</div></details><span class="results-count">${number(items.length)} campaigns</span></div><div class="table-wrap"><table><thead><tr><th>Campaign</th><th>Client</th><th>Primary objective</th><th>Recommended spending</th><th>Status</th><th></th></tr></thead><tbody id="campaign-table-body">${rows||'<tr><td colspan="6">No campaigns match these filters.</td></tr>'}</tbody></table></div><p class="pagination-note">${imported?'Imported CSVs support descriptive analysis only; no benchmark recommendation is shown.':'Amounts reflect source plans. AdWise does not change advertising accounts or budgets.'}</p>`;
  }
  function campaignRow(c,imported=state.mode==='imported') {const href=`#campaigns/${encodeURIComponent(c.id)}`,a=imported?null:campaignAttention(c);return `<tr><td><a class="table-link" href="${href}" data-campaign="${esc(c.id)}">${esc(c.name)}</a></td><td><a class="table-link" href="#clients/${encodeURIComponent(c.client||'')}" data-client="${esc(c.client||'')}">${esc(c.client||'Unavailable')}</a></td><td>${esc(imported?'Descriptive CSV':(c.cases[0]?.objective?.replaceAll('_',' ')||'Unavailable'))}</td><td>${imported?'Unavailable':money(c.allocated)}</td><td><span class="badge ${imported?'neutral':a.rank<3?'warning':''}">${imported?'Descriptive data only':esc(a.label)}</span></td><td><a class="btn btn-sm" href="${href}" data-campaign="${esc(c.id)}">${imported?'View details':'View recommendation'}</a></td></tr>`;}
  function updateCampaignRows() {
    const value=$('#campaign-filter')?.value.toLowerCase()||'';state.campaignQuery=value;
    let all=campaigns().filter(c=>(!state.client||state.client==='all'||c.client===state.client)&&(!state.objective||state.objective==='all'||state.mode==='imported'||c.cases.some(k=>k.objective===state.objective))&&(!value||`${c.name} ${c.client}`.toLowerCase().includes(value))&&(!state.attentionOnly||(state.mode==='benchmark'&&campaignAttention(c).rank<3)));
    all.sort((a,b)=>state.sort==='budget'?(b.budget||0)-(a.budget||0):a.name.localeCompare(b.name));
    const body=$('#campaign-table-body');if(body)body.innerHTML=all.map(c=>campaignRow(c)).join('')||'<tr><td colspan="6">No campaigns match these filters.</td></tr>';
  }

  function metricBlock(m, secondary = false) { if (!m) return '<span class="muted">Unavailable</span>'; const status = m.status || 'unavailable'; return `<div class="objective-box"><strong>${esc(m.name || 'Metric')}</strong><div>${m.value == null ? 'Value unavailable' : `${esc(number(m.value, 2))} ${esc(m.unit || '')}`} <span class="badge ${status === 'confirmed' ? '' : 'warning'}">${esc(status.replaceAll('_', ' '))}</span></div>${secondary ? `<div class="tiny">Limit ${esc(m.operator || '')} ${esc(number(m.limit, 2))}${m.unit === 'percent' ? '%' : ''} · ${m.meets_limit == null ? 'not established' : m.meets_limit ? 'meets limit' : 'fails limit'}</div>` : ''}</div>`; }
  function adLabel(id) { const item = state.benchmark?.ad_catalog?.[id]; return item?.name ? `${item.name}${item.cta ? ` · ${item.cta}` : ''}` : 'Advertisement details unavailable'; }
  function scopeLabel(id) { const s = state.benchmark?.scope_catalog?.[id]; if (!s) return 'Placement details unavailable'; return [s.region, s.country, s.platform, s.channel, s.device, s.language].filter(Boolean).join(' · ') || 'Placement details unavailable'; }
  function detailPage() {
    if(state.mode==='imported')return importedCampaignDetail();
    const campaign=campaigns().find(c=>c.id===state.selected);
    if(!campaign)return `${heading('Campaign not found','This campaign is not in the selected workspace.')}<a class="btn" href="#campaigns" data-page="campaigns">Back to campaigns</a>`;
    const cases=campaign.cases,latestCase=[...cases].sort((a,b)=>(b.as_of||'').localeCompare(a.as_of||''))[0];
    const activeCase=cases.find(c=>c.case_id===state.detailCase)||latestCase;state.detailCase=activeCase?.case_id;
    const decisions=activeCase?.decision_metrics||[],allocations=activeCase?.allocations||[];
    const failed=decisions.filter(d=>d.secondary?.meets_limit===false);
    const unresolved=decisions.filter(d=>[d.primary,d.secondary].some(m=>m&&(m.value==null||(m.status&&m.status!=='confirmed')))||d.secondary?.meets_limit==null);
    const failedKeys=new Set(failed.map(d=>`${d.ad_variant_id||''}|${d.scope?.scope_id||''}`));
    const withheld=allocations.filter(a=>failedKeys.has(`${a.ad_variant_id||''}|${a.scope?.scope_id||''}`));
    const safeAllocations=allocations.filter(a=>!failedKeys.has(`${a.ad_variant_id||''}|${a.scope?.scope_id||''}`));
    const allocated=sumKnown(safeAllocations.map(a=>a.allocation_usd)) ?? (safeAllocations.length?null:0),withheldAmount=withheld.length?sumKnown(withheld.map(a=>a.allocation_usd)):0,heldBack=activeCase?.unallocated==null||withheldAmount==null?null:activeCase.unallocated+withheldAmount;
    const caseOptions=[...cases].sort((a,b)=>(b.as_of||'').localeCompare(a.as_of||'')).map(k=>`<option value="${esc(k.case_id)}" ${k.case_id===activeCase?.case_id?'selected':''}>${esc(k.as_of||'Decision date unavailable')} | ${money(k.budget)}</option>`).join('');
    const metricRows=decisions.map(d=>`<div class="quality-item"><strong>${esc(adLabel(d.ad_variant_id))}</strong><p>Primary metric: ${esc(d.primary?.name||'Unavailable')} | ${d.primary?.value==null?'Unavailable':esc(number(d.primary.value,2))} (${esc(d.primary?.status||'status unavailable')})</p><p>Guardrail: ${esc(d.secondary?.name||activeCase?.secondary_metric||'Unavailable')} | ${d.secondary?.value==null?'Unavailable':esc(number(d.secondary.value,2))}; ${d.secondary?.meets_limit===false?'Failed':d.secondary?.meets_limit===true?'Met':'not established'}.</p></div>`).join('');
    const allocationRows=safeAllocations.length?safeAllocations.map(a=>`<tr><td>${esc(adLabel(a.ad_variant_id))}</td><td>${esc(scopeLabel(a.scope?.scope_id))}</td><td>${money(a.allocation_usd)}</td></tr>`).join(''):'<tr><td colspan="3">No placement is funded in this plan.</td></tr>';
    return `${heading(campaign.name,`${campaign.client} · ${esc(activeCase?.objective?.replaceAll('_',' ')||'Objective unavailable')}`,'<a class="btn btn-sm" href="#campaigns" data-page="campaigns">Back to campaigns</a>')}<div class="filters"><label for="detail-case">Decision date</label><select id="detail-case" class="control">${caseOptions}</select></div><section class="detail-section"><div class="eyebrow">THE RECOMMENDATION</div><div class="grid metric-grid detail-kpis">${metric('Recommended additional spending',money(allocated),'From the available plan','')}${metric('Budget held back',money(heldBack),'By the source plan or quality review','')}${metric('Recommendation status',withheld.length||unresolved.length?'Needs review':allocations.length?'Available':'No placement funded',withheld.length?'A failed-guardrail placement is withheld':unresolved.length?'Evidence is incomplete':'As recorded in the source plan','')}${metric('Decision date',activeCase?.as_of||'Unavailable','Latest date selected by default','')}</div><div class="table-wrap"><table><thead><tr><th>Placement</th><th>Where it would run</th><th>Amount</th></tr></thead><tbody>${allocationRows}</tbody></table></div><p class="muted">AdWise provides decision support only. It has not changed an advertising budget.</p></section><section class="detail-section"><h2>Why this recommendation?</h2><p>${esc(activeCase?.rationale||'The source plan does not include a written rationale.')}</p><p><strong>Goal:</strong> ${esc(activeCase?.objective?.replaceAll('_',' ')||'Unavailable')} | ${esc(activeCase?.success_event||'Success measure unavailable')}</p><p><strong>Primary metric:</strong> ${esc(activeCase?.decision_metrics?.find(d=>d.primary)?.primary?.name||activeCase?.objective||'Unavailable')}.</p><p><strong>Guardrail:</strong> ${esc(activeCase?.secondary_metric||'Unavailable')} ${esc(activeCase?.secondary_operator||'')} ${activeCase?.secondary_limit==null?'limit unavailable':pct(activeCase.secondary_limit)}. Missing results remain unavailable, not zero.</p></section>${(failed.length||unresolved.length||!allocations.length||withheld.length||(activeCase?.unallocated||0)>0)?`<section class="detail-section"><h2>What needs attention</h2>${withheld.length?`<div class="quality-item error"><strong>Spending restricted</strong><p>${withheld.length} proposed placement(s) are held back because a measured quality limit failed.</p></div>`:''}${failed.length?`<div class="quality-item error"><strong>Quality check failed (${failed.length})</strong><p>A measured secondary metric is outside its required limit.</p></div>`:''}${unresolved.length?`<div class="quality-item warning"><strong>Evidence pending (${unresolved.length})</strong><p>Some measurements are incomplete or unavailable. Treat them as unknown.</p></div>`:''}${!allocations.length?'<div class="quality-item warning"><strong>No supported placement</strong><p>The plan leaves the decision budget unallocated.</p></div>':''}${(activeCase?.unallocated||0)>0?`<div class="quality-item">Budget held back: ${money(activeCase.unallocated)}. Follow the source rationale and quality limits.</div>`:''}</section>`:''}<details class="detail-section"><summary>View supporting evidence</summary><h3>Evidence references</h3>${evidenceEntries(activeCase)}<h3>Original metric records</h3>${metricRows||'<p>There are no measurement records in this plan.</p>'}<h3>Creative recommendations</h3>${activeCase?.creative?.length?activeCase.creative.map(x=>`<p><strong>${esc(x.element)}</strong>: ${esc(x.proposed_change)}${x.reference?` | Source: ${esc(x.reference)}`:''}</p>`).join(''):'<p>No creative recommendation was included in the source plan.</p>'}<h3>A/B experiments and comparisons</h3>${experimentEntries(activeCase?.comparisons||[])}<h3>Advertisement comparisons and placements</h3><div class="table-wrap"><table><thead><tr><th>Advertisement</th><th>Placement</th><th>Allocation</th></tr></thead><tbody>${allocations.map(a=>`<tr><td>${esc(adLabel(a.ad_variant_id))}<details><summary>Identifier</summary>${esc(a.ad_variant_id||'Unavailable')}</details></td><td>${esc(scopeLabel(a.scope?.scope_id))}<details><summary>Identifier</summary>${esc(a.scope?.scope_id||'Unavailable')}</details></td><td>${money(a.allocation_usd)}</td></tr>`).join('')}</tbody></table></div><p>Decision request identifier: <code>${esc(activeCase?.case_id||'Unavailable')}</code> | Campaign identifier: <code>${esc(campaign.id)}</code>.</p></details>`;
  }
  function importedCampaignDetail() {
    const campaign=campaigns().find(c=>c.id===state.selected);
    if(!campaign)return `${heading('Campaign not found','This campaign is not in the imported workspace.')}<button class="btn" data-page="campaigns">Back to campaigns</button>`;
    const rows=campaign.rows||[], spend=sumField(rows,'spend'), outcomes=sumField(rows,'outcomes');
    const fields=Object.keys(state.imported?.mapping||{}).filter(f=>rows.some(r=>Object.prototype.hasOwnProperty.call(r,f)));
    const headers=fields.filter(f=>rows.some(r=>Object.prototype.hasOwnProperty.call(r,f)));
    return `${heading(campaign.name,'Imported Data · descriptive CSV analysis','<button class="btn btn-sm" data-page="campaigns">← Campaigns</button>')}<div class="detail-hero"><div class="eyebrow">IMPORTED DATA</div><h2>${esc(campaign.name)}</h2><p class="page-subtitle">Imported workspace · ${number(rows.length)} CSV row(s)</p><div class="detail-kpis"><div class="detail-kpi"><small>Imported spend</small><strong>${money(spend)}</strong></div><div class="detail-kpi"><small>Outcomes</small><strong>${number(outcomes,2)}</strong></div><div class="detail-kpi"><small>Clicks</small><strong>${number(sumField(rows,'clicks'),2)}</strong></div><div class="detail-kpi"><small>Impressions</small><strong>${number(sumField(rows,'impressions'),2)}</strong></div></div></div><div class="panel"><h2>Imported records</h2><p class="muted tiny">Values are mapped CSV data. They are not verified outcomes or platform-connected live data.</p>${headers.length?`<div class="table-wrap"><table><thead><tr>${headers.map(h=>`<th>${esc(h.replaceAll('_',' '))}</th>`).join('')}</tr></thead><tbody>${rows.slice(0,200).map(row=>`<tr>${headers.map(h=>`<td>${esc(row[h]==null?'Unavailable':typeof row[h]==='number'?number(row[h],2):row[h])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>${rows.length>200?'<div class="pagination-note">Showing first 200 imported rows.</div>':''}`:empty('No mapped record fields','This import does not include displayable campaign metrics.')}</div>`;
  }
  function experimentEntries(entries) { if (!entries.length) return empty('No experiment records in this plan', 'No completed comparison or proposed test was included for this request.'); return entries.map(c => `<div class="experiment-card"><div><span class="badge ${c.status === 'analyzed' ? '' : 'warning'}">${esc(c.status)}</span> <strong>${esc(c.comparison_id || 'Proposed experiment')}</strong></div><p>Arms: ${esc((c.arms || []).join(' vs. '))}</p><p>Varied: ${esc((c.varied || []).join(', ') || 'Unavailable')} · Held fixed: ${esc((c.held_fixed || []).join(', ') || 'Unavailable')}</p><p>${esc(c.finding || c.decision_rule || 'Finding unavailable.')}</p></div>`).join(''); }
  function evidenceEntries(c) { if (!c?.evidence?.length) return empty('Evidence references unavailable', 'The output row does not cite individual source records.'); return `<div>${c.evidence.map(x => `<div class="evidence-item"><span class="evidence-id">${esc(x.source_id)}</span>${esc(x.detail)}</div>`).join('')}</div>`; }
  document.addEventListener('change', e => { if (e.target.id === 'detail-case') { state.detailCase = e.target.value; render(); } });
  function dataPage() {
    const imported=state.imported;
    const storageWarning=state.storageError?`<div class="quality-item error" role="alert">${esc(state.storageError)}</div>`:'';
    const importBody=state.preview?renderMapping():imported?`<div class="quality-list"><div class="quality-item ok">${number(imported.row_count)} rows | ${esc(imported.filename)} | Saved in this browser.</div><div class="quality-item">Mapped fields: ${esc(Object.keys(imported.mapping||{}).join(', ')||'none')}.</div></div><div class="action-row"><button class="btn" id="clear-import">Clear imported data</button></div>`:`<div class="upload-zone"><strong>Import a CSV file</strong><p>Columns are detected and familiar names are matched automatically. Review the sample, then confirm.</p><label class="btn btn-primary file-input-label" for="import-file" tabindex="0" role="button" aria-controls="import-file">Choose CSV file</label><input id="import-file" type="file" accept=".csv,text/csv"><p class="tiny muted">5 MB and 20,000 row limits. Your file stays in this browser; no advertising account is connected.</p></div>`;
    return `${heading('Data & Reports','Manage the data shown in AdWise and export a report.')}<div class="data-sections"><section class="panel"><h2>Current workspace</h2><p class="muted">Benchmark data is synthetic challenge data. Imported Data is your CSV and supports descriptive analysis only.</p><label for="workspace-select">Workspace</label><select class="control workspace-select" id="workspace-select"><option value="benchmark" ${state.mode==='benchmark'?'selected':''}>Benchmark: synthetic challenge data</option><option value="imported" ${state.mode==='imported'?'selected':''} ${imported?'':'disabled'}>Imported Data: user-provided CSV${imported?'':' (import a CSV first)'}</option></select><p class="tiny muted">${state.mode==='benchmark'?'Read-only challenge data; no campaign budgets are changed.':'Imported data remains separate and does not use benchmark recommendations.'}</p></section><section class="panel"><h2>Import CSV</h2><p class="muted">Columns are matched automatically. Missing fields remain unavailable.</p>${storageWarning}${importBody}</section><section class="panel"><h2>Export reports</h2><p class="muted">Exports use the selected workspace: ${state.mode==='benchmark'?'benchmark recommendations and source evidence':'descriptive imported data only'}.</p><div class="action-row"><button class="btn btn-primary" id="export-campaigns">Export campaign summary</button><button class="btn" id="export-recommendations">Export detailed report</button></div><p class="tiny muted">CSV formula prefixes are escaped. No live advertising platform is connected.</p></section></div>`;
  }
  async function loadImportFile(file) {
    if (!file) return;
    try { if (file.size > 5*1024*1024) throw new Error('CSV file is larger than the 5 MB limit.'); if (!file.name.toLowerCase().endsWith('.csv')) throw new Error('Choose a .csv file.'); state.fileText=await file.text(); state.fileName=file.name; const result=await postJSON('/api/import/preview',{filename:file.name,csv:state.fileText}); state.preview=result; render(); }
    catch(err) { toast(err.message||'Could not read this CSV.'); }
  }
  function renderMapping() {
    const p=state.preview;if(!p)return '';
    const mappings=p.mapping||p.suggested_mapping||{};
    const supported=['client','campaign','advertisement','spend','impressions','clicks','outcomes','platform','placement','audience','market','primary_metric','primary_value','secondary_metric','secondary_value','secondary_limit','experiment','variant'];
    const mapped=supported.filter(field=>mappings[field]).length,missing=[];
    if(!mappings.campaign)missing.push('Campaign name is not mapped, so records cannot be grouped by campaign.');
    if(!mappings.spend)missing.push('Spend is not mapped; spend totals will be unavailable.');
    if(!mappings.outcomes)missing.push('Outcomes are not mapped; outcome totals and cost per outcome will be unavailable.');
    return `<div class="quality-list"><div class="quality-item">Detected ${number(p.row_count)} rows and ${number(p.headers.length)} columns in <strong>${esc(p.filename)}</strong>. Automatically matched ${number(mapped)} familiar fields.</div>${p.warnings.map(w=>`<div class="quality-item warning">${esc(w)}</div>`).join('')}${missing.map(w=>`<div class="quality-item warning">${esc(w)}</div>`).join('')}</div><h3 style="margin-top:16px">Sample rows</h3><div class="quality-item">${p.rows.slice(0,3).map(r=>esc(Object.values(r).slice(0,5).join(' · '))).join('<br>')||'No sample rows.'}</div><details class="mapping-advanced"><summary>Review column mapping</summary><form id="mapping-form"><div class="mapping-grid">${supported.map(field=>`<div class="mapping-item"><label for="map-${field}">${esc(field.replaceAll('_',' '))}</label><select class="control" id="map-${field}" data-map-field="${field}" style="width:100%"><option value="">Not mapped</option>${p.headers.map(h=>`<option value="${esc(h)}" ${mappings[field]===h?'selected':''}>${esc(h)}</option>`).join('')}</select></div>`).join('')}</div></form></details><div class="action-row"><button class="btn btn-primary" id="confirm-import">Confirm import</button><button class="btn" id="cancel-import">Cancel</button></div>`;
  }
  async function confirmImport() {
    const mapping={}; document.querySelectorAll('[data-map-field]').forEach(select=>{if(select.value)mapping[select.dataset.mapField]=select.value;});
    try {
      const result=await postJSON('/api/import/preview',{filename:state.fileName,csv:state.fileText,mapping});
      if(result.errors?.length)throw new Error(result.errors.join(' '));
      const imported={filename:result.filename,row_count:result.row_count,mapping:result.mapping,rows:result.normalized,warnings:result.warnings,importedAt:new Date().toISOString()};
      await writeImportedWorkspace(imported);
      try { localStorage.removeItem('adwise-imported'); } catch {}
      state.imported=imported;state.storageError='';state.campaignQuery='';state.client='all';state.objective='all';state.attentionOnly=false;
      state.preview=null;state.mode='imported';saveWorkspaceMode('imported');navigate('overview');toast('CSV validated and saved in this browser. Imported Data remains separate from Benchmark.');
    } catch(err) {
      state.storageError=`Could not save the imported workspace. ${err.message||'Browser storage failed.'}`;
      toast(state.storageError);render();
    }
  }
  async function clearImport(){
    try {
      await removeImportedWorkspace();
      try { localStorage.removeItem('adwise-imported');localStorage.setItem('adwise-mode','benchmark'); } catch {}
      state.imported=null;state.storageError='';state.mode='benchmark';state.preview=null;render();toast('Imported workspace cleared from this browser.');
    } catch(err) {
      state.storageError=`Could not clear the imported workspace. ${err.message||'Browser storage failed.'}`;toast(state.storageError);render();
    }
  }
  function importAggregates(){
    const rows=state.imported?.rows||[],groups=new Map();
    rows.forEach((r,i)=>{
      const name=(r.campaign||'').trim()||'Unspecified campaign';
      const client=(r.client||'').trim()||'Imported workspace';
      const key=JSON.stringify([client,name]);
      const g=groups.get(key)||{id:`import-${i}`,name,client,cases:[],allocated:null,unallocated:null,recommendations:0,issues:0,experiments:0,rows:[]};
      g.rows.push(r);groups.set(key,g);
    });
    return [...groups.values()].map(g=>({...g,budget:sumField(g.rows,'spend'),cases:g.rows}));
  }

  function importedOverview(){
    const cs=importAggregates(),rows=state.imported?.rows||[];
    const needing=cs.filter(c=>!c.rows.some(r=>r.campaign)||!c.rows.some(r=>r.spend!=null)||!c.rows.some(r=>r.outcomes!=null)).length;
    const spend=sumField(rows,'spend');
    const gaps=rows.filter(r=>!r.campaign||r.spend==null&&r.outcomes==null).length;
    const actions=cs.filter(c=>!c.rows.some(r=>r.spend!=null)||!c.rows.some(r=>r.outcomes!=null)).slice(0,5);
    return `${heading('Good to see you','A descriptive summary of the CSV saved in this browser.',`<span class="source-label">${esc(state.imported.filename)} · Imported CSV</span>`)}<div class="grid metric-grid">${metric('Campaigns analysed',number(cs.length),'Groups from mapped campaign and client values','')}${metric('Campaigns needing attention',number(needing),'Campaigns missing mapped values','')}${metric('Recommendation allocation','Unavailable','Imported CSVs do not run the recommendation engine','')}${metric('Imported spend',money(spend),'Sum of mapped spend values','')}</div><div class="panel next-actions"><div class="panel-header"><div><h2>Your next actions</h2><p>Imported data supports descriptive analysis only; no campaign recommendation is generated.</p></div><button class="btn btn-primary" data-page="campaigns">Review campaigns</button></div>${actions.length?`<div class="action-list">${actions.map(c=>`<div class="action-row"><div><strong>${esc(c.name)}</strong><span class="campaign-client">${esc(c.client)} · Add or map available spend and outcome columns to enrich this summary.</span></div><a class="btn btn-sm" href="#campaigns/${encodeURIComponent(c.id)}" data-campaign="${esc(c.id)}">Review data</a></div>`).join('')}</div>`:`<div class="quality-item">${number(gaps)} row(s) have missing campaign, spend, or outcome values. Missing values remain unavailable.</div>`}</div>`;
  }
  function sumField(rows,field){const vals=rows.map(r=>r[field]).filter(v=>typeof v==='number'&&Number.isFinite(v));return vals.length?vals.reduce((a,b)=>a+b,0):null;}
  function csvEscape(value){let s=value==null?'':typeof value==='object'?JSON.stringify(value):String(value);if(/^[\s\t\r]*[=+@-]/.test(s))s="'"+s;return `"${s.replaceAll('"','""')}"`;}
  function download(name, headers, rows){const csv=[headers,...rows].map(r=>r.map(csvEscape).join(',')).join('\r\n');const blob=new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'});const a=document.createElement('a'),url=URL.createObjectURL(blob);a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);toast(`${name} downloaded.`);}
  function exportCampaigns(){
    const cs=state.mode==='benchmark'?campaigns():importAggregates();
    if(state.mode==='imported')download('adwise-imported-campaign-summary.csv',['campaign','workspace','imported_spend_usd','imported_row_count'],cs.map(c=>[c.name,c.client,c.budget,c.cases.length]));
    else download('adwise-benchmark-campaign-summary.csv',['campaign','client','request_budget_usd','recommended_allocation_usd','unallocated_budget_usd','recommendation_count','request_count'],cs.map(c=>[c.name,c.client,c.budget,c.allocated,c.unallocated,c.recommendations,c.cases.length]));
  }
  function exportRecommendations(){if(state.mode==='imported'){download('adwise-imported-data.csv',Object.keys(state.imported?.rows?.[0]||{}), (state.imported?.rows||[]).map(r=>Object.values(r)));return;}const rows=allCases().map(c=>[c.client,c.campaign,c.case_id,c.as_of,c.budget,c.objective,c.allocations,c.unallocated,c.decision_metrics,c.comparisons,c.evidence,c.rationale]);download('adwise-benchmark-recommendations.csv',['client','campaign','case_id','as_of','budget_usd','objective','allocations_json','unallocated_budget_usd','decision_metrics_json','comparisons_json','evidence_refs_json','rationale'],rows);}
  function render(){setModeHeader();const page=state.page;if(page==='overview')app.innerHTML=overview();else if(page==='client-detail')app.innerHTML=clientDetailPage();else if(page==='campaigns')app.innerHTML=campaignPage();else if(page==='campaign-detail')app.innerHTML=detailPage();else if(page==='data')app.innerHTML=dataPage();else {state.page='overview';app.innerHTML=overview();} }
  async function postJSON(url, body){const res=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await res.json();if(!res.ok)throw new Error(data.error||`Request failed (${res.status})`);return data;}
  function toast(msg){document.querySelector('.toast')?.remove();const node=document.createElement('div');node.className='toast';node.textContent=msg;document.body.append(node);setTimeout(()=>node.remove(),3200);}
  async function init(){
    try {
      const response=await fetch('/api/benchmark',{cache:'no-store'}),data=await response.json();
      if(!response.ok)throw new Error(data.error||'Benchmark unavailable');
      state.benchmark=data;
      try {
        state.imported=await readImportedWorkspace();
        if(state.imported&&localStorage.getItem('adwise-mode')==='imported')state.mode='imported';
      } catch(err) {
        state.storageError=`Imported browser data could not be opened. ${err.message||''}`;
      }
      const hash=decodeURIComponent(location.hash.slice(1));
      if(hash.startsWith('campaigns/')){state.selected=hash.slice('campaigns/'.length);state.page='campaign-detail';}
      else if(hash.startsWith('clients/')){state.selectedClient=hash.slice('clients/'.length);state.page='client-detail';}
      else if(['overview','campaigns','data'].includes(hash))state.page=hash;
      else if(['settings','reports'].includes(hash))state.page='data';
      else if(['clients','performance','experiments'].includes(hash))state.page='campaigns';
      syncNavigation(state.page);
      render();
      if(state.storageError)toast(state.storageError);
    } catch(err) {
      app.innerHTML=`${heading('Workspace unavailable','AdWise could not load the local dataset.')}<div class="panel"><div class="quality-item error">${esc(err.message||'Start the local UI server from the repository root.')}</div><div class="quality-item">Command: <code>python ui/server.py</code></div></div>`;
    }
  }
  window.addEventListener('hashchange',()=>{
    const hash=decodeURIComponent(location.hash.slice(1));
    if(hash.startsWith('campaigns/')){state.selected=hash.slice('campaigns/'.length);state.page='campaign-detail';syncNavigation(state.page);render();}
    else if(hash.startsWith('clients/')){state.selectedClient=hash.slice('clients/'.length);state.page='client-detail';syncNavigation(state.page);render();}
    else if(['overview','campaigns','data','settings','reports','clients','performance','experiments'].includes(hash))navigate(hash);
  });

  init();
})();
