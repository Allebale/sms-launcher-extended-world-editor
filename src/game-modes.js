'use strict';

// Online: game modes for a game you host (Shine race, zombie survival, tag...), chosen on the Online page. The Party
// Modes mod plays them: it is downloaded the first time one is chosen, switched on, and told which through
// SMS_PARTY_MODE. Only the host needs it; players who join with it see more (zombies, the ice rink).
const nativeMods = require('./native-mods');

const MOD = { id: 'party-modes', name: 'Party Modes', repository: 'Allebale/mp-modes', api: '1.8' };
const MODES = ['shine-race', 'zombies', 'tag', 'hide-and-seek', 'water-battle', 'ice-hockey', 'all'];

function parse(value) { return MODES.includes(value) ? value : ''; }

// The game told which mode, the mod there and on. `present`: the mod's in one of the game's mod folders already.
async function prepare(mode, { userData, api, present, fetch, log = () => {}, wait }) {
  mode = parse(mode);
  if (!mode) return {};
  const problem = nativeMods.unavailable(api, MOD.api);
  if (problem) throw new Error(`Game modes: ${problem}`);
  if (!present) {
    let done;
    try { done = await nativeMods.download(userData, MOD, fetch, { api, wait }); }
    catch (error) { throw new Error(`The game modes could not be downloaded: ${error.message} Choose No game mode to host without one.`); }
    log(`Installed ${MOD.name} ${done.version} for the game modes.`);
  }
  if (!nativeMods.isEnabled(MOD.id)) nativeMods.setEnabled(MOD.id, true);
  return { SMS_PARTY_MODE: mode };
}

module.exports = { MOD, MODES, parse, prepare };
