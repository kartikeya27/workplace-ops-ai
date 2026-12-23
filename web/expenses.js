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
let current = null;
let pendingKey = null;
let busy = false;

function node(tag, text) {
  const n = document.createElement(tag);
  n.textContent = text;
  return n;
}
async function request(path, body) {
  const options = body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {};
  const res = await fetch('/api/expenses' + path, options);
  const data = await res.json();
  if (!res.ok) {
    const message = Array.isArray(data.detail) ? data.detail.map(d => d.loc.at(-1) + ' — ' + d.msg).join('. ') : data.detail;
    throw new Error(message || 'Could not load review');
  }
  return data;
}
function display(run) {
  current = run;
  const paused = run.status === 'running' && run.trace.at(-1)?.tool === 'planner_error';
  el('idle').hidden = true;
  el('revision').textContent = 'Saved · v' + run.version;
  el('status').textContent = paused ? 'Paused for retry' : states[run.status];
  el('status').dataset.state = paused ? 'paused' : run.status;
  const name = run.planner === 'ollama' ? 'Ollama · ' + run.model : 'Local · Naive Bayes';
  el('summary').textContent = [run.purpose, run.vendor, amount(run.yen), run.receipt || 'No reference', name].join(' · ');
  el('trace').replaceChildren();
  for (const step of run.trace) {
    const row = document.createElement('li');
    if (!step.ok) row.className = 'blocked';
    row.append(node('small', step.elapsed_ms < 10 ? step.elapsed_ms + ' ms' : millis(step.elapsed_ms)), node('strong', labels[step.tool]), node('p', step.result));
    el('trace').append(row);
  }
  const inference = run.trace.at(-1)?.inference;
  el('usage').textContent = '';
  el('usage').hidden = !inference || inference.output_tokens === undefined;
  if (!el('usage').hidden) {
    el('usage').textContent = 'Ollama · ' + (inference.input_tokens ?? '—') + ' input tokens · ' +
      inference.output_tokens + ' output tokens · ' + millis(inference.latency_ms);
  }
  const reasonShown = run.trace.at(-1)?.result === run.detail;
  el('detail').textContent = reasonShown ? '' : run.detail + (run.reviewer ? ' By ' + run.reviewer : '');
  el('controls').hidden = !['running','review'].includes(run.status);
  el('resume').hidden = el('cancel').hidden = run.status !== 'running';
  el('one').hidden = paused || run.status !== 'running';
  el('resume').textContent = paused ? 'Retry model' : 'Resume checks';
  el('decision').hidden = run.status !== 'review';
}
async function historyList() {
  const [items, metrics] = await Promise.all([request(''), request('/metrics')]);
  const stats = metrics.ollama;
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
    for (const text of [item.vendor, item.receipt || 'Missing', amount(item.yen), states[item.status]]) {
      button.append(node('span', text));
    }
    button.onclick = () => act(async () => display(await request('/' + item.id)));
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
  display(await request('', {request_id:pendingKey, vendor:el('vendor').value, purpose:el('purpose').value,
    receipt:el('receipt').value, yen:Number(el('yen').value)}));
  pendingKey = null;
  if (automatic) await advance();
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
    const reviewer = action === 'cancel' ? 'Demo operator' : el('reviewer').value.trim();
    display(await request('/' + current.id + '/decision', {action, reviewer, version:current.version}));
  });
}
el('reload').onclick = () => act(async () => {
  if (current) display(await request('/' + current.id));
});
fetch('/api/ai/config').then(r => r.json()).then(info => {
  el('mode').textContent = info.mode === 'ollama-local' ?
    'Ollama · ' + info.model : 'Offline · Naive Bayes';
}).catch(() => { el('mode').textContent = 'Configuration unavailable'; });
el('reload').click();
