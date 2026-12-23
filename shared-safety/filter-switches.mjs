// Re-export the filter switch reader. Do not copy or edit the reader here.
// The reader lives in the canonical ../patient-filter.mjs, with no import, so every
// copy of that file keeps loading on its own (pc-monitor, vendored copies, Workers).
// Like ./patient-filter.mjs, a vendored copy of this folder must sit beside
// patient-filter.mjs and sensitive-patterns.json.
// Defaults: shared filter switch spec (23 Dec 2026). mail_wa_health_draft_only and
// outbound_secret_filter are hard lines and always read true.
export {
  DEFAULT_SWITCHES,
  HARDLINE_SWITCHES,
  SWITCH_CACHE_MAX_MS,
  clearSwitchesCache,
  defaultSwitchesPath,
  isFilterEnabled,
  isHardlineSwitch,
  normalizeSwitches,
  readSwitches,
} from '../patient-filter.mjs';
