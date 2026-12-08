# BookBridge — native Cloudflare deployment (auth + sync)

Stage 1 scaffold: Better Auth user accounts on Cloudflare Workers + D1,
book files in R2, and a D1 schema that mirrors the local server's model
(progress, highlights, bookmarks, trainer cards, settings) scoped per user.

The local Python server stays the canonical backend for now. A simpler
setup that already syncs every device today is exposing that server via a
**Cloudflare Tunnel** (`cloudflared`) with **Cloudflare Access** in front;
this directory is the path to removing the always-on Mac from the loop.

## Architecture

```
iPhone / Android / desktop browser (PWA, no store install)
        │  HTTPS, Better Auth session cookie
        ▼
Cloudflare Worker  ── /api/auth/* ── Better Auth ── D1 (user, session, account)
        │
        ├── D1: books, reading_state, annotations, bookmarks,
        │       trainer_cards, trainer_reviews, user_settings
        └── R2: original book files (keyed by user + sha256)
```

Sync rules (stage 2 endpoints): every mutable row carries `updated_at`;
reading positions additionally carry `writer` + monotonic `seq` (the same
scheme the local server already uses for `location_writers`) — highest
`(seq, updated_at)` wins. Deletes are tombstones (`deleted_at`) so they
propagate to other devices instead of resurrecting.

## Layout

| Path | What |
|---|---|
| `wrangler.jsonc` | Worker config: D1 + R2 bindings (replace the placeholder `database_id`) |
| `src/index.ts` | Worker entry: `/api/health`, `/api/auth/*` (stage 1) |
| `src/auth.ts` | Better Auth instance (email/password, 30-day sessions) |
| `src/db/schema.ts` | Drizzle schema (auth + app tables) |
| `schema.sql`, `migrations/0001_init.sql` | Same schema as D1 migration SQL |
| `package.json` | `better-auth`, `drizzle-orm`, `wrangler` |

## Deploy

Prereqs: Node.js 20+ and a Cloudflare account.

```bash
cd cloudflare
npm install
npx wrangler login
npx wrangler d1 create bookbridge-db      # paste the returned id into wrangler.jsonc
npx wrangler r2 bucket create bookbridge-books
npx wrangler d1 migrations apply bookbridge-db --remote

# secrets (never commit these)
npx wrangler secret put BETTER_AUTH_SECRET   # openssl rand -hex 32
# edit BETTER_AUTH_URL in wrangler.jsonc to your workers.dev / custom domain

npm run deploy
# smoke test:
curl https://<your-worker>/api/health
curl -X POST https://<your-worker>/api/auth/sign-up/email \
  -H 'content-type: application/json' \
  -d '{"email":"you@example.com","password":"a-strong-password","name":"You"}'
```

Local development:

```bash
npm run db:migrate:local   # optional: local D1 from migrations/
npm run dev                # wrangler dev on http://localhost:8787
```

## Roadmap

1. **Stage 1 (this PR):** auth + schema + health endpoint, deployable.
2. **Stage 2:** book/sync API endpoints (R2 upload/download, reading_state,
   annotations, bookmarks, trainer, settings) + importer from the local
   server's SQLite (`data/library.sqlite3`) and `/api/state`.
3. **Stage 3:** serve the existing PWA against this API (custom domain +
   Cloudflare Access optional), retire the tunnel.

## Security notes

- Derive `userId` from the Better Auth session on every route; never trust
  client-supplied user ids.
- Keep `BETTER_AUTH_SECRET` only in `wrangler secret` (and `.dev.vars`
  locally, git-ignored).
- Until stage 2, do not expose this Worker as a public service — it is a
  scaffold; the tunnel + Access setup remains the production path.
