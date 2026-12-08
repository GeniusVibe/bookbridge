from pathlib import Path
from functools import lru_cache
import json,re,zipfile,base64,hashlib,subprocess,shutil,copy,io,os,logging
from lxml import etree as E
import pymupdf as f
from .settings import ROOT,atomic_json,ensure_space,library_metadata_limit
from .archives import read_member,scan
XML=E.XMLParser(resolve_entities=False,no_network=True,recover=False,huge_tree=False)
DOCUMENT_SCHEMA=2  # bump when the document.json block shape changes (jobs.document regenerates stale caches)
W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
FB='http://www.gribuser.ru/xml/fictionbook/2.0'

def config():
    from . import settings
    return settings.config()

@lru_cache(maxsize=None)  # a PATH walk per request is costly, and a new PATH needs a restart anyway
def system_tool(name):return shutil.which(name)

def tool(name):
    p=ROOT/'vendor'/'bin'/name
    return str(p) if p.exists() else system_tool(name)

def parse(data):return E.fromstring(data,parser=XML)
def local(node):return E.QName(node).localname if isinstance(node.tag,str) else ''
def text_nodes(node,docx=False):
    if docx:return [(n,'text') for n in node.iter('{'+W+'}t')]
    out=[]
    def walk(n):
        if not isinstance(n.tag,str) or local(n) in ('script','style','binary'):return
        if n.text:out.append((n,'text'))
        for child in n:
            walk(child)
            if child.tail:out.append((child,'tail'))
    walk(node)
    return out

def node_text(node,docx=False):return ''.join(getattr(n,a) or '' for n,a in text_nodes(node,docx)).strip()

def _fn_id(value):
    cleaned=re.sub(r'[^A-Za-z0-9_-]','-',str(value or ''))
    return cleaned or 'fn'

def _inline_html(node,kind,state=None):
    """Serialize a block's inline markup (allowlist) so cross-format exports
    keep strong/em/code/links instead of flattening to plain text."""
    from html import escape
    parts=[]
    def inner(n):
        if n.text:parts.append(escape(n.text))
        for child in n:
            element(child)
            if child.tail:parts.append(escape(child.tail))
    def wrapped(tag,n):
        parts.append(f'<{tag}>');inner(n);parts.append(f'</{tag}>')
    def link(n,href):
        if href and href.startswith(('#','http://','https://')):
            frag=f'#{_fn_id(href[1:])}' if href.startswith('#') else href
            parts.append(f'<a href="{escape(frag,quote=True)}">');inner(n);parts.append('</a>')
        else:inner(n)
    def element(n):
        if not isinstance(n.tag,str):return
        tag=local(n)
        if kind=='docx':
            if tag=='footnoteReference':
                if state is not None:state['n']=state.get('n',0)+1;num=state['n']
                else:num=1
                fid=n.get('{'+W+'}id') or str(num)
                parts.append(f'<sup><a href="#fn{_fn_id(fid)}">{num}</a></sup>');return
            if tag=='tab':parts.append(' ');return
            if tag=='br':parts.append('<br/>');return
            if tag=='t':parts.append(escape(n.text or ''));return
            if tag=='r':
                marks=''
                rpr=n.find('{'+W+'}rPr')
                if rpr is not None:
                    if rpr.find('{'+W+'}b') is not None and rpr.find('{'+W+'}b').get('{'+W+'}val') not in ('0','false','off'):marks+='strong'
                    if rpr.find('{'+W+'}i') is not None and rpr.find('{'+W+'}i').get('{'+W+'}val') not in ('0','false','off'):marks=marks.replace('strong','em') if 'strong' in marks else 'em'
                inner(n)
                if marks=='strong':parts[-1:]=['<strong>'+parts[-1]+'</strong>'] if parts else parts
                elif marks=='em':parts[-1:]=['<em>'+parts[-1]+'</em>'] if parts else parts
                return
            inner(n);return
        if tag in ('script','style','binary','image','img'):return
        if kind=='fb2':
            mapped={'emphasis':'em','strong':'strong','strikethrough':'s','code':'code','sup':'sup','sub':'sub'}.get(tag)
            if tag=='a':link(n,n.get('{http://www.w3.org/1999/xlink}href') or n.get('href') or '');return
            if mapped:wrapped(mapped,n)
            else:inner(n)
            return
        mapped={'strong':'strong','b':'strong','em':'em','i':'em','code':'code','sup':'sup','sub':'sub','s':'s','strike':'s'}.get(tag)
        if tag=='br':parts.append('<br/>');return
        if tag=='a':link(n,n.get('href') or '');return
        if mapped:wrapped(mapped,n)
        else:inner(n)
    inner(node)
    return ''.join(parts).strip()

def distribute(nodes,text):
    """Keep each original XML run/style and allocate complete words proportionally."""
    if not nodes:return
    lengths=[len(getattr(n,a) or '') for n,a in nodes];total=sum(lengths) or 1
    boundaries=[m.end() for m in re.finditer(r'\S+\s*',text)]+[len(text)]
    start=0;weight=0
    for i,(node,attr) in enumerate(nodes):
        weight+=lengths[i]
        if i==len(nodes)-1:end=len(text)
        else:
            ideal=len(text)*weight/total
            end=min((b for b in boundaries if b>=start),key=lambda b:abs(b-ideal),default=start)
        setattr(node,attr,text[start:end]);start=end
        if attr=='text' and node.tag=='{'+W+'}t':node.set('{http://www.w3.org/XML/1998/namespace}space','preserve')

PROBES=('Война и мир','War and Peace')

def _patterns(value,error,wrap):
    if not isinstance(value,list) or not 1<=len(value)<=200 or any(not isinstance(p,str) or len(p)>1000 for p in value):raise ValueError(error)
    try:return [re.compile(wrap.format(p),re.I) for p in value]
    except re.error:raise ValueError(error) from None

def metadata_rules(c=None):
    """ui.library: проверенные правила отсева названий и авторов и очистки имён файлов."""
    c=c or config();lib=c['ui']['library'];error='Проверьте списки отсева названий и авторов в настройках библиотеки: нужны корректные регулярные выражения.'
    langs='|'.join(re.escape(k) for k in sorted(c.get('languages',{}),key=len,reverse=True)) or '(?!)'
    tails=lib.get('metadata_strip_suffixes')
    if not isinstance(tails,list):raise ValueError(error)
    rules={'titles':_patterns(lib.get('metadata_ignore_titles'),error,'(?:{})'),'authors':_patterns(lib.get('metadata_ignore_authors'),error,'(?:{})'),'tails':_patterns([p.replace('{languages}',langs) if isinstance(p,str) else p for p in tails],error,'(?:{})$')}
    # A pattern that swallows ordinary titles would blank every book.
    if any(rx.fullmatch(s) for s in PROBES for rx in rules['titles']+rules['authors']) or any(rx.search(s) for s in PROBES for rx in rules['tails']):raise ValueError(error)
    return rules

def chapter_rules(c=None):
    """formats.chapters: проверенные правила разбиения на главы."""
    r=(c or config()).get('formats',{}).get('chapters');error='Проверьте правила разбиения книг на главы в настройках форматов.'
    if not isinstance(r,dict) or set(r)!={'enabled','split_level','docx_heading_styles','txt_headings','txt_max_heading_chars','txt_max_heading_lines','txt_min_headings','txt_wrap_min_width','txt_wrap_min_ratio'} or type(r['enabled']) is not bool:raise ValueError(error)
    if type(r['txt_wrap_min_ratio']) not in (int,float) or not 0<r['txt_wrap_min_ratio']<=1:raise ValueError(error)
    for key,high in [('split_level',6),('txt_max_heading_chars',500),('txt_max_heading_lines',10),('txt_min_headings',100),('txt_wrap_min_width',500)]:
        if type(r[key]) is not int or not 1<=r[key]<=high:raise ValueError(error)
    rows=r['txt_headings'];styles=_patterns(r['docx_heading_styles'],error,'(?:{})')
    if not isinstance(rows,list) or not 1<=len(rows)<=50 or any(not isinstance(x,dict) or set(x)!={'pattern','rank'} or type(x['rank']) is not int or not 1<=x['rank']<=9 for x in rows):raise ValueError(error)
    txt=[(rx,x['rank']) for rx,x in zip(_patterns([x['pattern'] for x in rows],error,'(?:{})'),rows)]
    if any(rx.groups!=1 for rx in styles) or any(rx.fullmatch(s) for s in PROBES for rx,_ in txt):raise ValueError(error)
    return {**r,'docx_styles':styles,'txt':txt}

def validate(c):chapter_rules(c)

def trail(stem,rules):
    """Имя файла без расширения, затем по шагу снимаем хвосты языка и converted."""
    steps=[stem]
    while True:
        new=next((n for rx in rules['tails'] if (n:=rx.sub('',steps[-1]))!=steps[-1]),steps[-1])
        if new==steps[-1] or not new.strip():return steps
        steps.append(new)

def spaced(text):return ' '.join(re.sub(r'[_-]+',' ',text).split()).strip(' .') or text

def clean_name(name,c=None):
    """Читаемое название из имени файла: без расширения, хвостов языка и converted, дефисы и подчёркивания в пробелы."""
    return spaced(trail(Path(name).stem,metadata_rules(c))[-1])

def tidy(value,limit):
    s=' '.join(re.sub(r'[\x00-\x1f\x7f]+',' ',value or '').split())[:limit]
    while len(s.encode('utf-16-le','surrogatepass'))//2>limit:s=s[:-1]
    return s.strip()

def clean_title(value,stems=(),c=None):
    """Название, если это не мусор и не имя файла; иначе пустая строка."""
    c=c or config();rules=metadata_rules(c);value=tidy(value,library_metadata_limit(c))
    if not value or any(rx.fullmatch(value) for rx in rules['titles']):return ''
    for stem in filter(None,stems):
        steps=trail(stem,rules)
        if value in steps or value in map(spaced,steps) or value.casefold()==stem.casefold():return ''
    return value

def clean_author(value,c=None):
    c=c or config();value=tidy(value,library_metadata_limit(c))
    return '' if any(rx.fullmatch(value) for rx in metadata_rules(c)['authors']) else value

def _texts(tree,name,parent):return [t for n in tree.xpath(f'//*[local-name()="{parent}"]/*[local-name()="{name}"]') if (t:=' '.join(''.join(n.itertext()).split()))]

def _epub_meta(path,limit):
    with zipfile.ZipFile(path) as z:
        opf=parse(read_member(z,'META-INF/container.xml',limit)).xpath('//*[local-name()="rootfile"]/@full-path')[0]
        tree=parse(read_member(z,opf,limit))
    return (_texts(tree,'title','metadata') or [''])[0],', '.join(_texts(tree,'creator','metadata'))

def _fb2_meta(path,limit):
    def child(node,name):return next((' '.join(''.join(n.itertext()).split()) for n in node if local(n)==name),'')
    with open(path,'rb') as stream:
        for _,info in E.iterparse(stream,events=('end',),tag='{*}title-info',resolve_entities=False,no_network=True):
            names=[' '.join(filter(None,[child(a,'first-name'),child(a,'middle-name'),child(a,'last-name')])) or child(a,'nickname') for a in info if local(a)=='author']
            return child(info,'book-title'),', '.join(n for n in names if n)
    return '',''

def _docx_meta(path,limit):
    with zipfile.ZipFile(path) as z:tree=parse(read_member(z,'docProps/core.xml',limit))
    text=lambda name:' '.join(w for n in tree.xpath(f'//*[local-name()="{name}"]') for w in ''.join(n.itertext()).split())
    return text('title'),text('creator')

def _pdf_meta(path,limit):
    with f.open(path) as pdf:
        info={} if pdf.needs_pass else pdf.metadata or {}
    return info.get('title') or '',info.get('author') or ''

def _djvu_text(raw):
    """Строка из вывода djvused: кавычки, обратная косая черта и восьмеричные байты UTF-8."""
    table={b'n':b'\n',b't':b'\t'}
    return re.sub(rb'\\([0-7]{3}|.)',lambda m:bytes([int(m[1],8)]) if len(m[1])==3 else table.get(m[1],m[1]),raw).decode('utf-8','replace')

def _djvu_meta(path,limit):
    djvused=tool('djvused')
    if not djvused:return '',''
    found={}
    for line in subprocess.run([djvused,'-e','print-meta',str(path)],capture_output=True,timeout=15,check=True).stdout.splitlines():
        key,_,value=line.partition(b'\t')
        if len(value)>=2 and value[:1]==value[-1:]==b'"':found[key.strip().decode('ascii','ignore').lower()]=_djvu_text(value[1:-1])
    return found.get('title',''),found.get('author','')

def _txt_meta(path,limit):
    """Шапка Project Gutenberg: строки Title: и Author: в начале файла."""
    with open(path,'rb') as stream:head=stream.read(8192).decode('utf-8-sig','ignore')
    grab=lambda key:(re.search(r'(?mi)^'+key+r':[ \t]*(\S.*?)[ \t]*$',head) or [0,''])[1]
    return grab('Title'),grab('Author')

READERS={'epub':_epub_meta,'fb2':_fb2_meta,'docx':_docx_meta,'pdf':_pdf_meta,'djvu':_djvu_meta,'djv':_djvu_meta,'txt':_txt_meta}

def book_metadata(path,stems=(),c=None):
    """Название и автор из самого файла; мусор отброшен, нет данных — пустые строки. Не бросает исключений."""
    path=Path(path);c=c or config()
    try:
        reader=READERS.get(path.suffix.lower().lstrip('.'))
        title,author=reader(path,c['ui']['reader']['archive']['max_member_bytes']) if reader else ('','')
        return {'title':clean_title(title,stems,c),'author':clean_author(author,c)}
    except Exception as error:
        logging.warning('Book metadata unreadable (%s)',type(error).__name__);return {'title':'','author':''}

def card(path,name,saved='',saved_path='',c=None):
    """(название, автор) для библиотеки: из файла, затем ранее сохранённое название, затем очищенное имя файла."""
    c=c or config();stems=(Path(name).stem,Path(saved_path).stem if saved_path else '');found=book_metadata(path,stems,c)
    return found['title'] or clean_title(saved,stems,c) or clean_name(name,c),found['author']

def docx_levels(styles_xml,rules):
    """styleId → уровень заголовка: по имени стиля, затем по уровню структуры, затем по стилю-основе."""
    rows={}
    for s in (parse(styles_xml).findall('{'+W+'}style') if styles_xml else []):
        val=lambda path:(lambda n:n.get('{'+W+'}val') if n is not None else None)(s.find(path))
        rows[s.get('{'+W+'}styleId')]=(val('{'+W+'}name') or '',val('{'+W+'}basedOn'),val('{'+W+'}pPr/{'+W+'}outlineLvl'))
    def level(sid,seen=()):
        if sid not in rows or sid in seen:return None
        name,base,outline=rows[sid]
        for rx in rules['docx_styles']:
            m=rx.fullmatch(name) or rx.fullmatch(sid)
            if m:return int(m[1])
        if outline and outline.isdigit() and int(outline)<9:return int(outline)+1
        return level(base,seen+(sid,)) if base else None
    return {sid:level(sid) for sid in rows}

def docx_level(paragraph,levels):
    ppr=paragraph.find('{'+W+'}pPr')
    if ppr is None:return None
    outline=ppr.find('{'+W+'}outlineLvl');style=ppr.find('{'+W+'}pStyle')
    if outline is not None:
        value=outline.get('{'+W+'}val','')
        return int(value)+1 if value.isdigit() and int(value)<9 else None
    return levels.get(style.get('{'+W+'}val')) if style is not None else None

def fb2_level(node):
    """(глубина, элемент title) для абзаца в заголовке раздела FB2; сноски в именованных body в оглавление не идут."""
    title=next((a for a in node.iterancestors() if local(a)=='title'),None);parent=title.getparent() if title is not None else None
    if parent is None or local(parent) not in ('section','body') or local(parent)=='section' and any(local(a)=='body' and a.get('name') for a in parent.iterancestors()):return None,None
    return max(1,sum(local(a)=='section' for a in title.iterancestors())),title

def mark_txt_headings(blocks,rules):
    """Строки вида «Глава N», «Chapter N», римские цифры, «Часть»: заголовки по правилам из настроек."""
    found=[]
    for i,b in enumerate(blocks):
        lines=b['text'].split('\n')
        if len(b['text'])>rules['txt_max_heading_chars'] or len(lines)>rules['txt_max_heading_lines']:continue
        rank=next((r for rx,r in rules['txt'] if rx.fullmatch(lines[0].strip())),0)
        if rank:found.append((i,rank))
    # A heading directly followed by an equal or higher one is a table-of-contents line, not a chapter.
    kept=[(i,r) for n,(i,r) in enumerate(found) if not (n+1<len(found) and found[n+1][0]==i+1 and found[n+1][1]<=r)]
    if len(kept)<rules['txt_min_headings']:return
    depth={r:d for d,r in enumerate(sorted({r for _,r in kept}),1)}
    for cid,(i,r) in enumerate(kept):blocks[i].update(heading=depth[r],chapter=cid)


def unwrap(paragraph,rules):
    # Hard-wrapped prose becomes one line, so a translator never cuts a sentence at a line end; verse keeps its lines.
    lines=[line.strip() for line in paragraph.splitlines() if line.strip()];width=max(map(len,lines),default=0)
    return ' '.join(lines) if len(lines)>1 and width>=rules['txt_wrap_min_width'] and all(len(line)>=width*rules['txt_wrap_min_ratio'] for line in lines[:-1]) else paragraph

def docx_toggle(node,tag):
    # <w:b w:val="0"/> switches a toggle off, and one bold word does not make a whole paragraph bold.
    runs=[r for r in node.iter('{'+W+'}r') if ''.join(r.itertext()).strip()]
    return bool(runs) and all(any(v.get('{'+W+'}val','1').lower() not in ('0','false','off') for v in r.findall('{'+W+'}rPr/{'+W+'}'+tag)) for r in runs)

def extract(path,work,name=None):
    path=Path(path);work=Path(work);work.mkdir(exist_ok=True,parents=True);assets=work/'assets';assets.mkdir(exist_ok=True)
    kind=path.suffix.lower().lstrip('.');display=name;stems=(Path(display).stem,) if display else ()
    if kind in ('epub','docx'):
        limits=config()['ui']['reader']['archive']
        if path.stat().st_size>limits['max_total_bytes']:raise ValueError('Архив слишком велик для выбранных настроек.')
        with zipfile.ZipFile(path) as archive:scan(archive,limits)
    def read_zip(archive,name):return read_member(archive,name,limits['max_member_bytes'])
    doc={'schema':DOCUMENT_SCHEMA,'format':kind,'path':str(path),'title':path.stem,'blocks':[],'warnings':[],'pages':0}
    def add(text='',**kw):
        if not text.strip() and kw.get('kind')!='image':return
        row={'id':len(doc['blocks']),'text':text,**kw};doc['blocks'].append(row);return row
    if kind in ('djvu','djv'):
        ddjvu=tool('ddjvu');djvutxt=tool('djvutxt');djvused=tool('djvused')
        if not ddjvu or not djvutxt or not djvused:raise ValueError('Для DjVu нужен DjVuLibre. Откройте раздел «Подключения и модели» → «Проверка установки».')
        converted=work/'djvu-original.pdf'
        # Decode one page at a time: this also works with lightweight DjVuLibre builds
        # without libtiff/PDF output support and avoids loading a whole book as bitmaps.
        try:count=int(subprocess.check_output([djvused,'-e','n',str(path)],stderr=subprocess.DEVNULL))
        except (subprocess.CalledProcessError,ValueError) as error:raise ValueError('Не удалось определить число страниц DjVu.') from error
        if count<1:raise ValueError('В DjVu нет страниц.')
        def page_dpi(page_number):
            """Native raster resolution declared by the page INFO chunk."""
            dump=subprocess.check_output([djvused,'-e','select '+str(page_number)+'; dump',str(path)],stderr=subprocess.DEVNULL).decode('utf-8','replace')
            match=re.search(r'INFO\b[^\n]*?(\d+(?:\.\d+)?)\s*dpi',dump)
            dpi=float(match.group(1)) if match else 0
            if not dpi>0:raise ValueError('Страница '+str(page_number)+' DjVu не сообщает разрешение (DPI).')
            return dpi
        converted_doc=f.open()
        from PIL import Image
        try:
            for page_number in range(1,count+1):
                ppm=work/'djvu-page.ppm'
                try:
                    dpi=page_dpi(page_number)
                    subprocess.run([ddjvu,'-format=ppm','-subsample=1','-page='+str(page_number),str(path),str(ppm)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    with Image.open(ppm) as image:
                        stream=io.BytesIO();image.convert('RGB').save(stream,format='PNG')
                        width=image.width*72/dpi;height=image.height*72/dpi
                        converted_doc.new_page(width=width,height=height).insert_image(f.Rect(0,0,width,height),stream=stream.getvalue())
                finally:
                    ppm.unlink(missing_ok=True)
            converted_doc.save(converted,deflate=True)
        finally:
            converted_doc.close()
        text=subprocess.check_output([djvutxt,'--detail=word',str(path)],stderr=subprocess.DEVNULL).decode('utf-8','replace')
        pdf=f.open(converted)
        tokens=re.findall(r'"(?:\\.|[^"\\])*"|[()]|[^\s()]+',text);idx=0
        def expr():
            nonlocal idx
            tok=tokens[idx];idx+=1
            if tok=='(':
                arr=[]
                while idx<len(tokens) and tokens[idx]!=')':arr.append(expr())
                idx+=1;return arr
            if tok.startswith('"'):
                try:return json.loads(tok)
                except ValueError:return tok[1:-1]
            try:return int(tok)
            except ValueError:return tok
        pages=[]
        while idx<len(tokens):pages.append(expr())
        for pn,tree in enumerate(pages):
            if pn>=len(pdf) or not isinstance(tree,list) or len(tree)<5:continue
            page=pdf[pn];sx=page.rect.width/max(tree[3]-tree[1],1);sy=page.rect.height/max(tree[4]-tree[2],1)
            def lines(n):
                if not isinstance(n,list):return
                if n and n[0]=='line':
                    words=[]
                    def words_in(v):
                        if isinstance(v,list):
                            if v and v[0]=='word':words.append(str(v[-1]))
                            else:
                                for z in v:words_in(z)
                    words_in(n)
                    if words:
                        x0,y0,x1,y1=n[1:5];box=f.Rect(x0*sx,page.rect.height-y1*sy,x1*sx,page.rect.height-y0*sy)
                        fs=max(6,min(16,box.height*.8));page.insert_text((box.x0,box.y1-1),' '.join(words),fontsize=fs,render_mode=3)
                else:
                    for v in n:lines(v)
            lines(tree)
        enriched=work/'djvu-text.pdf';pdf.save(enriched);pdf.close()
        nested=extract(enriched,work/'parsed-djvu');nested['format']='djvu';nested['original_path']=str(path);nested['scan']=True
        found=book_metadata(path,stems);nested['title']=found['title'] or (clean_name(display) if display else nested['title']);nested['author']=found['author']
        nested['warnings'].append('DjVu содержит изображения страниц. Полный перевод закрывает исходные текстовые области; двуязычный PDF сохраняет исходную страницу и помещает перевод далее.')
        return nested
    if kind=='pdf':
        pdf=f.open(path)
        if pdf.needs_pass:raise ValueError('PDF защищён паролем. Сохраните незашифрованную копию и загрузите её.')
        if len(pdf)==0:raise ValueError('В PDF нет страниц.')
        doc['pages']=len(pdf);doc['page_sizes']=[];doc['fonts']={}
        for pn,p in enumerate(pdf):
            doc['page_sizes'].append([p.rect.width,p.rect.height])
            for xref,ext,typ,base,*_ in p.get_fonts():
                name=base.split('+')[-1]
                if name not in doc['fonts']:
                    try:
                        data=pdf.extract_font(xref)[3]
                        if data:
                            dest=assets/('font-'+str(xref)+'.'+ext);dest.write_bytes(data);doc['fonts'][name]=str(dest)
                    except Exception:continue
            raw=p.get_text('rawdict');allspans=[s for b in p.get_text('dict')['blocks'] if b['type']==0 for l in b['lines'] for s in l['spans']]
            for b in raw['blocks']:
                if b['type']==1:
                    dest=assets/f'image-{hashlib.sha256(b["image"]).hexdigest()[:32]}.{b.get("ext","png")}'  # a header picture repeats on every page
                    if not dest.exists():ensure_space(len(b['image']));dest.write_bytes(b['image'])
                    add(kind='image',page=pn,bbox=list(b['bbox']),image=str(dest));continue
                groups=[]
                for line in b.get('lines',[]):
                    chars=[c for s in line['spans'] for c in s['chars']]
                    while chars and chars[0]['c'].isspace():chars.pop(0)
                    while chars and chars[-1]['c'].isspace():chars.pop()
                    if not chars:continue
                    text=''.join(c['c'] for c in chars);box=[min(c['bbox'][0] for c in chars),min(c['bbox'][1] for c in chars),max(c['bbox'][2] for c in chars),max(c['bbox'][3] for c in chars)]
                    if groups and abs(box[0]-groups[-1]['bbox'][0])<7 and box[1]>groups[-1]['bbox'][1]+3 and box[1]-groups[-1]['bbox'][3]<5:
                        groups[-1]['text']+=' '+text;groups[-1]['bbox'][2]=max(groups[-1]['bbox'][2],box[2]);groups[-1]['bbox'][3]=box[3]
                    else:
                        s=line['spans'][0];groups.append({'text':text,'bbox':box,'style':{'font':s['font'],'size':s['size'],'bold':bool(s['flags']&16),'italic':bool(s['flags']&2),'color':s['color']}})
                for g in groups:
                    box=g['bbox'];spans=[s for s in allspans if s['bbox'][1]>=box[1]-.2 and s['bbox'][3]<=box[3]+.2 and s['bbox'][0]>=min(box[0],122)-.2 and s['bbox'][0]<=box[2]]
                    # Scope spans to the same original text block, avoiding a second column.
                    spans=[s for s in spans if f.Rect(s['bbox']).intersects(f.Rect(box))]
                    add(g['text'],page=pn,bbox=box,style=g['style'],spans=spans)
        doc['translation_available']=bool(any(b['text'].strip() for b in doc['blocks']))
        if not doc['translation_available']:doc['warnings'].append('В книге нет текстового слоя. Чтение доступно; для перевода текста требуется OCR.')
        doc['scan']=sum(1 for b in doc['blocks'] if b.get('kind')=='image' and (b['bbox'][2]-b['bbox'][0])*(b['bbox'][3]-b['bbox'][1])>doc['page_sizes'][b['page']][0]*doc['page_sizes'][b['page']][1]*.8)>len(pdf)*.6
        pdf.close()
    elif kind=='txt':
        raw=path.read_bytes()
        for encoding in ['utf-8-sig','utf-16','cp1251']:
            try:text=raw.decode(encoding);break
            except UnicodeError:continue
        else:raise ValueError('Не удалось определить кодировку TXT. Сохраните файл в UTF-8.')
        rules=chapter_rules()
        for para in re.split(r'\n\s*\n',text):add(unwrap(para.strip(),rules),style={})
        if rules['enabled']:mark_txt_headings(doc['blocks'],rules)
    elif kind in ('docx','epub','fb2'):
        parts={};rules=chapter_rules() if kind!='epub' else {'enabled':False};levels={};titles={}
        if kind=='docx':
            with zipfile.ZipFile(path) as z:
                if rules['enabled'] and 'word/styles.xml' in z.namelist():levels=docx_levels(read_zip(z,'word/styles.xml'),rules)
                for name in z.namelist():
                    if name=='word/document.xml' or re.fullmatch(r'word/(header\d+|footer\d+|footnotes|endnotes)\.xml',name):parts[name]=read_zip(z,name)
                for name in z.namelist():
                    if name.startswith('word/media/'):
                        dest=assets/(hashlib.sha256(name.encode()).hexdigest()[:12]+Path(name).suffix);dest.write_bytes(read_zip(z,name))
                        # Native exports keep exact image placement; conversions append these photographs.
                        doc.setdefault('extra_images',[]).append(str(dest))
        elif kind=='epub':
            with zipfile.ZipFile(path) as z:
                container=parse(read_zip(z,'META-INF/container.xml'));opf=container.xpath('//*[local-name()="rootfile"]')[0].get('full-path');tree=parse(read_zip(z,opf));base=Path(opf).parent
                manifest={n.get('id'):str(base/n.get('href')).replace('\\','/') for n in tree.xpath('//*[local-name()="manifest"]/*')}
                for n in tree.xpath('//*[local-name()="spine"]/*'):
                    name=manifest.get(n.get('idref'))
                    if name:parts[name]=read_zip(z,name)
                for name in z.namelist():
                    if Path(name).suffix.lower() in ('.png','.jpg','.jpeg','.webp'):
                        dest=assets/(hashlib.sha256(name.encode()).hexdigest()[:12]+Path(name).suffix);dest.write_bytes(read_zip(z,name));doc.setdefault('extra_images',[]).append(str(dest))
        else:parts['book.fb2']=path.read_bytes()
        for name,data in parts.items():
            tree=parse(data);root=tree.getroottree()
            if kind=='epub':
                candidates={'p','h1','h2','h3','h4','h5','h6','li','td','th','v','subtitle','text-author'}
                regions={'body','div','section','article','li','td','th','blockquote','pre'}
                slots=[]
                def flush():
                    text=''.join(getattr(n,a) or '' for n,a in slots).strip()
                    if text:
                        add(text,part=name,xpath=root.getpath(slots[0][0]),text_slots=[{'xpath':root.getpath(n),'attribute':a} for n,a in slots],style={'size':12})
                    slots.clear()
                def walk(n):
                    tag=local(n)
                    if not tag or tag in ('script','style','head'):return
                    if tag in candidates and not any(local(child) in candidates for child in n.iterdescendants()):
                        flush();text=node_text(n)
                        if text:
                            markup=_inline_html(n,'epub');extra={'html':markup} if '<' in markup else {}
                            add(text,part=name,xpath=root.getpath(n),style={'bold':tag.startswith('h'),'size':12},**extra)
                        return
                    if tag in regions:flush()
                    if n.text:slots.append((n,'text'))
                    for child in n:
                        walk(child)
                        if child.tail:slots.append((child,'tail'))
                    if tag in regions:flush()
                bodies=tree.xpath('//*[local-name()="body"]')
                walk(bodies[0] if bodies else tree);flush()
                for aside in tree.xpath('//*[local-name()="aside"]'):
                    kinds=(aside.get('{http://www.idpf.org/2007/ops}type') or '').split()
                    if 'footnote' in kinds or 'endnote' in kinds:
                        fid=_fn_id(aside.get('id') or 'fn')
                        apath=root.getpath(aside)
                        for row in doc['blocks']:
                            if row.get('part')==name and row.get('xpath','').startswith(apath):row['footnote']=fid
                continue
            if kind=='docx':nodes=tree.findall('.//{'+W+'}p')
            else:
                candidates={'p','h1','h2','h3','h4','h5','h6','li','td','th','v','subtitle','text-author'}
                nodes=[n for n in tree.iter() if local(n) in candidates and not any(local(c) in candidates for c in n.iterdescendants())]
            docx_state={'n':0}
            for node in nodes:
                text=node_text(node,kind=='docx')
                if text:
                    style={'bold':local(node).startswith('h'),'size':12}
                    if kind=='docx':
                        style['bold'],style['italic']=docx_toggle(node,'b'),docx_toggle(node,'i')
                    row=add(text,part=name,xpath=root.getpath(node),style=style)
                    markup=_inline_html(node,kind,docx_state if kind=='docx' else None)
                    if '<' in markup:row['html']=markup
                    if kind=='fb2':
                        anc=node.getparent()
                        while anc is not None and local(anc)!='footnote':anc=anc.getparent()
                        if anc is not None:row['footnote']=_fn_id(anc.get('id') or 'fn')
                    elif kind=='docx' and name=='word/footnotes.xml':
                        anc=node.getparent()
                        while anc is not None and local(anc)!='footnote':anc=anc.getparent()
                        if anc is not None:row['footnote']=_fn_id(anc.get('{'+W+'}id'))
                    level,key=(docx_level(node,levels),row['id']) if kind=='docx' and name=='word/document.xml' else fb2_level(node) if kind=='fb2' else (None,None)
                    if level and rules['enabled']:row.update(heading=level,chapter=titles.setdefault(key,len(titles)))
            if kind=='fb2':
                for n in tree.findall('.//{'+FB+'}binary'):
                    try:
                        dest=assets/('fb2-'+hashlib.sha256(n.get('id','').encode()).hexdigest()[:12]+'.png');dest.write_bytes(base64.b64decode(n.text or ''));doc.setdefault('extra_images',[]).append(str(dest))
                    except ValueError:continue
        if not doc['blocks']:raise ValueError('В книге не найден доступный текст. Проверьте формат и отсутствие DRM.')
        # A DOCX without heading styles still names its chapters in text («Глава I»): the same rules as TXT find them.
        if kind=='docx' and rules['enabled'] and not titles:mark_txt_headings(doc['blocks'],rules)
    else:raise ValueError('Этот формат пока не поддерживается.')
    if kind in ('docx','epub','fb2'):doc['warnings'].append('При экспорте в исходный формат сохраняются стили и фотографии. При смене формата размещение изображений и текстовая структура могут измениться.')
    found=book_metadata(path,stems);doc['title']=found['title'] or (clean_name(display) if display else doc['title']);doc['author']=found['author']
    atomic_json(work/'document.json',doc);return doc


def book_language(data,language):
    # A translated book must declare its new language: readers hyphenate and pick voices by it.
    tree=parse(data)
    for node in tree.iter():
        if isinstance(node.tag,str) and local(node)=='language' and node.getparent() is not None and local(node.getparent())=='metadata':node.text=language
    return E.tostring(tree,encoding='UTF-8',xml_declaration=True)

def native_export(document,translations,mode,output,language=None):
    kind=document['format'];path=Path(document['path']);by_part={}
    for b in document['blocks']:
        if b.get('part'):by_part.setdefault(b['part'],[]).append(b)
    changed={}
    for name,blocks in by_part.items():
        if kind=='fb2':data=path.read_bytes()
        else:
            with zipfile.ZipFile(path) as z:data=z.read(name)
        tree=parse(data);root=tree.getroottree()
        # Resolve all nodes before insertions can change positional XPath indices.
        namespaces={k:v for k,v in tree.nsmap.items() if k}
        targets=[(b,root.xpath(b['xpath'],namespaces=namespaces)[0]) for b in blocks]
        # Mixed parent text/tails are updated before paragraph cloning moves tails.
        for b,node in targets:
            if not b.get('text_slots'):continue
            translated=translations.get(str(b['id']),b['text'])
            if translated==b['text']:continue
            slots=[(root.xpath(s['xpath'],namespaces=namespaces)[0],s['attribute']) for s in b['text_slots']]
            distribute(slots,b['text']+' ('+translated+')' if mode=='bilingual' else translated)
        for b,node in targets:
            if b.get('text_slots'):continue
            translated=translations.get(str(b['id']),b['text'])
            if translated==b['text']:continue
            if mode=='bilingual':
                clone=copy.deepcopy(node)
                if kind=='docx':
                    for n in list(clone.iter()):
                        if local(n) in ('drawing','pict','bookmarkStart','bookmarkEnd','commentRangeStart','commentRangeEnd','numPr') and n.getparent() is not None:n.getparent().remove(n)
                else:
                    clone.tail=node.tail;node.tail=None
                    for n in list(clone.iter()):
                        if local(n) in ('img','image') and n.getparent() is not None:n.getparent().remove(n)
                    for n in clone.iter():
                        n.attrib.pop('id',None)
                distribute(text_nodes(clone,kind=='docx'),'('+translated+')');node.addnext(clone)
            else:distribute(text_nodes(node,kind=='docx'),translated)
        if language:
            for attribute in ('lang','{http://www.w3.org/XML/1998/namespace}lang'):
                if attribute in tree.attrib:tree.set(attribute,language)
            for node in tree.iter():
                if kind=='fb2' and isinstance(node.tag,str) and local(node)=='lang' and local(node.getparent())=='title-info':node.text=language
        changed[name]=E.tostring(tree,encoding='UTF-8',xml_declaration=True)
    if kind=='fb2':Path(output).write_bytes(changed.get('book.fb2',path.read_bytes()))
    else:
        with zipfile.ZipFile(path) as zin,zipfile.ZipFile(output,'w') as zout:
            for info in zin.infolist():
                data=changed.get(info.filename,zin.read(info.filename))
                zout.writestr(info,book_language(data,language) if language and info.filename.endswith('.opf') else data)
