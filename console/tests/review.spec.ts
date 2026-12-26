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
/** Changes what the service returns for one case. */
const patchCase = (page: Page, id: string, patch: (body: any) => void) =>
  page.route(`**/v1/cases/${id}`, async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    patch(body);
    await route.fulfill({ response: res, json: body });
  });

test('shadow level: neither the policy name nor an unredacted step gives the suggestion away', async ({ page }) => {
  await signIn(page, 'admin', '/settings');
  await page.getByRole('radio', { name: /Shadow/ }).click();
  await page.getByRole('button', { name: /Save level/ }).click();
  await expect(page.getByRole('button', { name: /Save level/ })).toHaveCount(0);
  await expect(page.getByRole('radio', { name: /Shadow/ })).toBeChecked();
  await page.goto('/cases/c_004');
  await expect(page.getByText('Hidden until you decide')).toBeVisible();
  await expect(page.locator('main')).not.toContainText('refund the charge');
  // A running case has no suggestion yet; a service that forgets to redact must still not show it.
  await page.route('**/v1/cases/c_017/events*', (r) => r.fulfill({
    contentType: 'text/event-stream',
    body: `data: ${JSON.stringify({ seq: 9, at: '2026-12-26T09:00:00Z', type: 'step_finished', data: { step: 'resolution', output: { rationale: 'LEAKED RATIONALE' } } })}\n\n`,
  }));
  await page.goto('/cases/c_017');
  await expect(page.getByText('Drafted a suggestion')).toBeVisible();
  await expect(page.locator('main')).not.toContainText('LEAKED RATIONALE');
});

test('amounts: fractions of a cent are refused, a missing amount does not crash', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_004');
  await page.getByRole('button', { name: 'Edit' }).click();
  await page.getByLabel('Refund', { exact: true }).check();
  await page.getByLabel('Note (required)').fill('n');
  for (const bad of ['0', '-5', '', '42.51', '0.001', '6.485']) {
    await page.getByLabel('Refund amount (USD)').fill(bad);
    await expect(page.getByRole('button', { name: 'Save decision' }), bad).toBeDisabled();
  }
  await patchCase(page, 'c_008', (b) => { b.amount_usd = null; });
  await page.goto('/cases/c_008');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('amount unknown');
});

test('a suggested refund larger than the purchase cannot be approved', async ({ page }) => {
  await patchCase(page, 'c_004', (b) => { b.suggestion.amount_usd = 999; });
  await signIn(page, 'reviewer', '/cases/c_004');
  await expect(page.getByText('more than can still be refunded')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Approve' })).toBeDisabled();
  await expect(page.getByText('Sends a $999.00 refund.')).toHaveCount(0);
});

test('keyboard only: focus follows Edit, Cancel and the decision', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_004');
  await page.getByRole('button', { name: 'Edit' }).press('Enter');
  await expect(page.getByLabel('Refund', { exact: true })).toBeFocused();
  await page.getByRole('button', { name: 'Cancel' }).press('Enter');
  await expect(page.getByRole('button', { name: 'Edit' })).toBeFocused();
  await page.getByRole('button', { name: 'Approve' }).press('Enter');
  await expect(page.getByRole('heading', { name: 'Decision', exact: true })).toBeFocused();
});

test('kill switch dialog opens on Cancel; settings keep keyboard focus after a save', async ({ page }) => {
  await signIn(page, 'admin', '/settings');
  const toggle = page.getByRole('button', { name: 'Turn kill switch on' });
  await toggle.press('Enter');
  await expect(page.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(toggle).toBeFocused();
  await expect(page.getByText('Kill switch is on.')).toHaveCount(0);
  await toggle.press('Enter');
  await page.getByRole('button', { name: 'Confirm' }).press('Enter');
  await expect(page.getByText('Kill switch is on.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Turn kill switch off' })).toBeFocused();
  await page.getByRole('radio', { name: /Suggest/ }).press('ArrowDown');
  await expect(page.getByRole('radio', { name: /Assist/ })).toBeChecked();
  await expect(page.getByRole('radio', { name: /Assist/ })).toBeFocused();
  await page.reload();
  await expect(page.getByRole('radio', { name: /Suggest/ })).toBeChecked(); // moving through the levels saves nothing
});

test('a note is not lost from view when the live stream shows someone else decided', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_030');
  await page.getByLabel('Note (optional)').fill('Checked the weld photos');
  await mock('decide/c_030');
  await expect(page.getByText('Approve: Replacement by sam')).toBeVisible();
  await expect(page.getByText('Your note, not saved: “Checked the weld photos”')).toBeVisible();
});

test('a slow, older reload cannot bring back a decided case', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_004');
  await expect(page.getByText('● live')).toBeVisible();
  let release = () => {};
  let held = false;
  let released = false;
  await page.route('**/v1/cases/c_004', async (route) => {
    if (released) return route.abort(); // so nothing can repair the page afterwards
    const res = await route.fetch();
    if (!held) { held = true; await new Promise<void>((r) => { release = r; }); }
    await route.fulfill({ response: res });
  });
  await page.getByRole('link', { name: 'Queue' }).first().waitFor();
  await page.evaluate(() => window.dispatchEvent(new Event('noop')));
  // An admin changes the level, which starts a reload that will answer late.
  const token = await page.evaluate(() => sessionStorage.getItem('console.token'));
  const admin = await (await fetch(`${API}/auth/dev-login`, { method: 'POST', body: JSON.stringify({ name: 'a', role: 'admin' }) })).json();
  expect(token).toBeTruthy();
  await fetch(`${API}/v1/settings`, { method: 'PUT', headers: { authorization: `Bearer ${admin.token}` }, body: JSON.stringify({ automation_level: 'assist', kill_switch: false, version: 1 }) });
  await expect.poll(() => held, { timeout: 10_000 }).toBe(true);
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('Refund sent.', { exact: true })).toBeVisible();
  await page.waitForTimeout(800); // let the reloads that follow the decision finish
  released = true;
  release();
  await page.waitForTimeout(300);
  await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);
});

test('drafts do not pass to the next person, and the console cannot be framed', async ({ page }) => {
  await signIn(page, 'reviewer', '/cases/c_004');
  await page.getByLabel('Note (optional)').fill('dana private');
  await page.getByRole('button', { name: 'Sign out' }).click();
  await page.getByLabel('Your name').fill('lee');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByLabel('Note (optional)')).toHaveValue('');
  const res = await page.request.get('/');
  expect(res.headers()['content-security-policy']).toContain("frame-ancestors 'none'");
});

test('case text is shown as text, one double-click sends one decision, no token in URLs', async ({ page }) => {
  const urls: string[] = [];
  let decisions = 0;
  page.on('request', (r) => { urls.push(r.url()); if (r.url().endsWith('/decision') && r.method() === 'POST') decisions++; });
  await patchCase(page, 'c_004', (b) => {
    b.record.dispute_reason = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>';
    b.suggestion.rationale = '<b>bold</b>';
  });
  await signIn(page, 'reviewer', '/cases/c_004');
  await expect(page.getByText('<b>bold</b>')).toBeVisible();
  expect(await page.evaluate(() => (window as any).__xss)).toBeUndefined();
  await page.getByLabel('Note (optional)').press('j');
  await page.getByLabel('Note (optional)').press('u');
  await page.getByLabel('Note (optional)').press('?');
  await expect(page.getByLabel('Note (optional)')).toHaveValue('ju?');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.getByRole('button', { name: 'Approve' }).dblclick();
  await expect(page.getByText('Refund sent.', { exact: true })).toBeVisible();
  expect(decisions).toBe(1);
  expect(urls.filter((u) => /eyJ|token=/.test(u))).toEqual([]);
});

for (const scheme of ['light', 'dark'] as const) {
  test(`contrast and 390px layout, ${scheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width: 390, height: 800 });
    await signIn(page, 'admin', '/cases/c_004');
    await page.getByRole('button', { name: 'Edit' }).click();
    // Lowest contrast of any text on this page, and of the text-box border against what is behind it.
    const result = await page.evaluate(() => {
      const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!;
      const rgb = (c: string) => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = c; canvas.fillRect(0, 0, 1, 1); return [...canvas.getImageData(0, 0, 1, 1).data]; };
      const lum = (c: string) => rgb(c).slice(0, 3).map((v) => { const s = v / 255; return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; })
        .reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i], 0);
      const ratio = (a: string, b: string) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
      const behind = (el: Element | null): string => !el ? getComputedStyle(document.body).backgroundColor
        : rgb(getComputedStyle(el).backgroundColor)[3] > 200 ? getComputedStyle(el).backgroundColor : behind(el.parentElement);
      let text = 21;
      for (const el of document.querySelectorAll('body *')) {
        if (el.closest(':disabled, dialog, script') || ![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent!.trim())) continue;
        text = Math.min(text, ratio(getComputedStyle(el).color, behind(el)));
      }
      const box = document.querySelector('textarea')!;
      return { text, border: ratio(getComputedStyle(box).borderTopColor, behind(box.parentElement)), overflow: document.documentElement.scrollWidth - window.innerWidth };
    });
    expect(result.text).toBeGreaterThanOrEqual(4.5);
    expect(result.border).toBeGreaterThanOrEqual(3);
    expect(result.overflow).toBeLessThanOrEqual(0);
  });
}
