# BookBridge

![BookBridge](docs/cover.svg)

[![tests](https://github.com/getvibemoney/bookbridge/actions/workflows/tests.yml/badge.svg)](https://github.com/getvibemoney/bookbridge/actions/workflows/tests.yml) [![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE) ![Windows | macOS](https://img.shields.io/badge/Windows%20%7C%20macOS-local-555)

**Offline, private, local AI book translator and reader.** Translate EPUB, PDF, DOCX, FB2, TXT and DjVu books and documents on your own computer, keep the original formatting, and get a full translation or a bilingual edition. Your books never have to leave your machine.

English | [Русский](README.ru.md)

![A book spread in BookBridge](docs/screenshots/after/03-docx-book-spread-1720.jpg)

BookBridge is a local book reader and translator in the browser. The server runs on your computer, your books stay with you, and a phone or tablet can connect to it as an app.

## Who it is for

| Who | Why |
|---|---|
| Readers of books in foreign languages | Translate a whole book, or read bilingual text next to the original |
| Students and researchers | Translate articles and PDFs with the layout kept, add notes, export them |
| Language learners | Word trainer built from selected text, with spaced repetition |
| Anyone who cares about privacy | Local neural models: the text does not leave your computer |
| Translators and editors | Draft translation of DOCX, EPUB, FB2 with the original formatting |

## Quick start

| Platform | Steps |
|---|---|
| Windows | Install Python 3.12 x64. Run `Install Windows.cmd` once (creates `.venv` and installs `requirements.txt`), then run `Start Windows.cmd` |
| macOS | Create the environment once (see manual setup), then open `Запустить BookBridge.command` (the Russian file name means "Start BookBridge") |
| Manual | `python -m venv .venv`, then `.venv/bin/pip install -r requirements.txt` (Windows: `.venv\Scripts\python.exe -m pip install -r requirements.txt`), then `.venv/bin/python -m bookbridge.server` (Windows: `.venv\Scripts\python.exe -m bookbridge.server`) |

The browser opens at http://127.0.0.1:8765 (port: `app.port` in `config.json`). Closing the browser tab does not stop a running translation. Details for Windows: [docs/TRANSFER-WINDOWS.md](docs/TRANSFER-WINDOWS.md) (Russian).

## What translates

| Option | Examples | Network |
|---|---|---|
| Local models | TranslateGemma, HY-MT2, Index-Translate (llama.cpp), Argos Translate, Ollama | Not needed after the model is downloaded |
| Your own API | OpenAI, Gemini API, any OpenAI-compatible service, ChatGPT account | Needed, uses your key or sign-in |

The original is never changed: the translation is saved as a separate file in the same format (EPUB, DOCX, FB2, PDF, TXT).

## Features

- **Reading** PDF, EPUB, FB2, DOCX, TXT and DjVu: the page of the book is visible, zoom by wheel and pinch, A4, A5, "Book" and "Screen" sheets, pages, ribbon and scroll, thumbnails, bookmarks, notes, search, appearance settings.
- **Library**: upload, drag and drop, shelves, search, sorting, trash, covers, metadata, archive with restore.
- **Connected folders**, like Obsidian: point to a folder and its books appear on a shelf without copying and without duplicates. Also your own VPS (SFTP), WebDAV and Google Docs by link. Details: [connections](docs/CONNECTIONS.md).
- **Translation**: full, bilingual, or format change. Originals are not modified.
- **Word and phrase trainer**: cards from selected text, FSRS review schedule (a proven interval algorithm), export.
- **Phone app (PWA)**: install to the home screen; open books and the library work offline. Full installation and offline mode require HTTPS, see below.

## How to use

| Task | Where |
|---|---|
| Add a book | "Add" button or drag a file onto the shelf. The same file is not added twice |
| Folder, like Obsidian | "All books" → "Open folder…". Books are read in place, files are not copied or changed |
| Find books on the disk | "All books" → "Find books on this computer…" |
| Your VPS, Nextcloud, Google Docs | "All books" → "Set up folders…", type SFTP, WebDAV or Google Docs. Passwords go into a hidden field of the app |
| Google Drive | Install "Google Drive for desktop" and open its drive as a normal folder |
| Highlights and notes | Select text in a book. They are stored separately from the file; the original is not changed |
| Export | Book menu ⋯ → "Download and share": the original, only the notes, or a copy with the notes. The same items are in the reader's "View" panel |
| Backup | "Archive" → "Backup". Automatic every 7 days into `data/backups`. Keep a copy on another disk too |

How to translate a book:

1. Upload a PDF, DOCX, EPUB, FB2, TXT or DjVu file with a text layer.
2. Choose full translation, bilingual, or format change.
3. Choose the translator and model on the main screen. API connections and ChatGPT sign-in are there too. Address, key and model come from the configuration; the key is not included in its export.
4. Before a big book, run the short translation and speed test.
5. When it finishes, press "Download". If your embedded browser cannot save files, use **"Save to computer"**: the finished copy appears in the **"Готовые документы"** folder (the `app.exports_folder` setting) next to the app. A finished translation does not need to be run again.

## Models

The selected model is stored in the configuration. **TranslateGemma 4B** runs on a computer with 8 GB of RAM (checked on an Intel Mac with 8 GB). The 12B profile needs more memory and stays in the catalog for devices with enough memory or for an external API. The program never replaces the model silently.

The main screen has a start/stop button for the selected model. The "Models on this device" tab lets you download, resume a download, start, stop and delete a model. Only one model runs at a time. Start and stop are blocked while a book is being processed. Files are verified by SHA256, the engine listens only on 127.0.0.1 and is protected by a separate random key.

Basic offline translation with Argos is kept as a separate option. Install the language package for each language pair in the settings (for example en → ru). The quality of the basic packages can be noticeably lower than specialised large models.

Back-check is switched on separately. If the checking service is unavailable, the finished translation is still saved and the report says the check was not completed. The check does not guarantee that the meaning is accurate.

## Formats and layout

Input and output: PDF, DOCX, EPUB, FB2, TXT, DjVu. Full preservation of all formatting in every conversion is not guaranteed. DOCX/EPUB/FB2 saved in the same format reuse the original structure and images. Converting to another format may re-flow the layout; TXT keeps no styles or photos. For scans without a text layer, OCR is not connected yet. DjVu is handled through DjVuLibre; the bilingual result keeps the page image and puts the translation after it.

The "Aa" panel in the reader sets theme, typeface, size, spacing, margins, alignment and hyphenation for all books; PDF and DjVu get only themes because their layout is fixed.

The PDF reader uses a local copy of Mozilla PDF.js: text can be selected and searched, zoomed, and navigated by page. PDF scripts are not run.

## Settings and data

- `config.json`: the single source of settings, the model catalog, addresses and prompt templates.
- `data/secrets.json`: keys and sign-ins, file permissions 0600. Do not share this file.
- `data/`: books, progress, cache and downloaded models. Copy the whole app folder before moving it.
- `docs/PLAN.md`: queue of unfinished improvements (Russian), also shown in the interface.
- [Models and quality](docs/Модели-и-качество.md) (Russian): sources, comparison and limits.

Tested on Windows 10 x64 and macOS 13 Intel, Python 3.12. On another Mac you need your own Python virtual environment (`python3.12 -m venv .venv`, then `.venv/bin/pip install -r requirements.txt`) and a suitable llama.cpp build. The shipped engine is Intel x86_64, minimum macOS 13.3; Apple Silicon needs an arm64 build with a matching `runtime` entry in the configuration.

## Phone and other devices

By default the server listens only on 127.0.0.1 (the computer itself). Access from your home network is switched on manually with the "Phone access" button in the top bar. Each device signs in with a one-time code, and access can be revoked in the same place.

| Address | iPhone, iPad | Android | Offline |
|---|---|---|---|
| `http://127.0.0.1` on the computer itself | n/a | n/a | yes |
| `http://192.168.x.x` in the home network | shortcut in a separate window | shortcut only | no: the browser does not run the service worker (the app's background module) |
| `https://` (Tailscale, your own VPS) | yes | yes, installable | yes |

The library and the last `pwa.max_books` books in EPUB, FB2, DOCX and TXT open without a network. PDF is read in parts, so it is not available offline. Real installation on iPhone and Android has not been verified yet.

## For AI agents and scripts

BookBridge has a local HTTP API: a script or an AI agent can upload a book, start a translation job (full, bilingual or format change), poll its status and download the result. With a local model nothing leaves the computer.

- [docs/API.md](docs/API.md): the minimal flow with `curl` examples.
- [llms.txt](llms.txt): a short machine-readable description of the project.

## Tests

`.venv/Scripts/python.exe -m unittest discover -s tests -v` (macOS: `.venv/bin/python`). The automated API contract tests use stand-in local services and do not prove the quality of external models. The `docs/*live-test.json` files hold separate results of real generations, where they were run.

## Interface and extensions

The library and translation views switch without reloading. Books open from the library as a list or tiles. While reading, the top bars hide until you hover at the top, tap the centre or press Tab; the counter stays at the bottom. The book title is in the compact top bar, navigation is in a limited pop-up menu below the reader buttons. Visual acceptance on devices remains in the backlog.

Settings → "Interface look": main colour, font, text size, button size and corner radius. All screens, the icon and the PDF reader use `ui.theme` → generated `/theme.css` → shared components in `static/components.css`. Colours and states are computed on the server. Limits of the theme fields come from the server validation; there is no separate palette in CSS.

Settings → "Extensions": two local text tools available from the main screen. They can be switched on, off and checked. Discovery uses PyPA entry points, calls use Pluggy; the catalog, exact versions, trust, parameters and timeout are set in `plugins`. The package `extensions/text-tools` is installed through requirements.txt. Native packages need trust and run with the user's rights; a process with a timeout is not a sandbox. A public extension store, MCP and untrusted code are not connected yet. Contract and research: [docs/PLUGINS.md](docs/PLUGINS.md).

SSOT checks and the remaining limits are in `docs/SSOT.md` (Russian). Line counts before/after changes: `docs/code-metrics-current.json`. The full plan and priorities: `docs/PLAN.md` (Russian).

---

<sub>BookBridge was built by vibe coding (building together with AI). How such projects reach their first users and revenue: [GetVibeMoney](https://getvibemoney.com/).</sub>
