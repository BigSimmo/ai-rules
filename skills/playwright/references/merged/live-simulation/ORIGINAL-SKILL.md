---
name: live-simulation
description: >-
  Perform advanced real-time frontend simulation testing and visual appraisal using Chrome DevTools MCP.
  Simulates genuine human motor and cognitive behaviors (clicking, typing, form filling, logins, toggles, animations),
  tests responsive viewports, evaluates clinical safety/ISMP rules, and audits screenshots against real-life design principles.
---

# Live Frontend Simulation & Visual Appraisal Skill

## Overview
This skill executes live, human-like browser simulation testing against web applications using Chrome DevTools MCP tools (`navigate_page`, `resize_page`, `click`, `fill`, `type_text`, `hover`, `press_key`, `take_screenshot`, `take_snapshot`, `evaluate_script`, `list_console_messages`, `list_network_requests`).

---

## Interactive Launch Workflow

Whenever this skill is activated, you MUST start by prompting the user for their desired **Mode** and **Scope**:

### Step 1: Ask the User for Mode and Scope

Output a clear, warm message asking:

1. **What Simulation Mode would you like to run?**
   - **`smoke`** (~60s, 1 Agent): Fast sanity check — route boot, standard login, zero console exceptions, and pre-flight DOM checks.
   - **`clinical`** (~2m, 2 Agents): Patient safety & privacy — ISMP dose formatting (`.5` -> `0.5`), PHI leaks in URLs/storage, bfcache logout protection, print stylesheets, and ADHD task resumption.
   - **`visual`** (~2m, 2 Agents): Design & responsive polish — 390px mobile, landscape flip, iOS auto-zoom font sizes, Dark Mode contrast, CLS = 0, Gestalt spacing, and copy typos.
   - **`chaos`** (~3m, 2 Agents): State & concurrency stress — 5x rage-clicks, search race conditions, Slow 3G/offline resilience, hostile input fuzzing, and dirty-form data loss.
   - **`full`** (~4m, 5 Agents): Comprehensive release audit — all 35 real-world scenarios executed in parallel across the entire repository.

2. **What Scope would you like to test?**
   - **Whole Repository**: Crawl all routes (`app/**/page.tsx`, `pages/**`), unroll all tabs and modal dialogs, and test 100% of screens.
   - **Specific URL / Specific Pages**: (e.g. `http://localhost:3000` or specific routes like `/login`, `/patients`).

---

## Execution Procedure (After User Responds)

### Step 2: Screen & Route Discovery
- **If Whole Repository**:
  1. Inspect the repository filesystem: `glob("app/**/page.{tsx,jsx,js}")` or `pages/**/*.{tsx,jsx,js}`.
  2. Bind dynamic route parameters (`[id]` -> mock fixtures like `/patients/demo-1`).
  3. Discover in-page sub-screens: tabs (`role="tab"`) and dialogs (`aria-haspopup="dialog"`).
  4. Generate the full screen manifest.
- **If Specific URL**:
  1. Navigate to the target address using `navigate_page`.

### Step 3: Run the Unified Pre-Flight Script
Inject [`scripts/preflight.js`](./scripts/preflight.js) via `evaluate_script` once per route to sweep:
- Touch targets < 44px
- Inputs with font size < 16px (iOS 125% auto-zoom trap)
- Missing ARIA labels on icon buttons
- Reverse tabnabbing on `target="_blank"`
- Missing `safe-area-inset-bottom` on fixed docks
- Leaked tokens or plain-text PHI in `localStorage`
- ISMP naked decimals (`.5`) or trailing zeros (`5.0`)

### Step 4: Execute Scenario Tests According to Selected Mode
- Use genuine browser pointer events (`click`) for all interactive elements to hit the real React synthetic event tree.
- Use `take_snapshot` (Accessibility Tree) for compact semantic navigation.
- If an assertion fails, capture a tight 200x150px cropped visual patch around the defect rather than an expensive full-page screenshot.
- Refer to [`references/scenarios.md`](./references/scenarios.md) for detailed test logic across all 35 scenarios.

### Step 5: Deliver the Appraisal Report
Synthesize all findings into the standard report format:
1. Executive Summary & Experience Score (1-10)
2. Repository Coverage Proof Matrix (every file/screen with Pass/Fail status)
3. Severity Classification Matrix (P0 Blocker, P1 Broken Wiring/Hardware, P2 Visual/Design, P3 Copy/Polish)
4. Evidence Log with cropped visual patches and concrete code fixes
5. Telemetry Log (Console errors, slow network requests, memory observations)
