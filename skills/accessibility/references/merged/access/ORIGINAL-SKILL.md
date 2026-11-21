---
name: access
description: Database-specific authorization checklist for authentication, tenancy, grants and RLS; supporting reference for API/security review, not WCAG accessibility.
---

# Database authorization reference

Use the existing [API Review](../../../../api-review/SKILL.md) route and the owning Database/PsychSift repository guidance. This preserved checklist supports that review; it does not select a new workflow, grant live access or apply Database procedures to Ward Flow.

1. Map actor, credential, resource owner, tenancy boundary, route guard, database policy, and service-role use.
2. Test unauthenticated, wrong-owner, non-admin, stale-session, missing-record, and cross-tenant paths.
3. Inspect RLS, grants, security-definer functions, public API keys, and server/client trust boundaries.
4. Run focused local access-model, owner-scope, and private-route tests.
5. Keep staging cross-tenant tests and live Supabase checks approval-gated.
6. Report the authorization decision matrix, denial proof, bypass risk, and unverified live boundary.
