"""Explicit, version-pinned trusted Python extensions discovered by PyPA entry points."""
import ctypes
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from importlib import metadata
from .settings import ROOT, config

GROUP = 'bookbridge.plugins'
RUN_LOCK = threading.Lock()
OUTPUT_LIMIT = 65536
ERROR_TAIL = 2048  # bytes of a failed worker's stderr kept in the log


def validate(c):
    opts = c.get('plugins', {})
    if type(opts.get('api_version')) is not int or opts['api_version'] != 1 or type(opts.get('timeout')) not in (int, float) or not 1 <= opts['timeout'] <= 30:
        raise ValueError('Проверьте API и время работы расширений.')
    ids = set()
    for row in opts.get('catalog', []):
        if type(row.get('enabled')) is not bool or type(row.get('trusted_native')) is not bool or not isinstance(row.get('options', {}), dict):
            raise ValueError('Проверьте переключатели и параметры расширения.')
        if not re.fullmatch(r'[a-zA-Z0-9_.-]+', row.get('id', '')) or row['id'] in ids:
            raise ValueError('Идентификаторы расширений должны быть уникальными.')
        ids.add(row['id'])
        for key in ('entry_point', 'distribution', 'version'):
            if not isinstance(row.get(key), str) or not re.fullmatch(r'[a-zA-Z0-9_.+-]+', row[key]):
                raise ValueError('Проверьте пакет и версию расширения.')
        if row.get('enabled') and row.get('trusted_native') is not True:
            raise ValueError('Нативное расширение требует явного доверия к установленному пакету.')


def entry(row):
    normalize = lambda name: re.sub(r'[-_.]+', '-', name).lower()
    matches = [ep for ep in metadata.entry_points(group=GROUP) if ep.name == row['entry_point']]
    if len(matches) != 1:
        raise ValueError('Расширение не установлено или его имя неоднозначно.')
    ep = matches[0]
    if normalize(ep.dist.metadata['Name']) != normalize(row['distribution']) or ep.dist.version != row['version']:
        raise ValueError('Версия или поставщик расширения не совпадает с конфигурацией.')
    return ep


def catalog(c=None):
    c = c or config()
    result = []
    for row in c['plugins']['catalog']:
        try:
            entry(row)
            installed, message = True, 'Установлено; версия пакета проверена.'
        except ValueError as error:
            installed, message = False, str(error)
        result.append({**row, 'installed': installed, 'message': message})
    return result


def _group(proc):
    """Windows counterpart of a POSIX process group, so descendants stop with the worker."""
    if os.name != 'nt':
        return None
    kernel = ctypes.WinDLL('kernel32')
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    if not job or not kernel.AssignProcessToJobObject(job, ctypes.c_void_p(int(proc._handle))):
        return None
    return kernel, job


def _stop(proc, group):
    if os.name != 'nt':
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif group:
        kernel, job = group
        kernel.TerminateJobObject(job, 1)
        kernel.CloseHandle(job)
    else:
        proc.kill()


def _environment():
    env = {'PATH': os.defpath, 'LANG': 'en_US.UTF-8'}
    if os.name == 'nt':
        env['SYSTEMROOT'] = os.environ.get('SYSTEMROOT', r'C:\Windows')
    return env


def _execute(payload, directory, timeout):
    # Bounds the trusted worker; this is not an OS sandbox.
    # -I ignores PYTHON* variables, so UTF-8 mode is a flag: a Windows code page must not break non-Latin results.
    command = [sys.executable, '-I', '-X', 'utf8', str(ROOT / 'bookbridge' / 'plugin_worker.py')]
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryFile() as stdin, tempfile.TemporaryFile() as errors:
        stdin.write(json.dumps(payload).encode('utf-8'))
        stdin.seek(0)
        proc = subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE,
                                stderr=errors, cwd=directory, env=_environment(),
                                start_new_session=True)
        group = _group(proc)
        output = bytearray()
        # Windows cannot select() on pipes, so one bounded reader thread serves every platform.
        finished = threading.Event()

        def read():
            try:
                while len(output) <= OUTPUT_LIMIT:
                    chunk = proc.stdout.read1(OUTPUT_LIMIT + 1 - len(output))
                    if not chunk:
                        break
                    output.extend(chunk)
            except (OSError, ValueError):
                pass
            finished.set()

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            if not finished.wait(max(0, deadline - time.monotonic())):
                raise subprocess.TimeoutExpired(command, timeout)
            if len(output) > OUTPUT_LIMIT:
                raise ValueError('Расширение завершилось с ошибкой или вернуло слишком большой ответ.')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                raise subprocess.TimeoutExpired(command, timeout) from None
            if proc.returncode:
                # The worker's own error stays in the local log: a failure on one computer is then diagnosable.
                errors.seek(max(0, errors.seek(0, 2) - ERROR_TAIL))
                logging.warning('Plugin worker exited with %s: %s %s', proc.returncode, bytes(output[:ERROR_TAIL]).decode('utf-8', 'replace').strip(), errors.read().decode('utf-8', 'replace').strip())
            return proc.returncode, bytes(output)
        finally:
            _stop(proc, group)
            proc.wait()
            reader.join(1)
            proc.stdout.close()


def run(identity, text, language):
    c = config()
    row = next((row for row in c['plugins']['catalog'] if row['id'] == identity), None)
    if not row or not row['enabled']:
        raise ValueError('Расширение отключено или не найдено.')
    if row.get('trusted_native') is not True:
        raise ValueError('Пакету не разрешено нативное исполнение.')
    if not isinstance(text, str) or not text.strip() or len(text) > c['ui']['quick_translation']['max_chars']:
        raise ValueError('Введите короткий текст в поле быстрого перевода.')
    if not isinstance(language, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{1,15}', language):
        raise ValueError('Проверьте код языка.')
    entry(row)  # Metadata only; the web server never imports extension code.
    if not RUN_LOCK.acquire(blocking=False):
        raise ValueError('Дождитесь завершения проверки другого расширения.')
    started = time.monotonic()
    try:
        payload = {key: row[key] for key in ('entry_point', 'distribution', 'version')}
        payload.update(text=text, language=language, options=row.get('options',{}))
        with tempfile.TemporaryDirectory(prefix='bookbridge-plugin-') as directory:
            returncode, stdout = _execute(payload, directory, c['plugins']['timeout'])
        if returncode or len(stdout) > OUTPUT_LIMIT:
            raise ValueError('Расширение завершилось с ошибкой или вернуло слишком большой ответ.')
        value = json.loads(stdout.decode('utf-8'))
        if not isinstance(value, dict) or not value:
            raise ValueError('Расширение вернуло пустой или неверный результат.')
        return {'id': identity, 'result': value, 'seconds': round(time.monotonic() - started, 3)}
    except subprocess.TimeoutExpired:
        logging.warning('Plugin timed out (id=%s)', identity)
        raise ValueError('Истекло время работы расширения. Основной сервис продолжает работу.') from None
    except (ValueError, OSError) as error:
        logging.warning('Plugin failed (id=%s, type=%s)', identity, type(error).__name__)
        safe = isinstance(error, ValueError) and not isinstance(error, (json.JSONDecodeError, UnicodeDecodeError))
        raise ValueError(str(error) if safe else 'Не удалось получить корректный ответ расширения.') from None
    finally:
        RUN_LOCK.release()
