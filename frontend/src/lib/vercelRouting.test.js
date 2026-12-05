import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const config = readFileSync(new URL('../../../vercel.ts', import.meta.url), 'utf8');

function spaFallbackSource() {
  const match = config.match(/"source":\s*"([^"]+)",\s*"destination":\s*"\/index\.html"/);
  assert.ok(match, 'SPA fallback rewrite must exist');
  return match[1];
}

test('SPA fallback never rewrites Vercel platform paths to index.html', () => {
  const pattern = new RegExp(`^${spaFallbackSource()}$`);
  for (const path of ['/', '/history', '/sentinel/asset/abc', '/account']) assert.match(path, pattern);
  for (const path of ['/_vercel/insights/script.js', '/_vercel/insights/view', '/_vercel/speed-insights/script.js']) {
    assert.doesNotMatch(path, pattern);
  }
});

test('API and health rewrites still precede the SPA fallback', () => {
  const api = config.indexOf('"/api/(.*)"');
  const health = config.indexOf('"source": "/health"');
  const fallback = config.indexOf(spaFallbackSource());
  assert.ok(api > -1 && health > -1 && api < fallback && health < fallback);
});
