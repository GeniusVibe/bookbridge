#!/usr/bin/env python3
"""Import a local BookBridge library into the native Cloudflare deployment.

Reads books (with originals), annotations, bookmarks, reading positions and
trainer cards from the local Python server and writes them to the Worker
API (Better Auth session + D1/R2) implemented in ../src.

Usage:
  python3 import-local.py --email you@example.com \
      [--password-stdin | env BOOKBRIDGE_CLOUDFLARE_PASSWORD] \
      [--local-url http://127.0.0.1:8765] [--remote-url http://127.0.0.1:8787] \
      [--limit N] [--dry-run] [--sign-up]

Notes:
- Idempotent-ish: book dedupe is by SHA-256 on the Worker; marks/cards are
  upserted under stable `local-<id>` ids, so re-runs converge.
- Trainer reviews and settings documents are not imported in this version
  (cards only); the local API does not expose a review list.
- Linked books whose source folder is unavailable are skipped and reported.
"""
import argparse
import hashlib
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request

RESULTS = {"books": 0, "files": 0, "annotations": 0, "bookmarks": 0,
           "reading_states": 0, "trainer_cards": 0, "skipped": []}


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))

    def call(self, method, path, body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(req, timeout=120) as resp:
                payload = resp.read()
                try:
                    return resp.status, json.loads(payload)
                except Exception:
                    return resp.status, payload
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                return e.code, json.loads(payload)
            except Exception:
                return e.code, payload


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local-url", default="http://127.0.0.1:8765")
    ap.add_argument("--remote-url", default="http://127.0.0.1:8787")
    ap.add_argument("--email", default=os.environ.get("BOOKBRIDGE_CLOUDFLARE_EMAIL", ""))
    ap.add_argument("--password-stdin", action="store_true")
    ap.add_argument("--sign-up", action="store_true", help="create the account if sign-in fails (requires ALLOW_SIGNUP=true)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    password = sys.stdin.readline().strip() if args.password_stdin else os.environ.get("BOOKBRIDGE_CLOUDFLARE_PASSWORD", "")
    local = Client(args.local_url)
    status, _ = local.call("GET", "/")
    if status != 200:
        print(f"local server unreachable: {status}", file=sys.stderr)
        return 1
    _, body = local.call("GET", "/api/library")
    books = body.get("books") or []
    if args.limit:
        books = books[:args.limit]
    print(f"local books to import: {len(books)}")

    remote = None
    if not args.dry_run:
        if not args.email or not password:
            print("email/password required (flags or BOOKBRIDGE_CLOUDFLARE_* env)", file=sys.stderr)
            return 1
        remote = Client(args.remote_url)
        status, _ = remote.call("POST", "/api/auth/sign-in/email", {"email": args.email, "password": password})
        if status != 200 and args.sign_up:
            status, _ = remote.call("POST", "/api/auth/sign-up/email",
                                    {"email": args.email, "password": password, "name": "BookBridge Import"})
            if status in (200, 201):
                status, _ = remote.call("POST", "/api/auth/sign-in/email", {"email": args.email, "password": password})
        if status != 200:
            print(f"remote sign-in failed: {status}", file=sys.stderr)
            return 1
        print("remote sign-in ok")

    for book in books:
        book_id = book["id"]
        _, details = local.call("GET", f"/api/library/book?id={book_id}")
        _, meta = local.call("GET", f"/api/file?id={book_id}")
        status, data = local.call("GET", f"/api/source?id={book_id}")
        if status != 200 or not isinstance(data, (bytes, bytearray)):
            RESULTS["skipped"].append({"id": book_id, "name": book.get("name"), "reason": f"source status={status}"})
            continue
        sha = hashlib.sha256(data).hexdigest()
        print(f"- {book.get('name')} ({len(data)} bytes, sha {sha[:12]}…)")
        if args.dry_run:
            RESULTS["books"] += 1
            continue
        status, created = remote.call("POST", "/api/books", {
            "id": book_id, "sha256": sha, "name": book.get("name") or "book",
            "title": details.get("title") or "", "author": details.get("author") or "",
            "format": details.get("format") or meta.get("format") or "",
            "pages": details.get("pages"), "characters": details.get("characters"),
            "sizeBytes": len(data)})
        if status != 201:
            RESULTS["skipped"].append({"id": book_id, "reason": f"register status={status} {str(created)[:120]}"})
            continue
        remote_id = created.get("id") or book_id
        RESULTS["books"] += 1
        status, _ = remote.call("PUT", f"/api/books/{remote_id}/file", raw=bytes(data))
        if status == 200:
            RESULTS["files"] += 1
        else:
            RESULTS["skipped"].append({"id": book_id, "reason": f"file upload status={status}"})

        # Annotations + bookmarks (stable local- ids, upsert semantics).
        _, ann = local.call("GET", f"/api/reader/annotations?id={book_id}")
        for mark in ann.get("marks") or []:
            if mark.get("deleted"):
                continue
            s, _ = remote.call("POST", "/api/annotations", {
                "id": f"local-{mark['id']}", "bookId": remote_id,
                "anchorJson": json.dumps(mark.get("anchor") or {}),
                "color": mark.get("color") or "", "note": mark.get("note") or ""})
            if s == 201:
                RESULTS["annotations"] += 1
        _, bm = local.call("GET", f"/api/reader/bookmarks?id={book_id}")
        for mark in bm.get("marks") or bm.get("bookmarks") or []:
            if mark.get("deleted"):
                continue
            s, _ = remote.call("POST", "/api/bookmarks", {
                "id": f"local-{mark['id']}", "bookId": remote_id,
                "locationJson": json.dumps(mark.get("location") or {}),
                "label": mark.get("label") or mark.get("title") or ""})
            if s == 201:
                RESULTS["bookmarks"] += 1
        # Reading position.
        location = details.get("location")
        progress = details.get("progress")
        if location is not None or progress:
            s, _ = remote.call("PUT", "/api/reading-state", {
                "bookId": remote_id,
                "location": json.dumps(location) if not isinstance(location, str) else location,
                "progress": float(progress or 0), "writer": "import-local", "seq": 1})
            if s == 200:
                RESULTS["reading_states"] += 1

    if not args.dry_run:
        offset = 0
        while True:
            _, page = local.call("GET", f"/api/trainer/cards?offset={offset}&limit=500")
            cards = page.get("cards") or page.get("items") or []
            if not cards:
                break
            for card in cards:
                s, _ = remote.call("POST", "/api/trainer/cards", {
                    "id": f"local-{card.get('id')}", "term": card.get("term") or "",
                    "context": card.get("context") or "", "state": card.get("state"),
                    "step": card.get("step"), "stability": card.get("stability"),
                    "difficulty": card.get("difficulty"), "dueAt": card.get("due"),
                    "lastReviewAt": card.get("last_review")})
                if s == 201:
                    RESULTS["trainer_cards"] += 1
            offset += len(cards)
            if len(cards) < 500:
                break

    print(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
