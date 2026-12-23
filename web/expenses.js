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
  missing: ['Printer toner cartridge','Sample Office',2300,'']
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
  el('status').textContent = states[run.status];
  el('status').dataset.state = run.status;
  const name = run.planner === 'ollama' ? 'Ollama · ' + run.model : 'Local · Naive Bayes';
  el('summary').textContent = [run.purpose, run.vendor, amount(run.yen), run.receipt || 'No reference', name].join(' · ');
  el('trace').replaceChildren();
  for (const step of run.trace) {
    const row = document.createElement('li');
    if (!step.ok) row.className = 'blocked';
    row.append(node('small', step.elapsed_ms + ' ms'), node('strong', labels[step.tool]), node('p', step.result));
    el('trace').append(row);
  }
  el('detail').textContent = run.detail + (run.reviewer ? ' By ' + run.reviewer : '');
  el('controls').hidden = !['running','review'].includes(run.status);
  el('resume').hidden = el('one').hidden = run.status !== 'running';
  el('decision').hidden = run.status !== 'review';
}
async function historyList() {
  const items = await request('');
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
async function advance(count) {
  for (let i=0; i<count && current.status==='running'; i++) {
    display(await request('/' + current.id + '/step', {version:current.version}));
  }
}
async function create(automatic) {
  pendingKey ??= crypto.randomUUID();
  display(await request('', {request_id:pendingKey, vendor:el('vendor').value, purpose:el('purpose').value,
    receipt:el('receipt').value, yen:Number(el('yen').value)}));
  pendingKey = null;
  if (automatic) await advance(3);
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
el('one').onclick = () => act(() => advance(1));
el('resume').onclick = () => act(() => advance(3));
for (const action of ['approve','reject','cancel']) {
  el(action).onclick = () => act(async () => {
    const reviewer = action === 'cancel' ? 'Demo operator' : el('reviewer').value.trim();
    display(await request('/' + current.id + '/decision', {action, reviewer, version:current.version}));
  });
}
el('reload').onclick = () => act(async () => {
  if (current) display(await request('/' + current.id));
});
el('reload').click();
