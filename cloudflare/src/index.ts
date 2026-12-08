import { createAuth, type Env } from "./auth";

/**
 * BookBridge native Cloudflare API (scaffold — stage 1).
 *
 * Implemented now:
 *   GET  /api/health      liveness probe
 *   ANY  /api/auth/*      Better Auth handlers (sign-up, sign-in, session)
 *
 * Stage 2 (next increment, in this order):
 *   - book metadata + R2 object endpoints (list/get/put, sha256 dedupe per user)
 *   - sync endpoints for reading_state / annotations / bookmarks /
 *     trainer_cards / user_settings using writer+seq last-writer-wins and
 *     deleted_at tombstones (see ../README.md)
 *   - serving the existing static PWA from the local server or a Pages
 *     deployment pointed at this API
 *
 * The local Python server remains the canonical backend until stage 2 lands;
 * this Worker is the target home for auth + sync data in the cloud.
 */
export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/api/health") {
      return Response.json({ ok: true, service: "bookbridge-cloudflare" });
    }
    if (url.pathname.startsWith("/api/auth")) {
      const auth = createAuth(env);
      return auth.handler(request);
    }
    return Response.json(
      { error: "Not found. Stage 1 exposes /api/health and /api/auth/* only." },
      { status: 404 },
    );
  },
};
