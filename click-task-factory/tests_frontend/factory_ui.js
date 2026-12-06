// Browser test for the judge path: landing page → Open Workspace (local demo mode) → import a repository →
// Generate Tasks (all 11 steps) → Task Library → task detail → Validation → Evidence & Exports → Overview.
// Run it against tests_frontend/ai_engineer_server.py started with DEVFACTORY_DEMO_MODE=1 (Gemini simulated,
// everything else real, including the Docker sandbox runs behind every validation verdict).
// Usage: node tests_frontend/factory_ui.js [baseURL] [screenshotDir] [landingImage]
const { chromium } = require('playwright');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');

const base = process.argv[2] || 'http://127.0.0.1:8765';
const shots = process.argv[3] || '';
const landingImage = process.argv[4] || '';
const failures = [];
let checks = 0;
const check = (ok, msg) => { checks++; if (!ok) failures.push(msg); };

function makeRepo() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'df-factory-repo-'));
  fs.mkdirSync(path.join(root, 'tests'));
  fs.writeFileSync(path.join(root, 'calc.py'), '"""Tiny calculator."""\n\n\ndef add(a, b):\n    return a + b\n');
  fs.writeFileSync(path.join(root, 'tests', 'test_calc.py'), 'from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\ndef test_add_negative():\n    assert add(-2, 3) == 1\n');
  fs.writeFileSync(path.join(root, 'README.md'), '# calc\nA tiny calculator used by the DEVFACTORY browser test.\n');
  const env = { ...process.env, GIT_AUTHOR_NAME: 'T', GIT_AUTHOR_EMAIL: 't@example.test', GIT_COMMITTER_NAME: 'T', GIT_COMMITTER_EMAIL: 't@example.test' };
  for (const args of [['init', '-q', '-b', 'main'], ['add', '-A'], ['commit', '-qm', 'initial']]) execFileSync('git', args, { cwd: root, env });
  return root;
}

(async () => {
  if (shots) fs.mkdirSync(shots, { recursive: true });
  const repo = makeRepo();
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  const page = await ctx.newPage();
  const errs = [];
  page.on('pageerror', (e) => errs.push('pageerror: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error' && !/status of 40[349]/.test(m.text())) errs.push('console: ' + m.text()); });
  page.on('response', (r) => { if (r.status() >= 500) errs.push(`HTTP ${r.status()} ${r.url()}`); });
  const settle = async () => {
    await page.waitForFunction(() => !document.querySelector('#main .loading') && document.querySelector('#main h1, .auth h1'), null, { timeout: 30000 });
    await page.waitForTimeout(250);
  };
  const shot = async (name, full = true) => { if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: full }); };
  const overflow = async (label) => {
    const o = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    check(o <= 1, `${label}: horizontal overflow ${o}px`);
  };
  const idle = async (timeout = 600000) => {
    await page.waitForFunction(() => /Running: (factory|agent)\./.test(document.querySelector('#main')?.textContent || ''), null, { timeout: 5000 }).catch(() => {});
    await page.waitForFunction(() => !/Running: (factory|agent)\./.test(document.querySelector('#main')?.textContent || '') && !document.querySelector('#main .loading'), null, { timeout });
    await page.waitForTimeout(400);
  };
  const click = async (text) => { await page.locator('#main button', { hasText: text }).first().click(); };
  const text = async () => (await page.textContent('#main')) || '';

  try {
    // landing page: product page without SaaS elements
    await page.goto(`${base}/`);
    const landing = await page.textContent('body');
    check(/DEVFACTORY — AI-Powered Coding Task Factory/.test(landing), 'landing title');
    check(/Turn real software repositories into validated coding challenges for evaluating AI coding systems\./.test(landing), 'landing subtitle');
    for (const bad of ['Pricing', 'Sign in', 'Create account', 'testimonial', '$']) check(!landing.includes(bad), `landing must not contain "${bad}"`);
    check(await page.locator('a', { hasText: 'Open Workspace' }).count() >= 1, 'Open Workspace button');
    check(await page.locator('a', { hasText: 'Try Sample Repository' }).count() === 1, 'Try Sample Repository button');
    const img = await page.locator('.lp-shot img').evaluate((i) => i.complete && i.naturalWidth > 0).catch(() => false);
    if (!landingImage) check(img, 'landing screenshot image loads');
    await overflow('landing');
    await shot('landing', false);

    // Open Workspace: the local demo mode signs in without registration
    await page.locator('a', { hasText: 'Open Workspace' }).first().click();
    await page.waitForURL(/\/app#\/overview/);
    await settle();
    check(/Overview/.test(await text()), 'overview opens without sign-up');
    check(/local demo mode/.test(await page.textContent('.side')), 'sidebar says local demo mode');
    const nav = await page.locator('.side nav a').allTextContents();
    check(JSON.stringify(nav) === JSON.stringify(['Overview', 'Repositories', 'Generate Tasks', 'Task Library', 'Validation', 'Evidence & Exports', 'AI Engineer', 'Settings']), `navigation: ${nav.join(' | ')}`);
    check((await page.textContent('body')).indexOf('Pricing') === -1, 'no pricing in the app');

    // Try Sample Repository leads to the sample card (network import itself is not exercised here)
    await page.goto(`${base}/app#/repos?sample=1`);
    await settle();
    check(/pallets\/click/.test(await text()) && /cf19179e8e2f/.test(await text()), 'sample repository card with pinned commit');

    // import a local repository (file:// is allowed only on this test server)
    await page.fill('input[name=url]', `file://${repo}`);
    await page.click('form.row button[type=submit]');
    await page.waitForFunction(() => /^#\/repo\/\d+/.test(location.hash), null, { timeout: 120000 });

    // Gemini (simulated endpoint) connected in Settings → AI; the key never reaches the page
    await page.goto(`${base}/app#/settings/ai`);
    await settle();
    const gem = page.locator('#main .card', { has: page.locator('b', { hasText: /^gemini$/ }) });
    await gem.locator('input[type=password]').fill('AIzaSyUI-TEST-not-a-real-key-0123456789');
    await gem.locator('select[name=model]').selectOption('gemini-2.5-flash-lite');
    await gem.locator('button[type=submit]').click();
    await page.waitForTimeout(800);
    await settle();
    await gem.locator('button', { hasText: 'Run connection test' }).click();
    await page.waitForFunction(() => /connection test passed/.test(document.querySelector('.toasts')?.textContent || ''), null, { timeout: 30000 });
    check((await page.content()).indexOf('AIzaSyUI-TEST') === -1, 'the API key must never appear in the page');

    // Generate Tasks: step 1
    await page.goto(`${base}/app#/generate`);
    await settle();
    await overflow('generate list');
    await page.locator('#main form button[type=submit]', { hasText: 'Start' }).click();
    await page.waitForFunction(() => /^#\/generate\/\d+/.test(location.hash), null, { timeout: 20000 });
    await settle();
    check(await page.locator('.stepper li').count() === 11, 'stepper shows 11 steps');

    // step 2: existing suite in the sandbox
    await click('Run the existing test suite');
    await idle();
    check(/Existing suite: passed · 2 passed/.test(await text()), `environment result shown: ${(await text()).match(/Existing suite:[^·]*·[^·]*/)}`);
    // step 3 + 4
    await click('Analyse repository');
    await idle();
    check(/3\. Repository analysis/.test(await text()), 'analysis shown');
    await click('Discover task candidates');
    await idle();
    const cands = page.locator('label.cand');
    check(await cands.count() === 3, `three candidates (${await cands.count()})`);
    // step 5: select all, step 6-11: generate and validate
    for (let i = 0; i < 3; i++) await cands.nth(i).locator('input').check();
    await shot('generate-candidates');
    await click('Generate selected');
    await idle(900000);
    const body = await text();
    check(/6–11\. Generated tasks and server validation/.test(body), 'generated tasks card');
    const rows = page.locator('#main .card', { hasText: '6–11. Generated tasks' }).locator('tbody tr');
    check(await rows.count() === 3, `three generated tasks (${await rows.count()})`);
    const statuses = await rows.locator('td:nth-child(2)').allTextContents();
    check(statuses.every((s) => s.trim() === 'valid'), `all generated tasks valid: ${statuses.join(', ')}`);
    check(/mean\(\)/.test(body) && /\b2\b/.test(await rows.filter({ hasText: 'mean()' }).locator('td:nth-child(4)').textContent()), 'mean() task needed a repair round (2 attempts)');
    await overflow('generate session');
    await shot('generate-session');

    // task detail
    await rows.filter({ hasText: 'clamp()' }).click();
    await settle();
    const detail = await text();
    for (const k of ['Acceptance criteria → feature tests', 'Validation (server sandbox)', 'NOP: feature tests fail on the starting commit',
      'Oracle: feature tests pass with the reference', 'Wrong / partial solutions rejected', 'Feature tests', 'Reference implementation (patch)',
      'Instruction given to the solver']) check(detail.includes(k), `task detail shows "${k}"`);
    check((await page.locator('#main table').nth(1).locator('.pill.good').count()) === 7, 'all 7 checks passed on the clamp task');
    check(/test_inside_range/.test(detail) && /\+def clamp\(value, low, high\):/.test(detail), 'tests and patch shown');
    if (landingImage) await page.screenshot({ path: landingImage, fullPage: false });
    await shot('task-detail');
    const zip = await page.request.get(await page.locator('a', { hasText: 'Package (.zip)' }).getAttribute('href').then((h) => new URL(h, base).href));
    check(zip.status() === 200 && (zip.headers()['content-type'] || '').includes('zip'), 'package download');
    const md = await page.request.get(new URL(await page.locator('a', { hasText: 'Markdown' }).first().getAttribute('href'), base).href);
    check(md.status() === 200 && /Validation evidence/.test(await md.text()), 'markdown evidence download');

    // re-run validation from the UI
    const histRows = () => page.locator('#main .card', { hasText: 'Validation history' }).locator('tbody tr').count();
    const before = await histRows();
    await click('Re-run validation');
    await page.waitForFunction((n) => {
      const c = [...document.querySelectorAll('#main .card')].find((e) => /Validation history/.test(e.textContent));
      return c && c.querySelectorAll('tbody tr').length > n && !/Re-validation/.test(document.querySelector('#main').textContent);
    }, before, { timeout: 300000 });
    await settle();
    check((await histRows()) === before + 1, `second validation recorded (${before} -> ${await histRows()})`);

    // Task Library search and filters
    await page.goto(`${base}/app#/library`);
    await settle();
    await page.fill('#main input[type=search]', 'zero');
    await page.waitForTimeout(200);
    check(await page.locator('#main tbody tr').count() === 1 && /divide\(\)/.test(await page.textContent('#main tbody')), 'library search finds the divide task');
    await page.fill('#main input[type=search]', '');
    await overflow('library');
    await shot('library');

    // Validation, exports, overview
    await page.goto(`${base}/app#/validation`);
    await settle();
    check(await page.locator('#main .card', { hasText: 'sandbox validation runs' }).locator('tbody tr').count() === 5, 'validation runs listed (4 generation attempts incl. the rejected one + 1 re-validation)');
    await shot('validation');
    await page.goto(`${base}/app#/exports`);
    await settle();
    const all = await page.request.get(`${base}/api/v1/workspaces/${await page.evaluate(() => localStorage.getItem('df-ws') || '')}/exports/tasks.json`).catch(() => null);
    check(/All packages \(\.zip, 3\)/.test(await text()), 'three packages exportable');
    await shot('exports');
    await page.goto(`${base}/app#/overview`);
    await settle();
    const ov = await text();
    check(/Valid tasks\s*3/.test(ov), `overview counts 3 valid tasks`);
    await shot('overview');

    // dark theme and phone layout
    await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'));
    await shot('overview-dark');
    await page.setViewportSize({ width: 390, height: 844 });
    for (const r of ['overview', 'library', 'validation']) {
      await page.goto(`${base}/app#/${r}`);
      await settle();
      await overflow(`${r} on a phone`);
    }
    await page.goto(`${base}/`);
    await overflow('landing on a phone');
    void all;
  } catch (e) {
    failures.push(`aborted: ${e.message.split('\n')[0]}`);
    await shot('factory-failure');
  }
  check(errs.length === 0, `browser errors: ${errs.join(' | ')}`);
  await browser.close();
  fs.rmSync(repo, { recursive: true, force: true });
  console.log(`${checks} checks, ${failures.length} failures`);
  failures.forEach((f) => console.log(`FAIL ${f}`));
  process.exit(failures.length ? 1 : 0);
})();
