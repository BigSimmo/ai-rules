---
name: supabase-review
description: Supabase review for Row Level Security, Auth, Storage, Edge Functions, database policies, service-role usage, env config, and client/server boundaries. Use when reviewing Supabase-backed apps.
---

# Supabase Review

Inspect RLS enablement, policies, auth/session handling, service-role containment, storage bucket policies, edge functions, migrations, generated types, and client/server Supabase usage.

Flag public exposure of privileged keys, missing `auth.uid()` checks, policies that are too broad, and client code that relies on server-only behavior.

After env or project-ref changes, run the repo's Supabase project check when available.
