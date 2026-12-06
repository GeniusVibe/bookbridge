import contextlib
import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from bookbridge import jobs, library


class ReaderLocationTests(unittest.TestCase):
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
                lambda: {"ui": {"preview_page_size": 40}},
            ),
        ]
        for item in self.patches:
            item.start()
        jobs.init()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def create_registered_text(self):
        library.init()
        book_id = uuid.uuid4().hex
        directory = jobs.file_dir(book_id)
        directory.mkdir(parents=True)
        original = directory / "original.txt"
        original.write_text(
            "\n\n".join(f"Paragraph {number}. {book_id}" for number in range(1, 106)),
            encoding="utf-8",
        )
        jobs.analyse(book_id, original, "Reader Location.txt")
        public = library.register(book_id)
        self.assertEqual(public["format"], "txt")
        self.assertEqual(public["position"], 0)
        self.assertIsNone(public["location"])
        return book_id

    def update_book_format(self, book_id, fmt):
        meta_path = jobs.file_dir(book_id) / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["format"] = fmt
        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False),
            encoding="utf-8",
        )
        with contextlib.closing(jobs.connection()) as connection:
            connection.execute(
                "UPDATE books SET format=? WHERE file_id=?",
                (fmt, book_id),
            )
            connection.commit()

    def update_book_state(self, book_id, state):
        meta_path = jobs.file_dir(book_id) / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["state"] = state
        meta_path.write_text(
            json.dumps(meta, ensure_ascii=False),
            encoding="utf-8",
        )

    def stored_location(self, book_id):
        with contextlib.closing(jobs.connection()) as connection:
            row = connection.execute(
                "SELECT location, opened, position FROM books WHERE file_id=?",
                (book_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        return dict(row)

    def test_legacy_schema_migrates_without_losing_data(self):
        book_id = "a" * 32
        with contextlib.closing(jobs.connection()) as connection:
            connection.execute(
                "CREATE TABLE books("
                "file_id TEXT PRIMARY KEY, sha256 TEXT UNIQUE NOT NULL, "
                "title TEXT NOT NULL, name TEXT NOT NULL, format TEXT NOT NULL, "
                "pages INT, characters INT, added REAL, opened REAL, "
                "position INT NOT NULL DEFAULT 0, search TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO books("
                "file_id,sha256,title,name,format,pages,characters,"
                "added,opened,position,search) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    book_id,
                    "b" * 64,
                    "Legacy title",
                    "Legacy.txt",
                    "txt",
                    12,
                    345,
                    100.0,
                    200.0,
                    7,
                    "legacy title legacy.txt",
                ),
            )
            connection.commit()

        library.init()
        library.init()

        with contextlib.closing(jobs.connection()) as connection:
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(books)").fetchall()
            }
            row = connection.execute(
                "SELECT * FROM books WHERE file_id=?",
                (book_id,),
            ).fetchone()

        self.assertIn("location", columns)
        self.assertEqual(row["title"], "Legacy title")
        self.assertEqual(row["name"], "Legacy.txt")
        self.assertEqual(row["format"], "txt")
        self.assertEqual(row["pages"], 12)
        self.assertEqual(row["characters"], 345)
        self.assertEqual(row["added"], 100.0)
        self.assertEqual(row["opened"], 200.0)
        self.assertEqual(row["position"], 7)
        self.assertEqual(row["search"], "legacy title legacy.txt")
        self.assertIsNone(row["location"])

        public = library.get_book(book_id)
        self.assertEqual(public["position"], 7)
        self.assertIsNone(public["location"])

    def test_supported_formats_store_and_restore_location(self):
        location = {
            "type": "epub_cfi",
            "value": "epubcfi(/6/4!/4/2/2/1:0)",
        }

        for fmt in ("txt", "epub", "fb2", "docx"):
            with self.subTest(format=fmt):
                book_id = self.create_registered_text()
                self.update_book_format(book_id, fmt)

                returned = library.set_location(book_id, location)
                self.assertEqual(returned["location"], location)
                self.assertEqual(library.get_book(book_id)["location"], location)

                stored = self.stored_location(book_id)
                self.assertEqual(json.loads(stored["location"]), location)

                reopened = library.get_book(book_id)
                self.assertEqual(reopened["location"], location)

    def test_invalid_locations_leave_database_unchanged(self):
        book_id = self.create_registered_text()
        valid = {"type": "epub_cfi", "value": "epubcfi(/6/4!/4/2)"}
        library.set_location(book_id, valid)
        before = self.stored_location(book_id)

        invalid_locations = [
            True,
            False,
            None,
            [],
            "epubcfi(/6/4)",
            {},
            {"type": "epub_cfi"},
            {"value": "epubcfi(/6/4)"},
            {"type": "epub_cfi", "value": "epubcfi(/6/4)", "extra": True},
            {"type": "other", "value": "epubcfi(/6/4)"},
            {"type": "epub_cfi", "value": 123},
            {"type": "epub_cfi", "value": ""},
            {"type": "epub_cfi", "value": "epubcfi()"},
            {"type": "epub_cfi", "value": "epubcfi(   )"},
            {"type": "epub_cfi", "value": "chapter-4"},
            {
                "type": "epub_cfi",
                "value": "epubcfi(/6/4\n/2)",
            },
            {
                "type": "epub_cfi",
                "value": "epubcfi(" + ("x" * 2049) + ")",
            },
        ]

        for invalid in invalid_locations:
            with self.subTest(location=invalid):
                with self.assertRaises(ValueError):
                    library.set_location(book_id, invalid)
                self.assertEqual(self.stored_location(book_id), before)

    def test_pdf_unknown_book_and_not_ready_book_are_rejected(self):
        pdf_id = self.create_registered_text()
        self.update_book_format(pdf_id, "pdf")
        with self.assertRaises(ValueError):
            library.set_location(
                pdf_id,
                {"type": "epub_cfi", "value": "epubcfi(/6/4)"},
            )

        not_ready_id = self.create_registered_text()
        self.update_book_state(not_ready_id, "processing")
        with self.assertRaises(ValueError):
            library.set_location(
                not_ready_id,
                {"type": "epub_cfi", "value": "epubcfi(/6/4)"},
            )

        with self.assertRaises(ValueError):
            library.set_location(
                "f" * 32,
                {"type": "epub_cfi", "value": "epubcfi(/6/4)"},
            )

    def test_corrupt_stored_location_warns_and_returns_none(self):
        book_id = self.create_registered_text()
        with contextlib.closing(jobs.connection()) as connection:
            connection.execute(
                "UPDATE books SET location=? WHERE file_id=?",
                ('{"type":"epub_cfi","value":"secret-payload"', book_id),
            )
            connection.commit()

        with self.assertLogs(level="WARNING") as captured:
            public = library.get_book(book_id)

        self.assertIsNone(public["location"])
        self.assertTrue(captured.output)
        combined = "\n".join(captured.output)
        self.assertNotIn("secret-payload", combined)

    def test_set_position_does_not_erase_location(self):
        book_id = self.create_registered_text()
        location = {
            "type": "epub_cfi",
            "value": "epubcfi(/6/4!/4/2/2/1:0)",
        }
        library.set_location(book_id, location)

        library.set_position(book_id, 1)

        public = library.get_book(book_id)
        self.assertEqual(public["position"], 1)
        self.assertEqual(public["location"], location)
        self.assertEqual(self.stored_location(book_id)["position"], 1)


if __name__ == "__main__":
    unittest.main()


