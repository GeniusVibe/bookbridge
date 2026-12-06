# Используемые открытые компоненты

Приложение использует зрелые компоненты; лицензии зависимостей сохраняются в установленных пакетах и поставляемых каталогах.

- Mozilla PDF.js 6.4.299 — Apache-2.0, `static/reader/pdfjs/LICENSE`.
- llama.cpp b11724 — MIT, `vendor/llama/llama-b11724/LICENSE`.
- DjVuLibre 3.5.30 — GPL; исходный архив: https://sourceforge.net/projects/djvu/files/DjVuLibre/3.5.30/. Не входит в репозиторий, устанавливается отдельно.
- PyMuPDF — AGPL / коммерческая лицензия: https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright.
- python-docx — MIT; lxml — BSD; Pillow — HPND; ReportLab — BSD; PyJWT — MIT; cryptography — Apache/BSD; CTranslate2 — MIT; SentencePiece — Apache-2.0.
- Argos Translate — MIT/CC0 для кода; происхождение и условия конкретного пакета смотрите в `data/models/en_ru/README.md` и метаданных.
- TranslateGemma — Gemma Terms: https://ai.google.dev/gemma/terms; локальная GGUF-квантизация сообщества указана в каталоге конфигурации.
- HY-MT2 — Apache-2.0, официальный каталог Tencent.

Код BookBridge распространяется по лицензии AGPL-3.0 (файл `LICENSE`), совместимой с PyMuPDF. Репозиторий не содержит личных данных, моделей и движков: папка `data/` и сборки llama.cpp устанавливаются локально. Условия весов моделей задаются их авторами и не совпадают с лицензией кода.
