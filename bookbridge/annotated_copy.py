"""Отдельная выгрузка книги: заметки в Markdown и новая копия с нарисованными пометками. Оригинал только читается, пишется один файл во временной папке.
Адаптер копии — строка таблицы ADAPTERS: формат -> (откуда взять книгу, чем рисовать, расширение результата). Формата нет в таблице — копии нет."""
import functools,posixpath,re,shutil,threading,unicodedata,uuid,zipfile
from pathlib import Path
from urllib.parse import quote
from lxml import etree as E
from . import jobs,reader_books
from .archives import read_member
from .documents import XML
from .settings import config,replace_file

LABELS=frozenset({'book_group','book_original','book_original_hint','book_notes','book_notes_hint','book_copy','book_copy_hint','book_download','book_share','book_share_error','book_empty','copy_empty','copy_unsupported','notes_error','copy_error','copy_locked','copy_suffix','notes_suffix','copy_title','color_label','note_label','md_author','md_sha','md_counts','md_page','md_section','md_other','md_bookmarks','unplaced_title','unplaced_hint','unplaced_pdf'})
ADDON_LABELS=frozenset({'notes','copy'})
WIDE='utf-16-le'  # смещения якоря считаются в единицах UTF-16, как length в браузере
XHTML=('.xhtml','.html','.htm')
NO_MARK={'style','script','svg','math','title'}  # их текст входит в смещения, а <mark> внутри не работает
NOTE_CSS='.bb-note{margin-inline:.4em;padding-inline-start:.4em;border-inline-start:.2em solid;font-size:.85em;font-style:italic}'
UNSAFE=re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]')
_PDF=threading.Lock()  # PyMuPDF не рассчитан на работу из нескольких потоков сразу


def labels(c=None):return (c or config())['library_archive']['labels']


def palette(c):
    return {r['id']:r for r in next(a for a in c['ui']['reader']['addons'] if a['id']=='selection')['annotations']['colors']}


def validate(c):
    L=c['library_archive']['labels'];err=ValueError('Проверьте подписи выгрузки книги.')
    addon=next((a for a in c.get('ui',{}).get('reader',{}).get('addons',[]) if isinstance(a,dict) and a.get('id')=='book_export'),None)
    if not LABELS<=set(L) or any(re.search(r'[<>:"/\\|?*\x00-\x1f]',L[k]) for k in ('copy_suffix','notes_suffix')) or addon is not None and not ADDON_LABELS<=set(addon.get('labels',{})) or not str(c.get('ui',{}).get('reader',{}).get('labels',{}).get('download_original','')).strip():raise err
    try:
        for k in LABELS:L[k].format(n=1,count=1,quote='',marks=1,bookmarks=1)
    except (KeyError,IndexError,ValueError):raise err from None


def number(scope):
    """Номер страницы или раздела из scope; None, если номера нет."""
    tail=str(scope).partition(':')[2];return int(tail) if tail.isdecimal() else None


def place(scope,t):
    n=number(scope)
    return t['md_other'] if n is None else t['md_page'].format(n=n) if str(scope).startswith('pdf:') else t['md_section'].format(n=n+1)


def tone(mark,colors):return mark['color'] if mark['color'] in colors else next(iter(colors))


@functools.lru_cache(maxsize=4)
def squeeze(text):
    """Текст без пробелов и мягких переносов, с разобранными лигатурами; рядом номер исходного символа для каждой буквы."""
    letters=[];where=[]
    for i,ch in enumerate(text):
        for x in unicodedata.normalize('NFKD',ch):
            if not x.isspace() and x!='\xad':letters.append(x);where.append(i)
    return ''.join(letters),where


def locate(text,anchor):
    """(начало,конец,сдвинута ли) в индексах str. Сначала проверенное смещение UTF-16, затем ближайшее к нему вхождение цитаты; None — цитаты нет."""
    raw=text.encode(WIDE,'surrogatepass');start,end,quoted=anchor['start'],anchor['end'],anchor['quote']
    near=len(raw[:2*start].decode(WIDE,'surrogatepass'))
    if raw[2*start:2*end]==quoted.encode(WIDE,'surrogatepass'):return near,near+len(quoted),False
    hay,where=squeeze(text);needle=squeeze(quoted)[0]
    hits=[m.start() for m in re.finditer('(?='+re.escape(needle)+')',hay)] if needle else []
    if not hits:return None
    hit=min(hits,key=lambda i:abs(where[i]-near));return where[hit],where[hit+len(needle)-1]+1,True


# ---------- заметки ----------
def _md(text):return re.sub(r'([\\`*_\[\]<>#|~])',r'\\\1',text)


def _clean_name(text):return re.sub(r'[<>:"/\\|?*\s\x00-\x1f]+',' ',text).strip(' .')


def _stem(book):return _clean_name(Path(book['name']).stem) or _clean_name(book['title']) or book['id'][:8]


def notes_name(book,c=None):return _stem(book)+labels(c)['notes_suffix']+'.md'


def copy_name(book,c=None):
    row=ADAPTERS.get(book['format']);return _stem(book)+labels(c)['copy_suffix']+'.'+(row[2] if row else book['format'])


def _bookmark(location,t):
    """(порядок в книге, где стоит закладка)."""
    if location.get('type')=='pdf_page':return location['value']+1,t['md_page'].format(n=location['value']+1)
    step=re.match(r'epubcfi\(/\d+/(\d+)',str(location.get('value')))
    return (int(step[1])//2,t['md_section'].format(n=int(step[1])//2)) if step else (float('inf'),t['md_other'])


def notes_text(book,marks,c=None):
    """Читаемый файл только с пометками: из текста книги в нём лишь выделенные цитаты."""
    c=c or config();t=labels(c);colors=palette(c);a,b=marks['annotations'],marks['bookmarks']
    if not a and not b:raise ValueError(t['notes_error'])
    out=['# '+_md(book['title'] or book['name']),'']
    if book['author']:out.append(f"- {t['md_author']}: {_md(book['author'])}")
    out+=[f"- {t['md_sha']}: `{book['sha256']}`",'- '+t['md_counts'].format(marks=len(a),bookmarks=len(b)),'']
    order=lambda m:(number(m['anchor']['scope']) is None,number(m['anchor']['scope']) or 0,m['anchor']['scope'],m['anchor']['start'])
    last=None
    for m in sorted(a,key=order):
        scope=m['anchor']['scope']
        if scope!=last:out+=['## '+place(scope,t),''];last=scope
        out+=['> '+_md(' '.join(m['anchor']['quote'].split())),'',f"- {t['color_label']}: {colors[tone(m,colors)]['label']}"]
        if m['note'].strip():out.append(f"- {t['note_label']}: "+_md(m['note'].strip()).replace('\n','  \n  '))
        out.append('')
    if b:
        out+=['## '+t['md_bookmarks'],'']
        for k,where,label in sorted(((*_bookmark(m['location'],t),m['label']) for m in b),key=lambda r:r[0]):out.append(f'- {_md(label)} ({where})')
        out.append('')
    return '\n'.join(out)


# ---------- EPUB ----------
def text_nodes(body):
    """Текстовые узлы как в body.textContent: [элемент, 'text'|'tail', начало, текст, можно ли ставить <mark>]; комментарии не считаются."""
    rows=[];at=0
    def add(node,slot,ok):
        nonlocal at
        if value:=getattr(node,slot):rows.append((node,slot,at,value,ok));at+=len(value)
    def walk(node,ok):
        add(node,'text',ok)
        for child in node:
            if isinstance(child.tag,str):walk(child,ok and E.QName(child).localname.lower() not in NO_MARK)
            add(child,'tail',ok)
    walk(body,True);return rows


def paint(rows,spots,ns,t,colors):
    """Каждый кусок текста получает свой <mark>, поэтому выделение может идти через абзацы; заметка встаёт за последним куском. Возвращает id нарисованных пометок."""
    last={}
    for node,slot,at,value,ok in rows:
        end=at+len(value);here=[s for s in spots if s[0]<end and s[1]>at]
        if not ok or not here:continue
        cuts=sorted({at,end,*(x for s in here for x in s[:2] if at<x<end)});lead='';made=[]
        for a,b in zip(cuts,cuts[1:]):
            part=value[a-at:b-at];cover=[s for s in here if s[0]<=a and s[1]>=b]
            if cover and part.strip():
                mark=E.Element(ns+'mark',{'class':'bb-'+tone(cover[-1][2],colors)});mark.text=part;made.append(mark)
                for s in cover:last[id(s[2])]=(mark,s[2])
            elif made:made[-1].tail=(made[-1].tail or '')+part
            else:lead+=part
        if not made:continue
        setattr(node,slot,lead or None);parent,first=(node,0) if slot=='text' else (node.getparent(),node.getparent().index(node)+1)
        for i,mark in enumerate(made):parent.insert(first+i,mark)
    for mark,m in reversed(list(last.values())):
        if m['note'].strip():
            note=E.Element(ns+'span',{'class':'bb-note bb-'+tone(m,colors)});note.text=t['note_label']+': '+UNSAFE.sub('',m['note'].strip());note.tail,mark.tail=mark.tail,None;mark.addnext(note)  # addnext ставит за хвостом, поэтому хвост уходит к заметке
    return set(last)


def style(colors):return NOTE_CSS+''.join(f"mark.bb-{k}{{background-color:{v['value']}}}.bb-note.bb-{k}{{border-color:{v['value']}}}" for k,v in colors.items())


def chapter(data,marks,stats,lost,t,colors):
    """Глава копии. Запрет загрузки ресурсов нужен только встроенной читалке: в другой программе он спрятал бы картинки, поэтому снимается."""
    root=E.fromstring(data,XML);ns=root.tag[:root.tag.index('}')+1] if root.tag.startswith('{') else ''
    for meta in list(root.iter('{*}meta')):
        if (meta.get('http-equiv') or '').lower()=='content-security-policy':meta.getparent().remove(meta)
    body=next(root.iter('{*}body'),None);rows=text_nodes(body) if body is not None else [];text=''.join(r[3] for r in rows);spots=[]
    for m in marks:
        hit=locate(text,m['anchor'])
        if hit:spots.append((hit[0],hit[1],m,hit[2]))
        else:lost.append(m)
    done=paint(rows,spots,ns,t,colors)
    for s in spots:
        if id(s[2]) in done:stats['moved' if s[3] else 'placed']+=1
        else:lost.append(s[2])
    if done:
        head=next(root.iter('{*}head'),None)
        if head is None:head=E.Element(ns+'head');root.insert(0,head)
        E.SubElement(head,ns+'style',{'type':'text/css'}).text=style(colors)
    return E.tostring(root,xml_declaration=True,encoding='UTF-8')


def closing(lost,t,colors):
    """Глава в конце копии: пометка без места остаётся видна вместе с цитатой и заметкой."""
    x='http://www.w3.org/1999/xhtml';ns='{'+x+'}';root=E.Element(ns+'html',nsmap={None:x});head=E.SubElement(root,ns+'head')
    E.SubElement(head,ns+'title').text=t['unplaced_title'];E.SubElement(head,ns+'style',{'type':'text/css'}).text=style(colors)
    body=E.SubElement(root,ns+'body');E.SubElement(body,ns+'h1').text=t['unplaced_title'];E.SubElement(body,ns+'p').text=t['unplaced_hint'].format(count=len(lost))
    for m in lost:
        p=E.SubElement(body,ns+'p');E.SubElement(p,ns+'small').text=place(m['anchor']['scope'],t)+': ';E.SubElement(p,ns+'mark',{'class':'bb-'+tone(m,colors)}).text=UNSAFE.sub('',m['anchor']['quote'])
        if m['note'].strip():E.SubElement(p,ns+'span',{'class':'bb-note bb-'+tone(m,colors)}).text=t['note_label']+': '+UNSAFE.sub('',m['note'].strip())
    return E.tostring(root,xml_declaration=True,encoding='UTF-8')


def epub_copy(source,marks,target,c):
    """Новый EPUB из производного файла читалки: те же главы, значит совпадают и смещения пометок."""
    t=labels(c);colors=palette(c);lim=reader_books.limits();stats={'placed':0,'moved':0,'unplaced':0};lost=[];wanted={}
    with zipfile.ZipFile(source) as z,zipfile.ZipFile(target,'w') as out:
        infos,names=reader_books._scan_archive(z,lim);read=lambda name:read_member(z,name,lim['max_member_bytes'])
        opf=E.fromstring(read('META-INF/container.xml'),XML).xpath('//*[local-name()="rootfile"]')[0].get('full-path')
        tree=E.fromstring(read(opf),XML);base=posixpath.dirname(opf);ns=tree.tag[:tree.tag.index('}')+1];manifest=tree.find(ns+'manifest');spine=tree.find(ns+'spine')
        items={i.get('id'):i.get('href') for i in manifest.findall(ns+'item')};chapters=[reader_books._local_href(items[r.get('idref')],base,names) for r in spine.findall(ns+'itemref')]
        for m in marks:
            n=number(m['anchor']['scope'])
            if n is not None and n<len(chapters):wanted.setdefault(chapters[n],[]).append(m)
            else:lost.append(m)
        for i in infos:
            if i.filename.endswith('/') or i.filename==opf:continue
            data=read(i.filename)
            out.writestr(i,chapter(data,wanted.get(i.filename,()),stats,lost,t,colors) if i.filename in wanted or i.filename.lower().endswith(XHTML) else data)
        if lost:
            name='bb-'+uuid.uuid4().hex[:8];file=name+'.xhtml';out.writestr(posixpath.join(base,file),closing(lost,t,colors),zipfile.ZIP_DEFLATED)
            E.SubElement(manifest,ns+'item',{'id':name,'href':quote(file),'media-type':'application/xhtml+xml'});E.SubElement(spine,ns+'itemref',{'idref':name})
        out.writestr(next(i for i in infos if i.filename==opf),E.tostring(tree,xml_declaration=True,encoding='UTF-8'))
    stats['unplaced']=len(lost);return stats


# ---------- PDF ----------
def pdf_chars(page,fitz):
    """Символы страницы подряд, без переводов строк, с обычными пробелами, как в текстовом слое PDF.js: (символ, рамка, номер строки)."""
    out=[];line=0
    for block in page.get_text('rawdict',flags=fitz.TEXTFLAGS_RAWDICT&~fitz.TEXT_PRESERVE_IMAGES)['blocks']:
        for row in block.get('lines',()):
            line+=1;out+=[(' ' if ch['c'].isspace() else ch['c'],ch['bbox'],line) for span in row['spans'] for ch in span['chars']]
    return out


def pdf_rects(chars,page,fitz):
    """Одна рамка на строку: координаты текста переводятся в координаты неповёрнутой страницы, в которых живут пометки."""
    lines={}
    for ch,box,line in chars:
        if not ch.isspace():
            old=lines.get(line,box);lines[line]=(min(old[0],box[0]),min(old[1],box[1]),max(old[2],box[2]),max(old[3],box[3]))
    return [r for r in (fitz.Rect(v)*page.derotation_matrix for v in lines.values()) if not r.is_empty]


def pdf_copy(source,marks,target,c):
    """PyMuPDF работает с копией в target: настоящие выделения поверх страницы, текст страниц не меняется."""
    import pymupdf as fitz
    t=labels(c);colors=palette(c);stats={'placed':0,'moved':0,'unplaced':0};pages={};part=target.with_suffix('.part')
    rgb=lambda m:tuple(int(colors[tone(m,colors)]['value'][i:i+2],16)/255 for i in (1,3,5))
    shutil.copyfile(source,target)
    with _PDF,fitz.open(target) as doc:
        if doc.needs_pass:raise ValueError(t['copy_locked'])
        for m in marks:pages.setdefault(min(max(number(m['anchor']['scope']) or 1,1),len(doc)),[]).append(m)
        for n,rows in pages.items():
            page=doc[n-1];chars=pdf_chars(page,fitz);text=''.join(x[0] for x in chars);stray=0
            for m in rows:
                hit=locate(text,m['anchor']);rects=pdf_rects(chars[hit[0]:hit[1]],page,fitz) if hit else []
                if rects:
                    note=page.add_highlight_annot(quads=[r.quad for r in rects]);note.set_info(title=t['copy_title'],content=m['note'].strip());stats['moved' if hit[2] else 'placed']+=1
                else:
                    point=fitz.Point(page.rect.x0+24,page.rect.y0+24+24*(stray%max(1,int(page.rect.height//24)-2)))*page.derotation_matrix;stray+=1;stats['unplaced']+=1
                    note=page.add_text_annot(point,t['unplaced_pdf'].format(quote=m['anchor']['quote'])+(f"\n{t['note_label']}: {m['note'].strip()}" if m['note'].strip() else ''),icon='Note');note.set_info(title=t['copy_title'])
                note.set_colors(stroke=rgb(m));note.update()
        incremental=doc.can_save_incrementally()
        if incremental:doc.saveIncr()  # копия остаётся теми же байтами плюс дописанные пометки
        else:doc.save(part)
    if not incremental:replace_file(part,target)
    return stats


PDF=(jobs.original,pdf_copy,'pdf');EPUB=(reader_books.prepare,epub_copy,'epub')
ADAPTERS={'pdf':PDF,'epub':EPUB,'fb2':EPUB,'docx':EPUB,'txt':EPUB}


def build(book,marks,folder,c=None):
    """Собирает копию в folder; возвращает файл и счётчики: на месте, сдвинуто, без места."""
    c=c or config();t=labels(c);row=ADAPTERS.get(book['format'])
    if row is None:raise ValueError(t['copy_unsupported'])
    if not marks['annotations']:raise ValueError(t['copy_error'])
    fetch,draw,ext=row;source=fetch(book['id']);jobs.ensure_space(source.stat().st_size,c);target=Path(folder)/('copy.'+ext)
    return target,draw(source,marks['annotations'],target,c)


def offer(book,marks,mime,c=None):
    """Три отдельные выгрузки для окна книги и читалки: адрес, имя файла, тип и причина, если выгрузка недоступна."""
    c=c or config();t=labels(c);i=book['id'];row=ADAPTERS.get(book['format'])
    pack=lambda kind,href,name,type_,off:{'id':kind,'href':href,'name':name,'type':type_,'off':off}
    return {'rows':[pack('original','/api/source?id='+i,book['name'],mime.get('.'+book['format'],'application/octet-stream'),None),
                    pack('notes','/api/library_archive/notes?id='+i,notes_name(book,c),'text/markdown',None if marks['annotations'] or marks['bookmarks'] else t['book_empty']),
                    pack('copy','/api/library_archive/annotated?id='+i,copy_name(book,c),mime.get('.'+row[2],'application/octet-stream') if row else '',t['copy_unsupported'] if row is None else None if marks['annotations'] else t['copy_empty'])]}
