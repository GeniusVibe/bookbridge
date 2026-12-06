"""Название, автор и главы книг: метаданные файлов, очистка имён, оглавление EPUB, заполнение старых книг."""
import copy
import hashlib
import json
import re
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf
from docx import Document
from lxml import etree as E

from bookbridge import documents, exporters, extensions, jobs, library, reader_books, settings

SAMPLES = settings.ROOT / 'samples' / 'classics'
XH = '{http://www.w3.org/1999/xhtml}'
OPF = '{http://www.idpf.org/2007/opf}'
NCX = '{http://www.daisy.org/z3986/2005/ncx/}'
CONTAINER = ('<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
             '<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')

FB2 = '''<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
<description><title-info><genre>prose</genre>
<author><first-name>Иван</first-name><middle-name>Иванович</middle-name><last-name>Петров</last-name></author>
<author><nickname>Ник</nickname></author>
<book-title>Тестовая книга</book-title><lang>ru</lang></title-info></description>
<body>
<epigraph><p>Эпиграф до глав.</p></epigraph>
<section><title><p>Часть первая</p></title>
<section><title><p>Глава 1</p><p>Начало</p></title><p>Текст первой главы.</p><p>Ещё абзац.</p></section>
<section><title><p>Глава 2</p></title><p>Текст второй главы.</p></section>
</section>
<section><title><p>Часть вторая</p></title>
<section><title><p>Глава 3</p></title><p>Третья глава.</p></section>
</section>
</body>
<body name="notes"><title><p>Примечания</p></title>
<section id="n1"><title><p>1</p></title><p>Первая сноска.</p></section>
<section id="n2"><title><p>2</p></title><p>Вторая сноска.</p></section>
</body></FictionBook>'''

TXT = '''Предисловие автора.

ЧАСТЬ ПЕРВАЯ

Глава 1. Начало

Текст первой главы.

Глава 2

Продолжение второй главы.

II.

Римская глава.

Часть вторая

Глава 3

Конец книги.'''


def squash(text):
    return re.sub(r'\s+', '', text)


def epub_parts(path):
    """Файлы корешка EPUB по порядку: [(имя, текст)]."""
    with zipfile.ZipFile(path) as z:
        opf = E.fromstring(z.read('OEBPS/content.opf'))
        hrefs = {i.get('id'): i.get('href') for i in opf.iter(OPF + 'item')}
        return [(hrefs[r.get('idref')], ''.join(E.fromstring(z.read('OEBPS/' + hrefs[r.get('idref')])).find('.//' + XH + 'body').itertext()))
                for r in opf.iter(OPF + 'itemref')]


def nav_items(ol):
    result = []
    for li in ol.findall(XH + 'li'):
        a, child = li.find(XH + 'a'), li.find(XH + 'ol')
        result.append((''.join(a.itertext()), a.get('href'), nav_items(child) if child is not None else []))
    return result


def epub_nav(path):
    with zipfile.ZipFile(path) as z:
        return nav_items(E.fromstring(z.read('OEBPS/nav.xhtml')).find('.//' + XH + 'ol'))


def ncx_items(parent):
    return [(n.find(NCX + 'navLabel/' + NCX + 'text').text, n.find(NCX + 'content').get('src'), ncx_items(n)) for n in parent.findall(NCX + 'navPoint')]


def epub_ncx(path):
    with zipfile.ZipFile(path) as z:
        return ncx_items(E.fromstring(z.read('OEBPS/toc.ncx')).find(NCX + 'navMap'))


def labels(items):
    return [(label, labels(kids)) if kids else label for label, _, kids in items]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.c = copy.deepcopy(settings.config())

    def tearDown(self):
        self.tmp.cleanup()

    def convert(self, source, name=None, mode='convert', translations=None, config=None):
        """Извлечь книгу и собрать EPUB; возвращает (документ, путь к EPUB)."""
        source = Path(source)
        document = documents.extract(source, self.root / ('work-' + uuid.uuid4().hex), name=name)
        output = self.root / (uuid.uuid4().hex + '.epub')
        exporters.export(document, translations or {}, mode, 'epub', output, config or self.c)
        return document, output

    def assert_epub_consistent(self, path):
        """Все XML-части корректны, манифест и оглавление ссылаются на существующие файлы."""
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            self.assertEqual(z.infolist()[0].filename, 'mimetype')
            for name in names:
                if name.endswith(('.xhtml', '.ncx', '.opf', '.xml')):
                    E.fromstring(z.read(name))
            opf = E.fromstring(z.read('OEBPS/content.opf'))
            manifest = {i.get('id'): i.get('href') for i in opf.iter(OPF + 'item')}
            for href in manifest.values():
                self.assertIn('OEBPS/' + href, names)
            self.assertTrue(all(r.get('idref') in manifest for r in opf.iter(OPF + 'itemref')))
            points = [n.get('playOrder') for n in E.fromstring(z.read('OEBPS/toc.ncx')).iter(NCX + 'navPoint')]
            self.assertEqual(points, [str(i) for i in range(1, len(points) + 1)])
        spine = {name for name, _ in epub_parts(path)}

        def walk(items):
            for _, href, kids in items:
                self.assertIn(href.split('#')[0], spine)
                walk(kids)
        walk(epub_nav(path))
        self.assertEqual(epub_nav(path), epub_ncx(path))

    def assert_text_kept(self, document, path, translations=None, bilingual=False):
        """Символы до и после совпадают, порядок блоков сохранён."""
        expected = ''
        for block in document['blocks']:
            expected += block['text']
            if bilingual and (translations or {}).get(str(block['id']), block['text']) != block['text']:
                expected += '(' + translations[str(block['id'])] + ')'
        self.assertEqual(squash(''.join(text for _, text in epub_parts(path))), squash(expected))

    def make_epub(self, title='', creators=(), name='book.epub'):
        opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">urn:uuid:t</dc:identifier>'
               + (f'<dc:title>{title}</dc:title>' if title is not None else '')
               + ''.join(f'<dc:creator>{c}</dc:creator>' for c in creators)
               + '</metadata><manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest>'
               '<spine><itemref idref="c"/></spine></package>')
        path = self.root / name
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('mimetype', 'application/epub+zip')
            z.writestr('META-INF/container.xml', CONTAINER)
            z.writestr('content.opf', opf)
            z.writestr('c.xhtml', '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>Текст.</p></body></html>')
        return path


class RulesTests(Base):
    def test_shipped_rules_pass_validation_and_hook_is_registered(self):
        extensions.validate(self.c)
        documents.metadata_rules(self.c)
        documents.chapter_rules(self.c)
        row = next(r for r in self.c['plugins']['builtins'] if r['id'] == 'library')
        self.assertEqual((row['validator'], row['hooks']), ('validate', {'startup': 'startup'}))
        self.assertEqual(next(r for r in self.c['plugins']['builtins'] if r['id'] == 'documents')['validator'], 'validate')

    def test_bad_rules_are_rejected_by_the_plugin_validators(self):
        def broken(path, value):
            c = copy.deepcopy(self.c)
            target = c
            for key in path[:-1]:
                target = target[key]
            if value is KeyError:
                del target[path[-1]]
            else:
                target[path[-1]] = value
            return c
        library_cases = [(('ui', 'library', 'metadata_ignore_titles'), '['), (('ui', 'library', 'metadata_ignore_titles'), ['(']),
                         (('ui', 'library', 'metadata_ignore_titles'), ['.*']), (('ui', 'library', 'metadata_ignore_titles'), KeyError),
                         (('ui', 'library', 'metadata_ignore_authors'), ['.*']), (('ui', 'library', 'metadata_ignore_authors'), [5]),
                         (('ui', 'library', 'metadata_strip_suffixes'), 'converted'), (('ui', 'library', 'metadata_strip_suffixes'), ['.*']),
                         (('ui', 'library', 'metadata_strip_suffixes'), [])]
        for path, value in library_cases:
            with self.subTest(path=path, value=value):
                with self.assertRaises(ValueError):
                    extensions.validate(broken(path, value))
        chapter_cases = [('split_level', 0), ('split_level', 7), ('enabled', 'yes'), ('docx_heading_styles', ['(?:heading)\\s*(\\d)(\\d)']),
                         ('docx_heading_styles', ['(']), ('txt_headings', [{'pattern': '.*', 'rank': 1}]), ('txt_headings', [{'pattern': 'x'}]),
                         ('txt_headings', [{'pattern': 'x', 'rank': 0}]), ('txt_max_heading_lines', 0), ('txt_min_headings', 'two'), ('unknown', 1)]
        for key, value in chapter_cases:
            with self.subTest(key=key, value=value):
                c = copy.deepcopy(self.c)
                c['formats']['chapters'][key] = value
                with self.assertRaises(ValueError):
                    extensions.validate(c)
        c = copy.deepcopy(self.c)
        del c['formats']['chapters']
        with self.assertRaises(ValueError):
            extensions.validate(c)

    def test_clean_file_names(self):
        table = {
            'alice.en.txt': 'alice', 'captains-daughter.ru.converted.docx': 'captains daughter', 'alice.en.converted.pdf': 'alice',
            'War_and_Peace.EN.fb2': 'War and Peace', 'my book (1).epub': 'my book', 'book.pt-BR.epub': 'book', 'report (ru).docx': 'report',
            'Основная книга.txt': 'Основная книга', '100%.txt': '100%', 'under_score.txt': 'under score', 'Just-say-no.txt': 'Just say no',
            'x.converted.pdf': 'x', 'converted.pdf': 'converted', 'a   b__c--d.txt': 'a b c d',
        }
        for name, expected in table.items():
            with self.subTest(name=name):
                self.assertEqual(documents.clean_name(name, self.c), expected)

    def test_junk_titles_and_authors_are_dropped(self):
        for junk in ['', '   ', 'Untitled', 'untitled 3', 'Без названия', 'Microsoft Word - Document1.docx', 'Microsoft Word — отчёт',
                     '12345', 'report.docx', 'book_v2', 'original', 'Document1', None]:
            with self.subTest(junk=junk):
                self.assertEqual(documents.clean_title(junk, (), self.c), '')
        self.assertEqual(documents.clean_title('alice.en', ('alice.en.converted',), self.c), '')
        self.assertEqual(documents.clean_title('captains-daughter.ru', ('captains-daughter.ru.converted',), self.c), '')
        self.assertEqual(documents.clean_title('same name', ('Same Name',), self.c), '')
        for good, stem in [("Alice's Adventures", 'alice.en'), ('War and Peace', 'war-and-peace.en'), ('Captains Daughter', 'captains-daughter.ru.converted'), ('Alice', 'alice.en')]:
            with self.subTest(good=good):
                self.assertEqual(documents.clean_title(good, (stem,), self.c), good)
        for junk in ['python-docx', 'Unknown', 'Microsoft Office User', 'admin', '']:
            with self.subTest(author=junk):
                self.assertEqual(documents.clean_author(junk, self.c), '')
        self.assertEqual(documents.clean_author('  Lewis \n Carroll ', self.c), 'Lewis Carroll')

    def test_title_is_limited_like_manual_edits(self):
        limit = self.c['ui']['library']['metadata_max_chars']
        path = self.make_epub('Т' * (limit + 100), ['А' * (limit + 5)])
        found = documents.book_metadata(path, (), self.c)
        self.assertEqual((len(found['title']), len(found['author'])), (limit, limit))


class MetadataFileTests(Base):
    def test_epub_title_and_creators(self):
        found = documents.book_metadata(self.make_epub('Мой  EPUB', ['Первый Автор', 'Второй Автор']), (), self.c)
        self.assertEqual(found, {'title': 'Мой EPUB', 'author': 'Первый Автор, Второй Автор'})

    def test_epub_junk_title_falls_back_to_cleaned_file_name(self):
        path = self.make_epub('Untitled', [], name='some-book.en.epub')
        self.assertEqual(documents.book_metadata(path, ('some-book.en',), self.c)['title'], '')
        self.assertEqual(documents.card(path, 'some-book.en.epub', c=self.c), ('some book', ''))

    def test_fb2_title_and_authors(self):
        path = self.root / 'book.fb2'
        path.write_text(FB2, encoding='utf-8')
        self.assertEqual(documents.book_metadata(path, (), self.c), {'title': 'Тестовая книга', 'author': 'Иван Иванович Петров, Ник'})

    def test_docx_core_properties_and_python_docx_default_author(self):
        document = Document()
        document.add_paragraph('Текст')
        document.core_properties.title = 'Заголовок DOCX'
        document.core_properties.author = 'Автор DOCX'
        path = self.root / 'a.docx'
        document.save(path)
        self.assertEqual(documents.book_metadata(path, (), self.c), {'title': 'Заголовок DOCX', 'author': 'Автор DOCX'})
        bare = Document()
        bare.add_paragraph('Текст')
        path = self.root / 'b.docx'
        bare.save(path)
        self.assertEqual(documents.book_metadata(path, (), self.c), {'title': '', 'author': ''})

    def test_pdf_metadata_and_junk(self):
        def make(name, meta):
            path = self.root / name
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((72, 72), 'Page')
                pdf.set_metadata(meta)
                pdf.save(path)
            return path
        self.assertEqual(documents.book_metadata(make('a.pdf', {'title': 'PDF Книга', 'author': 'PDF Автор'}), (), self.c), {'title': 'PDF Книга', 'author': 'PDF Автор'})
        junk = make('report.pdf', {'title': 'Microsoft Word - report.docx', 'author': 'Microsoft Office User'})
        self.assertEqual(documents.book_metadata(junk, ('report',), self.c), {'title': '', 'author': ''})
        self.assertEqual(documents.card(junk, 'report.pdf', c=self.c), ('report', ''))

    def test_djvu_metadata_through_djvused_and_without_it(self):
        path = self.root / 'book.djvu'
        path.write_bytes(b'AT&TFORM')
        output = b'title\t"Alice \\303\\251 \\"quoted\\""\nauthor\t"Lewis Carroll"\nyear\t"1865"\n'
        with patch.object(documents, 'tool', return_value='djvused'), patch.object(documents.subprocess, 'run', return_value=SimpleNamespace(stdout=output)) as run:
            found = documents.book_metadata(path, (), self.c)
        self.assertEqual(found, {'title': 'Alice é "quoted"', 'author': 'Lewis Carroll'})
        self.assertEqual(run.call_args.args[0][1:3], ['-e', 'print-meta'])
        with patch.object(documents, 'tool', return_value=None):
            self.assertEqual(documents.book_metadata(path, (), self.c), {'title': '', 'author': ''})

    def test_txt_gutenberg_header(self):
        path = self.root / 'b.txt'
        path.write_text('Preface\n\nTitle: A Tale\n\nAuthor: Some One\n\nBody text.', encoding='utf-8')
        self.assertEqual(documents.book_metadata(path, (), self.c), {'title': 'A Tale', 'author': 'Some One'})
        path.write_text('Just a story.', encoding='utf-8')
        self.assertEqual(documents.book_metadata(path, (), self.c), {'title': '', 'author': ''})

    def test_broken_files_give_empty_values_without_exceptions(self):
        for suffix in ('epub', 'docx', 'pdf', 'fb2'):
            path = self.root / ('broken.' + suffix)
            path.write_bytes(b'not a real book')
            with self.subTest(suffix=suffix), self.assertLogs(level='WARNING'):
                self.assertEqual(documents.book_metadata(path, (), self.c), {'title': '', 'author': ''})

    def test_real_samples_are_only_read(self):
        expected = {
            'alice.en.epub': ("Alice's Adventures in Wonderland", 'Lewis Carroll'),
            'war-and-peace.en.epub': ('War and Peace', 'graf Leo Tolstoy'),
            'captains-daughter.ru.epub': ('Капитанская дочка', 'Александр Сергеевич Пушкин'),
            'captains-daughter.ru.fb2': ('Капитанская дочка', 'Александр Сергеевич Пушкин'),
            'alice.en.txt': ("Alice's Adventures in Wonderland", 'Lewis Carroll'),
            'captains-daughter.ru.converted.docx': ('Капитанская дочка', 'Александр Сергеевич Пушкин'),
            'alice.en.converted.pdf': ('', ''),
        }
        for name, (title, author) in expected.items():
            path = SAMPLES / name
            if not path.exists():
                self.skipTest('sample is missing: ' + name)
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            with self.subTest(name=name):
                self.assertEqual(documents.book_metadata(path, (path.stem,), self.c), {'title': title, 'author': author})
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)
        self.assertEqual(documents.card(SAMPLES / 'alice.en.converted.pdf', 'alice.en.converted.pdf', c=self.c)[0], 'alice')
        self.assertEqual(documents.card(SAMPLES / 'captains-daughter.ru.converted.docx', 'captains-daughter.ru.converted.docx', c=self.c)[0], 'Капитанская дочка')


class ChapterTests(Base):
    def fb2(self, text=FB2):
        path = self.root / 'book.fb2'
        path.write_text(text, encoding='utf-8')
        return path

    def test_fb2_sections_make_files_and_nested_toc(self):
        document, epub = self.convert(self.fb2(), name='book.fb2')
        self.assertEqual((document['title'], document['author']), ('Тестовая книга', 'Иван Иванович Петров, Ник'))
        parts = epub_parts(epub)
        self.assertEqual(len(parts), 7)
        self.assertTrue(parts[0][1].startswith('Эпиграф'))
        expected = ['Тестовая книга', ('Часть первая', ['Глава 1. Начало', 'Глава 2']), ('Часть вторая', ['Глава 3']), 'Примечания']
        self.assertEqual(labels(epub_nav(epub)), expected)
        self.assertEqual(labels(epub_ncx(epub)), expected)
        self.assertNotIn('Первая сноска.', parts[5][1])
        self.assertIn('Первая сноска.', parts[6][1])
        self.assert_epub_consistent(epub)
        self.assert_text_kept(document, epub)
        with zipfile.ZipFile(epub) as z:
            opf = z.read('OEBPS/content.opf').decode('utf-8')
        self.assertIn('<dc:title>Тестовая книга</dc:title>', opf)
        self.assertIn('<dc:creator>Иван Иванович Петров, Ник</dc:creator>', opf)

    def test_fb2_without_sections_is_one_section_as_before(self):
        flat = FB2.split('<body>')[0] + '<body><p>Один.</p><p>Два.</p></body></FictionBook>'
        document, epub = self.convert(self.fb2(flat), name='flat.fb2')
        self.assertEqual([name for name, _ in epub_parts(epub)], ['book.xhtml'])
        self.assertEqual(labels(epub_nav(epub)), ['Тестовая книга'])
        self.assert_epub_consistent(epub)
        self.assert_text_kept(document, epub)

    def test_real_fb2_chapters_keep_order_and_text(self):
        path = SAMPLES / 'captains-daughter.ru.fb2'
        if not path.exists():
            self.skipTest('sample is missing')
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        document, epub = self.convert(path, name=path.name)
        items = epub_nav(epub)
        chapters = [label for label, _, _ in items if label.startswith('Глава')]
        self.assertEqual(len(chapters), 14)
        self.assertTrue(chapters[0].startswith('Глава I. Сержант гвардии') and chapters[-1].startswith('Глава XIV. Суд'))
        self.assertEqual([label for label, _, _ in items][0], 'Капитанская дочка')
        self.assertEqual([label for label, _, _ in items][-1], chapters[-1])
        self.assertEqual(len(items), 15)
        self.assertEqual(len(epub_parts(epub)), 15)
        self.assert_epub_consistent(epub)
        self.assert_text_kept(document, epub)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)

    def make_docx(self, name='h.docx', headings=True):
        document = Document()
        document.core_properties.title = 'Книга DOCX'
        document.core_properties.author = 'Автор'
        document.add_paragraph('Предисловие без заголовка.')
        if headings:
            document.add_heading('Часть первая', 1)
            document.add_heading('Глава 1', 2)
            document.add_paragraph('Текст главы 1.')
            document.add_heading('Глава 2', 2)
            document.add_paragraph('Текст главы 2.')
            document.add_heading('Часть вторая', 1)
            document.add_heading('Глава 3', 2)
            document.add_paragraph('Текст главы 3.')
            document.add_heading('Раздел', 3)
            document.add_paragraph('Внутри раздела.')
        path = self.root / name
        document.save(path)
        return path

    def test_docx_heading_styles_make_nested_toc(self):
        document, epub = self.convert(self.make_docx(), name='h.docx')
        expected = ['Книга DOCX', ('Часть первая', ['Глава 1', 'Глава 2']), ('Часть вторая', [('Глава 3', ['Раздел'])])]
        self.assertEqual(labels(epub_nav(epub)), expected)
        self.assertEqual(labels(epub_ncx(epub)), expected)
        self.assertEqual(len(epub_parts(epub)), 7)
        self.assertEqual([b['heading'] for b in document['blocks'] if 'heading' in b], [1, 2, 2, 1, 2, 3])
        self.assert_epub_consistent(epub)
        self.assert_text_kept(document, epub)

    def test_docx_without_headings_is_one_section(self):
        document, epub = self.convert(self.make_docx('p.docx', headings=False), name='p.docx')
        self.assertEqual([name for name, _ in epub_parts(epub)], ['book.xhtml'])
        self.assertEqual(labels(epub_nav(epub)), ['Книга DOCX'])
        self.assert_text_kept(document, epub)

    def test_docx_outline_level_and_custom_style_based_on_heading(self):
        document = Document()
        style = document.styles.add_style('Название главы', 1)
        style.base_style = document.styles['Heading 1']
        document.add_paragraph('Первая', style='Название главы')
        document.add_paragraph('Текст.')
        paragraph = document.add_paragraph('Вторая по структуре')
        paragraph.paragraph_format.element.get_or_add_pPr().append(E.fromstring('<w:outlineLvl xmlns:w="%s" w:val="1"/>' % documents.W))
        document.add_paragraph('Ещё текст.')
        path = self.root / 'o.docx'
        document.save(path)
        extracted, epub = self.convert(path, name='o.docx')
        self.assertEqual([(b['heading'], b['text']) for b in extracted['blocks'] if 'heading' in b], [(1, 'Первая'), (2, 'Вторая по структуре')])
        self.assert_text_kept(extracted, epub)

    def write_txt(self, text=TXT):
        path = self.root / 'b.txt'
        path.write_text(text, encoding='utf-8', newline='\n')
        return path

    def test_txt_chapter_lines_make_nested_toc(self):
        document, epub = self.convert(self.write_txt(), name='b.txt')
        expected = ['b', ('ЧАСТЬ ПЕРВАЯ', ['Глава 1. Начало', 'Глава 2', 'II.']), ('Часть вторая', ['Глава 3'])]
        self.assertEqual(labels(epub_nav(epub)), expected)
        self.assertEqual(labels(epub_ncx(epub)), expected)
        self.assertEqual(len(epub_parts(epub)), 7)
        self.assertTrue(epub_parts(epub)[0][1].startswith('Предисловие'))
        self.assert_epub_consistent(epub)
        self.assert_text_kept(document, epub)

    def test_txt_roman_english_and_crlf_headings(self):
        text = '\r\n\r\n'.join(['Intro.', 'Chapter One', 'First.', 'CHAPTER II. The Second', 'Second.', 'III', 'Third.', 'Book of Mormon is not a heading, it is a very long sentence about nothing in particular, ' * 3])
        document, epub = self.convert(self.write_txt(text), name='e.txt')
        self.assertEqual(labels(epub_nav(epub)), ['e', 'Chapter One', 'CHAPTER II. The Second', 'III'])
        self.assert_text_kept(document, epub)

    def test_txt_table_of_contents_lines_and_single_heading_are_not_chapters(self):
        contents = '\n\n'.join(['Глава 1', 'Глава 2', 'Глава 3', 'Глава 1', 'Текст один.', 'Глава 2', 'Текст два.', 'Глава 3', 'Текст три.'])
        document, epub = self.convert(self.write_txt(contents), name='c.txt')
        self.assertEqual([b['text'] for b in document['blocks'] if 'heading' in b], ['Глава 1', 'Глава 2', 'Глава 3'])
        self.assertEqual([b['id'] for b in document['blocks'] if 'heading' in b], [3, 5, 7])
        self.assertEqual(len(epub_parts(epub)), 4)
        self.assert_text_kept(document, epub)
        one = self.write_txt('Введение.\n\nГлава 1\n\nТекст.\n\nПоследний абзац.')
        document, epub = self.convert(one, name='one.txt')
        self.assertFalse(any('heading' in b for b in document['blocks']))
        self.assertEqual([name for name, _ in epub_parts(epub)], ['book.xhtml'])
        self.assertEqual(labels(epub_nav(epub)), ['one'])

    def test_txt_without_chapters_is_one_section(self):
        document, epub = self.convert(self.write_txt('Просто текст.\n\nЕщё абзац.'), name='plain.txt')
        self.assertEqual([name for name, _ in epub_parts(epub)], ['book.xhtml'])
        self.assertEqual(labels(epub_nav(epub)), ['plain'])
        self.assert_epub_consistent(epub)
        self.assert_text_kept(document, epub)

    def test_real_txt_alice_has_twelve_chapters(self):
        path = SAMPLES / 'alice.en.txt'
        if not path.exists():
            self.skipTest('sample is missing')
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        document, epub = self.convert(path, name=path.name)
        items = epub_nav(epub)
        self.assertEqual([label for label, _, _ in items][0], "Alice's Adventures in Wonderland")
        self.assertEqual([label for label, _, _ in items][1:3], ['CHAPTER I. Down the Rabbit-Hole', 'CHAPTER II. The Pool of Tears'])
        self.assertEqual(len(items), 13)
        self.assertEqual(len(epub_parts(epub)), 13)
        self.assert_epub_consistent(epub)
        self.assert_text_kept(document, epub)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)

    def test_bilingual_headings_keep_original_and_translation(self):
        document = documents.extract(self.write_txt(), self.root / 'w', name='b.txt')
        translations = {str(b['id']): 'Перевод: ' + b['text'] for b in document['blocks']}
        output = self.root / 'bi.epub'
        exporters.export(document, translations, 'bilingual', 'epub', output, self.c)
        self.assertEqual(len(epub_parts(output)), 7)
        self.assertIn('Глава 1. Начало. (Перевод: Глава 1. Начало)', [label for label, _, _ in epub_nav(output)[1][2]])
        self.assert_epub_consistent(output)
        self.assert_text_kept(document, output, translations, bilingual=True)

    def test_chapters_can_be_switched_off_and_split_depth_comes_from_config(self):
        path = self.make_docx()
        document = documents.extract(path, self.root / 'w', name='h.docx')
        off = copy.deepcopy(self.c)
        off['formats']['chapters']['enabled'] = False
        output = self.root / 'off.epub'
        exporters.export(document, {}, 'convert', 'epub', output, off)
        self.assertEqual(([n for n, _ in epub_parts(output)], labels(epub_nav(output))), (['book.xhtml'], ['Книга DOCX']))
        self.assert_text_kept(document, output)
        shallow = copy.deepcopy(self.c)
        shallow['formats']['chapters']['split_level'] = 1
        output = self.root / 'shallow.epub'
        exporters.export(document, {}, 'convert', 'epub', output, shallow)
        self.assertEqual(len(epub_parts(output)), 3)
        nav = epub_nav(output)
        self.assertEqual(labels(nav), ['Книга DOCX', ('Часть первая', ['Глава 1', 'Глава 2']), ('Часть вторая', [('Глава 3', ['Раздел'])])])
        self.assertTrue(all('#h' in href for _, href, _ in nav[1][2]))
        self.assertNotIn('#', nav[1][1])
        self.assert_epub_consistent(output)
        self.assert_text_kept(document, output)
        with zipfile.ZipFile(output) as z:
            self.assertIn('id="h1"', z.read('OEBPS/ch002.xhtml').decode('utf-8'))

    def test_old_documents_without_headings_still_export_one_section(self):
        document = documents.extract(self.fb2(), self.root / 'w', name='book.fb2')
        for block in document['blocks']:
            block.pop('heading', None)
            block.pop('chapter', None)
        output = self.root / 'old.epub'
        exporters.export(document, {}, 'convert', 'epub', output, self.c)
        self.assertEqual([n for n, _ in epub_parts(output)], ['book.xhtml'])
        self.assert_text_kept(document, output)

    def test_control_characters_do_not_break_xhtml(self):
        document = documents.extract(self.write_txt('Первый\x0cабзац.\n\nВторой\x00абзац.'), self.root / 'w', name='c.txt')
        output = self.root / 'ctl.epub'
        exporters.export(document, {}, 'convert', 'epub', output, self.c)
        self.assert_epub_consistent(output)

    def test_pdf_to_epub_stays_one_section(self):
        path = self.root / 'p.pdf'
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((72, 72), 'Glava 1 text')
            pdf.save(path)
        document, epub = self.convert(path, name='p.pdf')
        self.assertEqual([n for n, _ in epub_parts(epub)], ['book.xhtml'])
        self.assert_epub_consistent(epub)

    def test_epub_cache_token_follows_algorithm_version_and_rules(self):
        token = exporters.epub_token(self.c)
        self.assertEqual(token, exporters.epub_token(copy.deepcopy(self.c)))
        with patch.object(exporters, 'EPUB_VERSION', exporters.EPUB_VERSION + 'x'):
            self.assertNotEqual(exporters.epub_token(self.c), token)
        changed = copy.deepcopy(self.c)
        changed['formats']['chapters']['split_level'] = 2
        self.assertNotEqual(exporters.epub_token(changed), token)


class LibraryBase(Base):
    def setUp(self):
        super().setUp()
        (self.root / 'files').mkdir()
        (self.root / 'jobs').mkdir()
        self.patches = [patch.object(jobs, 'DATA', self.root), patch.object(jobs, 'DB', self.root / 'library.sqlite3'),
                        patch.object(library, 'DATA', self.root), patch.object(reader_books, 'DATA', self.root)]
        for item in self.patches:
            item.start()
        jobs.init()
        library.init()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        super().tearDown()

    def add(self, data, name, extension=None):
        identity = uuid.uuid4().hex
        directory = jobs.file_dir(identity)
        directory.mkdir(parents=True)
        original = directory / ('original.' + (extension or name.rsplit('.', 1)[1]))
        original.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        jobs.analyse(identity, original, name)
        self.assertEqual(jobs.getfile(identity)['state'], 'ready')
        return identity, original

    def old_state(self, identity, **values):
        """Вернуть запись к виду до исправления: название равно основе имени файла."""
        with jobs.connection() as c:
            c.execute('UPDATE books SET title=?,author=?,search=? WHERE file_id=?', (values.get('title', ''), values.get('author', ''), 'x', identity))


class LibraryRegisterTests(LibraryBase):
    def test_register_takes_title_and_author_from_the_file(self):
        identity, _ = self.add(FB2, 'whatever-name.fb2')
        book = library.get_book(identity)
        self.assertEqual((book['title'], book['author']), ('Тестовая книга', 'Иван Иванович Петров, Ник'))
        self.assertEqual(library.list_books('петров')['books'][0]['id'], identity)

    def test_register_falls_back_to_cleaned_file_name(self):
        for name, title in [('captains-daughter.ru.converted.txt', 'captains daughter'), ('alice.en.txt', 'alice'), ('Основная книга.txt', 'Основная книга')]:
            identity, _ = self.add('Просто текст без заголовка. ' + name, name)
            self.assertEqual((library.get_book(identity)['title'], library.get_book(identity)['author']), (title, ''))

    def test_document_extraction_uses_uploaded_name_when_given(self):
        path = self.root / 'plain.txt'
        path.write_text('Текст.', encoding='utf-8')
        self.assertEqual(documents.extract(path, self.root / 'w1', name='my-book.en.txt')['title'], 'my book')
        self.assertEqual(documents.extract(path, self.root / 'w2')['title'], 'plain')

    def test_hand_made_document_title_is_still_used(self):
        identity = uuid.uuid4().hex
        directory = jobs.file_dir(identity)
        directory.mkdir(parents=True)
        original = directory / 'original.txt'
        original.write_text('Тестовая книга.', encoding='utf-8')
        jobs.atomic_json(directory / 'meta.json', {'id': identity, 'name': 'Positions.txt', 'format': 'txt', 'state': 'ready'})
        jobs.atomic_json(directory / 'document.json', {'path': str(original), 'title': 'Ручное название', 'blocks': []})
        self.assertEqual(library.register(identity)['title'], 'Ручное название')
        other = uuid.uuid4().hex
        folder = jobs.file_dir(other)
        folder.mkdir(parents=True)
        (folder / 'original.txt').write_text('Другая.', encoding='utf-8')
        jobs.atomic_json(folder / 'meta.json', {'id': other, 'name': 'Positions two.txt', 'format': 'txt', 'state': 'ready'})
        jobs.atomic_json(folder / 'document.json', {'path': str(folder / 'original.txt'), 'title': 'original', 'blocks': []})
        self.assertEqual(library.register(other)['title'], 'Positions two')


class BackfillMetadataTests(LibraryBase):
    def setUp(self):
        super().setUp()
        self.fb2_id, self.fb2_original = self.add(FB2, 'old-fb2.ru.fb2')
        self.txt_id, self.txt_original = self.add('Просто текст.', 'old-text.en.converted.txt')
        self.epub_id, _ = self.add(self.make_epub('EPUB Название', ['EPUB Автор']).read_bytes(), 'old-epub.epub')
        for identity, stem in [(self.fb2_id, 'old-fb2.ru'), (self.txt_id, 'old-text.en.converted'), (self.epub_id, 'old-epub')]:
            self.old_state(identity, title=stem)

    def titles(self):
        return {b['id']: (b['title'], b['author']) for b in library.list_books()['books']}

    def test_old_books_get_title_and_author_and_originals_stay_untouched(self):
        hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.fb2_original, self.txt_original)}
        self.assertEqual(library.backfill_metadata(), {'updated': 3, 'failed': 0})
        self.assertEqual(self.titles(), {self.fb2_id: ('Тестовая книга', 'Иван Иванович Петров, Ник'), self.txt_id: ('old text', ''), self.epub_id: ('EPUB Название', 'EPUB Автор')})
        self.assertEqual({p: hashlib.sha256(p.read_bytes()).hexdigest() for p in hashes}, hashes)
        self.assertEqual(library.list_books('epub автор')['books'][0]['id'], self.epub_id)
        self.assertEqual(library.backfill_metadata(), {'updated': 0, 'failed': 0})

    def test_manual_edits_and_existing_authors_are_kept(self):
        library.update_details(self.fb2_id, 'Моё название', 'Мой автор')
        self.old_state(self.txt_id, title='old-text.en.converted', author='Автор вручную')
        library.backfill_metadata()
        self.assertEqual(self.titles()[self.fb2_id], ('Моё название', 'Мой автор'))
        self.assertEqual(self.titles()[self.txt_id], ('old text', 'Автор вручную'))
        self.assertEqual(library.get_book(self.epub_id)['title'], 'EPUB Название')

    def test_title_other_than_file_name_is_never_touched(self):
        self.old_state(self.fb2_id, title='Название, которое поправил человек')
        library.backfill_metadata()
        self.assertEqual(library.get_book(self.fb2_id)['title'], 'Название, которое поправил человек')
        self.assertEqual(library.get_book(self.fb2_id)['author'], '')

    def test_trashed_state_progress_and_positions_survive(self):
        library.set_trashed(self.txt_id, True)
        library.set_progress(self.txt_id, .5)
        library.backfill_metadata()
        book = library.get_book(self.txt_id)
        self.assertEqual((book['title'], book['trashed'], book['progress']), ('old text', True, .5))

    def test_translation_copy_follows_source_title_only_while_unchanged(self):
        def output(title, source):
            identity = uuid.uuid4().hex
            data = {'version': 1, 'source_file_id': source, 'source_book_id': source, 'mode': 'full', 'source': 'en', 'target': 'ru', 'provider': 'p',
                    'provider_label': 'P', 'configured_model': None, 'created': 1.0, 'warnings': []}
            with jobs.connection() as c:
                c.execute("INSERT INTO books(file_id,sha256,title,name,format,added,opened,position,search,origin) VALUES(?,?,?,?,?,1,1,0,'x','output')", (identity, identity, title, 'old-fb2.ru · ru.epub', 'epub'))
                c.execute('INSERT INTO book_outputs VALUES(?,?,?)', (uuid.uuid4().hex, identity, json.dumps(data)))
            return identity
        follows, edited = output('old-fb2.ru', self.fb2_id), output('Моя копия', self.fb2_id)
        library.backfill_metadata()
        self.assertEqual(self.titles()[follows], ('Тестовая книга', 'Иван Иванович Петров, Ник'))
        self.assertEqual(self.titles()[edited], ('Моя копия', ''))

    def test_unreadable_books_are_counted_not_raised(self):
        self.txt_original.unlink()
        with self.assertLogs(level='WARNING') as logs:
            self.assertEqual(library.backfill_metadata(), {'updated': 2, 'failed': 1})
        self.assertTrue(any('Metadata backfill failed' in line for line in logs.output))
        self.assertEqual(library.get_book(self.txt_id)['title'], 'old-text.en.converted')

    def test_startup_hook_runs_backfill_through_the_plugin_registry(self):
        self.assertEqual(extensions.notify('startup', plugin='library'), [])
        self.assertEqual(library.get_book(self.fb2_id)['title'], 'Тестовая книга')


class ReaderChaptersTests(LibraryBase):
    def test_reader_gets_a_multi_section_epub_with_contents(self):
        identity, _ = self.add(FB2, 'reader.fb2')
        prepared = reader_books.prepare(identity, 'source')
        parts = epub_parts(prepared)
        self.assertEqual(len(parts), 7)
        self.assertEqual(labels(epub_nav(prepared)), ['Тестовая книга', ('Часть первая', ['Глава 1. Начало', 'Глава 2']), ('Часть вторая', ['Глава 3']), 'Примечания'])
        self.assertTrue(all(name.endswith('.xhtml') for name, _ in parts))
        with zipfile.ZipFile(prepared) as z:
            self.assertIn('Content-Security-Policy', z.read('OEBPS/ch002.xhtml').decode('utf-8'))
            self.assertIn('OEBPS/toc.ncx', z.namelist())
        document = jobs.document(identity)
        self.assertEqual(squash(''.join(t for _, t in parts)), squash(''.join(b['text'] for b in document['blocks'])))

    def test_reader_txt_and_docx_get_contents(self):
        identity, _ = self.add(TXT, 'reader.txt')
        self.assertEqual(len(epub_parts(reader_books.prepare(identity, 'source'))), 7)
        path = self.root / 'r.docx'
        ChapterTests.make_docx(SimpleNamespace(root=self.root), 'r.docx')
        identity, _ = self.add(path.read_bytes(), 'reader.docx')
        prepared = reader_books.prepare(identity, 'source')
        self.assertEqual(len(epub_parts(prepared)), 7)
        self.assertEqual(labels(epub_nav(prepared))[1], ('Часть первая', ['Глава 1', 'Глава 2']))


if __name__ == '__main__':
    unittest.main()
