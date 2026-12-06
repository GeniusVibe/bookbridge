import json
import logging
import math
import pathlib
import re
import sqlite3
import threading
import time

from . import documents, jobs
from .settings import DATA, config, is_id, library_metadata_limit, reader_formats, replace_file, file_sha256 as _stream_sha256


LOCATION_LIMIT = 2048
LOCATION_PROTOCOL = 1
EPUB_CFI = re.compile(r"epubcfi\((.+)\)", re.DOTALL)
RESULT_FIELDS={'version','source_file_id','source_book_id','mode','source','target','provider','provider_label','configured_model','created','warnings'}
RESULT_VERSION=1


def page_formats(c=None):return reader_formats(c, False)  # fixed-layout engines (PDF.js): position is a page number


def location_formats(c=None):return reader_formats(c, True)  # reflowable engines (EPUB.js): position is a CFI


def init():
    with jobs.connection() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS books("
            "file_id TEXT PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, title TEXT NOT NULL, "
            "name TEXT NOT NULL, format TEXT NOT NULL, pages INT, characters INT, "
            "added REAL, opened REAL, position INT NOT NULL DEFAULT 0, search TEXT NOT NULL, "
            "location TEXT)"
        )
        columns = {row["name"] for row in c.execute("PRAGMA table_info(books)")}
        for name, definition in (("location", "TEXT"), ("author", "TEXT NOT NULL DEFAULT ''"),
                                 ("trashed", "INTEGER NOT NULL DEFAULT 0"), ("origin", "TEXT NOT NULL DEFAULT 'source'"),
                                 ("progress", "REAL NOT NULL DEFAULT 0")):
            if name not in columns:
                try:
                    c.execute(f"ALTER TABLE books ADD COLUMN {name} {definition}")
                except sqlite3.OperationalError:
                    if name not in {row["name"] for row in c.execute("PRAGMA table_info(books)")}:
                        raise
        c.execute('CREATE TABLE IF NOT EXISTS book_outputs(job_id TEXT NOT NULL,file_id TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(job_id,file_id))')
        c.execute('CREATE INDEX IF NOT EXISTS book_outputs_file ON book_outputs(file_id)')
        c.execute('CREATE TABLE IF NOT EXISTS location_writers(book_id TEXT,writer TEXT,seq INTEGER NOT NULL,data TEXT NOT NULL,PRIMARY KEY(book_id,writer))')


def validate_result(job_id,data):
    if not is_id(job_id) or not isinstance(data,dict) or set(data)!=RESULT_FIELDS or type(data['version']) is not int or data['version']!=RESULT_VERSION:raise ValueError('Некорректное происхождение результата.')
    if not is_id(data['source_file_id']) or data['mode'] not in ('full','bilingual','convert'):raise ValueError('Некорректный исходник результата.')
    if data['source_book_id'] is not None and (not is_id(data['source_book_id'])):raise ValueError('Некорректная исходная книга.')
    if any(not isinstance(data[k],str) for k in ('source','target','provider','provider_label')) or data['configured_model'] is not None and not isinstance(data['configured_model'],str) or type(data['created']) not in (int,float) or not math.isfinite(data['created']):raise ValueError('Некорректные сведения о переводе.')
    if not isinstance(data['warnings'],list) or any(not isinstance(w,str) for w in data['warnings']):raise ValueError('Некорректные примечания к результату.')


def _store_result(db,file_id,output):
    job_id,data=output;validate_result(job_id,data)
    db.execute('INSERT OR IGNORE INTO book_outputs VALUES(?,?,?)',(job_id,file_id,json.dumps(data,ensure_ascii=False)))


def _outputs(identities):
    result={};identities=list(identities)
    with jobs.connection() as db:
        for start in range(0,len(identities),500):
            chunk=identities[start:start+500]
            rows=db.execute('SELECT * FROM book_outputs WHERE file_id IN ('+','.join('?' for _ in chunk)+') ORDER BY rowid',chunk)
            for row in rows:
                try:data=json.loads(row['data']);validate_result(row['job_id'],data)
                except (ValueError,TypeError):
                    logging.warning('Stored result provenance is unreadable.');raise ValueError('Не удалось прочитать происхождение перевода.') from None
                result.setdefault(row['file_id'],[]).append({'job_id':row['job_id'],**data})
    return result


def _decode_location(raw):
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        logging.warning("Stored location is unreadable.")
        return None
    if not isinstance(value, dict):
        logging.warning("Stored location has unexpected shape.")
        return None
    return value


def _public(row,outputs=None,paged=None):
    pub = {k: row[k] for k in ("title", "name", "format", "pages",
                               "characters", "added", "opened", "position")}
    pub["id"] = row["file_id"]
    pub["location"] = _decode_location(row["location"])
    pub["author"] = row["author"]
    pub["trashed"] = bool(row["trashed"])
    pub["progress"] = row["progress"] or (row["position"] / max(1, (row["pages"] or 1) - 1) if row["format"] in (page_formats() if paged is None else paged) else 0)
    pub['origin']=row['origin'];pub['outputs']=_outputs([row['file_id']]).get(row['file_id'],[]) if outputs is None else outputs
    return pub


def register(file_id,output=None):
    if output is not None:validate_result(*output)
    directory=jobs.source_directory(file_id)
    if output is None and ((directory/jobs.RESULT_MARKER).exists() or (directory/jobs.RESULT_MARKER).is_symlink()):return get_book(file_id)
    meta = jobs.getfile(file_id)
    if meta.get("state") != "ready":
        raise ValueError("Файл не готов.")
    doc = jobs.document(file_id)
    name = meta["name"]
    fmt = meta["format"]
    pages = meta.get("pages")
    characters = meta.get("characters")
    original = jobs.original(file_id)
    sha = _stream_sha256(original)
    title, author = documents.card(original, name, doc.get("title"), doc.get("path", ""))
    now = time.time()
    search = (title + " " + author + " " + name).casefold()
    with jobs.connection() as c:
        if output is not None:
            source=c.execute('SELECT title,author FROM books WHERE file_id=?',(output[1]['source_book_id'],)).fetchone()
            if source:title=source['title'];author=source['author'];search=(title+' '+author+' '+name).casefold()
        c.execute(
            "INSERT OR IGNORE INTO books(file_id,sha256,title,name,format,pages,"
            "characters,added,opened,position,search,author) VALUES(?,?,?,?,?,?,?,?,?,0,?,?)",
            (file_id, sha, title, name, fmt, pages, characters, now, now, search,author),
        )
        row = c.execute("SELECT * FROM books WHERE sha256=?", (sha,)).fetchone()
        if row is not None and output is not None:
            _store_result(c,row['file_id'],output)
            if row['file_id']==file_id:c.execute("UPDATE books SET origin='output' WHERE file_id=?",(file_id,));row=c.execute('SELECT * FROM books WHERE file_id=?',(file_id,)).fetchone()
    if row is None:
        raise ValueError("Не удалось зарегистрировать книгу.")
    return _public(row)


def known(path):
    """The stored book with exactly these bytes: a repeated upload then adds nothing to the disk."""
    with jobs.connection() as c:row=c.execute("SELECT file_id FROM books WHERE sha256=?",(_stream_sha256(path),)).fetchone()
    return row["file_id"] if row else None


def take_back(book_id,file):
    """The same bytes came again: the book leaves the trash, and an original lost or damaged since is replaced."""
    directory=jobs.file_dir(book_id)
    if not (directory/jobs.LINK_FILE).is_file():
        kept=next(directory.glob("original.*"),None)
        if kept is None or _stream_sha256(kept)!=_stream_sha256(file):
            if kept is not None:kept.unlink()
            directory.mkdir(parents=True,exist_ok=True);replace_file(file,directory/file.name)
    return set_trashed(book_id,False)


def link_result(file_id,job_id,data):
    get_book(file_id)
    with jobs.connection() as db:_store_result(db,file_id,(job_id,data))
    return get_book(file_id)


def list_books(query="", trashed=False):
    if not isinstance(query, str):
        raise ValueError("Запрос должен быть строкой.")
    if type(trashed) is not bool:
        raise ValueError("Некорректный фильтр корзины.")
    q = query.strip()
    if len(q) > 200:
        raise ValueError("Запрос слишком длинный.")
    pattern = None
    params = (int(trashed),)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped.casefold()}%"
        params += (pattern,)
    sql = "SELECT * FROM books WHERE trashed=?"
    if pattern is not None:
        sql += " AND search LIKE ? ESCAPE '\\'"
    sql += " ORDER BY opened DESC, added DESC, file_id"
    with jobs.connection() as c:
        rows = c.execute(sql, params).fetchall()
    outputs=_outputs(r['file_id'] for r in rows);paged=page_formats()
    return {"books": [_public(r,outputs.get(r['file_id'],[]),paged) for r in rows]}


def get_book(book_id):
    if not is_id(book_id):
        raise ValueError("Книга не найдена.")
    with jobs.connection() as c:
        row = c.execute("SELECT * FROM books WHERE file_id=?", (book_id,)).fetchone()
    if row is None:
        raise ValueError("Книга не найдена.")
    return _public(row)


def update_details(book_id, title, author):
    limit = library_metadata_limit(config())
    for text, required in ((title, True), (author, False)):
        if not isinstance(text, str):
            raise ValueError("Проверьте название и автора книги.")
        try:
            length = len(text.encode('utf-16-le')) // 2
        except UnicodeError:
            raise ValueError("Проверьте название и автора книги.") from None
        if (length > limit or
                any(ord(ch) < 32 or ord(ch) == 127 for ch in text) or
                (required and not text.strip())):
            raise ValueError("Проверьте название и автора книги.")
    get_book(book_id)
    title, author = title.strip(), author.strip()
    with jobs.connection() as c:
        row = c.execute("SELECT name FROM books WHERE file_id=?", (book_id,)).fetchone()
        if row is None:
            raise ValueError("Книга не найдена.")
        search = (title + " " + author + " " + row["name"]).casefold()
        c.execute("UPDATE books SET title=?, author=?, search=? WHERE file_id=?",
                  (title, author, search, book_id))
        row = c.execute("SELECT * FROM books WHERE file_id=?", (book_id,)).fetchone()
    return _public(row)


def update_file(book_id, sha256, name, format, pages, characters):
    """A connected file changed in place: the row follows the new bytes, reading progress stays."""
    get_book(book_id)
    with jobs.connection() as c:
        c.execute("UPDATE books SET sha256=?,name=?,format=?,pages=?,characters=? WHERE file_id=?",
                  (sha256, name, format, pages, characters, book_id))


def set_trashed(book_id, trashed):
    if type(trashed) is not bool:
        raise ValueError("Некорректное состояние корзины.")
    get_book(book_id)
    with jobs.connection() as c:
        c.execute("UPDATE books SET trashed=? WHERE file_id=?", (int(trashed), book_id))
        row = c.execute("SELECT * FROM books WHERE file_id=?", (book_id,)).fetchone()
    if row is None:
        raise ValueError("Книга не найдена.")
    return _public(row)


def set_progress(book_id, value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Прогресс должен быть числом от 0 до 1.")
    get_book(book_id)
    with jobs.connection() as c:
        c.execute("UPDATE books SET progress=? WHERE file_id=?", (float(value), book_id))
    return {"id": book_id, "progress": float(value)}


def set_position(book_id, page):
    if type(page) is not int or isinstance(page, bool) or page < 0:
        raise ValueError("Страница должна быть неотрицательным целым числом.")
    get_book(book_id)
    meta = jobs.getfile(book_id)
    if meta.get("state") != "ready":
        raise ValueError("Документ не готов.")
    fmt = meta.get("format")
    max_pages = None
    if fmt in page_formats():
        mp = meta.get("pages")
        if isinstance(mp, int) and mp > 0:
            max_pages = mp
        else:
            max_pages = 0
    else:
        doc = jobs.document(book_id)
        blocks = doc.get("blocks", [])
        preview_size = config()["ui"]["preview_page_size"]
        max_pages = math.ceil(len(blocks) / preview_size) if blocks else 0
    if max_pages is not None and max_pages > 0 and page >= max_pages:
        raise ValueError("Страница вне диапазона.")
    if max_pages == 0 and page != 0:
        raise ValueError("Страница вне диапазона.")
    now = time.time()
    with jobs.connection() as c:
        c.execute("UPDATE books SET position=?, opened=? WHERE file_id=?",
                  (page, now, book_id))
        row = c.execute("SELECT * FROM books WHERE file_id=?", (book_id,)).fetchone()
    return _public(row)


def _validate_location(location):
    if type(location) is not dict:
        raise ValueError("Положение должно быть объектом с типом и значением.")
    if set(location) != {"type", "value"}:
        raise ValueError("Положение должно содержать только тип и значение.")
    if location["type"] != "epub_cfi":
        raise ValueError("Неизвестный тип положения.")
    value = location["value"]
    if type(value) is not str:
        raise ValueError("Значение положения должно быть строкой.")
    if len(value) > LOCATION_LIMIT:
        raise ValueError("Положение слишком длинное.")
    if any(ord(ch) < 32 or ord(ch)==127 for ch in value):
        raise ValueError("Положение содержит недопустимые символы.")
    match = EPUB_CFI.fullmatch(value)
    if match is None or not match.group(1).strip():
        raise ValueError("Положение должно быть записано в виде epubcfi(...).")
    return {"type": "epub_cfi", "value": value}


def set_location(book_id, location, *, writer=None, seq=None):
    get_book(book_id)
    meta = jobs.getfile(book_id)
    if meta.get("state") != "ready":
        raise ValueError("Документ не готов.")
    if meta.get("format") not in location_formats():
        raise ValueError("Формат книги не поддерживает положение.")
    body = json.dumps(_validate_location(location), ensure_ascii=False)
    ordered=writer is not None or seq is not None
    if ordered and (not is_id(writer) or type(seq) is not int or not 1<=seq<=2**53-1):raise ValueError('Неверный номер записи позиции.')
    now = time.time()
    with jobs.connection() as c:
        c.execute('BEGIN IMMEDIATE');receipt=None;applied=True
        if ordered:
            receipt=c.execute('SELECT seq,data FROM location_writers WHERE book_id=? AND writer=?',(book_id,writer)).fetchone()
            if receipt and seq==receipt['seq'] and receipt['data']!=body:raise ValueError('Этот номер записи позиции уже использован с другим содержимым.')
            applied=receipt is None or seq>receipt['seq']
        if applied:
            c.execute("UPDATE books SET location=?, opened=? WHERE file_id=?",(body,now,book_id))
            if ordered:
                c.execute('INSERT OR REPLACE INTO location_writers(book_id,writer,seq,data) VALUES(?,?,?,?)',(book_id,writer,seq,body));receipt={'seq':seq,'data':body}
        row = c.execute("SELECT * FROM books WHERE file_id=?", (book_id,)).fetchone()
    if row is None:
        raise ValueError("Книга не найдена.")
    result=_public(row)
    if ordered:
        try:accepted=_validate_location(json.loads(receipt['data']))
        except (ValueError,TypeError):logging.warning('Stored location receipt is unreadable');raise ValueError('Не удалось прочитать подтверждение позиции.') from None
        result['write']={'writer':writer,'seq':receipt['seq'],'location':accepted,'applied':applied}
    return result


def save_location(body):
    if type(body) is not dict or set(body) not in ({'id','location'},{'id','location','writer','seq'}) or 'writer' in body and body['writer'] is None:raise ValueError('Укажите книгу, позицию и полный номер записи.')
    return set_location(body['id'],body['location'],writer=body.get('writer'),seq=body.get('seq'))


def backfill():
    root = DATA / "files"
    added = 0
    failed = 0
    if not root.exists():
        return {"added": added, "failed": failed}
    entries = sorted(p for p in root.iterdir()
                     if p.is_dir() and is_id(p.name))
    for directory in entries:
        file_id = directory.name
        try:
            if directory.is_symlink():
                raise ValueError("Недопустимая ссылка на каталог.")
            try:
                directory.resolve().relative_to(root.resolve())
            except ValueError:
                raise ValueError("Каталог вне данных.")
            if (directory/jobs.RESULT_MARKER).exists() or (directory/jobs.RESULT_MARKER).is_symlink():continue
            with jobs.connection() as c:
                exists = c.execute("SELECT 1 FROM books WHERE file_id=?",
                                   (file_id,)).fetchone()
            if exists:
                continue
            if not (directory / "meta.json").exists():
                continue
            meta = jobs.getfile(file_id)
            if meta.get("state") == "reading":  # cut off by a crash: the original is here, so read it again
                threading.Thread(target=jobs.analyse,args=(file_id,jobs.original(file_id),meta["name"]),daemon=True).start()
            if meta.get("state") != "ready":
                continue
            row = register(file_id)
            if row["id"] == file_id:
                added += 1
        except (ValueError, OSError, KeyError, TypeError) as exc:
            logging.warning("Backfill failed for %s (%s)", file_id, type(exc).__name__)
            failed += 1
    return {"added": added, "failed": failed}


def validate(c):
    documents.metadata_rules(c)


def backfill_metadata():
    """Один раз при старте: книгам, у которых название осталось именем файла, подставить название и автора из файла.
    Правка человека (название отличается от имени файла) не затрагивается; оригиналы только читаются."""
    with jobs.connection() as c:
        rows = c.execute("SELECT file_id,title,author,name,origin FROM books").fetchall()
    names = {row["file_id"]: row["name"] for row in rows}
    changes, failed = [], 0
    for row in rows:
        if row["origin"] != "source" or row["title"] != pathlib.Path(row["name"]).stem:
            continue
        try:
            try:
                doc = jobs.document(row["file_id"])
            except (OSError, ValueError):
                doc = {}
            title, author = documents.card(jobs.original(row["file_id"]), row["name"], doc.get("title"), doc.get("path", ""))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            logging.warning("Metadata backfill failed for %s (%s)", row["file_id"], type(exc).__name__)
            failed += 1
            continue
        author = row["author"] or author
        if (title, author) != (row["title"], row["author"]):
            changes.append((row["file_id"], row["title"], title, author))
    renamed = {file_id: (old, title, author) for file_id, old, title, author in changes}
    updated = 0
    with jobs.connection() as c:
        # A translation keeps the title of its source book: follow the source when it still carried the old file name.
        for row in (r for r in rows if r["origin"] == "output"):
            for (data,) in c.execute("SELECT data FROM book_outputs WHERE file_id=?", (row["file_id"],)).fetchall():
                old, title, author = renamed.get(json.loads(data).get("source_book_id"), (None, None, None))
                if old is not None and old == row["title"]:
                    changes.append((row["file_id"], old, title, row["author"] or author))
        for file_id, old, title, author in changes:
            # The old title in WHERE guards against a manual edit made while the scan was running.
            search = (title + " " + author + " " + names[file_id]).casefold()
            updated += c.execute("UPDATE books SET title=?,author=?,search=? WHERE file_id=? AND title=?", (title, author, search, file_id, old)).rowcount
    return {"updated": updated, "failed": failed}


def startup():
    """Hook «startup» of the library row: tables, then books found on disk, then titles taken from the files."""
    init()
    summary = backfill()
    if summary["failed"] > 0:
        logging.warning("library backfill: не добавлено книг: %s", summary["failed"])
    backfill_metadata()
