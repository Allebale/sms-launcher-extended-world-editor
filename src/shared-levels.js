'use strict';

// Custom levels to download (Settings, Levels): the levels in levels.json at the top of this
// repository, each a GitHub repository whose newest release has the level's World editor file
// (<id>.smsworld; one repository may hold many levels, each release with all of them). The file holds only what the level's maker made (their edits, models and
// pictures), never the game's own files: the launcher builds the level from the player's own disc
// and installs it in its levels folder, as the World editor's Export, Custom level (install) does.
// Packaged launchers read levels.json from main on GitHub; src/levels.json is the copy built in.

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const BUILT_IN = require('./levels.json');
const { retrying, httpError } = require('./retry');
const { newer } = require('./native-mods');

const MAX_SIZE = 256 << 20; // a level file with its models and pictures: far beyond is not one
const ID = /^[a-z0-9][a-z0-9-]{0,63}$/;
const REPOSITORY = /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/;
const VERSION = /^\d+\.\d+\.\d+$/;
const MAX_LEVELS = 200;

function catalogUrl(env = process.env) {
  return env.SMS_LEVELS_CATALOG_URL || 'https://raw.githubusercontent.com/Allebale/sms-launcher-extended-world-editor/main/levels.json';
}

const text = (value, max) => typeof value === 'string' ? value.replace(/[\r\n]+/g, ' ').trim().slice(0, max) : '';

// Untrusted JSON -> the levels a launcher of version `launcher` can offer (minLauncher as mods.json's).
function normalizeCatalog(data, launcher) {
  const check = launcher !== undefined;
  launcher = String(launcher || '').split(/[-+]/)[0];
  const seen = new Set(), entries = [];
  for (const entry of Array.isArray(data) ? data : []) {
    if (!entry || typeof entry !== 'object' || !ID.test(entry.id) || seen.has(entry.id) || !REPOSITORY.test(entry.repository)) continue;
    if (entry.minLauncher !== undefined && (!VERSION.test(entry.minLauncher) || (check && (!VERSION.test(launcher) || newer(entry.minLauncher, launcher))))) continue;
    seen.add(entry.id);
    // its picture: a PNG in its repository (pictures/<id>.png unless the entry names another)
    const picture = typeof entry.picture === 'string' && /^[A-Za-z0-9._/-]{1,200}\.png$/i.test(entry.picture) && !entry.picture.split('/').includes('..') ? entry.picture : `pictures/${entry.id}.png`;
    entries.push({ id: entry.id, name: text(entry.name, 60) || entry.id, author: text(entry.author, 40), description: text(entry.description, 400), repository: entry.repository, picture });
    if (entries.length >= MAX_LEVELS) break;
  }
  return entries;
}

let current = normalizeCatalog(BUILT_IN);
function catalog() { return current.map(entry => ({ ...entry })); }

// The published list (levels.json on main), offered from then on; the last one read stays when
// GitHub can't be reached, and the built-in one's levels it doesn't have are kept.
async function refreshCatalog(fetch, { launcher, url = catalogUrl() } = {}) {
  const response = await fetch(url, { cache: 'no-cache', signal: AbortSignal.timeout(8000) });
  if (!response.ok) throw new Error(`GitHub did not send the level list (${response.status}).`);
  const data = await response.json();
  if (!Array.isArray(data)) throw new Error('GitHub sent a level list the launcher cannot read.');
  const published = normalizeCatalog(data, launcher), ids = new Set(published.map(entry => entry.id));
  current = published.concat(normalizeCatalog(BUILT_IN).filter(entry => !ids.has(entry.id)));
  return catalog();
}

// A level's newest release: its tag and the .smsworld file to download.
async function latestRelease(entry, fetch, { wait } = {}) {
  const release = await retrying(async () => {
    const response = await fetch(`https://api.github.com/repos/${entry.repository}/releases/latest`,
      { headers: { Accept: 'application/vnd.github+json' }, cache: 'no-store', signal: AbortSignal.timeout(15000) });
    if (response.status === 404) throw httpError(`${entry.name} has no release yet.`, 404);
    if (!response.ok) throw httpError(`GitHub did not answer about ${entry.name} (${response.status}).`, response.status);
    return response.json();
  }, { wait });
  // <id>.smsworld (or <id>-<anything>.smsworld); a repository of one level may name it as it likes, but
  // one of many levels (one repository for a maker's levels, each release with all of them) must not
  // (or a level patch, <id>.smslevel: a level made as whole stage archives, built from the player's disc: level-patch.js)
  const files = (release.assets || []).filter(asset => /\.smsworld$/i.test(asset.name));
  if (!files.length) files.push(...(release.assets || []).filter(asset => /\.smslevel$/i.test(asset.name)));
  const lower = name => name.toLowerCase();
  const asset = files.find(item => lower(item.name) === `${entry.id}.smsworld` || lower(item.name) === `${entry.id}.smslevel`) || files.find(item => lower(item.name).startsWith(`${entry.id}-`))
    || (files.length === 1 ? files[0] : null);
  if (!asset) throw new Error(`${entry.name}'s newest release has no level file named ${entry.id}.smsworld.`);
  return { tag: release.tag_name, version: String(release.tag_name || '').replace(/^v/i, ''), url: asset.browser_download_url, asset: asset.name, size: asset.size };
}

// The level file itself, as JSON.
async function downloadFile(entry, release, fetch, { wait } = {}) {
  if (release.size > MAX_SIZE) throw new Error(`${entry.name}'s download is too large to be a level.`);
  const data = await retrying(async () => {
    const response = await fetch(release.url, { cache: 'no-store', signal: AbortSignal.timeout(120000) });
    if (!response.ok) throw httpError(`Could not download ${entry.name} (${response.status}).`, response.status);
    return Buffer.from(await response.arrayBuffer());
  }, { wait });
  if (data.length > MAX_SIZE) throw new Error(`${entry.name}'s download is too large to be a level.`);
  try { return JSON.parse(data.toString('utf8')); } catch (_) { throw new Error(`${entry.name}'s download is not a level file.`); }
}

// Installs a level: `write(dir)` builds it into a new folder, which then takes the place of the
// installed one all at once (a failed build leaves the old one), with which release it is.
function install(levelsDir, id, release, write) {
  if (!ID.test(id)) throw new Error('That is not a level.');
  fs.mkdirSync(levelsDir, { recursive: true });
  const target = path.join(levelsDir, id), staging = path.join(levelsDir, `.staging-${id}-${crypto.randomUUID()}`), old = `${target}.old-${crypto.randomUUID()}`;
  try {
    write(staging);
    fs.writeFileSync(path.join(staging, '.release.json'), JSON.stringify({ tag: release.tag || '', asset: release.asset || '', installedAt: new Date().toISOString() }, null, 2));
    if (fs.existsSync(target)) fs.renameSync(target, old);
    fs.renameSync(staging, target);
    fs.rmSync(old, { recursive: true, force: true });
    return target;
  } catch (error) {
    fs.rmSync(staging, { recursive: true, force: true });
    if (!fs.existsSync(target) && fs.existsSync(old)) fs.renameSync(old, target);
    throw error;
  }
}

function readIni(file) {
  const out = {};
  try {
    for (const line of fs.readFileSync(file, 'utf8').split(/\r?\n/)) {
      const at = line.indexOf('=');
      if (at > 0 && !/^[#;]/.test(line)) out[line.slice(0, at).trim()] = line.slice(at + 1).trim();
    }
  } catch (_) { /* none */ }
  return out;
}

// The levels installed: every folder in the levels folder with a stage0.szs (downloaded ones and
// the player's own exports), with its level.ini and which release it came from.
function installed(levelsDir) {
  let names = [];
  try { names = fs.readdirSync(levelsDir, { withFileTypes: true }).filter(e => e.isDirectory() && !e.name.startsWith('.') && !e.name.includes('.old-')).map(e => e.name); } catch (_) { return []; }
  return names.filter(name => fs.existsSync(path.join(levelsDir, name, 'stage0.szs'))).map(name => {
    const ini = readIni(path.join(levelsDir, name, 'level.ini'));
    let release = null;
    try { release = JSON.parse(fs.readFileSync(path.join(levelsDir, name, '.release.json'), 'utf8')); } catch (_) { release = null; }
    return { id: name, name: ini.name || name, author: ini.author || '', description: ini.description || '', version: release ? String(release.tag || '').replace(/^v/i, '') : '', downloaded: Boolean(release) };
  });
}

function remove(levelsDir, id) {
  if (!ID.test(id)) throw new Error('That is not a level.');
  fs.rmSync(path.join(levelsDir, id), { recursive: true, force: true });
}

// What the Levels page shows: the levels offered, and any other installed (the player's own).
function list(levelsDir) {
  const present = installed(levelsDir);
  const rows = catalog().map(entry => ({ ...entry, installed: present.find(level => level.id === entry.id) || null }));
  for (const level of present) if (!rows.some(row => row.id === level.id)) rows.push({ id: level.id, name: level.name, author: level.author, description: level.description, repository: '', installed: level });
  return { folder: levelsDir, levels: rows };
}

// A level's picture for the Levels page, as a data URL (the page shows no pictures from the web): the
// installed level's own (picture.png in its folder), else its repository's, downloaded once and kept.
async function picture(levelsDir, cacheDir, id, fetch) {
  if (!ID.test(id)) return null;
  const own = path.join(levelsDir, id, 'picture.png');
  const asData = file => `data:image/png;base64,${fs.readFileSync(file).toString('base64')}`;
  if (fs.existsSync(own)) return asData(own);
  const entry = current.find(item => item.id === id);
  if (!entry) return null;
  const cached = path.join(cacheDir, `${id}.png`);
  if (fs.existsSync(cached) && Date.now() - fs.statSync(cached).mtimeMs < 24 * 3600 * 1000) return asData(cached);
  try {
    const response = await fetch(`https://raw.githubusercontent.com/${entry.repository}/HEAD/${entry.picture}`, { cache: 'no-cache', signal: AbortSignal.timeout(15000) });
    if (!response.ok) return fs.existsSync(cached) ? asData(cached) : null;
    const data = Buffer.from(await response.arrayBuffer());
    if (data.length > (4 << 20) || data.readUInt32BE(0) !== 0x89504e47) return null; // a PNG, not too large
    fs.mkdirSync(cacheDir, { recursive: true });
    fs.writeFileSync(cached, data);
    return asData(cached);
  } catch (_) { return fs.existsSync(cached) ? asData(cached) : null; }
}

function pageUrl(id) {
  const entry = current.find(item => item.id === id);
  return entry ? `https://github.com/${entry.repository}` : null;
}

module.exports = { catalogUrl, normalizeCatalog, catalog, refreshCatalog, latestRelease, downloadFile, install, installed, remove, list, picture, pageUrl, newer };
