# Расширения BookBridge: контракт v1

Решение от 21 октября 2026 года. Механизм Python — Pluggy, обнаружение пакетов — стандарт PyPA entry points с группой `bookbridge.plugins`. Не изобретаем собственный загрузчик модулей по файловым путям. Совместимый плагин должен реализовывать контракт BookBridge; расширения pytest или Calibre напрямую не подходят.

Первый ограниченный контракт: `bookbridge_inspect_text(text, language, options)` → небольшой JSON-объект. API `1`, однозначный идентификатор entry point, имя и точная версия установленного дистрибутива задаются в `config.json.plugins.catalog`. Выполнение — только для явно включённого и доверенного пакета. Простое обнаружение пакета не импортирует его код. Несовместимость, дубликаты, пустые и неправильные результаты считаются ошибкой.

Два пробных адаптера в отдельном устанавливаемом пакете `extensions/text-tools`: py3langid для определения языка и Pyphen для словарных переносов. Это открытые библиотеки, обёрнутые нашим небольшим адаптером, а не готовый публичный каталог плагинов BookBridge. Переносы пока показываются для проверки; исходные документы не меняются. Определение языка — подсказка, не доказательство качества перевода.

Обработчик запускается отдельным Python-процессом без API-ключей в окружении, с ограничением времени и одного одновременного вызова. Передаются текст, язык, параметры `options` и метаданные выбранного пакета; секреты в `options` запрещены. Ответ ограничен 65 536 байт во время чтения, stderr не возвращается, по завершении и тайм-ауту завершается группа дочерних процессов. Это защита основного процесса от обычного сбоя, **не песочница**: доверенный нативный код имеет права текущего пользователя и может намеренно выйти из группы процессов. Установка непроверенных Python-пакетов не поддерживается через веб-интерфейс. Разрешать недоверенные расширения можно только после отдельной реализации и проверки системной изоляции или WASM/WASI, ограничений файловой системы, сети и ресурсов.

MCP рассматривается для подключения внешних словарей и хранилищ через уже существующий протокол. MCP сам не изолирует сервер и не заменяет API читалки/экспортёра. Референсные MCP-серверы не считаются автоматически пригодными для production. Следующий контракт после проверки v1 — переводчики, затем форматы, словари и хранение. Ключи, очередь, книги и миграции остаются у ядра. Интерфейс расширений использует общий components.css и ui.theme. Выключение плагина сохраняет книги и переводы.

Источники:
- Pluggy: https://pluggy.readthedocs.io/en/stable/
- PyPA entry points: https://packaging.python.org/en/latest/specifications/entry-points/
- MCP: https://modelcontextprotocol.io/specification/2025-11-25/architecture
- Предупреждение референсных серверов: https://github.com/modelcontextprotocol/servers
- py3langid: https://github.com/adbar/py3langid
- Pyphen: https://pyphen.org/

Кандидаты следующего этапа, исследованы 29 октября 2026; пока не установлены и не объявлены интегрированными:

- Архив: профиль BagIt 1.0 (RFC 8493, информационный RFC) для неизменённых файлов и контрольных сумм; метаданные BookBridge отдельным версионированным документом. Перед внедрением проверить совместимость bagit-python на временных книгах, ограничения ZIP и атомарное восстановление. Внешние fetch.txt не загружать. Контрольные суммы подтверждают целостность, не доверенность отправителя. [RFC](https://www.rfc-editor.org/info/rfc8493/), [реализация](https://github.com/LibraryOfCongress/bagit-python), [ограничения ZIP](https://docs.python.org/3.12/library/zipfile.html).
- Тренажёр: py-fsrs (MIT, Python ≥3.10) как алгоритм расписания повторений; базовый режим не требует оптимизатора Torch. Отдельный плагин словаря должен хранить карточки и историю отдельно от оригиналов. [Исходники](https://github.com/open-spaced-repetition/py-fsrs).
- Читалка: временно скрываемое управление с предсказуемым восстановлением, компактные действия и приоритет содержимого — ориентиры [Apple Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars), [Layout](https://developer.apple.com/design/human-interface-guidelines/layout) и [Books для Mac](https://support.apple.com/en-sa/guide/books/ibks5f526382/mac). Это рекомендации UI, не утверждение об использовании нативных компонентов Apple.

## Встроенные плагины

Таблица описывает доверенные модули из `config.json → plugins.builtins`. Контракт: [PLUGIN-BRIEF.md](PLUGIN-BRIEF.md). Выключение необязательного плагина убирает маршруты, файлы и экран; его данные остаются.

| Плагин | Что делает | Настройки | Код | Обязателен |
|---|---|---|---|---|
| `sources` | Папки, SFTP, WebDAV, Google Docs по ссылке, поиск книг на диске | `sources` | `sources.py`, `source_adapters.py`, `plugins/sources.*` | нет |
| `trainer` | Слова и выражения из книг, повторения через готовый FSRS, экспорт | `trainer` | `trainer.py`, `plugins/trainer.*`, `reader/trainer-capture.mjs` | нет |
| `library_archive` | Архив библиотеки и книги, восстановление, резервные копии, OPDS | `library_archive` | `library_archive.py`, `plugins/library-archive.*` | нет |
| `pwa` | Манифест и service worker (фоновый модуль кэша) | `pwa` | `pwa.py`, `plugins/pwa.mjs`, `plugins/pwa-sw.js` | нет |
| `devices` | Вход телефона и планшета по коду, включается вручную | `app.network`, `ui.devices` | `devices.py`, `plugins/devices.*` | нет |
| `reader_fonts` | Свои шрифты WOFF2, OTF, TTF | `ui.reader.addons.fonts` | `reader_fonts.py`, `reader/reader-fonts.mjs` | нет |
| `reader_anchors` | Опорные буквы (жирное начало слова) только на экране | `ui.reader.addons.anchors` | `reader_anchors.py`, `reader/anchor-letters.mjs` | нет |
| `library_results` | Готовые переводы на полке рядом с оригиналом | `ui.library` | `library_results.py` | нет |

Обязательные модули (`workspace`, `documents`, `jobs`, `providers`, `model_manager`, `auth`, `library`, `covers`, `reader_books`, `reader_settings`, `bookmarks`, `annotations`) держат данные и контракты, выключить их нельзя.

Дополнения читалки живут отдельно: `ui.reader.addons` задаёт порядок и включение, `ui.reader.engines` отвечает за движки PDF и EPUB. Как отдельные файлы там лежат масштаб листа (`zoom.mjs`), подложка стола (`backdrops.mjs`), миниатюра перехода (`page-preview.mjs`).
