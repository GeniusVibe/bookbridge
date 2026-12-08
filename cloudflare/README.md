# BookBridge — native Cloudflare deployment (auth + sync)

Stage 1 scaffold: Better Auth user accounts on Cloudflare Workers + D1,
book files in R2, and a D1 schema that mirrors the local server's model
(progress, highlights, bookmarks, trainer cards, settings) scoped per user.
The trainer sync subset intentionally carries only the core card fields
(term/context/FSRS state); the local server's richer card metadata stays
local until the importer stage defines the mapping.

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
| `migrations/0001_init.sql` | The schema (single source of truth; `src/db/schema.ts` holds only the Better Auth tables) |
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

Migrate an existing local library (server on :8765, Worker on :8787):

```bash
BOOKBRIDGE_CLOUDFLARE_EMAIL=you@example.com \
BOOKBRIDGE_CLOUDFLARE_PASSWORD=... \
python3 scripts/import-local.py --sign-up   # --sign-up only if ALLOW_SIGNUP=true
python3 scripts/import-local.py --dry-run   # preview without writing
```

Local development:

```bash
npm run db:migrate:local   # optional: local D1 from migrations/
npm run dev                # wrangler dev on http://localhost:8787
```

## Roadmap

1. **Stage 1:** auth + schema + health endpoint, deployable.
2. **Stage 2:** session-guarded sync API — book metadata + R2
   file upload/download with per-user sha256 dedupe, `reading_state`
   (writer+seq), annotations/bookmarks with tombstones, trainer
   cards/reviews, revision-checked settings.
3. **Stage 3 (this PR):** `scripts/import-local.py` migrates a local
   library (books+files, annotations, bookmarks, reading positions,
   trainer cards) into this Worker; Workers Assets now serves the
   shared `static/` tree (API routes still win). Remaining for full
   cutover: point the PWA shell at this API (custom domain +
   Cloudflare Access), then retire the tunnel.

## Security notes

- Derive `userId` from the Better Auth session on every route; never trust
  client-supplied user ids.
- Keep `BETTER_AUTH_SECRET` only in `wrangler secret` (and `.dev.vars`
  locally, git-ignored).
- Until stage 2, do not expose this Worker as a public service — it is a
  scaffold; the tunnel + Access setup remains the production path.
- Public sign-up is disabled by default (`ALLOW_SIGNUP` env, unset = off);
  enable it only behind Cloudflare Access/WAF rate limits, and set
  `BETTER_AUTH_SECRET` via `wrangler secret put`.
- **Do not tunnel the local Python server by whitelisting its Host.** The
  local server treats loopback clients as trusted (device pairing is only
  enforced for non-loopback peers), and `cloudflared` connects from
  loopback — whitelisting the tunnel hostname would silently mark every
  internet visitor as the owner. Until the server verifies a Cloudflare
  Access JWT (or an explicit tunnel-host setting) itself, the tunnel path
  is acceptable only with Access strictly in front AND no Host rewriting/
  whitelisting in the Python app.
