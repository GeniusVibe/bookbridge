"""Tests for bookbridge.bookmarks against a real temporary SQLite database."""

import json
import sqlite3
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from bookbridge import bookmarks, jobs, library

try:  # PyMuPDF >= 1.24.3
    import pymupdf as fitz
except ImportError:  # pragma: no cover - legacy module name
    try:
        import fitz
    except ImportError:  # pragma: no cover - optional dependency
        fitz = None


PDF_PAGES = 3
PREVIEW_PAGE_SIZE = 40
PARAGRAPHS = 105  # ceil(105 / 40) == 3 preview pages for TXT books
CFI_ONE = {"type": "epub_cfi", "value": "epubcfi(/6/4!/4/2/2/1:0)"}
CFI_TWO = {"type": "epub_cfi", "value": "epubcfi(/6/8!/4/2)"}


class BookmarkTests(unittest.TestCase):
    def test_label_limit_follows_configuration(self):
        book_id=self.create_txt_book()
        cfg={"ui":{"reader":{"bookmark_label_max_chars":5}}}
        with patch.object(bookmarks,"config",return_value=cfg):
            bookmarks.save_mark({"id":book_id,"location":dict(CFI_ONE),"label":"12345"})
            with self.assertRaises(ValueError):
                bookmarks.save_mark({"id":book_id,"location":dict(CFI_ONE),"label":"123456"})
        self.assertEqual(bookmarks.list_marks(book_id)["marks"][0]["label"],"12345")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / "files").mkdir()
        self.patches = [
            patch.object(jobs, "DATA", self.root),
            patch.object(jobs, "DB", self.root / "library.sqlite3"),
            patch.object(library, "DATA", self.root),
            patch.object(
                library,
                "config",
                lambda: {"ui": {"preview_page_size": PREVIEW_PAGE_SIZE}},
            ),
        ]
        for item in self.patches:
            item.start()
        jobs.init()
        library.init()
        bookmarks.init()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    # ------------------------------------------------------------------ fixtures

    def create_txt_book(self):
        book_id = uuid.uuid4().hex
        directory = jobs.file_dir(book_id)
        directory.mkdir(parents=True)
        original = directory / "original.txt"
        original.write_text(
            "\n\n".join(
                f"Bookmark paragraph {number} of {book_id}."
                for number in range(1, PARAGRAPHS + 1)
            ),
            encoding="utf-8",
        )
        jobs.analyse(book_id, original, f"Bookmarks {book_id}.txt")
        public = library.register(book_id)
        self.assertEqual(public["format"], "txt")
        self.assertEqual(public["position"], 0)
        self.assertIsNone(public["location"])
        return book_id

    def create_pdf_book(self):
        if fitz is None:
            self.skipTest("PyMuPDF is not installed")
        book_id = uuid.uuid4().hex
        directory = jobs.file_dir(book_id)
        directory.mkdir(parents=True)
        original = directory / "original.pdf"
        document = fitz.open()
        try:
            for number in range(PDF_PAGES):
                page = document.new_page()
                page.insert_text(
                    (72, 72),
                    f"Bookmark fixture {book_id} page {number + 1}",
                )
            document.save(str(original))
        finally:
            document.close()
        jobs.analyse(book_id, original, f"Bookmarks {book_id}.pdf")
        public = library.register(book_id)
        self.assertEqual(public["format"], "pdf")
        self.assertEqual(public["pages"], PDF_PAGES)
        return book_id

    # ------------------------------------------------------------------- helpers

    def snapshot(self, book_id):
        """Full state of the book row plus its stored bookmark rows."""
        with jobs.connection() as connection:
            book = connection.execute(
                "SELECT position, opened, location FROM books WHERE file_id=?",
                (book_id,),
            ).fetchone()
            marks = connection.execute(
                "SELECT id, location, label, created FROM reader_bookmarks "
                "WHERE book_id=? ORDER BY created, id",
                (book_id,),
            ).fetchall()
        self.assertIsNotNone(book)
        return dict(book), [dict(row) for row in marks]

    def mark_count(self, book_id):
        with jobs.connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total FROM reader_bookmarks WHERE book_id=?",
                (book_id,),
            ).fetchone()
        return row["total"]

    # --------------------------------------------------------------------- tests

    def test_save_list_remove_round_trip(self):
        book_id = self.create_txt_book()

        saved = bookmarks.save_mark(
            {"id": book_id, "location": dict(CFI_ONE), "label": "  Chapter one  "}
        )
        self.assertEqual(saved["book_id"], book_id)
        self.assertEqual(len(saved["marks"]), 1)
        mark = saved["marks"][0]
        self.assertRegex(mark["id"], r"^[a-f0-9]{32}$")
        self.assertEqual(mark["location"], CFI_ONE)
        self.assertEqual(mark["label"], "Chapter one")
        self.assertIsInstance(mark["created"], float)

        self.assertEqual(bookmarks.list_marks(book_id), saved)

        removed = bookmarks.remove_mark({"id": book_id, "mark_id": mark["id"]})
        self.assertEqual(removed, {"book_id": book_id, "marks": []})
        self.assertEqual(bookmarks.list_marks(book_id)["marks"], [])
        self.assertEqual(self.mark_count(book_id), 0)

    def test_marks_persist_across_reconnect(self):
        book_id = self.create_txt_book()
        saved = bookmarks.save_mark(
            {"id": book_id, "location": dict(CFI_ONE), "label": "One"}
        )
        mark = saved["marks"][0]

        bookmarks.init()  # must be idempotent on an existing database

        reopened = sqlite3.connect(str(jobs.DB), timeout=5)
        try:
            reopened.row_factory = sqlite3.Row
            rows = reopened.execute(
                "SELECT id, book_id, location, label FROM reader_bookmarks "
                "WHERE book_id=?",
                (book_id,),
            ).fetchall()
        finally:
            reopened.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], mark["id"])
        self.assertEqual(rows[0]["book_id"], book_id)
        self.assertEqual(rows[0]["label"], "One")
        self.assertEqual(bookmarks.list_marks(book_id)["marks"], saved["marks"])

        bookmarks.remove_mark({"id": book_id, "mark_id": mark["id"]})
        reopened = sqlite3.connect(str(jobs.DB), timeout=5)
        try:
            remaining = reopened.execute(
                "SELECT COUNT(*) FROM reader_bookmarks WHERE book_id=?",
                (book_id,),
            ).fetchone()[0]
        finally:
            reopened.close()
        self.assertEqual(remaining, 0)

    def test_duplicate_location_keeps_id_and_created(self):
        book_id = self.create_txt_book()
        first = bookmarks.save_mark(
            {"id": book_id, "location": dict(CFI_ONE), "label": "First"}
        )["marks"][0]
        second = bookmarks.save_mark(
            {"id": book_id, "location": dict(CFI_ONE), "label": "Second"}
        )["marks"]

        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]["id"], first["id"])
        self.assertEqual(second[0]["created"], first["created"])
        self.assertEqual(second[0]["label"], "Second")
        self.assertEqual(self.mark_count(book_id), 1)

        bookmarks.save_mark(
            {"id": book_id, "location": dict(CFI_TWO), "label": "Elsewhere"}
        )
        self.assertEqual(self.mark_count(book_id), 2)
        self.assertEqual(len(bookmarks.list_marks(book_id)["marks"]), 2)

    def test_duplicate_pdf_page_keeps_id_and_created(self):
        pdf_id = self.create_pdf_book()
        location = {"type": "pdf_page", "value": 1}
        first = bookmarks.save_mark(
            {"id": pdf_id, "location": dict(location), "label": "First"}
        )["marks"][0]
        second = bookmarks.save_mark(
            {"id": pdf_id, "location": dict(location), "label": "Second"}
        )["marks"]

        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]["id"], first["id"])
        self.assertEqual(second[0]["created"], first["created"])
        self.assertEqual(second[0]["label"], "Second")
        self.assertEqual(self.mark_count(pdf_id), 1)

    def test_concurrent_saves_of_same_location_leave_one_row(self):
        book_id = self.create_txt_book()
        location = {"type": "epub_cfi", "value": "epubcfi(/6/4!/4/2/6)"}
        workers = 4
        barrier = threading.Barrier(workers)
        guard = threading.Lock()
        errors = []
        results = []

        def save():
            try:
                barrier.wait(timeout=15)
                result = bookmarks.save_mark(
                    {"id": book_id, "location": dict(location), "label": "Racing"}
                )
            except BaseException as exc:  # noqa: BLE001 - report every failure mode
                with guard:
                    errors.append(f"{type(exc).__name__}: {exc}")
                return
            with guard:
                results.append(result)

        threads = [
            threading.Thread(target=save, name=f"bookmark-save-{number}")
            for number in range(workers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(errors, [])
        self.assertFalse(
            any(thread.is_alive() for thread in threads),
            "a concurrent save did not finish",
        )
        self.assertEqual(len(results), workers)
        mark_ids = set()
        for result in results:
            self.assertEqual(result["book_id"], book_id)
            self.assertEqual(len(result["marks"]), 1)
            mark_ids.add(result["marks"][0]["id"])
        self.assertEqual(len(mark_ids), 1)
        self.assertEqual(self.mark_count(book_id), 1)
        self.assertEqual(len(bookmarks.list_marks(book_id)["marks"]), 1)

    def test_cross_book_deletion_is_rejected_and_preserves_both(self):
        first_book = self.create_txt_book()
        second_book = self.create_txt_book()
        self.assertNotEqual(first_book, second_book)

        first_mark = bookmarks.save_mark(
            {"id": first_book, "location": dict(CFI_ONE), "label": "First"}
        )["marks"][0]
        second_mark = bookmarks.save_mark(
            {"id": second_book, "location": dict(CFI_ONE), "label": "Second"}
        )["marks"][0]

        before_first = self.snapshot(first_book)
        before_second = self.snapshot(second_book)

        with self.assertRaises(ValueError):
            bookmarks.remove_mark({"id": first_book, "mark_id": second_mark["id"]})

        self.assertEqual(self.snapshot(first_book), before_first)
        self.assertEqual(self.snapshot(second_book), before_second)
        self.assertEqual(
            [mark["id"] for mark in bookmarks.list_marks(first_book)["marks"]],
            [first_mark["id"]],
        )
        self.assertEqual(
            [mark["id"] for mark in bookmarks.list_marks(second_book)["marks"]],
            [second_mark["id"]],
        )

    def test_invalid_save_bodies_are_rejected_without_state_change(self):
        book_id = self.create_txt_book()
        bookmarks.save_mark(
            {"id": book_id, "location": dict(CFI_ONE), "label": "Keep"}
        )
        before = self.snapshot(book_id)
        unknown_id = uuid.uuid4().hex

        invalid_bodies = [
            None,
            [],
            "bookmark",
            42,
            True,
            {},
            {"id": book_id, "location": dict(CFI_ONE)},
            {"id": book_id, "label": "Missing location"},
            {"location": dict(CFI_ONE), "label": "Missing id"},
            {"id": book_id, "location": dict(CFI_ONE), "label": "Extra", "extra": 1},
            {"id": book_id, "location": dict(CFI_ONE), "label": 123},
            {"id": book_id, "location": dict(CFI_ONE), "label": None},
            {"id": book_id, "location": dict(CFI_ONE), "label": ""},
            {"id": book_id, "location": dict(CFI_ONE), "label": "   "},
            {"id": book_id, "location": dict(CFI_ONE), "label": "x" * 121},
            {"id": book_id, "location": dict(CFI_ONE), "label": "bad\x00label"},
            {"id": book_id, "location": dict(CFI_ONE), "label": "bad\nlabel"},
            {"id": book_id, "location": dict(CFI_ONE), "label": "bad\tlabel"},
            {"id": book_id, "location": "epubcfi(/6/4)", "label": "Not a dict"},
            {"id": book_id, "location": None, "label": "Null location"},
            {"id": book_id, "location": [], "label": "List location"},
            {"id": book_id, "location": {"type": "pdf_page", "value": 0},
             "label": "Wrong type for TXT"},
            {"id": book_id, "location": {"type": "epub_cfi"}, "label": "No value"},
            {"id": book_id, "location": {"value": "epubcfi(/6/4)"},
             "label": "No type"},
            {"id": book_id,
             "location": {"type": "epub_cfi", "value": "epubcfi(/6/4)", "extra": 1},
             "label": "Extra key"},
            {"id": book_id, "location": {"type": "epub_cfi", "value": True},
             "label": "Bool value"},
            {"id": book_id, "location": {"type": "epub_cfi", "value": False},
             "label": "False value"},
            {"id": book_id, "location": {"type": "epub_cfi", "value": 17},
             "label": "Int value"},
            {"id": book_id, "location": {"type": "epub_cfi", "value": ""},
             "label": "Empty value"},
            {"id": book_id, "location": {"type": "epub_cfi", "value": "chapter-4"},
             "label": "Bare value"},
            {"id": book_id, "location": {"type": "epub_cfi", "value": "epubcfi()"},
             "label": "Empty CFI"},
            {"id": book_id,
             "location": {"type": "epub_cfi", "value": "epubcfi(" + "x" * 2049 + ")"},
             "label": "Too long"},
            {"id": "z" * 32, "location": dict(CFI_ONE), "label": "Corrupt id"},
            {"id": "A" * 32, "location": dict(CFI_ONE), "label": "Uppercase id"},
            {"id": "a" * 32, "location": dict(CFI_ONE), "label": "Unknown book"},
            {"id": unknown_id, "location": dict(CFI_ONE), "label": "Unknown book 2"},
            {"id": None, "location": dict(CFI_ONE), "label": "Null id"},
            {"id": [], "location": dict(CFI_ONE), "label": "List id"},
        ]
        for body in invalid_bodies:
            with self.subTest(body=body):
                with self.assertRaises(ValueError):
                    bookmarks.save_mark(body)
                self.assertEqual(self.snapshot(book_id), before)
        self.assertEqual(self.mark_count(book_id), 1)

    def test_invalid_removals_are_rejected_without_state_change(self):
        book_id = self.create_txt_book()
        mark = bookmarks.save_mark(
            {"id": book_id, "location": dict(CFI_ONE), "label": "Keep"}
        )["marks"][0]
        before = self.snapshot(book_id)

        invalid_removals = [
            None,
            [],
            "remove",
            7,
            {},
            {"id": book_id},
            {"mark_id": mark["id"]},
            {"id": book_id, "mark_id": mark["id"], "extra": 1},
            {"id": book_id, "mark_id": None},
            {"id": book_id, "mark_id": 123},
            {"id": book_id, "mark_id": mark["id"].upper()},
            {"id": book_id, "mark_id": mark["id"][:-1]},
            {"id": book_id, "mark_id": "not-a-mark"},
            {"id": book_id, "mark_id": "f" * 32},
            {"id": "a" * 32, "mark_id": mark["id"]},
            {"id": "z" * 32, "mark_id": mark["id"]},
        ]
        for body in invalid_removals:
            with self.subTest(body=body):
                with self.assertRaises(ValueError):
                    bookmarks.remove_mark(body)
                self.assertEqual(self.snapshot(book_id), before)
        self.assertEqual(self.mark_count(book_id), 1)

    def test_location_types_are_not_interchangeable_across_formats(self):
        pdf_id = self.create_pdf_book()
        txt_id = self.create_txt_book()

        with self.assertRaises(ValueError):
            bookmarks.save_mark(
                {"id": pdf_id, "location": dict(CFI_ONE), "label": "CFI on PDF"}
            )
        with self.assertRaises(ValueError):
            bookmarks.save_mark(
                {"id": txt_id,
                 "location": {"type": "pdf_page", "value": 0},
                 "label": "Page on TXT"}
            )
        with self.assertRaises(ValueError):
            bookmarks.save_mark(
                {"id": txt_id,
                 "location": {"type": "pdf_page", "value": True},
                 "label": "Bool page on TXT"}
            )

        self.assertEqual(bookmarks.list_marks(pdf_id)["marks"], [])
        self.assertEqual(bookmarks.list_marks(txt_id)["marks"], [])
        self.assertEqual(self.mark_count(pdf_id), 0)
        self.assertEqual(self.mark_count(txt_id), 0)

    def test_pdf_page_bounds_and_value_types(self):
        pdf_id = self.create_pdf_book()

        for page in (-1, PDF_PAGES, PDF_PAGES + 1):
            with self.subTest(page=page):
                with self.assertRaises(ValueError):
                    bookmarks.save_mark(
                        {"id": pdf_id,
                         "location": {"type": "pdf_page", "value": page},
                         "label": f"Page {page}"}
                    )

        for value in (True, False, 1.0, "1", None, [1], {"page": 1}):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    bookmarks.save_mark(
                        {"id": pdf_id,
                         "location": {"type": "pdf_page", "value": value},
                         "label": "Bad page"}
                    )

        self.assertEqual(self.mark_count(pdf_id), 0)

        saved = bookmarks.save_mark(
            {"id": pdf_id,
             "location": {"type": "pdf_page", "value": PDF_PAGES - 1},
             "label": "Last page"}
        )["marks"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["location"],
                         {"type": "pdf_page", "value": PDF_PAGES - 1})

    def test_bookmarks_do_not_touch_last_reading_position(self):
        txt_id = self.create_txt_book()
        library.set_position(txt_id, 1)
        library.set_location(txt_id, dict(CFI_ONE))
        txt_before = self.snapshot(txt_id)
        self.assertEqual(txt_before[0]["position"], 1)
        self.assertEqual(txt_before[0]["location"], json.dumps(CFI_ONE))

        pdf_id = self.create_pdf_book()
        library.set_position(pdf_id, 2)
        pdf_before = self.snapshot(pdf_id)
        self.assertEqual(pdf_before[0]["position"], 2)

        mark = bookmarks.save_mark(
            {"id": txt_id, "location": dict(CFI_TWO), "label": "Named mark"}
        )["marks"][0]
        bookmarks.save_mark(
            {"id": pdf_id,
             "location": {"type": "pdf_page", "value": 0},
             "label": "PDF mark"}
        )

        self.assertEqual(self.snapshot(txt_id)[0], txt_before[0])
        self.assertEqual(self.snapshot(pdf_id)[0], pdf_before[0])
        public = library.get_book(txt_id)
        self.assertEqual(public["position"], 1)
        self.assertEqual(public["location"], CFI_ONE)

        library.set_position(txt_id, 2)
        self.assertEqual(
            [item["id"] for item in bookmarks.list_marks(txt_id)["marks"]],
            [mark["id"]],
        )
        self.assertEqual(
            bookmarks.list_marks(txt_id)["marks"][0]["location"], CFI_TWO
        )

        bookmarks.remove_mark({"id": txt_id, "mark_id": mark["id"]})
        self.assertEqual(bookmarks.list_marks(txt_id)["marks"], [])
        self.assertEqual(library.get_book(txt_id)["position"], 2)
        self.assertEqual(library.get_book(txt_id)["location"], CFI_ONE)

    def test_list_marks_rejects_unknown_book(self):
        self.create_txt_book()
        for book_id in ("z" * 32, "a" * 32, None, [], 5):
            with self.subTest(book_id=book_id):
                with self.assertRaises(ValueError):
                    bookmarks.list_marks(book_id)


if __name__ == "__main__":
    unittest.main()


