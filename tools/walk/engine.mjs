/**
 * The walkthrough engine (product-independent). tools/walk/walk.mjs holds Voz's personas,
 * workflows and security checks and uses only what is exported here.
 *
 * What it records, for every page a persona opens (crawled by links or opened by a workflow):
 *   final address, load time, console and page errors, failed requests, the api calls the page made
 *   (an app page with none is running on browser-side fixtures), axe WCAG 2.2 AA, horizontal
 *   overflow, and "markers": text a real account must never see (sample data).
 * For every workflow: each step's outcome, toast, errors and a screenshot.
 * For the api: findings from security checks, and endpoint coverage (which endpoints the browser
 *   exercised, per module), which is how a module that has not been assessed shows up.
 *
 * Outputs (outDir): walk.json (everything), coverage.json, notes.md (a draft of the audit notes:
 * every problem, grouped), shots/*.png. updateLedger() keeps the product's assessment ledger.
 *
 * Requires playwright-core (and a Chromium it can launch) and, for axe, axe-core in the product.
 */
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { createRequire } from 'node:module';

export const ENGINE_VERSION = 4;

/**
 * The platform's own confirm dialog (ask(): `[data-confirm-dialog]`): recorded and accepted, as the
 * browser's confirm() box was. A step that checks the dialog itself sets `window.__holdConfirm = true`.
 */
export const ACCEPT_BRANDED_DIALOGS = () => {
  const seen = new WeakSet();
  new MutationObserver(() => {
    for (const d of document.querySelectorAll('[data-confirm-dialog]')) {
      if (seen.has(d)) continue;
      seen.add(d);
      window.__walkConfirm?.(d.dataset.confirmMessage ?? '');
      if (window.__holdConfirm) continue;
      setTimeout(() => d.querySelector('[data-confirm-ok]')?.click(), 0);
    }
  }).observe(document, { childList: true, subtree: true });
};

/** The local calendar date (YYYY-MM-DD) of a moment: records are named by local date, so their contents must agree. */
export function localDate(d = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** Start an assessment. `markers`: regexes of text real accounts must never see. */
export function createAssessment({ outDir, product = 'product', markers = [], toastSelector = null, appPrefix = '/app', ignoreCalls = [], apiPrefix = '/api/', notFound = /page not found|couldn.t find that page|this page does not exist/i }) {
  rmSync(outDir, { recursive: true, force: true });
  mkdirSync(join(outDir, 'shots'), { recursive: true });
  let AXE = null;
  try {
    AXE = readFileSync(createRequire(join(process.cwd(), 'package.json')).resolve('axe-core/axe.min.js'), 'utf8');
  } catch {
    console.warn('axe-core not found: accessibility is not checked');
  }
  const report = { product, engine: ENGINE_VERSION, when: new Date().toISOString(), pages: [], workflows: [], security: [], calls: [] };
  const save = () => writeFileSync(join(outDir, 'walk.json'), JSON.stringify(report, null, 1));
  const callSet = new Set();

  const text = (page, sel) => page.evaluate((s) => (document.querySelector(s) ?? document.body).innerText.replace(/\s+/g, ' ').trim(), sel);

  /** A browser context and page for one persona; `setup(page, ctx)` adds cookies, wallets, storage. */
  async function tab(browser, { persona, base, viewport = { width: 1280, height: 860 }, setup = null }) {
    const ctx = await browser.newContext({ viewport });
    const page = await ctx.newPage();
    if (setup) await setup(page, ctx);
    const rec = { console: [], errors: [], api: [], failed: [] };
    page.on('console', (m) => m.type() === 'error' && rec.console.push(m.text().slice(0, 300)));
    page.on('pageerror', (e) => rec.errors.push(e.message.slice(0, 300)));
    page.on('response', (r) => {
      let u;
      try {
        u = new URL(r.url());
      } catch {
        return;
      }
      if (u.origin !== new URL(base).origin) return;
      const call = `${r.request().method()} ${u.pathname} ${r.status()}`;
      if (u.pathname.startsWith(apiPrefix)) {
        rec.api.push(call);
        callSet.add(`${r.request().method()} ${u.pathname}`);
        if (r.status() >= 400) rec.failed.push(call);
      } else if (r.status() >= 400) rec.failed.push(call);
    });
    page.on('requestfailed', (r) => rec.failed.push(`${r.method()} ${r.url().slice(0, 120)} ${r.failure()?.errorText}`));
    page.on('dialog', (d) => d.accept());
    await page.addInitScript(ACCEPT_BRANDED_DIALOGS);
    const reset = () => {
      for (const k of Object.keys(rec)) rec[k] = [];
    };
    return { ctx, page, rec, reset, persona, base, go: (path) => page.goto(base + path, { waitUntil: 'networkidle' }) };
  }

  async function axe(page) {
    if (!AXE) return [];
    await page.evaluate(AXE);
    const run = () =>
      page.evaluate(async () => {
        const res = await window.axe.run(document, { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] } });
        return res.violations.map((v) => `${v.id} (${v.nodes.length})`);
      });
    let found = await run();
    // Text fading or sliding in is measured partway (a pale foreground on the background): contrast is
    // measured again once the page's animations have finished, and only what is still there counts.
    if (found.some((v) => v.startsWith('color-contrast'))) {
      await page
        .waitForFunction(() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect?.getTiming().iterations === Infinity), null, { timeout: 4000 })
        .catch(() => {});
      await page.waitForTimeout(1500);
      found = await run();
    }
    return found;
  }

  /** Open one page as the tab's persona and record it. */
  async function visit(t, path, { runAxe = true } = {}) {
    const { page, rec, reset } = t;
    reset();
    const t0 = Date.now();
    let status = null;
    try {
      status = (await page.goto(t.base + path, { waitUntil: 'networkidle', timeout: 20_000 }))?.status() ?? null;
    } catch (e) {
      rec.errors.push(`navigation: ${e.message.slice(0, 200)}`);
    }
    await page.waitForTimeout(250);
    const ms = Date.now() - t0;
    const info = await page.evaluate(([ms_, nf]) => {
      const body = document.body.innerText;
      return {
        final: location.pathname + location.search,
        title: document.title,
        h1: document.querySelector('h1')?.innerText.trim() ?? null,
        notFound: new RegExp(nf[0], nf[1]).test(body),
        overflow: document.documentElement.scrollWidth > window.innerWidth + 1,
        markers: ms_.map(([s, f]) => new RegExp(s, f)).filter((re) => re.test(body)).map(String),
        links: [...document.querySelectorAll('a[href]')].map((a) => a.getAttribute('href')),
      };
    }, [markers.map((r) => [r.source, r.flags]), [notFound.source, notFound.flags]]);
    const violations = runAxe ? await axe(page).catch((e) => [`axe failed: ${e.message.slice(0, 80)}`]) : [];
    const dataCalls = rec.api.filter((c) => !ignoreCalls.some((re) => re.test(c)));
    const row = {
      persona: t.persona,
      path,
      final: info.final,
      status,
      ms,
      title: info.title,
      h1: info.h1,
      notFound: info.notFound,
      overflow: info.overflow,
      console: [...rec.console],
      errors: [...rec.errors],
      failed: [...rec.failed],
      dataCalls,
      // Only a page that stayed in the app area counts (a sign-in redirect is not a fixture page).
      fixtureOnly: !!appPrefix && info.final.startsWith(appPrefix) && path.startsWith(appPrefix) && dataCalls.length === 0,
      markers: info.markers,
      axe: violations,
    };
    report.pages.push(row);
    return { row, links: info.links };
  }

  /** Breadth-first over same-origin links from `starts`, staying under `prefix`. */
  async function crawl(t, starts, { prefix = '/', max = 300, skip = [] } = {}) {
    const seen = new Set();
    const queue = [...starts];
    let n = 0;
    while (queue.length && n < max) {
      const path = queue.shift();
      if (seen.has(path)) continue;
      seen.add(path);
      n++;
      const { row, links } = await visit(t, path);
      const bad = row.notFound || row.errors.length || row.console.length || row.failed.length || row.axe.length || row.overflow || row.markers.length;
      process.stdout.write(bad ? '!' : '.');
      for (const href of links) {
        if (!href || !href.startsWith('/') || href.startsWith('//') || href.startsWith(apiPrefix)) continue;
        const clean = href.split('#')[0];
        if (!clean || seen.has(clean) || queue.includes(clean) || !clean.startsWith(prefix) || skip.some((s) => clean.startsWith(s))) continue;
        queue.push(clean);
      }
    }
    console.log(` ${t.persona}: ${n} pages`);
    save();
    return n;
  }

  /**
   * A workflow: named steps [label, async (page) => string | false | void], each recorded with its
   * outcome, toast, errors and a screenshot. `modules`: what it exercises (for the ledger).
   */
  async function workflow(t, name, steps, { modules = [] } = {}) {
    const { page, rec, reset } = t;
    const wf = { persona: t.persona, name, modules, steps: [], ok: true };
    report.workflows.push(wf);
    let i = 0;
    for (const [label, fn] of steps) {
      reset();
      i++;
      const t0 = Date.now();
      let outcome = 'ok';
      let detail = '';
      try {
        const r = await fn(page);
        if (typeof r === 'string') detail = r;
        if (r === false) outcome = 'failed';
      } catch (e) {
        outcome = 'error';
        detail = e.message.split('\n')[0].slice(0, 240);
      }
      await page.waitForTimeout(400);
      const toast = toastSelector ? await page.evaluate((s) => document.querySelector(s)?.innerText?.trim() ?? '', toastSelector).catch(() => '') : '';
      const shot = `${t.persona}-${name.replace(/[^a-z0-9]+/gi, '-').toLowerCase().slice(0, 60)}-${i}.png`;
      await page.screenshot({ path: join(outDir, 'shots', shot) }).catch(() => {});
      wf.steps.push({ label, outcome, detail, toast, ms: Date.now() - t0, url: new URL(page.url()).pathname, console: [...rec.console], errors: [...rec.errors], failed: [...rec.failed], shot });
      if (outcome !== 'ok' || rec.errors.length) wf.ok = false;
      console.log(`  ${outcome === 'ok' ? '✓' : '✗'} [${t.persona}] ${name} › ${label}${detail ? ` — ${detail}` : ''}${toast ? ` (toast: ${toast})` : ''}`);
    }
    save();
    return wf;
  }

  /** A security (or any api) finding. */
  function finding(area, check, ok, detail = '') {
    report.security.push({ area, check, ok, detail });
    console.log(`  ${ok ? '✓' : '✗'} [security] ${area}: ${check}${detail ? ` — ${detail}` : ''}`);
  }

  /**
   * The baseline api checks every product gets: security headers on `paths`; every non-public
   * endpoint refuses a visitor (401); every endpoint whose permission matches `staff` refuses an
   * ordinary signed-in account (401/403), even with an empty body. `endpoints`: [{id, module,
   * method, url, auth, permission}] (url with :params); `fill` turns :params into values.
   * `memberSteppedUp`: the ordinary account has a fresh step-up, so only 403 (the permission) counts
   * as a refusal; a 401 would mean the step-up failed and the rule was never reached.
   */
  async function securityBaseline({ base, paths = ['/'], endpoints, anon, member, staff = /admin|moderate|review|manage|super|operate|decide/, fill = (u) => u.replace(/:[a-z]+/gi, 'x'), memberSteppedUp = false }) {
    for (const path of paths) {
      const r = await fetch(base + path);
      const h = Object.fromEntries(r.headers);
      finding('headers', `${path}: content-security-policy`, !!h['content-security-policy']);
      finding('headers', `${path}: frame protection`, /frame-ancestors/.test(h['content-security-policy'] ?? '') || !!h['x-frame-options'], h['x-frame-options'] ?? '');
      finding('headers', `${path}: nosniff`, h['x-content-type-options'] === 'nosniff');
      finding('headers', `${path}: referrer-policy`, !!h['referrer-policy'], h['referrer-policy'] ?? '');
      finding('headers', `${path}: no x-powered-by`, !h['x-powered-by'], h['x-powered-by'] ?? '');
    }
    const open = [];
    const leaky = [];
    for (const ep of endpoints) {
      const url = fill(ep.url);
      const body = ep.method === 'GET' || ep.method === 'DELETE' ? undefined : {};
      if (ep.auth !== 'public') {
        const a = await anon.req(ep.method, url, { body });
        if (a.status !== 401) open.push(`${ep.id}=${a.status}`);
      }
      if (staff.test(ep.permission ?? '')) {
        const m = await member.req(ep.method, url, { body });
        if (!(memberSteppedUp ? [403] : [401, 403]).includes(m.status)) leaky.push(`${ep.id}=${m.status}`);
      }
    }
    finding('access', `every signed-in endpoint refuses a visitor (${endpoints.filter((e) => e.auth !== 'public').length})`, !open.length, open.join(', '));
    finding('access', `every staff endpoint refuses an ordinary account${memberSteppedUp ? ' (stepped up: 403)' : ''}, even with an empty body (${endpoints.filter((e) => staff.test(e.permission ?? '')).length})`, !leaky.length, leaky.join(', '));
    save();
  }

  /** Which endpoints the browser exercised, per module. */
  function coverage(endpoints) {
    const toRe = (url) => new RegExp(`^${url.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/:[A-Za-z]+/g, '[^/]+')}$`);
    const calls = [...callSet].map((c) => c.split(' '));
    const byModule = {};
    for (const ep of endpoints) {
      const re = toRe(ep.url);
      const hit = calls.some(([m, p]) => m === ep.method && re.test(p));
      const mod = (byModule[ep.module] ??= { total: 0, hit: 0, missing: [] });
      mod.total++;
      if (hit) mod.hit++;
      else mod.missing.push(`${ep.method} ${ep.url}`);
    }
    report.calls = [...callSet].sort();
    writeFileSync(join(outDir, 'coverage.json'), JSON.stringify(byModule, null, 1));
    return byModule;
  }

  /** Print the summary and write notes.md: a draft of the audit notes (every problem, grouped). */
  function finish({ coverage: cov = null } = {}) {
    save();
    const by = (f) => report.pages.filter(f);
    const groups = [
      ['Not found', by((r) => r.notFound)],
      ['Page errors', by((r) => r.errors.length)],
      ['Console errors', by((r) => r.console.length)],
      ['Failed requests', by((r) => r.failed.length)],
      ['Accessibility (axe)', by((r) => r.axe.length)],
      ['Horizontal overflow', by((r) => r.overflow)],
      ['App pages with no api data (fixtures)', by((r) => r.fixtureOnly)],
      ['Text real accounts must not see', by((r) => r.markers.length)],
      ['Slow (over 2 s)', by((r) => r.ms > 2000)],
    ];
    const wfBad = report.workflows.filter((w) => !w.ok);
    const secBad = report.security.filter((s) => !s.ok);
    const lines = [`# Walkthrough notes (draft): ${product}, ${localDate(new Date(report.when))}`, '', `Pages: ${report.pages.length} · workflows: ${report.workflows.length} (${wfBad.length} with a failed step) · security checks: ${report.security.length} (${secBad.length} not passing)`, ''];
    console.log('\n==== assessment summary ====');
    console.log(`pages: ${report.pages.length}`);
    for (const [label, rows] of groups) {
      console.log(`${label}: ${rows.length}`);
      if (!rows.length) continue;
      lines.push(`## ${label} (${rows.length})`, '');
      for (const r of rows.slice(0, 60)) {
        const why = [...r.errors, ...r.console, ...r.failed, ...r.axe, ...r.markers].slice(0, 3).join(' | ');
        lines.push(`- ${r.persona} \`${r.path}\`${r.final !== r.path ? ` → \`${r.final}\`` : ''} ${why} (${r.ms} ms)`);
        if (rows.length <= 40) console.log(`   ${r.persona} ${r.path}${r.final !== r.path ? ` → ${r.final}` : ''} ${why}`);
      }
      lines.push('');
    }
    console.log(`workflows: ${report.workflows.length}, with a failed step: ${wfBad.length}`);
    if (wfBad.length) {
      lines.push('## Workflows with a failed step', '');
      for (const w of wfBad) for (const s of w.steps.filter((x) => x.outcome !== 'ok' || x.errors.length)) lines.push(`- ${w.persona} · ${w.name} › ${s.label}: ${s.detail || s.errors.join(' | ')} (\`shots/${s.shot}\`)`);
      lines.push('');
    }
    console.log(`security checks: ${report.security.length}, not passing: ${secBad.length}`);
    if (secBad.length) {
      lines.push('## Security checks not passing', '');
      for (const s of secBad) lines.push(`- ${s.area}: ${s.check}${s.detail ? ` (${s.detail})` : ''}`);
      lines.push('');
    }
    if (cov) {
      lines.push('## Endpoint coverage by the browser', '', '| Module | Exercised | Not exercised |', '|---|---|---|');
      console.log('coverage (endpoints the browser exercised):');
      for (const [m, c] of Object.entries(cov).sort()) {
        lines.push(`| ${m} | ${c.hit}/${c.total} | ${c.missing.map((x) => `\`${x}\``).join(', ')} |`);
        console.log(`   ${m}: ${c.hit}/${c.total}`);
      }
      lines.push('');
    }
    lines.push('Every item above must be checked by hand before it goes into the audit: some are false alarms.');
    writeFileSync(join(outDir, 'notes.md'), lines.join('\n'));
    return { pages: report.pages.length, workflows: report.workflows.length, failedWorkflows: wfBad.length, security: report.security.length, securityFailing: secBad.length };
  }

  return { report, save, tab, visit, crawl, workflow, finding, securityBaseline, coverage, finish, axe, text };
}

// ---- page helpers -----------------------------------------------------------------------------------

/** Fill every required field of a form with a valid value (`over`: id → value). */
export async function fillValid(page, formSel, over = {}) {
  const fields = await page.evaluate((sel) => {
    const f = document.querySelector(sel);
    if (!f) return null;
    return [...f.querySelectorAll('input, select, textarea')].filter((el) => el.required && el.id && el.type !== 'file').map((el) => ({ id: el.id, tag: el.tagName, type: el.type }));
  }, formSel);
  if (!fields) throw new Error(`form ${formSel} not on the page`);
  for (const { id, tag, type } of fields) {
    const loc = page.locator(`[id="${id}"]`);
    if (id in over) {
      if (tag === 'SELECT') await loc.selectOption(String(over[id]));
      else await loc.fill(String(over[id]));
    } else if (tag === 'SELECT') await loc.selectOption(await loc.evaluate((s) => [...s.options].find((o) => o.value)?.value ?? ''));
    else if (type === 'checkbox' || type === 'radio') await loc.check();
    else if (type === 'email') await loc.fill('walker@example.com');
    else if (type === 'url') await loc.fill('https://example.com');
    else if (type === 'number') await loc.fill('1');
    else if (type === 'date') await loc.fill('2027-01-10');
    else await loc.fill('Walkthrough answer with enough words to pass the minimum length check.');
  }
  for (const [id, v] of Object.entries(over)) {
    if (fields.some((f) => f.id === id)) continue;
    const loc = page.locator(`${formSel} [id="${id}"]`);
    if (await loc.count()) await loc.fill(String(v));
  }
}
export const submit = (page, sel) => page.locator(sel).evaluate((f) => f.requestSubmit());
/** Wait up to `ms` for text on the page; resolves to a note, throws when it never appears. */
export async function expectText(page, text, ms = 12_000) {
  await page.waitForFunction((t) => document.body.innerText.includes(t), text, { timeout: ms }).catch(() => {});
  if (await page.evaluate((t) => document.body.innerText.includes(t), text)) return `shows "${text}"`;
  throw new Error(`expected "${text}" on ${page.url()}`);
}
/** Throws when any of these appear on the page (sample data, markup that should not render). */
export async function expectAbsent(page, patterns) {
  const found = await page.evaluate((ps) => ps.filter(([s, f]) => new RegExp(s, f).test(document.body.innerText)).map(([s]) => s), patterns.map((r) => [r.source, r.flags]));
  if (found.length) throw new Error(`should not show: ${found.join(', ')}`);
  return 'none';
}

// ---- the api, called directly (security checks) -----------------------------------------------------

/** A cookie-jar client. `csrf`: { cookie, header, bootstrap } when writes need a CSRF token. */
export class ApiClient {
  constructor(base, { cookies = {}, csrf = null } = {}) {
    this.base = base;
    this.jar = { ...cookies };
    this.csrf = csrf;
  }
  cookie() {
    return Object.entries(this.jar)
      .map(([k, v]) => `${k}=${v}`)
      .join('; ');
  }
  async req(method, path, { body, headers = {}, withCsrf = true, raw } = {}) {
    if (this.csrf && withCsrf && method !== 'GET' && !this.jar[this.csrf.cookie]) await this.req('GET', this.csrf.bootstrap);
    const h = { cookie: this.cookie(), ...headers };
    if (this.csrf && withCsrf && method !== 'GET') h[this.csrf.header] = this.jar[this.csrf.cookie];
    if (body !== undefined || raw !== undefined) h['content-type'] = 'application/json';
    const r = await fetch(this.base + path, { method, headers: h, body: raw ?? (body !== undefined ? JSON.stringify(body) : undefined), redirect: 'manual' });
    for (const c of r.headers.getSetCookie?.() ?? []) {
      const [kv] = c.split(';');
      const [k, ...v] = kv.split('=');
      this.jar[k.trim()] = v.join('=');
    }
    const text = await r.text();
    let json = null;
    try {
      json = JSON.parse(text);
    } catch {
      /* not json */
    }
    return { status: r.status, headers: r.headers, json, text };
  }
}

// ---- the ledger ---------------------------------------------------------------------------------------

/**
 * The product's assessment ledger (kept in PRODUCT_RECORDS): one entry per run, and per module
 * when it was first and last assessed, its endpoint coverage and the workflows that exercise it.
 * `modules`: every module the product has now (a module missing from the ledger is unassessed).
 */
export function updateLedger(file, { date = localDate(), modules, coverage: cov, workflows, summary, note = '' }) {
  const ledger = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : { runs: [], modules: {} };
  ledger.runs.push({ date, engine: ENGINE_VERSION, ...summary, note });
  for (const m of modules) {
    const c = cov?.[m] ?? { hit: 0, total: 0, missing: [] };
    const prev = ledger.modules[m] ?? { firstAssessed: date };
    ledger.modules[m] = {
      firstAssessed: prev.firstAssessed,
      lastAssessed: date,
      endpoints: { exercised: c.hit, total: c.total, notExercised: c.missing },
      workflows: [...new Set(workflows.filter((w) => w.modules.includes(m)).map((w) => `${w.persona}: ${w.name}${w.ok ? '' : ' (FAILED)'}`))],
    };
  }
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, JSON.stringify(ledger, null, 2));
  return ledger;
}
/** Modules the product has that the ledger has never assessed, or that have no workflow yet. */
export function unassessed(file, modules) {
  const ledger = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : { modules: {} };
  return modules.filter((m) => !ledger.modules[m] || !ledger.modules[m].workflows.length);
}
