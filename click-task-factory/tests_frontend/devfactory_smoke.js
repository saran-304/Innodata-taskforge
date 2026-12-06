// Browser test for the DEVFACTORY application (/ and /app) against a running development server.
// Usage: node tests_frontend/devfactory_smoke.js [baseURL] [screenshotDir] [file://repo-url]
// The server must allow sign-up. A file:// repository needs TASKFORGE_ALLOW_LOCAL_REPOS=1 (development only);
// without one the repository flow is skipped and reported as skipped.
// Fails on: console errors (including CSP violations), uncaught errors, HTTP 5xx, a page that could not
// load, a missing heading, or horizontal overflow.
const { chromium, devices } = require('playwright');
const fs = require('fs');

const base = process.argv[2] || 'http://127.0.0.1:8000';
const shots = process.argv[3] || '';
const repoUrl = process.argv[4] || '';
const ROUTES = ['dashboard', 'repos', 'tasks', 'ai', 'agents', 'coding', 'pulls', 'factory', 'taskproof', 'validation',
  'benchmarks', 'reports/jobs', 'reports/audit', 'reports/usage', 'reports/exports', 'settings/profile', 'settings/security',
  'settings/github', 'settings/ai', 'settings/workspace', 'settings/plan'];
const VIEWPORTS = {
  desktop: { viewport: { width: 1440, height: 900 }, deviceScaleFactor: Number(process.env.SHOT_SCALE || 1) },
  tablet: { ...devices['iPad (gen 7)'] },
  phone: { ...devices['iPhone 13'] },
};

const failures = [];
let checks = 0;
const fail = (m) => failures.push(m);

function watch(page) {
  const errs = [];
  page.on('pageerror', (e) => errs.push('pageerror: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error') errs.push('console: ' + m.text()); });
  page.on('response', (r) => { if (r.status() >= 500) errs.push(`HTTP ${r.status()} ${r.url()}`); });
  return errs;
}

async function settle(page) {
  await page.waitForFunction(() => !document.querySelector('#main .loading') && document.querySelector('#main h1, .auth h1'), null, { timeout: 30000 });
  await page.waitForTimeout(300);
}

async function inspect(page, label, errs, shot) {
  const info = await page.evaluate(() => ({
    h1: document.querySelector('#main h1, .auth h1')?.textContent || '',
    broken: document.querySelector('#main .notice.bad b')?.textContent || '',
    overflow: document.documentElement.scrollWidth - window.innerWidth,
  }));
  checks++;
  const problems = [...errs];
  if (!info.h1) problems.push('no heading');
  if (/could not be loaded/.test(info.broken)) problems.push('page failed to load');
  if (info.overflow > 1) problems.push(`horizontal overflow ${info.overflow}px`);
  if (problems.length) fail(`${label}: ${problems.join('; ')}`);
  if (shot && shots) await page.screenshot({ path: `${shots}/${shot}.png`, fullPage: false });
  errs.length = 0;
}

(async () => {
  if (shots) fs.mkdirSync(shots, { recursive: true });
  const browser = await chromium.launch();
  const email = `smoke-${Date.now()}@example.test`;
  const password = 'Smoke-test-password-1';

  // ---- landing + sign-up (desktop)
  const ctx = await browser.newContext(VIEWPORTS.desktop);
  const page = await ctx.newPage();
  const errs = watch(page);
  await page.goto(`${base}/`);
  await page.waitForTimeout(500);
  const landing = await page.evaluate(() => ({ h1: document.querySelector('h1')?.textContent || '', overflow: document.documentElement.scrollWidth - window.innerWidth }));
  checks++;
  if (!/validated coding tasks/.test(landing.h1) || landing.overflow > 1 || errs.length) fail(`landing: ${JSON.stringify(landing)} ${errs.join('; ')}`);
  if (shots) await page.screenshot({ path: `${shots}/landing.png`, fullPage: true });
  errs.length = 0;

  await page.goto(`${base}/app#/signup`);
  await settle(page);
  await page.fill('input[name=display_name]', 'Smoke Tester');
  await page.fill('input[name=email]', email);
  await page.fill('input[name=password]', password);
  await page.fill('input[name=workspace_name]', 'Smoke workspace');
  await page.click('form button[type=submit]');
  await page.waitForFunction(() => location.hash === '#/dashboard' && document.querySelector('#main h1')?.textContent === 'Dashboard', null, { timeout: 20000 });
  await settle(page);
  await inspect(page, 'desktop dashboard (after sign-up)', errs, 'desktop-dashboard');

  // ---- register the built-in factory (owner)
  await page.goto(`${base}/app#/factory`);
  await settle(page);
  const reg = page.locator('button', { hasText: /Register the built-in Click factory|Refresh from factory/ });
  await reg.click();
  await page.waitForFunction(() => document.querySelector('.toast'), null, { timeout: 30000 });
  const toastText = await page.locator('.toast').first().textContent();
  checks++;
  if (!/Registered \d+ tasks/.test(toastText)) fail(`factory registration: ${toastText}`);
  await settle(page);
  await inspect(page, 'factory after registration', errs, 'desktop-factory');

  // ---- repository import + development task
  if (repoUrl) {
    await page.goto(`${base}/app#/repos`);
    await settle(page);
    await page.fill('input[name=url]', repoUrl);
    await page.click('form.row button[type=submit]');
    await page.waitForFunction(() => /^#\/repo\/\d+/.test(location.hash), null, { timeout: 120000 });
    await settle(page);
    const repoPath = await page.evaluate(() => location.hash.split('?')[0]);
    for (const tab of ['overview', 'files', 'symbols', 'dependencies', 'tests', 'risks', 'history', 'tasks', 'jobs', 'manage']) {
      await page.goto(`${base}/app${repoPath.replace(/\/[a-z]+$/, '')}/${tab}`);
      await settle(page);
      await inspect(page, `repo tab ${tab}`, errs, `desktop-repo-${tab}`);
    }
    await page.goto(`${base}/app${repoPath.replace(/\/[a-z]+$/, '')}/search?q=def`);
    await settle(page);
    await inspect(page, 'repo search', errs, 'desktop-repo-search');

    await page.goto(`${base}/app#/tasks?new=1`);
    await settle(page);
    await page.fill('input[name=title]', 'Add a --verbose flag');
    await page.fill('textarea[name=acceptance_criteria]', 'The flag is accepted\nOutput includes debug lines');
    await page.click('form button[type=submit]');
    await page.waitForFunction(() => /^#\/task\/\d+/.test(location.hash), null, { timeout: 20000 });
    await settle(page);
    const crit = await page.evaluate(() => document.body.textContent.includes('AC-2'));
    checks++;
    if (!crit) fail('dev task: AC-2 not shown after creation');
    await inspect(page, 'dev task detail', errs, 'desktop-task');
  } else {
    console.log('SKIPPED repository import flow (no file:// repository URL given)');
  }

  // ---- every route at desktop, then tablet and phone with the same session cookie
  const state = await ctx.storageState();
  await ctx.close();
  for (const [name, opts] of Object.entries(VIEWPORTS)) {
    const c = await browser.newContext({ ...opts, storageState: state });
    const p = await c.newPage();
    const e = watch(p);
    for (const r of ROUTES) {
      await p.goto(`${base}/app#/${r}`);
      await settle(p);
      await inspect(p, `${name} ${r}`, e, name === 'desktop' || ['dashboard', 'tasks', 'settings/github'].includes(r) ? `${name}-${r.replace('/', '-')}` : null);
    }
    if (name === 'phone') {
      await p.goto(`${base}/app#/dashboard`);
      await settle(p);
      await p.click('.topbar button');
      const open = await p.evaluate(() => document.querySelector('#side').classList.contains('open'));
      checks++;
      if (!open) fail('phone: navigation drawer did not open');
    }
    await c.close();
  }

  // ---- sign out returns to the sign-in page
  const c2 = await browser.newContext({ ...VIEWPORTS.desktop, storageState: state });
  const p2 = await c2.newPage();
  await p2.goto(`${base}/app#/dashboard`);
  await settle(p2);
  await p2.click('button:has-text("Sign out")');
  await p2.waitForFunction(() => location.hash === '#/login', null, { timeout: 10000 });
  checks++;
  await c2.close();

  await browser.close();
  console.log(`${checks} checks, ${failures.length} failures`);
  failures.forEach((f) => console.log('FAIL ' + f));
  process.exit(failures.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
