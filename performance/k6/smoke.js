import http from 'k6/http';
import { check, fail, sleep } from 'k6';
import { Trend, Counter } from 'k6/metrics';
import crypto from 'k6/crypto';
function uuid() {
  const bytes = new Uint8Array(crypto.randomBytes(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
}
const accounts = JSON.parse(open('../../artifacts/performance/accounts.json'));
const api = 'http://127.0.0.1:18221';
const issuer = 'http://localhost:8288';
const latency = new Trend('expense_api_ms', true);
const completed = new Counter('expense_workflows_completed');
const samples = new Counter('expense_api_samples');
const workflow = new Trend('expense_workflow_ms', true);
export const options = {
  scenarios: { smoke: { executor: 'shared-iterations', vus: 1, iterations: 1, maxDuration: '4m' } },
  thresholds: { expense_workflows_completed: ['count==2'], expense_api_samples: ['count>=14'], checks: ['rate==1'], expense_api_ms: ['p(95)<500','p(99)<1000'], http_req_failed: ['rate<0.01'] },
};
function requireCheck(ok, name) {
  if (!check(ok, { [name]: v => v === true })) fail(name);
}
function login(name, tenant, role) {
  const jar = new http.CookieJar();
  const p = { jar, redirects: 0, tags: { name: 'oidc' } };
  let r = http.get(api + '/auth/login', p);
  requireCheck(r.status === 303 && r.headers.Location.startsWith(issuer + '/'), 'local auth redirect');
  r = http.get(r.headers.Location, p);
  const form = r.html().find('form#kc-form-login');
  const action = form.attr('action');
  requireCheck(r.status === 200 && typeof action === 'string' && action.startsWith(issuer + '/'), 'local login form');
  r = http.post(action, { username: name, password: accounts[name], credentialId: '' }, p);
  requireCheck([302,303].includes(r.status) && r.headers.Location.startsWith(api + '/auth/callback?'), 'local callback');
  r = http.get(r.headers.Location, p);
  requireCheck(r.status === 303, 'signed session');
  r = http.get(api + '/api/ai/config', p);
  requireCheck(r.status === 200, 'authenticated configuration');
  const c = r.json();
  requireCheck(c.account.name === name && c.account.tenant === tenant && c.account.role === role && c.expense_mode === 'deterministic', 'expected signed identity');
  return { jar, headers: { Origin: api, 'X-Expense-CSRF': c.csrf, 'Content-Type': 'application/json' }, redirects: 0 };
}
function call(method, path, session, expected, body, label) {
  const r = http.request(method, api + path, body === undefined ? null : JSON.stringify(body), {
    ...session, tags: { name: label }, responseCallback: http.expectedStatuses(expected)
  });
  latency.add(r.timings.duration);
  samples.add(1);
  if (r.status !== expected) {
    console.error(JSON.stringify({
      operation: label, expected_status: expected, actual_status: r.status,
      error_code: r.error_code || 0, duration_ms: r.timings.duration,
      connecting_ms: r.timings.connecting, waiting_ms: r.timings.waiting,
      timestamp: new Date().toISOString()
    }));
  }
  requireCheck(r.status === expected, label + ' status');
  return r.json();
}
function poll(path, session, predicate, label) {
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    const data = call('GET', path, session, 200, undefined, label);
    if (predicate(data)) return data;
    sleep(0.5);
  }
  fail(label + ' deadline exceeded');
}
export default function () {
  completed.add(0);
  samples.add(0);
  const north = login('alice','north','employee');
  const south = login('maya','south','employee');
  const reviewers = [login('riley','north','reviewer'), login('leo','south','reviewer')];
  const sessions = [north,south];
  for (let i=0;i<2;i++) {
    const started = Date.now();
    const key = uuid();
    const body = {request_id:key, vendor:'PERFORMANCE SUPPLIES', purpose:'Office stationery and printer paper', receipt:key.replace(/-/g,''), yen:1200};
    const claim = call('POST','/api/expenses',sessions[i],202,body,'submit');
    const replay = call('POST','/api/expenses',sessions[i],202,body,'replay');
    requireCheck(claim.id === replay.id, 'idempotent submission');
    const path = '/api/expenses/' + claim.id;
    call('GET',path,sessions[1-i],404,undefined,'cross tenant denied');
    const ready = poll(path,sessions[i],d=>d.job==='complete','processing poll');
    requireCheck(ready.status==='review','human review required');
    const approved = call('POST',path+'/decision',reviewers[i],200,{version:ready.version,action:'approve'},'approve');
    requireCheck(approved.status==='approved','approved');
    const erp = poll('/api/erp-status/'+claim.id,sessions[i],d=>d.state==='synchronized','erp poll');
    requireCheck(typeof erp.reference==='string' && erp.reference.startsWith('ERP-') && erp.attempts===1,'ERP synchronized once');
    call('GET','/api/erp-status/'+claim.id,sessions[1-i],404,undefined,'cross tenant ERP denied');
    workflow.add(Date.now()-started);
    completed.add(1);
  }
}
