// Layout audit: is any text or number clipped, overflowing or forcing horizontal scroll?  Also lists visible
// English-only words so UI language can be reviewed. Usage: node scripts/layout_audit.mjs <out.json>
// Env: BASE (default http://127.0.0.1:8002), CREDS (default secrets/demo_credentials.json). Loopback only.
import { createRequire } from 'node:module';
import { execSync } from 'node:child_process';
import fs from 'node:fs';
import crypto from 'node:crypto';
const require = createRequire(execSync('npm root -g').toString().trim() + '/');
const { chromium } = require('playwright');
const OUT = process.argv[2] || 'layout_audit.json';
const BASE = process.env.BASE || 'http://127.0.0.1:8002';
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(BASE)) throw new Error('loopback only');
const creds = JSON.parse(fs.readFileSync(process.env.CREDS || 'secrets/demo_credentials.json', 'utf8'));
function totp(b32) { const a = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'; let bits = ''; for (const c of b32) bits += a.indexOf(c).toString(2).padStart(5, '0');
  const key = Buffer.from(bits.match(/.{8}/g).map(b => parseInt(b, 2))); const ctr = Buffer.alloc(8); ctr.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = crypto.createHmac('sha1', key).update(ctr).digest(); const o = h[h.length - 1] & 15; return String(((h.readUInt32BE(o) & 0x7fffffff) % 1e6)).padStart(6, '0'); }
const browser = await chromium.launch();
async function login(user, width) {
  const ctx = await browser.newContext({ viewport: { width, height: 900 } }); const p = await ctx.newPage();
  await p.goto(BASE + '/login'); await p.fill('#id_username', user); await p.fill('#id_password', creds[user].password); await p.click('#main button[type=submit]');
  if (creds[user].totp_secret) { await p.waitForURL('**/login/mfa'); await p.fill('#id_code', totp(creds[user].totp_secret)); await p.click('#main button[type=submit]'); }
  await p.waitForURL(/workspaces|admin/); if (p.url().includes('workspaces')) { await p.click('button:has-text("進入")'); await p.waitForLoadState('load'); }
  return p;
}
const PAGES = {
  analyst_a: ['/summary', '/portfolio', '/portfolio?measure=balance', '/datasets', '/datasets/map', '/analytics/segments?dimension=cohort_quarter&product=PERSONAL_LOAN',
    '/analytics/segments?dimension=income_band', '/analytics/segments?dimension=history_band', '/analytics/vintage?product=PERSONAL_LOAN',
    '/analytics/vintage?product=CREDIT_CARD&mode=current', '/analytics/roll-rate?product=PERSONAL_LOAN', '/analytics/stress?income_shock=20&rate_shock=200',
    '/analytics/quality', '/analytics/sql', '/alerts', '/research', '/methodology', '/reports'],
  auditor_a: ['/security', '/security/audit'],
  admin: ['/admin/accounts'],
};
const CHECK = () => {
  const issues = [];
  const vw = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth > vw + 1) issues.push({ kind: 'page-hscroll', detail: `${document.documentElement.scrollWidth}>${vw}` });
  const desc = el => (el.id ? '#' + el.id : el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.split(' ')[0] : '')) + ' "' + (el.innerText || el.textContent || '').trim().slice(0, 40) + '"';
  for (const el of document.querySelectorAll('main *')) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || el.closest('details:not([open])') && el.tagName !== 'SUMMARY' && !el.closest('summary')) continue;
    const clips = ['hidden', 'clip'].includes(cs.overflowX) || ['hidden', 'clip'].includes(cs.overflowY) || cs.textOverflow === 'ellipsis';
    if (clips && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)) issues.push({ kind: 'clipped', detail: desc(el) });
    if ((el.tagName === 'TD' || el.tagName === 'TH') && el.scrollWidth > el.clientWidth + 1) issues.push({ kind: 'cell-overflow', detail: desc(el) });
    if (['DIV', 'SPAN', 'P', 'A', 'BUTTON', 'LABEL', 'STRONG', 'LI'].includes(el.tagName) && el.children.length === 0 && el.scrollWidth > el.clientWidth + 1 && cs.display !== 'inline')
      issues.push({ kind: 'text-overflow', detail: desc(el) });
  }
  // a table wider than its scroll container is acceptable (horizontal scroll inside the card), but report it so it can be reviewed
  for (const sc of document.querySelectorAll('.scroll')) if (sc.scrollWidth > sc.clientWidth + 1) issues.push({ kind: 'table-hscroll', detail: desc(sc.querySelector('th') || sc) + ` ${sc.scrollWidth}>${sc.clientWidth}` });
  for (const svg of document.querySelectorAll('svg.chart')) {
    const vb = svg.viewBox.baseVal;
    for (const t of svg.querySelectorAll('text')) {
      const b = t.getBBox();
      if (b.x < vb.x - 1 || b.y < vb.y - 1 || b.x + b.width > vb.x + vb.width + 1 || b.y + b.height > vb.y + vb.height + 1)
        issues.push({ kind: 'svg-text-outside', detail: (svg.getAttribute('aria-label') || '') + ' "' + t.textContent.slice(0, 30) + '"' });
    }
    // labels overlapping each other (tick and end labels)
    const boxes = [...svg.querySelectorAll('text.tick, text.endlab, text.legend')].map(t => [t, t.getBBox()]);
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
      const [ta, a] = boxes[i], [tb, b] = boxes[j];
      if (a.x < b.x + b.width - 1 && b.x < a.x + a.width - 1 && a.y < b.y + b.height - 1 && b.y < a.y + a.height - 1)
        issues.push({ kind: 'svg-label-overlap', detail: (svg.getAttribute('aria-label') || '') + ` "${ta.textContent.slice(0, 20)}" × "${tb.textContent.slice(0, 20)}"` });
    }
  }
  const header = document.querySelector('header.top');
  if (vw >= 1280 && header && header.getBoundingClientRect().height > 70) issues.push({ kind: 'header-wrap', detail: `${Math.round(header.getBoundingClientRect().height)}px` });
  const words = {};
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const n = walker.currentNode; const p = n.parentElement;
    if (!p || p.closest('code, pre, script, style, svg title, .formula, footer') || getComputedStyle(p).display === 'none') continue;
    for (const w of n.textContent.match(/[A-Za-z][A-Za-z_]{2,}/g) || []) words[w] = (words[w] || 0) + 1;
  }
  return { issues, words };
};
const report = { base: BASE, widths: [1024, 1280, 1366, 1536], pages: [] };
for (const [user, paths] of Object.entries(PAGES)) {
  const p = await login(user, report.widths[0]);          // one login per account (login throttling is real)
  for (const width of report.widths) {
    await p.setViewportSize({ width, height: 900 });
    for (const path of paths) {
      await p.goto(BASE + path); await p.waitForLoadState('load');
      const r = await p.evaluate(CHECK);
      report.pages.push({ width, user, path, issues: r.issues, words: width === 1280 ? r.words : undefined });
    }
  }
  await p.context().close();
}
await browser.close();
const all = report.pages.flatMap(p => p.issues.map(i => ({ ...i, width: p.width, path: p.path })));
const byKind = all.reduce((m, i) => ((m[i.kind] = (m[i.kind] || 0) + 1), m), {});
report.summary = { issues: all.length, byKind };
fs.writeFileSync(OUT, JSON.stringify(report, null, 1));
console.log(JSON.stringify(report.summary));
