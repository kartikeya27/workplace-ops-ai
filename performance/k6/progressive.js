// Progressive local synthetic workload.
// Every completed iteration is one approved expense synchronized to the simulated ERP.
import http from 'k6/http';
import { check, fail, sleep } from 'k6';
import exec from 'k6/execution';
import { Counter, Trend } from 'k6/metrics';
import crypto from 'k6/crypto';

const api = 'http://127.0.0.1:18221';
const issuer = 'http://localhost:8288';
const runId = __ENV.PERF_RUN_ID;
if (!/^[0-9a-f]{16}$/.test(runId || '')) throw new Error('PERF_RUN_ID must be 16 lowercase hex characters');
const vendor = 'PERF-BASE-' + runId;
const accounts = JSON.parse(open('../../artifacts/performance/accounts.json'));
const latency = new Trend('expense_api_ms', true);
const workflow = new Trend('expense_workflow_ms', true);
const completed = new Counter('expense_workflows_completed');
const samples = new Counter('expense_api_samples');
let users;
let authenticatedAt = 0;
const vus = Number(__ENV.PERF_VUS);
if (![10, 25, 50].includes(vus)) throw new Error('Invalid progressive concurrency');
const stages = new Counter('expense_workflow_stages');

export const options = {
  scenarios: { baseline: { executor: 'constant-vus', vus: vus, duration: '300s', gracefulStop: '90s' } },
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)'],
  thresholds: {
    checks: [{ threshold: 'rate==1', abortOnFail: true }],
    expense_workflows_completed: ['count>=5'],
    expense_api_samples: ['count>=35'],
    expense_api_ms: ['p(95)<500', 'p(99)<1000'],
    http_req_failed: [{ threshold: 'rate<0.01', abortOnFail: true, delayAbortEval: '10s' }],
  },
};

function uuid() {
  const bytes = new Uint8Array(crypto.randomBytes(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const h = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
  return [h.slice(0, 8), h.slice(8, 12), h.slice(12, 16), h.slice(16, 20), h.slice(20)].join('-');
}

function assert(ok, label) {
  if (!check(ok, { [label]: v => v === true })) { sleep(1); fail(label); }
}

function login(name, tenant, role) {
  const jar = new http.CookieJar();
  const opts = { jar, redirects: 0, timeout: '15s', tags: { name: 'oidc' } };
  let r = http.get(api + '/auth/login', opts);
  assert(r.status === 303 && (r.headers.Location || '').startsWith(issuer + '/'), 'local auth redirect');
  r = http.get(r.headers.Location, opts);
  const form = r.html().find('form#kc-form-login');
  const action = form.attr('action');
  assert(r.status === 200 && typeof action === 'string' && action.startsWith(issuer + '/'), 'local login form');
  r = http.post(action, { username: name, password: accounts[name], credentialId: '' }, opts);
  assert([302, 303].includes(r.status) && (r.headers.Location || '').startsWith(api + '/auth/callback?'), 'local callback');
  r = http.get(r.headers.Location, opts);
  assert(r.status === 303, 'signed session');
  r = http.get(api + '/api/ai/config', opts);
  assert(r.status === 200, 'authenticated configuration');
  const c = r.json();
  assert(c.account.name === name && c.account.tenant === tenant && c.account.role === role &&
         c.expense_mode === 'deterministic', 'signed identity and mode');
  return { jar, headers: { Origin: api, 'X-Expense-CSRF': c.csrf, 'Content-Type': 'application/json' }, redirects: 0 };
}

function call(method, path, session, expected, body, label) {
  const r = http.request(method, api + path, body === undefined ? null : JSON.stringify(body), {
    ...session, timeout: '15s', tags: { name: label }, responseCallback: http.expectedStatuses(expected),
  });
  latency.add(r.timings.duration);
  samples.add(1);
  if (r.status !== expected) console.error(JSON.stringify({
    op: label, expected_status: expected, actual_status: r.status,
    error_code: r.error_code || 0, duration_ms: r.timings.duration, at: new Date().toISOString(),
  }));
  if (r.status === 401) exec.test.abort('Unexpected authentication failure; no write replay');
  assert(r.status === expected, label + ' status');
  return r.json();
}

function poll(path, session, predicate, label) {
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    const obj = call('GET', path, session, 200, undefined, label);
    if (predicate(obj)) return obj;
    sleep(0.5);
  }
  exec.test.abort(label + ' deadline exceeded');
}

export default function () {
  if (!users || Date.now() - authenticatedAt > 600000) {
  users = {
    staff: [login('alice', 'north', 'employee'), login('maya', 'south', 'employee')],
    reviewers: [login('riley', 'north', 'reviewer'), login('leo', 'south', 'reviewer')],
  };
  authenticatedAt = Date.now();
  }
  const tenantIndex = (__VU + __ITER) % 2;
  const start = Date.now();
  const key = uuid();
  const payload = {
    request_id: key, vendor, purpose: 'Office stationery and printer paper',
    receipt: key.replace(/-/g, ''), yen: 1200,
  };
  const person = users.staff[tenantIndex];
  const reviewer = users.reviewers[tenantIndex];
  const peer = users.staff[1 - tenantIndex];
  const claim = call('POST', '/api/expenses', person, 202, payload, 'submit');
  stages.add(1, {stage: 'submitted'});
  const replay = call('POST', '/api/expenses', person, 202, payload, 'replay');
  assert(claim.id === replay.id, 'idempotent submission');
  const path = '/api/expenses/' + claim.id;
  call('GET', path, peer, 404, undefined, 'cross tenant denied');
  const ready = poll(path, person, d => d.job === 'complete', 'processing poll');
  assert(ready.status === 'review', 'human review required');
  stages.add(1, {stage: 'review'});
  const decided = call('POST', path + '/decision', reviewer, 200,
                       { version: ready.version, action: 'approve' }, 'approve');
  assert(decided.status === 'approved', 'approved');
  stages.add(1, {stage: 'approved'});
  const erp = poll('/api/erp-status/' + claim.id, person,
                   d => d.state === 'synchronized', 'erp poll');
  assert(typeof erp.reference === 'string' && erp.reference.startsWith('ERP-') &&
         erp.attempts >= 1, 'synchronized ERP');
  call('GET', '/api/erp-status/' + claim.id, peer, 404, undefined, 'cross tenant ERP denied');
  workflow.add(Date.now() - start);
  stages.add(1, {stage: 'synchronized'});
  completed.add(1);
}
