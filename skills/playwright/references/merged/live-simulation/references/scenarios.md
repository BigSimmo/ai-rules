# 35 Real-World Simulation Stress Scenarios Reference

| # | Category | Scenario Name | Test Target |
|---|---|---|---|
| **01** | Auth Boundary | Session Expiry Mid-Task | Re-auth modal preserves form input on 401 |
| **02** | Multi-Tab | Multi-Tab Logout Desync | Tab B immediately redirects after Tab A logs out |
| **03** | Forms | Credential Autofill Style & Honeypots | `:autofill` colors & honeypot emptiness |
| **04** | Auth | 6-Digit OTP / Split Inputs | Full paste & backspace focus retreat |
| **05** | Viewport | Mobile 390px & Landscape (844x390) | Zero content overlap on orientation flip |
| **06** | Sensory | OS Text Zoom (150% - 200%) | Multi-line wrap without clipping buttons |
| **07** | Motor | Touch Target Ergonomics & Sticky Hover | Touch targets >=44px, hover dismisses |
| **08** | Data | File Upload Bounds (0B, 50MB, .exe.pdf) | Client validation without 500 crashes |
| **09** | Security | Rich-Text Word/Excel Paste | Clean HTML sanitization without mXSS |
| **10** | Flow | Download Link & Export Stability | Download initiates without navigating away |
| **11** | State | Background Sleep Tab Wake | Re-validates data upon `visibilitychange` |
| **12** | Temporal | Timezone Crossing | Consistent local calendar display |
| **13** | Safety | Dirty Form Destruction Guard | `beforeunload` dialog halts accidental data loss |
| **14** | State | Multi-Step Wizard Back/Forward | Step 2 data persists after navigating back to 1 |
| **15** | UI | Nested Confirmation Dialogs | Dismissing confirm leaves parent modal open |
| **16** | Layout | Modal Scroll Bleed | Background body scroll locked (`overflow: hidden`) |
| **17** | Layout | Z-Index Layering & Sticky Nav | Tooltips/popovers render above sticky nav |
| **18** | Chaos | 5x Rage-Clicking Bursts | Button disables on click 1; no duplicate POST |
| **19** | Chaos | Search Filter Race Conditions | Stale queries aborted via `AbortController` |
| **20** | Fuzzing | Extreme 300+ Char Strings | `overflow-wrap: break-word` prevents blowout |
| **21** | Sensory | Color-Blind Badge Legibility | Badges use text/icons, never color alone |
| **22** | Sensory | Vestibular Motion Safety | `prefers-reduced-motion` silences animations |
| **23** | Safety | Irreversible Deletions | 2-step confirmation or active typing guard |
| **24** | Clinical | Patient Context Isolation | Notes do not bleed across patient records |
| **25** | Perf | Long-Session Heap Memory Growth | DOM nodes and heap stable across 20 routes |
| **26** | Security | Reverse Tabnabbing | `a[target="_blank"]` enforces `noopener` |
| **27** | Security | Clickjacking & Invisible Masks | `document.elementFromPoint` matches button |
| **28** | Security | Secret Exfiltration in Logs/Storage | No plain JWTs or PHI in console or storage |
| **29** | Security | DOM Mutation XSS & SVG Uploads | Zero code execution from rich text or SVGs |
| **30** | Auth | Multi-Tab Token Renewal Stampede | `navigator.locks` deduplicates token refresh |
| **31** | Physics | iOS 125% Auto-Zoom Input Trap | All input font sizes >= 16px |
| **32** | Physics | Elastic Bounce Scroll Bleed on iOS | `overscroll-behavior: contain` + fixed body |
| **33** | Physics | GPU VRAM Blur Budget (Jetsam OOM) | Estimated VRAM for blur layers < 30MB |
| **34** | Resilience | Offline Storage Quota Limits | Graceful fallback when storage is full |
| **35** | Clinical | ISMP Medication Decimal Safety | Leading zero inserted (`0.5`), trailing stripped |
