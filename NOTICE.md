# Используемые открытые компоненты

Приложение использует зрелые компоненты; лицензии зависимостей сохраняются в установленных пакетах и поставляемых каталогах.

- Mozilla PDF.js 6.4.299 — Apache-2.0, `static/reader/pdfjs/LICENSE`; встроенные шрифты Foxit и Liberation — `static/reader/pdfjs/standard_fonts/LICENSE_FOXIT`, `LICENSE_LIBERATION`.
- epub.js (FuturePress) — BSD-2-Clause, `static/reader/epubjs/license`.
- JSZip 3.10.2 — MIT (выбрана из двойной MIT/GPLv3), `static/reader/jszip/LICENSE.markdown`; включает pako — MIT.
- llama.cpp b11724 — MIT; не входит в репозиторий, скачивается в `vendor/llama/` вместе со своим `LICENSE`.
- Gemini CLI (`@google/gemini-cli`, `vendor/gemini-cli/package.json`) — Apache-2.0; устанавливается через npm, по желанию пользователя.
- DjVuLibre 3.5.30 — GPL; исходный архив: https://sourceforge.net/projects/djvu/files/DjVuLibre/3.5.30/. Не входит в репозиторий, устанавливается отдельно.
- PyMuPDF — AGPL / коммерческая лицензия: https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright.
- python-docx — MIT; lxml — BSD; Pillow — HPND; ReportLab — BSD; PyJWT — MIT; cryptography — Apache/BSD; CTranslate2 — MIT; SentencePiece — Apache-2.0; paramiko — LGPL-2.1; Pyphen — GPL/LGPL/MPL (на выбор); pluggy, fsrs, fonttools, Brotli — MIT; py3langid — BSD. Тестовая зависимость jsdom — MIT.
- Argos Translate — MIT/CC0 для кода; происхождение и условия конкретного пакета смотрите в `data/models/en_ru/README.md` и метаданных.
- TranslateGemma — Gemma Terms: https://ai.google.dev/gemma/terms; локальная GGUF-квантизация сообщества указана в каталоге конфигурации.
- HY-MT2 — Apache-2.0, официальный каталог Tencent.
- Index-Translate 2B — Apache-2.0, карточка модели на Hugging Face.
- Облачные сервисы (OpenAI, Gemini API, совместимые API, вход через аккаунт ChatGPT) подключает сам пользователь своим ключом или аккаунтом; их условия использования действуют напрямую между пользователем и провайдером. Модели и ключи в репозиторий не входят.

Код BookBridge распространяется по лицензии AGPL-3.0 (файл `LICENSE`), совместимой с PyMuPDF. Репозиторий не содержит личных данных, моделей и движков: папка `data/` и сборки llama.cpp устанавливаются локально. Условия весов моделей задаются их авторами и не совпадают с лицензией кода.
