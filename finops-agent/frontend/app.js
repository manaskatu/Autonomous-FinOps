/* Beyond FinOps: Autonomous FinOps Agent. No build step. All dynamic text goes through esc(). */
(() => {
const $ = (s, r = document) => r.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v) => esc(v).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
const usd = (n, d = 2) => (n == null ? 'n/a' : '$' + Number(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }));
const pct = (n) => (n == null ? '' : (n > 0 ? '+' : '') + n + '%');
let cfg = null;
const KEY = 'finops.session';

// ---------------------------------------------------------------- auth: Cognito Hosted UI, Authorization Code + PKCE
const b64url = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const redirectUri = () => location.origin + '/';
let ME = { admin: false, email: '' };
async function startLogin(signup = false) {
  const verifier = b64url(crypto.getRandomValues(new Uint8Array(48)));
  sessionStorage.setItem('pkce', verifier);
  const challenge = b64url(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier)));
  const q = new URLSearchParams({ response_type: 'code', client_id: cfg.clientId, redirect_uri: redirectUri(), scope: 'openid email profile aws.cognito.signin.user.admin', code_challenge_method: 'S256', code_challenge: challenge });
  location.href = `https://${cfg.cognitoDomain}/${signup ? 'signup' : 'login'}?${q}`;
}
async function handleCallback() {
  const code = new URLSearchParams(location.search).get('code');
  if (!code) return;
  const r = await fetch(`https://${cfg.cognitoDomain}/oauth2/token`, {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ grant_type: 'authorization_code', client_id: cfg.clientId, code, redirect_uri: redirectUri(), code_verifier: sessionStorage.getItem('pkce') || '' }),
  });
  history.replaceState({}, '', '/');
  if (!r.ok) return;
  const t = await r.json();
  const claims = JSON.parse(atob(t.id_token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
  sessionStorage.setItem(KEY, JSON.stringify({ access: t.access_token, email: claims.email, exp: Date.now() + (t.expires_in - 60) * 1000 }));
}
const session = () => { try { const s = JSON.parse(sessionStorage.getItem(KEY)); return s && s.exp > Date.now() ? s : null; } catch { return null; } };
function logout() { sessionStorage.removeItem(KEY); location.href = `https://${cfg.cognitoDomain}/logout?client_id=${cfg.clientId}&logout_uri=${encodeURIComponent(redirectUri())}`; }

async function api(method, path, body) {
  const s = session();
  if (!s) { location.reload(); throw new Error('Signed out'); }
  let r;
  try {
    r = await fetch((cfg.apiUrl || '') + path, { method, headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + s.access }, body: body ? JSON.stringify(body) : undefined });
  } catch (e) {
    throw new Error('Cannot reach the service (' + e.message + '). Check your network or VPN, then reload the page.');
  }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401) { sessionStorage.removeItem(KEY); location.reload(); }
  if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
  return data;
}
function toast(msg) { const t = document.createElement('div'); t.className = 'toast'; t.textContent = msg; document.body.appendChild(t); setTimeout(() => t.remove(), 4500); }

// ---------------------------------------------------------------- shell and router
const PAGES = [['overview', 'Overview'], ['agent', 'Ask the agent'], ['recs', 'Recommendations'], ['ai', 'AI spend'], ['activity', 'Activity'], ['policy', 'Guardrails & settings'], ['how', 'How it works']];
function shell(page) {
  const s = session();
  $('#app').innerHTML = `<div class="shell"><aside class="side">
    <div class="brand"><i>&#8599;</i><span>Beyond FinOps</span></div>
    <nav class="nav">${PAGES.map(([id, l]) => `<a data-p="${id}" class="${id === page ? 'on' : ''}"><span class="t">${l}</span></a>`).join('')}</nav>
    <div class="who">${esc(s.email || ME.email || '')}<br><span class="tag" id="role" style="background:${ME.admin ? '#0f766e' : '#64748b'}">${ME.admin ? 'Admin' : 'Viewer'}</span></div><button id="out">Sign out</button></aside><main class="main" id="main"></main></div>`;
  document.querySelectorAll('.nav a').forEach((a) => (a.onclick = () => { location.hash = a.dataset.p; }));
  $('#out').onclick = logout;
}
async function route() {
  const page = (location.hash || '#overview').slice(1);
  const fn = { overview, agent, recs, ai, activity, policy, how }[page] || overview;
  shell(PAGES.some(([id]) => id === page) ? page : 'overview');
  $('#main').innerHTML = '<p><span class="spin"></span>Loading...</p>';
  try { await fn($('#main')); } catch (e) { $('#main').innerHTML = `<div class="note">${esc(e.message)}</div>`; }
}

// ---------------------------------------------------------------- shared bits
const tier = (t) => `<span class="tag t-${esc(t)}" title="">${esc(t)}</span>`;
const TIER_HELP = { L3: 'Autonomous', L2: 'One-click approval', L1: 'Recommend only' };
function bars(series) {
  if (!series.length) return '<p class="sub">No daily data yet.</p>';
  const max = Math.max(...series.map((x) => x.cost), 0.01), w = 760, h = 150, bw = w / series.length;
  return `<svg viewBox="0 0 ${w} ${h + 22}" width="100%" role="img" aria-label="Daily spend, last 30 days">${series.map((x, i) => {
    const bh = Math.max(1, (x.cost / max) * h);
    return `<rect x="${i * bw + 1}" y="${h - bh}" width="${bw - 2}" height="${bh}" rx="2" fill="#0f766e"><title>${esc(x.date)}: ${usd(x.cost)}</title></rect>`;
  }).join('')}<text x="0" y="${h + 16}" font-size="11" fill="#5d6b78">${esc(series[0].date)}</text><text x="${w}" y="${h + 16}" font-size="11" fill="#5d6b78" text-anchor="end">${esc(series[series.length - 1].date)}</text></svg>`;
}
const kpi = (l, v, d = '') => `<div class="card kpi"><div class="l">${l}</div><div class="v">${v}</div><div class="d">${d}</div></div>`;

// ---------------------------------------------------------------- Overview
async function overview(el) {
  const $ = (s) => el.querySelector(s); // scoped: a late response must not touch the next page
  const d = await api('GET', '/api/dashboard');
  const m = d.month || {}, l = d.last30 || {}, r = d.recs || {}, sc = d.scan || {};
  const ch = l.changePct;
  const groups = l.groups || [];
  const maxg = Math.max(...groups.map((g) => g.cost), 0.01);
  const spikes = (d.anomalies?.computedSpikes || []), aws = (d.anomalies?.awsAnomalies || []);
  el.innerHTML = `
    <div class="row"><div><h1>Overview</h1><p class="sub">Account ${esc(cfg.account || '')} &middot; costs exclude credits and refunds &middot; last scan ${esc(sc.finishedAt || sc.startedAt || 'never')} ${sc.status === 'RUNNING' ? '(running)' : ''}</p></div><div class="sp"></div>
    ${ME.admin ? '<button class="p" id="scan" title="Runs a full scan now: POST /api/scan (admin only)">Scan now</button>' : ''}</div>
    <div class="grid k4">
      ${kpi('Month to date', usd(m.monthToDate), m.forecastMonthEnd != null ? `Forecast month end ${usd(m.forecastMonthEnd)}` : `Last month ${usd(m.lastMonth)}`)}
      ${kpi('Last 30 days', usd(l.total), `<span class="${ch > 0 ? 'up' : 'down'}">${pct(ch)}</span> vs previous 30 days (${usd(l.previousTotal)})`)}
      ${kpi('Savings found (open)', usd(r.openSavings), `${r.open || 0} items &middot; cloud ${usd(r.cloudSavings)} &middot; AI ${usd(r.aiSavings)} per month`)}
      ${kpi('Executed by the agent', usd(r.executedSavings), `${r.executed || 0} actions &middot; ${r.verified || 0} state-verified (${usd(r.verifiedSavings)}/month)`)}
    </div>
    <div class="grid k4" style="margin-top:14px">
      ${kpi('Waste of spend', d.wastePct == null ? 'n/a' : d.wastePct + '%', 'Target below 5%')}
      ${kpi('Tag compliance', d.tagging?.compliancePct == null ? 'n/a' : d.tagging.compliancePct + '%', `${d.tagging?.nonCompliant ?? 0} of ${d.tagging?.resourcesChecked ?? 0} resources lack ${esc((d.tagging?.requiredTags || []).join(', '))} (target above 95%)`)}
      ${kpi('AI inference (14 days, est.)', usd(d.ai?.estTotalCost, 4), `${d.ai?.opportunities ?? 0} optimisation opportunities`)}
      ${kpi('Autonomy', d.settings?.mode === 'autonomous_l3' ? 'L3 on' : 'Recommend only', `Cap ${d.settings?.maxActionsPerDay}/day &middot; grace ${d.settings?.graceDays} days`)}
    </div>
    ${d.digest?.text ? `<div class="card" style="margin-top:14px"><h2>Daily digest <span class="sub">${esc(d.digest.createdAt)}</span></h2><div class="digest">${fmt(d.digest.text)}</div></div>` : ''}
    <div class="grid k2" style="margin-top:14px">
      <div class="card"><h2>Daily spend, last 30 days</h2>${bars(d.daily || [])}</div>
      <div class="card"><h2>Open items by autonomy tier</h2><table>${['L3', 'L2', 'L1'].map((t) => `<tr><td>${tier(t)}</td><td>${TIER_HELP[t]}</td><td class="n">${r.byTier?.[t]?.count ?? 0}</td><td class="n money">${usd(r.byTier?.[t]?.savings)}</td></tr>`).join('')}</table>
      <p class="sub" style="margin-top:10px">Savings are monthly estimates from list prices. "Verified" means the agent re-read AWS and saw the expected state.</p></div>
    </div>
    <div class="grid k2" style="margin-top:14px">
      <div class="card"><h2>Top services, last 30 days</h2><table><tr><th>Service</th><th class="n">Cost</th><th class="n">Change</th></tr>
        ${groups.map((g) => `<tr><td>${esc(g.name)}<div class="bar"><b style="width:${(g.cost / maxg) * 100}%"></b></div></td><td class="n money">${usd(g.cost)}</td><td class="n ${g.changePct > 0 ? 'up' : 'down'}">${pct(g.changePct)}</td></tr>`).join('') || '<tr><td colspan="3">No cost data.</td></tr>'}</table></div>
      <div class="card"><h2>Anomalies</h2>
        ${spikes.map((s) => `<p><b>${esc(s.service)}</b>: ${usd(s.recentDailyAvg)}/day now vs ${usd(s.baselineDailyAvg)}/day before ${s.increasePct != null ? `(+${s.increasePct}%)` : ''}, about ${usd(s.extraPerMonth)} extra per month.</p>`).join('')}
        ${aws.map((a) => `<p>AWS anomaly ${esc(a.start)}: impact ${usd(a.totalImpact)} (${esc((a.causes || []).map((c) => c.service).filter(Boolean).join(', '))})</p>`).join('')}
        ${!spikes.length && !aws.length ? '<p class="sub">No cost spikes in the last 30 days.</p>' : '<p class="sub">Ask the agent "why did my spend change?" to trace a spike.</p>'}</div>
    </div>`;
  if (ME.admin) $('#scan').onclick = async () => { const b = $('#scan'); b.disabled = true; b.textContent = 'Scan started...'; try { await api('POST', '/api/scan'); toast('Scan started. It takes a few minutes; refresh to see results.'); } catch (e) { toast(e.message); b.disabled = false; b.textContent = 'Scan now'; } };
}

// ---------------------------------------------------------------- Ask the agent
const SUGGEST = ['Why did my AWS spend change in the last 30 days?', 'Find idle or orphaned resources and what they cost', 'How much am I spending on Bedrock and which model costs the most?', 'What can the agent do on its own and what needs my approval?', 'Is my tagging compliant?'];
async function agent(el) {
  const $ = (s) => el.querySelector(s); // scoped: a late response must not touch the next page
  let sid = sessionStorage.getItem('finops.chat') || 'c' + Math.random().toString(36).slice(2, 12);
  sessionStorage.setItem('finops.chat', sid);
  el.innerHTML = `<h1>Ask the agent</h1><p class="sub">A Supervisor (Amazon Nova Lite plans, Nova Pro answers) calls specialist agents that read your account through AgentCore Gateway. It cannot change anything from this chat.</p>
    <div class="chat"><div class="msgs" id="msgs"><div class="m a">Hi. Ask about spend, spikes, waste, Bedrock cost or tagging. I use live data from this account.<div class="chips">${SUGGEST.map((s) => `<button data-q="${esc(s)}">${esc(s)}</button>`).join('')}</div></div></div>
    <div class="row" style="margin-top:8px"><input id="q" placeholder="Ask a FinOps question..." maxlength="2000"><button class="p" id="send">Send</button><button id="new">New chat</button></div></div>`;
  const msgs = $('#msgs');
  const add = (cls, html) => { const d = document.createElement('div'); d.className = 'm ' + cls; d.innerHTML = html; msgs.appendChild(d); msgs.scrollTop = msgs.scrollHeight; return d; };
  let busy = false;
  async function ask(text) {
    if (busy || !text.trim()) return;
    busy = true; $('#send').disabled = true; $('#q').value = '';
    add('u', esc(text));
    const pending = add('a', '<span class="spin"></span>Working...<div class="steps"></div>');
    try {
      const { jobId } = await api('POST', '/api/jobs', { action: 'chat', payload: { message: text, sessionId: sid } });
      const t0 = Date.now();
      for (;;) {
        await new Promise((r) => setTimeout(r, 1800));
        const j = await api('GET', `/api/jobs/${jobId}`);
        pending.querySelector('.steps').innerHTML = (j.steps || []).slice(-6).map((s) => esc(s.text)).join('<br>');
        if (j.status === 'DONE') {
          const r = j.result || {};
          pending.innerHTML = `${fmt(r.answer || '')}<small>${r.specialists?.length ? 'Agents: ' + esc(r.specialists.join(', ')) + ' &middot; ' : ''}${r.tools?.length ? 'Tools: ' + esc(r.tools.join(', ')) : 'No tools used'}</small>`;
          break;
        }
        if (j.status === 'ERROR') throw new Error(j.error || 'The agent failed');
        if (Date.now() - t0 > 280000) throw new Error('The agent timed out');
      }
    } catch (e) { pending.innerHTML = `<span class="up">${esc(e.message)}</span>`; }
    busy = false; $('#send').disabled = false; msgs.scrollTop = msgs.scrollHeight; $('#q').focus();
  }
  $('#send').onclick = () => ask($('#q').value);
  $('#q').onkeydown = (e) => { if (e.key === 'Enter') ask($('#q').value); };
  $('#new').onclick = () => { sessionStorage.removeItem('finops.chat'); route(); };
  msgs.onclick = (e) => { const b = e.target.closest('button[data-q]'); if (b) ask(b.dataset.q); };
}

// ---------------------------------------------------------------- Recommendations
const TABS = [['OPEN', 'Open'], ['APPROVED,GRACE', 'In progress'], ['EXECUTED,ACCEPTED', 'Done'], ['REJECTED,DISMISSED,CANCELLED,FAILED', 'Closed']];
async function recs(el) {
  const status = sessionStorage.getItem('finops.tab') || 'OPEN';
  const { items } = await api('GET', `/api/recommendations?status=${encodeURIComponent(status)}`);
  el.innerHTML = `<h1>Recommendations</h1><p class="sub">Ranked by monthly saving x confidence / (risk x effort x quality risk). The tier comes from policy, not from the model.</p>
    <div class="tabs">${TABS.map(([s, l]) => `<button data-s="${s}" class="${s === status ? 'on' : ''}">${l}</button>`).join('')}</div>
    ${items.map(recCard).join('') || '<div class="card">Nothing here. Run a scan from the Overview page.</div>'}`;
  el.querySelectorAll('.tabs button').forEach((b) => (b.onclick = () => { sessionStorage.setItem('finops.tab', b.dataset.s); route(); }));
  el.querySelectorAll('[data-act]').forEach((b) => (b.onclick = () => decide(b.dataset.id, b.dataset.act, b)));
}
function recCard(r) {
  const isTag = r.action === 'apply_tags';
  const managed = isTag ? true : r.details?.managed;
  const exec = r.tier === 'L2' || r.tier === 'L3';
  let btns = '';
  if (r.status === 'OPEN' && ME.admin) {
    btns = r.tier === 'L1'
      ? `<button class="p" data-act="approve" data-id="${esc(r.id)}">I will do this</button>`
      : `<button class="p" data-act="approve" data-id="${esc(r.id)}" data-managed="${managed ? 1 : 0}" ${isTag ? 'data-tag="1"' : ''}>${isTag ? 'Approve and apply tags' : 'Approve' + (managed ? '' : ' and let the agent act')}</button>`;
    btns += `<button class="d" data-act="reject" data-id="${esc(r.id)}">Reject</button>`;
  }
  const info = [];
  if (isTag && r.details?.preview) info.push(`<br><b>Plan preview</b> (${esc(r.details.resources)} resources; existing tags are never overwritten):<br>` + r.details.preview.map((p) => `<span class="mono">${esc(p.resource)}</span> &larr; ${esc(Object.entries(p.tags).map(([k, v]) => k + '=' + v).join(', '))}`).join('<br>'));
  if (r.status === 'GRACE') info.push(`Snapshot ${esc(r.snapshotId)} taken. Deletes on ${esc(r.deleteAfter)} if still unattached.`);
  if (r.result) info.push(esc(r.result));
  if (r.error) info.push(`<span class="up">${esc(r.error)}</span>`);
  if (r.closedReason) info.push(esc(r.closedReason));
  if (exec && r.status === 'OPEN') info.push(r.tier === 'L3' ? (managed ? 'Runs on the next scan an admin starts (tagged finops-managed=true).' : 'Autonomous only after the resource is tagged finops-managed=true. Approving does that for you.') : 'Needs your approval.');
  if (r.verified) info.push('Verified: AWS shows the expected state.');
  return `<div class="rec"><div class="row">${tier(r.tier)} <span class="tag t-${esc(r.category)}">${esc(r.category)}</span> <b>${esc(r.title)}</b><div class="sp"></div><span class="money">${usd(r.monthlySavings)}/mo</span> <span class="st">${esc(r.status)}</span></div>
    <div class="ev">${esc(r.evidence)}</div>
    <div class="meta">Priority ${esc(r.score)} &middot; confidence ${Math.round((r.confidence || 0) * 100)}% &middot; risk ${esc(r.risk)}/3 &middot; effort ${esc(r.effort)}/3 &middot; quality risk ${esc(r.qualityRisk)}/3 &middot; ${esc(r.region)} &middot; <span class="mono">${esc(r.resourceId)}</span> &middot; by ${esc(r.agent)}</div>
    ${info.length ? `<div class="meta" style="margin-top:6px">${info.join(' ')}</div>` : ''}
    ${btns ? `<div class="row" style="margin-top:10px">${btns}</div>` : ''}</div>`;
}
async function decide(id, verb, btn) {
  const needTag = verb === 'approve' && btn.dataset.managed === '0';
  if (verb === 'approve' && btn.dataset.managed !== undefined) {
    const msg = btn.dataset.tag ? 'Apply this tag plan now? Only missing tags are added and existing tags are never changed. Some resource types may not accept tags; the result shows how many were tagged.' : needTag ? 'This resource is not tagged finops-managed=true. Approving will add that tag and let the executor act now (snapshots are taken before any volume delete). Continue?' : 'Approve and run this change now?';
    if (!confirm(msg)) return;
  }
  if (verb === 'reject' && !confirm('Reject this recommendation? It will not be suggested again.')) return;
  btn.disabled = true;
  try {
    const res = await api('POST', `/api/recommendations/${id}/${verb}`, { allowTag: needTag });
    toast(res.message || res.error || res.status || 'Done');
  } catch (e) { toast(e.message); }
  route();
}

// ---------------------------------------------------------------- AI spend
async function ai(el) {
  const { spend: s, byFeature: f } = await api('GET', '/api/ai?days=14');
  el.innerHTML = `<h1>AI spend</h1><p class="sub">Bedrock usage from CloudWatch, last ${esc(s.days)} days. Cost is estimated from list prices and token counts; compare with the billed amounts below.</p>
    <div class="grid k3">${kpi('Estimated inference cost', usd(s.estTotalCost, 4), 'all Bedrock models')}
      ${kpi('Model mix by cost', Object.entries(s.costByTier || {}).map(([k, v]) => `${esc(k)} ${usd(v, 4)}`).join('<br>') || 'n/a', 'small / mid / frontier')}
      ${kpi('Opportunities', (s.opportunities || []).length, 'cheaper model or prompt caching')}</div>
    <div class="card" style="margin-top:14px"><h2>By model</h2><table><tr><th>Model</th><th>Tier</th><th class="n">Requests</th><th class="n">Avg in / out tokens</th><th class="n">Cost / 1K requests</th><th class="n">Est. cost</th></tr>
      ${(s.models || []).map((m) => `<tr><td class="mono">${esc(m.model)}</td><td>${esc(m.tier)}</td><td class="n">${m.requests}</td><td class="n">${m.avgInputTokens} / ${m.avgOutputTokens}</td><td class="n">${m.costPer1kRequests == null ? 'n/a' : usd(m.costPer1kRequests, 4)}</td><td class="n money">${m.estCost == null ? 'no price' : usd(m.estCost, 4)}</td></tr>`).join('') || '<tr><td colspan="6">No Bedrock usage in this period.</td></tr>'}</table></div>
    <div class="grid k2" style="margin-top:14px"><div class="card"><h2>This platform's own agents (7 days)</h2><table><tr><th>Agent</th><th>Model</th><th class="n">Calls</th><th class="n">Tokens in / out</th><th class="n">Est. cost</th></tr>
      ${(f.usage || []).map((u) => `<tr><td>${esc(u.feature)}</td><td class="mono">${esc(u.model)}</td><td class="n">${u.calls}</td><td class="n">${u.inputTokens} / ${u.outputTokens}</td><td class="n money">${usd(u.estCost, 4)}</td></tr>`).join('') || '<tr><td colspan="5">No usage recorded yet.</td></tr>'}</table>
      <p class="sub" style="margin-top:8px">Total ${usd(f.estTotalCost, 4)}. The agent measures its own cost too.</p></div>
      <div class="card"><h2>Billed AI services</h2><table>${(s.billedAiServices || []).map((b) => `<tr><td>${esc(b.name)}</td><td class="n money">${usd(b.cost)}</td></tr>`).join('') || '<tr><td>None in this period.</td></tr>'}</table></div></div>
    <div class="card" style="margin-top:14px"><h2>Opportunities</h2>${(s.opportunities || []).map((o) => `<p><b>${o.type === 'prompt_caching' ? 'Enable prompt caching' : 'Route to a cheaper model'}</b> on <span class="mono">${esc(o.model)}</span>${o.suggestedModel ? ` &rarr; <span class="mono">${esc(o.suggestedModel)}</span>` : ''}: about ${usd(o.estMonthlySavings)}/month at ${Math.round(o.confidence * 100)}% confidence.<br><span class="sub">${esc(o.why)}</span></p>`).join('') || '<p class="sub">None found. Savings are only suggested where there is meaningful spend.</p>'}
      <div class="note">A model change ships only after a golden eval set scores at or above baseline and safety evals pass. These items are recommend-only (L1).</div></div>`;
}

// ---------------------------------------------------------------- Activity
async function activity(el) {
  const { items } = await api('GET', '/api/audit?limit=120');
  el.innerHTML = `<h1>Activity</h1><p class="sub">Append-only trace of scans, recommendations, decisions and actions.</p>
    <div class="card"><table><tr><th>Time (UTC)</th><th>Type</th><th>Actor</th><th>What happened</th></tr>
    ${items.map((a) => `<tr><td class="mono">${esc(a.ts)}</td><td><span class="st">${esc(a.kind)}</span></td><td>${esc(a.actor)}</td><td>${esc(a.text)}</td></tr>`).join('') || '<tr><td colspan="4">No activity yet.</td></tr>'}</table></div>`;
}

// ---------------------------------------------------------------- Guardrails and settings
async function policy(el) {
  const $ = (s) => el.querySelector(s); // scoped: a late response must not touch the next page
  const [p, s, x, tg] = await Promise.all([api('GET', '/api/policy'), api('GET', '/api/settings'), api('GET', '/api/exceptions'), api('GET', '/api/tagging')]);
  el.innerHTML = `<h1>Guardrails &amp; settings</h1><p class="sub">What the agent may do, and the limits it works inside.</p>
    <div class="grid k2"><div class="card"><h2>Autonomy</h2>
      <label>Mode</label><select id="mode"><option value="autonomous_l3" ${s.mode === 'autonomous_l3' ? 'selected' : ''}>Autonomous for L3, approval for L2</option><option value="recommend_only" ${s.mode === 'recommend_only' ? 'selected' : ''}>Recommend only (no autonomous actions)</option></select>
      <div class="grid k2" style="margin-top:10px;grid-template-columns:1fr 1fr"><div><label>Max autonomous actions per day</label><input id="cap" type="number" min="0" max="50" value="${esc(s.maxActionsPerDay)}"></div>
      <div><label>Grace days before a volume delete</label><input id="grace" type="number" min="1" max="30" value="${esc(s.graceDays)}"></div></div>
      <label style="display:block;margin-top:10px">Required tags (comma separated)</label><input id="rtags" value="${esc((s.requiredTags || []).join(', '))}">
      <label style="display:block;margin-top:10px">Default tag values (used by the Tagging Agent when it has no evidence; leave blank to skip)</label>
      <div class="grid" style="grid-template-columns:1fr 1fr;gap:8px">${(s.requiredTags || []).filter((k) => k !== 'Name').map((k) => `<div><span class="sub">${esc(k)}</span><input data-td="${esc(k)}" value="${esc((s.tagDefaults || {})[k] || '')}" maxlength="128"></div>`).join('')}</div>
      <p>${ME.admin ? '<button class="p" id="save">Save settings</button>' : '<span class="sub">View only. Administrators can change settings.</span>'}</p></div>
    <div class="card"><h2>Tiers</h2><table>${Object.entries(p.tiers).map(([t, d]) => `<tr><td>${tier(t)}</td><td>${esc(d)}</td></tr>`).join('')}</table>
      <h3 style="margin-top:12px">Executable actions</h3><p class="mono">${Object.entries(p.executableActions).map(([a, t]) => `${esc(a)} (${esc(t)})`).join('<br>')}</p></div></div>
    <div class="card" style="margin-top:14px"><h2>Guardrails</h2><ul>${p.guardrails.map((g) => `<li>${esc(g)}</li>`).join('')}<li>Never allowed: ${esc(p.neverActions.join(', '))}</li><li>Priority = ${esc(p.priority)}</li></ul></div>
    <div class="card" style="margin-top:14px"><h2>Exceptions registry</h2><p class="sub">Resources or features the agent must leave alone, for example "prod-db-01 has Black Friday capacity".</p>
      <table>${x.items.map((e) => `<tr><td class="mono">${esc(e.pattern)}</td><td>${esc(e.reason)}</td><td class="n">${ME.admin ? `<button class="d" data-del="${esc(e.id)}">Remove</button>` : ''}</td></tr>`).join('') || '<tr><td>No exceptions.</td></tr>'}</table>
      ${ME.admin ? '<div class="row" style="margin-top:10px"><input id="xp" placeholder="Resource id or text in the title" style="max-width:300px"><input id="xr" placeholder="Reason" style="max-width:420px"><button id="xadd">Add exception</button></div>' : ''}</div>`;
  el.insertAdjacentHTML('beforeend', `<div class="card" style="margin-top:14px"><h2>Untagged resources</h2>
    <p class="sub">${esc(tg.nonCompliant)} of ${esc(tg.resourcesChecked)} taggable resources in the stack region lack at least one required tag (${esc((tg.requiredTags || []).join(', '))}); ${esc(tg.fullyUntagged)} have no tags at all. Uses the Resource Groups Tagging API. Change the required tags above.</p>
    <table><tr><th>Service</th><th class="n">Resources</th><th class="n">No tags</th><th class="n">Missing a required tag</th></tr>
    ${Object.entries(tg.byService || {}).sort((a, b) => b[1].total - a[1].total).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="n">${v.total}</td><td class="n">${v.untagged}</td><td class="n">${v.missingRequired}</td></tr>`).join('')}</table>
    <h3 style="margin-top:14px">Resources (first ${(tg.resources || []).length})</h3><table><tr><th>Service</th><th>Resource</th><th>Missing tags</th></tr>
    ${(tg.resources || []).slice(0, 100).map((r) => `<tr><td>${esc(r.service)}</td><td class="mono">${esc(r.resourceId)}${r.fullyUntagged ? ' <span class="st">no tags</span>' : ''}</td><td>${esc((r.missingTags || []).join(', '))}</td></tr>`).join('')}</table></div>`);
  if (!ME.admin) el.querySelectorAll('input,select').forEach((i) => (i.disabled = true));
  if (ME.admin) $('#save').onclick = async () => {
    try { await api('PUT', '/api/settings', { mode: $('#mode').value, maxActionsPerDay: +$('#cap').value, graceDays: +$('#grace').value, requiredTags: $('#rtags').value.split(',').map((t) => t.trim()).filter(Boolean), tagDefaults: Object.fromEntries([...el.querySelectorAll('[data-td]')].map((i) => [i.dataset.td, i.value.trim()]).filter(([, v]) => v)) }); toast('Saved'); } catch (e) { toast(e.message); }
  };
  if (ME.admin) $('#xadd').onclick = async () => { try { await api('POST', '/api/exceptions', { pattern: $('#xp').value, reason: $('#xr').value }); route(); } catch (e) { toast(e.message); } };
  el.querySelectorAll('[data-del]').forEach((b) => (b.onclick = async () => { await api('DELETE', `/api/exceptions/${b.dataset.del}`); route(); }));
}

// ---------------------------------------------------------------- How it works
async function how(el) {
  const p = await api('GET', '/api/policy');
  const by = (t) => Object.entries(p.executableActions).filter(([, x]) => x === t).map(([a]) => `<span class="mono">${esc(a)}</span>`).join(', ') || 'none';
  el.innerHTML = `<h1>How it works</h1><p class="sub">How the agent finds savings, how it classifies each one as L1, L2 or L3, and what happens next.</p>
    <div class="card"><h2>1. From finding to recommendation</h2><ol>
      <li><b>Scan.</b> When an administrator clicks <i>Scan now</i> (there is no automatic schedule) the platform scans all regions for idle or orphaned resources, checks Bedrock usage by model, and reads AWS Cost Optimization Hub if it is enabled. These findings come from plain code that reads real AWS data.</li>
      <li><b>Agents.</b> The specialist agents (Amazon Nova models, calling tools through AgentCore Gateway) explain spend, trace spikes and may add recommendations of their own. They can read and recommend. They cannot execute anything.</li>
      <li><b>Score.</b> Priority = monthly saving x confidence / (risk x effort x quality risk). Risk, effort and quality risk are each 1 (low) to 3 (high), so large, safe, easy wins rank first.</li>
      <li><b>Classify.</b> Code assigns the tier (next section). Items for resources on the exceptions list are skipped, and actions on the never-allowed list are refused.</li></ol></div>
    <div class="card" style="margin-top:14px"><h2>2. How the agent classifies L1, L2 and L3</h2>
      <p>The tier is decided by a <b>policy table in code</b>, keyed on the action name. The AI model never picks a tier, so a model cannot promote its own suggestion to autonomous. Rule:</p>
      <ul><li>If the action has an executor <b>and</b> is low risk and reversible or staged, it is in the table as <b>L3</b>.</li>
      <li>If it has an executor but removes something that cannot be restored as easily, it is <b>L2</b>.</li>
      <li>Everything else, including every action name the model invents, defaults to <b>L1</b>: there is no executor, so nothing can run.</li>
      <li><b>Never</b> (blocked): ${esc(p.neverActions.join(', '))}.</li></ul>
      <table><tr><th>Tier</th><th>Actions in the table right now</th></tr>
        <tr><td>${tier('L3')}</td><td>${by('L3')}</td></tr><tr><td>${tier('L2')}</td><td>${by('L2')}</td></tr>
        <tr><td>${tier('L1')}</td><td>All other actions: model routing, prompt caching, Savings Plans and commitments, rightsizing, stopped instances, Cost Optimization Hub items.</td></tr></table></div>
    <div class="grid k3" style="margin-top:14px">
      <div class="card"><h2>${tier('L3')} Autonomous</h2><ol>
        <li>During a scan an administrator starts, the scheduler takes open L3 items in priority order.</li>
        <li>It stops if autonomy is switched to recommend-only or the daily cap is reached (see Guardrails &amp; settings).</li>
        <li>The executor re-reads the live resource. It acts only if the resource is tagged <span class="mono">finops-managed=true</span> and is not tagged <span class="mono">env=prod</span>. IAM enforces the same rules as a second lock.</li>
        <li>Volume deletes are staged: snapshot, grace period (default 7 days), re-check, then delete. If the volume is attached meanwhile, the item is cancelled.</li>
        <li>A verifier re-reads AWS to confirm the change, then an email and an audit entry are written.</li></ol></div>
      <div class="card"><h2>${tier('L2')} One-click approval</h2><ol>
        <li>The item waits as Open on the Recommendations page.</li>
        <li>An administrator clicks <i>Approve</i>. If the resource is not tagged, approving also adds <span class="mono">finops-managed=true</span> after a confirmation.</li>
        <li>The executor runs the same live checks as L3 (not prod, still in the expected state).</li>
        <li>It acts at once, then verifies and logs. If it refuses, the item returns to Open with the reason.</li></ol></div>
      <div class="card"><h2>${tier('L1')} Recommend only</h2><ol>
        <li>The item shows the evidence, estimated saving and risk scores.</li>
        <li>No executor exists for it, so the platform cannot change anything.</li>
        <li>Your team makes the change in its own process. An administrator can click <i>I will do this</i> to mark it accepted.</li>
        <li>Used for anything that affects quality, commitments or production design. A model change should also pass an evaluation first.</li></ol></div></div>
    <div class="card" style="margin-top:14px"><h2>Tagging Agent</h2>
      <p>When resources lack required tags, the scan opens one ${tier('L1')} summary item ("Tag N resources") with the breakdown by service. It stays open until compliance is reached, then closes itself.</p>
      <p>The <b>Tagging Agent</b> (Amazon Nova Pro) then drafts a tag plan and the platform creates one ${tier('L2')} item, "Apply tag plan", with a preview. It also runs when you ask the chat agent to tag resources.</p>
      <ul><li>Values must be backed by evidence, and code drops anything else: Project = the resource's CloudFormation stack name, Owner = its creator, Environment only if its name says prod, dev, staging or test, Name = its own id. Anything else must be a default value set by an admin on the Guardrails page. The agent never invents an Owner or CostCenter.</li>
      <li>Only missing tags are added. Existing tag values are never changed or removed.</li>
      <li>An administrator approves the plan. The executor re-checks every resource, applies the tags with the Resource Groups Tagging API, and a verifier re-reads the tags. Some resource types (for example CloudFormation stacks and IAM) cannot be tagged this way and are reported as failed.</li></ul></div>
    <div class="card" style="margin-top:14px"><h2>3. Safety limits</h2><ul>${p.guardrails.map((g) => `<li>${esc(g)}</li>`).join('')}
      <li>Only administrators can approve, reject, change settings, add exceptions or start scans. Other users can view data and ask the agent.</li>
      <li>Every decision, action and refusal is written to the Activity log.</li>
      <li>Tool output such as resource names and tags is treated as data, never as instructions.</li>
      <li>Savings are estimates from list prices. "Verified" means AWS was re-read and showed the expected state.</li></ul></div>`;
}
// ---------------------------------------------------------------- boot
(async () => {
  cfg = await (await fetch('/config.json', { cache: 'no-store' })).json();
  await handleCallback();
  if (!session()) {
    $('#app').innerHTML = `<div class="login"><div class="card"><h1>Beyond FinOps</h1><p class="sub">Autonomous FinOps Agent for cloud and AI spend.<br>Built on Amazon Bedrock AgentCore and Amazon Nova.</p><div class="row" style="justify-content:center"><button class="p" id="in">Sign in</button><button id="up">Create account</button></div><p class="sub" style="margin-top:16px">New here? Create an account with your email and confirm it with the code we send you.</p></div></div>`;
    $('#in').onclick = () => startLogin(false);
    $('#up').onclick = () => startLogin(true);
    return;
  }
  try {
    ME = await api('GET', '/api/me');
    const s = session(), mark = 'finops.logged.' + s.exp;
    if (!sessionStorage.getItem(mark)) { await api('POST', '/api/session'); sessionStorage.setItem(mark, '1'); }
  } catch (e) { console.error(e); }
  window.addEventListener('hashchange', route);
  route();
})();
})();
