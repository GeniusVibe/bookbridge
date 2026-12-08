import { getAuth, type Env } from "./auth";
import { cabinetConfig, cabinetPage } from "./cabinet";

/**
 * BookBridge native Cloudflare API.
 *
 *   GET    /                             redirect to the cabinet page
 *   GET    /cabinet                       user cabinet page (public shell, session-aware)
 *   GET    /api/health                    liveness probe (public)
 *   ANY    /api/auth/*                    Better Auth handlers (public)
 *   GET    /api/cabinet/config            public feature flags for the cabinet (no secrets)
 *   GET    /api/me                        current user (session required)
 *
 *   POST   /api/books                     register book metadata (dedup by sha256 per user)
 *   GET    /api/books                     list the user's books
 *   PUT    /api/books/:id/file            upload the original file to R2 (raw body, sha256-verified)
 *   GET    /api/books/:id/file            download the original file from R2
 *
 *   GET    /api/reading-state/:bookId     saved position/progress for a book
 *   PUT    /api/reading-state             save position (writer+seq, last-seq-wins, 409 if stale)
 *
 *   GET    /api/annotations?bookId=       list non-deleted annotations
 *   POST   /api/annotations               create/update annotation (upsert by (user,id))
 *   DELETE /api/annotations/:id           tombstone an annotation
 *
 *   GET    /api/bookmarks?bookId=         list non-deleted bookmarks
 *   POST   /api/bookmarks                 create/update bookmark (upsert by (user,id))
 *   DELETE /api/bookmarks/:id             tombstone a bookmark
 *
 *   GET    /api/trainer/cards             list the user's cards
 *   POST   /api/trainer/cards             create/update a card (upsert by (user,id))
 *   POST   /api/trainer/reviews           record a review
 *
 *   GET    /api/settings/:key             settings document + revision
 *   PUT    /api/settings/:key             save settings {valueJson, baseRevision} (409 on conflict)
 *
 * Every route except /api/health, /api/auth/*, the cabinet page and
 * /api/cabinet/config requires a Better Auth session; the user id always
 * comes from the session, never from the client.
 * Deletes are tombstones (deleted_at) so other devices learn about them.
 */

const MAX_BOOK_BYTES = 100 * 1024 * 1024;
const DEFAULT_MAX_USER_STORAGE_BYTES = 2 * 1024 * 1024 * 1024;
const MAX_TEXT_BYTES = 256 * 1024;
const SHA256_RE = /^[a-f0-9]{64}$/;
const LIST_LIMIT = 1000;

const now = () => Date.now();
const json = (data: unknown, status = 200) =>
  Response.json(data, { status, headers: { "cache-control": "private, no-store" } });
const fail = (message: string, status = 400) => json({ error: message }, status);
const asObject = async (request: Request): Promise<Record<string, unknown> | null> => {
  try {
    const value: unknown = await request.json();
    return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : null;
  } catch {
    return null;
  }
};
const str = (v: unknown, max = 10_000) => (typeof v === "string" && v.length > 0 && v.length <= max ? v : null);
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const safeDecode = (s: string): string | null => {
  try {
    return decodeURIComponent(s);
  } catch {
    return null;
  }
};

// 32-hex ids, matching the local server's uuid4().hex format so entities
// can sync back without an id mapping layer.
const newId = () => crypto.randomUUID().replaceAll("-", "");
const FORMAT_MIME: Record<string, string> = {
  epub: "application/epub+zip",
  pdf: "application/pdf",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  fb2: "application/xml",
  txt: "text/plain; charset=utf-8",
  djvu: "image/vnd.djvu",
  djv: "image/vnd.djvu",
};

async function sessionUserId(env: Env, request: Request): Promise<string | null> {
  const session = await getAuth(env).api.getSession({ headers: request.headers });
  return session?.user?.id ?? null;
}

async function handle(request: Request, env: Env): Promise<Response> {
  const url = new URL(request.url);
  const path = url.pathname;
  const method = request.method;
  const db = env.DB;

  if (path === "/api/health" && method === "GET") {
    try {
      await db.prepare("SELECT 1").first();
      return json({ ok: true, service: "bookbridge-cloudflare", db: true });
    } catch {
      return json({ ok: false, service: "bookbridge-cloudflare", db: false }, 503);
    }
  }
  // The cabinet page is public HTML (it renders sign-in or the account
  // from the session itself) and lives on the auth origin so cookies and
  // OAuth callbacks never cross sites. /reset-password serves the same
  // page for reset links that carry ?token=.
  if ((path === "/" || path === "/cabinet" || path === "/reset-password") && method === "GET") {
    if (path === "/") return Response.redirect(new URL("/cabinet", request.url).toString(), 302);
    return new Response(cabinetPage(), {
      headers: { "content-type": "text/html; charset=utf-8", "cache-control": "private, no-store" },
    });
  }
  if (path === "/api/cabinet/config" && method === "GET") {
    return json(cabinetConfig(env));
  }
  if (path === "/api/auth" || path.startsWith("/api/auth/")) {
    return getAuth(env).handler(request);
  }

  // Static frontend assets (stage 3b foundation): the shared static/ tree
  // is served by Workers Assets; API routes above always win.
  if (method === "GET" && !path.startsWith("/api/") && env.ASSETS) {
    const asset = await env.ASSETS.fetch(request);
    if (asset.status !== 404) return asset;
  }

  const userId = await sessionUserId(env, request);
  if (!userId) return fail("Authentication required.", 401);

  // CSRF guard for browser-driven mutations (auth routes are protected by
  // Better Auth's own origin checks; non-browser clients may omit Origin).
  if (method !== "GET" && method !== "HEAD") {
    const origin = request.headers.get("origin");
    if (origin) {
      let expected = "";
      try {
        expected = new URL(env.BETTER_AUTH_URL).origin;
      } catch {
        expected = "";
      }
      if (expected && origin !== expected) return fail("Cross-origin request rejected.", 403);
    }
  }

  const ts = now();
  const ownBook = (bookId: string) =>
    db.prepare("SELECT id, sha256, name, format FROM books WHERE user_id = ? AND id = ?").bind(userId, bookId).first<{ id: string; sha256: string; name: string; format: string }>();

  // -- identity ----------------------------------------------------------
  if (path === "/api/me" && method === "GET") {
    const row = await db.prepare("SELECT id, name, email, email_verified, image, created_at, updated_at FROM user WHERE id = ?").bind(userId).first();
    return json({ user: row ?? null });
  }

  // -- books -------------------------------------------------------------
  if (path === "/api/books" && method === "POST") {
    const body = await asObject(request);
    const sha256 = str(body?.sha256, 64);
    const name = str(body?.name, 500);
    if (!body || !sha256 || !SHA256_RE.test(sha256) || !name) return fail("A valid sha256 and name are required.");
    const requestedId = str(body.id, 200);
    const byId = requestedId
      ? await db.prepare("SELECT id, sha256 FROM books WHERE user_id = ? AND id = ?").bind(userId, requestedId).first<{ id: string; sha256: string }>()
      : null;
    if (byId && byId.sha256 !== sha256) return fail("Book id is already used by different content.", 409);
    const r2Key = `${userId}/${sha256}`;
    await db
      .prepare(
        `INSERT INTO books (id, user_id, sha256, title, author, name, format, pages, characters, r2_key, size_bytes, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(user_id, sha256) DO UPDATE SET
           title = excluded.title, author = excluded.author, name = excluded.name,
           format = excluded.format, pages = excluded.pages, characters = excluded.characters,
           r2_key = excluded.r2_key, size_bytes = excluded.size_bytes, updated_at = excluded.updated_at`,
      )
      .bind(
        requestedId ?? sha256, userId, sha256,
        typeof body.title === "string" ? body.title.slice(0, 500) : "",
        typeof body.author === "string" ? body.author.slice(0, 500) : "",
        name,
        typeof body.format === "string" ? body.format.slice(0, 20) : "",
        num(body.pages),
        num(body.characters),
        r2Key,
        num(body.sizeBytes),
        ts, ts,
      )
      .run();
    const stored = await db.prepare("SELECT id, sha256, r2_key FROM books WHERE user_id = ? AND sha256 = ?").bind(userId, sha256).first<{ id: string; sha256: string; r2_key: string }>();
    return json({ id: stored?.id ?? requestedId ?? sha256, sha256, r2Key: stored?.r2_key ?? r2Key }, 201);
  }
  if (path === "/api/books" && method === "GET") {
    const rows = await db
      .prepare(
        `SELECT id, sha256, title, author, name, format, pages, characters,
                r2_key AS r2Key, size_bytes AS sizeBytes, created_at AS createdAt, updated_at AS updatedAt
         FROM books WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?`,
      )
      .bind(userId, LIST_LIMIT)
      .all();
    return json({ books: rows.results });
  }
  const bookFile = path.match(/^\/api\/books\/([^/]+)\/file$/);
  if (bookFile) {
    const bookId = safeDecode(bookFile[1]);
    if (bookId === null) return fail("Malformed book id.", 400);
    const book = await ownBook(bookId);
    if (!book) return fail("Book not found.", 404);
    const key = `${userId}/${book.sha256}`;
    if (method === "PUT") {
      const declared = Number(request.headers.get("content-length") ?? "");
      if (Number.isFinite(declared) && declared > MAX_BOOK_BYTES) return fail("Book file is too large.", 413);
      const bytes = await request.arrayBuffer();
      if (bytes.byteLength > MAX_BOOK_BYTES) return fail("Book file is too large.", 413);
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const actual = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
      if (actual !== book.sha256) return fail("File content does not match the registered sha256.", 409);
      const quotaRaw = Number(env.MAX_USER_STORAGE_BYTES ?? "");
      const quota = Number.isFinite(quotaRaw) && quotaRaw > 0 ? quotaRaw : DEFAULT_MAX_USER_STORAGE_BYTES;
      const used = await db.prepare("SELECT COALESCE(SUM(size_bytes),0) AS used FROM books WHERE user_id = ? AND id != ?").bind(userId, bookId).first<{ used: number }>();
      if ((used?.used ?? 0) + bytes.byteLength > quota) return fail("Storage quota exceeded.", 413);
      await env.BOOKS.put(key, bytes);
      await db.prepare("UPDATE books SET size_bytes = ?, updated_at = ? WHERE user_id = ? AND id = ?").bind(bytes.byteLength, ts, userId, bookId).run();
      return json({ key, size: bytes.byteLength });
    }
    if (method === "GET") {
      const object = await env.BOOKS.get(key);
      if (!object) return fail("File not found.", 404);
      return new Response(object.body, {
        headers: {
          "content-type": FORMAT_MIME[book.format] ?? "application/octet-stream",
          "content-length": String(object.size),
          "content-disposition": `attachment; filename="${book.name.replace(/["\r\n]/g, "")}"`,
          "x-content-type-options": "nosniff",
          "content-security-policy": "sandbox; default-src 'none'",
          "cache-control": "private, no-store",
        },
      });
    }
    return fail("Method not allowed.", 405);
  }

  // -- reading state -----------------------------------------------------
  const stateGet = path.match(/^\/api\/reading-state\/([^/]+)$/);
  if (stateGet && method === "GET") {
    const bookId = safeDecode(stateGet[1]);
    if (bookId === null) return fail("Malformed book id.", 400);
    const row = await db
      .prepare(
        `SELECT book_id AS bookId, location, progress, writer, seq, updated_at AS updatedAt
         FROM reading_state WHERE user_id = ? AND book_id = ?`,
      )
      .bind(userId, bookId)
      .first();
    return json({ state: row ?? null });
  }
  if (path === "/api/reading-state" && method === "PUT") {
    const body = await asObject(request);
    const bookId = str(body?.bookId, 200);
    const writer = str(body?.writer, 200);
    const seq = num(body?.seq);
    const progress = num(body?.progress);
    if (!bookId || !writer || seq === null || !Number.isInteger(seq) || seq < 1 || progress === null || progress < 0 || progress > 1) {
      return fail("bookId, writer, positive integer seq and progress in [0,1] are required.");
    }
    if (!(await ownBook(bookId))) return fail("Book not found.", 404);
    const location = typeof body?.location === "string" ? body.location.slice(0, 50_000) : null;
    // Per-writer receipts, mirroring the local server: seq must increase
    // for THIS writer; reusing a seq with different content is a conflict.
    // A valid write applies to the shared row (last arrival wins).
    const receipt = await db
      .prepare("SELECT seq, location, progress FROM location_writers WHERE user_id = ? AND book_id = ? AND writer = ?")
      .bind(userId, bookId, writer)
      .first<{ seq: number; location: string | null; progress: number }>();
    if (receipt && seq === receipt.seq && (receipt.location !== location || receipt.progress !== progress)) {
      return fail("This seq was already used by this writer with different content.", 409);
    }
    const applied = !receipt || seq > receipt.seq;
    if (!applied) return json({ ok: true, applied: false, seq });
    await db.batch([
      db.prepare(
        `INSERT INTO location_writers (user_id, book_id, writer, seq, location, progress, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(user_id, book_id, writer) DO UPDATE SET
           seq = excluded.seq, location = excluded.location, progress = excluded.progress, updated_at = excluded.updated_at`,
      ).bind(userId, bookId, writer, seq, location, progress, ts),
      db.prepare(
        `INSERT INTO reading_state (user_id, book_id, location, progress, writer, seq, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(user_id, book_id) DO UPDATE SET
           location = excluded.location, progress = excluded.progress,
           writer = excluded.writer, seq = excluded.seq, updated_at = excluded.updated_at`,
      ).bind(userId, bookId, location, progress, writer, seq, ts),
    ]);
    return json({ ok: true, applied: true, seq });
  }

  // -- annotations & bookmarks (tombstone deletes) -----------------------
  for (const segment of ["annotations", "bookmarks"] as const) {
    const base = `/api/${segment}`;
    const item = path.match(new RegExp(`^/api/${segment}/([^/]+)$`));
    if (path === base && method === "GET") {
      const bookId = url.searchParams.get("bookId");
      const sinceRaw = Number(url.searchParams.get("since") ?? "");
      const since = Number.isFinite(sinceRaw) && sinceRaw > 0 ? Math.trunc(sinceRaw) : null;
      const cols = segment === "annotations"
        ? "id, book_id AS bookId, anchor_json AS anchorJson, color, note, created_at AS createdAt, updated_at AS updatedAt, deleted_at AS deletedAt"
        : "id, book_id AS bookId, location_json AS locationJson, label, created_at AS createdAt, deleted_at AS deletedAt";
      // With ?since=, tombstones are included so other devices learn about
      // deletions; without it, only live rows are returned.
      const changedCol = segment === "annotations" ? "updated_at" : "created_at";
      const rows = since !== null
        ? await db.prepare(
            `SELECT ${cols} FROM ${segment} WHERE user_id = ? ${bookId ? "AND book_id = ?" : ""} AND (${changedCol} >= ? OR deleted_at >= ?) ORDER BY ${changedCol}, id LIMIT ?`,
          ).bind(...(bookId ? [userId, bookId, since, since, LIST_LIMIT] : [userId, since, since, LIST_LIMIT])).all()
        : await db.prepare(
            `SELECT ${cols} FROM ${segment} WHERE user_id = ? ${bookId ? "AND book_id = ?" : ""} AND deleted_at IS NULL ORDER BY created_at, id LIMIT ?`,
          ).bind(...(bookId ? [userId, bookId, LIST_LIMIT] : [userId, LIST_LIMIT])).all();
      return json({ [segment]: rows.results });
    }
    if (path === base && method === "POST") {
      const body = await asObject(request);
      const id = str(body?.id, 200) ?? newId();
      const bookId = str(body?.bookId, 200);
      if (!bookId) return fail("bookId is required.");
      if (!(await ownBook(bookId))) return fail("Book not found.", 404);
      if (segment === "annotations") {
        const anchorJson = str(body?.anchorJson, 50_000);
        if (!anchorJson) return fail("anchorJson is required.");
        await db.prepare(
          `INSERT INTO annotations (id, user_id, book_id, anchor_json, color, note, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id, id) DO UPDATE SET book_id = excluded.book_id, anchor_json = excluded.anchor_json,
             color = excluded.color, note = excluded.note, updated_at = excluded.updated_at, deleted_at = NULL`,
        ).bind(id, userId, bookId, anchorJson,
          typeof body?.color === "string" ? body.color.slice(0, 50) : "",
          typeof body?.note === "string" ? body.note.slice(0, 10_000) : "", ts, ts).run();
      } else {
        const locationJson = str(body?.locationJson, 50_000);
        if (!locationJson) return fail("locationJson is required.");
        await db.prepare(
          `INSERT INTO bookmarks (id, user_id, book_id, location_json, label, created_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id, id) DO UPDATE SET book_id = excluded.book_id,
             location_json = excluded.location_json, label = excluded.label, deleted_at = NULL`,
        ).bind(id, userId, bookId, locationJson,
          typeof body?.label === "string" ? body.label.slice(0, 500) : "", ts).run();
      }
      return json({ id }, 201);
    }
    if (item && method === "DELETE") {
      const id = safeDecode(item[1]);
      if (id === null) return fail("Malformed id.", 400);
      const result = await db
        .prepare(`UPDATE ${segment} SET deleted_at = ? WHERE id = ? AND user_id = ? AND deleted_at IS NULL`)
        .bind(ts, id, userId)
        .run();
      if (!result.meta.changes) return fail("Not found.", 404);
      return json({ ok: true });
    }
  }

  // -- trainer -----------------------------------------------------------
  if (path === "/api/trainer/cards" && method === "GET") {
    const rows = await db.prepare(
      `SELECT id, term, context, state, step, stability, difficulty,
              due_at AS dueAt, last_review_at AS lastReviewAt,
              created_at AS createdAt, updated_at AS updatedAt
       FROM trainer_cards WHERE user_id = ? ORDER BY created_at, id LIMIT ?`,
    ).bind(userId, LIST_LIMIT).all();
    return json({ cards: rows.results });
  }
  if (path === "/api/trainer/cards" && method === "POST") {
    const body = await asObject(request);
    const id = str(body?.id, 200) ?? newId();
    const term = str(body?.term, 500);
    if (!term) return fail("term is required.");
    await db.prepare(
      `INSERT INTO trainer_cards (id, user_id, term, context, state, step, stability, difficulty, due_at, last_review_at, created_at, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(user_id, id) DO UPDATE SET term = excluded.term, context = excluded.context,
         state = excluded.state, step = excluded.step, stability = excluded.stability,
         difficulty = excluded.difficulty, due_at = excluded.due_at,
         last_review_at = excluded.last_review_at, updated_at = excluded.updated_at`,
    ).bind(id, userId, term,
      typeof body?.context === "string" ? body.context.slice(0, 5000) : "",
      num(body?.state) ?? 0,
      num(body?.step) ?? 0,
      num(body?.stability),
      num(body?.difficulty),
      num(body?.dueAt),
      num(body?.lastReviewAt),
      ts, ts).run();
    return json({ id }, 201);
  }
  if (path === "/api/trainer/reviews" && method === "POST") {
    const body = await asObject(request);
    const cardId = str(body?.cardId, 200);
    const rating = num(body?.rating);
    if (!cardId || rating === null || !Number.isInteger(rating)) return fail("cardId and integer rating are required.");
    const card = await db.prepare("SELECT id FROM trainer_cards WHERE user_id = ? AND id = ?").bind(userId, cardId).first();
    if (!card) return fail("Card not found.", 404);
    const result = await db.prepare(
      "INSERT INTO trainer_reviews (user_id, card_id, rating, reviewed_at, mode) VALUES (?, ?, ?, ?, ?)",
    ).bind(userId, cardId, rating, ts, typeof body?.mode === "string" ? body.mode.slice(0, 50) : "").run();
    return json({ id: result.meta.last_row_id }, 201);
  }

  // -- settings ----------------------------------------------------------
  const settings = path.match(/^\/api\/settings\/([^/]+)$/);
  if (settings) {
    const key = safeDecode(settings[1]);
    if (key === null || key.length > 200) return fail("Malformed settings key.", 400);
    if (method === "GET") {
      const row = await db
        .prepare("SELECT key, value_json AS valueJson, revision, updated_at AS updatedAt FROM user_settings WHERE user_id = ? AND key = ?")
        .bind(userId, key)
        .first();
      return json({ setting: row ?? null });
    }
    if (method === "PUT") {
      const body = await asObject(request);
      const valueJson = str(body?.valueJson, MAX_TEXT_BYTES);
      const baseRevision = num(body?.baseRevision);
      if (!valueJson) return fail(`valueJson is required (max ${MAX_TEXT_BYTES} chars).`);
      if (baseRevision === null || !Number.isInteger(baseRevision) || baseRevision < 0) {
        return fail("baseRevision is required and must be a non-negative integer.");
      }
      const existing = await db.prepare("SELECT revision FROM user_settings WHERE user_id = ? AND key = ?").bind(userId, key).first<{ revision: number }>();
      let result;
      if (!existing) {
        if (baseRevision !== 0) return json({ error: "Settings were changed elsewhere.", currentRevision: 0 }, 409);
        result = await db.prepare(
          "INSERT INTO user_settings (user_id, key, value_json, revision, updated_at) VALUES (?, ?, ?, ?, ?)",
        ).bind(userId, key, valueJson, 1, ts).run();
        if (!result.meta.changes) return json({ error: "Settings were changed elsewhere.", currentRevision: 0 }, 409);
        return json({ key, revision: 1 });
      }
      result = await db.prepare(
        `UPDATE user_settings SET value_json = ?, revision = revision + 1, updated_at = ?
         WHERE user_id = ? AND key = ? AND revision = ?`,
      ).bind(valueJson, ts, userId, key, baseRevision).run();
      if (!result.meta.changes) {
        const current = await db.prepare("SELECT revision FROM user_settings WHERE user_id = ? AND key = ?").bind(userId, key).first<{ revision: number }>();
        return json({ error: "Settings were changed elsewhere.", currentRevision: current?.revision ?? null }, 409);
      }
      return json({ key, revision: baseRevision + 1 });
    }
    return fail("Method not allowed.", 405);
  }

  return fail("Not found.", 404);
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    try {
      return await handle(request, env);
    } catch (error) {
      console.error("unhandled request error", error);
      return fail("Internal error.", 500);
    }
  },
};
