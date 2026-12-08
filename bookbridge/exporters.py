from pathlib import Path
from functools import lru_cache
import json,math,re,html,zipfile,uuid,base64,subprocess,io,shutil,tempfile,itertools
from datetime import datetime,timezone
import pymupdf as f
from .documents import native_export,tool,FB
from .settings import atomic_json,digest

def font_file(value):
    """The one answer to "which font file": layout keeps a path or a list of candidates (Windows, macOS, Linux); the first file present wins."""
    return next((p for p in ([value] if isinstance(value,str) else value if isinstance(value,list) else []) if isinstance(p,str) and Path(p).is_file()),None)

class Typesetter:
    def __init__(self,layout):
        self.layout=layout;self.fonts={};self.audit=[];self.families=layout.get('font_families',[])
        # A source page keeps its own font names, and a PDF made here already has ours: a shared name would draw with the old subset.
        self.alias='bb'+uuid.uuid4().hex[:8]
        for kind,key in [('regular','font_regular'),('bold','font_bold'),('italic','font_italic'),('unicode','font_unicode')]:
            path=font_file(layout[key]) or font_file(layout['font_regular'])
            if not path:raise ValueError('Не найден шрифт. Укажите файл шрифта с нужным языком в настройках оформления.')
            self.fonts[kind]=(path,f.Font(fontfile=path))
        if 'font_bold_italic' in layout:
            path=font_file(layout['font_bold_italic']) or self.fonts['italic'][0];self.fonts['bold_italic']=(path,f.Font(fontfile=path))
        if not isinstance(self.families,list):raise ValueError('Проверьте каталог семейств шрифтов PDF.')
        seen=set()
        for row in self.families:
            if not isinstance(row,dict) or set(row)!={'id','names','regular','bold','italic','bold_italic'} or not isinstance(row['id'],str) or not re.fullmatch('[a-z][a-z0-9_]*',row['id']) or row['id'] in seen or not isinstance(row['names'],list) or not row['names'] or any(not isinstance(n,str) or not n.strip() for n in row['names']):raise ValueError('Проверьте каталог семейств шрифтов PDF.')
            seen.add(row['id'])
            for kind in ('regular','bold','italic','bold_italic'):
                path=font_file(row[kind])
                if not path:raise ValueError('Не найден файл семейства шрифтов PDF. Проверьте настройки оформления.')
                self.fonts[row['id']+'_'+kind]=(path,f.Font(fontfile=path))
    @lru_cache(maxsize=16000)
    def advance(self,kind,char):return self.fonts[kind][1].glyph_advance(ord(char))
    def width(self,text,size,kind='regular'):return sum(self.advance(kind,c) for c in text)*size
    def kind(self,text,style=None):
        style=style or {};kind='bold_italic' if style.get('bold') and style.get('italic') else 'bold' if style.get('bold') else 'italic' if style.get('italic') else 'regular'
        name=style.get('font','').casefold()
        for row in self.families:
            if any(n.casefold() in name for n in row['names']):kind=row['id']+'_'+kind;break
        if kind not in self.fonts:kind='bold'
        if any(not self.fonts[kind][1].has_glyph(ord(c)) for c in set(text) if not c.isspace()):kind='unicode'
        return kind
    def register(self,p,kind='regular'):
        p.insert_font(fontname=self.alias+kind,fontfile=self.fonts[kind][0])
    def wrap(self,text,width,size,kind='regular'):
        out=[]
        for para in text.split('\n'):
            line=''
            for word in para.split():
                candidate=(line+' '+word).strip()
                if self.width(candidate,size,kind)<=width:line=candidate
                else:
                    if line:out.append(line);line=''
                    if self.width(word,size,kind)<=width:line=word
                    else:
                        for char in word:
                            if line and self.width(line+char,size,kind)>width:out.append(line);line=''
                            line+=char
            out.append(line)
        return out or ['']
    def height(self,lines,size,kind='regular'):
        fo=self.fonts[kind][1];return (fo.ascender-fo.descender)*size+max(0,len(lines)-1)*size*self.layout['line_height']
    def draw(self,p,text,x,y,width,size,style=None,translation=False,lines=None):
        kind=self.kind(text,style);font=self.fonts[kind][1];lines=lines or self.wrap(text,width,size,kind)
        color_hex=self.layout['translation_color' if translation else 'text_color'];color=tuple(int(color_hex[i:i+2],16)/255 for i in (1,3,5))
        if re.search('[\u0600-\u06ff\u0590-\u05ff]',text):
            # HarfBuzz shaping through MuPDF's HTML engine for Arabic/Hebrew.
            archive=f.Archive(str(Path(self.fonts[kind][0]).parent))
            css=f'@font-face{{font-family:book;src:url("{Path(self.fonts[kind][0]).name}")}} p{{font-family:book;font-size:{size}pt;line-height:{self.layout['line_height']};color:{color_hex};margin:0}}'
            height=self.height(lines,size,kind)+size
            spare,scale=p.insert_htmlbox(f.Rect(x,y,x+width,y+height),'<p dir="rtl">'+html.escape(text)+'</p>',css=css,archive=archive,scale_low=1)
            if spare<0:raise ValueError('Текст справа налево не поместился. Увеличьте поля или уменьшите шрифт.')
            self.audit.append({'page':p.number,'rect':[x,y,x+width,y+height]});return height
        self.register(p,kind)
        if any(re.search(r'[\x00-\x7f]',line) for line in lines):p.insert_font(fontname=self.alias+kind+'_ascii',fontfile=self.fonts[kind][0],set_simple=True)
        shape=p.new_shape()
        for n,line in enumerate(lines):
            baseline=y+font.ascender*size+n*size*self.layout['line_height'];cursor=x
            for run in re.findall(r'[\x00-\x7f]+|[^\x00-\x7f]+',line):
                shape.insert_text((cursor,baseline),run,fontname=self.alias+kind+('_ascii' if run.isascii() else ''),fontsize=size,color=color)
                cursor+=self.width(run,size,kind)
        shape.commit()
        height=self.height(lines,size,kind)
        self.audit.append({'page':p.number,'rect':[x,y,x+max(self.width(s,size,kind) for s in lines),y+height]})
        return height

def bracket(text):return text if text.startswith('(') and text.endswith(')') else '('+text+')'

def flow_pdf(document,translations,mode,output,c,pdf_source=None):
    ts=Typesetter(c['layout']);out=f.open();margin=c['layout']['margin'];orig_fonts={};fontobjects={};vector_source=None;vector_documents=[];oversized=False
    for name,path in document.get('fonts',{}).items():
        try:
            data=Path(path).read_bytes();fontobjects[name]=f.Font(fontbuffer=data);orig_fonts[name]=data
        except Exception:continue
    def new(width=None,height=None):
        width=width or c['layout']['page_width'];height=height or c['layout']['page_height']
        p=out.new_page(width=width,height=height);ts.register(p)
        for i,(name,data) in enumerate(orig_fonts.items()):p.insert_font(fontname='src'+str(i),fontbuffer=data)
        return p
    def original(p,b,dy):
        if b.get('kind')=='vector':
            box=f.Rect(b['bbox']);dest=f.Rect(box);dest.y0+=dy;dest.y1+=dy
            p.show_pdf_page(dest,vector_source,0,clip=box);return
        if b.get('kind')=='image':
            box=f.Rect(b['bbox']);box.y0+=dy;box.y1+=dy;p.insert_image(box,filename=b['image']);return
        spans=b.get('spans',[])
        if not spans:
            ts.draw(p,b['text'],b['bbox'][0],b['bbox'][1]+dy,b['bbox'][2]-b['bbox'][0]+1,b.get('style',{}).get('size',c['layout']['font_size']),b.get('style'));return
        for s in spans:
            text=s['text']
            if not text.strip():continue
            name=s['font'];x,y=s['origin'];size=s['size'];point=f.Point(x,y+dy)
            col=s.get('color',0);color=((col>>16&255)/255,(col>>8&255)/255,(col&255)/255)
            if name in orig_fonts:
                font=fontobjects[name];width=font.text_length(text,fontsize=size);scale=(s['bbox'][2]-s['bbox'][0])/width if width else 1
                p.insert_text(point,text,fontname='src'+str(list(orig_fonts).index(name)),fontsize=size,morph=(point,f.Matrix(scale,1)),color=color)
            else:
                low=name.lower();alias='cour' if 'courier' in low else 'tiro' if 'times' in low else 'helv'
                fallback=f.Font(alias)
                if any(not fallback.has_glyph(ord(ch)) for ch in text if not ch.isspace()):
                    ts.register(p,ts.kind(text))
                    alias=ts.alias+ts.kind(text);fallback=ts.fonts[ts.kind(text)][1]
                fullwidth=fallback.text_length(text,fontsize=size);scale=(s['bbox'][2]-s['bbox'][0])/fullwidth if fullwidth else 1
                p.insert_text(point,text,fontname=alias,fontsize=size,morph=(point,f.Matrix(scale,1)),color=color)
    def paged(p,cursor,text,x,rw,fs,width,height,style=None,translation=False):
        kind=ts.kind(text,style);lines=ts.wrap(text,rw,fs,kind);bottom=height-margin
        first_height=ts.height([''],fs,kind)
        while lines:
            available=math.floor((bottom-cursor-first_height)/(fs*1.16))+1
            if available<1:p=new(width,height);cursor=margin;continue
            chunk=lines[:available];lines=lines[available:]
            cursor+=ts.draw(p,'\n'.join(chunk),x,cursor,rw,fs,style,translation=translation,lines=chunk)+8
            if lines:p=new(width,height);cursor=margin
        return p,cursor
    if document.get('page_sizes'):
        source=f.open(document['path']) if pdf_source is None else pdf_source
        for pn,size in enumerate(document['page_sizes']):
            width,height=size;bottom=height-margin
            entries=[b for b in document['blocks'] if b.get('page')==pn]
            if not entries:
                p=new(width,height);p.show_pdf_page(p.rect,source,pn);continue
            if document.get('scan'):
                p=new(width,height);p.show_pdf_page(p.rect,source,pn)
                entries=[b for b in entries if b['text']]
                if mode=='bilingual':
                    p=new(width,height);cursor=margin
                    for b in entries:
                        val=bracket(translations.get(str(b['id']),b['text']));fs=c['layout']['translation_size']
                        p,cursor=paged(p,cursor,val,margin,width-2*margin,fs,width,height,translation=True)
                    continue
            # Reuse MuPDF's own PDF copying to retain every vector path, fill,
            # clipping operation and colour instead of reconstructing only lines.
            vector_source=None
            if source[pn].get_drawings():
                vector_source=f.open();vector_source.insert_pdf(source,from_page=pn,to_page=pn);vector_documents.append(vector_source)
                clean=vector_source[0]
                for b in entries:
                    if b['text']:clean.add_redact_annot(f.Rect(b['bbox']),fill=False)
                clean.apply_redactions(images=0,graphics=0)
                for image in clean.get_images():clean.delete_image(image[0])
                boxes=[]
                for drawing in source[pn].get_drawings():
                    box=f.Rect(drawing['rect']);box=box+(-.4,-.4,.4,.4);box&=source[pn].rect
                    if box.is_empty:continue
                    changed=True
                    while changed:
                        changed=False
                        for old in list(boxes):
                            if box.intersects(old):box|=old;boxes.remove(old);changed=True
                    boxes.append(box)
                entries=entries+[{'id':'vector-'+str(i),'text':'','kind':'vector','bbox':list(box),'page':pn} for i,box in enumerate(boxes)]
            groups=[]
            for b in sorted(entries,key=lambda b:(b['bbox'][1],b['bbox'][0])):
                top,bot=b['bbox'][1],b['bbox'][3]
                if groups and top<groups[-1]['bottom']-1:groups[-1]['entries'].append(b);groups[-1]['bottom']=max(bot,groups[-1]['bottom'])
                else:groups.append({'entries':[b],'top':top,'bottom':bot})
            for g in groups:
                rows=[];h=g['bottom']-g['top'];g['original_height']=h
                texts=[b for b in g['entries'] if b['text'] and translations.get(str(b['id']),b['text'])!=b['text']]
                if mode=='full':texts=[b for b in g['entries'] if b['text']]
                for b in texts:
                    val=translations.get(str(b['id']),b['text']);val=bracket(val) if mode=='bilingual' else val
                    fs=c['layout']['translation_size'] if mode=='bilingual' else b.get('style',{}).get('size',c['layout']['font_size'])
                    fs=max(c['layout']['min_font_size'],min(fs,32));x=b['bbox'][0];end=width-margin
                    # Respect the original dialogue/column width when it has multiple lines.
                    rw=max(90,min(end-x,(b['bbox'][2]-x)+40))
                    if b['bbox'][3]-b['bbox'][1]<14:rw=end-x
                    kind=ts.kind(val);inline=(mode=='bilingual' and len(texts)==1 and g['original_height']<15 and b['bbox'][2]+8+ts.width(val,fs,kind)<end and not any(q['bbox'][0]>b['bbox'][2] for q in g['entries'] if q is not b))
                    if inline:x=b['bbox'][2]+8;rw=end-x;ry=0
                    else:
                        if x>width-160:x=max(margin,width-margin-min(ts.width(val,fs,kind),width-2*margin));rw=width-margin-x
                        ry=h+3 if mode=='bilingual' or rows else 0
                    lines=ts.wrap(val,rw,fs,kind);rh=ts.height(lines,fs,kind)
                    rows.append((val,x,ry,rw,fs,lines));h=max(h if mode=='bilingual' else 0,ry+rh)
                g['rows']=rows;g['height']=h
            if any(g['height']>height-2*margin for g in groups):
                oversized=True
                if mode=='bilingual':
                    p=new(width,height);p.show_pdf_page(p.rect,source,pn)
                p=new(width,height);cursor=margin
                for b in sorted(entries,key=lambda b:(b['bbox'][1],b['bbox'][0])):
                    if mode=='full' and b.get('kind') in ('image','vector'):
                        box=f.Rect(b['bbox']);scale=min((width-2*margin)/max(box.width,1),(height-2*margin)/max(box.height,1),1)
                        iw=box.width*scale;ih=box.height*scale
                        if cursor+ih>bottom:p=new(width,height);cursor=margin
                        dest=f.Rect(margin,cursor,margin+iw,cursor+ih)
                        if b.get('kind')=='image':p.insert_image(dest,filename=b['image'])
                        else:p.show_pdf_page(dest,vector_source,0,clip=box)
                        cursor+=ih+8
                    if not b['text']:continue
                    val=translations.get(str(b['id']),b['text'])
                    if mode=='bilingual' and val==b['text']:continue
                    val=bracket(val) if mode=='bilingual' else val
                    fs=c['layout']['translation_size'] if mode=='bilingual' else max(c['layout']['min_font_size'],min(32,b.get('style',{}).get('size',c['layout']['font_size'])))
                    p,cursor=paged(p,cursor,val,margin,width-2*margin,fs,width,height,b.get('style'),mode=='bilingual')
                continue
            p=new(width,height);cursor=max(margin,min(groups[0]['top'],margin+10)) if groups else margin;previous=groups[0]['top'] if groups else 0
            drawing_done=set()
            for gi,g in enumerate(groups):
                gap=max(0,min(g['top']-previous,24)) if gi else 0
                h=g['height'];keep=h
                if gi+1<len(groups) and g['original_height']<=14 and any(b['text'].isupper() for b in g['entries'] if b['text']):keep+=min(groups[gi+1]['height'],120)+8
                if cursor+gap+keep>bottom and cursor>margin+1:p=new(width,height);cursor=margin;gap=0
                y=cursor+gap;dy=y-g['top']
                if mode=='bilingual':
                    for b in g['entries']:original(p,b,dy)
                else:
                    for b in g['entries']:
                        if b.get('kind') in ('image','vector'):original(p,b,dy)
                for val,x,ry,rw,fs,lines in g['rows']:ts.draw(p,val,x,y+ry,rw,fs,translation=mode=='bilingual',lines=lines)
                cursor=y+h;previous=g['bottom']
        if pdf_source is None:source.close()
    else:
        width=c['layout']['page_width'];height=c['layout']['page_height'];p=new(width,height);cursor=margin
        for b in document['blocks']:
            if b.get('kind')=='image':
                pix=f.Pixmap(b['image']);scale=min((width-2*margin)/pix.width,(height-2*margin)/pix.height,1);iw=pix.width*scale;ih=pix.height*scale
                if cursor+ih>height-margin:p=new(width,height);cursor=margin
                p.insert_image(f.Rect(margin,cursor,margin+iw,cursor+ih),filename=b['image']);cursor+=ih+12;continue
            val=translations.get(str(b['id']),b['text']);fs=c['layout']['font_size'];text=b['text']+' '+bracket(val) if mode=='bilingual' and val!=b['text'] else val
            if mode=='bilingual' and ts.width(text,fs,ts.kind(text))>width-2*margin:text=b['text']+'\n'+bracket(val)
            lines=ts.wrap(text,width-2*margin,fs,ts.kind(text,b.get('style')))
            # Very long paragraphs are rendered in page-sized portions.
            while lines:
                available=int((height-margin-cursor)/(fs*1.16))-1
                if available<1:p=new(width,height);cursor=margin;continue
                chunk=lines[:available];lines=lines[available:];cursor+=ts.draw(p,'\n'.join(chunk),margin,cursor,width-2*margin,fs,b.get('style'),lines=chunk)+10
                if lines:p=new(width,height);cursor=margin
        for image in document.get('extra_images',[]):
            try:
                pix=f.Pixmap(image);iw=min(width-2*margin,pix.width);ih=min(height-2*margin,iw*pix.height/pix.width)
                if cursor+ih>height-margin:p=new(width,height);cursor=margin
                p.insert_image(f.Rect(margin,cursor,margin+iw,cursor+ih),filename=image,keep_proportion=True);cursor+=ih+12
            except Exception:raise ValueError('Одно из изображений не удалось сохранить при преобразовании. Экспортируйте в исходный формат.') from None
    out.set_metadata({'title':document['title'],'author':document.get('author',''),'creator':'BookBridge'});out.subset_fonts();out.save(output,garbage=4,deflate=True)
    pages=len(out);out.close()
    for vector in vector_documents:vector.close()
    return {'pages':pages,'audit':ts.audit,'oversized_blocks_reflowed':oversized}


def validate_pdf_preservation(layout):
    p=layout.get('pdf_preservation');error='Проверьте параметры сохранения разметки PDF.'
    keys={'keep_page_edges','edge_band_ratio','edge_min_pages','edge_position_tolerance','preserve_continuation_indents','continuation_gap','continuation_label'}
    if not isinstance(p,dict) or set(p)!=keys:raise ValueError(error)
    if any(type(p[k]) is not bool for k in ('keep_page_edges','preserve_continuation_indents')):raise ValueError(error)
    if type(p['continuation_label']) is not str or re.sub(r'\{page\}','',p['continuation_label']).count('{'):raise ValueError(error)
    if type(p['edge_min_pages']) is not int or p['edge_min_pages']<2:raise ValueError(error)
    for key,low,high in [('edge_band_ratio',0,.25),('edge_position_tolerance',.1,72),('continuation_gap',0,72)]:
        value=p[key]
        if type(value) not in (int,float) or not low<=value<=high or not math.isfinite(value):raise ValueError(error)
    if not p['edge_band_ratio']:raise ValueError(error)
    return p

def layout_pdf(document,translations,output,c):
    ts=Typesetter(c['layout']);groups={};margin=c['layout']['margin']
    for b in document['blocks']:
        if b['text']:groups.setdefault(b.get('page'),[]).append(b)
    def capacity(lines,size,kind,available):
        first=ts.height(lines[:1],size,kind)+(size if re.search('[\u0600-\u06ff\u0590-\u05ff]',''.join(lines)) else 0)
        return min(len(lines),max(0,1+math.floor((available-first+.01)/(size*c['layout']['line_height']))))
    def split_lines(text,lines):
        remaining=sum(not ch.isspace() for line in lines for ch in line)
        if not remaining:return '',text
        for cut,ch in enumerate(text,1):
            if not ch.isspace():remaining-=1
            if not remaining:return text[:cut],text[cut:].lstrip()
        return text,''
    def draw(p,text,x,y,width,size,style,lines):
        before=len(ts.audit);height=ts.draw(p,text,x,y,width,size,style,lines=lines)
        for row in ts.audit[before:]:row['_xref']=p.xref
        return height
    with f.open(document['path']) as source:
        policy=validate_pdf_preservation(c['layout']);anchors=set();buckets={}
        if policy['keep_page_edges']:
            tolerance=policy['edge_position_tolerance']
            for pn in range(len(source)):
                height=source[pn].cropbox.height;band=height*policy['edge_band_ratio']
                for b in groups.get(pn,[]):
                    x,y,x1,y1=b['bbox'];center=(y+y1)/2
                    if band<center<height-band:continue
                    text=' '.join(b['text'].casefold().split());key=(text,center<=band,round(x/tolerance),round(center/tolerance))
                    buckets.setdefault(key,[]).append((pn,b['id']))
            for key,items in buckets.items():
                if len({pn for pn,_ in items})>=policy['edge_min_pages'] or re.fullmatch(r'\d+[A-Za-z]?\.?',key[0]):anchors.update(identity for _,identity in items)
        originals=[source.page_xref(n) for n in range(len(source))];added=0
        # Work backwards: original page indices and existing link/outline page references stay valid.
        for pn in reversed(range(len(originals))):
            p=source[pn];entries=groups.get(pn,[]);plan=[];overflow=[];continuing=False
            pagewidth,pageheight=p.cropbox.width,p.cropbox.height;rotation=p.rotation
            for b in entries:
                val=translations.get(str(b['id']),b['text'])
                x,y,x1,y1=b['bbox'];maxright=pagewidth-36
                neighbors=[q['bbox'][0] for q in entries if q is not b and q['bbox'][0]>x+10 and abs(q['bbox'][1]-y)<2]
                if neighbors:maxright=min(maxright,min(neighbors)-8)
                width=max(20,min(maxright-x,max(x1-x,120)+(0 if neighbors else 25)))
                if continuing and b['id'] not in anchors:
                    size=b.get('style',{}).get('size',c['layout']['font_size']);plan.append((b,'',0,0,0,size,[]));overflow.append((val,size,b.get('style'),x,width));continue
                if val==b['text']:continue
                lower=[q['bbox'][1] for q in entries if q['bbox'][1]>y+2 and q['bbox'][0]<x+width and q['bbox'][2]>x]
                avail=max(y1-y,min(y1-y+10,(min(lower) if lower else pageheight-36)-y-1))
                base=b.get('style',{}).get('size',c['layout']['font_size']);minimum=min(base,max(c['layout']['min_font_size'],base*.73));size=base;kind=ts.kind(val,b.get('style'))
                while True:
                    lines=ts.wrap(val,width,size,kind);count=capacity(lines,size,kind,avail)
                    if count==len(lines) or size<=minimum:break
                    size=max(minimum,size-.25)
                prefix,rest=split_lines(val,lines[:count]);plan.append((b,prefix,x,y,width,size,lines[:count]))
                if rest:overflow.append((rest,size,b.get('style'),x,width));continuing=True
            if not plan:continue
            if any(a.type[0]==f.PDF_ANNOT_REDACT for a in p.annots() or []):raise ValueError('В исходном PDF есть неприменённые скрытия текста. Подготовьте копию без ожидающих скрытий и повторите перевод.')
            for b,*_ in plan:p.add_redact_annot(f.Rect(b['bbox']),fill=False,cross_out=False)
            p.apply_redactions(images=0,graphics=0);ts.register(p)
            for b,prefix,x,y,width,size,lines in plan:
                if lines:draw(p,prefix,x,y,width,size,b.get('style'),lines)
            if not overflow:continue
            insertion=pn+1;current=None;cursor=pageheight
            for text,size,style,x,width in overflow:
                if not policy['preserve_continuation_indents']:x,width=margin,pagewidth-2*margin
                width=min(width,pagewidth);x=max(0,min(x,pagewidth-width))
                while text:
                    if current is None:
                        current=source.new_page(pno=insertion,width=pagewidth,height=pageheight);current.set_rotation(rotation);ts.register(current);insertion+=1;added+=1;cursor=margin
                        label=policy['continuation_label'].replace('{page}',str(pn+1))
                        if label:draw(current,label,margin,margin/2,pagewidth-2*margin,c['layout']['min_font_size'],{'italic':True},None)
                    kind=ts.kind(text,style);lines=ts.wrap(text,width,size,kind) if width>0 else []
                    count=capacity(lines,size,kind,pageheight-margin-cursor) if lines else 0
                    if not count:
                        if cursor==margin:raise ValueError('Перевод не помещается на дополнительной странице. Уменьшите поля или минимальный размер шрифта.')
                        current=None;continue
                    prefix,text=split_lines(text,lines[:count]);cursor+=draw(current,prefix,x,cursor,width,size,style,lines[:count])+policy['continuation_gap']
                    if text:current=None
        page_indices={source.page_xref(n):n for n in range(len(source))}
        for row in ts.audit:row['page']=page_indices[row.pop('_xref')]
        page_map=[page_indices[xref]+1 for xref in originals]
        source.subset_fonts();source.save(output,garbage=4,deflate=True);pages=len(source)
    return {'pages':pages,'audit':ts.audit,'reflowed':False,'continuation_pages':added,'original_page_map':page_map}


EPUB_VERSION='3'

def epub_token(c):
    """Кэш готовых для чтения книг: меняется вместе с алгоритмом сборки EPUB и правилами глав."""
    return digest([EPUB_VERSION,(c.get('formats') or {}).get('chapters')])

def esc(text):return html.escape(re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]','',text))

def _distribute_html(source_html,translated):
    """Put translated words back into the original inline tags (proportional
    by word count), so cross-format translation keeps strong/em/links."""
    segments=re.split(r'(<[^>]+>)',source_html)
    text_idx=[i for i,s in enumerate(segments) if s and not s.startswith('<')]
    if not text_idx:return esc(translated)
    weights=[len(segments[i].split()) or 1 for i in text_idx];total=sum(weights)
    words=translated.split(' ');out=[];pos=0
    for k,i in enumerate(text_idx):
        take=len(words) if k==len(text_idx)-1 else max(1,round(len(words)*weights[k]/total))
        take=min(take,len(words)-pos)
        out.append(esc(' '.join(words[pos:pos+take])));pos+=take
    result=[];ti=0
    for i,s in enumerate(segments):
        if i in text_idx:result.append(out[ti]);ti+=1
        else:result.append(s)
    return ''.join(result)

def _fb2_fragment(source_html):
    """Convert our sanitized HTML fragment to FictionBook inline markup."""
    text=re.sub(r'<br\s*/?>',' ',source_html)
    text=re.sub(r'<(/?)(em|strong|s|code)>',lambda m:'<'+m.group(1)+{'em':'emphasis','strong':'strong','s':'strikethrough','code':'code'}[m.group(2)]+'>',text)
    text=re.sub(r'</?(sup|sub)>','',text)
    text=re.sub(r'<a href="([^"]+)">',r'<a l:href="\1">',text)
    text=re.sub(r'<a>|</a>','',text) if '<a ' not in text else text
    return text

def heading_label(texts):
    out=''
    for line in (x.strip() for t in texts for x in t.split('\n') if x.strip()):out=line if not out else out+(' ' if out[-1] in '.:!?;–—-' else '. ')+line
    return re.sub(r'\s*\[\d+\]','',out)

def epub_sections(parts,images,title,split):
    """Части книги -> XHTML-файлы по заголовкам глав: [[название, [html]]] и оглавление [(глубина, название, файл, якорь)]."""
    files=[[title,[]]];toc=[]
    def html_of(p):
        if p[0]=='image':return f'<p><img alt="" src="images/{p[1]}{Path(images[p[1]]).suffix}"/></p>'
        if p[0]=='footnote':
            content=p[5] if len(p)>5 and p[5] else esc(p[1])
            return f'<aside epub:type="footnote" id="{esc(p[6])}"><p>{content}</p></aside>'
        if len(p)>5 and p[5]:content=p[5]
        else:
            content=esc(p[1])
            if p[2].get('bold'):content='<strong>'+content+'</strong>'
            elif p[2].get('italic'):content='<em>'+content+'</em>'
        return '<p>'+content+'</p>'
    for cid,run in itertools.groupby(parts,lambda p:p[4] if p[0]=='text' else None):
        run=list(run)
        if cid is None:files[-1][1].extend(map(html_of,run));continue
        depth=min(max(run[0][3],1),6);label=heading_label([p[1] for p in run])
        if depth<=split:
            if files[-1][1]:files.append([label,[]])
            else:files[-1][0]=label
        toc.append((depth,label,len(files)-1,f'h{cid}' if files[-1][1] else ''))
        files[-1][1].append(f'<h{depth} id="h{cid}">'+'<br/>'.join(esc(p[1]).replace('\n','<br/>') for p in run)+f'</h{depth}>')
    if not any(t[2]==0 for t in toc):toc.insert(0,(min((t[0] for t in toc),default=1),title,0,''))
    return files,toc

def toc_tree(toc,names):
    root={'kids':[]};stack=[(0,root)]
    for depth,label,index,anchor in toc:
        while stack[-1][0]>=depth:stack.pop()
        node={'label':label,'href':names[index]+('#'+anchor if anchor else ''),'kids':[]};stack[-1][1]['kids'].append(node);stack.append((depth,node))
    return root['kids']

def write_epub(output,document,parts,images,language,split):
    """EPUB 3 с оглавлением nav и toc.ncx; без глав — один раздел book.xhtml."""
    files,toc=epub_sections(parts,images,document['title'],split);names=['book.xhtml'] if len(files)==1 else [f'ch{i+1:03d}.xhtml' for i in range(len(files))]
    tree=toc_tree(toc,names);counter=[0]
    def nav(nodes):return '<ol>'+''.join('<li><a href="'+n['href']+'">'+esc(n['label'])+'</a>'+(nav(n['kids']) if n['kids'] else '')+'</li>' for n in nodes)+'</ol>'
    def ncx(nodes):
        out=''
        for n in nodes:
            counter[0]+=1;out+=f'<navPoint id="n{counter[0]}" playOrder="{counter[0]}"><navLabel><text>{esc(n["label"])}</text></navLabel><content src="{n["href"]}"/>'+ncx(n['kids'])+'</navPoint>'
        return out
    def depth(nodes):return max((1+depth(n['kids']) for n in nodes),default=0)
    uid='urn:uuid:'+str(uuid.uuid4());title=esc(document['title']);author=document.get('author') or ''
    media=lambda im:'image/jpeg' if Path(im).suffix.lower() in ('.jpg','.jpeg') else 'image/png'
    items=''.join(f'<item id="c{i}" href="{n}" media-type="application/xhtml+xml"/>' for i,n in enumerate(names))+''.join(f'<item id="im{i}" href="images/{i}{Path(im).suffix}" media-type="{media(im)}"/>' for i,im in enumerate(images))
    style='<style>body{line-height:1.5}img{max-width:100%}p{margin:0 0 1em}h1,h2,h3,h4,h5,h6{line-height:1.3}</style>'
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('mimetype','application/epub+zip',compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml','<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr('OEBPS/content.opf',f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">{uid}</dc:identifier><dc:title>{title}</dc:title>'+(f'<dc:creator>{esc(author)}</dc:creator>' if author else '')+f'<dc:language>{language}</dc:language><meta property="dcterms:modified">{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}</meta></metadata><manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>{items}</manifest><spine toc="ncx">'+''.join(f'<itemref idref="c{i}"/>' for i in range(len(files)))+'</spine></package>')
        for (label,body),name in zip(files,names):
            z.writestr('OEBPS/'+name,'<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>'+esc(label)+'</title>'+style+'</head><body>'+''.join(body)+'</body></html>')
        z.writestr('OEBPS/nav.xhtml','<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>'+title+'</title></head><body><nav epub:type="toc">'+nav(tree)+'</nav></body></html>')
        z.writestr('OEBPS/toc.ncx',f'<?xml version="1.0" encoding="UTF-8"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head><meta name="dtb:uid" content="{uid}"/><meta name="dtb:depth" content="{depth(tree)}"/><meta name="dtb:totalPageNumber" content="0"/><meta name="dtb:maxPageNumber" content="0"/></head><docTitle><text>{title}</text></docTitle><navMap>'+ncx(tree)+'</navMap></ncx>')
        for i,im in enumerate(images):z.write(im,f'OEBPS/images/{i}{Path(im).suffix}')


def export(document,translations,mode,fmt,output,c):
    language=c['translation']['source' if mode=='convert' else 'target']
    output=Path(output);report={'format':fmt,'mode':mode,'warnings':list(document.get('warnings',[]))}
    if fmt==document['format'] and fmt in ('docx','epub','fb2'):
        native_export(document,translations,mode,output,language if mode=='full' else None);report['native']=True
    elif fmt=='pdf':
        if mode=='convert' and Path(document['path']).suffix.lower()=='.pdf':
            shutil.copyfile(document['path'],output)
            with f.open(output) as existing:result={'pages':len(existing),'audit':[]}
        elif document.get('page_sizes') and mode=='full':result=layout_pdf(document,translations,output,c)
        else:result=flow_pdf(document,translations,mode,output,c)
        audit=result.pop('audit',[])
        with f.open(output) as checked:
            if any(r['rect'][0]<-.1 or r['rect'][1]<-.1 or r['rect'][2]>checked[r['page']].cropbox.width+.1 or r['rect'][3]>checked[r['page']].cropbox.height+.1 for r in audit):raise ValueError('Проверка вёрстки обнаружила выход за страницу.')
        report.update(result)
        if result.get('reflowed'):report['warnings'].append('Перевод не поместился при минимальном размере шрифта: добавлены страницы и перестроены текстовые блоки.')
        if result.get('continuation_pages'):report['warnings'].append(c['ui']['copy']['warning_pdf_continuations'].replace('{pages}',str(result['continuation_pages'])))
        if result.get('oversized_blocks_reflowed'):report['warnings'].append('Длинные блоки разделены между дополнительными страницами; крупные иллюстрации сохранены с подгонкой размера.')
    elif fmt=='txt':
        parts=[]
        for b in document['blocks']:
            if not b['text']:continue
            val=translations.get(str(b['id']),b['text']);parts.append(b['text']+'\n'+bracket(val) if mode=='bilingual' and val!=b['text'] else val)
        output.write_text('\n\n'.join(parts),encoding='utf-8');report['warnings'].append('TXT содержит только текст; изображения и оформление в этом формате не сохраняются.')
    elif fmt=='docx':
        from docx import Document
        from docx.shared import Pt,Inches
        doc=Document();doc.core_properties.title=document['title'];doc.core_properties.author=document.get('author','')
        for b in document['blocks']:
            if b.get('kind')=='image':doc.add_picture(b['image'],width=Inches(5.5));continue
            val=translations.get(str(b['id']),b['text']);style=b.get('style',{})
            texts=[b['text'],bracket(val)] if mode=='bilingual' and val!=b['text'] else [val]
            for text in texts:
                p=doc.add_paragraph();r=p.add_run(text);r.bold=style.get('bold',False);r.italic=style.get('italic',False);r.font.size=Pt(style.get('size',c['layout']['font_size']))
        for im in document.get('extra_images',[]):doc.add_picture(im,width=Inches(5.5))
        doc.save(output)
    elif fmt in ('epub','fb2'):
        from lxml import etree as E
        parts=[];images=[];chapters=(c.get('formats') or {}).get('chapters') or {};split=chapters.get('split_level',0) if chapters.get('enabled') else 0
        for b in document['blocks']:
            if b.get('kind')=='image':images.append(b['image']);parts.append(('image',len(images)-1));continue
            val=translations.get(str(b['id']),b['text']);style=b.get('style',{})
            markup=b.get('html')
            if b.get('footnote'):
                fhtml=markup if val==b['text'] else (_distribute_html(markup,val) if markup else None)
                parts.append(('footnote',val,style,None,None,fhtml,b['footnote']));continue
            if mode=='bilingual' and val!=b['text']:
                parts.append(('text',b['text'],style,b.get('heading') if split else None,b.get('chapter') if split else None,markup))
                parts.append(('text',bracket(val),style,None,b.get('chapter') if split else None))
            elif markup and val==b['text']:
                parts.append(('text',val,style,b.get('heading') if split else None,b.get('chapter') if split else None,markup))
            elif markup and val!=b['text']:
                parts.append(('text',val,style,b.get('heading') if split else None,b.get('chapter') if split else None,_distribute_html(markup,val)))
            else:
                parts.append(('text',val,style,b.get('heading') if split else None,b.get('chapter') if split else None))
        for image in document.get('extra_images',[]):images.append(image);parts.append(('image',len(images)-1))
        if fmt=='fb2':
            ns=FB;tree=E.Element('{'+ns+'}FictionBook',nsmap={None:ns,'l':'http://www.w3.org/1999/xlink'});desc=E.SubElement(tree,'{'+ns+'}description');info=E.SubElement(desc,'{'+ns+'}title-info');E.SubElement(info,'{'+ns+'}genre').text='other';E.SubElement(info,'{'+ns+'}book-title').text=document['title'];E.SubElement(info,'{'+ns+'}lang').text=language;body=E.SubElement(tree,'{'+ns+'}body');section=E.SubElement(body,'{'+ns+'}section')
            for part in parts:
                if part[0]=='image':E.SubElement(section,'{'+ns+'}image',{'{http://www.w3.org/1999/xlink}href':'#im'+str(part[1])})
                elif part[0]=='footnote':
                    fn=E.SubElement(section,'{'+ns+'}footnote',{'id':part[6]});p=E.SubElement(fn,'{'+ns+'}p')
                    if len(part)>5 and part[5]:
                        fragment=E.fromstring('<root xmlns="'+ns+'" xmlns:l="http://www.w3.org/1999/xlink">'+_fb2_fragment(part[5])+'</root>')
                        p.text=fragment.text
                        for child in fragment:p.append(child)
                    else:p.text=part[1]
                else:
                    p=E.SubElement(section,'{'+ns+'}p');style=part[2]
                    if len(part)>5 and part[5]:
                        fragment=E.fromstring('<root xmlns="'+ns+'" xmlns:l="http://www.w3.org/1999/xlink">'+_fb2_fragment(part[5])+'</root>')
                        p.text=fragment.text
                        for child in fragment:p.append(child)
                    elif style.get('bold'):strong=E.SubElement(p,'{'+ns+'}strong');strong.text=part[1]
                    elif style.get('italic'):em=E.SubElement(p,'{'+ns+'}emphasis');em.text=part[1]
                    else:p.text=part[1]
            for i,im in enumerate(images):
                import mimetypes
                E.SubElement(tree,'{'+ns+'}binary',{'id':'im'+str(i),'content-type':mimetypes.guess_type(im)[0] or 'image/png'}).text=base64.b64encode(Path(im).read_bytes()).decode()
            output.write_bytes(E.tostring(tree,encoding='UTF-8',xml_declaration=True))
        else:
            write_epub(output,document,parts,images,language,split)
    elif fmt=='djvu':
        if not tool('c44') or not tool('djvm'):raise ValueError('Не установлен DjVuLibre для экспорта DjVu.')
        with tempfile.TemporaryDirectory(prefix='djvu-export-',dir=output.parent) as directory:
            temp=Path(directory);pdf=temp/'book.pdf';export(document,translations,mode,'pdf',pdf,c);pages=[]
            with f.open(pdf) as source:
                for i,p in enumerate(source):
                    ppm=temp/f'{i}.ppm';one=temp/f'{i}.djvu';p.get_pixmap(matrix=f.Matrix(1.5,1.5)).save(ppm);subprocess.run([tool('c44'),str(ppm),str(one)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);ppm.unlink();pages.append(str(one))
                subprocess.run([tool('djvm'),'-c',str(output),*pages],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        report['warnings'].append('DjVu сохраняет вид страниц в виде изображений; текстовый слой при экспорте не создаётся.')
    else:raise ValueError('Формат экспорта не поддерживается.')
    if not output.exists() or output.stat().st_size==0:raise ValueError('Экспорт не создал документ.')
    atomic_json(output.with_suffix(output.suffix+'.report.json'),report);return report
