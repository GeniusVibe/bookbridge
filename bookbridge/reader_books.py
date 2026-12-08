"""Подготовка безопасных производных EPUB для встроенного чтения."""
from pathlib import Path
import logging, os, posixpath, stat, tempfile, threading, urllib.parse, zipfile
from lxml import etree as E
from . import jobs
from .library import location_formats,page_formats
from .archives import scan as scan_archive, entry_name as _entry_name, read_member, validate_limits
from .documents import extract,parse
from .exporters import export,epub_token
from .settings import DATA, config, digest, file_sha256 as _sha256, format_names, replace_file

VERSION='8'  # 8: converted books carry footnote asides so in-text note links resolve
LOCK=threading.Lock()
CSP=("default-src 'none'; script-src 'none'; connect-src 'none'; img-src blob: data:; "
     "style-src 'unsafe-inline' blob:; font-src blob: data:; frame-src 'none'; object-src 'none'; "
     "form-action 'none'; base-uri 'none'")
DROP={'script','iframe','object','embed','form','input','button','base','frameset','frame','applet','foreignobject','annotation-xml','animate','set','animatemotion','animatetransform','discard'}
URL_ATTRS={'href','src','poster','background','cite','longdesc','action','data','{http://www.w3.org/1999/xlink}href'}
CONTENT={'.xhtml','.html','.htm','.svg','.xml','.opf','.ncx'}


def limits():
    return validate_limits(config().get('ui',{}).get('reader',{}).get('archive'))


def _cache_dir(base):
    base=Path(base)
    if base.is_symlink() or not str(base.resolve()).startswith((str((DATA/'files').resolve())+os.sep,str((DATA/'jobs').resolve())+os.sep)):
        raise ValueError('Повреждён кэш читалки.')
    root=base/'reader'
    if root.is_symlink() or (root.exists() and not root.is_dir()):raise ValueError('Повреждён кэш читалки.')
    root.mkdir(exist_ok=True,mode=0o700)
    out=root/'epub'
    if out.is_symlink() or (out.exists() and not out.is_dir()):raise ValueError('Повреждён кэш читалки.')
    out.mkdir(exist_ok=True)
    return out


def _scan_archive(z,lim):
    infos,names=scan_archive(z,lim)
    if infos[0].filename!='mimetype' or infos[0].compress_type!=zipfile.ZIP_STORED or read_member(z,'mimetype',lim['max_member_bytes'])!=b'application/epub+zip':raise ValueError('Файл не является корректным EPUB.')
    if 'META-INF/encryption.xml' in names:raise ValueError('EPUB защищён DRM. Загрузите копию без защиты.')
    return infos,names


def _local_href(href,base,names):
    if not href or '\\' in href:raise ValueError('EPUB содержит недопустимые ссылки.')
    parts=urllib.parse.urlsplit(href)
    if parts.scheme or parts.netloc:raise ValueError('EPUB содержит внешние ссылки в описании книги.')
    path=urllib.parse.unquote(parts.path)
    if path.startswith('/'):raise ValueError('EPUB содержит недопустимые ссылки.')
    norm=posixpath.normpath(posixpath.join(base,path) if base else path)
    if norm.startswith('../') or norm=='..':raise ValueError('EPUB содержит недопустимые ссылки.')
    if norm not in names:raise ValueError('В EPUB отсутствует файл, указанный в описании книги.')
    return norm


def _url_ok(value,partpath,names,check_resources=True):
    v=(value or '').strip()
    if not v or v.startswith('#'):return True
    if v.startswith('//') or '\\' in v or v.startswith('/'):return False
    parts=urllib.parse.urlsplit(v)
    scheme=parts.scheme.lower()
    if scheme:return scheme=='data' and v.lower().startswith('data:image/')
    if parts.netloc:return False
    if not check_resources:return True
    path=urllib.parse.unquote(parts.path)
    if not path:return True
    norm=posixpath.normpath(posixpath.join(partpath,path) if partpath else path)
    if norm.startswith('../') or norm=='..' or norm.startswith('/') or norm=='':return False
    return norm in names


def _sanitize(data,inject_csp,partpath,names,check_resources=True):
    try:root=parse(data)
    except E.XMLSyntaxError:raise ValueError('Книга содержит повреждённую разметку. Чтение этого файла недоступно.') from None
    doc=root.getroottree()
    if doc.docinfo.internalDTD is not None and list(doc.docinfo.internalDTD.iterentities()):raise ValueError('Книга содержит DTD с объявлением сущностей. Чтение этого файла недоступно.')
    for n in root.iter():
        if isinstance(n,E._Entity):raise ValueError('Книга содержит сущности XML. Чтение этого файла недоступно.')
        if not isinstance(n.tag,str) and n.tag is not E.Comment and n.tag is not E.ProcessingInstruction:
            raise ValueError('Книга содержит внешние сущности. Чтение этого файла недоступно.')
    E.strip_tags(root,E.Comment,E.ProcessingInstruction)  # their text can turn into tags on its way through the HTML parser of the frame
    for n in list(root.iter()):
        if not isinstance(n.tag,str):continue
        name=E.QName(n).localname
        if name in DROP or name.lower() in DROP:
            if n.getparent() is not None:n.getparent().remove(n)
            continue
        if name.lower()=='meta' and any(a.lower()=='http-equiv' for a in n.attrib):
            if n.getparent() is not None:n.getparent().remove(n)
            continue
        for attr in list(n.attrib):
            local=attr.split('}')[-1].lower()
            if local.startswith('on') or local in ('srcdoc','srcset'):del n.attrib[attr];continue
            if attr.lower() in URL_ATTRS and not _url_ok(n.get(attr),partpath,names,check_resources):del n.attrib[attr]
    if inject_csp:
        ns=root.tag[:root.tag.index('}')+1] if isinstance(root.tag,str) and root.tag.startswith('{') else ''
        heads=[n for n in root.iter() if isinstance(n.tag,str) and E.QName(n).localname=='head']
        head=heads[0] if heads else None
        if head is None:
            head=E.Element(ns+'head');root.insert(0,head)
        head.insert(0,E.Element(ns+'meta',{'http-equiv':'Content-Security-Policy','content':CSP}))
    return E.tostring(root,xml_declaration=True,encoding='UTF-8')


def _write_sanitized(source,dest,lim):
    with zipfile.ZipFile(source) as z:
        infos,names=_scan_archive(z,lim)
        ct=parse(_sanitize(read_member(z,'META-INF/container.xml',lim['max_member_bytes']),False,'',names))
        roots=ct.xpath('//*[local-name()="rootfile"]')
        if not roots or not isinstance(roots[0].get('full-path'),str):raise ValueError('Файл не является корректным EPUB.')
        opf=_local_href(roots[0].get('full-path'),'',names)
        base=posixpath.dirname(opf)
        tree=parse(_sanitize(read_member(z,opf,lim['max_member_bytes']),False,base,names,check_resources=False))
        manifest={i.get('id'):_local_href(i.get('href') or '',base,names) for i in tree.xpath('//*[local-name()="manifest"]/*[local-name()="item"]')}
        refs=tree.xpath('//*[local-name()="spine"]/*[local-name()="itemref"]/@idref')
        if not manifest or any(ref not in manifest for ref in refs):raise ValueError('В EPUB отсутствует глава из оглавления.')
        with zipfile.ZipFile(dest,'w') as out:
            out.writestr(infos[0],b'application/epub+zip',compress_type=zipfile.ZIP_STORED)
            for i in infos:
                if i.filename=='mimetype' or i.filename.endswith('/'):continue
                data=read_member(z,i.filename,lim['max_member_bytes'])
                if len(data)>lim['max_member_bytes']:raise ValueError('EPUB содержит слишком большой файл.')
                if i.file_size>lim['max_member_bytes'] or (i.file_size>lim['max_compression_ratio']*max(1,i.compress_size) and i.compress_size):raise ValueError('EPUB содержит недопустимо большие файлы.')
                suffix=posixpath.splitext(i.filename)[1].lower()
                if suffix in CONTENT:
                    partpath=posixpath.dirname(i.filename)
                    data=_sanitize(data,suffix in ('.xhtml','.html','.htm'),partpath,names)
                out.writestr(i,data)


def _prepare_source(identity):
    directory=jobs.source_directory(identity)
    meta=jobs.getfile(identity)
    if meta.get('state')!='ready':raise ValueError('Документ ещё не обработан.')
    doc=jobs.document(identity)
    fmt=meta.get('format')
    if fmt not in location_formats():raise ValueError('Чтение доступно для '+format_names(location_formats(),'и')+'; для '+format_names(page_formats(),'и')+' сначала выполните преобразование в EPUB.')
    path=Path(doc['path'])
    if path.parent!=directory and not (directory/jobs.LINK_FILE).is_file() or path.is_symlink() or not path.is_file():raise ValueError('Файл не найден.')
    return directory,path,doc


def _prepare_output(identity):
    job=jobs.getjob(identity)
    if job.get('state')!='done':raise ValueError('Задание ещё не завершено.')
    if job.get('format') not in location_formats():raise ValueError('Чтение доступно для '+format_names(location_formats(),'и')+'.')
    directory=jobs.job_dir(identity)
    if directory.is_symlink() or directory.resolve().parent!=(DATA/'jobs').resolve():raise ValueError('Результат задания не найден.')
    name=job.get('output')
    if not isinstance(name,str) or not name or Path(name).name!=name:raise ValueError('Результат задания не найден.')
    path=directory/name
    if path.is_symlink() or not path.is_file():raise ValueError('Результат задания не найден.')
    return directory,path,None


def _cached(cache,key):
    final=cache/(key+'.epub')
    if final.exists() and not final.is_symlink() and final.parent==cache and final.is_file():return final
    return None


def prepare(identity,kind='source'):
    """Возвращает pathlib.Path на безопасный производный EPUB; оригинал не изменяется."""
    if kind not in ('source','output'):raise ValueError('Неизвестный тип файла для чтения.')
    with LOCK:
        try:
            lim=limits()
            directory,path,doc=(_prepare_source if kind=='source' else _prepare_output)(identity)
            if path.stat().st_size>lim['max_total_bytes']:raise ValueError('Файл книги слишком велик для выбранных параметров архива.')
            cache=_cache_dir(directory)
            sha=_sha256(path)
            key=digest([sha,lim,VERSION,*([config()['translation']['source'],epub_token(config())] if path.suffix.lower()!='.epub' else [None])])
            existing=_cached(cache,key)
            if existing is not None:return existing
            fd,tmp=tempfile.mkstemp(dir=cache,suffix='.epub');os.close(fd)
            built=None
            try:
                if path.suffix.lower()=='.epub':
                    _write_sanitized(path,tmp,lim)
                else:
                    work=cache/'parsed'
                    if work.is_symlink() or (work.exists() and not work.is_dir()):raise ValueError('Повреждён кэш читалки.')
                    doc=extract(path,work,jobs.given_name(identity,path) if kind=='source' else None)
                    built=tmp+'.built'
                    export(doc,{},'convert','epub',Path(built),config())
                    _write_sanitized(built,tmp,lim)
                if _sha256(path)!=sha:raise ValueError('Файл изменился во время подготовки. Повторите попытку.')
                final=cache/(key+'.epub')
                replace_file(tmp,final)
            finally:
                for leftover in [tmp]+([built] if built else []):
                    if leftover and os.path.lexists(leftover) and Path(leftover).parent==cache:os.unlink(leftover)
                for junk in cache.glob(Path(built if built else tmp).name+'.report.json'):
                    try:junk.unlink()
                    except OSError:pass
            return cache/(key+'.epub')
        except Exception as e:
            if not isinstance(e,ValueError):logging.warning('Reader prepare failed (%s)',type(e).__name__)
            raise



def footnotes(path):
    """Footnote index of a prepared EPUB: [{id, text, href}] in spine order."""
    out=[]
    with zipfile.ZipFile(path) as z:
        container=parse(z.read('META-INF/container.xml'))
        opf=container.xpath('//*[local-name()="rootfile"]')[0].get('full-path')
        base=Path(opf).parent
        tree=parse(z.read(opf))
        manifest={n.get('id'):n.get('href') for n in tree.xpath('//*[local-name()="manifest"]/*')}
        for item in tree.xpath('//*[local-name()="spine"]/*[local-name()="itemref"]'):
            href=manifest.get(item.get('idref'))
            if not href:continue
            name=str(base/href)
            if name not in z.namelist():continue
            doc=parse(z.read(name))
            for aside in doc.xpath('//*[local-name()="aside"]'):
                kinds=(aside.get('{http://www.idpf.org/2007/ops}type') or '').split()
                if 'footnote' not in kinds and 'endnote' not in kinds:continue
                fid=aside.get('id')
                if not fid:continue
                text=' '.join(''.join(aside.itertext()).split())[:400]
                out.append({'id':fid,'text':text,'href':f'{href}#{fid}'})
                if len(out)>=500:return out
    return out
