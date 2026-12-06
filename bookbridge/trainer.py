"""Trainer plugin: vocabulary cards beside the library. Intervals come from the ready-made fsrs library; books are only read."""
import csv,difflib,io,json,re,sqlite3,threading,time,uuid
from collections import Counter
from datetime import datetime,timedelta,timezone
from . import bookmarks,jobs,library,providers
from .settings import config,RemoteError,is_id

RATINGS=('again','hard','good','easy')
MODES=('recognition','typing','cloze')
LABELS={'title','tab_session','tab_cards','tab_suggest','due','new','learned','mode','plan','start','empty_session','progress','show','check','answer','correct','almost','wrong','rate_again','rate_hard','rate_good','rate_easy','speak','open_book','done','more','no_translation','search','add','edit','delete','confirm_delete','cancel','term','translation','context','translate','translating','export_csv','export_anki','list_empty','list_more','total','suggest_book','suggest_limit','suggest_run','suggest_busy','suggest_empty','suggest_add','suggest_all','suggest_added','kind_word','kind_phrase','count_times','state_new','state_due','error','saved','blank'}
EXPORT_FIELDS=('term','translation','context','book','lang','target')
_LOCK=threading.RLock()
SCHEMA=('CREATE TABLE IF NOT EXISTS trainer_cards('
        'id TEXT PRIMARY KEY, term TEXT NOT NULL, key TEXT NOT NULL, translation TEXT NOT NULL DEFAULT \'\', context TEXT NOT NULL DEFAULT \'\', '
        'search TEXT NOT NULL, book_id TEXT, position TEXT NOT NULL DEFAULT \'\', lang TEXT NOT NULL, target TEXT NOT NULL, '
        'state INTEGER NOT NULL DEFAULT 1, step INTEGER, stability REAL, difficulty REAL, due REAL NOT NULL, last_review REAL, introduced REAL, '
        'reps INTEGER NOT NULL DEFAULT 0, lapses INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL, UNIQUE(key,lang,target))',
        'CREATE INDEX IF NOT EXISTS trainer_cards_due ON trainer_cards(due)',
        'CREATE TABLE IF NOT EXISTS trainer_reviews(id INTEGER PRIMARY KEY AUTOINCREMENT, card_id TEXT NOT NULL, rating INTEGER NOT NULL, reviewed REAL NOT NULL, mode TEXT NOT NULL)',
        'CREATE INDEX IF NOT EXISTS trainer_reviews_card ON trainer_reviews(card_id)')
SELECT='SELECT c.*,b.title AS book_title FROM trainer_cards c LEFT JOIN books b ON b.file_id=c.book_id'
WORD=re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)?")
SENTENCE=re.compile(r'(?<=[.!?…])["”’)\]]*\s+|\n\s*\n')


def init():
    _open().close()


def _open():
    db=jobs.connection()
    for sql in SCHEMA:db.execute(sql)
    return db


def opts(c=None):return (c or config())['trainer']


def capture_options(c=None):
    row=next((a for a in (c or config())['ui']['reader']['addons'] if a['id']=='trainer'),None)
    if row is None:raise ValueError('В настройках чтения нет дополнения «Тренер».')
    return row['capture']


def _number(source,key,low,high,integer=True,name=None):
    value=source.get(key)
    if type(value) is bool or not isinstance(value,int if integer else (int,float)) or not low<=value<=high:
        raise ValueError(f'Тренер: «{name or key}» — от {low} до {high}.')


def _text_map(rows,name):
    if not isinstance(rows,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in rows.items()):raise ValueError(f'Тренер: проверьте списки {name}.')


def validate(c):
    t=c.get('trainer')
    if not isinstance(t,dict):raise ValueError('Тренер: нет раздела trainer в настройках.')
    for key,low,high,integer in [('retention',.7,.99,False),('session_size',1,200,True),('new_per_day',0,500,True),('max_interval_days',1,36500,True),('learned_stability_days',1,3650,False),('day_start_hour',0,23,True),('requeue_s',0,3600,True),('typing_similarity',.5,1,False),('list_page_size',5,500,True),('search_delay_ms',0,2000,True),('confirm_ms',500,60000,True),('translation_max_chars',1,2000,True)]:_number(t,key,low,high,integer)
    if type(t.get('fuzzing')) is not bool:raise ValueError('Тренер: «fuzzing» — да или нет.')
    for key in ('learning_steps_s','relearning_steps_s'):
        steps=t.get(key)
        if not isinstance(steps,list) or len(steps)>8 or any(type(s) is not int or not 1<=s<=86400 for s in steps) or steps!=sorted(steps):raise ValueError(f'Тренер: «{key}» — до 8 возрастающих чисел секунд.')
    if not isinstance(t.get('cloze_blank'),str) or not t['cloze_blank'].strip() or len(t['cloze_blank'])>20:raise ValueError('Тренер: проверьте знак пропуска.')
    modes=t.get('modes')
    if not isinstance(modes,list) or not modes or any(not isinstance(m,dict) or m.get('id') not in MODES or not isinstance(m.get('label'),str) or not m['label'].strip() for m in modes) or len({m['id'] for m in modes})!=len(modes):raise ValueError('Тренер: проверьте режимы занятий.')
    if t.get('default_mode') not in {m['id'] for m in modes}:raise ValueError('Тренер: режим по умолчанию должен быть в списке режимов.')
    labels=t.get('labels')
    if not isinstance(labels,dict) or any(not isinstance(labels.get(k),str) or not labels[k].strip() for k in LABELS):raise ValueError('Тренер: проверьте подписи экрана.')
    export=t.get('export')
    if not isinstance(export,dict) or any(not isinstance(export.get(k),str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}',export[k]) for k in ('csv_filename','anki_filename')) or type(export.get('csv_bom')) is not bool or not isinstance(export.get('anki_tag'),str) or not re.fullmatch(r'\S+',export['anki_tag']):raise ValueError('Тренер: проверьте параметры экспорта.')
    cols=export.get('columns')
    if not isinstance(cols,list) or not cols or any(not isinstance(x,dict) or x.get('id') not in EXPORT_FIELDS or not isinstance(x.get('label'),str) or not x['label'].strip() for x in cols):raise ValueError('Тренер: проверьте столбцы CSV.')
    if not isinstance(export.get('anki_fields'),list) or not export['anki_fields'] or any(f not in EXPORT_FIELDS for f in export['anki_fields']):raise ValueError('Тренер: проверьте поля для Anki.')
    s=t.get('suggest')
    if not isinstance(s,dict):raise ValueError('Тренер: проверьте параметры подбора слов.')
    for key,low,high,integer in [('default_limit',1,500,True),('max_limit',1,500,True),('phrase_share',0,1,False),('min_word_chars',2,20,True),('min_word_count',1,1000,True),('min_phrase_count',1,1000,True),('phrase_min_words',2,4,True),('phrase_max_words',2,4,True)]:_number(s,key,low,high,integer)
    if s['default_limit']>s['max_limit'] or s['phrase_min_words']>s['phrase_max_words']:raise ValueError('Тренер: проверьте границы подбора слов.')
    _text_map(s.get('stopwords'),'служебных слов');_text_map(s.get('common_words'),'частых слов')
    if any(not isinstance(s.get(k),str) for k in ('body_start','body_end')):raise ValueError('Тренер: проверьте начало и конец текста книги для подбора.')
    if not s['stopwords']:raise ValueError('Тренер: укажите хотя бы один список служебных слов.')
    cap=next((a.get('capture') for a in c['ui']['reader']['addons'] if a['id']=='trainer'),None)
    if not isinstance(cap,dict):raise ValueError('Тренер: в дополнениях чтения нет параметров захвата.')
    for key,low,high in [('term_max_chars',1,500),('context_max_chars',1,2000),('message_ms',500,60000)]:_number(cap,key,low,high)


def _scheduler(t):
    try:from fsrs import Scheduler
    except ImportError:raise ValueError('Не установлена библиотека fsrs. Выполните: pip install -r requirements.txt') from None
    steps=lambda values:tuple(timedelta(seconds=s) for s in values)
    return Scheduler(desired_retention=t['retention'],learning_steps=steps(t['learning_steps_s']),relearning_steps=steps(t['relearning_steps_s']),maximum_interval=t['max_interval_days'],enable_fuzzing=t['fuzzing'])


def _when(stamp):return datetime.fromtimestamp(stamp,timezone.utc)


def _card(row):
    from fsrs import Card,State
    return Card(card_id=0,state=State(row['state']),step=row['step'],stability=row['stability'],difficulty=row['difficulty'],due=_when(row['due']),last_review=_when(row['last_review']) if row['last_review'] is not None else None)


def _key(term):
    key=' '.join(re.findall(r'[^\W_]+',term.casefold().replace('’',"'")))
    if not key:raise ValueError('В слове или выражении нет букв.')
    return key


def _text(value,limit,name,required=False):
    if not isinstance(value,str):raise ValueError(f'{name}: нужен текст.')
    value=' '.join(value.split())
    try:value.encode('utf-8')
    except UnicodeError:raise ValueError(f'{name}: недопустимые символы.') from None
    if required and not value:raise ValueError(f'{name}: заполните поле.')
    if len(value)>limit:raise ValueError(f'{name}: не больше {limit} знаков.')
    return value


def _lang(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{1,15}',value):raise ValueError('Укажите код языка, например en или ru.')
    return value


def _id(value):
    if not is_id(value):raise ValueError('Карточка не найдена.')
    return value


def _place(book_id,position):
    if book_id in (None,''):
        if position:raise ValueError('Положение указано без книги.')
        return None,''
    library.get_book(book_id)
    if position in (None,''):return book_id,''
    return book_id,json.dumps(bookmarks._validate_location(position,jobs.getfile(book_id)),sort_keys=True,separators=(',',':'))


def cloze(context,term,blank):
    if not context:return None
    text,n=re.subn(r'(?<!\w)'+r'\s+'.join(map(re.escape,term.split()))+r'(?!\w)',lambda m:blank,context,flags=re.I)
    return text if n else None


def _day_start(now,t):
    moment=datetime.fromtimestamp(now);start=moment.replace(hour=t['day_start_hour'],minute=0,second=0,microsecond=0)
    return (start-timedelta(days=1) if moment<start else start).timestamp()


def counts(db,t,now):
    start=_day_start(now,t)
    r=db.execute('SELECT COUNT(*) total,SUM(last_review IS NULL) fresh,SUM(last_review IS NOT NULL AND due<=?) due,SUM(state=2 AND stability>=?) learned,SUM(introduced>=?) introduced FROM trainer_cards',(now,t['learned_stability_days'],start)).fetchone()
    fresh,introduced=r['fresh'] or 0,r['introduced'] or 0
    return {'total':r['total'],'due':r['due'] or 0,'new':min(fresh,max(0,t['new_per_day']-introduced)),'new_total':fresh,'learned':r['learned'] or 0,'reviewed_today':db.execute('SELECT COUNT(*) FROM trainer_reviews WHERE reviewed>=?',(start,)).fetchone()[0]}


def _public(row,t,mode=None):
    c=dict(row);position=c.pop('position');c.pop('key');c.pop('search')
    c['position']=json.loads(position) if position else None
    c['new']=c['last_review'] is None;c['learned']=c['state']==2 and (c['stability'] or 0)>=t['learned_stability_days']
    c['cloze']=cloze(c['context'],c['term'],t['cloze_blank'])
    if mode:c['mode']=mode if mode=='recognition' or (mode=='typing' and c['translation']) or (mode=='cloze' and c['cloze']) else 'recognition'
    return c


def overview(now=None):
    t=opts()
    with _open() as db:return {'counts':counts(db,t,time.time() if now is None else now)}


def session(mode=None,now=None):
    t=opts();now=time.time() if now is None else now;mode=mode or t['default_mode']
    if mode not in {m['id'] for m in t['modes']}:raise ValueError('Неизвестный режим занятия.')
    with _open() as db:
        n=counts(db,t,now);size=t['session_size']
        rows=db.execute(SELECT+' WHERE c.last_review IS NOT NULL AND c.due<=? ORDER BY c.due,c.created LIMIT ?',(now,size)).fetchall()
        room=min(size-len(rows),n['new'])
        if room>0:rows+=db.execute(SELECT+' WHERE c.last_review IS NULL ORDER BY c.created,c.id LIMIT ?',(room,)).fetchall()
    return {'mode':mode,'cards':[_public(r,t,mode) for r in rows],'counts':n,'requeue_s':t['requeue_s']}


def list_cards(q='',offset=0,limit=None):
    t=opts()
    if not isinstance(q,str) or len(q)>200:raise ValueError('Запрос слишком длинный.')
    limit=t['list_page_size'] if limit is None else limit
    if type(offset) is not int or type(limit) is not int or offset<0 or not 1<=limit<=500:raise ValueError('Некорректный диапазон списка.')
    where,args=('',()) if not q.strip() else (" WHERE c.search LIKE ? ESCAPE '\\'",('%'+' '.join(q.split()).casefold().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%',))
    with _open() as db:
        total=db.execute('SELECT COUNT(*) FROM trainer_cards c'+where,args).fetchone()[0]
        rows=db.execute(SELECT+where+' ORDER BY c.created DESC,c.id LIMIT ? OFFSET ?',args+(limit,offset)).fetchall()
    return {'cards':[_public(r,t) for r in rows],'total':total,'offset':offset}


def _get(db,identity):
    row=db.execute(SELECT+' WHERE c.id=?',(_id(identity),)).fetchone()
    if row is None:raise ValueError('Карточка не найдена.')
    return row


def _search(term,translation,context):return ' '.join((term,translation,context)).casefold()


def save_card(body,now=None):
    """Create a card; the same term in the same language pair only refreshes context, place and an empty translation."""
    t,cap,tr=opts(),capture_options(),config()['translation'];now=time.time() if now is None else now
    if type(body) is not dict or 'term' not in body or not set(body)<={'term','translation','context','book_id','position','lang','target'}:raise ValueError('Укажите слово или выражение.')
    term=_text(body['term'],cap['term_max_chars'],'Слово или выражение',True);key=_key(term)
    translation=_text(body.get('translation',''),t['translation_max_chars'],'Перевод');context=_text(body.get('context',''),cap['context_max_chars'],'Предложение')
    lang,target=_lang(body.get('lang',tr['source'])),_lang(body.get('target',tr['target']));book_id,position=_place(body.get('book_id'),body.get('position'))
    with _LOCK,_open() as db:
        row=db.execute('SELECT * FROM trainer_cards WHERE key=? AND lang=? AND target=?',(key,lang,target)).fetchone()
        if row:
            translation=row['translation'] or translation
            if not context:context,book_id,position=row['context'],row['book_id'],row['position']
            db.execute('UPDATE trainer_cards SET translation=?,context=?,book_id=?,position=?,search=?,updated=? WHERE id=?',(translation,context,book_id,position,_search(row['term'],translation,context),now,row['id']))
            identity,created=row['id'],False
        else:
            identity,created=uuid.uuid4().hex,True
            db.execute('INSERT INTO trainer_cards(id,term,key,translation,context,search,book_id,position,lang,target,due,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(identity,term,key,translation,context,_search(term,translation,context),book_id,position,lang,target,now,now,now))
        card=_public(_get(db,identity),t)
    return {'card':card,'created':created}


def update_card(body):
    t,cap=opts(),capture_options()
    if type(body) is not dict or 'id' not in body or not set(body)<={'id','term','translation','context'}:raise ValueError('Укажите карточку и изменяемые поля.')
    with _LOCK,_open() as db:
        row=_get(db,body['id']);term=_text(body.get('term',row['term']),cap['term_max_chars'],'Слово или выражение',True)
        translation=_text(body.get('translation',row['translation']),t['translation_max_chars'],'Перевод');context=_text(body.get('context',row['context']),cap['context_max_chars'],'Предложение')
        try:db.execute('UPDATE trainer_cards SET term=?,key=?,translation=?,context=?,search=?,updated=? WHERE id=?',(term,_key(term),translation,context,_search(term,translation,context),time.time(),row['id']))
        except sqlite3.IntegrityError:raise ValueError('Такая карточка уже есть.') from None
        return {'card':_public(_get(db,row['id']),t)}


def delete_card(body):
    if type(body) is not dict or set(body)!={'id'}:raise ValueError('Укажите карточку.')
    t=opts()
    with _LOCK,_open() as db:
        identity=_get(db,body['id'])['id'];db.execute('DELETE FROM trainer_reviews WHERE card_id=?',(identity,));db.execute('DELETE FROM trainer_cards WHERE id=?',(identity,))
        return {'deleted':identity,'counts':counts(db,t,time.time())}


def review(body,now=None):
    t=opts();now=time.time() if now is None else now
    if type(body) is not dict or set(body)-{'id','rating','mode'} or {'id','rating'}-set(body) or body['rating'] not in RATINGS:raise ValueError('Укажите карточку и оценку: снова, трудно, хорошо или легко.')
    mode=body.get('mode','recognition')
    if mode not in MODES:raise ValueError('Неизвестный режим занятия.')
    from fsrs import Rating
    scheduler=_scheduler(t)
    with _LOCK,_open() as db:
        row=_get(db,body['id']);card,_=scheduler.review_card(_card(row),Rating(RATINGS.index(body['rating'])+1),_when(now))
        db.execute('UPDATE trainer_cards SET state=?,step=?,stability=?,difficulty=?,due=?,last_review=?,introduced=COALESCE(introduced,?),reps=reps+1,lapses=lapses+?,updated=? WHERE id=?',
                   (card.state.value,card.step,card.stability,card.difficulty,card.due.timestamp(),now,now,int(body['rating']=='again' and row['state']==2),now,row['id']))
        db.execute('INSERT INTO trainer_reviews(card_id,rating,reviewed,mode) VALUES(?,?,?,?)',(row['id'],RATINGS.index(body['rating'])+1,now,mode))
        return {'card':_public(_get(db,row['id']),t,mode),'counts':counts(db,t,now)}


def _norm(text):return ' '.join(re.findall(r'[^\W_]+',text.casefold().replace('ё','е')))


def check(body):
    """Typing mode compares with the translation (any variant), gap mode with the term itself."""
    t=opts()
    if type(body) is not dict or set(body)!={'id','answer','mode'} or body['mode'] not in ('typing','cloze') or not isinstance(body['answer'],str):raise ValueError('Укажите карточку, режим и ответ.')
    with _open() as db:row=_get(db,body['id'])
    expected=row['translation'] if body['mode']=='typing' else row['term']
    if not expected:raise ValueError('У карточки нет перевода. Добавьте его в списке карточек.')
    given=_norm(body['answer'][:2000]);variants={_norm(v) for v in [expected,*re.split(r'\s*[;,/]\s*',expected)]}-{''}
    best=max((difflib.SequenceMatcher(None,given,v).ratio() for v in variants),default=0) if given else 0
    return {'correct':best>=t['typing_similarity'],'exact':best==1,'expected':expected}


def translate(text,lang=None,target=None):
    c=config();tr=c['translation'];provider=next((p for p in c['providers'] if p['id']==tr['provider']),None)
    if provider is None:raise ValueError('Переводчик не выбран в настройках.')
    text=_text(text,capture_options(c)['context_max_chars'],'Текст для перевода',True)
    out=' '.join(providers.probe(provider['id'],_lang(lang or tr['source']),_lang(target or tr['target']),text,provider.get('model'))['translation'].split())
    if not out:raise ValueError('Переводчик вернул пустой ответ.')
    return out


def capture(body,now=None):
    """Card from the reader menu: a missing translation never loses the card, and the reason is returned."""
    if type(body) is not dict or not {'term','book_id'}<=set(body)<=({'term','context','book_id','position'}) or not isinstance(body['term'],str):raise ValueError('Укажите слово, книгу и положение.')
    cap=capture_options();term=_text(body['term'],cap['term_max_chars'],'Слово или выражение',True);tr=config()['translation'];_place(body['book_id'],body.get('position'))
    with _open() as db:known=db.execute('SELECT translation FROM trainer_cards WHERE key=? AND lang=? AND target=?',(_key(term),tr['source'],tr['target'])).fetchone()
    translation,error='',''
    if not (known and known['translation']):
        try:translation=translate(term)
        except Exception as e:
            error=str(e) if isinstance(e,(ValueError,RemoteError)) and str(e) else 'Переводчик недоступен.'
    result=save_card({'term':term,'translation':translation,'context':body.get('context',''),'book_id':body['book_id'],'position':body.get('position')},now)
    return {**result,'translated':bool(result['card']['translation']),'error':'' if result['card']['translation'] else error or 'Перевод не получен.'}


def add_many(body,now=None):
    if type(body) is not dict or set(body)!={'book_id','items'} or not isinstance(body['items'],list) or not 1<=len(body['items'])<=opts()['suggest']['max_limit'] or any(type(i) is not dict or set(i)-{'term','context'} for i in body['items']):raise ValueError('Выберите слова для добавления.')
    made=[save_card({**item,'book_id':body['book_id']},now)['created'] for item in body['items']]
    with _open() as db:return {'created':sum(made),'updated':len(made)-sum(made),'counts':counts(db,opts(),time.time() if now is None else now)}


def _window(sentence,term,limit):
    if len(sentence)<=limit:return sentence
    at=max(0,sentence.casefold().find(term)-(limit-len(term))//2);end=at+limit-2
    return ('…' if at else '')+sentence[at:end].strip()+('…' if end<len(sentence) else '')


def _known(word,common):
    """A word is everyday vocabulary when it, or its stem without a common ending, is in the list."""
    for suffix in ('','ing','ed','es','s','ly','d'):
        if word.endswith(suffix):
            stem=word[:len(word)-len(suffix)]
            if stem in common or stem+'e' in common or stem[-1:]==stem[-2:-1] and stem[:-1] in common:return True
    return False


def suggest_terms(texts,s,lang,context_chars=400):
    """Frequent less common words and frequent 2-4 word expressions: no function words at their edges, no names."""
    stop=set(s['stopwords'][lang].split());common=stop|set(s['common_words'].get(lang,'').split());sentences=[];tokens=[];words=Counter();capital=Counter();small=Counter();first={}
    for text in texts:
        for sentence in SENTENCE.split(text):
            raw=WORD.findall(sentence)
            if not raw:continue
            norm=[w.casefold().replace('’',"'").removesuffix("'s") for w in raw];sentences.append(' '.join(sentence.split()));tokens.append(norm)
            for i,(w,n) in enumerate(zip(raw,norm)):
                words[n]+=1;first.setdefault(n,len(sentences)-1)
                if w[0].isupper():capital[n]+=i>0
                else:small[n]+=1
    total=Counter(words)
    for w in list(words):
        if len(w)>3 and w.endswith('s') and w[:-1] in words:words[w[:-1]]+=words.pop(w);capital[w[:-1]]+=capital[w];small[w[:-1]]+=small[w]
    name=lambda w:capital[w]>small[w]
    rows=[(w,'word',n,first[w]) for w,n in words.items() if n>=s['min_word_count'] and len(w)>=s['min_word_chars'] and not _known(w,common) and not name(w) and "'" not in w]
    lo,hi=s['phrase_min_words'],s['phrase_max_words'];needed=s['min_phrase_count'];frequent=lambda w:total[w]>=needed;grams=Counter();where={}
    for index,norm in enumerate(tokens):
        for n in range(lo,hi+1):
            for i in range(len(norm)-n+1):
                g=norm[i:i+n]
                if g[0] not in stop and g[-1] not in stop and all(map(frequent,g)):key=' '.join(g);grams[key]+=1;where.setdefault(key,index)
    phrases={g:n for g,n in grams.items() if n>=needed and not any(map(name,g.split()))}
    for g in sorted(phrases,key=lambda g:-len(g.split())):
        parts=g.split()
        for size in range(lo,len(parts)):
            for i in range(len(parts)-size+1):
                if g in phrases and phrases.get(' '.join(parts[i:i+size]))==phrases[g]:del phrases[' '.join(parts[i:i+size])]
    rows+=[(g,'phrase',n,where[g]) for g,n in phrases.items()]
    return [{'term':w,'kind':k,'count':n,'context':_window(sentences[at],w,context_chars)} for w,k,n,at in sorted(rows,key=lambda r:(-r[2],r[0]))]


def suggest(body):
    t=opts();s=t['suggest']
    if type(body) is not dict or 'book_id' not in body or not set(body)<={'book_id','limit','lang'}:raise ValueError('Укажите книгу и сколько слов подобрать.')
    limit=body.get('limit',s['default_limit']);tr=config()['translation'];lang=_lang(body.get('lang',tr['source']))
    if type(limit) is not int or not 1<=limit<=s['max_limit']:raise ValueError(f'Сколько слов подобрать: от 1 до {s["max_limit"]}.')
    if lang not in s['stopwords']:raise ValueError(f'Для языка «{lang}» нет списка служебных слов (trainer.suggest.stopwords).')
    library.get_book(body['book_id']);texts=[b['text'] for b in jobs.document(body['book_id'])['blocks'] if isinstance(b.get('text'),str)]
    first=next((n+1 for n,x in enumerate(texts) if s['body_start'] and x.lstrip().startswith(s['body_start'])),0)
    texts=texts[first:next((n for n,x in enumerate(texts) if n>=first and s['body_end'] and x.lstrip().startswith(s['body_end'])),len(texts))]
    with _open() as db:known={r['key'] for r in db.execute('SELECT key FROM trainer_cards WHERE lang=? AND target=?',(lang,tr['target']))}
    rows=[r for r in suggest_terms(texts,s,lang,capture_options()['context_max_chars']) if _key(r['term']) not in known]
    words=[r for r in rows if r['kind']=='word'];phrases=[r for r in rows if r['kind']=='phrase']
    take=min(len(phrases),max(round(limit*s['phrase_share']),limit-len(words)));chosen=words[:limit-take]+phrases[:take]
    return {'book_id':body['book_id'],'lang':lang,'suggestions':sorted(chosen,key=lambda r:(-r['count'],r['term']))}


def export(fmt):
    e=opts()['export'];t=opts()
    with _open() as db:cards=[_public(r,t) for r in db.execute(SELECT+' ORDER BY c.created,c.id')]
    value=lambda c,f:(c['book_title'] or '') if f=='book' else c[f]
    clean=lambda v:re.sub(r'[\t\r\n]+',' ',str(v))
    if fmt=='csv':
        out=io.StringIO();writer=csv.writer(out,lineterminator='\r\n');writer.writerow([x['label'] for x in e['columns']])
        for c in cards:writer.writerow([("'"+v if v[:1] in ('=','+','-','@') else v) for v in (clean(value(c,x['id'])) for x in e['columns'])])
        return {'filename':e['csv_filename'],'content_type':'text/csv; charset=utf-8','data':('﻿' if e['csv_bom'] else '')+out.getvalue()}
    if fmt=='anki':
        lines=['#separator:tab','#html:false','#tags column:'+str(len(e['anki_fields'])+1)]
        lines+=['\t'.join([clean(value(c,f)) for f in e['anki_fields']]+[e['anki_tag']]) for c in cards]
        return {'filename':e['anki_filename'],'content_type':'text/plain; charset=utf-8','data':'\n'.join(lines)+'\n'}
    raise ValueError('Формат экспорта: csv или anki.')


def _int(q,key,default):
    value=q.get(key,str(default))
    if not value.isdigit():raise ValueError('Некорректный диапазон списка.')
    return int(value)


def get(self,path,q,services):
    if path=='/api/trainer/overview':return self.result(overview())
    if path=='/api/trainer/session':return self.result(session(q.get('mode')))
    if path=='/api/trainer/cards':return self.result(list_cards(q.get('q',''),_int(q,'offset',0),_int(q,'limit',opts()['list_page_size'])))
    if path=='/api/trainer/export':
        out=export(q.get('format',''));return self.result(out['data'],content_type=out['content_type'],download=out['filename'])
    self.result({'error':'Не найдено.'},404)


def post(self,path,q,services):
    body=self.body()
    for name,action in {'cards':save_card,'cards/update':update_card,'cards/delete':delete_card,'review':review,'check':check,'capture':capture,'add':add_many,'suggest':suggest}.items():
        if path=='/api/trainer/'+name:return self.result(action(body))
    if path=='/api/trainer/translate':
        if type(body) is not dict or not {'text'}<=set(body)<={'text','lang','target'}:raise ValueError('Укажите текст для перевода.')
        return self.result({'translation':translate(body['text'],body.get('lang'),body.get('target'))})
    self.result({'error':'Не найдено.'},404)
