"""Trainer plugin: real SQLite in a temporary folder, the real fsrs scheduler, a real sample book (read only)."""
import copy
import csv
import hashlib
import http.cookiejar
import io
import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from bookbridge import extensions, jobs, library, reader_settings, server, settings, trainer, ui

NOW = 1_800_000_000.0
SAMPLE = settings.ROOT / 'samples' / 'classics' / 'alice.en.txt'
CFI = {'type': 'epub_cfi', 'value': 'epubcfi(/6/4!/4/2/2/1:0)'}


class Handler:
    """The two methods of the server handler that a plugin route uses."""
    def __init__(self, body=None): self.payload = body; self.sent = None
    def body(self): return self.payload
    def result(self, value, status=200, content_type='application/json; charset=utf-8', download=None, **_): self.sent = (value, status, content_type, download)


class TrainerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / 'files').mkdir()
        self.patches = [patch.object(jobs, 'DATA', self.root), patch.object(jobs, 'DB', self.root / 'library.sqlite3'),
                        patch.object(library, 'DATA', self.root), patch.object(library, 'config', lambda: {'ui': {'preview_page_size': 40}})]
        for item in self.patches: item.start()
        jobs.init(); library.init(); trainer.init()

    def tearDown(self):
        for item in reversed(self.patches): item.stop()
        self.tmp.cleanup()

    @contextmanager
    def tuned(self, **changes):
        """The real configuration with some trainer keys replaced (fuzzing is off so intervals are exact)."""
        c = settings.config(); c['trainer'].update(fuzzing=False, **changes)
        with patch.object(trainer, 'config', return_value=c): yield c

    def book(self, text=None, name='Trainer book.txt'):
        identity = uuid.uuid4().hex; directory = jobs.file_dir(identity); directory.mkdir(parents=True)
        original = directory / 'original.txt'
        if text is None and not SAMPLE.exists(): self.skipTest('real sample books are kept outside the repository')
        if text is None: shutil.copyfile(SAMPLE, original)
        else: original.write_text(text + ' ' + identity, encoding='utf-8')  # the library refuses two books with the same bytes
        jobs.analyse(identity, original, name); library.register(identity)
        return identity

    def card(self, term, now=NOW, **fields): return trainer.save_card({'term': term, **fields}, now)['card']

    def due_in(self, card_id, rating, now):
        result = trainer.review({'id': card_id, 'rating': rating}, now)['card']
        return result['due'] - now, result


class SchedulerTests(TrainerCase):
    def test_ratings_move_the_due_date_by_the_configured_steps(self):
        with self.tuned() as c:
            steps = c['trainer']['learning_steps_s']
            cards = {r: self.card('word ' + r)['id'] for r in trainer.RATINGS}
            delay = {r: self.due_in(cards[r], r, NOW)[0] for r in trainer.RATINGS}
            self.assertEqual(delay['again'], steps[0]); self.assertEqual(delay['good'], steps[1])
            self.assertLess(delay['again'], delay['hard']); self.assertLess(delay['hard'], delay['good']); self.assertLess(delay['good'], delay['easy'])
            self.assertGreaterEqual(delay['easy'], 86400)

    def test_graduation_grows_intervals_and_lapses_are_counted(self):
        with self.tuned():
            identity = self.card('graduate')['id']
            first, card = self.due_in(identity, 'good', NOW)
            second, card = self.due_in(identity, 'good', card['due'])
            self.assertEqual(card['state'], 2); self.assertGreaterEqual(second, 86400)
            third, card = self.due_in(identity, 'good', card['due'])
            self.assertGreater(third, second); self.assertEqual(card['lapses'], 0)
            again, card = self.due_in(identity, 'again', card['due'])
            self.assertEqual((card['lapses'], card['reps']), (1, 4)); self.assertLess(again, 86400)

    def test_desired_retention_comes_from_the_configuration(self):
        interval = {}
        for retention in (.8, .95):
            with self.tuned(retention=retention):
                identity = self.card('retention %s' % retention)['id']
                _, card = self.due_in(identity, 'good', NOW); interval[retention], _ = self.due_in(identity, 'good', card['due'])
                _, card = self.due_in(identity, 'good', card['due'] + 1); interval[retention], _ = self.due_in(identity, 'good', card['due'])
        self.assertGreater(interval[.8], interval[.95])

    def test_counters_new_due_and_learned(self):
        with self.tuned(new_per_day=2, learned_stability_days=1):
            ids = [self.card('word %d' % n, NOW + n)['id'] for n in range(4)]
            self.assertEqual(trainer.overview(NOW)['counts'], {'total': 4, 'due': 0, 'new': 2, 'new_total': 4, 'learned': 0, 'reviewed_today': 0})
            _, card = self.due_in(ids[0], 'easy', NOW + 10)
            counts = trainer.overview(NOW + 11)['counts']
            self.assertEqual((counts['new'], counts['new_total'], counts['reviewed_today'], counts['learned']), (1, 3, 1, 1))
            self.assertEqual(trainer.overview(card['due'] + 1)['counts']['due'], 1)
            self.assertEqual(trainer.overview(NOW + 86400 + 10)['counts']['new'], 2)

    def test_session_puts_due_cards_first_and_obeys_both_limits(self):
        with self.tuned(session_size=4, new_per_day=3):
            ids = [self.card('card %d' % n, NOW + n)['id'] for n in range(8)]
            for identity in ids[:2]: self.due_in(identity, 'again', NOW + 100)
            later = trainer.session(now=NOW + 1000)
            self.assertEqual([c['id'] for c in later['cards'][:2]], ids[:2])
            self.assertEqual(len(later['cards']), 3); self.assertEqual(later['counts']['new'], 1)  # 3 new a day, 2 already started
            self.assertEqual([c['new'] for c in later['cards']], [False, False, True])
            self.assertEqual(trainer.session(now=NOW + 50)['counts']['due'], 0)
            tomorrow = trainer.session(now=NOW + 86400 + 1000)
            self.assertEqual(len(tomorrow['cards']), 4); self.assertEqual(tomorrow['counts']['new'], 3)

    def test_mode_falls_back_when_the_card_cannot_serve_it(self):
        with self.tuned():
            plain = self.card('plain'); full = self.card('rabbit', translation='кролик', context='The White Rabbit ran away.')
            modes = {c['term']: c['mode'] for c in trainer.session('cloze', NOW)['cards']}
            self.assertEqual(modes, {'plain': 'recognition', 'rabbit': 'cloze'})
            self.assertEqual({c['term']: c['mode'] for c in trainer.session('typing', NOW)['cards']}, {'plain': 'recognition', 'rabbit': 'typing'})
            self.assertEqual(full['cloze'], 'The White _____ ran away.'); self.assertIsNone(plain['cloze'])
            with self.assertRaises(ValueError): trainer.session('flash', NOW)


class CardTests(TrainerCase):
    def test_duplicate_refreshes_context_and_never_creates_a_second_card(self):
        book = self.book('A short book about rabbits.')
        first = trainer.save_card({'term': 'Rabbit', 'context': 'Old sentence.', 'book_id': book, 'position': CFI}, NOW)
        again = trainer.save_card({'term': '  rabbit! ', 'translation': 'кролик', 'context': 'New sentence with rabbit.'}, NOW + 5)
        self.assertTrue(first['created']); self.assertFalse(again['created'])
        self.assertEqual(again['card']['id'], first['card']['id']); self.assertEqual(again['card']['term'], 'Rabbit')
        self.assertEqual(again['card']['context'], 'New sentence with rabbit.'); self.assertEqual(again['card']['translation'], 'кролик')
        self.assertIsNone(again['card']['book_id']); self.assertEqual(trainer.list_cards()['total'], 1)
        kept = trainer.save_card({'term': 'rabbit', 'translation': 'заяц'}, NOW + 9)['card']
        self.assertEqual((kept['translation'], kept['context']), ('кролик', 'New sentence with rabbit.'))
        placed = trainer.save_card({'term': 'rabbit', 'context': 'Third.', 'book_id': book, 'position': CFI})['card']
        self.assertEqual((placed['book_id'], placed['position']), (book, CFI))

    def test_the_same_term_in_another_language_pair_is_a_new_card(self):
        self.card('table', lang='en', target='ru'); self.card('table', lang='en', target='de'); self.card('table', lang='fr', target='ru')
        self.assertEqual(trainer.list_cards()['total'], 3)
        self.assertEqual(self.card('Table', lang='en', target='ru')['reps'], 0); self.assertEqual(trainer.list_cards()['total'], 3)

    def test_invalid_input_is_rejected_with_a_human_message(self):
        book = self.book('Text.'); long_term = 'x' * (trainer.capture_options()['term_max_chars'] + 1)
        for body in [{}, {'term': ''}, {'term': '   '}, {'term': '!!!'}, {'term': long_term}, {'term': 'ok', 'extra': 1}, {'term': 5}, {'term': 'a\ud800'},
                     {'term': 'ok', 'lang': '../x'}, {'term': 'ok', 'position': CFI}, {'term': 'ok', 'book_id': 'f' * 32}, {'term': 'ok', 'book_id': book, 'position': {'type': 'pdf_page', 'value': 0}},
                     {'term': 'ok', 'context': 'c' * (trainer.capture_options()['context_max_chars'] + 1)}, {'term': 'ok', 'translation': 't' * 301}]:
            with self.subTest(body=body):
                with self.assertRaises(ValueError) as error: trainer.save_card(body)
                self.assertTrue(error.exception.args[0])
        with self.assertRaises(ValueError): trainer.review({'id': 'nope', 'rating': 'good'})
        identity = self.card('word')['id']
        for body in [{'id': identity, 'rating': 'perfect'}, {'id': identity}, {'id': identity, 'rating': 'good', 'mode': 'x'}, {'id': 'a' * 32, 'rating': 'good'}]:
            with self.assertRaises(ValueError): trainer.review(body)
        self.assertEqual(trainer.list_cards()['total'], 1)

    def test_typing_and_gap_answers_are_checked_against_translation_and_term(self):
        card = self.card('rabbit', translation='кролик; заяц, Ёж', context='A rabbit ran.')
        ask = lambda answer, mode='typing': trainer.check({'id': card['id'], 'answer': answer, 'mode': mode})
        self.assertEqual(ask('кролик'), {'correct': True, 'exact': True, 'expected': card['translation']})
        for answer in ('КРОЛИК', ' заяц ', 'еж'): self.assertTrue(ask(answer)['exact'], answer)
        close = ask('кролк'); self.assertTrue(close['correct']); self.assertFalse(close['exact'])
        for answer in ('собака', '', '   '): self.assertFalse(ask(answer)['correct'], answer)
        self.assertTrue(ask('Rabbit', 'cloze')['exact']); self.assertFalse(ask('кролик', 'cloze')['correct'])
        with self.assertRaises(ValueError): ask('x', 'recognition')
        with self.assertRaises(ValueError): trainer.check({'id': self.card('empty')['id'], 'answer': 'x', 'mode': 'typing'})
        with self.tuned(typing_similarity=1): self.assertFalse(ask('кролк')['correct'])

    def test_edit_search_and_delete(self):
        first = self.card('Кролик', translation='rabbit', context='Белый кролик бежал.'); second = self.card('hatter', translation='шляпник')
        self.due_in(first['id'], 'good', NOW)
        edited = trainer.update_card({'id': second['id'], 'translation': 'Шляпа', 'context': 'The Hatter spoke.'})['card']
        self.assertEqual((edited['translation'], edited['reps']), ('Шляпа', 0))
        self.assertEqual([c['term'] for c in trainer.list_cards('ШЛЯП')['cards']], ['hatter'])
        self.assertEqual([c['term'] for c in trainer.list_cards('белый')['cards']], ['Кролик'])
        self.assertEqual(trainer.list_cards('100%')['total'], 0); self.assertEqual(trainer.list_cards('')['total'], 2)
        with self.assertRaises(ValueError): trainer.update_card({'id': second['id'], 'term': 'КРОЛИК'})
        self.assertEqual(trainer.update_card({'id': first['id'], 'term': 'Кроль'})['card']['reps'], 1)
        removed = trainer.delete_card({'id': first['id']})
        self.assertEqual((removed['deleted'], removed['counts']['total']), (first['id'], 1))
        with jobs.connection() as db: self.assertEqual(db.execute('SELECT COUNT(*) FROM trainer_reviews').fetchone()[0], 0)
        for body in ({'id': first['id']}, {'id': 'z'}, {}):
            with self.assertRaises(ValueError): trainer.delete_card(body)
        self.assertEqual(trainer.list_cards()['total'], 1)

    def test_list_pages(self):
        for n in range(7): self.card('word %d' % n, NOW + n)
        page = trainer.list_cards(offset=5, limit=5)
        self.assertEqual((page['total'], len(page['cards'])), (7, 2)); self.assertEqual(page['cards'][0]['term'], 'word 1')
        for bad in ((-1, 5), (0, 0), (0, 501)):
            with self.assertRaises(ValueError): trainer.list_cards('', *bad)

    def test_export_csv_and_anki(self):
        book = self.book('Text.', 'Моя книга.txt')
        self.card('rabbit', translation='кролик', context='A "rabbit",\nran.', book_id=book, position=CFI)
        self.card('=SUM(A1)', NOW + 1, translation='-1', context='tab\there')
        csv_out = trainer.export('csv'); self.assertEqual(csv_out['filename'], 'BookBridge-trainer.csv'); self.assertTrue(csv_out['data'].startswith('﻿'))
        rows = list(csv.reader(io.StringIO(csv_out['data'].lstrip('﻿'))))
        self.assertEqual(rows[0], [x['label'] for x in trainer.opts()['export']['columns']])
        self.assertEqual(rows[1][:3], ['rabbit', 'кролик', 'A "rabbit", ran.']); self.assertEqual(rows[1][3], 'Моя книга')
        self.assertEqual(rows[2][:3], ["'=SUM(A1)", "'-1", 'tab here'])
        anki = trainer.export('anki')['data'].split('\n')
        self.assertEqual(anki[:3], ['#separator:tab', '#html:false', '#tags column:5']); self.assertEqual(anki[-1], '')
        notes = [line.split('\t') for line in anki[3:-1]]
        self.assertEqual([len(n) for n in notes], [5, 5]); self.assertEqual(notes[0][:3], ['rabbit', 'кролик', 'A "rabbit", ran.']); self.assertEqual(notes[0][4], 'bookbridge')
        self.assertEqual(notes[1][2], 'tab here')
        with self.assertRaises(ValueError): trainer.export('pdf')

    def test_schema_keeps_everything_the_screen_needs(self):
        with jobs.connection() as db: columns = {r['name'] for r in db.execute('PRAGMA table_info(trainer_cards)')}
        self.assertTrue({'term', 'translation', 'context', 'book_id', 'position', 'lang', 'target', 'state', 'stability', 'difficulty', 'due', 'last_review', 'created'} <= columns)


class CaptureTests(TrainerCase):
    def capture(self, probe, **body):
        with patch.object(trainer.providers, 'probe', probe): return trainer.capture({'term': 'curious', 'context': 'Curious sentence.', 'book_id': self.book('Text.'), 'position': CFI, **body}, NOW)

    def test_translation_comes_from_the_configured_provider(self):
        calls = []
        def probe(provider, source, target, text, model=None): calls.append((provider, source, target, text)); return {'translation': ' любопытный \n'}
        result = self.capture(probe); c = settings.config()
        self.assertTrue(result['created'] and result['translated']); self.assertEqual(result['card']['translation'], 'любопытный')
        self.assertEqual(calls, [(c['translation']['provider'], c['translation']['source'], c['translation']['target'], 'curious')])
        self.assertEqual(result['card']['position'], CFI)
        with patch.object(trainer.providers, 'probe', side_effect=AssertionError('a known translation must not be requested again')):
            again = trainer.capture({'term': 'Curious', 'context': 'Another curious sentence.', 'book_id': result['card']['book_id']}, NOW)
        self.assertFalse(again['created']); self.assertEqual(again['card']['context'], 'Another curious sentence.')

    def test_missing_translation_still_saves_the_card_and_says_why(self):
        def refused(*args, **kwargs): raise ValueError('Модель не запущена.')
        result = self.capture(refused)
        self.assertTrue(result['created']); self.assertFalse(result['translated']); self.assertEqual(result['error'], 'Модель не запущена.')
        self.assertEqual(result['card']['translation'], ''); self.assertEqual(trainer.list_cards()['total'], 1)
        def broken(*args, **kwargs): raise RuntimeError('secret connection details')
        other = self.capture(broken, term='peculiar')
        self.assertFalse(other['translated']); self.assertNotIn('secret', other['error']); self.assertTrue(other['error'])
        empty = self.capture(lambda *a, **k: {'translation': '  '}, term='sudden'); self.assertFalse(empty['translated']); self.assertTrue(empty['error'])
        later = self.capture(lambda *a, **k: {'translation': 'любопытный'}, term='curious')
        self.assertFalse(later['created']); self.assertTrue(later['translated'])

    def test_bad_capture_requests_never_reach_the_provider(self):
        book = self.book('Text.')
        with patch.object(trainer.providers, 'probe', side_effect=AssertionError('provider must not be called')):
            for body in [{'term': 'x'}, {'term': 'x', 'book_id': 'f' * 32}, {'term': '', 'book_id': book}, {'term': 'x', 'book_id': book, 'position': {'type': 'epub_cfi', 'value': 'bad'}},
                         {'term': 'x', 'book_id': book, 'extra': 1}, {'term': 'x' * 500, 'book_id': book}]:
                with self.subTest(body=body), self.assertRaises(ValueError): trainer.capture(body)
        self.assertEqual(trainer.list_cards()['total'], 0)


class SuggestTests(TrainerCase):
    def test_real_text_gives_rare_frequent_words_and_expressions_without_function_words(self):
        book = self.book(); before = hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
        result = trainer.suggest({'book_id': book, 'limit': 40}); rows = result['suggestions']; s = trainer.opts()['suggest']
        stop = set(s['stopwords']['en'].split()); common = stop | set(s['common_words']['en'].split())
        self.assertEqual(len(rows), 40); self.assertEqual({r['kind'] for r in rows}, {'word', 'phrase'})
        self.assertEqual([r['count'] for r in rows], sorted((r['count'] for r in rows), reverse=True))
        for r in rows:
            parts = r['term'].split()
            if r['kind'] == 'word': self.assertEqual(len(parts), 1); self.assertNotIn(r['term'], common); self.assertGreaterEqual(len(r['term']), s['min_word_chars'])
            else: self.assertTrue(s['phrase_min_words'] <= len(parts) <= s['phrase_max_words']); self.assertNotIn(parts[0], stop); self.assertNotIn(parts[-1], stop)
            self.assertGreaterEqual(r['count'], s['min_word_count'] if r['kind'] == 'word' else s['min_phrase_count'])
            self.assertIn(r['term'].split()[0][:4], r['context'].casefold()); self.assertLessEqual(len(r['context']), trainer.capture_options()['context_max_chars'])
        terms = {r['term'] for r in trainer.suggest({'book_id': book, 'limit': 100})['suggestions']}
        self.assertTrue({'jury', 'hastily', 'sat down', 'beg your pardon'} <= terms)  # frequent in the book and not everyday vocabulary
        self.assertFalse({'alice', 'the', 'and', 'would', 'down', 'electronic'} & terms)  # name, function words, everyday word, licence text
        self.assertEqual(hashlib.sha256(SAMPLE.read_bytes()).hexdigest(), before)

    def test_known_cards_are_not_suggested_again_and_limits_are_checked(self):
        book = self.book(); first = trainer.suggest({'book_id': book, 'limit': 5})['suggestions']
        added = trainer.add_many({'book_id': book, 'items': [{'term': r['term'], 'context': r['context']} for r in first]}, NOW)
        self.assertEqual((added['created'], added['updated'], added['counts']['total']), (5, 0, 5))
        again = trainer.add_many({'book_id': book, 'items': [{'term': first[0]['term'].upper(), 'context': 'Changed.'}]}, NOW)
        self.assertEqual((again['created'], again['updated']), (0, 1))
        later = {r['term'] for r in trainer.suggest({'book_id': book, 'limit': 5})['suggestions']}
        self.assertFalse(later & {r['term'] for r in first})
        for body in [{'book_id': book, 'limit': 0}, {'book_id': book, 'limit': 101}, {'book_id': book, 'limit': True}, {'book_id': 'f' * 32}, {'book_id': book, 'lang': 'xx'}, {'limit': 3}, {'book_id': book, 'what': 1}]:
            with self.subTest(body=body), self.assertRaises(ValueError): trainer.suggest(body)
        for body in [{'book_id': book, 'items': []}, {'book_id': book, 'items': [{'bad': 1}]}, {'book_id': book}]:
            with self.assertRaises(ValueError): trainer.add_many(body)

    def test_expressions_need_repetition_and_names_are_skipped(self):
        text = ' '.join(['The old lantern flickered. Sir Percival burst into tears, and Sir Percival left. Sudden thunder cracked. A silver lantern.'] * 3 + ['Nothing else here.'])
        rows = trainer.suggest_terms([text], trainer.opts()['suggest'], 'en')
        terms = {r['term']: r for r in rows}
        self.assertIn('burst into tears', terms); self.assertIn('lantern', terms); self.assertEqual(terms['lantern']['count'], 6)
        self.assertNotIn('percival', terms); self.assertNotIn('sir percival', terms); self.assertNotIn('burst into', terms)
        self.assertNotIn('into tears', terms)


class RouteTests(TrainerCase):
    def test_routes_dispatch_to_the_functions(self):
        post = lambda path, body: (lambda h: (trainer.post(h, '/api/trainer/' + path, {}, None), h.sent)[1])(Handler(body))
        value, status, *_ = post('cards', {'term': 'rabbit', 'translation': 'кролик'}); identity = value['card']['id']; self.assertEqual(status, 200)
        self.assertEqual(post('review', {'id': identity, 'rating': 'good'})[0]['counts']['reviewed_today'], 1)
        self.assertEqual(post('check', {'id': identity, 'answer': 'кролик', 'mode': 'typing'})[0]['correct'], True)
        get = lambda path, q=None: (lambda h: (trainer.get(h, '/api/trainer/' + path, q or {}, None), h.sent)[1])(Handler())
        self.assertEqual(get('cards', {'q': 'rab'})[0]['total'], 1); self.assertEqual(get('overview')[0]['counts']['total'], 1)
        self.assertEqual(get('session', {'mode': 'typing'})[0]['mode'], 'typing')
        data, status, content_type, name = get('export', {'format': 'csv'}); self.assertEqual((status, name), (200, 'BookBridge-trainer.csv')); self.assertIn('text/csv', content_type)
        self.assertEqual(get('nothing')[1], 404); self.assertEqual(post('nothing', {})[1], 404)
        with self.assertRaises(ValueError): get('cards', {'offset': '-1'})
        with patch.object(trainer.providers, 'probe', return_value={'translation': 'зайчик'}): self.assertEqual(post('translate', {'text': 'bunny'})[0], {'translation': 'зайчик'})
        self.assertEqual(post('cards/delete', {'id': identity})[0]['counts']['total'], 0)


class HttpTests(TrainerCase):
    def setUp(self):
        super().setUp()
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler); self.thread = threading.Thread(target=self.http.serve_forever, daemon=True); self.thread.start()
        self.base = 'http://127.0.0.1:%d' % self.http.server_port
        self.client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())); self.client.open(self.base + '/').read()

    def tearDown(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join(); super().tearDown()

    def call(self, path, body=None):
        request = urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(), {'Origin': self.base, 'Content-Type': 'application/json'})
        with self.client.open(request, timeout=20) as response: return response.status, response.headers, response.read()

    def test_real_server_serves_routes_assets_and_exports(self):
        status, _, data = self.call('/api/trainer/cards', {'term': 'rabbit', 'translation': 'кролик'}); card = json.loads(data)['card']
        self.assertEqual(status, 200); self.assertEqual(json.loads(self.call('/api/trainer/review', {'id': card['id'], 'rating': 'easy'})[2])['card']['reps'], 1)
        _, headers, data = self.call('/api/trainer/export?format=anki'); self.assertIn('BookBridge-trainer-anki.txt', headers['Content-Disposition']); self.assertIn('rabbit\tкролик', data.decode())
        for path, kind in [('/plugins/trainer.mjs', 'javascript'), ('/plugins/trainer.css', 'css'), ('/reader/trainer-capture.mjs', 'javascript')]:
            with self.subTest(path=path):
                _, headers, data = self.call(path); self.assertIn(kind, headers['Content-Type']); self.assertTrue(data)
        css = self.call('/plugins/trainer.css')[2]; self.assertIn(b'@media (min-width', css); self.assertNotIn(b'(--', css.replace(b'var(--', b''))
        with self.assertRaises(urllib.error.HTTPError) as error: self.call('/api/trainer/cards', {'term': ''})
        self.assertEqual(error.exception.code, 400); self.assertIn('Слово', json.loads(error.exception.read())['error'])
        with self.assertRaises(urllib.error.HTTPError) as error: urllib.request.urlopen(self.base + '/api/trainer/overview')
        self.assertEqual(error.exception.code, 403)


class ConfigTests(unittest.TestCase):
    def test_real_configuration_is_valid_and_wired_into_the_application(self):
        c = settings.config(); trainer.validate(c); extensions.validate(c); ui.validate(c); reader_settings._reader(c)
        row = next(r for r in c['plugins']['builtins'] if r['id'] == 'trainer')
        self.assertEqual((row['routes'], row['validator'], row['hooks']), ('/api/trainer/', 'validate', {'startup': 'init'}))
        self.assertIn(next(r for r in c['ui']['navigation'] if r['id'] == 'trainer'), [{'id': 'trainer', 'label': 'Тренер', 'icon': 'cards', 'plugin': 'trainer', 'module': 'plugins/trainer.mjs'}])
        addon = next(a for a in c['ui']['reader']['addons'] if a['id'] == 'trainer'); self.assertEqual(addon['module'], 'trainer-capture.mjs')
        t = c['trainer']; self.assertEqual((t['retention'], t['session_size'], t['new_per_day']), (.9, 20, 20)); self.assertEqual([m['id'] for m in t['modes']], list(trainer.MODES))
        from fsrs import Scheduler
        self.assertEqual(trainer._scheduler(t).desired_retention, .9); self.assertIs(type(trainer._scheduler(t)), Scheduler)

    def test_broken_trainer_settings_are_refused(self):
        def broken(path, value):
            c = copy.deepcopy(settings.config()); target = c
            for key in path[:-1]: target = target[key]
            if value is KeyError: del target[path[-1]]
            else: target[path[-1]] = value
            return c
        for path, value in [(['trainer', 'retention'], 1.5), (['trainer', 'retention'], True), (['trainer', 'session_size'], 0), (['trainer', 'new_per_day'], -1), (['trainer', 'modes'], []),
                            (['trainer', 'modes'], [{'id': 'flash', 'label': 'x'}]), (['trainer', 'default_mode'], 'flash'), (['trainer', 'learning_steps_s'], [600, 60]), (['trainer', 'labels', 'rate_good'], ' '),
                            (['trainer', 'labels', 'start'], KeyError), (['trainer', 'suggest', 'stopwords'], 'the'), (['trainer', 'suggest', 'max_limit'], 0), (['trainer', 'export', 'csv_filename'], '../x.csv'),
                            (['trainer', 'export', 'columns'], [{'id': 'secret', 'label': 'x'}]), (['trainer', 'fuzzing'], 'yes'), (['trainer'], KeyError)]:
            with self.subTest(path=path, value=value), self.assertRaises(ValueError): trainer.validate(broken(path, value))
        c = copy.deepcopy(settings.config()); c['ui']['reader']['addons'] = [a for a in c['ui']['reader']['addons'] if a['id'] != 'trainer']
        with self.assertRaises(ValueError): trainer.validate(c)
        c = copy.deepcopy(settings.config()); next(a for a in c['ui']['reader']['addons'] if a['id'] == 'trainer')['capture']['context_max_chars'] = 0
        with self.assertRaises(ValueError): trainer.validate(c)

    def test_ownership_and_dependency_pins(self):
        c = settings.config(); row = next(r for r in c['plugins']['builtins'] if r['id'] == 'trainer')
        for file in row['files']: self.assertTrue((settings.ROOT / file).is_file(), file)
        requirements = (settings.ROOT / 'requirements.txt').read_text(encoding='utf-8').split()
        self.assertTrue(any(line.startswith('fsrs>=') and ',<' in line for line in requirements))


if __name__ == '__main__':
    unittest.main()
