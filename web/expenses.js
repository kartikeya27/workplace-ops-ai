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
  el('attachment').hidden = admin;
  if (admin) {
    el('policy-admin').hidden = false;
    loadPolicies();
  }
  el('scan-help').hidden = admin;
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


let policyVersion = null;
async function policyRequest(path = '', body = null) {
  const options = body ? {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Expense-CSRF': csrf},
    body: JSON.stringify(body)
  } : {};
  const response = await fetch('/api/expense-policies' + path, options);
  if (response.status === 401) { location.replace('/expenses'); return null; }
  const payload = await response.json();
  if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Policy request failed');
  return payload;
}
async function loadPolicies() {
  try {
    const [currentPolicy, history] = await Promise.all([
      policyRequest(), policyRequest('/history')
    ]);
    if (!currentPolicy) return;
    policyVersion = currentPolicy.version;
    for (const key of ['travel', 'software', 'supplies']) {
      el('policy-' + key).value = currentPolicy[key + '_yen'];
    }
    el('policy-version').textContent = 'Active version ' + policyVersion + ' · ' + account.tenant.toUpperCase();
    const container = el('policy-history');
    container.replaceChildren();
    for (const item of history || []) {
      const row = node('p', 'v' + item.version + ' · Travel ' + amount(item.travel_yen) +
        ' · Software ' + amount(item.software_yen) + ' · Supplies ' + amount(item.supplies_yen) +
        ' · Updated by ' + item.updated_by);
      container.append(row);
    }
    el('policy-feedback').textContent = '';
  } catch (error) {
    el('policy-feedback').textContent = error.message;
  }
}
el('policy-refresh').onclick = () => loadPolicies();
el('policy-form').onsubmit = async event => {
  event.preventDefault();
  if (policyVersion === null || !el('policy-form').reportValidity()) return;
  const button = el('policy-save');
  button.disabled = true;
  try {
    await policyRequest('', {
      version: policyVersion,
      ...Object.fromEntries(['travel','software','supplies'].map(k =>
        [k, Number(el('policy-' + k).value)]))
    });
    await loadPolicies();
    el('policy-feedback').textContent = 'Policy saved. Future claims use this version.';
  } catch (error) {
    el('policy-feedback').textContent = error.message + '. Reload the policy before retrying.';
  } finally {
    button.disabled = false;
  }
};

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
let scan = null;
let scanFailed = false;
let previewing = false;
const fields = {vendor:'Vendor', yen:'Amount', purchase_date:'Date', receipt:'Receipt'};
function claimValues() {
  return {vendor:el('vendor').value, purpose:el('purpose').value, receipt:el('receipt').value,
    yen:Number(el('yen').value), ...(scan ? {scan_id:scan.scan_id, purchase_date:el('purchase-date').value} : {})};
}
function comparison(claim, documentScan, checks) {
  el('scan-result').hidden = !documentScan;
  el('scan-rows').replaceChildren();
  if (!documentScan) return;
  el('scan-timing').textContent = 'Local OCR · ' + millis(documentScan.elapsed_ms);
  for (const [key, label] of Object.entries(fields)) {
    const printed = documentScan.fields[key];
    const value = claim[key];
    const format = x => x == null || x === '' ? '—' : key === 'yen' ? amount(x) : x;
    const row = document.createElement('tr');
    row.dataset.check = checks[key];
    const left = node('td',format(value));
    const right = node('td',format(printed));
    left.dataset.label = 'Claim';
    right.dataset.label = 'Receipt';
    row.append(node('th',label),left,right,node('td',
      {match:'Match', mismatch:'Mismatch', unreadable:'Unreadable'}[checks[key]]));
    el('scan-rows').append(row);
  }
}
function previewScan() {
  if (!previewing) {
    clearTimeout(refreshTimer);
    current = null;
    previewing = true;
    for (const id of ['queue','idle','controls','permission','usage','correction']) el(id).hidden = true;
    el('trace').replaceChildren();
    el('revision').textContent = el('detail').textContent = '';
    el('status').textContent = 'Receipt scanned';
    el('status').dataset.state = 'preview';
    el('summary').textContent = 'Preview only. Missing or conflicting details will stop the review.';
  }
  // Preview only. The ledger and approval path recompute every comparison.
  const claim = claimValues();
  claim.vendor = claim.vendor.trim().replace(/\s+/g,' ').toUpperCase();
  claim.receipt = claim.receipt.replace(/[- ]/g,'').toUpperCase();
  const checks = {};
  for (const key of Object.keys(fields)) {
    const value = scan.fields[key];
    checks[key] = value == null ? 'unreadable' : value === claim[key] ? 'match' : 'mismatch';
  }
  comparison(claim, scan, checks);
}
function removeScan() {
  scan = pendingKey = null;
  scanFailed = false;
  el('image-file').value = el('purchase-date').value = '';
  el('purchase-date').required = false;
  el('date-field').hidden = el('remove-scan').hidden = true;
  el('scan-note').dataset.error = 'false';
  el('scan-note').textContent = 'Optional · PNG or JPEG up to 4 MiB · Fictional data only';
  if (previewing) {
    comparison(null,null);
    el('status').textContent = 'Ready to begin';
    el('summary').textContent = 'Run the sample claim to see the checks and the selected policy.';
    el('idle').hidden = previewing = false;
  }
}
async function scanImage(file) {
  removeScan();
  el('scan-note').textContent = 'Reading receipt locally…';
  el('remove-scan').hidden = false;
  try {
    if (!file) {
      const sample = await fetch('/api/receipts/sample.png');
      if (sample.status === 401) location.replace('/expenses');
      if (!sample.ok) throw new Error('Could not load the sample.');
      file = await sample.blob();
      el('purpose').value = scenarios.train[0];
      el('vendor').value = 'Sample Rail';
      el('yen').value = 6800;
      el('receipt').value = 'RAIL-7284';
      el('purchase-date').value = '2026-12-15';
    }
    if (file.size > 4*1024*1024) throw new Error('Choose an image up to 4 MiB.');
    const res = await fetch('/api/receipts/scan', {method:'POST',body:file,headers:{'X-Expense-CSRF':csrf}});
    if (res.status === 401) location.replace('/expenses');
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || 'Scan failed.');
    scan = data;
    el('purchase-date').required = true;
    el('date-field').hidden = false;
    el('scan-note').textContent = 'Scan attached · Confirm the purchase date and check all four fields.';
    previewScan();
  } catch (err) {
    scanFailed = true;
    el('scan-note').dataset.error = 'true';
    el('scan-note').textContent = err.message + ' Retry or remove the image.';
  }
}
el('upload').onclick = () => el('image-file').click();
el('image-file').onchange = event => {
  const file = event.target.files[0];
  if (file) act(() => scanImage(file));
};
el('sample-scan').onclick = () => act(() => scanImage(null));
el('remove-scan').onclick = removeScan;

async function request(path, body) {
  const options = body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {};
  if (body && account) options.headers['X-Expense-CSRF'] = csrf;
  const res = await fetch('/api/expenses' + path, options);
  if (res.status === 401) location.replace('/expenses');
  const data = await res.json();
  if (res.status === 404 && body?.scan_id) throw new Error('Receipt scan expired or unavailable. Scan again.');
  if (!res.ok) {
    const message = Array.isArray(data.detail) ? data.detail.map(d => d.loc.at(-1) + ' — ' + d.msg).join('. ') : data.detail;
    throw new Error(message || 'Could not load review');
  }
  return data;
}
let correctionResult = null;
function showCorrection(run) {
  if (correctionResult?.id !== run.id) correctionResult = null;
  const owner = account && account.role !== 'administrator' && run.owner_sub === account.sub;
  const editable = owner && run.correction_fields?.length && !run.correction_id;
  const linked = run.correction_id || correctionResult?.source;
  el('correction').hidden = !linked && !editable;
  el('correction-preview').hidden = true;
  el('review-correction').setAttribute('aria-expanded', 'false');
  el('review-correction').hidden = !editable;
  el('linked-claim').hidden = !linked;
  el('correction-values').replaceChildren();
  if (linked) {
    el('correction-note').hidden = false;
    el('correction-note').textContent = correctionResult?.message ||
      'This original claim is saved with its receipt mismatch. A corrected claim is linked.';
    el('linked-claim').textContent = correctionResult ? 'View original' : 'Open linked claim';
    el('linked-claim').onclick = () => act(async () => {
      display(await request('/' + linked));
      el('status').focus();
    });
  } else if (editable) {
    el('correction-note').hidden = false;
    el('correction-note').textContent = 'If the receipt is correct, you can reuse the saved scan.';
  }
}
el('review-correction').onclick = () => {
  const list = el('correction-values');
  list.replaceChildren();
  for (const key of current.correction_fields) {
    const format = value => key === 'yen' ? amount(value) : value || '—';
    const row = document.createElement('li');
    row.append(node('span',fields[key]), node('del',format(current[key])), ' → ',
      node('b',format(current.receipt_scan.fields[key])));
    list.append(row);
  }
  el('review-correction').hidden = el('correction-note').hidden = true;
  el('review-correction').setAttribute('aria-expanded','true');
  el('correction-preview').hidden = false;
  el('cancel-correction').focus();
};
el('cancel-correction').onclick = () => {
  showCorrection(current);
  el('review-correction').focus();
};
el('confirm-correction').onclick = () => act(async () => {
  const source = current.id;
  const result = await request('/' + source + '/correct', {version:current.version});
  const messages = {
    reused:'Opened your matching claim. No new review was queued.',
    queued:'Correction queued. The original claim remains in your history.',
    linked:'This correction was already saved. Opened the linked claim.'
  };
  correctionResult = {id:result.claim.id, source, message:messages[result.outcome]};
  display(result.claim);
  el('status').focus();
});
let erpStatusTimer;
async function refreshERP(run) {
  if (current?.id !== run.id || run.status !== 'approved') return;
  try {
    const response = await fetch('/api/erp-status/' + encodeURIComponent(run.id));
    if (current?.id !== run.id) return;
    if (!response.ok) throw new Error('Status temporarily unavailable');
    const item = await response.json();
    if (current?.id !== run.id) return;
    const names = {pending:'Waiting to synchronize', synchronized:'Synchronized locally',
      manual_review:'Manual review required', not_exported:'Historical approval · not exported',
      not_applicable:'Not applicable'};
    el('erp-status-text').textContent = (names[item.state] || 'Unknown status') +
      (item.reference ? ' · ' + item.reference : '') +
      (item.attempts ? ' · Attempts ' + item.attempts : '') +
      (item.last_error ? ' · ' + item.last_error : '');
    el('erp-retry').hidden = !(account?.role === 'administrator' &&
      item.state === 'manual_review');
    el('erp-events').hidden = !['administrator', 'reviewer'].includes(account?.role);
    el('erp-events').href = '/api/erp-status/' + encodeURIComponent(run.id) + '/events';
    if (item.state === 'pending') {
      erpStatusTimer = setTimeout(() => refreshERP(run), 2500);
    }
  } catch {
    if (current?.id === run.id) {
      el('erp-status-text').textContent = 'Status unavailable · Refresh this claim';
    }
  }
}
el('erp-retry').onclick = () => act(async () => {
  if (!current || current.status !== 'approved' || account?.role !== 'administrator') return;
  const run = current;
  const response = await fetch('/api/erp-status/' + encodeURIComponent(run.id) + '/retry', {
    method:'POST', headers:{'X-Expense-CSRF': csrf}
  });
  if (!response.ok) throw new Error('ERP retry was not accepted');
  await refreshERP(run);
});
function display(run) {
  clearTimeout(refreshTimer);
  clearTimeout(erpStatusTimer);
  el('erp-status-box').hidden = run.status !== 'approved';
  el('erp-retry').hidden = true;
  el('erp-events').hidden = true;
  if (run.status === 'approved') {
    el('erp-status-text').textContent = 'Checking local ERP status…';
  }
  current = run;
  if (run.status === 'approved') void refreshERP(run);
  previewing = false;
  comparison(run, run.receipt_scan, run.receipt_checks);
  showCorrection(run);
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
  el('revision').textContent = 'Saved · v' + run.version + (run.policy_snapshot ? ' · Policy v' + run.policy_snapshot.version : '');
  el('status').textContent = paused ? 'Paused for retry' : states[run.status];
  el('status').dataset.state = paused ? 'paused' : run.status;
  const name = run.planner === 'ollama' ? 'Ollama · ' + run.model : 'Local · Naive Bayes';
  el('summary').textContent = [run.purpose, run.vendor, amount(run.yen), run.receipt || 'No reference', name].join(' · ');
  if (run.owner_name) el('summary').textContent += ' · Submitted by ' + run.owner_name;
  el('trace').replaceChildren();
  for (const step of run.trace) {
    const row = document.createElement('li');
    if (!step.ok) row.className = 'blocked';
    const title = run.receipt_scan && step.tool === 'receipt' ? 'Receipt fields' : labels[step.tool];
    row.append(node('small', step.elapsed_ms < 10 ? step.elapsed_ms + ' ms' : millis(step.elapsed_ms)), node('strong', title), node('p', step.result));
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
    const status = item.correction_id ? 'Correction linked' :
      item.job && item.status === 'running' ? jobs[item.job] : states[item.status];
    for (const text of [owner + item.vendor, item.receipt || 'Missing', amount(item.yen), status]) {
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
  if (scanFailed) throw new Error('Retry the scan or remove the image before submitting.');
  pendingKey ??= crypto.randomUUID();
  display(await request(automatic ? '' : '?draft=true', {request_id:pendingKey, ...claimValues()}));
  pendingKey = null;
  if (automatic && !current.job) await advance();
}
el('samples').onclick = event => {
  const data = scenarios[event.target.dataset.sample];
  if (!data) return;
  removeScan();
  ['purpose','vendor','yen','receipt'].forEach((id, i) => el(id).value=data[i]);
  pendingKey = null;
};
el('claim').oninput = event => {
  pendingKey = null;
  if (scan && event.target.id !== 'image-file') previewScan();
};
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
