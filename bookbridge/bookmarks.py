import json
import logging
import re
import threading
import time
import uuid

from . import jobs
from . import library
from .settings import config, is_id

_LOCK = threading.RLock()


def init():
    with _LOCK:
        with jobs.connection() as c:
            c.execute(
                "CREATE TABLE IF NOT EXISTS reader_bookmarks("
                "id TEXT PRIMARY KEY, book_id TEXT NOT NULL, location TEXT NOT NULL, "
                "label TEXT NOT NULL, created REAL NOT NULL, "
                "UNIQUE(book_id, location))"
            )


def _validate_label(label):
    if not isinstance(label, str):
        raise ValueError("Название закладки должно быть строкой.")
    label = label.strip()
    if not label or len(label) > config()['ui']['reader']['bookmark_label_max_chars']:
        raise ValueError("Название закладки пустое или слишком длинное.")
    if any(ord(ch) < 32 for ch in label):
        raise ValueError("Название закладки содержит недопустимые символы.")
    return label


def _validate_location(location, meta):
    if type(location) is not dict or set(location) != {"type", "value"}:
        raise ValueError("Положение должно быть объектом с типом и значением.")
    fmt = meta.get("format")
    if fmt in library.page_formats():
        if location["type"] != "pdf_page":
            raise ValueError("Неизвестный тип положения.")
        value = location["value"]
        if type(value) is not int or isinstance(value, bool) or value < 0:
            raise ValueError("Страница должна быть неотрицательным целым числом.")
        pages = meta.get("pages")
        if type(pages) is not int or isinstance(pages, bool) or pages <= 0:
            raise ValueError("Число страниц документа неизвестно.")
        if value >= pages:
            raise ValueError("Страница вне диапазона.")
        return {"type": "pdf_page", "value": value}
    if fmt in library.location_formats():
        if location["type"] != "epub_cfi":
            raise ValueError("Неизвестный тип положения.")
        return library._validate_location(location)
    raise ValueError("Формат книги не поддерживает закладки.")


def _public_marks(book_id):
    with jobs.connection() as c:
        rows = c.execute(
            "SELECT id, location, label, created FROM reader_bookmarks "
            "WHERE book_id=? ORDER BY created, id", (book_id,)
        ).fetchall()
    marks = []
    for row in rows:
        try:
            location = json.loads(row["location"])
        except (TypeError, ValueError):
            logging.warning("Stored bookmark location is unreadable.")
            continue
        marks.append({"id": row["id"], "location": location,
                      "label": row["label"], "created": row["created"]})
    return {"book_id": book_id, "marks": marks}


def list_marks(book_id):
    library.get_book(book_id)
    return _public_marks(book_id)


def save_mark(body):
    if type(body) is not dict or set(body) != {"id", "location", "label"}:
        raise ValueError("Закладка должна содержать идентификатор, положение и название.")
    book_id = body["id"]
    library.get_book(book_id)
    meta = jobs.getfile(book_id)
    if meta.get("state") != "ready":
        raise ValueError("Документ не готов.")
    if meta.get("format") not in library.page_formats() + library.location_formats():
        raise ValueError("Формат книги не поддерживает закладки.")
    location = _validate_location(body["location"], meta)
    label = _validate_label(body["label"])
    with jobs.connection() as c:
        c.execute(
            "INSERT INTO reader_bookmarks(id, book_id, location, label, created) "
            "VALUES(?,?,?,?,?) "
            "ON CONFLICT(book_id, location) DO UPDATE SET label=excluded.label",
            (uuid.uuid4().hex, book_id, json.dumps(location, ensure_ascii=False),
             label, time.time()),
        )
    return _public_marks(book_id)


def remove_mark(body):
    if type(body) is not dict or set(body) != {"id", "mark_id"}:
        raise ValueError("Запрос должен содержать книгу и закладку.")
    book_id = body["id"]
    mark_id = body["mark_id"]
    library.get_book(book_id)
    if not is_id(mark_id):
        raise ValueError("Закладка не найдена.")
    with jobs.connection() as c:
        cur = c.execute("DELETE FROM reader_bookmarks WHERE id=? AND book_id=?",
                        (mark_id, book_id))
        if cur.rowcount == 0:
            raise ValueError("Закладка не найдена.")
    return _public_marks(book_id)

