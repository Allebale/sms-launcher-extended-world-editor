'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const levels = require('../src/shared-levels');

test('the level list keeps only levels it can offer', () => {
  const list = levels.normalizeCatalog([
    { id: 'christmas-mountain', name: 'Christmas Mountain', author: 'Allebale', repository: 'Allebale/christmas-mountain', description: 'Snow\nand Santa' },
    { id: 'christmas-mountain', name: 'Again', repository: 'a/b' },
    { id: '../up', repository: 'a/b' },
    { id: 'no-repo' },
    { id: 'newer', repository: 'a/b', minLauncher: '9.0.0' },
  ], '1.2.0');
  assert.deepEqual(list.map(l => l.id), ['christmas-mountain']);
  assert.equal(list[0].description, 'Snow and Santa');
});

test('installed levels, the downloaded and the player\'s own, and a failed install keeps the old one', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'levels-'));
  levels.install(dir, 'snow', { tag: 'v1.0.0' }, out => { fs.mkdirSync(out); fs.writeFileSync(path.join(out, 'stage0.szs'), 'x'); fs.writeFileSync(path.join(out, 'level.ini'), 'name = Snow\nauthor = Me\n'); });
  fs.mkdirSync(path.join(dir, 'mine')); fs.writeFileSync(path.join(dir, 'mine', 'stage0.szs'), 'x');
  assert.throws(() => levels.install(dir, 'snow', { tag: 'v2.0.0' }, () => { throw new Error('no disc'); }), /no disc/);
  const list = levels.installed(dir).sort((a, b) => a.id.localeCompare(b.id));
  assert.deepEqual(list.map(l => [l.id, l.name, l.version, l.downloaded]), [['mine', 'mine', '', false], ['snow', 'Snow', '1.0.0', true]]);
  levels.remove(dir, 'snow');
  assert.deepEqual(levels.installed(dir).map(l => l.id), ['mine']);
  assert.throws(() => levels.remove(dir, '..'), /not a level/);
});
