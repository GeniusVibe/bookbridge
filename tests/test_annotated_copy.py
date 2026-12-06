"""Отдельная выгрузка книги: размещение пометок, копии PDF и EPUB, заметки в Markdown, неприкосновенность оригинала. Всё во временных папках, samples/ только читается."""
import copy
import hashlib
import http.cookiejar
import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
from lxml import etree as E

from bookbridge import annotated_copy as ac, annotations, bookmarks, jobs, library, reader_books, server, settings, sources
from bookbridge import library_archive as la
from bookbridge.settings import config
from tests.test_sources import SourceCase

SAMPLES = Path(__file__).resolve().parent.parent / 'samples' / 'classics'
real_samples = unittest.skipUnless(SAMPLES.is_dir(), 'real sample books are kept outside the repository')
SECRET = 'SECRET-SENTINEL-sk-live-0123456789'
LINES = ('The quick brown fox jumps', 'over the lazy dog today', 'Alpha beta gamma delta', 'Middle line of text here', 'Alpha beta gamma again')
X = '{http://www.w3.org/1999/xhtml}'
CHAPTERS = ('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Глава</title></head><body><h1>Начало</h1>\n<p>Альфа <em>бета</em> гамма 😀 дельта</p><!-- служебный комментарий -->\n<p>Второй абзац тут</p><style>p{margin:0}</style><p>Альфа финал</p></body></html>',
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Вторая</title></head><body><p>Текст второй главы</p></body></html>')


def units(text):
    return len(text.encode('utf-16-le')) // 2


def sha(data):
    return hashlib.sha256(data).hexdigest()


def anchor(scope, text, quote, shift=0, near=0):
    start = units(text[:text.index(quote, near)]) + shift
    return {'scope': scope, 'start': start, 'end': start + units(quote), 'quote': quote}


def mark(a, note='', color='yellow'):
    return {'id': uuid.uuid4().hex, 'anchor': a, 'color': color, 'note': note, 'created': 1.0}


def make_pdf(path, pages=2, rotate=0, **options):
    doc = fitz.open()
    for _ in range(pages):
        page = doc.new_page(width=400, height=500)
        for i, line in enumerate(LINES):
            page.insert_text((50, 80 + 40 * i), line, fontsize=14)
        page.set_rotation(rotate)
    doc.save(path, **options); doc.close()
    return path


def make_epub(path, chapters=CHAPTERS):
    manifest = ''.join(f'<item id="c{i}" href="text/c{i}.xhtml" media-type="application/xhtml+xml"/>' for i in range(len(chapters)))
    spine = ''.join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip', zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml', '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr('OEBPS/book.opf', f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="i"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="i">x</dc:identifier><dc:title>Проба</dc:title><dc:language>ru</dc:language></metadata><manifest>{manifest}</manifest><spine>{spine}</spine></package>')
        for i, body in enumerate(chapters):
            z.writestr(f'OEBPS/text/c{i}.xhtml', body)
    return path


def read_epub(path):
    with zipfile.ZipFile(path) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


class Locate(unittest.TestCase):
    TEXT = 'Abc 😀 def Abc 😀 def'

    def test_exact_offset_counts_utf16_units_and_returns_str_indexes(self):
        self.assertEqual(ac.locate(self.TEXT, {'start': 7, 'end': 10, 'quote': 'def'}), (6, 9, False))
        self.assertEqual(self.TEXT[6:9], 'def')
        self.assertEqual(ac.locate(self.TEXT, {'start': 4, 'end': 6, 'quote': '😀'}), (4, 5, False))

    def test_shifted_offset_falls_back_to_the_quote(self):
        self.assertEqual(ac.locate('0123456789 target', {'start': 3, 'end': 9, 'quote': 'target'}), (11, 17, True))

    def test_repeated_quote_takes_the_occurrence_nearest_to_the_offset(self):
        text = 'word xx word yy word'
        self.assertEqual(ac.locate(text, {'start': 2, 'end': 6, 'quote': 'word'})[:2], (0, 4))
        self.assertEqual(ac.locate(text, {'start': 9, 'end': 13, 'quote': 'word'})[:2], (8, 12))
        self.assertEqual(ac.locate(text, {'start': 19, 'end': 23, 'quote': 'word'})[:2], (16, 20))

    def test_spaces_soft_hyphens_and_ligatures_do_not_hide_a_quote(self):
        self.assertEqual(ac.locate('the\nend  of line', {'start': 0, 'end': 10, 'quote': 'the end of'})[:2], (0, 11))
        self.assertEqual(ac.locate('the endof line', {'start': 9, 'end': 19, 'quote': 'the end of'})[:2], (0, 9))
        self.assertEqual(ac.locate('re\xadad ﬁnal', {'start': 0, 'end': 10, 'quote': 'read final'})[:2], (0, 10))

    def test_a_quote_that_is_not_there_is_not_guessed(self):
        self.assertIsNone(ac.locate(self.TEXT, {'start': 0, 'end': 5, 'quote': 'ghost'}))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True); self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve(); self.c = copy.deepcopy(config()); self.t = self.c['library_archive']['labels']


class EpubCopy(Base):
    def setUp(self):
        super().setUp()
        self.source = self.dir / 'derived.epub'
        reader_books._write_sanitized(make_epub(self.dir / 'raw.epub'), self.source, reader_books.limits())
        self.before = sha(self.source.read_bytes())
        root = E.fromstring(read_epub(self.source)['OEBPS/text/c0.xhtml']); self.text = ''.join(r[3] for r in ac.text_nodes(root.find(X + 'body')))

    def copy(self, *marks):
        target = self.dir / 'copy.epub'; stats = ac.epub_copy(self.source, list(marks), target, self.c)
        self.assertEqual(sha(self.source.read_bytes()), self.before)
        self.files = read_epub(target); self.root = E.fromstring(self.files['OEBPS/text/c0.xhtml']); self.target = target
        return stats

    def marks(self):
        return [(m.get('class'), ''.join(m.itertext())) for m in self.root.iter(X + 'mark')]

    def test_text_nodes_read_like_text_content(self):
        self.assertEqual(self.text, 'Начало\nАльфа бета гамма 😀 дельта\nВторой абзац тутp{margin:0}Альфа финал')

    def test_mark_at_exact_offset_behind_an_astral_character_and_note_beside_it(self):
        stats = self.copy(mark(anchor('epub:0', self.text, 'дельта'), 'важно'))
        self.assertEqual(stats, {'placed': 1, 'moved': 0, 'unplaced': 0})
        self.assertEqual(self.marks(), [('bb-yellow', 'дельта')])
        element = next(self.root.iter(X + 'mark')); note = element.getnext()
        self.assertEqual((note.tag, note.text, note.get('class')), (X + 'span', self.t['note_label'] + ': важно', 'bb-note bb-yellow'))

    def test_note_stands_right_behind_the_mark_and_the_book_text_goes_on_after_it(self):
        self.copy(mark(anchor('epub:0', self.text, 'Второй'), 'первая'))
        element = next(self.root.iter(X + 'mark')); note = element.getnext()
        self.assertEqual((element.tail, note.tag, note.tail), (None, X + 'span', ' абзац тут'))

    def test_range_across_elements_and_paragraphs_gets_a_mark_per_piece_and_one_note(self):
        stats = self.copy(mark(anchor('epub:0', self.text, 'бета гамма 😀 дельта\nВторой'), 'через абзац'))
        self.assertEqual(stats['placed'], 1)
        self.assertEqual([t for _, t in self.marks()], ['бета', ' гамма 😀 дельта', 'Второй'])
        self.assertEqual(len(list(self.root.iter(X + 'span'))), 1)
        self.assertEqual(next(self.root.iter(X + 'span')).getprevious().text, 'Второй')

    def test_the_book_text_stays_the_same_around_the_marks(self):
        self.copy(mark(anchor('epub:0', self.text, 'бета гамма 😀')), mark(anchor('epub:0', self.text, 'абзац'), 'x'))
        for note in self.root.iter(X + 'span'):
            note.text = None
        self.assertEqual(''.join(r[3] for r in ac.text_nodes(self.root.find(X + 'body'))), self.text)

    def test_shifted_offset_and_repeated_quote_choose_the_nearest(self):
        late = units(self.text[:self.text.rindex('Альфа')])
        stats = self.copy(mark({'scope': 'epub:0', 'start': late + 3, 'end': late + 8, 'quote': 'Альфа'}))
        self.assertEqual(stats, {'placed': 0, 'moved': 1, 'unplaced': 0})
        element = next(self.root.iter(X + 'mark'))
        self.assertEqual((element.text, element.tail), ('Альфа', ' финал'))

    def test_overlapping_marks_share_the_text_and_keep_both_notes(self):
        first = mark(anchor('epub:0', self.text, 'Второй абзац'), 'первая', 'green'); second = mark(anchor('epub:0', self.text, 'абзац тут'), 'вторая', 'blue')
        self.assertEqual(self.copy(first, second)['placed'], 2)
        self.assertEqual(self.marks(), [('bb-green', 'Второй '), ('bb-blue', 'абзац'), ('bb-blue', ' тут')])
        self.assertEqual([n.text.split(': ')[1] for n in self.root.iter(X + 'span')], ['первая', 'вторая'])

    def test_scope_is_the_spine_index(self):
        second = E.fromstring(read_epub(self.source)['OEBPS/text/c1.xhtml']); text = ''.join(r[3] for r in ac.text_nodes(second.find(X + 'body')))
        self.copy(mark(anchor('epub:1', text, 'второй')))
        self.assertIn(b'<mark class="bb-yellow">', self.files['OEBPS/text/c1.xhtml']); self.assertNotIn(b'<mark', self.files['OEBPS/text/c0.xhtml'])

    def test_colour_lives_as_css_inside_the_copy(self):
        self.copy(mark(anchor('epub:0', self.text, 'Альфа'), color='pink'))
        css = next(self.root.iter(X + 'style')).text; value = ac.palette(self.c)['pink']['value']
        self.assertIn(f'mark.bb-pink{{background-color:{value}}}', css)

    def test_unknown_colour_still_gets_a_colour(self):
        self.copy(mark(anchor('epub:0', self.text, 'Альфа'), color='gone'))
        self.assertEqual(self.marks()[0][0], 'bb-' + next(iter(ac.palette(self.c))))

    def test_unplaceable_mark_goes_to_a_closing_section_and_is_counted(self):
        ghost = mark({'scope': 'epub:0', 'start': 0, 'end': 6, 'quote': 'призрак'[:6]}, 'заметка призрака'); far = mark({'scope': 'epub:99', 'start': 0, 'end': 5, 'quote': 'Альфа'}, ''); named = mark({'scope': 'epub:chapter-1', 'start': 0, 'end': 5, 'quote': 'Альфа'}, '')
        stats = self.copy(ghost, far, named, mark(anchor('epub:0', self.text, 'Альфа')))
        self.assertEqual(stats, {'placed': 1, 'moved': 0, 'unplaced': 3})
        tree = E.fromstring(self.files['OEBPS/book.opf']); ns = '{http://www.idpf.org/2007/opf}'
        last = tree.find(ns + 'spine').findall(ns + 'itemref')[-1].get('idref'); item = next(i for i in tree.find(ns + 'manifest') if i.get('id') == last)
        page = self.files['OEBPS/' + item.get('href')].decode()
        self.assertIn(self.t['unplaced_title'], page); self.assertIn(self.t['unplaced_hint'].format(count=3), page); self.assertIn('призра', page); self.assertIn('заметка призрака', page)

    def test_a_mark_in_text_that_cannot_hold_one_is_kept_too(self):
        stats = self.copy(mark(anchor('epub:0', self.text, 'margin:0')))
        self.assertEqual(stats['unplaced'], 1)
        self.assertNotIn(b'<mark', self.files['OEBPS/text/c0.xhtml']); self.assertTrue(any(n.endswith('.xhtml') and n.split('/')[-1].startswith('bb-') for n in self.files))

    def test_copy_is_a_valid_epub_for_our_reader_and_for_other_programs(self):
        self.copy(mark(anchor('epub:0', self.text, 'Альфа'), 'x'), mark({'scope': 'epub:9', 'start': 0, 'end': 1, 'quote': 'x'}))
        with zipfile.ZipFile(self.target) as z:
            first = z.infolist()[0]
            self.assertEqual((first.filename, first.compress_type, z.read(first)), ('mimetype', zipfile.ZIP_STORED, b'application/epub+zip'))
        self.assertTrue(all(b'Content-Security-Policy' not in v for k, v in self.files.items() if k.endswith('.xhtml')))
        again = self.dir / 'again.epub'; reader_books._write_sanitized(self.target, again, reader_books.limits())
        self.assertIn(b'<mark', read_epub(again)['OEBPS/text/c0.xhtml'])

    def test_a_note_with_control_characters_does_not_break_the_copy(self):
        self.assertEqual(self.copy(mark(anchor('epub:0', self.text, 'Альфа'), 'a\x0bb'))['placed'], 1)
        self.assertEqual(next(self.root.iter(X + 'span')).text, self.t['note_label'] + ': ab')


class PdfCopy(Base):
    def setUp(self):
        super().setUp()
        self.source = make_pdf(self.dir / 'book.pdf'); self.before = sha(self.source.read_bytes())
        with fitz.open(self.source) as doc:
            self.text = ''.join(x[0] for x in ac.pdf_chars(doc[0], fitz))
            self.pages = [p.get_text() for p in doc]

    def copy(self, *marks, source=None):
        target = self.dir / 'copy.pdf'; stats = ac.pdf_copy(source or self.source, list(marks), target, self.c)
        if not source:
            self.assertEqual(sha(self.source.read_bytes()), self.before)
        self.target = target
        return stats

    def annots(self, page=0):
        with fitz.open(self.target) as doc:
            self.assertEqual([p.get_text() for p in doc], self.pages)
            return [(a.type[1], a.info['title'], a.info['content'], a.colors['stroke'], a.vertices, a.rect) for a in doc[page].annots() or []]

    def test_exact_offset_makes_a_real_highlight_in_the_mark_colour_with_the_note(self):
        stats = self.copy(mark(anchor('pdf:1', self.text, 'brown fox'), 'лиса', 'green'))
        self.assertEqual(stats, {'placed': 1, 'moved': 0, 'unplaced': 0})
        (kind, title, content, stroke, points, _), = self.annots()
        value = ac.palette(self.c)['green']['value']; expected = tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))
        self.assertEqual((kind, title, content), ('Highlight', self.t['copy_title'], 'лиса'))
        self.assertTrue(all(abs(a - b) < .01 for a, b in zip(stroke, expected)), stroke)
        with fitz.open(self.source) as doc:
            word = doc[0].search_for('brown fox')[0]
        self.assertLess(abs(min(p[0] for p in points) - word.x0) + abs(max(p[0] for p in points) - word.x1), 2)

    def test_shifted_offset_still_finds_the_quote_and_a_second_page_stays_clean(self):
        stats = self.copy(mark(anchor('pdf:2', self.text, 'lazy dog', shift=-9)))
        self.assertEqual(stats, {'placed': 0, 'moved': 1, 'unplaced': 0})
        self.assertEqual(self.annots(0), []); self.assertEqual(len(self.annots(1)), 1)

    def test_repeated_quote_picks_the_nearest_occurrence(self):
        far = self.text.rindex('Alpha beta'); near = self.text.index('Alpha beta')
        stats = self.copy(mark({'scope': 'pdf:1', 'start': far + 5, 'end': far + 15, 'quote': 'Alpha beta'}), mark({'scope': 'pdf:2', 'start': near - 4, 'end': near + 6, 'quote': 'Alpha beta'}))
        self.assertEqual(stats['moved'], 2)
        low = self.annots(0)[0][5]; high = self.annots(1)[0][5]
        self.assertGreater(low.y0, high.y0 + 40)

    def test_quote_across_lines_as_the_text_layer_gives_it_gets_a_box_per_line(self):
        self.assertEqual(self.copy(mark(anchor('pdf:1', self.text, 'fox jumpsover the')))['placed'], 1)
        self.assertEqual(len(self.annots()[0][4]), 8)

    def test_unplaceable_mark_becomes_a_sticky_note_on_that_page_and_is_counted(self):
        stats = self.copy(mark({'scope': 'pdf:2', 'start': 0, 'end': 5, 'quote': 'ghost'}, 'моя мысль'), mark({'scope': 'pdf:2', 'start': 0, 'end': 6, 'quote': 'ghost2'}), mark({'scope': 'pdf:9', 'start': 0, 'end': 6, 'quote': 'ghost3'}))
        self.assertEqual(stats, {'placed': 0, 'moved': 0, 'unplaced': 3})
        notes = self.annots(1); self.assertEqual([n[0] for n in notes], ['Text'] * 3)
        self.assertEqual(notes[0][1], self.t['copy_title'])
        self.assertIn('ghost', notes[0][2]); self.assertIn('моя мысль', notes[0][2])
        self.assertNotEqual(notes[0][5], notes[1][5])

    def test_incremental_copy_keeps_the_original_bytes_in_front(self):
        self.copy(mark(anchor('pdf:1', self.text, 'brown')))
        self.assertTrue(self.target.read_bytes().startswith(self.source.read_bytes()))

    def test_rotated_page_gets_the_highlight_over_the_right_words(self):
        source = make_pdf(self.dir / 'turned.pdf', 1, 90)
        with fitz.open(source) as doc:
            text = ''.join(x[0] for x in ac.pdf_chars(doc[0], fitz)); self.pages = [doc[0].get_text()]; word = doc[0].search_for('lazy dog')[0]
        self.assertEqual(self.copy(mark(anchor('pdf:1', text, 'lazy dog')), mark({'scope': 'pdf:1', 'start': 0, 'end': 3, 'quote': 'zzz'}), source=source)['placed'], 1)
        with fitz.open(self.target) as doc:
            page = doc[0]; pix = page.get_pixmap(annots=True)
            sticky = next(a for a in page.annots() if a.type[1] == 'Text').rect * page.rotation_matrix
        def tinted(x, y):
            r, g, b = pix.pixel(int(x), int(y)); return r > 200 and b < 200
        inside = sum(tinted(x, y) for x in range(int(word.x0), int(word.x1)) for y in range(int(word.y0), int(word.y1)))
        self.assertGreater(inside, .4 * word.width * word.height)
        self.assertFalse(any(tinted(x, y) for x in range(0, pix.width, 7) for y in range(0, pix.height, 7) if not word + (-3, -3, 3, 3) & fitz.Rect(x, y, x + 1, y + 1) and not sticky + (-3, -3, 3, 3) & fitz.Rect(x, y, x + 1, y + 1)))
        self.assertTrue(fitz.Rect(0, 0, pix.width, pix.height).contains(sticky))

    def test_a_damaged_file_that_cannot_grow_in_place_is_rewritten_without_touching_the_source(self):
        broken = self.dir / 'broken.pdf'; broken.write_bytes(self.source.read_bytes().replace(b'startxref', b'startxxxx')); before = sha(broken.read_bytes())
        self.assertEqual(self.copy(mark(anchor('pdf:1', self.text, 'brown')), source=broken)['placed'], 1)
        self.assertEqual(sha(broken.read_bytes()), before); self.assertEqual(len(self.annots()), 1); self.assertFalse(self.target.with_suffix('.part').exists())

    def test_a_locked_book_is_refused_in_plain_words(self):
        locked = make_pdf(self.dir / 'locked.pdf', 1, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw='u', owner_pw='o')
        with self.assertRaises(ValueError) as caught:
            self.copy(mark({'scope': 'pdf:1', 'start': 0, 'end': 3, 'quote': 'The'}), source=locked)
        self.assertEqual(str(caught.exception), self.t['copy_locked'])


class Text(Base):
    BOOK = {'id': 'a' * 32, 'title': 'Алиса *в* стране', 'author': 'Кэрролл', 'name': 'alice.en.epub', 'format': 'epub', 'sha256': 'b' * 64}

    def notes(self, annotations=(), bookmarks=(), book=None):
        return ac.notes_text(book or self.BOOK, {'annotations': list(annotations), 'bookmarks': list(bookmarks)}, self.c)

    def test_markdown_has_the_book_then_marks_in_reading_order_then_bookmarks(self):
        third = mark({'scope': 'epub:2', 'start': 5, 'end': 9, 'quote': 'Глава'}, 'строка\nвторая', 'green')
        first = mark({'scope': 'epub:0', 'start': 50, 'end': 60, 'quote': 'второе\nместо'}, '', 'pink'); early = mark({'scope': 'epub:0', 'start': 10, 'end': 20, 'quote': 'первое'}, 'мысль')
        text = self.notes([third, first, early], [{'location': {'type': 'epub_cfi', 'value': 'epubcfi(/6/8!/4/2)'}, 'label': 'Позже'}, {'location': {'type': 'epub_cfi', 'value': 'epubcfi(/6/4!/4/2)'}, 'label': 'Раньше'}])
        lines = text.split('\n')
        self.assertEqual(lines[0], '# Алиса \\*в\\* стране')
        self.assertIn('- Автор: Кэрролл', lines); self.assertIn(f"- {self.t['md_sha']}: `{'b' * 64}`", lines); self.assertIn('- Пометок: 3, закладок: 2', lines)
        order = [text.index(x) for x in ('## Раздел 1', '> первое', '> второе место', '## Раздел 3', '> Глава', '## Закладки', '- Раньше (Раздел 2)', '- Позже (Раздел 4)')]
        self.assertEqual(order, sorted(order))
        self.assertIn('- Цвет: Розовый', lines); self.assertIn('- Цвет: Зелёный', lines); self.assertIn('- Заметка: мысль', lines); self.assertIn('- Заметка: строка  \n  вторая', text)
        self.assertEqual(text.count('## Раздел 1'), 1)

    def test_pdf_pages_keep_their_numbers_and_a_mark_without_a_number_goes_last(self):
        text = self.notes([mark({'scope': 'pdf:12', 'start': 0, 'end': 3, 'quote': 'abc'}), mark({'scope': 'pdf:3', 'start': 0, 'end': 3, 'quote': 'abc'}), mark({'scope': 'epub:chapter-1', 'start': 0, 'end': 3, 'quote': 'abc'})], [{'location': {'type': 'pdf_page', 'value': 0}, 'label': 'Глава'}])
        self.assertLess(text.index('## Страница 3'), text.index('## Страница 12')); self.assertLess(text.index('## Страница 12'), text.index('## ' + self.t['md_other']))
        self.assertIn('- Глава (Страница 1)', text)

    def test_markup_in_a_quote_or_note_stays_plain_text(self):
        text = self.notes([mark({'scope': 'epub:0', 'start': 0, 'end': 3, 'quote': '<b>_x_</b>'}, '# не заголовок [ссылка](http://x)')])
        self.assertIn('> \\<b\\>\\_x\\_\\</b\\>', text); self.assertIn('\\# не заголовок \\[ссылка\\](http://x)', text)

    def test_no_marks_answer_in_plain_russian(self):
        with self.assertRaises(ValueError) as caught:
            self.notes()
        self.assertEqual(str(caught.exception), self.t['notes_error'])
        with self.assertRaises(ValueError) as caught:
            ac.build(self.BOOK, {'annotations': [], 'bookmarks': [1]}, self.dir, self.c)
        self.assertEqual(str(caught.exception), self.t['copy_error'])

    def test_djvu_has_no_copy_and_says_so_while_notes_stay_available(self):
        book = {**self.BOOK, 'format': 'djvu', 'name': 'scan.djvu'}; marks = {'annotations': [mark({'scope': 'pdf:1', 'start': 0, 'end': 3, 'quote': 'abc'})], 'bookmarks': []}
        with self.assertRaises(ValueError) as caught:
            ac.build(book, marks, self.dir, self.c)
        self.assertEqual(str(caught.exception), self.t['copy_unsupported'])
        rows = {r['id']: r for r in ac.offer(book, marks, server.MIME, self.c)['rows']}
        self.assertEqual(rows['copy']['off'], self.t['copy_unsupported']); self.assertIsNone(rows['notes']['off']); self.assertIsNone(rows['original']['off'])
        self.assertIn('## Страница 1', ac.notes_text(book, marks, self.c))

    def test_offer_names_each_file_so_they_cannot_be_confused(self):
        book = {**self.BOOK, 'name': 'Рассказ: глава?.fb2', 'format': 'fb2'}; rows = ac.offer(book, {'annotations': [], 'bookmarks': []}, server.MIME, self.c)['rows']
        self.assertEqual([r['id'] for r in rows], ['original', 'notes', 'copy'])
        self.assertEqual(rows[0]['name'], book['name']); self.assertIsNone(rows[0]['off'])
        self.assertEqual(rows[1]['name'], 'Рассказ глава' + self.t['notes_suffix'] + '.md'); self.assertEqual(rows[2]['name'], 'Рассказ глава' + self.t['copy_suffix'] + '.epub')
        self.assertEqual((rows[1]['off'], rows[2]['off']), (self.t['book_empty'], self.t['copy_empty']))
        only_bookmark = ac.offer(book, {'annotations': [], 'bookmarks': [1]}, server.MIME, self.c)['rows']
        self.assertIsNone(only_bookmark[1]['off']); self.assertEqual(only_bookmark[2]['off'], self.t['copy_empty'])

    def test_validator_requires_the_new_labels(self):
        ac.validate(self.c); la.validate(self.c)
        for change in (lambda c: c['library_archive']['labels'].pop('book_copy'), lambda c: c['library_archive']['labels'].update(copy_suffix='/x'), lambda c: c['library_archive']['labels'].update(md_page='{page}'), lambda c: c['ui']['reader']['labels'].pop('download_original'), lambda c: next(a for a in c['ui']['reader']['addons'] if a['id'] == 'book_export')['labels'].pop('copy')):
            bad = copy.deepcopy(self.c); change(bad)
            with self.assertRaises(ValueError):
                la.validate(bad)

    def test_config_lists_the_new_files_and_only_shows_plain_words(self):
        row = next(r for r in self.c['plugins']['builtins'] if r['id'] == 'library_archive')
        self.assertLessEqual({'bookbridge/annotated_copy.py', 'static/reader/book-export.mjs'}, set(row['files']))
        addon = next(a for a in self.c['ui']['reader']['addons'] if a['id'] == 'book_export')
        words = ' '.join([*(self.t[k] for k in ac.LABELS), *addon['labels'].values(), addon['label']]).lower()
        for word in ('json', 'config', 'sha256', 'epub', 'html', 'api'):
            self.assertNotIn(word, words)


class Flow(SourceCase):
    """Настоящий сервер и настоящая библиотека во временной папке."""
    def setUp(self):
        super().setUp(); bookmarks.init()
        root = patch.object(server, 'ROOT', self.data.parent); root.start(); self.addCleanup(root.stop)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler); threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close); self.addCleanup(self.httpd.shutdown)
        self.base = f'http://127.0.0.1:{self.httpd.server_port}'
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())); self.client.open(self.base + '/').read()
        self.t = config()['library_archive']['labels']

    def get(self, path):
        return self.client.open(self.base + path)

    def refused(self, path):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get(path)
        self.assertEqual(caught.exception.code, 400)
        return json.load(caught.exception)['error']

    def add_file(self, path):
        ident = uuid.uuid4().hex; d = jobs.file_dir(ident); d.mkdir(parents=True); target = d / ('original' + path.suffix.lower())
        shutil.copyfile(path, target); jobs.analyse(ident, target, path.name)
        self.assertEqual(jobs.getfile(ident)['state'], 'ready', path)
        return ident

    def draw(self, ident, path='/api/library_archive/annotated?id='):
        response = self.get(path + ident)
        self.addCleanup(response.close)
        return response, response.read()

    def name(self, response):
        return urllib.parse.unquote(response.headers['Content-Disposition'].split("''")[1])

    def source_sha(self, ident):
        return sha(jobs.original(ident).read_bytes())

    @real_samples
    def test_original_route_is_byte_exact_with_no_marks_in_it(self):
        for name in ('alice.en.epub', 'alice.en.txt', 'captains-daughter.ru.fb2'):
            ident = self.add_file(SAMPLES / name)
            annotations.save_mark({'id': ident, 'anchor': {'scope': 'epub:1', 'start': 0, 'end': 4, 'quote': 'Mark'}, 'color': 'yellow', 'note': 'заметка'})
            self.assertEqual(sha(self.get('/api/source?id=' + ident).read()), sha((SAMPLES / name).read_bytes()), name)

    def test_book_linked_from_a_folder_keeps_exact_bytes_and_gets_notes_and_a_copy(self):
        file = make_pdf(self.books / 'Связанная.pdf'); before = sha(file.read_bytes()); self.add('folder', path=str(self.books))
        book = json.load(self.get('/api/library'))['books'][0]; ident = book['id']
        self.assertFalse(list(jobs.file_dir(ident).glob('original.*')))
        self.assertEqual(sha(self.get('/api/source?id=' + ident).read()), before)
        with fitz.open(file) as doc:
            text = ''.join(x[0] for x in ac.pdf_chars(doc[0], fitz))
        annotations.save_mark({'id': ident, 'anchor': anchor('pdf:1', text, 'brown fox'), 'color': 'blue', 'note': 'из папки'})
        response, blob = self.draw(ident)
        self.assertEqual(self.name(response), 'Связанная' + self.t['copy_suffix'] + '.pdf')
        with fitz.open(stream=blob, filetype='pdf') as doc:
            self.assertEqual([(a.type[1], a.info['content']) for a in doc[0].annots()], [('Highlight', 'из папки')])
        self.assertNotIn(str(self.books).encode(), self.get('/api/library_archive/notes?id=' + ident).read())
        self.assertEqual(sha(file.read_bytes()), before); self.assertEqual(sha(self.get('/api/source?id=' + ident).read()), before)

    @real_samples
    def test_every_format_gives_a_copy_and_leaves_the_original_alone(self):
        pdf = make_pdf(self.other / 'book.pdf')
        for path in (pdf, SAMPLES / 'alice.en.epub', SAMPLES / 'captains-daughter.ru.fb2', SAMPLES / 'captains-daughter.ru.converted.docx', SAMPLES / 'alice.en.txt'):
            with self.subTest(path.name):
                ident = self.add_file(path); before = self.source_sha(ident); fmt = jobs.getfile(ident)['format']
                if fmt == 'pdf':
                    with fitz.open(pdf) as doc:
                        text = ''.join(x[0] for x in ac.pdf_chars(doc[0], fitz)); scope = 'pdf:1'
                else:
                    with zipfile.ZipFile(reader_books.prepare(ident)) as z:
                        name = next(n for n in sorted(z.namelist()) if n.endswith('.xhtml') and b'<p' in z.read(n) and 'nav' not in n)
                        tree = E.fromstring(z.read('META-INF/container.xml')); opf = tree.xpath('//*[local-name()="rootfile"]')[0].get('full-path')
                        spine = E.fromstring(z.read(opf)); items = {i.get('id'): i.get('href') for i in spine.xpath('//*[local-name()="item"]')}; refs = spine.xpath('//*[local-name()="itemref"]/@idref')
                        index = next(k for k, r in enumerate(refs) if name.endswith(items[r])); body = E.fromstring(z.read(name)).find(X + 'body')
                    text = ''.join(r[3] for r in ac.text_nodes(body)); scope = f'epub:{index}'
                quote = ' '.join(text.split()[:3]) if fmt == 'pdf' else next(w for w in text.split() if len(w) > 3)
                annotations.save_mark({'id': ident, 'anchor': anchor(scope, text, quote), 'color': 'yellow', 'note': 'проверка'})
                response, blob = self.draw(ident)
                self.assertTrue(blob.startswith(b'%PDF' if fmt == 'pdf' else b'PK'))
                self.assertIn(self.t['copy_suffix'], self.name(response)); self.assertTrue(self.name(response).endswith('.pdf' if fmt == 'pdf' else '.epub'))
                self.assertEqual(response.headers['X-BookBridge-Unplaced'], '0'); self.assertEqual(int(response.headers['X-BookBridge-Placed']) + int(response.headers['X-BookBridge-Moved']), 1)
                self.assertEqual(self.source_sha(ident), before); self.assertEqual(self.source_sha(ident), sha(path.read_bytes()))
        self.assertEqual(list((self.data / 'tmp').iterdir()), [])

    def test_notes_route_sends_the_shareable_file_and_routes_refuse_a_book_without_marks(self):
        ident = self.add_file(make_pdf(self.other / 'Книга.pdf')); library.update_details(ident, 'Заглавие', 'Автор Книги')
        self.assertEqual(self.refused('/api/library_archive/notes?id=' + ident), self.t['notes_error'])
        self.assertEqual(self.refused('/api/library_archive/annotated?id=' + ident), self.t['copy_error'])
        self.assertEqual([r['off'] for r in json.load(self.get('/api/library_archive/book?id=' + ident))['rows']], [None, self.t['book_empty'], self.t['copy_empty']])
        with fitz.open(self.other / 'Книга.pdf') as doc:
            text = ''.join(x[0] for x in ac.pdf_chars(doc[0], fitz))
        saved = annotations.save_mark({'id': ident, 'anchor': anchor('pdf:1', text, 'lazy dog'), 'color': 'green', 'note': 'собака'})['marks'][0]
        gone = annotations.save_mark({'id': ident, 'anchor': anchor('pdf:1', text, 'Middle line'), 'color': 'pink', 'note': 'стёртая'})['marks'][1]
        annotations.remove_mark({'id': ident, 'mark_id': gone['id']}); bookmarks.save_mark({'id': ident, 'location': {'type': 'pdf_page', 'value': 1}, 'label': 'Вторая'})
        response = self.get('/api/library_archive/notes?id=' + ident); body = response.read().decode()
        self.assertEqual(response.headers['Content-Type'], 'text/markdown; charset=utf-8'); self.assertEqual(self.name(response), 'Книга' + self.t['notes_suffix'] + '.md')
        self.assertIn('# Заглавие', body); self.assertIn('Автор Книги', body); self.assertIn(sha((self.other / 'Книга.pdf').read_bytes()), body)
        self.assertIn('> lazy dog', body); self.assertIn('собака', body); self.assertIn('- Вторая (Страница 2)', body)
        self.assertNotIn('Middle line', body); self.assertNotIn('стёртая', body); self.assertNotIn('quick brown', body)
        _, blob = self.draw(ident)
        with fitz.open(stream=blob, filetype='pdf') as doc:
            self.assertEqual([a.info['content'] for a in doc[0].annots()], ['собака'])
        annotations.remove_mark({'id': ident, 'mark_id': saved['id']})
        self.assertEqual(self.refused('/api/library_archive/annotated?id=' + ident), self.t['copy_error'])
        self.assertEqual(self.refused('/api/library_archive/book?id=' + '0' * 32), 'Книга не найдена.')
        self.assertEqual(self.refused('/api/library_archive/notes'), 'Книга не найдена.')

    def test_json_and_zip_exports_are_reused_not_replaced(self):
        ident = self.add_file(make_pdf(self.other / 'book.pdf'))
        annotations.save_mark({'id': ident, 'anchor': {'scope': 'pdf:1', 'start': 0, 'end': 3, 'quote': 'The'}, 'color': 'yellow', 'note': ''})
        self.assertEqual(len(json.load(self.get('/api/reader/annotations/export?id=' + ident))['marks']), 1)
        answer = self.get('/api/library_archive/export?kind=marks&id=' + ident); self.assertEqual(answer.headers['Content-Type'], 'application/zip'); self.assertEqual(answer.read()[:2], b'PK')

    @real_samples
    def test_nothing_secret_reaches_any_export(self):
        with patch.object(settings, 'DATA', self.data):
            settings.put_secret('key:openai', SECRET)
        for path in (make_pdf(self.other / 'book.pdf'), SAMPLES / 'alice.en.epub'):
            ident = self.add_file(path); (jobs.file_dir(ident) / 'token.txt').write_text(SECRET, encoding='utf-8')
            fmt = path.suffix[1:]
            annotations.save_mark({'id': ident, 'anchor': {'scope': 'pdf:1' if fmt == 'pdf' else 'epub:1', 'start': 0, 'end': 5, 'quote': 'ghost'}, 'color': 'yellow', 'note': 'обычная заметка'})
            blobs = [self.draw(ident)[1], self.get('/api/library_archive/notes?id=' + ident).read(), json.dumps(json.load(self.get('/api/library_archive/book?id=' + ident))).encode()]
            for blob in blobs:
                self.assertNotIn(SECRET.encode(), blob)
                for word in (b'api_key', b'access_token', b'secrets.json', str(self.data).encode()):
                    self.assertNotIn(word, blob)
            with zipfile.ZipFile(__import__('io').BytesIO(blobs[0])) if fmt == 'epub' else fitz.open(stream=blobs[0], filetype='pdf') as opened:
                inner = b''.join(opened.read(n) for n in opened.namelist()) if fmt == 'epub' else ''.join(a.info['content'] for p in opened for a in p.annots() or []).encode()
            self.assertNotIn(SECRET.encode(), inner); self.assertIn('обычная заметка'.encode(), inner)


if __name__ == '__main__':
    unittest.main()
