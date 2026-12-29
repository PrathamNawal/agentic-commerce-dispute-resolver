import { expect, type Page, test } from '@playwright/test';

const API = 'http://localhost:8030';
const mock = async (path: string, data: object = {}) => {
  const res = await fetch(`${API}/mock/${path}`, { method: 'POST', body: JSON.stringify(data) });
  expect(res.ok).toBeTruthy();
};

test.beforeEach(() => mock('reset'));

async function signIn(page: Page, role = 'reviewer', path = '/') {
  await page.goto(path);
  await page.getByLabel('Your name').fill('dana');
  await page.getByLabel('Role').selectOption(role);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('navigation')).toBeVisible();
}
const rows = (page: Page) => page.getByRole('list', { name: 'Cases' }).getByRole('listitem');

test('queue to decision: keyboard, plain reasons, refund shown before approving', async ({ page }) => {
  await signIn(page);
  await expect(rows(page)).toHaveCount(6);
  await expect(rows(page).first()).toContainText('The product may be dangerous.');
  await page.keyboard.press('j');
  await page.keyboard.press('j');
  await expect(rows(page).nth(1).getByRole('link')).toBeFocused();
  await page.keyboard.press('Enter');

  await expect(page.getByRole('heading', { level: 1 })).toContainText('$42.50');
  await expect(page.getByText('What the shopping agent did')).toBeVisible();
  await expect(page.getByText('the model learned from made-up data')).toBeVisible();
  await expect(page.getByText('Sends a $42.50 refund.')).toBeVisible();
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('Refund sent.', { exact: true })).toBeVisible();

  await page.getByRole('link', { name: 'History' }).click();
  await expect(page.getByText('Record chain intact')).toBeVisible();
  await expect(page.getByRole('link', { name: 'c_004' })).toBeVisible();
});

test('edit needs a note and an amount within the purchase', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_004');
  await page.getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Refund', { exact: true }).check();
  const save = page.getByRole('button', { name: 'Save decision' });
  await expect(save).toBeDisabled();
  await page.getByLabel('Note (required)').fill('Only the price rise');
  await page.getByLabel('Refund amount (USD)').fill('50');
  await expect(page.getByText('at most $42.50')).toBeVisible();
  await expect(save).toBeDisabled();
  await page.getByLabel('Refund amount (USD)').fill('6.48');
  await expect(page.getByText('Sends a $6.48 refund.')).toBeVisible();
  await save.click();
  await expect(page.getByText('Edit: Refund of $6.48 by dana')).toBeVisible();
});

test('reject closes without money; filters, paging and empty state work', async ({ page }) => {
  await mock('config', { pageSize: 4 });
  await signIn(page);
  await expect(rows(page)).toHaveCount(4);
  await page.getByRole('button', { name: 'Load more' }).click();
  await expect(rows(page)).toHaveCount(6);
  await page.getByLabel('Show').selectOption('queued');
  await expect(page.getByText('No cases match this filter.')).toBeVisible();
  await page.goto('/cases/c_026');
  await page.getByRole('button', { name: 'Reject' }).click();
  await expect(page.getByText('No refund has been sent.')).toBeVisible();
});

test('steps arrive live and resume after the stream drops', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_017');
  await expect(page.getByText('● live')).toBeVisible();
  await mock('step/c_017');
  await expect(page.getByText('Read the complaint')).toBeVisible();
  await mock('drop-streams');
  await mock('step/c_017');
  await mock('step/c_017');
  await expect(page.getByRole('button', { name: 'Approve' })).toBeVisible();
  await expect(page.getByText('Read the complaint')).toHaveCount(1);
  await expect(page.getByText('Sent to a person')).toBeVisible();
});

test('409: explains, reloads and keeps the typed note', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_030');
  await page.getByLabel('Note (optional)').fill('Checked the weld photos');
  // Freeze the live stream and reloads so the page holds the old version when we click.
  await page.route('**/v1/cases/c_030/events*', (r) => r.abort());
  await mock('drop-streams');
  await expect(page.getByText('reconnecting…')).toBeVisible();
  await mock('decide/c_030');
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('Someone else decided or changed this case first')).toBeVisible();
  await expect(page.getByText('Your note, not saved: “Checked the weld photos”')).toBeVisible();
  await expect(page.getByText('Approve: Replacement by sam')).toBeVisible();
});

test('expired token returns to sign-in and keeps the note', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_004');
  await page.getByLabel('Note (optional)').fill('half written');
  await mock('expire');
  await expect(page.getByText('Your session expired')).toBeVisible({ timeout: 10_000 });
  await page.waitForTimeout(1100); // tokens are stamped to the moment, so sign in after the cut-off
  await page.getByLabel('Your name').fill('dana');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByLabel('Note (optional)')).toHaveValue('half written');
});

test('viewer cannot decide or change settings, and the service refuses too', async ({ page }) => {
  await signIn(page, 'viewer', '/cases/c_004');
  await expect(page.getByText('You are signed in as a viewer')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);
  const token = await page.evaluate(() => sessionStorage.getItem('console.token'));
  const res = await fetch(`${API}/v1/cases/c_004/decision`, {
    method: 'POST', headers: { authorization: `Bearer ${token}` }, body: JSON.stringify({ action: 'approve', version: 3 }),
  });
  expect(res.status).toBe(403);
  await page.getByRole('link', { name: 'Settings' }).click();
  await expect(page.getByText('Read-only')).toBeVisible();
  await expect(page.getByRole('radio', { name: /Auto/ })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Turn kill switch on' })).toBeDisabled();
});

test('kill switch: confirmed by an admin, shown everywhere, no refund sent', async ({ page }) => {
  await signIn(page, 'admin', '/settings');
  await page.getByRole('button', { name: 'Turn kill switch on' }).click();
  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByText('Kill switch is on.')).toHaveCount(0);
  await page.getByRole('button', { name: 'Turn kill switch on' }).click();
  await page.getByRole('button', { name: 'Confirm' }).click();
  await expect(page.getByText('Kill switch is on.')).toBeVisible();
  await page.getByRole('link', { name: 'History' }).click();
  await expect(page.getByText('Kill switch is on.')).toBeVisible();
  await page.goto('/cases/c_004');
  await expect(page.getByText('Records a $42.50 refund. It is not sent while the kill switch is on.')).toBeVisible();
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('No refund has been sent.')).toBeVisible();
});

test('shadow level hides the suggestion until the person has decided', async ({ page }) => {
  await signIn(page, 'admin', '/settings');
  await page.getByRole('radio', { name: /Shadow/ }).click();
  await page.getByRole('button', { name: /Save level/ }).click();
  await expect(page.getByRole('button', { name: /Save level/ })).toHaveCount(0);
  await expect(page.getByRole('radio', { name: /Shadow/ })).toBeChecked();
  await page.goto('/cases/c_004');
  await expect(page.getByText('Hidden until you decide')).toBeVisible();
  await expect(page.getByText('The price rose past the limit')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);
  await page.getByLabel('Turn down').check();
  await page.getByLabel('Note (required)').fill('My own view');
  await page.getByRole('button', { name: 'Save decision' }).click();
  await expect(page.getByText('The price rose past the limit').first()).toBeVisible();
});

test('a failed case can be retried', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_024');
  await page.getByRole('button', { name: 'Retry' }).click();
  await expect(page.getByRole('heading', { level: 1 }).locator('..')).toContainText('Agents working');
});

test('broken record chain is called out', async ({ page }) => {
  await mock('config', { chainOk: false });
  await signIn(page, 'viewer', '/history');
  await expect(page.getByText('Record chain is broken')).toBeVisible();
});

test('API down and server errors show a message and recover', async ({ page }) => {
  await mock('config', { fail: 'down' });
  await page.goto('/');
  await page.getByLabel('Your name').fill('dana');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByText("Can't reach the service")).toBeVisible();
  await mock('config', { fail: null });
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(rows(page)).toHaveCount(6);
  await mock('config', { fail: 'down' });
  await page.getByRole('button', { name: 'Refresh' }).click();
  await expect(page.getByText("Can't reach the service")).toBeVisible();
  await mock('config', { fail: '500' });
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page.getByText('The service had a problem.')).toBeVisible();
  await mock('config', { fail: null });
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(rows(page)).toHaveCount(6);
});
