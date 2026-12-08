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
Cloudflare Worker  ── /cabinet ── user cabinet page (same origin as auth)
        │            ── /api/auth/* ── Better Auth ── D1 (user, session, account)
        │            ── send_email binding ── Cloudflare Email Service
        ├── D1: books, reading_state, annotations, bookmarks,
        │       trainer_cards, trainer_reviews, user_settings
        └── R2: original book files (keyed by user + sha256)
```

Sign-in methods: email + password, a one-time code sent to the inbox
(`emailOTP` plugin — also used for email verification, password reset
and email change), and Google OAuth when the `GOOGLE_CLIENT_ID` /
`GOOGLE_CLIENT_SECRET` secrets are set. All transactional mail
(verification codes, reset links, deletion confirmation) goes through
the Cloudflare Email Service `send_email` binding; there is no other
mail provider and no mail API key. The cabinet at `/cabinet` (profile,
verified-email state, linked Google account, password, sessions/devices,
account deletion) is served by this Worker on the auth origin, so
cookies and OAuth callbacks never cross sites. The local Python app
only links to it (`ui.cabinet.auth_url` in its `config.json`).

Sync rules (stage 2 endpoints): every mutable row carries `updated_at`;
reading positions additionally carry `writer` + monotonic `seq` (the same
scheme the local server already uses for `location_writers`) — highest
`(seq, updated_at)` wins. Deletes are tombstones (`deleted_at`) so they
propagate to other devices instead of resurrecting.

## Layout

| Path | What |
|---|---|
| `wrangler.jsonc` | Worker config: D1 + R2 bindings (replace the placeholder `database_id`) |
| `src/index.ts` | Worker entry: `/cabinet`, `/api/health`, `/api/auth/*`, sync API |
| `src/auth.ts` | Better Auth instance (password + OTP + Google, 30-day sessions) |
| `src/email.ts` | Transactional mail over the Cloudflare `send_email` binding (log fallback locally) |
| `src/cabinet.ts` | The `/cabinet` page and its public `/api/cabinet/config` feature flags |
| `scripts/auth-e2e.py` | End-to-end auth lifecycle check against `wrangler dev` (scratch account, deleted at the end) |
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

# mail: onboard the sending domain in the dashboard (Email Service →
# Email Sending), then set EMAIL_FROM and allowed_sender_addresses in
# wrangler.jsonc to that exact address before deploying.
#
# Google (optional; without the secrets the provider is off and the
# cabinet hides the button): create a Web OAuth client in Google Cloud
# Console with redirect URI  <BETTER_AUTH_URL>/api/auth/callback/google
npx wrangler secret put GOOGLE_CLIENT_ID
npx wrangler secret put GOOGLE_CLIENT_SECRET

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

Local `.dev.vars` (git-ignored) needs at least `BETTER_AUTH_SECRET` and
`BETTER_AUTH_URL=http://localhost:8787`. Leave `EMAIL_FROM` empty
locally: codes and links then go to the `wrangler dev` log instead of
real mail, which is what `scripts/auth-e2e.py` reads:

```bash
BOOKBRIDGE_AUTH_LOG=/path/to/wrangler-dev.log python3 scripts/auth-e2e.py
```

The script runs a throwaway account through sign-up → OTP verification →
email change → password change → OTP sign-in → password reset →
(deletion via the emailed confirmation link) and asserts the Google
redirect shape when Google secrets are present. Run it only against a
scratch local D1.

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
- `ALLOW_SIGNUP` in `wrangler.jsonc` vars defaults to `"true"` (open
  self-registration: password, OTP code, Google). Set it to `"false"`
  for an owner-provisioned deployment; the cabinet then hides
  registration and the auth endpoints refuse sign-ups.
- `REQUIRE_EMAIL_VERIFICATION` defaults to `"false"` so a first run is
  not locked out before the sending domain is onboarded. After mail
  delivery from `EMAIL_FROM` is confirmed end to end, set it to `"true"`
  to block unverified password sign-ins (OTP and Google sign-ins verify
  the address by construction).
- A Google sign-in links to an existing password account only when
  Google verified the same email (`accountLinking.trustedProviders`);
  OTP codes are stored hashed, expire in 10 minutes, and allow 5 guesses.
- Account deletion never happens from the cabinet request alone: it
  requires clicking the confirmation link sent to the account email.
- **Do not tunnel the local Python server by whitelisting its Host.** The
  local server treats loopback clients as trusted (device pairing is only
  enforced for non-loopback peers), and `cloudflared` connects from
  loopback — whitelisting the tunnel hostname would silently mark every
  internet visitor as the owner. Until the server verifies a Cloudflare
  Access JWT (or an explicit tunnel-host setting) itself, the tunnel path
  is acceptable only with Access strictly in front AND no Host rewriting/
  whitelisting in the Python app.
