// Re-export the canonical patient filter. Do not copy or edit the filter here.
// ai-rules keeps this folder at the repo root, beside ../patient-filter.mjs.
// A vendored copy must keep that same parent layout (root, vendor/, or
// src/vendor/), or import the already vendored patient-filter.mjs directly.
// ESTOP and bearer helpers do not need this re-export.
export * from '../patient-filter.mjs';
