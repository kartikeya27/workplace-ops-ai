'use strict';
const el = id => document.getElementById(id);
const amount = n => new Intl.NumberFormat('ja-JP', {style:'currency', currency:'JPY'}).format(n);
const states = {running:'Checks pending', review:'Ready for human review', blocked:'Needs attention',
  approved:'Approved locally', rejected:'Rejected', cancelled:'Cancelled'};
const labels = {travel:'Travel policy', supplies:'Supplies policy', software:'Software policy',
  receipt:'Receipt reference', ledger:'Duplicate search', refer:'Manual review', planner_error:'Planner unavailable'};
const scenarios = {
  train: ['Shinkansen ticket to Tokyo','Sample Rail',6800,'RAIL-4401'],
  software: ['Design software subscription','Sample Apps',13000,'APP-88'],
  missing: ['Printer toner cartridge','Sample Office',2300,''],
  mixed: ['Taxi and printer toner','Sample Store',3500,'MIX-91']
};
let account = null;
let csrf = '';
let current = null;

function signedIn(info) {
  account = info.account;
  csrf = info.csrf;
  const admin = account.role === 'administrator';
  const reviewer = account.role === 'reviewer';
  el('account').hidden = false;
  el('name').textContent = account.name;
  el('role').textContent = account.role;
  const organization = account.tenant[0].toUpperCase() + account.tenant.slice(1);
  el('tenant').textContent = organization;
  el('scope').textContent = admin ? 'Read-only access to this organization’s reviews and audit logs.'
    : reviewer ? 'You can decide other people’s claims in this organization.' : 'Only your expenses are visible.';
  el('history-title').textContent = admin ? 'All reviews' : reviewer ? 'Review queue and history' : 'My expenses';
  document.querySelector('label[for=reviewer]').remove();
  el('reviewer').remove();
  if (admin || reviewer) {
    const main = document.querySelector('main');
    main.prepend(el('reviews'));
    el('reviews').querySelector('.eyebrow').textContent = admin ? 'Audit' : 'Reviewer';
    if (admin) {
      el('new-claim').hidden = true;
      document.querySelector('.duo').classList.add('audit-view');
    }
    document.querySelector('.masthead p').textContent = 'Select a claim below to inspect its evidence and audit log.';
  }
}

el('logout').onclick = async () => {
  const response = await fetch('/auth/logout', {method:'POST', headers:{'X-Expense-CSRF':csrf}});
  if (response.ok) location.replace((await response.json()).end_session);
  else if (response.status === 401) location.replace('/auth/login');
  else location.reload();
};
window.addEventListener('pageshow', event => {
  if (account && event.persisted) location.reload();
});

let tracing = false;
function showTraceLink(run) {
  const link = el('trace-link');
  link.hidden = !tracing || !/^[a-f0-9]{32}$/.test(run?.trace_id || '');
  if (link.hidden) link.removeAttribute('href');
  else link.href = 'http://127.0.0.1:16686/trace/' + run.trace_id;
}
let pendingKey = null;
let busy = false;
let refreshTimer;
const jobs = {draft:'Saved draft', queued:'Queued', active:'Worker checking claim',
  retry_wait:'Automatic retry scheduled', complete:'Checks complete', failed:'Worker stopped',
  expired:'Deadline expired', cancelled:'Work cancelled'};

// Ignore stale responses when the user switches claims or cancels during a poll.
function poll(run) {
  if (current !== run || run.status !== 'running' || !run.job || run.job === 'draft') return;
  refreshTimer = setTimeout(async () => {
    if (current !== run) return;
    if (busy) { poll(run); return; }
    try {
      const next = await request('/' + run.id);
      if (current !== run || busy) { poll(run); return; }
      if (next.version === run.version) {
        el('job-status').textContent = jobs[run.job];
        poll(run);
        return;
      }
      display(next);
      await historyList();
    } catch {
      if (current === run) {
        el('job-status').textContent = 'Reconnecting to review…';
        poll(run);
      }
    }
  }, 1000);
}

function node(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}
async function request(path, body) {
  const options = body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {};
  if (body && account) options.headers['X-Expense-CSRF'] = csrf;
  const res = await fetch('/api/expenses' + path, options);
  if (res.status === 401) location.replace('/expenses');
  const data = await res.json();
  if (!res.ok) {
    const message = Array.isArray(data.detail) ? data.detail.map(d => d.loc.at(-1) + ' — ' + d.msg).join('. ') : data.detail;
    throw new Error(message || 'Could not load review');
  }
  return data;
}
function display(run) {
  clearTimeout(refreshTimer);
  current = run;
  showTraceLink(run);
  el('queue').hidden = !run.job;
  if (run.job) {
    el('job-status').textContent = jobs[run.job];
    el('attempts').textContent = 'Attempt ' + run.attempts + '/3 · ' + run.recoveries + (run.recoveries === 1 ? ' recovery' : ' recoveries');
    el('events').href = '/api/expenses/' + run.id + '/events';
    poll(run);
  }
  const paused = !run.job && run.status === 'running' && run.trace.at(-1)?.tool === 'planner_error';
  el('idle').hidden = true;
  el('revision').textContent = 'Saved · v' + run.version;
  el('status').textContent = paused ? 'Paused for retry' : states[run.status];
  el('status').dataset.state = paused ? 'paused' : run.status;
  const name = run.planner === 'ollama' ? 'Ollama · ' + run.model : 'Local · Naive Bayes';
  el('summary').textContent = [run.purpose, run.vendor, amount(run.yen), run.receipt || 'No reference', name].join(' · ');
  if (run.owner_name) el('summary').textContent += ' · Submitted by ' + run.owner_name;
  el('trace').replaceChildren();
  for (const step of run.trace) {
    const row = document.createElement('li');
    if (!step.ok) row.className = 'blocked';
    row.append(node('small', step.elapsed_ms < 10 ? step.elapsed_ms + ' ms' : millis(step.elapsed_ms)), node('strong', labels[step.tool]), node('p', step.result));
    if (step.mcp) {
      const call = step.mcp;
      const result = call.error ? 'Failed' : call.within_limit ? 'Within limit' : 'Over limit';
      const line = node('div', 'MCP · ' + call.name + ' · ' + result);
      line.className = 'tool-result';
      if (Number.isFinite(call.elapsed_ms)) line.append(node('span', millis(call.elapsed_ms)));
      row.append(line);
    }
    el('trace').append(row);
  }
  const inference = run.trace.findLast(step => step.inference)?.inference;
  el('usage').textContent = '';
  el('usage').hidden = !inference || inference.output_tokens === undefined;
  if (!el('usage').hidden) {
    el('usage').textContent = 'Ollama · ' + (inference.input_tokens ?? '—') + ' input tokens · ' +
      inference.output_tokens + ' output tokens · ' + millis(inference.latency_ms) +
      (inference.model_digest ? ' · Model ' + inference.model_digest.slice(0, 12) : '');
  }
  const reasonShown = run.trace.at(-1)?.result === run.detail;
  const decidedBy = run.reviewer_name || run.reviewer;
  el('detail').textContent = reasonShown ? '' : run.detail + (decidedBy ? ' By ' + decidedBy : '');
  el('cancel').hidden = run.status !== 'running';
  el('resume').hidden = run.status !== 'running' || Boolean(run.job && run.job !== 'draft');
  el('one').hidden = Boolean(run.job) || paused || run.status !== 'running';
  el('resume').textContent = paused ? 'Retry model' : 'Resume checks';
  const mine = account && account.sub === run.owner_sub;
  const canDecide = !account || (!mine && account.role === 'reviewer');
  const canChange = !account || (mine && account.role !== 'administrator');
  el('controls').hidden = run.status === 'running' ? !canChange : run.status !== 'review' || !canDecide;
  el('decision').hidden = run.status !== 'review' || !canDecide;
  el('permission').hidden = !account || run.status !== 'review' || canDecide;
  el('permission').textContent = mine ? 'Another reviewer must decide your claim.' : 'Read-only audit access.';
}
async function historyList() {
  const [items, metrics] = await Promise.all([request(''), request('/metrics')]);
  const stats = metrics.ollama;
  el('workload').hidden = !metrics.jobs;
  if (metrics.jobs) {
    el('workload').textContent = 'Last 100 reviews · ' + (metrics.jobs.queued || 0) + ' queued · ' +
      (metrics.jobs.active || 0) + ' active · ' + (metrics.jobs.retry_wait || 0) +
      ' retrying · ' + metrics.recoveries + ' worker recoveries';
  }
  el('calls').textContent = stats.calls;
  el('errors').textContent = stats.errors;
  el('p50').textContent = millis(stats.p50_ms);
  el('p95').textContent = millis(stats.p95_ms);
  el('tokens').textContent = stats.input_tokens + ' / ' + stats.output_tokens;
  const container = el('history');
  container.replaceChildren();
  if (!items.length) container.append(node('p','Your last 30 reviews will appear here.'));
  for (const item of items) {
    const button = document.createElement('button');
    const owner = item.owner_name ? item.owner_name + ' · ' : '';
    for (const text of [owner + item.vendor, item.receipt || 'Missing', amount(item.yen), item.job && item.status === 'running' ? jobs[item.job] : states[item.status]]) {
      button.append(node('span', text));
    }
    button.onclick = () => act(async () => {
      display(await request('/' + item.id));
      el('status').focus({preventScroll: true});
      el('status').closest('.evidence').scrollIntoView({block: 'nearest'});
    });
    container.append(button);
  }
}
async function act(fn) {
  if (busy) return;
  busy = true;
  el('message').textContent = '';
  document.querySelectorAll('button,input').forEach(x => x.disabled = true);
  try {
    await fn();
    await historyList();
  } catch (error) {
    el('message').textContent = error.message + ' Reopen the record from history to check its current state.';
    try { await historyList(); } catch { /* Keep the first error visible. */ }
  } finally {
    busy = false;
    document.querySelectorAll('button,input').forEach(x => x.disabled = false);
  }
}
function millis(n) {
  if (n == null) return '—';
  return n >= 1000 ? (n / 1000).toFixed(2) + ' s' : Math.round(n) + ' ms';
}
async function advance(single = false) {
  if (current.status !== 'running') return;
  el('status').textContent = 'Checking claim…';
  el('controls').hidden = true;
  el('detail').textContent = 'Saving each completed check.';
  const path = '/' + current.id + (single ? '/step' : '/run');
  display(await request(path, {version:current.version}));
}
async function create(automatic) {
  pendingKey ??= crypto.randomUUID();
  display(await request(automatic ? '' : '?draft=true', {request_id:pendingKey, vendor:el('vendor').value, purpose:el('purpose').value,
    receipt:el('receipt').value, yen:Number(el('yen').value)}));
  pendingKey = null;
  if (automatic && !current.job) await advance();
}
el('samples').onclick = event => {
  const data = scenarios[event.target.dataset.sample];
  if (!data) return;
  ['purpose','vendor','yen','receipt'].forEach((id, i) => el(id).value=data[i]);
  pendingKey = null;
};
el('claim').oninput = () => pendingKey=null;
el('claim').onsubmit = event => { event.preventDefault(); act(() => create(true)); };
el('save').onclick = () => { if (el('claim').reportValidity()) act(() => create(false)); };
el('one').onclick = () => act(() => advance(true));
el('resume').onclick = () => act(() => advance());
for (const action of ['approve','reject','cancel']) {
  el(action).onclick = () => act(async () => {
    const payload = {action, version:current.version};
    if (!account) payload.reviewer = action === 'cancel' ? 'Demo operator' : el('reviewer').value.trim();
    display(await request('/' + current.id + '/decision', payload));
  });
}
el('reload').onclick = () => act(async () => {
  if (current) display(await request('/' + current.id));
});
fetch('/api/ai/config').then(r => {
  if (r.status === 401) location.replace('/expenses');
  if (!r.ok) throw new Error();
  return r.json();
}).then(info => {
  if (info.account) signedIn(info);
  if (info.expense_backend === 'postgres') {
    tracing = info.expense_tracing === true;
    showTraceLink(current);
    el('engine').textContent = 'PostgreSQL · Redis' + (info.expense_tools === 'mcp' ? ' · MCP' : '');
    el('start').textContent = 'Queue review';
  }
  el('mode').textContent = info.expense_mode === 'ollama-local' ?
    'Ollama · ' + info.expense_model : 'Offline · Naive Bayes';
  el('reload').click();
}).catch(() => { el('mode').textContent = 'Configuration unavailable'; });
