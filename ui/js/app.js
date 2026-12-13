(() => {
  'use strict';
  const $ = (selector, root = document) => root.querySelector(selector);
  const app = $('#app');
  const state = { attentionOnly:false, benchmark: null, mode: 'benchmark', page: 'overview', selected: null, selectedClient: '', search: '', campaignQuery: '', client: 'all', objective: 'all', sort: 'name', imported: null, preview: null, fileText: '', fileName: '', storageError: '' };
  const number = (n, digits = 0) => n == null || !Number.isFinite(Number(n)) ? 'Unavailable' : new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(Number(n));
  const money = n => n == null || !Number.isFinite(Number(n)) ? 'Unavailable' : new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }).format(Number(n));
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
  function setWorkspaceMode(mode) { state.mode=mode;saveWorkspaceMode(mode);state.client='all';state.objective='all';state.campaignQuery='';state.attentionOnly=false;state.sort='name';navigate('overview'); }
  const setTheme = theme => { document.documentElement.dataset.theme = theme; try { localStorage.setItem('adwise-theme', theme); } catch { toast('Theme changed, but this browser could not save the preference.'); } $('#theme-toggle').textContent = theme === 'dark' ? '☀' : '◐'; $('#theme-toggle').setAttribute('aria-label', `Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`); if($('#theme-setting'))$('#theme-setting').checked=theme==='dark'; if($('#theme-status'))$('#theme-status').textContent=theme==='dark'?'Dark':'Light'; };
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
    if (open) { e.preventDefault(); state.selected = open.dataset.campaign; navigate('campaign-detail'); }
    const clientOpen = e.target.closest('[data-client]');
    if (clientOpen && state.page === 'clients') { state.selectedClient = clientOpen.dataset.client; navigate('client-detail'); }
  });
  document.addEventListener('change', e => {
    if (e.target.id === 'client-filter') { state.client = e.target.value; render(); }
    if (e.target.id === 'objective-filter') { state.objective = e.target.value; render(); }
    if (e.target.id === 'sort-filter') { state.sort = e.target.value; render(); }
    if (e.target.id === 'import-file') loadImportFile(e.target.files?.[0]);
    if (e.target.id === 'theme-setting') setTheme(e.target.checked ? 'dark' : 'light');
    if (e.target.id === 'mapping-form') e.preventDefault();
  });
  document.addEventListener('input', e => { if (e.target.id === 'campaign-filter') { state.campaignQuery = e.target.value.toLowerCase(); updateCampaignRows(); } });
  document.addEventListener('click', e => {
    if (e.target.closest('#confirm-import')) confirmImport();
    if (e.target.closest('#cancel-import')) { state.preview = null; render(); }
    if (e.target.closest('#clear-import') && window.confirm('Clear the imported CSV from this browser?')) clearImport();
    if (e.target.closest('#export-campaigns')) exportCampaigns();
    if (e.target.closest('#export-recommendations')) exportRecommendations();
    if (e.target.closest('#switch-benchmark')) setWorkspaceMode('benchmark');
    if (e.target.closest('#switch-imported-mode')&&state.imported) setWorkspaceMode('imported');
  });

  function navigate(page) {
    state.page = page;
    if (page === 'campaign-detail' && !state.selected) page = state.page = 'campaigns';
    location.hash = page === 'campaign-detail' ? `campaigns/${encodeURIComponent(state.selected)}` : page === 'client-detail' ? `clients/${encodeURIComponent(state.selectedClient)}` : page;
    syncNavigation(page);
    render();
  }
  function syncNavigation(page) {
    $('#page-name').textContent = ({ overview: 'Overview', clients: 'Campaigns', 'client-detail': 'Campaign detail', campaigns: 'Campaigns', 'campaign-detail': 'Campaign recommendation', performance: 'Campaigns', experiments: 'Campaigns', data: 'Data & Reports', reports: 'Data & Reports', settings: 'Settings' })[page] || 'Overview';
    const navPage = ['clients','client-detail','campaign-detail','performance','experiments'].includes(page) ? 'campaigns' : page === 'reports' ? 'data' : page;
    document.querySelectorAll('.nav-list a').forEach(a => a.classList.toggle('active', a.dataset.page === navPage));
    $('#sidebar').classList.remove('open');
  }
  function setModeHeader() {
    const mode = state.mode === 'benchmark' ? 'Benchmark' : 'Imported Data';
    $('#mode-chip').textContent = mode;
  }
  const pageTitles = { overview: ['Good to see you.', 'A clear view of campaign decisions and the evidence behind them.'], clients: ['Clients', 'Explore client workspaces derived from the selected dataset.'], campaigns: ['Campaigns', 'Review objectives, budgets, recommendations, and evidence.'], performance: ['Performance', 'Compare measured outcomes and available budget evidence.'], experiments: ['Experiments', 'Review recorded comparisons and their reported results.'], data: ['Data sources', 'Choose a dataset workspace or import a CSV for separate analysis.'], reports: ['Reports', 'Export a useful snapshot of the data currently in view.'], settings: ['Settings', 'Set your workspace display and data preferences.'] };
  function heading(title, subtitle, action = '') { return `<div class="page-heading"><div><div class="eyebrow">${state.mode === 'benchmark' ? 'SYNTHETIC DATA WORKSPACE' : 'SEPARATE CSV WORKSPACE'}</div><h1>${esc(title)}</h1><p class="page-subtitle">${esc(subtitle)}</p></div>${action ? `<div class="heading-actions">${action}</div>` : ''}</div>`; }
  function metric(label, value, foot, icon) { return `<article class="metric-card"><div class="metric-top"><span>${esc(label)}</span><span class="metric-symbol">${icon}</span></div><div class="metric-value">${esc(value)}</div><div class="metric-foot">${foot}</div></article>`; }
  function campaignAttention(c) {
    const cases=c.cases||[];
    if(c.issues>0 || cases.some(k=>(k.decision_metrics||[]).some(d=>d.secondary?.meets_limit===false)))return {rank:0,label:'Guardrail failed',description:'A reported secondary metric fails its limit.'};
    if(cases.some(k=>(k.decision_metrics||[]).some(d=>[null,'pending','partial_window','projected','unavailable'].includes(d.primary?.status)||[null,'pending','partial_window','projected','unavailable'].includes(d.secondary?.status))))return {rank:1,label:'Evidence needs review',description:'Some measurements are unresolved or unavailable.'};
    if(!c.recommendations || !cases.some(k=>(k.allocations||[]).length))return {rank:2,label:'No fundable placement',description:'The available plan leaves the budget unallocated.'};
    return {rank:3,label:'Recommendation available',description:'Review the proposed allocation and supporting rationale.'};
  }
  function panel(title, subtitle, content, action = '') { return `<section class="panel"><div class="panel-header"><div><h2>${esc(title)}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}</div>${action}</div>${content}</section>`; }
  function recommendationRows(items, limit = 5) {
    const rows = items.flatMap(c => c.cases.map(k => ({ campaign: c, item: k }))).filter(x => x.item.allocations.length).slice(0, limit);
    return rows.length ? `<div class="recommendation-list">${rows.map(({ campaign: c, item: k }) => `<div class="recommendation"><div><div class="rec-title">${esc(c.name)} <span class="muted">· ${esc(k.allocations.map(a => adLabel(a.ad_variant_id)).join(', '))}</span></div><div class="rec-meta">${esc(c.client)} · ${esc(k.as_of)} · ${esc(k.objective.replaceAll('_', ' '))}</div></div><div class="rec-amount">${money(k.allocations.reduce((s, a) => s + (a.allocation_usd || 0), 0))}</div></div>`).join('')}</div>` : empty('No recommendations available', 'The selected data does not contain recommendation records.');
  }
  function overview() {
    const items=campaigns(), imported=state.mode==='imported';
    if(imported)return importedOverview();
    const attention=items.map(c=>({campaign:c,...campaignAttention(c)})).sort((a,b)=>a.rank-b.rank||a.campaign.name.localeCompare(b.campaign.name));
    const needs=attention.filter(x=>x.rank<3).length;
    const allocation=items.reduce((n,c)=>n+(c.allocated||0),0),unallocated=items.reduce((n,c)=>n+(c.unallocated||0),0);
    const actions=attention.slice(0,6);
    return `${heading('Good to see you','Here is what needs a look across your campaigns.',`<span class="source-label">${esc(state.benchmark.notice)}</span>`)}<div class="grid metric-grid">${metric('Campaigns analysed',number(items.length),'Campaigns in this benchmark','')}${metric('Campaigns needing attention',number(needs),'Failed, unresolved, or unfunded decisions','')}${metric('Recommended budget allocation',money(allocation),'From available recommendation records','')}${metric('Budget left unallocated',money(unallocated),'Held back in the source plans','')}</div><div class="panel next-actions"><div class="panel-header"><div><h2>Your next actions</h2><p>Start with failed guardrails and unresolved evidence.</p></div><button class="btn btn-primary" id="review-recommendations">Review recommendations</button></div>${actions.length?`<div class="action-list">${actions.map(x=>`<div class="action-row"><div><strong>${esc(x.campaign.name)}</strong><span class="campaign-client">${esc(x.campaign.client)} · ${esc(x.label)} · ${esc(x.description)}</span></div><a class="btn btn-sm" href="#campaigns/${encodeURIComponent(x.campaign.id)}" data-campaign="${esc(x.campaign.id)}">Review campaign</a></div>`).join('')}</div>`:empty('All caught up','There are no benchmark campaign decisions to review.')}</div>`;
  }
  function empty(title, text) { return `<div class="empty-state"><div class="empty-icon">◌</div><h3>${esc(title)}</h3><div>${esc(text)}</div></div>`; }
  function attentionTable(items) {
    const rows = items.filter(c => c.issues).sort((a, b) => b.issues - a.issues).slice(0, 5);
    if (!rows.length) return empty('No failed guardrail checks', 'There are no explicit secondary metric failures in the loaded recommendations.');
    return `<div class="table-wrap"><table><thead><tr><th>Campaign</th><th>Client</th><th>Flags</th></tr></thead><tbody>${rows.map(c => `<tr><td><a class="table-link" data-campaign="${esc(c.id)}">${esc(c.name)}</a></td><td>${esc(c.client)}</td><td><span class="badge warning">${c.issues} failed</span></td></tr>`).join('')}</tbody></table></div>`;
  }
  function clientsPage() {
    const grouped=new Map();
    campaigns().forEach(c=>{
      const item=grouped.get(c.client)||{name:c.client,campaigns:[],budget:0,hasBudget:false,allocated:0};
      item.campaigns.push(c);
      if(c.budget!=null){item.budget+=c.budget;item.hasBudget=true;}
      if(c.allocated!=null)item.allocated+=c.allocated;
      grouped.set(c.client,item);
    });
    const list=[...grouped.values()].filter(c=>!state.search||c.name.toLowerCase().includes(state.search));
    return `${heading(...pageTitles.clients)}<div class="grid client-grid">${list.length?list.map(c=>`<button type="button" class="campaign-card client-card" data-client="${esc(c.name)}"><div class="client-avatar">${esc(c.name.slice(0,1).toUpperCase())}</div><h2>${esc(c.name)}</h2><p>${c.campaigns.length} campaign${c.campaigns.length===1?'':'s'} · ${c.hasBudget?money(c.budget):'Unavailable'} ${state.mode==='benchmark'?'total request budget':'imported spend'}</p><div class="client-foot"><span>${state.mode==='benchmark'?money(c.allocated)+' recommended':'Imported data'}</span><span>Open client →</span></div></button>`).join(''):empty('No matching clients','Try another search term.')}</div>`;
  }
  function clientDetailPage() {
    const client=state.selectedClient;
    const items=campaigns().filter(c=>c.client===client);
    if(!items.length)return `${heading('Client not found','This client is not present in the selected workspace.')}<button class="btn" data-page="clients">Back to clients</button>`;
    const imported=state.mode==='imported';
    const spend=imported?sumField(items.flatMap(c=>c.rows||[]),'spend'):null;
    const cases=items.flatMap(c=>c.cases||[]);
    const decisions=imported?[]:cases.flatMap(c=>c.decision_metrics||[]);
    const primary=decisions.filter(d=>d.primary?.value!=null).length;
    const allocations=imported?null:items.reduce((sum,c)=>sum+(c.allocated||0),0);
    const cards=items.map(c=>`<article class="campaign-card client-campaign"><div><div class="campaign-title"><a class="table-link" data-campaign="${esc(c.id)}">${esc(c.name)}</a></div><div class="campaign-client">${imported?`${number(c.rows.length)} imported row(s)`: `${number(c.cases.length)} scored decision(s)`}</div></div><div class="client-foot"><span>${imported?money(c.budget)+' imported spend':money(c.allocated)+' recommended'}</span><a class="table-link" data-campaign="${esc(c.id)}">Open →</a></div></article>`).join('');
    return `${heading(client,`${number(items.length)} associated campaign(s)`, '<button class="btn btn-sm" data-page="clients">← Clients</button>')}<div class="grid metric-grid">${metric('Campaigns',number(items.length),'From the selected workspace','▤')}${metric(imported?'Imported spend':'Request budget',money(imported?spend:items.reduce((sum,c)=>sum+(c.budget||0),0)),imported?'Sum of mapped spend values':'Sum of scored request budgets','◎')}${metric(imported?'Imported rows':'Recommended allocation',number(imported?cases.length:allocations,imported?0:2),imported?'CSV rows associated with this client':'From the generated recommendation output','↗')}${metric('Primary metric records',imported?'Unavailable':number(primary),imported?'Not derived from imported CSVs':'Rows with a reported primary value','⌁')}</div><div class="grid client-campaign-list">${cards}</div>${imported?'<div class="quality-item section-gap">Imported Data. Client names come from the mapped CSV column; when absent, rows use the “Imported workspace” label.</div>':''}`;
  }
  function campaignPage() {
    const imported=state.mode==='imported';
    let items=campaigns().filter(c=>(!state.client||state.client==='all'||c.client===state.client)&&(!state.objective||state.objective==='all'||c.cases.some(k=>k.objective===state.objective))&&(!state.campaignQuery||`${c.name} ${c.client}`.toLowerCase().includes(state.campaignQuery))&&(!state.attentionOnly||(state.mode==='benchmark'&&campaignAttention(c).rank<3)));
    items.sort((a,b)=>state.sort==='budget'?(b.budget||0)-(a.budget||0):a.name.localeCompare(b.name));
    const clients=[...new Set(campaigns().map(c=>c.client).filter(Boolean))].sort(),objectives=[...new Set(allCases().map(c=>c.objective).filter(Boolean))].sort();
    const rows=items.map(c=>campaignRow(c,imported)).join('');
    return `${heading('Campaigns',imported?'Explore descriptive results from your CSV. No recommendation is generated for imported data.':'Search campaigns and open a decision to understand its recommendation.')}<div class="filters"><label class="sr-only" for="campaign-filter">Search campaigns or clients</label><input id="campaign-filter" class="control filter-search" type="search" value="${esc(state.campaignQuery)}" placeholder="Search campaigns or clients"><label class="sr-only" for="client-filter">Filter by client</label><select class="control" id="client-filter"><option value="all">All clients</option>${clients.map(c=>`<option value="${esc(c)}" ${state.client===c?'selected':''}>${esc(c)}</option>`).join('')}</select>${imported?'':`<label class="sr-only" for="objective-filter">Filter by objective</label><select class="control" id="objective-filter"><option value="all">All objectives</option>${objectives.map(o=>`<option value="${esc(o)}" ${state.objective===o?'selected':''}>${esc(o.replaceAll('_',' '))}</option>`).join('')}</select>`}<label class="sr-only" for="sort-filter">Sort campaigns</label><select class="control" id="sort-filter"><option value="name" ${state.sort==='name'?'selected':''}>Sort: name</option><option value="budget" ${state.sort==='budget'?'selected':''}>Sort: ${imported?'spend':'budget'}</option></select>${state.attentionOnly?'<button class="btn" id="show-all-campaigns">Show all campaigns</button>':''}<span class="results-count">${number(items.length)} campaigns</span></div><div class="table-wrap"><table><thead><tr><th>Campaign</th><th>Client</th><th>Primary objective</th><th>Recommended allocation</th><th>Status</th><th></th></tr></thead><tbody id="campaign-table-body">${rows||'<tr><td colspan="6">No campaigns match these filters.</td></tr>'}</tbody></table></div><p class="pagination-note">${imported?'Imported CSVs support descriptive analysis only; no benchmark recommendation is shown.':'Amounts reflect source plans. AdWise does not change advertising accounts or budgets.'}</p>`;
  }
  function campaignRow(c,imported=state.mode==='imported') {const href=`#campaigns/${encodeURIComponent(c.id)}`,a=imported?null:campaignAttention(c);return `<tr><td><a class="table-link" href="${href}" data-campaign="${esc(c.id)}">${esc(c.name)}</a></td><td><a class="table-link" href="#clients/${encodeURIComponent(c.client||'')}" data-client="${esc(c.client||'')}">${esc(c.client||'Unavailable')}</a></td><td>${esc(imported?'Descriptive CSV':(c.cases[0]?.objective?.replaceAll('_',' ')||'Unavailable'))}</td><td>${imported?'Unavailable':money(c.allocated)}</td><td><span class="badge ${imported?'neutral':a.rank<2?'warning':''}">${imported?'Descriptive only':esc(a.label)}</span></td><td><a class="btn btn-sm" href="${href}" data-campaign="${esc(c.id)}">${imported?'View details':'View recommendation'}</a></td></tr>`;}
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
    const allocated=safeAllocations.reduce((sum,a)=>sum+(a.allocation_usd||0),0);
    const caseOptions=[...cases].sort((a,b)=>(b.as_of||'').localeCompare(a.as_of||'')).map(k=>`<option value="${esc(k.case_id)}" ${k.case_id===activeCase?.case_id?'selected':''}>${esc(k.as_of||'Decision date unavailable')} ? ${money(k.budget)}</option>`).join('');
    const metricRows=decisions.map(d=>`<div class="quality-item"><strong>${esc(adLabel(d.ad_variant_id))}</strong><p>Primary metric: ${esc(d.primary?.name||'Unavailable')} ? ${d.primary?.value==null?'Unavailable':esc(number(d.primary.value,2))} (${esc(d.primary?.status||'status unavailable')})</p><p>Guardrail: ${esc(d.secondary?.name||activeCase?.secondary_metric||'Unavailable')} ? ${d.secondary?.value==null?'Unavailable':esc(number(d.secondary.value,2))}; ${d.secondary?.meets_limit===false?'Failed':d.secondary?.meets_limit===true?'Met':'not established'}.</p></div>`).join('');
    const allocationRows=safeAllocations.length?safeAllocations.map(a=>`<tr><td>${esc(adLabel(a.ad_variant_id))}</td><td>${esc(scopeLabel(a.scope?.scope_id))}</td><td>${money(a.allocation_usd)}</td></tr>`).join(''):'<tr><td colspan="3">No placement is funded in this plan.</td></tr>';
    return `${heading(campaign.name,`${campaign.client} · ${esc(activeCase?.objective?.replaceAll('_',' ')||'Objective unavailable')}`,'<a class="btn btn-sm" href="#campaigns" data-page="campaigns">Back to campaigns</a>')}<div class="filters"><label for="detail-case">Decision date</label><select id="detail-case" class="control">${caseOptions}</select></div><section class="detail-section"><div class="eyebrow">A · THE RECOMMENDATION</div><div class="grid metric-grid detail-kpis">${metric('Recommended allocation',money(allocated),'From the available plan','')}${metric('Left unallocated',money((activeCase?.unallocated||0)+withheld.reduce((n,a)=>n+(a.allocation_usd||0),0)),'Budget held back by the source plan or guardrail review','')}${metric('Recommendation status',withheld.length||unresolved.length?'Needs review':allocations.length?'Available':'No placement funded',withheld.length?'A failed-guardrail placement is withheld':unresolved.length?'Evidence is incomplete':'As recorded in the source plan','')}${metric('Decision date',activeCase?.as_of||'Unavailable','Latest date selected by default','')}</div>${withheld.length?`<div class="quality-item error" role="alert">${withheld.length} proposed placement(s) match a failed guardrail and are withheld from the displayed recommendation. Review source details before acting.</div>`:''}<div class="table-wrap"><table><thead><tr><th>Placement</th><th>Where it would run</th><th>Amount</th></tr></thead><tbody>${allocationRows}</tbody></table></div><p class="muted">AdWise provides decision support only. It has not changed an advertising budget.</p></section><section class="detail-section"><h2>B ? Why AdWise recommends this</h2><p>${esc(activeCase?.rationale||'The source plan does not include a written rationale.')}</p><p><strong>Goal:</strong> ${esc(activeCase?.objective?.replaceAll('_',' ')||'Unavailable')} ? ${esc(activeCase?.success_event||'Success measure unavailable')}</p><p><strong>Primary metric:</strong> ${esc(activeCase?.decision_metrics?.find(d=>d.primary)?.primary?.name||activeCase?.objective||'Unavailable')}.</p><p><strong>Guardrail:</strong> ${esc(activeCase?.secondary_metric||'Unavailable')} ${esc(activeCase?.secondary_operator||'')} ${activeCase?.secondary_limit==null?'limit unavailable':pct(activeCase.secondary_limit)}. Missing results remain unavailable, not zero.</p><details class="evidence-reveal"><summary>Why this recommendation?</summary><p>Source evidence recorded for this decision:</p>${evidenceEntries(activeCase)}</details></section><section class="detail-section"><h2>C ? What should be watched</h2>${failed.length?`<div class="quality-item error"><strong>Failed guardrails (${failed.length})</strong><p>At least one measured secondary metric is outside its required limit.</p></div>`:''}${unresolved.length?`<div class="quality-item warning"><strong>Unresolved or missing evidence (${unresolved.length})</strong><p>Some measurements are pending, incomplete, or unavailable. Treat them as unknown.</p></div>`:''}${!allocations.length?'<div class="quality-item warning"><strong>No fundable placement</strong><p>The plan leaves the decision budget unallocated.</p></div>':''}${!failed.length&&!unresolved.length&&allocations.length?'<div class="quality-item ok">No failed or unresolved guardrail is recorded for this decision.</div>':''}<div class="quality-item">Amount left unallocated: ${money(activeCase?.unallocated)}. Any restrictions are reflected in the source allocation and rationale.</div></section><details class="detail-section"><summary>D ? More details</summary><h3>Metric records</h3>${metricRows||'<p>There are no measurement records in this plan.</p>'}<h3>Creative recommendations</h3>${activeCase?.creative?.length?activeCase.creative.map(x=>`<p><strong>${esc(x.element)}</strong>: ${esc(x.proposed_change)}${x.reference?` ? Source: ${esc(x.reference)}`:''}</p>`).join(''):'<p>No creative recommendation was included in the source plan.</p>'}<h3>Comparisons and experiments</h3>${experimentEntries(activeCase?.comparisons||[])}<h3>Advertisement and placement details</h3><div class="table-wrap"><table><thead><tr><th>Advertisement</th><th>Placement</th><th>Allocation</th></tr></thead><tbody>${allocations.map(a=>`<tr><td>${esc(adLabel(a.ad_variant_id))}<details><summary>Identifier</summary>${esc(a.ad_variant_id||'Unavailable')}</details></td><td>${esc(scopeLabel(a.scope?.scope_id))}<details><summary>Identifier</summary>${esc(a.scope?.scope_id||'Unavailable')}</details></td><td>${money(a.allocation_usd)}</td></tr>`).join('')}</tbody></table></div><p>Decision request identifier: <code>${esc(activeCase?.case_id||'Unavailable')}</code> ? Campaign identifier: <code>${esc(campaign.id)}</code>.</p></details>`;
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
  function performancePage() {
    if (state.mode === 'imported') return importedPerformance();
    const items = campaigns();
    const ranked = [...items].sort((a, b) => b.allocated - a.allocated).slice(0, 10);
    const max = Math.max(1, ...ranked.map(c => c.budget));
    const chart = ranked.length ? `<div class="bar-list">${ranked.map(c => `<div class="bar-row"><span title="${esc(c.name)}">${esc(c.client)}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, c.allocated / max * 100)}%"></div></div><strong>${money(c.allocated)}</strong></div>`).join('')}</div>` : empty('No chartable values', 'Budget allocation values are unavailable.');
    const primaryValues = allCases().flatMap(c => c.decision_metrics.map(d => ({ name: d.primary?.name, value: d.primary?.value, status: d.primary?.status, campaign: c.campaign })));
    const secondary = allCases().flatMap(c => c.decision_metrics.map(d => d.secondary)).filter(Boolean);
    return `${heading(...pageTitles.performance)}<div class="grid metric-grid">${metric('Campaign budgets', money(items.reduce((s,c)=>s+c.budget,0)), 'Across benchmark request rows', '◎')}${metric('Recommended allocation', money(items.reduce((s,c)=>s+c.allocated,0)), 'Output allocations only', '↗')}${metric('Metric records', number(primaryValues.length), 'Primary and secondary values shown per ad/placement', '⌁')}${metric('Failed guardrail checks', number(secondary.filter(s=>s.meets_limit===false).length), 'Only explicitly failed checks', '⚑')}</div><div class="grid overview-grid">${panel('Recommended allocation by campaign', 'USD allocations from scored output; this is not a time series.', chart)}${panel('Metric availability', 'Primary performance values are grouped by status.', `<div class="bar-list">${['confirmed','pending','partial_window','projected','unavailable'].map(s=>{const count=primaryValues.filter(v=>v.status===s).length;const width=primaryValues.length?count/primaryValues.length*100:0;return `<div class="bar-row"><span>${s.replaceAll('_',' ')}</span><div class="bar-track"><div class="bar-fill ${s==='confirmed'?'':'teal'}" style="width:${width}%"></div></div><strong>${number(count)}</strong></div>`}).join('')}</div>`)}</div><div class="grid two-column section-gap">${panel('Primary metric names', 'Actual metric definitions in source recommendations.', listCounts(primaryValues.map(x=>x.name || 'Unavailable')))}${panel('Secondary guardrail status', 'Unresolved values remain separate from confirmed passes.', `<div class="experiment-summary">${['true','false','null'].map((s,i)=>`<div class="mini-stat"><strong>${number(secondary.filter(v=>String(v.meets_limit)===s).length)}</strong><span>${['Meets limit','Fails limit','Not established'][i]}</span></div>`).join('')}</div>`)}</div>`;
  }
  function listCounts(values) { const counts = new Map(); values.forEach(v => counts.set(v, (counts.get(v)||0)+1)); const entries = [...counts].sort((a,b)=>b[1]-a[1]).slice(0,7); return entries.length?`<div class="bar-list">${entries.map(([n,v])=>`<div class="bar-row"><span>${esc(n)}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100,v/Math.max(...entries.map(x=>x[1]))*100)}%"></div></div><strong>${number(v)}</strong></div>`).join('')}</div>`:empty('No metrics','No measured metric names are available.'); }
  function importedExperimentsPage() {
    const rows=(state.imported?.rows||[]).filter(r=>r.experiment||r.variant);
    if(!rows.length)return `${heading(...pageTitles.experiments)}${empty('No experiment columns mapped','Map experiment and variant columns in Data Sources to inspect imported test rows.')}`;
    const groups=new Map();
    rows.forEach(row=>{const name=(row.experiment||'Experiment name unavailable').trim();const group=groups.get(name)||{name,rows:[]};group.rows.push(row);groups.set(name,group);});
    return `${heading(...pageTitles.experiments)}<div class="quality-item">Imported Data · descriptive CSV records. Assignment design, comparable audiences, reporting maturity, and statistical support have not been established; no winning variant is inferred.</div><div class="experiment-summary section-gap"><div class="mini-stat"><strong>${number(rows.length)}</strong><span>Imported experiment rows</span></div><div class="mini-stat"><strong>${number(groups.size)}</strong><span>Experiment labels</span></div><div class="mini-stat"><strong>${number(new Set(rows.map(r=>r.variant).filter(Boolean)).size)}</strong><span>Variant labels</span></div></div><div class="grid">${[...groups.values()].map(group=>`<section class="panel"><h2>${esc(group.name)}</h2><p class="muted tiny">${number(group.rows.length)} imported row(s); variants: ${esc([...new Set(group.rows.map(r=>r.variant).filter(Boolean))].join(', ')||'Unavailable')}</p><div class="table-wrap"><table><thead><tr><th>Variant</th><th>Primary metric</th><th>Primary value</th><th>Secondary metric</th><th>Secondary value</th></tr></thead><tbody>${group.rows.map(r=>`<tr><td>${esc(r.variant||'Unavailable')}</td><td>${esc(r.primary_metric||'Unavailable')}</td><td>${r.primary_value==null?'Unavailable':esc(number(r.primary_value,2))}</td><td>${esc(r.secondary_metric||'Unavailable')}</td><td>${r.secondary_value==null?'Unavailable':esc(number(r.secondary_value,2))}</td></tr>`).join('')}</tbody></table></div></section>`).join('')}</div>`;
  }
  function experimentsPage() {
    if (state.mode === 'imported') return importedExperimentsPage();
    const entries = allCases().flatMap(c => c.comparisons.map(x => ({...x,campaign:c.campaign,client:c.client,case_id:c.case_id,as_of:c.as_of}))).sort((a,b)=>(b.as_of||'').localeCompare(a.as_of||''));
    const analyzed=entries.filter(x=>x.status==='analyzed').length, proposed=entries.filter(x=>x.status==='proposed').length;
    return `${heading(...pageTitles.experiments)}<div class="experiment-summary"><div class="mini-stat"><strong>${number(entries.length)}</strong><span>Comparison records</span></div><div class="mini-stat"><strong>${number(analyzed)}</strong><span>Completed comparisons</span></div><div class="mini-stat"><strong>${number(proposed)}</strong><span>Proposed tests</span></div></div><div class="panel"><div class="panel-header"><div><h2>Comparison library</h2><p>Findings and proposals recorded in the actual benchmark output.</p></div></div>${entries.length?entries.slice(0,150).map(c=>`<div class="experiment-card"><div class="panel-header"><div><span class="badge ${c.status==='analyzed'?'':'warning'}">${esc(c.status)}</span> <strong>${esc(c.comparison_id||'Proposed test')}</strong><div class="rec-meta">${esc(c.client)} · ${esc(c.campaign)} · cutoff ${esc(c.as_of)}</div></div><a class="table-link" data-campaign="${esc(c.campaign_id||findCampaignId(c.campaign))}">Campaign →</a></div><p><b>Arms:</b> ${esc((c.arms||[]).join(' vs. '))}</p><p><b>Varied:</b> ${esc((c.varied||[]).join(', ')||'Unavailable')}</p><p><b>Held fixed:</b> ${esc((c.held_fixed||[]).join(', ')||'Unavailable')}</p><p>${esc(c.finding||c.decision_rule||'Finding unavailable.')}</p></div>`).join(''):empty('No comparisons available','The source output contains no completed comparisons or proposed tests.')}</div>`;
  }
  function findCampaignId(name) { return campaigns().find(c=>c.name===name)?.id||''; }
  function dataPage() {
    const imported=state.imported;
    const storageWarning=state.storageError?`<div class="quality-item error" role="alert">${esc(state.storageError)}</div>`:'';
    const importBody=state.preview?renderMapping():imported?`<div class="quality-list"><div class="quality-item ok">${number(imported.row_count)} rows · ${esc(imported.filename)} · Saved in this browser.</div><div class="quality-item">Mapped fields: ${esc(Object.keys(imported.mapping||{}).join(', ')||'none')}.</div></div><div class="action-row"><button class="btn btn-primary" id="switch-imported">Open imported workspace</button><button class="btn" id="clear-import">Clear imported data</button></div>`:`<div class="upload-zone"><strong>Import a CSV file</strong><p>Columns are detected and familiar names are mapped automatically. Review the sample, then confirm.</p><label class="btn btn-primary file-input-label" for="import-file" tabindex="0" role="button" aria-controls="import-file">Choose CSV file</label><input id="import-file" type="file" accept=".csv,text/csv"><p class="tiny muted">5 MB and 20,000 row limits. Your file stays in this browser; no advertising account is connected.</p></div>`;
    return `${heading('Data & Reports','Choose a workspace, import a CSV, or export a report.')}<div class="grid two-column"><section class="panel"><h2>Workspace</h2><p class="muted">The benchmark loads automatically. Imported data stays separate.</p><div class="objective-box"><strong>${state.mode==='benchmark'?'Benchmark · synthetic challenge data':'Imported CSV · descriptive analysis'}</strong></div><div class="action-row"><button class="btn ${state.mode==='benchmark'?'btn-primary':''}" id="switch-benchmark">Use benchmark</button><button class="btn ${state.mode==='imported'?'btn-primary':''}" id="switch-imported-mode" ${imported?'':'disabled'}>Use imported data</button></div><div class="quality-item">Benchmark source: local challenge dataset and official output.csv. Read only; the UI does not rerun the engine or change ad budgets.</div></section><section class="panel"><h2>Import a CSV</h2><p class="muted">Automatic column matching; missing fields remain unavailable.</p>${storageWarning}${importBody}</section><section class="panel"><h2>Export a report</h2><p class="muted">Exports use only the selected workspace.</p><div class="action-row"><button class="btn btn-primary" id="export-campaigns">Export campaign summary CSV</button><button class="btn" id="export-recommendations">Export detailed CSV</button></div><p class="tiny muted">Imported exports contain descriptive CSV rows, not recommendations. CSV formula prefixes are escaped.</p></section><section class="panel"><h2>What this workspace can show</h2><p>${state.mode==='benchmark'?'Recommendations and evidence already present in the challenge output.':'Descriptive metrics supported by the columns in your CSV. Arbitrary imports do not run the recommendation engine.'}</p><p class="tiny muted">No Google Ads, Meta Ads, or other live platform connection is configured.</p></section></div>`;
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
    return `<div class="quality-list"><div class="quality-item">Detected ${number(p.row_count)} rows and ${number(p.headers.length)} columns in <strong>${esc(p.filename)}</strong>. Automatically matched ${number(mapped)} familiar fields.</div>${p.warnings.map(w=>`<div class="quality-item warning">${esc(w)}</div>`).join('')}${missing.map(w=>`<div class="quality-item warning">${esc(w)}</div>`).join('')}</div><h3 style="margin-top:16px">Sample rows</h3><div class="quality-item">${p.rows.slice(0,3).map(r=>esc(Object.values(r).slice(0,5).join(' · '))).join('<br>')||'No sample rows.'}</div><details class="mapping-advanced"><summary>Review or adjust detected column matches</summary><form id="mapping-form"><div class="mapping-grid">${supported.map(field=>`<div class="mapping-item"><label for="map-${field}">${esc(field.replaceAll('_',' '))}</label><select class="control" id="map-${field}" data-map-field="${field}" style="width:100%"><option value="">Not mapped</option>${p.headers.map(h=>`<option value="${esc(h)}" ${mappings[field]===h?'selected':''}>${esc(h)}</option>`).join('')}</select></div>`).join('')}</div></form></details><div class="action-row"><button class="btn btn-primary" id="confirm-import">Confirm import</button><button class="btn" id="cancel-import">Cancel</button></div>`;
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
  function importedPerformance(){
    const rows=state.imported?.rows||[], spend=sumField(rows,'spend'), outcomes=sumField(rows,'outcomes');
    const byCampaign=importAggregates();
    return `${heading(...pageTitles.performance)}<div class="grid metric-grid">${metric('Rows',number(rows.length),'Imported CSV records','▧')}${metric('Spend',money(spend),'Sum of available mapped values','◎')}${metric('Impressions',number(sumField(rows,'impressions'),2),'Sum of available mapped values','◉')}${metric('Outcomes',number(outcomes,2),'Sum of available mapped values','↗')}</div><div class="grid overview-grid">${panel('Spend by imported campaign','Available values from the mapped spend column.',listCounts(byCampaign.map(c=>`${c.name} · ${money(sumField(c.rows,'spend'))}`)))}${panel('Data quality','Imported numbers are not interpreted as confirmed business outcomes.',`<div class="quality-list">${(state.imported.warnings||[]).map(w=>`<div class="quality-item">${esc(w)}</div>`).join('')||'<div class="quality-item">No import warnings recorded.</div>'}<div class="quality-item">Campaign, ad, and platform comparisons are descriptive; no causal or live performance claim is inferred.</div><div class="quality-item">Cost per outcome: ${spend==null||outcomes==null||outcomes<=0?'Unavailable because spend or a positive outcomes total is missing.':money(spend/outcomes)}</div></div>`)}</div>`;
  }
  function sumField(rows,field){const vals=rows.map(r=>r[field]).filter(v=>typeof v==='number'&&Number.isFinite(v));return vals.length?vals.reduce((a,b)=>a+b,0):null;}
  function reportsPage(){return `${heading(...pageTitles.reports)}<div class="grid two-column"><div class="panel"><div class="panel-header"><div><h2>Campaign summary</h2><p>Export budgets and recommendation totals for the selected workspace.</p></div></div><div class="quality-item">Includes campaign or client names, totals, and recommendation counts. No benchmark source files are modified.</div><div style="margin-top:14px"><button class="btn btn-primary" id="export-campaigns">Export campaign summary CSV</button></div></div><div class="panel"><div class="panel-header"><div><h2>Recommendation report</h2><p>Download individual recommendations, metrics, and cited source records.</p></div></div><div class="quality-item">In imported mode, the file contains mapped imported rows and does not include benchmark plans.</div><div style="margin-top:14px"><button class="btn btn-primary" id="export-recommendations">Export detailed CSV</button></div></div><div class="panel"><h2>Available report contents</h2><div class="quality-list"><div class="quality-item">Campaign recommendation reports where benchmark output is loaded.</div><div class="quality-item">Advertisement and placement metric comparisons recorded in the recommendation.</div><div class="quality-item">Evidence source IDs and data limitations.</div><div class="quality-item">Data quality summaries for imported CSVs.</div></div></div><div class="panel"><h2>Export safety</h2><p class="muted tiny">CSV fields that begin with formula characters are prefixed to reduce spreadsheet formula injection risk. Exports are generated in your browser.</p><button class="btn" data-page="data">Review data source</button></div></div>`;}
  function settingsPage(){return `${heading(...pageTitles.settings)}<div class="grid two-column"><div class="panel"><h2>Appearance</h2><div class="setting-row"><div><strong>Dark mode</strong><p>Choose a theme or use your device preference until you change it.</p></div><label class="switch"><input id="theme-setting" type="checkbox" ${document.documentElement.dataset.theme==='dark'?'checked':''}><span></span></label></div><div class="setting-row"><div><strong>Theme preference</strong><p>Saved locally in this browser.</p></div><span class="badge neutral" id="theme-status">${document.documentElement.dataset.theme==='dark'?'Dark':'Light'}</span></div></div><div class="panel"><h2>Workspace information</h2><div class="quality-list"><div class="quality-item"><strong>Current mode:</strong> ${state.mode==='benchmark'?'Benchmark synthetic data':'Imported CSV data'}</div><div class="quality-item"><strong>Benchmark:</strong> Local read-only challenge dataset and generated output.csv.</div><div class="quality-item"><strong>Imported data:</strong> ${state.imported?`${number(state.imported.row_count)} rows saved in browser storage.`:'No imported CSV saved.'}</div><div class="quality-item">No advertising account connections or live API integrations are configured.</div></div><button class="btn" style="margin-top:12px" data-page="data">Manage data</button></div><div class="panel"><h2>About AdWise</h2><p class="muted">Marketing intelligence and campaign optimization based on records available in the selected data source.</p><p class="tiny muted">Synthetic challenge data is not live advertising data. Imported CSV files remain in separate browser storage and are not platform integrations.</p></div></div>`;}
  function csvEscape(value){let s=value==null?'':typeof value==='object'?JSON.stringify(value):String(value);if(/^[\s\t\r]*[=+@-]/.test(s))s="'"+s;return `"${s.replaceAll('"','""')}"`;}
  function download(name, headers, rows){const csv=[headers,...rows].map(r=>r.map(csvEscape).join(',')).join('\r\n');const blob=new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'});const a=document.createElement('a'),url=URL.createObjectURL(blob);a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);toast(`${name} downloaded.`);}
  function exportCampaigns(){
    const cs=state.mode==='benchmark'?campaigns():importAggregates();
    if(state.mode==='imported')download('adwise-imported-campaign-summary.csv',['campaign','workspace','imported_spend_usd','imported_row_count'],cs.map(c=>[c.name,c.client,c.budget,c.cases.length]));
    else download('adwise-benchmark-campaign-summary.csv',['campaign','client','request_budget_usd','recommended_allocation_usd','unallocated_budget_usd','recommendation_count','request_count'],cs.map(c=>[c.name,c.client,c.budget,c.allocated,c.unallocated,c.recommendations,c.cases.length]));
  }
  function exportRecommendations(){if(state.mode==='imported'){download('adwise-imported-data.csv',Object.keys(state.imported?.rows?.[0]||{}), (state.imported?.rows||[]).map(r=>Object.values(r)));return;}const rows=allCases().map(c=>[c.client,c.campaign,c.case_id,c.as_of,c.budget,c.objective,c.allocations,c.unallocated,c.decision_metrics,c.comparisons,c.evidence,c.rationale]);download('adwise-benchmark-recommendations.csv',['client','campaign','case_id','as_of','budget_usd','objective','allocations_json','unallocated_budget_usd','decision_metrics_json','comparisons_json','evidence_refs_json','rationale'],rows);}
  function render(){setModeHeader();const page=state.page;if(page==='overview')app.innerHTML=overview();else if(page==='clients')app.innerHTML=clientsPage();else if(page==='client-detail')app.innerHTML=clientDetailPage();else if(page==='campaigns')app.innerHTML=campaignPage();else if(page==='campaign-detail')app.innerHTML=detailPage();else if(page==='performance')app.innerHTML=performancePage();else if(page==='experiments')app.innerHTML=experimentsPage();else if(page==='data'||page==='reports')app.innerHTML=dataPage();else app.innerHTML=settingsPage();}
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
      else if(pageTitles[hash])state.page=hash;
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
    else if(pageTitles[hash])navigate(hash);
  });

  init();
})();
