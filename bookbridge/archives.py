"""Общая безопасная проверка ZIP-архивов для анализа загрузок и подготовки чтения."""
import stat, urllib.parse

MAX_LIMITS={'max_entries':100000,'max_total_bytes':2147483648,'max_member_bytes':268435456,'max_compression_ratio':1000}


def validate_limits(limits):
    if not isinstance(limits,dict) or set(limits)!=set(MAX_LIMITS):raise ValueError('Проверьте параметры архива в настройках.')
    for key,maximum in MAX_LIMITS.items():
        if type(limits[key]) is not int or not 1<=limits[key]<=maximum:raise ValueError(f'Проверьте параметр «{key}» архивов: целое число от 1 до {maximum}.')
    if limits['max_member_bytes']>limits['max_total_bytes']:raise ValueError('Проверьте параметры архивов: размер файла не может превышать общий размер.')
    return dict(limits)


def entry_name(name):
    """Возвращает исходное имя записи после проверки пути."""
    if not isinstance(name,str) or not name or name.startswith('/') or '\\' in name or '//' in name:raise ValueError('Архив содержит недопустимые имена файлов.')
    decoded=urllib.parse.unquote(name)
    if any(ord(c)<32 or ord(c)==127 for c in name+decoded):raise ValueError('Архив содержит недопустимые имена файлов.')
    if decoded.startswith('/') or '\\' in decoded:raise ValueError('Архив содержит недопустимые имена файлов.')
    if any(p in ('.','..') for p in decoded.rstrip('/').split('/')):raise ValueError('Архив содержит недопустимые имена файлов.')
    if '%2f' in name.lower() or '%5c' in name.lower():raise ValueError('Архив содержит недопустимые имена файлов.')
    return name


def scan(zip_file,limits):
    """Проверяет все записи архива до распаковки; возвращает (infos, names)."""
    lim=validate_limits(limits)
    infos=zip_file.infolist()
    if not infos:raise ValueError('Файл не является корректным архивом.')
    if len(infos)>lim['max_entries']:raise ValueError('Архив слишком велик по числу файлов.')
    names=set();seen=set();total=0
    for i in infos:
        raw=entry_name(i.filename)
        canonical=urllib.parse.unquote(raw)
        if raw in seen or canonical in seen:raise ValueError('Архив содержит дублирующиеся файлы.')
        seen.update((raw,canonical));names.add(raw)
        if stat.S_ISLNK((i.external_attr>>16)&0xFFFF):raise ValueError('Архив содержит символические ссылки.')
        if raw.endswith('/'):continue
        if i.flag_bits&1:raise ValueError('Архив содержит зашифрованные файлы.')
        if i.file_size>lim['max_member_bytes']:raise ValueError('Архив содержит слишком большой файл.')
        if i.file_size and not i.compress_size:raise ValueError('Архив повреждён.')
        if i.file_size>lim['max_compression_ratio']*i.compress_size:raise ValueError('Архив подозрительно сжат.')
        total+=i.file_size
        if total>lim['max_total_bytes']:raise ValueError('Архив слишком велик в распакованном виде.')
    return infos,names


def read_member(zip_file,name,max_bytes):
    """Читает запись архива с явным ограничением размера."""
    if type(max_bytes) is not int or max_bytes<1:raise ValueError('Проверьте параметры архива в настройках.')
    with zip_file.open(name) as member:data=member.read(max_bytes+1)
    if len(data)>max_bytes:raise ValueError('Архив содержит слишком большой файл.')
    return data

