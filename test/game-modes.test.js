'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const gameModes = require('../src/game-modes');
const nativeMods = require('../src/native-mods');

test('only the known game modes are taken', () => {
  assert.strictEqual(gameModes.parse('tag'), 'tag');
  for (const value of ['', undefined, null, 'golf', 3]) assert.strictEqual(gameModes.parse(value), '');
});

test('the Online page offers every mode, by the names the mod knows', () => {
  const html = fs.readFileSync(path.join(__dirname, '../src/index.html'), 'utf8');
  const select = /<select id="mp-game-mode">(.*?)<\/select>/s.exec(html)[1];
  assert.deepStrictEqual([...select.matchAll(/value="([^"]*)"/g)].map(match => match[1]), ['', ...gameModes.MODES]);
});

test('a mode chosen switches the mod on and tells the game; none asks nothing', async () => {
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'modes-')), before = process.env.SMS_NATIVE_MODS_DATA;
  process.env.SMS_NATIVE_MODS_DATA = data;
  try {
    const none = () => { throw new Error('no download'); };
    assert.deepStrictEqual(await gameModes.prepare('', { fetch: none }), {});
    nativeMods.setEnabled('party-modes', false);
    const env = await gameModes.prepare('zombies', { userData: data, api: { major: 1, minor: 9 }, present: true, fetch: none });
    assert.deepStrictEqual(env, { SMS_PARTY_MODE: 'zombies' });
    assert.ok(nativeMods.isEnabled('party-modes'));
  } finally {
    if (before === undefined) delete process.env.SMS_NATIVE_MODS_DATA; else process.env.SMS_NATIVE_MODS_DATA = before;
    fs.rmSync(data, { recursive: true, force: true });
  }
});

test('a mod with no release, or a game too old, is said plainly', async () => {
  const fetch = async () => ({ ok: false, status: 404 });
  await assert.rejects(gameModes.prepare('tag', { userData: os.tmpdir(), api: { major: 1, minor: 9 }, present: false, fetch, wait: async () => {} }),
    /could not be downloaded.*No game mode/s);
  await assert.rejects(gameModes.prepare('tag', { api: { major: 1, minor: 4 }, present: false, fetch }), /Needs a newer game/);
});
