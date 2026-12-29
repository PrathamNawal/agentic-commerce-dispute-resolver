// Stand-in for the backend in contracts/CONTRACT.md. Made-up data, in memory, for local work and tests.
import { createHmac } from 'node:crypto';
import { createServer } from 'node:http';
import { buildCases } from './cases.mjs';

const PORT = Number(process.env.MOCK_PORT ?? 8000);
const SECRET = 'mock-only-not-a-secret';
const b64 = (v) => Buffer.from(JSON.stringify(v)).toString('base64url');
const sign = (body) => createHmac('sha256', SECRET).update(body).digest('base64url');

let db, config;
const streams = new Set();

function reset() {
  for (const s of streams) s.res.end();
  db = { cases: buildCases(), settings: { automation_level: 'suggest', kill_switch: false, version: 1 }, audit: [] };
  // fail: null | 'down' | '500'
  config = { fail: null, chainOk: true, autoStepMs: Number(process.env.MOCK_STEP_MS ?? 5000), pageSize: 100, expiredBefore: 0 };
  audit('system', 'seeded', null, {});
}

function audit(actor, action, case_id, data) {
  const prev_hash = db.audit.at(-1)?.hash ?? '0'.repeat(64);
  const entry = { seq: db.audit.length + 1, at: new Date().toISOString(), actor, action, case_id, data, prev_hash };
  db.audit.push({ ...entry, hash: createHmac('sha256', SECRET).update(JSON.stringify(entry)).digest('hex') });
}

function addEvent(c, type, data) {
  const event = { seq: c.events.length + 1, at: new Date().toISOString(), type, data };
  c.events.push(event);
  c.updated_at = event.at;
  for (const s of streams) if (s.id === c.id) s.res.write(`data: ${JSON.stringify(event)}\n\n`);
}

/** Plays the next scripted step of a case that is still running. */
function step(c) {
  const next = c.pending.shift();
  if (!next) return;
  addEvent(c, next.type, next.data);
  if (!c.pending.length) {
    Object.assign(c, c.final, { state: 'awaiting_review', version: c.version + 1 });
    addEvent(c, 'escalated', { rules_fired: c.rules_fired, reason: c.reason });
  }
}

const hidden = (c) => db.settings.automation_level === 'shadow' && !c.human_decision;

function summary(c) {
  const keys = ['id', 'external_id', 'source', 'state', 'merchant', 'item', 'amount_usd', 'suggested_decision', 'rules_fired', 'reason', 'created_at', 'updated_at', 'version'];
  const out = Object.fromEntries(keys.map((k) => [k, c[k]]));
  if (hidden(c)) out.suggested_decision = null;
  return out;
}

function redact(event) {
  const { step: name, output } = event.data;
  if (name === 'resolution') return { ...event, data: { step: name } };
  if (name === 'policy' && output) return { ...event, data: { step: name, output: { ...output, supports_resolution: null } } };
  return event;
}

function detail(c) {
  const hide = hidden(c);
  const suggestion = c.suggestion && (hide ? { hidden: true, decision: null, amount_usd: null, rationale: null, buyer_response_draft: null } : c.suggestion);
  return {
    ...summary(c), record: c.record, suggestion, risk: c.risk, human_decision: c.human_decision, refund: c.refund, order: null,
    events: hide ? c.events.map(redact) : c.events, agent_mode: 'scripted',
  };
}

class Fail extends Error {
  constructor(status, code, message) { super(message); this.status = status; this.code = code; }
}

function user(req, ...roles) {
  const [head, body, mac] = (req.headers.authorization ?? '').replace(/^Bearer /, '').split('.');
  if (!mac || sign(`${head}.${body}`) !== mac) throw new Fail(401, 'unauthorized', 'Sign in to continue.');
  const claims = JSON.parse(Buffer.from(body, 'base64url'));
  if (claims.exp * 1000 < Date.now() || claims.iat <= config.expiredBefore) throw new Fail(401, 'token_expired', 'Your sign-in has expired.');
  if (roles.length && !roles.includes(claims.role)) throw new Fail(403, 'forbidden', 'Your role cannot do this.');
  return claims;
}

function decide(c, body, who) {
  if (body.version !== c.version || c.state !== 'awaiting_review') throw new Fail(409, 'conflict', 'This case was already decided or has changed.');
  const { action, note } = body;
  if (!['approve', 'edit', 'reject'].includes(action)) throw new Fail(422, 'invalid', 'Unknown action.');
  if (action === 'edit' && (!body.decision || !note?.trim())) throw new Fail(422, 'invalid', 'An edit needs a decision and a note.');
  const decision = action === 'edit' ? body.decision : action === 'approve' ? c.suggestion.decision : null;
  const amount = decision === 'refund' ? (body.amount_usd ?? (action === 'approve' ? c.suggestion.amount_usd : null) ?? c.amount_usd) : null;
  if (amount !== null && !(amount > 0 && amount <= c.amount_usd)) throw new Fail(422, 'invalid', 'The amount cannot exceed the purchase.');
  c.human_decision = { action, decision, amount_usd: amount, note: note ?? null, by: who, at: new Date().toISOString() };
  c.state = action === 'reject' ? 'rejected' : 'approved';
  c.version += 1;
  addEvent(c, 'decided', { action, decision, by: who });
  audit(who, 'decision', c.id, { action, decision, amount_usd: amount });
  const { kill_switch, automation_level } = db.settings;
  if (amount !== null && !kill_switch && automation_level !== 'shadow') {
    c.refund = { status: 'succeeded', amount_usd: amount, provider: 'sandbox' };
    c.state = 'closed';
    addEvent(c, 'refund_sent', { amount_usd: amount });
  }
}

async function route(req, res, url) {
  const send = (status, value) => res.writeHead(status, { 'content-type': 'application/json' }).end(JSON.stringify(value));
  const path = url.pathname;
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const body = chunks.length ? JSON.parse(Buffer.concat(chunks)) : {};

  if (path.startsWith('/mock/')) {
    const [, , command, id] = path.split('/');
    const c = db.cases.find((x) => x.id === id);
    if (command === 'reset') reset();
    else if (command === 'config') Object.assign(config, body);
    else if (command === 'expire') config.expiredBefore = Date.now() / 1000;
    else if (command === 'step') step(c);
    else if (command === 'drop-streams') for (const s of streams) s.res.end();
    else if (command === 'decide') decide(c, { action: 'approve', version: c.version }, 'sam');
    return send(200, { ok: true, config });
  }
  if (config.fail === 'down') return req.socket.destroy();
  if (config.fail === '500') throw new Fail(500, 'server_error', 'The service had a problem.');
  if (path === '/healthz' || path === '/readyz') return send(200, { ok: true });
  if (path === '/auth/dev-login' && req.method === 'POST') {
    if (!body.name?.trim() || !['viewer', 'reviewer', 'admin'].includes(body.role)) throw new Fail(422, 'invalid', 'Enter a name and choose a role.');
    const iat = Date.now() / 1000;
    const head = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: body.name, name: body.name, role: body.role, iat, exp: Math.floor(iat) + 8 * 3600 })}`;
    return send(200, { token: `${head}.${sign(head)}` });
  }

  if (path === '/v1/me') { const { sub, name, role } = user(req); return send(200, { sub, name, role }); }
  if (path === '/v1/settings' && req.method === 'GET') { user(req); return send(200, db.settings); }
  if (path === '/v1/settings' && req.method === 'PUT') {
    const who = user(req, 'admin').name;
    if (body.version !== db.settings.version) throw new Fail(409, 'conflict', 'Settings changed since you loaded them.');
    db.settings = { automation_level: body.automation_level, kill_switch: body.kill_switch, version: body.version + 1 };
    audit(who, 'settings', null, { automation_level: body.automation_level, kill_switch: body.kill_switch });
    return send(200, db.settings);
  }
  if (path === '/v1/audit') { user(req); return send(200, { items: db.audit, chain_ok: config.chainOk }); }
  if (path === '/v1/cases' && req.method === 'GET') {
    user(req);
    const state = url.searchParams.get('state');
    const limit = Math.min(Number(url.searchParams.get('limit') ?? 20), config.pageSize);
    const start = Number(url.searchParams.get('cursor') ?? 0);
    const all = db.cases.filter((c) => !state || c.state === state);
    return send(200, { items: all.slice(start, start + limit).map(summary), next_cursor: start + limit < all.length ? String(start + limit) : null });
  }
  const match = path.match(/^\/v1\/cases\/([^/]+)(?:\/(events|decision|retry))?$/);
  if (match) {
    const [, id, sub] = match;
    const who = user(req, ...(sub === 'decision' || sub === 'retry' ? ['reviewer', 'admin'] : [])).name;
    const c = db.cases.find((x) => x.id === id);
    if (!c) throw new Fail(404, 'not_found', 'No such case.');
    if (!sub) return send(200, detail(c));
    if (sub === 'events') {
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' });
      res.write(': open\n\n');
      const after = Number(url.searchParams.get('after') ?? 0);
      for (const e of (hidden(c) ? c.events.map(redact) : c.events)) if (e.seq > after) res.write(`data: ${JSON.stringify(e)}\n\n`);
      const stream = { id, res };
      streams.add(stream);
      const timer = config.autoStepMs && c.pending.length ? setInterval(() => step(c), config.autoStepMs) : null;
      res.on('close', () => { clearInterval(timer); streams.delete(stream); });
      return;
    }
    if (sub === 'decision') decide(c, body, who);
    else {
      if (c.state !== 'failed') throw new Fail(409, 'conflict', 'Only a failed case can be retried.');
      Object.assign(c, { state: 'running', version: c.version + 1 });
      addEvent(c, 'queued', { retry: true });
      audit(who, 'retry', c.id, {});
    }
    return send(200, detail(c));
  }
  throw new Fail(404, 'not_found', 'Not found.');
}

reset();
createServer((req, res) => {
  res.setHeader('access-control-allow-origin', '*');
  res.setHeader('access-control-allow-headers', 'authorization, content-type');
  res.setHeader('access-control-allow-methods', 'GET, POST, PUT');
  if (req.method === 'OPTIONS') return res.writeHead(204).end();
  route(req, res, new URL(req.url, 'http://mock')).catch((error) => {
    const status = error.status ?? 500;
    res.writeHead(status, { 'content-type': 'application/json' })
      .end(JSON.stringify({ error: { code: error.code ?? 'server_error', message: error.message } }));
  });
}).listen(PORT, () => console.log(`mock API on :${PORT}`));
