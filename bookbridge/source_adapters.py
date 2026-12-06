"""Source adapters. Contract: list() -> [{path,size,mtime}], fetch(path) -> local file, local_path(path) -> path or None, browse(path) -> {folders,books,more}."""
import base64,email.utils,hashlib,io,ipaddress,os,posixpath,re,socket,stat,tempfile,urllib.parse
from pathlib import Path
from .documents import parse
from .settings import RemoteError,file_sha256,request


class SourceError(ValueError):
    """Message for the person: Russian text from config, never a secret."""


def say(c,key,**values):return SourceError(c['messages'][key].format(**values))


def relative(c,path):
    """Stored paths are POSIX and relative; anything else never reaches a file system or a server."""
    if not isinstance(path,str) or not path or '\\' in path or any(p in ('','.','..') for p in path.split('/')):raise say(c,'outside')
    return path


class Adapter:
    def __init__(self,fields,secret,c,spool):
        self.fields=fields;self.secret=secret;self.c=c;self.spool=spool;self.complete=True
    def __enter__(self):return self
    def __exit__(self,*error):self.close()
    def close(self):pass
    def title(self):return self.fields.get('host') or urllib.parse.urlsplit(self.fields.get('url','')).hostname or ''
    def local_path(self,path):return None
    def explain(self,error):return SourceError(str(error)) if isinstance(error,(SourceError,RemoteError)) else say(self.c,'unavailable')

    def rows(self,folder):
        """Entries a person may see: hidden and impossible names never leave the adapter."""
        skip=tuple(self.c['skip_prefixes'])
        return sorted(r for r in self.children(folder) if not r[0].startswith(skip) and '/' not in r[0] and '\\' not in r[0])
    def is_book(self,row):return not row[1] and posixpath.splitext(row[0])[1].lower().lstrip('.') in self.c['formats']
    def count(self,folder=''):return sum(map(self.is_book,self.rows(folder)))

    def list(self):
        """Bounded walk. Links are never followed; a partial walk is flagged so nothing is called missing."""
        self.complete=True;found=[];stack=[('',0)];visited=0
        while stack:
            folder,depth=stack.pop();visited+=1
            if visited>self.c['max_files']:self.complete=False;return found
            try:rows=self.rows(folder)
            except Exception as error:
                if not folder:raise self.explain(error) from None
                self.complete=self.complete and isinstance(error,PermissionError);continue  # a closed folder is not a broken walk
            for row in rows:
                name,is_folder,size,mtime=row;path=folder+'/'+name if folder else name
                if is_folder:
                    if depth<self.c['max_depth']:stack.append((path,depth+1))
                elif self.is_book(row):
                    if len(found)>=self.c['max_files']:self.complete=False;return found
                    found.append({'path':path,'size':size,'mtime':mtime})
        return found

    def browse(self,folder=''):
        """One step of the folder picker: subfolders and the count of books directly inside each. A closed folder is not offered."""
        rows=self.rows(folder);names=sorted((r[0] for r in rows if r[1]),key=str.casefold);limit=self.c['browse']['max_folders'];found=[]
        for name in names[:limit]:
            try:found.append({'name':name,'books':self.count(folder+'/'+name if folder else name)})
            except Exception:continue
        return {'folders':found,'books':sum(map(self.is_book,rows)),'more':len(names)>limit}

    def spool_copy(self,stream):
        """Temporary file next to the cache; the limit stops a server that sends more than it promised."""
        limit=self.c['cache_mb']*1048576;total=0;fd,name=tempfile.mkstemp(dir=self.spool,prefix='.fetch-')
        try:
            with os.fdopen(fd,'wb') as out:
                while chunk:=stream.read(1048576):
                    total+=len(chunk)
                    if total>limit:raise say(self.c,'too_large',limit=self.c['cache_mb'])
                    out.write(chunk)
        except BaseException:Path(name).unlink(missing_ok=True);raise
        return Path(name)


class Folder(Adapter):
    @classmethod
    def clean(cls,fields,secret,c):
        path=Path(os.path.expandvars(fields['path'])).expanduser()
        if not path.is_absolute():raise say(c,'folder_absolute')
        if not path.is_dir():raise say(c,'folder_unavailable',path=path)
        path=path.resolve();data=Path(c['protected']).resolve()
        if path==data or path.is_relative_to(data):raise say(c,'folder_data')
        return {'path':str(path)}
    def __init__(self,*args):
        super().__init__(*args);self.root=Path(self.fields['path']);self.protected=os.path.normcase(self.c['protected'])
    def title(self):return self.root.name or str(self.root)
    def explain(self,error):return say(self.c,'folder_unavailable',path=self.root)
    def children(self,folder):
        rows=[]
        with os.scandir(self.root/folder) as entries:
            for e in entries:
                if e.is_symlink() or e.is_junction() or os.path.normcase(e.path)==self.protected:continue
                s=e.stat(follow_symlinks=False)
                if getattr(s,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_HIDDEN:continue  # what Windows hides stays hidden, like dot names
                if e.is_dir(follow_symlinks=False):rows.append((e.name,True,0,0))
                elif e.is_file(follow_symlinks=False):rows.append((e.name,False,s.st_size,s.st_mtime))
        return rows
    def local_path(self,path):
        file=self.root.joinpath(*relative(self.c,path).split('/'))
        if not file.resolve().is_relative_to(self.root.resolve()):raise say(self.c,'outside')
        return file
    def fetch(self,path):return self.local_path(path)


class Sftp(Adapter):
    @classmethod
    def clean(cls,fields,secret,c):
        port=fields.get('port','22')
        if not re.fullmatch(r'[A-Za-z0-9.:_-]+',fields['host']) or not str(port).isdigit() or not 1<=int(port)<=65535:raise say(c,'sftp_address')
        if not secret.get('password') and not secret.get('private_key'):raise say(c,'sftp_secret')
        return {**fields,'port':str(int(port))}
    def __init__(self,*args):
        super().__init__(*args);self.root=self.fields['path'];self.client=self.transport=self.host_key=None
    def close(self):
        for part in (self.client,self.transport):
            if part:part.close()
    def __enter__(self):
        try:import paramiko
        except ImportError:raise say(self.c,'sftp_missing') from None
        f=self.fields;timeout=self.c['timeout_seconds']
        try:
            self.transport=paramiko.Transport(socket.create_connection((f['host'],int(f['port'])),timeout))
            self.transport.start_client(timeout=timeout);key=self.transport.get_remote_server_key()
            self.host_key='SHA256:'+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')
            if f.get('host_key') and f['host_key']!=self.host_key:raise say(self.c,'sftp_host_key',seen=self.host_key)
            if self.secret.get('private_key'):self.transport.auth_publickey(f['username'],self.private_key(paramiko))
            else:self.transport.auth_password(f['username'],self.secret.get('password',''))
            self.client=paramiko.SFTPClient.from_transport(self.transport);self.client.get_channel().settimeout(timeout)
            return self
        except SourceError:self.close();raise
        except paramiko.AuthenticationException:self.close();raise say(self.c,'sftp_auth') from None
        except (OSError,EOFError,paramiko.SSHException):self.close();raise say(self.c,'sftp_connect',host=f['host']) from None
    def private_key(self,paramiko):
        for kind in (paramiko.Ed25519Key,paramiko.ECDSAKey,paramiko.RSAKey):
            try:return kind.from_private_key(io.StringIO(self.secret['private_key']),password=self.secret.get('password') or None)
            except paramiko.PasswordRequiredException:raise say(self.c,'sftp_key_phrase') from None
            except paramiko.SSHException:continue
        raise say(self.c,'sftp_key')
    def explain(self,error):return error if isinstance(error,SourceError) else say(self.c,'sftp_folder',path=self.root)
    def children(self,folder):
        rows=[]
        for a in self.client.listdir_attr(posixpath.join(self.root,folder)):
            if stat.S_ISDIR(a.st_mode):rows.append((a.filename,True,0,0))
            elif stat.S_ISREG(a.st_mode):rows.append((a.filename,False,a.st_size,float(a.st_mtime or 0)))
        return rows
    def fetch(self,path):
        try:
            with self.client.open(posixpath.join(self.root,relative(self.c,path)),'rb') as stream:
                stream.prefetch();return self.spool_copy(stream)
        except OSError:raise say(self.c,'sftp_connect',host=self.fields['host']) from None


class WebDav(Adapter):
    @classmethod
    def clean(cls,fields,secret,c):
        url=urllib.parse.urlsplit(fields['url'])
        if url.scheme not in ('http','https') or not url.hostname or url.username or url.query or url.fragment:raise say(c,'webdav_address')
        if url.scheme=='http' and fields.get('username'):
            try:loopback=ipaddress.ip_address(url.hostname).is_loopback
            except ValueError:loopback=url.hostname=='localhost'
            if not loopback:raise say(c,'webdav_plain')
        return {**fields,'url':url._replace(path=urllib.parse.quote(urllib.parse.unquote(url.path))).geturl().rstrip('/')+'/'}
    def __init__(self,*args):
        super().__init__(*args);self.base=self.fields['url'];user=self.fields.get('username')
        self.headers={'Authorization':'Basic '+base64.b64encode((user+':'+self.secret.get('password','')).encode()).decode()} if user else {}
    def url(self,path):return self.base+urllib.parse.quote(path)
    def children(self,folder):
        target=self.url(folder).rstrip('/')+'/';limit=self.c['max_listing_mb']*1048576
        with request(target,headers={**self.headers,'Depth':'1'},method='PROPFIND',stream=True,timeout=self.c['timeout_seconds']) as r:body=r.read(limit+1)
        if len(body)>limit:raise say(self.c,'webdav_listing')
        tree=parse(body)
        where=urllib.parse.urlsplit(target);parent=urllib.parse.unquote(where.path);rows=[]
        for item in tree.iter('{DAV:}response'):
            href=urllib.parse.urlsplit(item.findtext('{DAV:}href') or '');path=urllib.parse.unquote(href.path).rstrip('/')
            if href.netloc not in ('',where.netloc) or posixpath.dirname(path).rstrip('/')+'/'!=parent:continue  # the folder itself or a foreign entry
            value=lambda tag:next((n.text for n in item.iter('{DAV:}'+tag) if n.text),'')
            try:mtime=email.utils.parsedate_to_datetime(value('getlastmodified')).timestamp()
            except (TypeError,ValueError):mtime=0.0
            rows.append((posixpath.basename(path),next(item.iter('{DAV:}collection'),None) is not None,int(value('getcontentlength') or 0),mtime))
        return rows
    def fetch(self,path):
        try:
            with request(self.url(relative(self.c,path)),headers=self.headers,stream=True,timeout=self.c['timeout_seconds']) as r:return self.spool_copy(r)
        except RemoteError as error:raise SourceError(str(error)) from None


class GoogleDoc(Adapter):
    """Link-shared export. The export has no change date, so mtime is derived from the received bytes."""
    PATTERN=re.compile(r'/document/d/([A-Za-z0-9_-]+)')
    @classmethod
    def clean(cls,fields,secret,c):
        match=cls.PATTERN.search(urllib.parse.urlsplit(fields['url']).path)
        if urllib.parse.urlsplit(fields['url']).hostname!='docs.google.com' or not match:raise say(c,'gdoc_address')
        if fields.get('format') not in c['formats']:raise say(c,'gdoc_address')
        return {'url':'https://docs.google.com/document/d/'+match.group(1)+'/edit','format':fields['format']}
    def __init__(self,*args):
        super().__init__(*args);self.id=self.PATTERN.search(self.fields['url']).group(1);self.path=self.id+'.'+self.fields['format'];self.ready=None;self.name=None
    def title(self):return Path(self.name).stem if self.name else self.c['messages']['gdoc_title']
    def close(self):
        if self.ready:self.ready.unlink(missing_ok=True);self.ready=None
    def download(self):
        url=self.c['gdoc_export_url'].format(id=self.id,format=self.fields['format'])
        try:
            with request(url,stream=True,timeout=self.c['timeout_seconds']) as r:
                if 'text/html' in r.headers.get('Content-Type',''):raise say(self.c,'gdoc_private')  # sign-in page instead of a file
                extended=re.search(r"filename\*=UTF-8''([^;\s]+)",r.headers.get('Content-Disposition',''),re.I)  # the plain filename may be transliterated
                name=urllib.parse.unquote(extended.group(1)) if extended else r.headers.get_filename()
                self.name=Path(name).name if name and name.lower().endswith('.'+self.fields['format']) else None
                return self.spool_copy(r)
        except RemoteError as error:raise say(self.c,'gdoc_private') if error.status in (401,403,404) else SourceError(str(error)) from None
    def list(self):
        self.complete=True;self.close();self.ready=self.download()
        return [{'path':self.path,'size':self.ready.stat().st_size,'mtime':float(int(file_sha256(self.ready)[:12],16)),**({'name':self.name} if self.name else {})}]
    def fetch(self,path):
        if relative(self.c,path)!=self.path:raise say(self.c,'outside')
        file,self.ready=self.ready,None
        return file or self.download()


ADAPTERS={'folder':Folder,'sftp':Sftp,'webdav':WebDav,'gdoc':GoogleDoc}
