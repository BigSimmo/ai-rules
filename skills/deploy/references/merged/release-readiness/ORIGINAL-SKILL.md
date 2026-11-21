---
name: release-readiness
description: build, lint, typecheck, env vars, deployment risks
---

# Release Readiness Review Skill

Use this skill to perform pre-deployment audits, ensuring typecheck verification passes, builds compile successfully, environment variables are validated, and deployment risks are addressed.

## Procedure

1. **Static Analysis & Build Verification**:
   - Run linter and type-checking scripts (`npm run typecheck`, `npm run lint`).
   - Run production build bundle checks (`npm run build`) to identify compilation issues.

2. **Environment & Supabase Targets**:
   - Verify environment values in `.env.local` or host deployment environments.
   - Run Supabase target checks (`npm run check:supabase-project`) to verify the targeted live reference is correct.

3. **Readiness Checklist**:
   - Run production-readiness scripts (`npm run check:production-readiness`).
   - Check clinical safety governance lists and deployment classification before shipping.
