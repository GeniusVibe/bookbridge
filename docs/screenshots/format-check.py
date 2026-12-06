"""Real translation (Argos, offline) of the first blocks of each sample; compare structure of original vs output; prove originals untouched."""
import copy,hashlib,json,re,sys,tempfile,time,zipfile
from collections import Counter
from pathlib import Path
sys.path.insert(0,'.')
import pymupdf
from bookbridge.documents import extract
from bookbridge.exporters import export
from bookbridge.providers import translate
from bookbridge.settings import config

S=Path('samples/classics');N=int(sys.argv[1]) if len(sys.argv)>1 else 12
BOOKS=[('alice-illustrated.en.epub','en','ru'),('war-and-peace.en.epub','en','ru'),('captains-daughter.ru.fb2','ru','en'),
       ('captains-daughter.ru.converted.docx','ru','en'),('alice.en.converted.pdf','en','ru'),('alice.en.txt','en','ru')]
TAGS=r'<(h[1-6]|p|em|i|strong|b|img|image|a|table|li|blockquote|sup|title|emphasis|section|epigraph|poem|w:p|w:b|w:i|w:drawing|w:tbl|w:pStyle|w:hyperlink)[\s>/]'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def shape(p):
    p=Path(p);k=p.suffix.lower()
    if k in('.epub','.docx'):
        with zipfile.ZipFile(p) as z:
            text=''.join(z.read(n).decode('utf-8','ignore') for n in z.namelist() if re.search(r'\.(x?html?|xml)$',n) and 'document' in n or n.endswith(('.xhtml','.html','.htm')))
            media=sum(1 for n in z.namelist() if re.search(r'\.(png|jpe?g|gif|svg|webp)$',n,re.I))
        c=Counter(t for t in re.findall(TAGS,text));c['media_files']=media;return dict(c)
    if k=='.fb2':return dict(Counter(re.findall(TAGS,p.read_text('utf-8','ignore'))))
    if k=='.pdf':
        with pymupdf.open(p) as d:return {'pages':len(d),'images':sum(len(pg.get_images()) for pg in d),'sizes':len({(round(pg.rect.width),round(pg.rect.height)) for pg in d})}
    t=p.read_text('utf-8','ignore');return {'lines':t.count('\n'),'blank_lines':t.count('\n\n')}
rows=[]
for name,src,tgt in BOOKS:
    path=S/name;before=sha(path);c=copy.deepcopy(config());c['translation'].update(provider='offline',source=src,target=tgt)
    with tempfile.TemporaryDirectory() as tmp:
        t0=time.time();doc=extract(path,Path(tmp)/'work',name);ext=time.time()-t0
        blocks=[b for b in doc['blocks'] if (b.get('text') or '').strip() and len(b['text'])>3][:N]
        t0=time.time();out=translate([b['text'] for b in blocks],c);tr=time.time()-t0
        tr_map={str(b['id']):o for b,o in zip(blocks,out)}
        fmt=doc['format'] if doc['format'] in('epub','docx','fb2','pdf','txt') else 'pdf'
        target=Path(tmp)/('out.'+fmt);t0=time.time();rep=export(doc,tr_map,'full',fmt,target,c);ex=time.time()-t0
        a,b=shape(path),shape(target)
        body=target.read_bytes()
        if fmt in('epub','docx'):
            with zipfile.ZipFile(target) as z:body=''.join(z.read(n).decode('utf-8','ignore') for n in z.namelist() if n.endswith(('.xhtml','.html','.htm','.xml')))
        elif fmt=='pdf':
            with pymupdf.open(target) as d:body=''.join(pg.get_text() for pg in d)
        else:body=body.decode('utf-8','ignore')
        norm=lambda s:re.sub(r'\s+',' ',re.sub(r'<[^>]+>','',s))
        found=sum(1 for o in out if norm(o)[:25] and norm(o)[:25] in norm(body))
        diff={k:(a.get(k,0),b.get(k,0)) for k in sorted(set(a)|set(b)) if a.get(k,0)!=b.get(k,0)}
        rows.append({'book':name,'pair':f'{src}->{tgt}','format':fmt,'blocks_total':len(doc['blocks']),'translated':len(blocks),'translation_in_output':found,
                     'original_unchanged':before==sha(path),'structure_diff':diff,'structure_original':a,'warnings':rep.get('warnings',[])[:3],
                     'sample':[blocks[1]['text'][:80],out[1][:80]] if len(blocks)>1 else None,'seconds':{'extract':round(ext,1),'translate':round(tr,1),'export':round(ex,1)}})
        print(json.dumps(rows[-1],ensure_ascii=False),flush=True)
Path(sys.argv[2] if len(sys.argv)>2 else 'format-check.json').write_text(json.dumps(rows,ensure_ascii=False,indent=1),encoding='utf-8')
