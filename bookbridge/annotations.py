"""Selection-addon data: stable text offsets plus a quote, separate from book originals."""
import json
import logging
import re
import time
import uuid
from . import jobs, library
from .settings import config, is_id


def init():
    with jobs.connection() as db:
        db.execute('CREATE TABLE IF NOT EXISTS reader_annotations('
                   'id TEXT PRIMARY KEY, book_id TEXT NOT NULL, anchor TEXT NOT NULL, '
                   'color TEXT NOT NULL, note TEXT NOT NULL, created REAL NOT NULL, deleted INTEGER NOT NULL DEFAULT 0, UNIQUE(book_id,anchor))')
        if 'deleted' not in {r[1] for r in db.execute('PRAGMA table_info(reader_annotations)')}:db.execute('ALTER TABLE reader_annotations ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0')


def options():
    addon=next((a for a in config()['ui']['reader']['addons'] if a['id']=='selection'),{})
    opts=addon.get('annotations',{})
    if not addon.get('enabled') or not opts.get('enabled'):
        raise ValueError('Пометки отключены в настройках расширения.')
    return opts


def list_marks(book_id=None):
    if book_id is not None:library.get_book(book_id)
    with jobs.connection() as db:
        sql='SELECT a.id,a.book_id,a.anchor,a.color,a.note,a.created,b.title AS book_title FROM reader_annotations a JOIN books b ON b.file_id=a.book_id'
        rows=db.execute(sql+' WHERE a.deleted=0'+(' AND a.book_id=?' if book_id is not None else '')+' ORDER BY a.created,a.id', (book_id,) if book_id is not None else ()).fetchall()
    try:
        marks=[{**dict(row),'anchor':json.loads(row['anchor'])} for row in rows]
    except (ValueError,TypeError):
        logging.warning('Stored annotation anchor is unreadable.')
        raise ValueError('Не удалось прочитать сохранённую пометку.') from None
    return {'book_id':book_id,'marks':marks}


def validate_content(anchor,color,note,meta,opts,quote_limit):
    if type(anchor) is not dict or set(anchor)!={'scope','start','end','quote'}:
        raise ValueError('Некорректное положение выделения.')
    scope,start,end,quote=(anchor[k] for k in ('scope','start','end','quote'))
    if not isinstance(scope,str) or len(scope)>library.LOCATION_LIMIT:raise ValueError('Некорректная глава выделения.')
    if meta['format'] in library.page_formats():
        if not re.fullmatch(r'pdf:[1-9][0-9]*',scope) or not 1<=int(scope[4:])<=meta['pages']:
            raise ValueError('Страница вне диапазона книги.')
    elif meta['format'] in library.location_formats():
        if not scope.startswith('epub:') or not scope[5:]:raise ValueError('Некорректная глава выделения.')
    else:raise ValueError('Формат не поддерживает пометки.')
    if type(start) is not int or type(end) is not int or not 0<=start<end<=10000000:
        raise ValueError('Некорректные границы выделения.')
    if not isinstance(quote,str) or not quote.strip() or len(quote)>quote_limit:
        raise ValueError('Выделенный фрагмент пустой или слишком длинный.')
    try: units=len(quote.encode('utf-16-le'))//2
    except UnicodeError:raise ValueError('Некорректный текст выделения.') from None
    if units!=end-start:raise ValueError('Текст не соответствует границам выделения.')
    if color not in [x['id'] for x in opts['colors']]:raise ValueError('Неизвестный цвет пометки.')
    if not isinstance(note,str) or len(note)>opts['note_max_chars']:
        raise ValueError('Заметка слишком длинная.')
    return json.dumps(anchor,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def save_mark(body):
    opts=options()
    if type(body) is not dict or set(body)!={'id','anchor','color','note'}:
        raise ValueError('Укажите книгу, выделение, цвет и заметку.')
    book_id=body['id'];library.get_book(book_id);meta=jobs.getfile(book_id)
    if meta.get('state')!='ready':raise ValueError('Книга ещё не готова.')
    anchor=validate_content(body['anchor'],body['color'],body['note'],meta,opts,config()['ui']['quick_translation']['max_chars'])
    with jobs.connection() as db:
        db.execute('INSERT INTO reader_annotations(id,book_id,anchor,color,note,created) VALUES(?,?,?,?,?,?) '
                   'ON CONFLICT(book_id,anchor) DO UPDATE SET color=excluded.color,note=excluded.note,deleted=0',
                   (uuid.uuid4().hex,book_id,anchor,body['color'],body['note'],time.time()))
    return list_marks(book_id)


def _mark_id(body):
    options()
    if type(body) is not dict or set(body)!={'id','mark_id'}:raise ValueError('Укажите книгу и пометку.')
    library.get_book(body['id'])
    if not is_id(body['mark_id']):
        raise ValueError('Некорректная пометка.')
    return body['id'],body['mark_id']


def remove_mark(body):
    book_id,mark_id=_mark_id(body)
    with jobs.connection() as db:
        if db.execute('UPDATE reader_annotations SET deleted=1 WHERE book_id=? AND id=? AND deleted=0',(book_id,mark_id)).rowcount!=1:
            raise ValueError('Пометка не найдена.')
    return list_marks(body['id'])


def restore_mark(body):
    book_id,mark_id=_mark_id(body)
    with jobs.connection() as db:
        if db.execute('UPDATE reader_annotations SET deleted=0 WHERE book_id=? AND id=?',(book_id,mark_id)).rowcount!=1:raise ValueError('Пометка не найдена.')
    return list_marks(book_id)


def export_marks(book_id=None):
    c=config()
    from .reader_settings import _reader
    reader=_reader(c);opts=next(a['annotations'] for a in reader['addons'] if a['id']=='selection')
    result=list_marks(book_id);identities={m['book_id'] for m in result['marks']};books=[]
    with jobs.connection() as db:
        for identity in sorted(identities):
            row=db.execute('SELECT file_id,title,sha256,format FROM books WHERE file_id=?',(identity,)).fetchone();books.append(dict(row))
    return {'filename':opts['export_filename'],'data':{'type':'bookbridge.annotations','version':1,'books':books,'marks':result['marks']}}
