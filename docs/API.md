# BookBridge local HTTP API

How a script or an AI agent can translate a book through a running BookBridge. Everything below is taken from the source code (`bookbridge/server.py`, `bookbridge/workspace_api.py`, `bookbridge/jobs.py`); the file and line of each route are given in brackets. The API is internal to the app and may change between versions.

## Basics

- **Base URL:** `http://127.0.0.1:8765` (`app.host` and `app.port` in `config.json`). The server listens only on the computer itself unless you switch on phone access in the interface.
- **Privacy:** the API runs on your machine. With a local model (provider `local`, `ollama`, `offline` Argos) the text is not sent anywhere. With an API provider (`openai`, `gemini-api`, `compatible`, `chatgpt`) the text goes to that service.
- **Start the server:** `Start Windows.cmd`, `Запустить BookBridge.command`, or `python -m bookbridge.server --no-open` from the project folder (`server.py:110-125`).
- **Format:** JSON requests and responses (UTF-8). Errors are `{"error": "..."}` with status 400, 403 or 409 (messages are in Russian). A second upload is refused while another upload is still in progress.

## Access: session cookie

There is no API key. Every route except the public pages needs the `bb_session` cookie (HttpOnly, SameSite=Strict), which the server sets when you open the main page `GET /` (`server.py:46`, `workspace_api.py:19-21`; the token is random and changes at each server start). Without it you get `403 {"error": "Откройте главную страницу BookBridge."}` (`server.py:82`, `server.py:102`).

Other checks for local requests (`server.py:65-68`, `server.py:99`):

- The `Host` header must be `127.0.0.1:<port>` or `localhost:<port>` (curl does this by default when you use that URL).
- If you send an `Origin` header it must equal `http://<Host>`; do not send a foreign `Origin`. Plain `curl` sends none.
- No CSRF token is used.
- Some settings routes (`/api/config`, `/api/key`, `/api/local`, `/api/models`, `/api/probe` and others, list in `app.network.local_only`) are refused for remote devices; from the computer itself they work.

```bash
BB=http://127.0.0.1:8765
curl -s -c jar.txt -o /dev/null $BB/        # stores the bb_session cookie in jar.txt
# every later call: add  -b jar.txt
```

## Minimal flow: translate a book

### 1. Upload the file

`POST /api/upload` [`workspace_api.py:130-156`]: the body is the raw file (not multipart). Headers: `Content-Type: application/octet-stream`, `X-Filename: <URL-encoded file name>`. The extension must be one of `pdf docx epub fb2 txt djvu djv` (`formats.input`).

```bash
curl -s -b jar.txt -X POST $BB/api/upload \
  -H "Content-Type: application/octet-stream" \
  -H "X-Filename: my-book.epub" \
  --data-binary @my-book.epub
# {"id":"<file_id>","name":"my-book.epub"}
```

The file is analysed in the background. If you upload the same file twice, the existing `id` is returned. Poll until it is ready:

```bash
curl -s -b jar.txt "$BB/api/file?id=<file_id>"     # [workspace_api.py:45]
# {"id":..., "state":"ready", "format":"epub", "pages":..., "characters":..., "translation_available":true, "warnings":[]}
```

`state` is `reading`, then `ready` or `error` (with `error` text). Scans without a text layer give `translation_available: false` (no OCR). A ready book is also added to the library automatically (`jobs.py:95-103`).

### 2. Choose the model (only if needed)

The model belongs to the provider entry in `config.json` (`providers[].model`); the job request selects only the provider (`jobs.py:139-145`, `providers.py:119-128`). Useful calls:

- `GET /api/state` [`workspace_api.py:41-44`]: returns `config` (with `providers` and `translation.provider`, `source`, `target`), `config_revision`, `provider_status`, `keys` (which providers have a key stored), `jobs`, `busy`.
- Change the model or default provider: `POST /api/config` [`workspace_api.py:159`, `settings.py:145-150`] with the whole `config` object from `/api/state` (edit `providers[i].model` or `translation.provider`) and header `If-Match: <config_revision>`. A changed revision gives `409`. Local only.
- Store an API key: `POST /api/key` with `{"provider":"openai","key":"..."}` [`workspace_api.py:169-171`]. The key is saved in `data/secrets.json`. Local only.
- Models of an API provider: `GET /api/models?provider=<id>` [`workspace_api.py:58-59`].
- Local model (provider `local`, llama.cpp): `GET /api/local` shows the catalog and what is installed; `POST /api/local/download {"id":"translategemma-4b"}`, then `POST /api/local/start {"id":"translategemma-4b"}` (`workspace_api.py:185-190`). `POST /api/jobs` is refused with an error unless the selected model is running (`providers.py:148-152`); `translation.provider` and `providers[].model` must point to the same model you started.
- Quick check of a provider before a big book: `POST /api/probe {"provider","source","target","text","model"}` [`workspace_api.py:173`].

### 3. Start a translation job

`POST /api/jobs` [`workspace_api.py:191`, `jobs.py:139-163`], JSON body:

| Field | Required | Meaning |
|---|---|---|
| `file_id` | yes | `id` from the upload |
| `mode` | yes | `full` (translation only), `bilingual` (original and translation), `convert` (change format, no translation) |
| `format` | no, default `pdf` | output: `pdf`, `docx`, `epub`, `fb2`, `txt`, `djvu` (`formats.output`; `djvu` needs DjVuLibre tools) |
| `provider` | no | provider id from `config.json`: `local`, `offline`, `chatgpt`, `openai`, `compatible`, `ollama`, `opencode`, `gemini-api`; default is `translation.provider` |
| `source`, `target` | no | language codes such as `en`, `ru`, `pt-BR` (pattern `[A-Za-z][A-Za-z0-9_-]{1,15}`); defaults are `translation.source` and `translation.target` |
| `use_memory` | no, default `true` | reuse the translation memory |
| `check_quality` | no | switch the back-check on or off for this job |

```bash
curl -s -b jar.txt -X POST $BB/api/jobs -H "Content-Type: application/json" \
  -d '{"file_id":"<file_id>","mode":"bilingual","format":"epub","provider":"local","source":"en","target":"ru"}'
# {"id":"<job_id>","state":"queued","progress":0,...}
```

Only one book is processed at a time by default (`app.max_parallel_jobs`); others wait in the queue.

### 4. Poll the status

```bash
curl -s -b jar.txt "$BB/api/job?id=<job_id>"       # [workspace_api.py:46]
```

Useful fields: `state`, `progress` (0 to 100), `done`/`total` (parts translated), `eta`, `message`, `error`, `output` (file name), `report` (warnings, quality). States seen in `jobs.py`: `queued`, `running`, `exporting`, `cancelling`, `paused`, `done`, `error`. Poll every few seconds until `done` or `error`. `GET /api/state` also lists the last 100 jobs.

### 5. Download the result

```bash
curl -s -b jar.txt -OJ "$BB/api/download?id=<job_id>"   # [workspace_api.py:90-117]
```

Works only when `state` is `done` (otherwise 400). The file is served with `Content-Disposition: attachment`, and `Range` requests are supported. The same file is kept in `data/jobs/<job_id>/`. `POST /api/save-local {"id":"<job_id>"}` copies it into the exports folder next to the app (`app.exports_folder`) and returns its path (local only).

### Cancel, resume, repeat

| Action | Request |
|---|---|
| Cancel (pause) | `POST /api/cancel {"id":"<job_id>"}` -> state `cancelling`, then `paused`; finished parts are kept [`jobs.py:170-175`] |
| Continue a paused or failed job | `POST /api/resume {"id":"<job_id>"}` [`workspace_api.py:193`] |
| Same translation in another format | `POST /api/export-again {"id":"<job_id>","format":"docx","mode":"full"}` reuses the translated text [`workspace_api.py:194-195`]; same document and languages only |

## Other endpoint groups

| Group | Examples | What it does |
|---|---|---|
| Library | `GET /api/library?q=&trash=0`, `GET /api/library/book?id=`, `POST /api/library/add`, `/api/library/details`, `/api/library/trash`, `GET /api/library/cover?id=` | List and edit books, covers, trash (`workspace_api.py:68-89, 206-219`) |
| Source file | `GET /api/source?id=<file_id>`, `GET /api/preview?id=&page=` | Download the original, preview parsed blocks |
| Reader | `GET/POST /api/reader/annotations`, `/api/reader/bookmarks`, `/api/reader/state`, `/api/reader/preferences` | Notes, bookmarks, reading position, appearance (`workspace_api.py:74-86, 160-168`) |
| Local models | `GET /api/local`, `POST /api/local/download`, `/cancel`, `/start`, `/stop`, `/runtime`, `/delete` | Manage llama.cpp models and engine (`workspace_api.py:185-190`) |
| Providers | `GET /api/models`, `POST /api/probe`, `POST /api/key`, `POST /api/offline/install`, `/api/auth/*` | API models, test, keys, Argos language packs, ChatGPT sign-in |
| Quality | `GET /api/quality?id=<job_id>` | Back-check report of a job (`workspace_api.py:63-66`) |
| Devices | `GET /api/devices/status`, `POST /api/devices/enabled`, `/code`, `/revoke` | Phone and tablet access, one-time pairing codes (`devices.py:143-155`) |
| Folders | `GET /api/sources/state`, `/api/sources/books`, `POST /api/sources/...` | Connected folders, SFTP, WebDAV (`sources.py`) |
| Word trainer | `GET /api/trainer/overview`, `/session`, `/cards` | Flashcards (`trainer.py:386-398`) |

## Notes and open points

- The API is not versioned and has no published schema; field names above are those read from the code of this version.
- Response `error` texts are in Russian; use the HTTP status and `state` fields for logic.
- `POST /api/jobs` returns 400 when the provider is not ready (no model chosen, no address, local model not running, no ChatGPT sign-in); fix it and retry. Argos (`offline`) skips this check, but the language pair must be installed (`POST /api/offline/install {"source","target"}`).
- Large uploads are streamed; the free disk space limit is `app.min_free_disk_mb` (default 1024 MB).
