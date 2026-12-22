#!/usr/bin/env node
/**
 * Voz's full assessment: the real app in a visible Chrome, as each kind of user meets it,
 * plus a security probe of the local server.
 *
 *   node tools/walk/walk.mjs [--headless] [--only newcomer,listener,director,exporter,librarian,desktop,security]
 *
 * Voz is a one-person desktop app: no accounts or staff. Its "roles" are the jobs one person
 * does with it (first launch, listening, casting voices, exporting, keeping the shelf, the Desktop
 * icon) and the one outsider that matters: another website open in the same computer's browser.
 *
 * Everything runs on throwaway folders (VOZ_HOME, VOZ_EXPORT_DIR) and stand-ins for every AI engine
 * (fake_ai.py: Ollama Cloud, local Ollama, an OpenAI-compatible server, and the codex and claude
 * programs): never the person's library, Desktop, real keys, real models or CLI accounts.
 *
 * Results go to tools/walk/report/. Set PRODUCT_RECORDS=<folder> to also keep a ledger of runs
 * (assessments/ledger.json in that folder).
 */
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { chmodSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { chromium } from 'playwright-core';
import { createAssessment, expectText, unassessed, updateLedger } from './engine.mjs';

const argv = process.argv.slice(2);
const flag = (n) => argv.includes(`--${n}`);
const opt = (n, d) => {
  const i = argv.indexOf(`--${n}`);
  return i >= 0 && argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[i + 1] : d;
};
const ALL = ['newcomer', 'listener', 'director', 'exporter', 'librarian', 'desktop', 'security'];
const ONLY = new Set(opt('only', ALL.join(',')).split(','));
const ROOT = process.cwd();
const PY = join(ROOT, '.venv/bin/python');

// ---- the optional records ledger and the endpoint list --------------------------------------------
const RECORDS = process.env.PRODUCT_RECORDS ?? '';
const LEDGER = RECORDS && join(RECORDS, 'assessments/ledger.json');
const WORK = process.env.WALK_DIR ?? join(tmpdir(), 'voz-walk');
const DATA = join(WORK, 'data');
const BIN = join(WORK, 'bin');
const ENDPOINTS = JSON.parse(spawnSync(PY, ['tools/walk/endpoints.py'], { env: { ...process.env, VOZ_HOME: join(WORK, 'endpoints-home'), VOZ_NO_WARMUP: '1' }, encoding: 'utf8' }).stdout);
const MODULES = [...new Set(ENDPOINTS.map((e) => e.module))];

// ---- the product, on throwaway folders --------------------------------------------------------------
const freePort = () =>
  new Promise((res) => {
    const s = net.createServer().listen(0, '127.0.0.1', () => {
      const { port } = s.address();
      s.close(() => res(port));
    });
  });
const idOf = (file) => createHash('sha256').update(readFileSync(join(DATA, file))).digest('hex').slice(0, 16);

async function startProduct() {
  for (const d of ['home', 'export', 'endpoints-home', 'bin']) rmSync(join(WORK, d), { recursive: true, force: true });
  mkdirSync(join(WORK, 'export'), { recursive: true });
  // The codex and claude programs, as stand-ins that answer like the real CLIs.
  mkdirSync(BIN, { recursive: true });
  for (const name of ['codex', 'claude']) {
    writeFileSync(join(BIN, name), `#!/bin/sh\nexec '${PY}' '${join(ROOT, 'tools/walk/fake_ai.py')}' --cli ${name} '${BIN}' "$@"\n`);
    chmodSync(join(BIN, name), 0o755);
  }
  const made = spawnSync(PY, ['tools/walk/make_data.py', DATA], { encoding: 'utf8' });
  if (made.status !== 0) throw new Error(made.stderr);
  const [port, aiPort] = [await freePort(), await freePort()];
  const ai = spawn(PY, ['tools/walk/fake_ai.py', String(aiPort)], { stdio: 'ignore' });
  const env = { ...process.env, VOZ_HOME: join(WORK, 'home'), VOZ_EXPORT_DIR: join(WORK, 'export'), VOZ_AI_URL: `http://127.0.0.1:${aiPort}/cloud/v1/chat/completions` };
  delete env.OLLAMA_API_KEY;
  const srv = spawn(PY, ['-m', 'uvicorn', 'server:app', '--host', '127.0.0.1', '--port', String(port), '--log-level', 'warning'], { env, stdio: ['ignore', 'ignore', 'pipe'] });
  let log = '';
  srv.stderr.on('data', (b) => (log += b));
  const base = `http://127.0.0.1:${port}`;
  for (let i = 0; i < 100; i++) {
    try {
      if ((await fetch(base + '/api/ping')).ok) break;
    } catch {
      /* starting */
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  return { base, aiBase: `http://127.0.0.1:${aiPort}`, port, home: join(WORK, 'home'), exportDir: join(WORK, 'export'), log: () => log, stop: () => (srv.kill(), ai.kill()) };
}

const A = createAssessment({
  outDir: join(ROOT, 'tools/walk/report'),
  product: 'Voz',
  markers: [/Lorem ipsum/i, /undefined|NaN|\[object Object\]/],
  toastSelector: '#toast:not([hidden])',
  appPrefix: '',
  ignoreCalls: [/\/api\/inbox/],
});
const MODULES_OF = {};
const cloudOf = (settings) => settings.engines.find((e) => e.id === 'ollama-cloud');
const wf = (tab, name, modules, steps) => ((MODULES_OF[name] = modules), A.workflow(tab, name, steps, { modules }));

if (RECORDS && existsSync(RECORDS)) {
  const fresh = unassessed(LEDGER, MODULES);
  if (fresh.length) console.log(`modules never assessed: ${fresh.join(', ')}`);
}

// ---- page helpers ------------------------------------------------------------------------------------
async function dropFile(page, file) {
  const b64 = readFileSync(join(DATA, file)).toString('base64');
  await page.evaluate(
    ([b, name]) => {
      const bin = atob(b);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const dt = new DataTransfer();
      dt.items.add(new File([bytes], name, { type: name.endsWith('.pdf') ? 'application/pdf' : 'text/plain' }));
      const zone = document.getElementById('drop-zone');
      for (const type of ['dragenter', 'dragover', 'drop']) zone.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }));
    },
    [b64, file],
  );
}
const chooseFile = (page, file) => page.setInputFiles('#file-input', join(DATA, file));
const waitReader = async (page, ms = 60_000) => {
  await page.waitForSelector('#reader:not([hidden]) #page h1', { timeout: ms });
};
const isPlaying = (src = '') => [...document.querySelectorAll('audio')].some((a) => !a.paused && a.currentTime > 0.3 && a.src.includes(src));
async function waitPlaying(page, src = '', ms = 45_000) {
  const t0 = Date.now();
  await page.waitForFunction(isPlaying, src, { timeout: ms });
  return (Date.now() - t0) / 1000;
}
const allPaused = (page) => page.evaluate(() => [...document.querySelectorAll('audio')].every((a) => a.paused));
const pos = (page) => page.evaluate(() => ({ ci: S.pos.ci, bi: S.pos.bi }));
const toastHas = (page, text, ms = 10_000) => page.waitForFunction((t) => !document.querySelector('#toast').hidden && document.querySelector('#toast').innerText.includes(t), text, { timeout: ms }).then(() => `toast: ${text}`);
/** Load the app and press Launch app on the splash (every launch starts there). */
async function launch(p) {
  await p.waitForSelector('#launch-app', { state: 'visible' });
  await p.click('#launch-app');
  await p.waitForSelector('#library', { state: 'visible' });
}
async function home(t) {
  await t.go('/');
  await launch(t.page);
}
async function openFromShelf(t, id) {
  await home(t);
  await t.page.waitForSelector(`.book[data-id="${id}"] button[data-open]`);
  await t.page.click(`.book[data-id="${id}"] button[data-open]`);
  await waitReader(t.page);
  return `opened ${await t.page.locator('#top-title').innerText()}`;
}
async function api(app, method, path, body, headers = {}) {
  const r = await fetch(app.base + path, { method, headers: body === undefined ? headers : { 'content-type': 'application/json', ...headers }, body: body === undefined ? undefined : typeof body === 'string' ? body : JSON.stringify(body) });
  const text = await r.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    /* not json */
  }
  return { status: r.status, json, text, headers: r.headers };
}
/** A raw request (lets the walk set Host and Content-Length, which fetch will not). */
function raw(app, { method = 'GET', path = '/', headers = {}, body = '', end = true, timeout = 5000 }) {
  return new Promise((resolve) => {
    const req = http.request({ host: '127.0.0.1', port: app.port, method, path, headers }, (res) => {
      let data = '';
      res.on('data', (c) => (data += c));
      res.on('end', () => resolve({ status: res.statusCode, text: data }));
    });
    req.on('error', (e) => resolve({ status: 0, text: e.message }));
    req.setTimeout(timeout, () => (req.destroy(), resolve({ status: 'timeout', text: '' })));
    if (body) req.write(body);
    if (end) req.end();
  });
}
/** Accessibility and layout of the screen as it is now (the app is one page with several screens). */
async function snap(t, label) {
  const { page, rec } = t;
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  const axe = await A.axe(page).catch((e) => [`axe failed: ${e.message.slice(0, 80)}`]);
  const markers = await page.evaluate(() => (/\bundefined\b|\bNaN\b|\[object Object\]/.test(document.body.innerText) ? ['undefined/NaN on screen'] : []));
  A.report.pages.push({ persona: t.persona, path: `/ · ${label}`, final: `/ · ${label}`, status: 200, ms: 0, title: await page.title(), h1: null, notFound: false, overflow, console: [...rec.console], errors: [...rec.errors], failed: [...rec.failed], dataCalls: [...rec.api], fixtureOnly: false, markers, axe });
  return axe.length || overflow ? `axe: ${axe.join(', ') || 'clean'}${overflow ? ' · overflow' : ''}` : 'axe clean, no overflow';
}

const browser = await chromium.launch({ channel: 'chrome', headless: flag('headless'), args: ['--window-position=40,40', '--autoplay-policy=no-user-gesture-required'] });
const app = await startProduct();
console.log(`Voz under test at ${app.base} (folders in ${WORK})`);
const persona = (name) => A.tab(browser, { persona: name, base: app.base, viewport: { width: 1320, height: 860 } });
const SMALL = idOf('small.pdf');
const PRIDE = existsSync(join(DATA, 'pride.pdf')) ? 'pride.pdf' : 'big.pdf';

try {
  // ---- 1. newcomer: first launch, empty library ----------------------------------------------------
  if (ONLY.has('newcomer')) {
    const t = await persona('newcomer');
    await A.crawl(t, ['/'], { max: 5 });
    await wf(t, 'the splash says what the product is and how to start', ['app'], [
      ['the app opens on the splash, with Launch app ready', async (p) => {
        await t.go('/');
        await p.waitForSelector('#splash', { state: 'visible' });
        const r = await p.evaluate(() => ({ top: !document.getElementById('top').hidden, lib: !document.getElementById('library').hidden, focus: document.activeElement?.id }));
        if (r.top || r.lib || r.focus !== 'launch-app') return `top bar ${r.top}, library ${r.lib}, focus ${r.focus}`;
        await expectText(p, 'a different voice for every character');
        return `splash shown, Launch app focused; ${await snap(t, 'splash')}`;
      }],
      ['How it works explains every part of the product', async (p) => {
        await p.click('#splash-how');
        await p.waitForSelector('#how[open]');
        const heads = await p.locator('#how h5').allInnerTexts();
        const want = ['Bringing in a book', 'Tidying the PDF into a story', 'Working out who is speaking', 'The Voices panel', 'Listening', 'Your library', 'Audiobooks', 'Privacy'];
        const missing = want.filter((h) => !heads.includes(h));
        const steps = await p.locator('#how .how-steps li').count();
        const s = await snap(t, 'how it works');
        return !missing.length && steps === 3 && (await p.isVisible('#how-launch')) ? `3 steps, ${heads.length} sections, Launch app offered; ${s}` : `missing ${missing.join(', ')}; steps ${steps}`;
      }],
      ['Esc closes it and returns to the splash', async (p) => {
        await p.keyboard.press('Escape');
        await p.waitForSelector('#how:not([open])', { state: 'attached' });
        const focus = await p.evaluate(() => document.activeElement?.id);
        return (await p.isVisible('#splash')) && focus === 'splash-how' ? 'back on the splash, focus on How it works' : `focus ${focus}`;
      }],
      ['Launch app inside the guide opens the library', async (p) => {
        await p.click('#splash-how');
        await p.click('#how-launch');
        await p.waitForSelector('#library', { state: 'visible' });
        return (await p.isVisible('#top')) && !(await p.isVisible('#splash')) ? 'library shown with the top bar' : false;
      }],
      ['the guide stays one click away in the top bar', async (p) => {
        await p.click('#open-how');
        await p.waitForSelector('#how[open]');
        const offered = await p.isVisible('#how-launch');
        await p.click('#how button[value=close]');
        return !offered ? 'opens from the top bar (no Launch button once launched)' : 'Launch app still offered after launch';
      }],
      ['Enter on the splash launches', async (p) => {
        await p.reload();
        await p.waitForSelector('#splash', { state: 'visible' });
        await p.keyboard.press('Enter');
        await p.waitForSelector('#library', { state: 'visible' });
        return 'Enter → library';
      }],
    ]);
    await wf(t, 'first look at an empty library', ['library', 'settings'], [
      ['the library says what to do', async (p) => {
        await home(t);
        if (!(await p.locator('#shelf-title').isHidden())) return false;
        return expectText(p, 'Drop a PDF here');
      }],
      ['settings start with AI off, and say so', async (p) => {
        await p.click('#open-settings');
        try {
          await expectText(p, 'No text leaves this computer.');
          const engine = await p.inputValue('#engine-select');
          const options = await p.locator('#engine-select option').count();
          const s = await snap(t, 'settings dialog');
          return engine === 'off' && options === 6 ? `engine off, ${options} engines offered; ${s}` : `engine ${engine}, ${options} engines`;
        } finally {
          await p.click('#settings button[value=cancel]');
        }
      }],
    ]);
    await wf(t, 'files that are not PDFs are refused', ['library'], [
      ['a text file dropped on the window', async (p) => (await dropFile(p, 'notes.txt'), toastHas(p, 'Drop a PDF file.'))],
      ['a text file named .pdf chosen from disk', async (p) => (await chooseFile(p, 'not-a-pdf.pdf'), expectText(p, 'That file is not a PDF'))],
    ]);
    await wf(t, 'drop a PDF and listen', ['library', 'listening', 'voices'], [
      ['drop the PDF on the window', async (p) => {
        const t0 = Date.now();
        await dropFile(p, 'small.pdf');
        await waitReader(p);
        await toastHas(p, 'Ready');
        return `reader open in ${((Date.now() - t0) / 1000).toFixed(1)} s with ${await p.locator('#chapters button').count()} chapters`;
      }],
      ['press play: the story is read aloud', async (p) => (await p.click('#play'), `audio after ${(await waitPlaying(p)).toFixed(1)} s`)],
      ['the text follows the voice', async (p) => (await p.waitForTimeout(1500), (await p.locator('#page span.now').count()) > 0 ? 'passage highlighted' : false)],
      ['the player says how far ahead audio is ready', async (p) => (await p.waitForTimeout(2500), expectText(p, 'ready ahead'))],
      ['pause', async (p) => (await p.click('#play'), await p.waitForTimeout(300), (await allPaused(p)) ? 'paused' : false)],
      ['the reader screen', async () => snap(t, 'reader')],
    ]);
    await t.ctx.close();
  }

  // ---- 2. listener: a real book, every player control, coming back later -----------------------------
  if (ONLY.has('listener')) {
    const t = await persona('listener');
    await home(t);
    await wf(t, 'open a real book from disk', ['library'], [
      ['choose the PDF', async (p) => {
        const t0 = Date.now();
        await chooseFile(p, PRIDE);
        await waitReader(p);
        const n = await p.locator('#chapters button').count();
        return n > 20 ? `${PRIDE}: ${n} chapters in ${((Date.now() - t0) / 1000).toFixed(1)} s` : false;
      }],
    ]);
    await wf(t, 'listen and move around', ['listening'], [
      ['play', async (p) => (await p.click('#play'), `audio after ${(await waitPlaying(p)).toFixed(1)} s`)],
      ['forward one passage', async (p) => {
        const a = await pos(p);
        await p.click('#fwd');
        await waitPlaying(p, `/audio/${a.ci}/${a.bi + 1}`);
        return `passage ${a.bi + 1} → ${a.bi + 2}`;
      }],
      ['back one passage', async (p) => {
        const a = await pos(p);
        await p.click('#back');
        const b = await pos(p);
        await waitPlaying(p, `/audio/${b.ci}/${b.bi}`);
        return b.bi === a.bi - 1 ? `passage ${a.bi + 1} → ${b.bi + 1}` : false;
      }],
      ['next chapter', async (p) => {
        const a = await pos(p);
        await p.click('#next-chapter');
        const s = await waitPlaying(p, `/audio/${a.ci + 1}/0`);
        return `chapter ${a.ci + 1} → ${a.ci + 2}, audio after ${s.toFixed(1)} s`;
      }],
      ['previous chapter', async (p) => {
        const a = await pos(p);
        await p.click('#prev-chapter');
        const b = await pos(p);
        await waitPlaying(p, `/audio/${b.ci}/0`);
        return b.ci === a.ci - 1 ? `chapter ${a.ci + 1} → ${b.ci + 1}` : false;
      }],
      ['jump to chapter 11 from the list', async (p) => {
        await p.locator('#chapters button').nth(10).click();
        await p.waitForFunction(() => S.pos.ci === 10);
        const s = await waitPlaying(p, '/audio/10/0');
        return `audio after ${s.toFixed(1)} s · heading "${await p.locator('#page h1').innerText()}"`;
      }],
      ['click a sentence to read from there', async (p) => {
        await p.locator('#page span.s[data-b="3"]').first().click();
        const s = await waitPlaying(p, '/audio/10/3');
        return s <= 6 ? `passage 4 after ${s.toFixed(1)} s` : `too slow: passage 4 after ${s.toFixed(1)} s`;
      }],
      ['jump deeper into a chapter (not made yet)', async (p) => {
        await p.locator('#chapters button').nth(14).click();
        await waitPlaying(p, '/audio/14/0');
        const t0 = Date.now();
        await p.locator('#page span.s[data-b="7"]').first().click();
        await waitPlaying(p, '/audio/14/7');
        const s = (Date.now() - t0) / 1000;
        return s <= 6 ? `chapter 15 passage 8 after ${s.toFixed(1)} s` : false;
      }],
      ['a passage heard while it was made plays to its end, then the next', async (p) => {
        await p.waitForFunction(() => S.pos.ci === 14 && S.pos.bi === 8, null, { timeout: 90_000 });
        await waitPlaying(p, '/audio/14/8');
        return 'passage 8 ended, passage 9 playing';
      }],
      ['speed 1.25×', async (p) => {
        await p.selectOption('#speed', '1.25');
        const r = await p.evaluate(() => [...document.querySelectorAll('audio')].find((a) => !a.paused)?.playbackRate);
        return r === 1.25 ? 'playing at 1.25×' : false;
      }],
      ['space bar pauses (nothing focused)', async (p) => {
        await p.evaluate(() => document.activeElement?.blur());
        await p.keyboard.press('Space');
        await p.waitForTimeout(400);
        return (await allPaused(p)) ? 'paused' : false;
      }],
      ['space bar with the play button focused toggles once', async (p) => {
        await p.focus('#play');
        await p.keyboard.press('Space');
        await p.waitForTimeout(2500);
        const playing = await p.evaluate(() => S.playing);
        return playing ? 'playing again' : false;
      }],
      ['right arrow moves one passage', async (p) => {
        await p.evaluate(() => document.activeElement?.blur());
        const a = await pos(p);
        await p.keyboard.press('ArrowRight');
        await p.waitForTimeout(300);
        const b = await pos(p);
        return b.bi === a.bi + 1 ? `passage ${a.bi + 1} → ${b.bi + 1}` : false;
      }],
      ['pause while the next passage is still loading stays paused', async (p) => {
        // Found in the app window: audio that arrived after pause started by itself.
        await p.locator('#chapters button').nth(20).click();
        await p.waitForFunction(() => S.pos.ci === 20);
        const loading = await p.evaluate(() => [...document.querySelectorAll('audio')].every((a) => a.paused || !a.src.includes('/audio/20/0')));
        await p.click('#play');
        await p.waitForTimeout(6000);
        const quiet = (await allPaused(p)) && !(await p.evaluate(() => S.playing));
        await p.click('#play');                       // carry on listening for the next workflow
        await waitPlaying(p, '/audio/20/0');
        if (!quiet) throw new Error('the audio started by itself after pause');
        return `stayed paused for 6 s (paused ${loading ? 'before its audio arrived' : 'after it began'})`;
      }],
    ]);
    await wf(t, 'come back later', ['listening', 'library'], [
      ['pause, reload and continue', async (p) => {
        await p.waitForTimeout(2500);
        await p.click('#play');
        await p.waitForTimeout(2000);
        const a = await pos(p);
        await p.reload();
        await launch(p);
        await p.waitForSelector('.book button[data-open]');
        const label = await p.locator('.book button[data-open]').first().innerText();
        await p.locator('.book button[data-open]').first().click();
        await waitReader(p);
        const b = await pos(p);
        const speed = await p.inputValue('#speed');
        return label === 'Continue' && a.ci === b.ci && a.bi === b.bi && speed === '1.25' ? `back at chapter ${b.ci + 1} passage ${b.bi + 1}, speed ${speed}×` : `label ${label}, ${JSON.stringify(a)} → ${JSON.stringify(b)}, speed ${speed}`;
      }],
      ['play resumes from the saved spot', async (p) => {
        const b = await pos(p);
        await p.click('#play');
        await waitPlaying(p, `/audio/${b.ci}/${b.bi}`);
        await p.click('#play');
        return 'resumed';
      }],
    ]);
    await t.ctx.close();
  }

  // ---- 3. director: voices by hand, then AI casting with a (fake) Ollama Cloud key ---------------------
  if (ONLY.has('director')) {
    const t = await persona('director');
    await wf(t, 'cast the voices by hand', ['casting', 'voices'], [
      ['open the book', () => openFromShelf(t, SMALL)],
      ['the cast panel lists the characters', async (p) => {
        const names = await p.locator('#cast-list .cast-row').evaluateAll((rs) => rs.map((r) => r.dataset.name));
        return names.includes('Anna') && names.includes('Tom') ? names.join(', ') : false;
      }],
      ['each speaker\'s lines are tinted', async (p) => {
        const n = await p.locator('#page span.q[style*="--qc"]').count();
        return n > 0 ? `${n} lines tinted` : false;
      }],
      ['change the narrator\'s voice', async (p) => {
        await p.selectOption('#narrator-voice', 'bm_george');
        await toastHas(p, 'Voice changed');
        const c = (await api(app, 'GET', `/api/books/${SMALL}/cast`)).json;
        return c.narrator === 'bm_george' ? 'narrator bm_george' : false;
      }],
      ['change a character\'s voice', async (p) => {
        const row = p.locator('#cast-list .cast-row').first();
        const name = await row.getAttribute('data-name');
        const sel = row.locator('select[data-voice]');
        const before = await sel.inputValue();
        const options = await sel.locator('option').evaluateAll((os) => os.map((o) => o.value));
        const next = options.find((o) => o !== before && !o.startsWith('blend:') && o !== 'bm_george');
        await sel.selectOption(next);
        await toastHas(p, 'Voice changed');
        // The narrator step's identical toast may still be up: wait for the saved cast itself.
        let c;
        for (let i = 0; i < 25; i++) {
          c = (await api(app, 'GET', `/api/books/${SMALL}/cast`)).json.characters.find((x) => x.name === name);
          if (c.voice === next) break;
          await p.waitForTimeout(200);
        }
        return c.voice === next && c.locked ? `${name}: ${before} → ${next}` : `${name}: ${c.voice} (wanted ${next}), locked ${c.locked}`;
      }],
      ['change a character\'s gender', async (p) => {
        const row = p.locator('#cast-list .cast-row').nth(1);
        const name = await row.getAttribute('data-name');
        await row.locator('select[data-gender]').selectOption('unknown');
        await p.waitForTimeout(600);
        const g = (await api(app, 'GET', `/api/books/${SMALL}/cast`)).json.characters.find((x) => x.name === name).gender;
        return g === 'unknown' ? `${name}: unknown` : false;
      }],
      ['hear a voice sample', async (p) => {
        await p.locator('#cast .play-sample').first().click();
        await p.waitForFunction(() => sample.currentTime > 0, null, { timeout: 20_000 });
        return 'sample plays';
      }],
      ['the cast panel', async () => snap(t, 'cast panel')],
    ]);
    await wf(t, 'cast with AI (Ollama Cloud key)', ['settings', 'casting'], [
      ['a refused key is reported', async (p) => {
        await p.click('#open-settings');
        await p.selectOption('#engine-select', 'ollama-cloud');
        await p.fill('#f-key', 'walk-bad-key');
        await p.click('#test-key');
        await p.waitForFunction(() => /[✓✗]/.test(document.querySelector('#test-result').innerText), null, { timeout: 30_000 });
        const r = await p.locator('#test-result').innerText();
        const saved = cloudOf((await api(app, 'GET', '/api/settings')).json).has_key;
        await p.click('#settings button[value=cancel]');
        await p.click('#open-settings');
        await p.selectOption('#engine-select', 'ollama-cloud');
        return r.includes('✗') && r.includes('401') && !saved ? `${r} (not saved)` : `${r}; saved: ${saved}`;
      }],
      ['a working key is accepted and saved', async (p) => {
        await p.fill('#f-key', 'walk-good-key-1234');
        await p.click('#test-key');
        await p.waitForFunction(() => document.querySelector('#test-result').innerText.includes('✓'), null, { timeout: 30_000 });
        await p.click('#save-settings');
        await toastHas(p, 'Settings saved');
        await p.click('#open-settings');
        await p.waitForSelector('#settings[open]');
        await p.waitForFunction(() => /A key is set/.test(document.querySelector('#key-state').innerText), null, { timeout: 5000 }).catch(() => {});
        const st = await p.locator('#key-state').innerText();
        await snap(t, 'settings with a key');
        await p.click('#settings button[value=cancel]');
        return st.includes('walk') && !st.includes('walk-good-key-1234') ? st : false;
      }],
      ['AI finds the speakers in this chapter', async (p) => {
        await p.waitForSelector('#ai-box [data-ai=chapter]');
        await p.click('#ai-box [data-ai=chapter]');
        await p.waitForSelector('#chapters button.on .ai-tag', { timeout: 30_000 });
        return expectText(p, 'Speakers found by AI in');
      }],
      ['AI casts the whole book', async (p) => {
        await p.click('#ai-box [data-ai=book]');
        await p.waitForFunction(() => /Speakers found by AI in \d+ of \d+/.test(document.querySelector('#ai-box').innerText) && (() => { const m = document.querySelector('#ai-box').innerText.match(/in (\d+) of (\d+)/); return m[1] === m[2]; })(), null, { timeout: 60_000 });
        return (await p.locator('#ai-box').innerText()).split('\n').find((l) => l.includes('Speakers found'));
      }],
      ['hand-picked voices survive the AI pass', async () => {
        const c = (await api(app, 'GET', `/api/books/${SMALL}/cast`)).json;
        const locked = c.characters.filter((x) => x.locked);
        return c.narrator === 'bm_george' && locked.length ? `narrator kept; ${locked.map((x) => `${x.name}=${x.voice}`).join(', ')} kept` : false;
      }],
    ]);
    // The other engines: each is chosen in Settings, tested, saved, and then re-casts the chapter.
    const calls = async (engine) => {
      if (engine === 'codex-cli' || engine === 'claude-cli') {
        const f = join(BIN, `${engine.split('-')[0]}.calls`);
        return existsSync(f) ? Number(readFileSync(f, 'utf8')) : 0;
      }
      const c = await (await fetch(`${app.aiBase}/calls`)).json();
      return c[{ 'ollama-local': 'ollama', 'openai-compatible': 'openai' }[engine]];
    };
    const ENGINE_RUNS = [
      ['ollama-local', 'a model in Ollama on this computer', { base_url: app.aiBase }],
      ['openai-compatible', 'an OpenAI-compatible server (LM Studio, llama.cpp)', { base_url: `${app.aiBase}/v1` }],
      ['codex-cli', 'the Codex CLI', { path: join(BIN, 'codex') }],
      ['claude-cli', 'the Claude Code CLI', { path: join(BIN, 'claude') }],
    ];
    await wf(t, 'cast with a local model or a CLI', ['settings', 'casting'], ENGINE_RUNS.flatMap(([engine, what, fields]) => [
      [`choose ${what} in Settings`, async (p) => {
        await p.click('#open-settings');
        await p.waitForSelector('#settings[open]');
        await p.selectOption('#engine-select', engine);
        if (fields.base_url) {
          await p.fill('#f-base_url', fields.base_url);
          await p.dispatchEvent('#f-base_url', 'change');
          await p.waitForFunction(() => document.querySelector('#f-model').value.trim() !== '', null, { timeout: 10_000 });
        }
        if (fields.path) await p.fill('#f-path', fields.path);
        const where = await p.locator('#engine-where').innerText();
        await p.click('#test-key');
        await p.waitForFunction(() => /[✓✗]/.test(document.querySelector('#test-result').innerText), null, { timeout: 30_000 });
        const r = await p.locator('#test-result').innerText();
        if (engine === 'codex-cli') await snap(t, 'settings with the Codex CLI');
        if (engine === 'ollama-local') await snap(t, 'settings with a local model');
        await p.click('#save-settings');
        await toastHas(p, 'Settings saved');
        const s = (await api(app, 'GET', '/api/settings')).json;
        const model = s.engines.find((e) => e.id === engine).model;
        return r.includes('✓') && s.ai_engine === engine && s.ready ? `${r} · model ${model || '(CLI default)'} · ${where}` : `${r}; engine ${s.ai_engine}, ready ${s.ready}: ${s.problem}`;
      }],
      [`${what} finds the speakers`, async (p) => {
        const before = await calls(engine);
        await p.click('#ai-box [data-ai=chapter]');
        for (let i = 0; i < 100 && (await calls(engine)) <= before; i++) await p.waitForTimeout(200);
        await p.waitForFunction(() => !document.querySelector('#ai-box .spin'), null, { timeout: 30_000 });
        const c = (await api(app, 'GET', `/api/books/${SMALL}/cast`)).json;
        const after = await calls(engine);
        return after > before && !c.ai.error ? `${after - before} call(s); ${c.characters.filter((x) => x.lines).map((x) => x.name).join(', ')}` : `calls ${before} → ${after}; error: ${c.ai.error}`;
      }],
    ]).concat([
      ['the key can be removed again', async (p) => {
        await p.click('#open-settings');
        await p.selectOption('#engine-select', 'ollama-cloud');
        const btn = p.locator('#remove-key');
        if (!(await btn.isVisible())) {
          await p.click('#settings button[value=cancel]');
          throw new Error('Settings has no way to remove a saved key');
        }
        await btn.click();
        await expectText(p, 'No key set.');
        await p.click('#settings button[value=cancel]');
        return 'key removed';
      }],
    ]));
    await t.ctx.close();
  }

  // ---- 4. exporter: one chapter to .m4b, and a whole-book export started and cancelled ---------------
  if (ONLY.has('exporter')) {
    const t = await persona('exporter');
    await wf(t, 'export an audiobook', ['export'], [
      ['open the book and the export dialog', async (p) => {
        await openFromShelf(t, SMALL);
        await p.click('#export-btn');
        await expectText(p, '.m4b audiobook');
        return snap(t, 'export dialog');
      }],
      ['export this chapter', async (p) => {
        const t0 = Date.now();
        await p.click('#export-chapter');
        await p.waitForFunction(() => /Saved:|failed/.test(document.querySelector('#export-state').innerText), null, { timeout: 300_000 });
        const state = await p.locator('#export-state').innerText();
        if (!state.includes('Saved:')) return false;
        const files = readdirSync(app.exportDir).filter((f) => f.endsWith('.m4b'));
        const probe = spawnSync('ffprobe', ['-v', 'error', '-show_chapters', '-show_entries', 'format=duration', '-of', 'json', join(app.exportDir, files[0])], { encoding: 'utf8' });
        const info = JSON.parse(probe.stdout);
        return `${files[0]}: ${Number(info.format.duration).toFixed(0)} s, ${info.chapters.length} chapter mark(s), made in ${((Date.now() - t0) / 1000).toFixed(0)} s`;
      }],
      ['"Show in Finder" is offered', async (p) => ((await p.locator('#reveal').count()) ? 'button shown (not clicked: it would open Finder on this Mac)' : false)],
      ['export the whole book, then cancel it', async (p) => {
        await p.click('#export-book');
        await p.waitForFunction(() => /Making audio|Joining/.test(document.querySelector('#export-state').innerText), null, { timeout: 20_000 });
        const cancel = p.locator('#export-cancel');
        if (!(await cancel.count())) {
          await api(app, 'DELETE', `/api/books/${SMALL}/export`);
          throw new Error('the export dialog has no way to stop a whole-book export (hours for a 500-page book)');
        }
        await cancel.click();
        await p.waitForFunction(() => /stopped/i.test(document.querySelector('#export-state').innerText), null, { timeout: 20_000 });
        return p.locator('#export-state').innerText();
      }],
      ['close the dialog', async (p) => (await p.click('#export-dialog button[value=cancel]'), 'closed')],
    ]);
    await t.ctx.close();
  }

  // ---- 5. librarian: a 500-page book, duplicates, markup, freeing space, removing books ----------------
  if (ONLY.has('librarian')) {
    const t = await persona('librarian');
    await home(t);
    await wf(t, 'keep the shelf', ['library'], [
      ['a 500-page book opens quickly', async (p) => {
        const t0 = Date.now();
        await dropFile(p, 'big.pdf');
        await waitReader(p);
        const s = (Date.now() - t0) / 1000;
        const meta = (await api(app, 'GET', `/api/books/${idOf('big.pdf')}`)).json;
        return meta.pages === 500 && meta.chapters.length === 25 && s < 15 ? `500 pages, 25 chapters, open in ${s.toFixed(1)} s` : `${meta.pages} pages, ${meta.chapters.length} chapters, ${s.toFixed(1)} s`;
      }],
      ['the same PDF twice is one book', async (p) => {
        await home(t);
        await p.waitForSelector('.book');
        const before = await p.locator('.book').count();
        await dropFile(p, 'small.pdf');
        await waitReader(p);
        await home(t);
        await p.waitForSelector('.book');
        const after = await p.locator('.book').count();
        return before === after ? `${after} books, no duplicate` : false;
      }],
      ['markup inside a PDF is shown as text', async (p) => {
        await dropFile(p, 'markup.pdf');
        await waitReader(p);
        const r = await p.evaluate(() => ({ xss: window.__xss ?? null, imgs: document.querySelectorAll('#page img, #top-title img, #shelf img').length, title: document.querySelector('#top-title').innerText, text: document.querySelector('#page').innerText }));
        await home(t);
        const shelf = await p.evaluate(() => ({ imgs: document.querySelectorAll('#shelf img').length, xss: window.__xss ?? null, titles: [...document.querySelectorAll('#shelf h3')].map((h) => h.innerText) }));
        const ok = r.xss === null && shelf.xss === null && !r.imgs && !shelf.imgs && r.title.includes('<img') && r.text.includes('<script>');
        return ok ? `title shown as "${r.title.slice(0, 40)}…", no script ran` : `xss=${r.xss}/${shelf.xss} imgs=${r.imgs}/${shelf.imgs} title=${r.title}`;
      }],
      ['the shelf shows progress and audio size', async (p) => {
        const id = idOf(PRIDE);
        const card = p.locator(`.book[data-id="${id}"]`);
        if (!(await card.count())) return 'the listener did not run: skipped';
        const meta = await card.locator('.meta').innerText();
        return /[1-9][\d.]*% read/.test(meta) && /audio [\d.]+ MB/.test(meta) ? meta : false;
      }],
      ['delete a book\'s audio', async (p) => {
        const id = idOf(PRIDE);
        const btn = p.locator(`[data-del-audio="${id}"]`);
        if (!(await btn.count())) return 'no audio to delete: skipped';
        await btn.click();
        await toastHas(p, 'Audio deleted');
        const mb = (await api(app, 'GET', `/api/books/${id}`)).json.audio_mb;
        return mb === 0 ? 'audio 0 MB; text, place and voices kept' : false;
      }],
      ['remove a book (the PDF on disk is kept)', async (p) => {
        const id = idOf('markup.pdf');
        await p.click(`[data-remove="${id}"]`);
        await p.waitForFunction((i) => !document.querySelector(`.book[data-id="${i}"]`), id, { timeout: 10_000 });
        const gone = (await api(app, 'GET', `/api/books/${id}`)).status === 404;
        return gone && existsSync(join(DATA, 'markup.pdf')) ? 'removed; the PDF file is untouched' : false;
      }],
      ['the library with books', async () => snap(t, 'library with books')],
    ]);
    await t.ctx.close();
  }

  // ---- 6. desktop icon: a PDF dropped on Voz.app while the window is open -------------------
  if (ONLY.has('desktop')) {
    const t = await persona('desktop');
    await t.go('/');   // a window just opened by the icon is on the splash
    await wf(t, 'a PDF dropped on the Desktop icon', ['app', 'library'], [
      ['the second launch hands the file to the open window, past the splash', async (p) => {
        await p.waitForSelector('#splash', { state: 'visible' });
        // What app.py does on a second launch: POST the path, no browser, no Origin.
        const r = await api(app, 'POST', '/api/open-path', { path: join(DATA, 'outline.pdf') });
        if (r.status !== 200) return `open-path ${r.status}`;
        // S is the page's top-level const (not a window property)
        await p.waitForFunction((id) => typeof S !== 'undefined' && S.book?.id === id, r.json.id, { timeout: 20_000 });
        if (await p.isVisible('#splash')) return 'the book opened but the splash still covers it';
        return `the window opened ${await p.locator('#top-title').innerText()}`;
      }],
      ['bookmarks become the chapters', async (p) => {
        const titles = await p.locator('#chapters button').evaluateAll((bs) => bs.map((b) => b.innerText.trim()));
        return titles.length === 5 && titles[0].startsWith('Chapter 1') ? titles.join(' | ') : false;
      }],
      ['a PDF dropped on the splash opens straight away', async (p) => {
        await p.reload();
        await p.waitForSelector('#splash', { state: 'visible' });
        await dropFile(p, 'small.pdf');
        await waitReader(p);
        return (await p.isVisible('#splash')) ? false : `opened ${await p.locator('#top-title').innerText()}`;
      }],
      ['the window is brought forward', async () => {
        const r = await api(app, 'POST', '/api/show', {});
        return r.status === 200 ? `show: ${JSON.stringify(r.json)} (no window in a test server)` : false;
      }],
    ]);
    await t.ctx.close();
  }

  // ---- 7. security: another website, odd input, the api directly ----------------------------------------
  if (ONLY.has('security')) {
    await A.securityBaseline({ base: app.base, paths: ['/', '/api/books'], endpoints: [], anon: null, member: null });
    const F = A.finding;
    // Another website open in the same Mac's browser.
    const evil = await api(app, 'POST', '/api/open-path', { path: join(DATA, 'cross-site.pdf') }, { origin: 'https://evil.example' });
    F('cross-site', 'a request from another website (Origin) is refused', evil.status === 403, `POST /api/open-path with Origin https://evil.example → ${evil.status}`);
    if (evil.status === 200) await api(app, 'DELETE', `/api/books/${evil.json.id}`);
    const rebind = await raw(app, { path: '/api/settings', headers: { host: `evil.example:${app.port}` } });
    F('cross-site', 'a request for another host name (DNS rebinding) is refused', [400, 403, 421].includes(rebind.status), `GET /api/settings with Host evil.example → ${rebind.status}`);
    {
      const t = await persona('other-website');
      const before = (await api(app, 'GET', `/api/books/${SMALL}/export`)).json.state;
      await t.page.goto(`${app.aiBase}/evil?target=${encodeURIComponent(app.base)}&path=${encodeURIComponent(join(DATA, 'cross-site.pdf'))}&book=${SMALL}`);
      const out = await t.page.evaluate(() => window.__done);
      await t.page.waitForTimeout(2500);
      const imported = (await api(app, 'GET', `/api/books/${idOf('cross-site.pdf')}`)).status === 200;
      const ex = (await api(app, 'GET', `/api/books/${SMALL}/export`)).json.state;
      F('cross-site', 'a page on another website cannot make the reader import a file from disk', !imported, imported ? 'cross-site.pdf was imported by a no-cors POST from another origin' : '');
      F('cross-site', 'a page on another website cannot start an export', !(ex === 'rendering' && before !== 'rendering'), `export state ${before} → ${ex}`);
      F('cross-site', 'a page on another website cannot read the library', out.read === 'blocked', `read: ${out.read}`);
      if (imported) await api(app, 'DELETE', `/api/books/${idOf('cross-site.pdf')}`);
      await api(app, 'DELETE', `/api/books/${SMALL}/export`);
      await t.ctx.close();
    }
    // Error bodies and odd input: a 4xx with a JSON reason, never a 500.
    const check4xx = async (label, method, path, body) => {
      const r = await api(app, method, path, body);
      F('input', label, r.status >= 400 && r.status < 500 && !!r.json, `${method} ${path} → ${r.status} ${r.text.slice(0, 80)}`);
    };
    await check4xx('malformed JSON', 'PUT', `/api/books/${SMALL}/progress`, '{"chapter": 1,');
    await check4xx('an unknown api address', 'GET', '/api/nope');
    await check4xx('a chapter that is not a number (focus)', 'POST', `/api/books/${SMALL}/focus`, { chapter: 'x' });
    await check4xx('a chapter that does not exist (export)', 'POST', `/api/books/${SMALL}/export`, { chapters: [999] });
    await check4xx('a negative chapter (export)', 'POST', `/api/books/${SMALL}/export`, { chapters: [-1] });
    await check4xx('characters that are not a list of changes (cast)', 'PUT', `/api/books/${SMALL}/cast`, { characters: 'x' });
    await check4xx('a chapter that is not a number (AI cast)', 'POST', `/api/books/${SMALL}/cast/ai`, { chapter: 'x' });
    await check4xx('a progress chapter that is not a number', 'PUT', `/api/books/${SMALL}/progress`, { chapter: 'abc', block: 0 });
    const lib = await api(app, 'GET', '/api/books');
    F('input', 'the library still lists after odd progress was sent', lib.status === 200, `GET /api/books → ${lib.status}`);
    await check4xx('an empty AI model name', 'PUT', '/api/settings', { ai_model: '' });
    await check4xx('a setting of the wrong type', 'PUT', '/api/settings', { auto_ai: 'yes' });
    await check4xx('an AI engine that does not exist', 'PUT', '/api/settings', { ai_engine: 'nope' });
    await check4xx('a server address that is not http(s) (file://)', 'PUT', '/api/settings', { ai: { 'ollama-local': { base_url: 'file:///etc/passwd' } } });
    await check4xx('a CLI path that is some other program (/bin/sh)', 'PUT', '/api/settings', { ai: { 'codex-cli': { path: '/bin/sh' } } });
    await check4xx('a model name with shell characters', 'PUT', '/api/settings', { ai: { 'ollama-local': { model: 'x; rm -rf ~' } } });
    const st = (await api(app, 'GET', '/api/settings')).json;
    const shOk = !JSON.stringify(st).includes('/bin/sh') && !JSON.stringify(st).includes('file://');
    F('input', 'settings keep a usable model, engine and true/false switch', !!cloudOf(st).model && !!st.ai_engine && typeof st.auto_ai === 'boolean' && shOk, JSON.stringify({ model: cloudOf(st).model, ai_engine: st.ai_engine, auto_ai: st.auto_ai }));
    const det = await api(app, 'GET', '/api/ai/detect', undefined, { origin: 'https://evil.example' });
    F('cross-site', 'another website cannot ask what AI is installed', det.status === 403, `GET /api/ai/detect with Origin evil.example → ${det.status}`);
    const tst = await api(app, 'POST', '/api/settings/test', { ai_engine: 'codex-cli' }, { origin: 'https://evil.example' });
    F('cross-site', 'another website cannot make Voz run a CLI', tst.status === 403, `POST /api/settings/test with Origin evil.example → ${tst.status}`);
    // Ids and paths.
    for (const path of ['/api/books/..%2F..%2Fsettings', '/api/books/0123456789abcdef', '/api/books/../../settings.json', `/api/books/${SMALL}/chapters/999`, `/api/books/${SMALL}/audio/0/9999`, '/api/voices/..%2F..%2Fetc/preview', '/web/../server.py']) {
      const r = await api(app, 'GET', path);
      F('ids', `GET ${path} reaches nothing`, r.status === 404 || r.status === 400, `${r.status}`);
    }
    // Uploads.
    const fd = new FormData();
    fd.append('file', new Blob(['plain text']), 'fake.pdf');
    const up = await fetch(app.base + '/api/books', { method: 'POST', body: fd });
    F('upload', 'a non-PDF with a .pdf name is refused', up.status === 400, `${up.status}`);
    const big = await raw(app, { method: 'POST', path: '/api/books', headers: { 'content-type': 'multipart/form-data; boundary=x', 'content-length': String(3 * 1024 ** 3) }, body: '--x\r\n', end: false, timeout: 4000 });
    F('upload', 'an upload over 1 GB is refused before it is stored', big.status === 413, `claimed 3 GB → ${big.status}`);
    // The AI key.
    await api(app, 'PUT', '/api/settings', { ollama_key: 'walk-secret-key-5678' });
    const s2 = await api(app, 'GET', '/api/settings');
    F('secrets', 'the AI key is never sent back whole', !s2.text.includes('walk-secret-key-5678'), cloudOf(s2.json).key_hint);
    const mode = (statSync(join(app.home, 'settings.json')).mode & 0o777).toString(8);
    F('secrets', 'settings.json is readable only by its owner', mode === '600', mode);
    // The server listens on this computer only.
    F('network', 'the server listens on 127.0.0.1 only', !/0\.0\.0\.0|host="(?!127\.0\.0\.1)/.test(readFileSync(join(ROOT, 'app.py'), 'utf8')), 'app.py binds 127.0.0.1');
  }
} finally {
  await browser.close();
  app.stop();
}

const coverage = A.coverage(ENDPOINTS);
const summary = A.finish({ coverage });
if (RECORDS && existsSync(RECORDS) && ONLY.size === ALL.length) updateLedger(LEDGER, { modules: MODULES, coverage, workflows: A.report.workflows, summary });
process.exit(0);
