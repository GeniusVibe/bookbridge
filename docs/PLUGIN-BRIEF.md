# Контракт встроенного плагина BookBridge

Рабочая памятка для параллельной разработки плагинов. Python 3.12, `http.server`, SQLite, ES-модули без сборки.

## Как плагин подключается

1. Строка в `config.json → plugins.builtins`:
   `{id, label, enabled, required:false, module, namespace, files:[все ваши файлы], requires:[...], routes:'/api/<id>/', hooks:{startup:'fn',job_done:'fn'}, validator:'fn', boot:'plugins/x.mjs'}`.
2. Python: `bookbridge/<module>.py` с `get(self,path,q,services)` и `post(self,path,q,services)`. Образец: `bookbridge/workspace_api.py` (`self.body()`, `self.result(obj)`, `services.library`, `services.jobs`, `services.config()`). Ошибка для человека: `ValueError('по-русски')`. Неизвестный путь: `self.result({'error':'Не найдено.'},404)`. `validator(c)` вызывается при каждой проверке конфига и бросает `ValueError`.
3. Экран в навигации: строка `ui.navigation` `{id,label,icon,plugin,module:'plugins/x.mjs'}`. Модуль экспортирует `mount(root,ctx)` и возвращает `{show(){...}}`. Экран монтируется один раз.
4. Плагин без экрана: `boot:'plugins/x.mjs'`, модуль экспортирует `install(ctx)`.
5. `ctx`: `{api,node,toast,copy,icon,dialog,config,openBook,refreshLibrary,slot}`. `dialog` строит общее окно с заголовком и кнопкой закрытия. `slot('library-actions')` — место в панели библиотеки, `slot('top-actions')` — в верхней панели. `api(path,body?)` — запрос JSON.
6. Статика: файлы из `files` под `static/plugins/` отдаются на `/plugins/...`, пока плагин включён. Свой CSS — `static/plugins/x.css`, подключается из модуля через `<link rel="stylesheet">`. В CSS работают `@media (--compact)` и `(--regular)`, только токены `var(--color-*)`, `var(--space-*)`; фиксированных цветов нет.
7. Значки: `icons` в `static/app.js` (`cards, plus, folder, sort, speaker, check, upload` уже есть). Новый значок просите у владельца интерфейса.
8. Сузить полку: `shelf.libraryScope={key,test}` на элементе библиотеки. `test(book)` решает, видна ли книга, `key` меняется вместе с условием, иначе полка не перерисуется. Корзина всегда показывает всё. `null` снимает ограничение.
9. После отрисовки полка шлёт событие `library-rendered` с `detail:{total,query,trash}`: так плагин рисует своё приветствие или счётчик, не читая разметку.
10. Высота окна на телефоне: `data-sheet-state="expanded"` на `<dialog>` открывает длинное окно сразу на всю высоту. Без атрибута действует `ui.sheets.default_state`.
11. Окно книги: перед открытием полка шлёт на своём элементе событие `library-book-dialog` с `detail:{book,form}`. Плагин дополняет `form` своими строками; окно закроется и исчезнет вместе с ними. Кнопки внутри — с `type="button"`, иначе они отправят форму.

## Правила

- Правила проекта: `AGENTS.md`, `docs/PLAN.md` (раздел «Постоянные принципы»), `docs/SSOT.md`. Плотный стиль кода как в соседних файлах, минимум строк, без новых фреймворков.
- Всё, что видит человек, и все пределы лежат в `config.json` в разделе плагина. Подписи на русском. Логика читает конфиг, а не константы.
- `config.json` менять только короткой правкой: прочитать файл, изменить свои ключи, записать сразу (`json.dumps(c,ensure_ascii=False,indent=2)+'\n'`, `newline='\n'`). Файл целиком из памяти не писать: параллельно работают другие.
- Каждый работает только в своих файлах. Чужой файл нужен — опишите правку в отчёте, а не вносите её.
- Настоящие данные `data/` и `samples/` не менять и не удалять. Тесты работают во временных папках, как `tests/test_library.py`.
- Сервер на порту 8765 не трогать и не перезапускать. Для проверки поднимать свой на другом порту с временными данными.
- Секреты только через `settings.put_secret`/`secrets()`, никогда в экспорте, логах и `config.json`. Настоящих паролей и ключей нет и не вводить.
- Python: `.venv\Scripts\python.exe -m unittest tests.test_x`. DOM: `node --test tests/x_dom.cjs` с `BOOKBRIDGE_TEST_MODULES=<абсолютный путь>\tests\node_modules\jsdom`.
- Символические ссылки на этой Windows создать нельзя (WinError 1314): такие тесты пропускать через `skipTest`.
- Общий набор тестов может падать из-за чужих незавершённых правок: запускайте свои тесты.
- Не выдавать непроверенное за работающее. В отчёте: файлы, что проверено, что не проверено, какие правки нужны в чужих файлах.
