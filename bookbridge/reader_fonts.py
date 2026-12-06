"""Uploaded reading fonts: parsed by fontTools, stored by content hash, served for book text only."""
import hashlib,io,json,logging,os,re,threading,time
from . import jobs
from .settings import DATA,atomic_json,config,replace_file

ADDON='fonts'
IDENTITY=re.compile('[a-f0-9]{64}')
LABELS={'upload','uploading','uploaded','duplicate','remove','hint','error','bad_format','too_large','too_many','broken','restricted','no_license','interrupted','not_found','unnamed'}
LIMITS=[('max_bytes',65536,67108864),('max_decoded_bytes',65536,268435456),('max_fonts',1,200),('name_max_chars',8,200)]
REQUIRED_TABLES={'head','hhea','hmtx','maxp','cmap','name'}
OUTLINE_TABLES={'glyf','CFF ','CFF2'}
LOCK=threading.Lock()


def _row(c):
    return next((a for a in c['ui']['reader']['addons'] if isinstance(a,dict) and a.get('id')==ADDON),None)


def addon():
    row=_row(config())
    if row is None:raise ValueError('Дополнение своих шрифтов не настроено.')
    return row


def validate(c):
    row=_row(c);text=lambda v:isinstance(v,str) and v.strip()
    if row is None:raise ValueError('Проверьте дополнение своих шрифтов.')
    # The appearance panel asks this addon for its rows while it installs, so this one has to load first.
    ids=[a.get('id') for a in c['ui']['reader']['addons'] if isinstance(a,dict)]
    if 'appearance' in ids and ids.index(ADDON)>ids.index('appearance'):raise ValueError('Дополнение шрифтов должно идти раньше оформления.')
    if any(type(row.get(k)) is not int or not low<=row[k]<=high for k,low,high in LIMITS) or row['max_decoded_bytes']<row['max_bytes']:raise ValueError('Проверьте пределы своих шрифтов.')
    bits=row.get('forbidden_embedding_bits')
    if not isinstance(bits,list) or not bits or any(type(b) is not int or not 0<=b<=15 for b in bits) or len(set(bits))!=len(bits):raise ValueError('Проверьте биты лицензии шрифтов.')
    if not isinstance(row.get('id_prefix'),str) or not re.fullmatch('[a-z]{1,16}:',row['id_prefix']):raise ValueError('Проверьте префикс идентификатора шрифта.')
    if not isinstance(row.get('family_prefix'),str) or not re.fullmatch('[a-z][a-z0-9-]{0,31}',row['family_prefix']):raise ValueError('Проверьте префикс семейства шрифта.')
    if not isinstance(row.get('fallback_stack'),str) or not re.fullmatch(r'[A-Za-z0-9 ,"-]+',row['fallback_stack']):raise ValueError('Проверьте запасной шрифт.')
    formats=row.get('formats')
    if not isinstance(formats,list) or not formats or len(formats)>8:raise ValueError('Проверьте форматы шрифтов.')
    for f in formats:
        if not isinstance(f,dict) or set(f)!={'id','ext','mime','css','signatures'} or not all(isinstance(f[k],str) for k in ('id','ext','mime','css')):raise ValueError('Проверьте форматы шрифтов.')
        if not re.fullmatch('[a-z0-9]{2,8}',f['id']) or not re.fullmatch(r'\.[a-z0-9]{2,8}',f['ext']) or not re.fullmatch(r'font/[a-z0-9.+-]{2,32}',f['mime']) or not re.fullmatch('[a-z0-9-]{2,32}',f['css']):raise ValueError('Проверьте форматы шрифтов.')
        if not isinstance(f['signatures'],list) or not f['signatures'] or any(not isinstance(s,str) or not re.fullmatch('[0-9a-f]{8}',s) for s in f['signatures']):raise ValueError('Проверьте сигнатуры шрифтов.')
    if any(len({value for f in formats for value in ([f[key]] if key!='signatures' else f[key])})!=sum(1 if key!='signatures' else len(f[key]) for f in formats) for key in ('id','ext','signatures')):raise ValueError('Форматы шрифтов не должны повторяться.')
    labels=row.get('labels')
    if not isinstance(labels,dict) or not LABELS<=set(labels) or not all(text(labels[k]) for k in LABELS):raise ValueError('Проверьте подписи своих шрифтов.')


def _inflate(data):
    # fontTools inflates WOFF2 in one call, and a few kilobytes of Brotli can expand without bound.
    import brotli
    limit=addon()['max_decoded_bytes'];engine=brotli.Decompressor();out=engine.process(data,output_buffer_limit=limit+1)
    if len(out)>limit or not engine.is_finished():raise ValueError('WOFF2 expands past the configured limit')
    return out


class _Bounded:
    decompress=staticmethod(_inflate)
    def __getattr__(self,name):return getattr(__import__('brotli'),name)


def _parser():
    from fontTools.ttLib import TTFont,woff2
    woff2.brotli=_Bounded()
    return TTFont


def _clean(value,limit):
    return re.sub(r'[\x00-\x1f\x7f-\x9f]','',str(value or '')).strip()[:limit]


def inspect(data,row):
    """Signature, a full parse of every table's bytes and the embedding licence; the request's file name plays no part."""
    L=row['labels'];head=data[:4].hex();fmt=next((f for f in row['formats'] if head in f['signatures']),None)
    if fmt is None:raise ValueError(L['bad_format'])
    try:
        with _parser()(io.BytesIO(data),lazy=True,recalcBBoxes=False,recalcTimestamp=False) as font:
            tags=set(font.keys())-{'GlyphOrder'}
            if not REQUIRED_TABLES<=tags or not tags&OUTLINE_TABLES:raise ValueError('Required tables are missing')
            for tag in tags:font.getTableData(tag)
            if font['maxp'].numGlyphs<1 or not font['head'].unitsPerEm or not font.getBestCmap():raise ValueError('The font has no usable glyphs')
            names=font['name'];family=names.getBestFamilyName();style=names.getBestSubFamilyName();licence=font['OS/2'].fsType if 'OS/2' in tags else None
    except Exception as error:
        logging.warning('Font rejected (%s)',type(error).__name__);raise ValueError(L['broken']) from None
    if licence is None:raise ValueError(L['no_license'])
    if any(licence>>bit&1 for bit in row['forbidden_embedding_bits']):raise ValueError(L['restricted'])
    limit=row['name_max_chars']
    return {'format':fmt['id'],'name':_clean(family,limit) or L['unnamed'],'style':_clean(style,limit)}


def _folder():
    folder=DATA/'fonts'
    if folder.is_symlink() or folder.exists() and not folder.is_dir():raise ValueError(addon()['labels']['error'])
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    return folder


def _meta(identity,row):
    """The sidecar is written last, so a font without it was never stored."""
    if not isinstance(identity,str) or not IDENTITY.fullmatch(identity):return None
    try:
        meta=json.loads((_folder()/(identity+'.json')).read_text(encoding='utf-8'));fmt=next(f for f in row['formats'] if f['id']==meta['format'])
        if not (_folder()/(identity+fmt['ext'])).is_file():return None
    except FileNotFoundError:return None
    except (ValueError,KeyError,TypeError,StopIteration,OSError):
        logging.warning('Invalid font record');return None
    return {k:meta[k] for k in ('id','name','style','format','bytes')}|{'css':fmt['css'],'mime':fmt['mime'],'ext':fmt['ext']}


def known(value):
    """True for an appearance choice naming a stored font; the store stays the only authority."""
    row=addon();prefix=row['id_prefix']
    return isinstance(value,str) and value.startswith(prefix) and _meta(value[len(prefix):],row) is not None


def listing():
    row=addon()
    return [m for m in (_meta(file.stem,row) for file in sorted(_folder().glob('*.json'))) if m]


def store(data):
    row=addon();identity=hashlib.sha256(data).hexdigest()
    with LOCK:
        found=_meta(identity,row)
        if found:return {'font':found,'duplicate':True,'fonts':listing()}
        meta=inspect(data,row)
        if len(listing())>=row['max_fonts']:raise ValueError(row['labels']['too_many'])
        fmt=next(f for f in row['formats'] if f['id']==meta['format']);target=_folder()/(identity+fmt['ext']);tmp=target.with_suffix(target.suffix+'.tmp')
        tmp.write_bytes(data);replace_file(tmp,target)
        atomic_json(target.with_suffix('.json'),{**meta,'id':identity,'bytes':len(data),'created':time.time()})
        return {'font':_meta(identity,row),'duplicate':False,'fonts':listing()}


def remove(identity):
    row=addon()
    with LOCK:
        meta=_meta(identity,row)
        if meta is None:raise ValueError(row['labels']['not_found'])
        (_folder()/(identity+'.json')).unlink();(_folder()/(identity+meta['ext'])).unlink(missing_ok=True)
    return {'fonts':listing()}


def content(identity):
    row=addon();meta=_meta(identity,row)
    if meta is None:raise ValueError(row['labels']['not_found'])
    return (_folder()/(identity+meta['ext'])).read_bytes(),meta['mime']


def _upload(self):
    row=addon();L=row['labels']
    try:length=int(self.headers.get('Content-Length','0'))
    except ValueError:length=0
    if not 0<length<=row['max_bytes']:
        self.drain();raise ValueError(L['too_large'].replace('{limit}',str(row['max_bytes']//1048576)))
    jobs.ensure_space(length)
    data=self.rfile.read(length)
    if len(data)!=length:raise ValueError(L['interrupted'])
    return self.result(store(data))


def get(self,path,q,services):
    if path=='/api/reader_fonts/list':return self.result({'fonts':listing()})
    if path=='/api/reader_fonts/file':
        data,mime=content(q.get('id'));return self.result(data,content_type=mime,cache=True)
    self.result({'error':addon()['labels']['not_found']},404)


def post(self,path,q,services):
    if path=='/api/reader_fonts/upload':return _upload(self)
    if path=='/api/reader_fonts/remove':return self.result(remove(self.body().get('id')))
    self.result({'error':addon()['labels']['not_found']},404)
