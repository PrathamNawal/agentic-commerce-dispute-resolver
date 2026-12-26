import { readFileSync } from 'node:fs';
import { expect, type Page, test } from '@playwright/test';

const API = 'http://localhost:8090';
const FIELDS = ['id', 'buyer_agent', 'merchant', 'transaction', 'agent_action_log', 'dispute_reason'];
const disputes = JSON.parse(readFileSync('../data/disputes.json', 'utf8')) as Record<string, unknown>[];
const run = Date.now();
let n = 0;

async function call(path: string, method = 'GET', body?: unknown, role = 'admin') {
  const login = await fetch(`${API}/auth/dev-login`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ name: 'setup', role }) });
  const { token } = await login.json();
  const res = await fetch(`${API}/v1${path}`, { method, headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
  expect(res.ok, `${method} ${path}: ${res.status}`).toBeTruthy();
  return res.json();
}
async function settings(change: object) {
  await call('/settings', 'PUT', { ...(await call('/settings')), ...change });
}
async function newCase(id: string, order?: string): Promise<string> {
  const record = Object.fromEntries(Object.entries(disputes.find((d) => d.id === id)!).filter(([k]) => FIELDS.includes(k)));
  if (order) record.transaction = { ...(record.transaction as object), order_ref: order };
  const made = await call('/cases', 'POST', { external_id: `${id}-${run}-${n++}`, source: 'e2e', record });
  await expect.poll(async () => (await call(`/cases/${made.id}`)).state, { timeout: 15_000 }).toBe('awaiting_review');
  return made.id;
}
async function open(page: Page, id: string, role = 'reviewer') {
  await page.goto(`/cases/${id}`);
  await page.getByLabel('Your name').fill('dana');
  await page.getByLabel('Role').selectOption(role);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByText('What the shopping agent did')).toBeVisible();
}
test.beforeEach(() => settings({ automation_level: 'suggest', kill_switch: false }));

test('approve pays once, closes the case and lands in an intact history', async ({ page }) => {
  const id = await newCase('D-002');
  await open(page, id);
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('Refund sent.', { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText('finished')).toBeVisible();
  const done = await call(`/cases/${id}`);
  expect(done.state).toBe('closed');
  expect(done.refund.amount_usd).toBe(89.99);
  await page.getByRole('link', { name: 'History' }).click();
  await expect(page.getByText('Record chain intact')).toBeVisible();
});

test('edit to a smaller refund pays the edited amount', async ({ page }) => {
  const id = await newCase('D-004');
  await open(page, id);
  await page.getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Refund', { exact: true }).check();
  await page.getByLabel('Refund amount (USD)').fill('6.48');
  await page.getByLabel('Note (required)').fill('Only the price rise');
  await page.getByRole('button', { name: 'Save decision' }).click();
  await expect(page.getByText('Refund sent.', { exact: true })).toBeVisible({ timeout: 15_000 });
  expect((await call(`/cases/${id}`)).refund.amount_usd).toBe(6.48);
});

test('kill switch: an approved refund is not sent, and can be retried after', async ({ page }) => {
  const id = await newCase('D-002');
  await settings({ kill_switch: true });
  await open(page, id);
  await expect(page.getByRole('status').filter({ hasText: 'Kill switch is on.' })).toBeVisible();
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible({ timeout: 15_000 });
  expect((await call(`/cases/${id}`)).refund).toBeNull();
  await settings({ kill_switch: false });
  await page.getByRole('button', { name: 'Retry' }).click();
  await expect(page.getByText('Refund sent.', { exact: true })).toBeVisible({ timeout: 15_000 });
});

test('shadow hides the suggestion until the person decides, then pays nothing', async ({ page }) => {
  await settings({ automation_level: 'shadow' });
  const id = await newCase('D-008');
  await open(page, id);
  await expect(page.getByText('Hidden until you decide')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);
  await page.getByLabel('Turn down', { exact: true }).check();
  await page.getByLabel('Note (required)').fill('My own view');
  await page.getByRole('button', { name: 'Save decision' }).click();
  await expect(page.getByText('Hidden until you decide')).toHaveCount(0);
  await expect.poll(async () => (await call(`/cases/${id}`)).state).toBe('closed');
  expect((await call(`/cases/${id}`)).refund).toBeNull();
});

test('a second complaint about one order cannot refund the same money again', async ({ page }) => {
  const [first, second] = [await newCase('D-002', `o-${run}`), await newCase('D-002', `o-${run}`)];
  const detail = await call(`/cases/${first}`);
  await call(`/cases/${first}/decision`, 'POST', { action: 'edit', decision: 'refund', amount_usd: 80, note: 'Most of it', version: detail.version });
  await open(page, second);
  await expect(page.getByText('At most $9.99 of this order can still be refunded.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve' })).toBeDisabled();
  await page.getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Refund', { exact: true }).check();
  await expect(page.getByLabel('Refund amount (USD)')).toHaveValue('9.99');
  await page.getByLabel('Note (required)').fill('The rest');
  await page.getByRole('button', { name: 'Save decision' }).click();
  await expect(page.getByText('Refund sent.', { exact: true })).toBeVisible({ timeout: 15_000 });
  expect((await call(`/cases/${second}`)).refund.amount_usd).toBe(9.99);
});

test('a viewer can read a case but not decide', async ({ page }) => {
  await open(page, await newCase('D-005'), 'viewer');
  await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);
});
