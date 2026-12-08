"""Trusted workspace plugin: existing feature routes behind the kernel security gate."""
import urllib.parse

def get(self,path,q,services):
    if path=='/auth/callback':
        if self.command=='HEAD':
            self.send_response(405);self.send_header('Allow','GET');self.send_header('Content-Length','0');self.send_header('Cache-Control','no-store');self.end_headers();return
        try:
            enabled=services.auth.callback(q)
            msg=services.config()['oauth']['messages']['connected' if enabled else 'no_plan']
            st=services.auth.status()
            return self.result(services._callback_page(msg,st.get('stage','')),content_type='text/html; charset=utf-8',cookie=True)
        except Exception as e:
            services.logging.warning('auth callback failed (%s)',type(e).__name__)
            if isinstance(e,services.auth.AuthError):
                st=services.auth.status()
                return self.result(services._callback_page(e,st.get('stage',''),st.get('http',0)),status=400,content_type='text/html; charset=utf-8',cookie=True)
            return self.result(services._callback_page(services.config()['oauth']['messages']['failed']),status=400,content_type='text/html; charset=utf-8',cookie=True)
    if path=='/':
        c=services.config();template=services.extensions.asset(services.extensions.descriptor('workspace',c)['template'])
        return self.result(services.ui.render(template.read_text(encoding='utf-8'),c),content_type='text/html; charset=utf-8',cookie=True)
    if path=='/ui-data.js':return self.result(services.ui.data_script(services.config()),content_type='text/javascript; charset=utf-8',cache=True)
    if path=='/workspace.js':return self.result(services.extensions.asset(services.extensions.descriptor('workspace')['frontend']).read_bytes(),content_type='text/javascript; charset=utf-8',cache=True)
    if path=='/theme.css':return self.result(services.design.stylesheet(services.config()),content_type='text/css; charset=utf-8',cache=True)
    if path=='/icon.svg':return self.result(services.design.icon(services.config()),content_type='image/svg+xml',cache=True)
    if path in ('/icon-180.png','/icon-192.png','/icon-512.png'):
        size=int(path[6:9]);page=services.fitz.open(stream=services.design.icon(services.config()).encode(),filetype='svg')[0]
        return self.result(page.get_pixmap(matrix=services.fitz.Matrix(size/page.rect.width,size/page.rect.height),alpha=False).tobytes('png'),content_type='image/png',cache=True)
    if path in ('/manifest.webmanifest','/sw.js'):
        pwa=services.extensions.active('pwa')
        if not pwa:raise FileNotFoundError(path)
        return pwa.get(self,path,q,services)
    if path in services.PUBLIC_ASSETS or path.startswith('/plugins/'):
        file=services.extensions.asset(path[1:]) if path in services.PUBLIC_ASSETS else services.extensions.plugin_asset(services.unquote(path));data=services.ui.stylesheet(file.read_text(encoding='utf-8'),services.config()) if file.suffix=='.css' else file.read_bytes()
        return self.result(data,content_type='text/javascript' if file.suffix=='.mjs' else services.mimetypes.guess_type(file)[0] or 'application/octet-stream',cache=True)
    if path.startswith('/reader/'):
        file=services.extensions.asset(services.unquote(path[len('/reader/'):]),'reader')
        typ='text/javascript' if file.suffix=='.mjs' else services.mimetypes.guess_type(file)[0] or 'application/octet-stream'
        data=services.ui.stylesheet(file.read_text(encoding='utf-8'),services.config()) if file.suffix=='.css' else services.ui.render(file.read_text(encoding='utf-8'),services.config()) if file.suffix=='.html' else file.read_bytes()
        return self.result(data,content_type=typ,cache=file.suffix!='.html')
    if path=='/api/state':
        c=services.config();s=services.secrets();status_config={**c,'translation':{**c['translation'],**{key:q[key] for key in ('source','target') if key in q}}}
        auth_state=services.auth.status();revision=services.config_revision(c);c['ui']['library']['cover_ink']=services.cover_ink(c)
        return self.result({'provider_status':services.providers.status(status_config),'config':c,'config_revision':revision,'sheet_config':services.ui.sheet_config(c),'jobs':services.jobs.listjobs(),'offline':services.providers.installed(),'installation':services.providers.INSTALL,'accounts':services.auth.accounts(),'active_account':s.get('chatgpt_active'),'keys':{p['id']:bool(s.get('key:'+p['id'])) for p in c['providers']},'capabilities':{'fields':services.field_rules(c),'theme_ranges':services.design.NUMBER_RANGES,'theme_fonts':list(services.design.FONTS),'djvu':bool(services.tool('ddjvu') and services.tool('djvutxt')),'djvu_export':bool(services.tool('c44') and services.tool('djvm'))},'busy':bool(services.jobs.ACTIVE),'auth_status':auth_state})
    if path=='/api/file':return self.result(services.jobs.getfile(q['id']))
    if path=='/api/job':return self.result(services.jobs.public(services.jobs.getjob(q['id'])))
    if path=='/api/preview':
        identity=q['id'];d=services.jobs.document(identity)
        page=q.get('page','0')
        if not page.isdigit():raise ValueError('Неверная страница предпросмотра.')
        page=int(page)
        size=services.config()['ui']['preview_page_size']
        if isinstance(size,bool) or not isinstance(size,int) or not 1<=size<=200:raise ValueError('Неверный размер страницы предпросмотра.')
        blocks=d['blocks'];total=len(blocks);total_pages=max(1,-(-total//size))
        if page>=total_pages:raise ValueError('Страница предпросмотра не найдена.')
        blocks=blocks[page*size:(page+1)*size]
        return self.result({'title':d['title'],'page':page,'total_pages':total_pages,'total_blocks':total,'page_size':size,'blocks':[{'id':b['id'],'text':b['text'],'kind':b.get('kind'),'bold':b.get('style',{}).get('bold',False)} for b in blocks]})
    if path=='/api/models':
        p=services.providers.provider(services.config(),q['provider']);return self.result({'models':services.providers.models(p)})
    if path=='/api/plugins':return self.result(services.extensions.catalog(services.config()))
    if path=='/api/local':return self.result(services.model_manager.snapshot())
    if path=='/api/queue':return self.result({'text':(services.ROOT/'docs'/'PLAN.md').read_text(encoding='utf-8')})
    if path=='/api/quality':
        job=services.jobs.getjob(q['id']);file=services.jobs.job_dir(job['id'])/'quality-report.json'
        if not file.exists():raise ValueError('Отчёт проверки ещё не готов.')
        return self.result(file.read_bytes(),content_type='application/json; charset=utf-8')
    if path=='/api/memory/export':return self.result({'rows':services.jobs.export_memory()})
    if path=='/api/library':
        if q.get('trash','0') not in ('0','1'):raise ValueError('Некорректный фильтр корзины.')
        data=services.library.list_books(q.get('q',''),q.get('trash','0')=='1')
        if services.extensions.is_enabled('library_results'):data['result_sync']=services.library_results.status()
        return self.result(data)
    if path=='/api/library/book':return self.result(services.library.get_book(q['id']))
    if path=='/api/reader/book':
        file=services.reader_books.prepare(q['id'],q.get('kind','source'))
        limit=services.reader_books.limits()['max_total_bytes']
        if file.stat().st_size>limit:raise ValueError('Файл книги слишком велик.')
        return self.result(file.read_bytes(),content_type='application/epub+zip')
    if path=='/api/reader/footnotes':
        file=services.reader_books.prepare(q['id'],q.get('kind','source'))
        return self.result({'footnotes':services.reader_books.footnotes(file)})
    if path=='/api/reader/annotations':return self.result(services.annotations.list_marks(q.get('id')))
    if path=='/api/reader/annotations/export':
        exported=services.annotations.export_marks(q.get('id'));return self.result(exported['data'],download=exported['filename'])
    if path=='/api/reader/bookmarks':return self.result(services.bookmarks.list_marks(q['id']))
    if path=='/api/reader/preferences':return self.result(services.reader_settings.preferences())
    if path=='/api/reader/appearance':return self.result(services.reader_settings.get_appearance())
    if path=='/api/reader/state':return self.result(services.reader_settings.get_state(q.get('kind'),q.get('id'),q.get('engine')))
    if path=='/api/reader/index':return self.result(services.reader_settings.get_index(q.get('kind'),q.get('id')))
    if path=='/api/library/cover':
        data=services.covers.thumbnail(q['id'])
        return self.result(data if data is not None else b'',200 if data is not None else 204,content_type='image/png')
    if path in ('/api/download','/api/source'):
        if path=='/api/download':
            job=services.jobs.getjob(q['id'])
            if job['state']!='done':raise ValueError('Документ ещё не готов.')
            file=services.jobs.job_dir(q['id'])/job['output']
        else:file=services.Path(services.jobs.document(q['id'])['path']) if q.get('inline')=='1' else services.jobs.original(q['id'])
        import re
        size=file.stat().st_size;begin=0;end=size-1;status=200;range_header=self.headers.get('Range')
        if range_header:
            match=re.fullmatch(r'bytes=(\d*)-(\d*)',range_header)
            if not match or not any(match.groups()):return self.result({'error':'Неверный диапазон.'},416)
            left,right=match.groups()
            if left:begin=int(left);end=min(int(right),size-1) if right else size-1
            else:begin=max(0,size-int(right))
            if begin>=size or begin>end:
                self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.send_header('Content-Length','0');self.end_headers();return
            status=206
        self.send_response(status);self.send_header('Content-Type',services.MIME.get(file.suffix.lower(),'application/octet-stream'));self.send_header('Content-Length',str(end-begin+1));self.send_header('Accept-Ranges','bytes');self.send_header('Cache-Control','no-store');self.send_header('Content-Security-Policy',"sandbox; default-src 'none'")
        if status==206:self.send_header('Content-Range',f'bytes {begin}-{end}/{size}')
        self.send_header('Content-Disposition',('inline' if q.get('inline')=='1' else 'attachment')+"; filename*=UTF-8''"+urllib.parse.quote(services.jobs.given_name(q['id'],file) if path=='/api/source' else file.name));self.send_header('X-Content-Type-Options','nosniff');self.end_headers()
        if self.command=='HEAD':return
        with open(file,'rb') as f:
            f.seek(begin);remaining=end-begin+1
            while remaining:
                chunk=f.read(min(1024*1024,remaining))
                if not chunk:break
                self.wfile.write(chunk);remaining-=len(chunk)
        return
    if path in ('/api/source-preview','/api/output-preview'):
        import pymupdf as fitz
        if path=='/api/source-preview':out=services.jobs.document(q['id'])['path']
        else:
            job=services.jobs.getjob(q['id']);out=services.jobs.job_dir(job['id'])/job.get('output','missing')
            if job['state']!='done' or out.suffix!='.pdf':raise ValueError('Предпросмотр доступен для готового PDF.')
        with fitz.open(out) as pdf:
            n=max(0,min(int(q.get('page','0')),len(pdf)-1));data=pdf[n].get_pixmap(matrix=fitz.Matrix(1.1,1.1)).tobytes('png')
        return self.result(data,content_type='image/png')
    self.result({'error':'Не найдено.'},404)

def post(self,path,q,services):
    if path=='/api/upload':
        name=services.Path(services.unquote(self.headers.get('X-Filename','document'))).name;ext=services.Path(name).suffix.lower().lstrip('.')
        if ext not in services.config()['formats']['input']:raise ValueError('Выберите '+services.format_names(services.config()['formats']['input'])+'.')
        length=int(self.headers.get('Content-Length','0'))
        if length<=0:raise ValueError('Файл пустой.')
        upload_config=services.config();services.jobs.ensure_space(length,upload_config)
        if not services.UPLOAD_LOCK.acquire(blocking=False):raise ValueError('Другая книга ещё загружается. Дождитесь завершения загрузки.')
        identity=services.uuid.uuid4().hex;directory=services.jobs.file_dir(identity);file=directory/('original.'+ext)
        created=False
        try:
            directory.mkdir(parents=True)
            created=True
            with open(file,'wb') as out:
                remaining=length
                while remaining:
                    chunk=self.rfile.read(min(1024*1024,remaining))
                    if not chunk:raise ValueError('Загрузка прервалась. Выберите файл повторно.')
                    services.jobs.ensure_space(len(chunk),upload_config)
                    out.write(chunk);remaining-=len(chunk)
                out.flush();services.os.fsync(out.fileno())
        except Exception:
            if created:services.shutil.rmtree(directory,ignore_errors=True)
            raise
        finally:services.UPLOAD_LOCK.release()
        same=services.library.known(file)
        if same:services.library.take_back(same,file);services.shutil.rmtree(directory,ignore_errors=True);return self.result({'id':same,'name':name})
        services.atomic_json(directory/'meta.json',{'id':identity,'name':name,'state':'reading'});services.threading.Thread(target=services.jobs.analyse,args=(identity,file,name),daemon=True).start();return self.result({'id':identity,'name':name})
    body=self.body()
    if path=='/api/extensions/toggle':return self.result(services.extensions.toggle(body))
    if path=='/api/config':return self.result(services.save_versioned(body,self.headers.get('If-Match')))
    if path=='/api/reader/preferences':return self.result(services.reader_settings.save_preferences(body))
    if path=='/api/reader/appearance':return self.result(services.reader_settings.save_appearance(body))
    if path=='/api/reader/state':return self.result(services.reader_settings.save_state(body))
    if path=='/api/reader/index':return self.result(services.reader_settings.save_index(body))
    if path=='/api/reader/annotations':return self.result(services.annotations.save_mark(body))
    if path=='/api/reader/annotations/remove':return self.result(services.annotations.remove_mark(body))
    if path=='/api/reader/annotations/restore':return self.result(services.annotations.restore_mark(body))
    if path=='/api/reader/bookmarks':return self.result(services.bookmarks.save_mark(body))
    if path=='/api/reader/bookmarks/remove':return self.result(services.bookmarks.remove_mark(body))
    if path=='/api/key':
        if body['provider'] not in {p['id'] for p in services.config()['providers']}:raise ValueError('Подключение не найдено.')
        services.put_secret('key:'+body['provider'],body.get('key',''));return self.result({'ok':True})
    if path=='/api/plugins/run':return self.result(services.plugins.run(body['id'],body['text'],body['language']))
    if path=='/api/probe':return self.result(services.providers.probe(body['provider'],body['source'],body['target'],body['text'],body.get('model')))
    if path=='/api/save-local':
        job=services.jobs.getjob(body['id'])
        if job['state']!='done':raise ValueError('Документ ещё не готов. Дождитесь завершения или продолжите сохранённое задание.')
        source=services.jobs.job_dir(job['id'])/job['output'];directory=services.ROOT/services.config()['app']['exports_folder'];directory.mkdir(parents=True,exist_ok=True)
        directory=directory.resolve()
        safe=lambda v:''.join(ch for ch in str(v) if ch.isalnum() or ch in ' -_').strip()[:100] or '_'
        name=safe(services.Path(job['name']).stem);mode=safe(job.get('mode',''));tgt=safe(job.get('target',''))
        target=(directory/(name+'-'+mode+'-'+tgt+'-'+job['id'][:8]+source.suffix)).resolve()
        if target.parent!=directory or not target.is_relative_to(directory):raise ValueError('Недопустимый путь сохранения.')
        services.shutil.copy2(source,target)
        return self.result({'ok':True,'path':str(target),'filename':target.name})
    if path=='/api/local/download':return self.result(services.model_manager.download(body['id']))
    if path=='/api/local/cancel':return self.result(services.model_manager.cancel_download(body['id']))
    if path=='/api/local/start':return self.result(services.model_manager.start(body['id']))
    if path=='/api/local/stop':return self.result(services.model_manager.stop())
    if path=='/api/local/runtime':return self.result(services.model_manager.install_runtime())
    if path=='/api/local/delete':return self.result(services.model_manager.delete(body['id']))
    if path=='/api/jobs':return self.result(services.jobs.create(body['file_id'],body))
    if path=='/api/cancel':services.jobs.cancel(body['id']);return self.result({'ok':True})
    if path=='/api/resume':services.jobs.start(body['id']);return self.result({'ok':True})
    if path=='/api/export-again':
        old=services.jobs.getjob(body['id']);options={**old,**body,'reuse_job':body['id']};return self.result(services.jobs.create(old['file_id'],options))
    if path=='/api/offline/install':return self.result(services.providers.install_pair(body['source'],body['target']))
    if path=='/api/auth/start':
        fresh=body.get('fresh')
        if fresh is not None and not isinstance(fresh,bool):
            raise ValueError('Параметр fresh должен быть логическим.')
        url=services.auth.begin(self.server.server_port,body.get('profile'),fresh=fresh) if fresh is not None else services.auth.begin(self.server.server_port,body.get('profile'))
        return self.result({'url':url})
    if path=='/api/auth/select':services.auth.select(body['id']);return self.result({'ok':True})
    if path=='/api/auth/signout':return self.result(services.auth.signout(body['id']))
    if path=='/api/memory/import':return self.result({'count':services.jobs.import_memory(body)})
    if path=='/api/library/add':return self.result(services.library.register(body['id']))
    if path=='/api/library/result':
        if not isinstance(body,dict) or set(body)!={'id'}:raise ValueError('Укажите готовое задание.')
        return self.result(services.library_results.register(body['id']))
    if path=='/api/library/details':
        if not isinstance(body,dict) or set(body)!={'id','title','author'}:raise ValueError('Укажите название и автора.')
        return self.result(services.library.update_details(body['id'],body['title'],body['author']))
    if path=='/api/library/trash':
        if not isinstance(body,dict) or set(body)!={'id','trashed'}:raise ValueError('Укажите книгу и состояние корзины.')
        return self.result(services.library.set_trashed(body['id'],body['trashed']))
    if path=='/api/library/progress':return self.result(services.library.set_progress(body['id'],body['progress']))
    if path=='/api/library/position':return self.result(services.library.set_position(body['id'],body['page']))
    if path=='/api/library/location':
        return self.result(services.library.save_location(body))
    self.result({'error':'Не найдено.'},404)
