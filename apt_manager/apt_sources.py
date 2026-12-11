# coding: utf-8
"""Репозитории apt для плагина APT Manager: просмотр, включение и выключение, смена зеркала Ubuntu,
правка файлов.

Любая запись идёт одним путём (write_changes): сначала apt читает новые файлы из временной копии
каталога источников и не должен ругаться, потом старые версии уходят в бэкап, и только потом файлы
меняются. Правки затрагивают только нужные строки, остальной текст и комментарии остаются как были.
Новые сторонние репозитории с ключами плагин не добавляет намеренно.
"""
import json
import os
import re
import shutil
import tempfile
import time

import apt_core as core
from apt_i18n import _

SOURCES_LIST = '/etc/apt/sources.list'
PARTS_DIR = '/etc/apt/sources.list.d'
BACKUP_DIR = core.DATA_DIR + '/sources-backups'
FILE_RE = re.compile(r'^[A-Za-z0-9_.:+-]{1,128}\.(list|sources)$')
MAX_SIZE = 64 * 1024

LIST_RE = re.compile(r'^(?P<type>deb|deb-src)\s+(?:\[(?P<opts>[^\]]*)\]\s+)?(?P<uri>\S+)\s+(?P<suite>\S+)(?P<comps>(?:\s+\S+)*)\s*$')
URI_RE = re.compile(r'^(https?|ftp|file|cdrom|mirror(\+\w+)?|tor\+https?):\S+$')
MIRROR_URI_RE = re.compile(r'^https?://[A-Za-z0-9.-]{1,253}(:\d{1,5})?(/[A-Za-z0-9._~%/+-]*)?$')

# Зеркала Ubuntu по странам: XX.archive.ubuntu.com ведут на зеркало в этой стране
MIRROR_PRESETS = ['http://archive.ubuntu.com/ubuntu/'] + [
    'http://%s.archive.ubuntu.com/ubuntu/' % c for c in ('de', 'at', 'nl', 'fr', 'gb', 'fi', 'se', 'pl', 'lv', 'lt', 'ee', 'us')
]


class SourcesError(core.AptError):
    pass


# ---------------------------------------------------------------- файлы

def source_files():
    """Файлы, которые читает apt, и те, что лежат рядом, но apt их пропускает (.orig, .save и т. п.)."""
    files, ignored = [], []
    if os.path.exists(SOURCES_LIST):
        files.append(SOURCES_LIST)
    try:
        names = sorted(os.listdir(PARTS_DIR))
    except OSError:
        names = []
    for n in names:
        (files if FILE_RE.match(n) else ignored).append(os.path.join(PARTS_DIR, n) if FILE_RE.match(n) else n)
    return files, ignored


def resolve(path):
    """Путь из интерфейса превращаем в файл источников. Всё прочее (в том числе ../) отклоняем."""
    if path == SOURCES_LIST:
        return SOURCES_LIST
    name = os.path.basename(path or '')
    if not FILE_RE.match(name) or os.path.join(PARTS_DIR, name) != path:
        raise SourcesError(_('Недопустимый файл источников: %s', path))
    return path


def fmt_of(path):
    return 'deb822' if path.endswith('.sources') else 'list'


# ---------------------------------------------------------------- разбор

def _opts(text):
    opts = {}
    for item in (text or '').split():
        k, sep, v = item.partition('=')
        if sep:
            opts[k] = v
    return opts


def parse_list(text):
    """Однострочный формат: deb [опции] URI сюита компоненты. Строка «# deb ...» — выключенный репозиторий."""
    entries = []
    for i, raw in enumerate(text.splitlines()):
        line = raw.strip()
        enabled = True
        if line.startswith('#'):
            line = line.lstrip('#').strip()
            enabled = False
        m = LIST_RE.match(line)
        if not m or not URI_RE.match(m.group('uri')):
            continue
        opts = _opts(m.group('opts'))
        entries.append({
            'pos': i, 'enabled': enabled, 'types': [m.group('type')], 'uris': [m.group('uri')],
            'suites': [m.group('suite')], 'components': m.group('comps').split(),
            'signed_by': opts.get('signed-by', ''), 'arch': opts.get('arch', ''),
        })
    return entries


def _paragraphs(text):
    """Блоки deb822: (номер первой строки, номер последней строки) для каждого непустого блока."""
    lines = text.split('\n')
    blocks, start = [], None
    for i, line in enumerate(lines + ['']):
        if line.strip() == '':
            if start is not None:
                blocks.append((start, i - 1))
                start = None
        elif start is None:
            start = i
    return lines, blocks


def _fields(lines, a, b):
    """Поля блока: {ключ в нижнем регистре: (значение, номер строки)}; продолжения строк склеиваются."""
    fields, key = {}, None
    for i in range(a, b + 1):
        line = lines[i]
        if line.startswith('#'):
            continue
        if line[:1] in (' ', '\t') and key:
            val, at = fields[key]
            fields[key] = (val + '\n' + line.strip(), at)
            continue
        k, sep, v = line.partition(':')
        if sep and k.strip():
            key = k.strip().lower()
            fields[key] = (v.strip(), i)
    return fields


def parse_deb822(text):
    entries = []
    lines, blocks = _paragraphs(text)
    stanza = 0
    for a, b in blocks:
        f = _fields(lines, a, b)
        if 'types' not in f and 'uris' not in f:
            continue  # блок из одних комментариев
        signed = f.get('signed-by', ('', 0))[0]
        entries.append({
            'pos': stanza, 'enabled': f.get('enabled', ('yes', 0))[0].lower() not in ('no', 'false', '0'),
            'types': f.get('types', ('', 0))[0].split(), 'uris': f.get('uris', ('', 0))[0].split(),
            'suites': f.get('suites', ('', 0))[0].split(), 'components': f.get('components', ('', 0))[0].split(),
            # ключ может быть вписан прямо в файл (BEGIN PGP PUBLIC KEY BLOCK)
            'signed_by': _('ключ внутри файла') if '\n' in signed or 'BEGIN PGP' in signed else signed,
            'arch': f.get('architectures', ('', 0))[0],
        })
        stanza += 1
    return entries


def parse_file(path, text):
    return parse_deb822(text) if fmt_of(path) == 'deb822' else parse_list(text)


def _host(uri):
    m = re.match(r'^[a-z+]+://([^/:]+)', uri)
    return m.group(1).lower() if m else ''


def classify(entry):
    """official / pro / third и роль официального: archive (зеркало) или security."""
    hosts = {_host(u) for u in entry['uris']}
    if any(h == 'esm.ubuntu.com' for h in hosts):
        return 'pro', ''
    official = 'ubuntu-archive-keyring' in entry['signed_by'] or (
        hosts and all(h.endswith('.ubuntu.com') or h == 'ubuntu.com' for h in hosts))
    if official:
        security = entry['suites'] and all(s.endswith('-security') for s in entry['suites'])
        return 'ubuntu', 'security' if security else 'archive'
    return 'third', ''


def list_sources():
    files, ignored = source_files()
    result = []
    for path in files:
        text = core._read(path)
        entries = parse_file(path, text)
        for e in entries:
            e['origin'], e['role'] = classify(e)
            # без signed-by пакеты принимаются с подписью любого ключа из общего доверенного набора
            e['no_key'] = e['origin'] == 'third' and not e['signed_by']
        result.append({
            'path': path, 'format': fmt_of(path), 'entries': entries, 'size': len(text.encode('utf-8')),
            # ESM-файлы пишет команда pro и перезапишет при следующем pro refresh
            'managed': 'pro' if entries and all(e['origin'] == 'pro' for e in entries) else '',
        })
    return {'files': result, 'ignored': ignored}


# ---------------------------------------------------------------- правки текста

def toggle(path, text, pos, enable, expect_uri):
    """Включает или выключает одну запись, не трогая остальной текст."""
    entries = parse_file(path, text)
    entry = next((e for e in entries if e['pos'] == pos), None)
    if not entry or expect_uri not in entry['uris']:
        raise SourcesError(_('Файл изменился с момента загрузки списка, обновите его'))
    if entry['enabled'] == enable:
        return text
    if fmt_of(path) == 'list':
        lines = text.split('\n')
        line = lines[pos]
        if enable:
            lines[pos] = re.sub(r'^(\s*)#+\s*', r'\1', line, count=1)
        else:
            lines[pos] = re.sub(r'^(\s*)', r'\1# ', line, count=1)
        return '\n'.join(lines)
    lines, blocks = _paragraphs(text)
    real = [(a, b) for a, b in blocks if 'types' in _fields(lines, a, b) or 'uris' in _fields(lines, a, b)]
    a, b = real[pos]
    f = _fields(lines, a, b)
    if 'enabled' in f:
        lines[f['enabled'][1]] = 'Enabled: %s' % ('yes' if enable else 'no')
    elif not enable:
        lines.insert(b + 1, 'Enabled: no')
    return '\n'.join(lines)


def replace_archive_uri(path, text, new_uri):
    """Меняет адрес основного зеркала Ubuntu (не security, не ESM) во всех записях файла."""
    changed = 0
    if fmt_of(path) == 'list':
        lines = text.split('\n')
        for e in parse_list(text):
            if classify(e) == ('ubuntu', 'archive'):
                lines[e['pos']] = lines[e['pos']].replace(e['uris'][0], new_uri, 1)
                changed += 1
        return '\n'.join(lines), changed
    lines, blocks = _paragraphs(text)
    for a, b in blocks:
        f = _fields(lines, a, b)
        if 'uris' not in f:
            continue
        e = {'uris': f['uris'][0].split(), 'suites': f.get('suites', ('', 0))[0].split(),
             'signed_by': f.get('signed-by', ('', 0))[0]}
        if classify(e) == ('ubuntu', 'archive'):
            lines[f['uris'][1]] = 'URIs: ' + new_uri
            changed += 1
    return '\n'.join(lines), changed


# ---------------------------------------------------------------- проверка и запись

def validate(changes):
    """Проверяет набор правок {путь: новый текст или None для удаления} парсером самого apt
    на временной копии каталога источников. Возвращает список ошибок apt (пустой — всё в порядке)."""
    tmp = tempfile.mkdtemp(prefix='aptm-src-')
    try:
        parts = os.path.join(tmp, 'parts')
        os.makedirs(parts)
        files, __ = source_files()
        content = {p: core._read(p) for p in files}
        content.update(changes)
        main = os.path.join(tmp, 'sources.list')
        with open(main, 'w', encoding='utf-8') as fh:
            fh.write(content.get(SOURCES_LIST) or '')
        for path, text in content.items():
            if path == SOURCES_LIST or text is None:
                continue
            with open(os.path.join(parts, os.path.basename(path)), 'w', encoding='utf-8') as fh:
                fh.write(text)
        code, out, err = core.run(['apt-get', '-o', 'Dir::Etc::SourceList=' + main,
                                   '-o', 'Dir::Etc::SourceParts=' + parts, '-o', 'Debug::NoLocking=1',
                                   'indextargets', '--format', '$(URI)'], timeout=60)
        errors = []
        for line in (err + '\n' + out).splitlines():
            if line.startswith('E: ') and line not in errors:
                errors.append(line[3:].replace(parts + '/', PARTS_DIR + '/').replace(main, SOURCES_LIST))
        if code != 0 and not errors:
            errors.append(_('apt не смог прочитать источники (код %d)', code))
        return errors
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _check_text(text):
    if not isinstance(text, str):
        raise SourcesError(_('Пустой текст'))
    text = text.replace('\r\n', '\n')
    if len(text.encode('utf-8')) > MAX_SIZE:
        raise SourcesError(_('Файл больше %d КБ', MAX_SIZE // 1024))
    if '\0' in text:
        raise SourcesError(_('В тексте есть нулевые байты'))
    return text if text.endswith('\n') or not text else text + '\n'


TRUSTED_KEY_RE = re.compile(r'^/etc/apt/trusted\.gpg\.d/[A-Za-z0-9_.:+-]{1,128}\.(gpg|asc)$')


def write_changes(changes, reason, remove_keys=(), restore_keys=None):
    """Проверка → бэкап → атомарная запись.

    changes: {путь источника: текст или None (удалить файл)}.
    remove_keys: файлы ключей из /etc/apt/trusted.gpg.d, которые убрать из общего набора.
    restore_keys: {путь ключа: содержимое} — вернуть ключи при откате.
    """
    changes = {resolve(p): (None if t is None else _check_text(t)) for p, t in changes.items()}
    # файлы, которые и так в нужном состоянии, не трогаем: повторное «Сохранить» с тем же
    # текстом иначе плодит в истории правки, которые ничего не меняли
    changes = {p: t for p, t in changes.items()
               if not (os.path.exists(p) and t is not None and core._read(p) == t)
               and not (t is None and not os.path.exists(p))}
    restore_keys = restore_keys or {}
    if not changes and not remove_keys and not restore_keys:
        return None
    for k in list(remove_keys) + list(restore_keys):
        if not TRUSTED_KEY_RE.match(k):
            raise SourcesError(_('Недопустимый файл ключа: %s', k))
    errors = validate(changes)
    if errors:
        raise SourcesError(_('apt не примет такие источники: %s', '; '.join(errors[:3])))
    busy = core.apt_busy()
    if busy:
        raise SourcesError(_('%s. Подождите, пока он закончит.', busy['text']))
    backup_id = time.strftime('%Y%m%d-%H%M%S') + '-' + os.urandom(2).hex()
    bdir = os.path.join(BACKUP_DIR, backup_id)
    os.makedirs(bdir, mode=0o700)
    # время с долями секунды: две правки в одну секунду иначе путаются местами в истории
    meta = {'id': backup_id, 'reason': reason, 'time': time.time(), 'files': {}, 'keys': {}}
    for path in changes:
        existed = os.path.exists(path)
        meta['files'][path] = existed
        if existed:
            shutil.copy2(path, os.path.join(bdir, os.path.basename(path)))
    # ключи храним в отдельной папке: имя ключа может совпасть с именем файла источников
    for path in list(remove_keys) + list(restore_keys):
        existed = os.path.exists(path)
        meta['keys'][path] = existed
        if existed:
            os.makedirs(os.path.join(bdir, 'keys'), exist_ok=True)
            shutil.copy2(path, os.path.join(bdir, 'keys', os.path.basename(path)))
    core._write_json(os.path.join(bdir, 'meta.json'), meta)
    for path, data in restore_keys.items():
        if data is None:
            if os.path.exists(path):
                os.remove(path)
            continue
        with open(path + '.aptm-tmp', 'wb') as fh:
            fh.write(data)
        os.chmod(path + '.aptm-tmp', 0o644)
        os.replace(path + '.aptm-tmp', path)
    for path in remove_keys:
        if os.path.exists(path):
            os.remove(path)
    for path, text in changes.items():
        if text is None:
            if os.path.exists(path):
                os.remove(path)
            continue
        tmp = path + '.aptm-tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    _cleanup_backups()
    return backup_id


def _cleanup_backups(keep=50):
    for meta in list_backups(limit=10000)[keep:]:
        shutil.rmtree(os.path.join(BACKUP_DIR, meta['id']), ignore_errors=True)


def list_backups(limit=30):
    """Последние правки, новые сверху. Порядок по времени из meta.json: в id точность до секунды."""
    try:
        ids = os.listdir(BACKUP_DIR)
    except OSError:
        return []
    out = []
    for b in ids:
        try:
            meta = json.loads(core._read(os.path.join(BACKUP_DIR, b, 'meta.json'), '{}') or '{}')
        except ValueError:
            continue
        if meta:
            out.append(meta)
    out.sort(key=lambda m: m.get('time', 0), reverse=True)
    return out[:limit]


def restore_backup(backup_id):
    """Возвращает файлы из бэкапа. Сам откат тоже идёт через write_changes, то есть с проверкой и бэкапом."""
    if not re.match(r'^\d{8}-\d{6}-[0-9a-f]{4}$', backup_id or ''):
        raise SourcesError(_('Неверный id бэкапа'))
    bdir = os.path.join(BACKUP_DIR, backup_id)
    try:
        meta = json.loads(core._read(os.path.join(bdir, 'meta.json'), '{}') or '{}')
    except ValueError:
        meta = {}
    if not meta:
        raise SourcesError(_('Бэкап не найден'))
    changes = {}
    for path, existed in meta['files'].items():
        changes[path] = core._read(os.path.join(bdir, os.path.basename(path))) if existed else None
    keys = {}
    for path, existed in (meta.get('keys') or {}).items():
        if existed:
            with open(os.path.join(bdir, 'keys', os.path.basename(path)), 'rb') as fh:
                keys[path] = fh.read()
        else:
            keys[path] = None
    return write_changes(changes, _('Откат к состоянию до: %s', meta.get('reason', backup_id)), restore_keys=keys)


# ---------------------------------------------------------------- зеркала

def current_archive():
    """Адреса основного зеркала Ubuntu и сюита для теста (codename-updates)."""
    uris, suite = [], None
    for f in list_sources()['files']:
        for e in f['entries']:
            if e['enabled'] and e['origin'] == 'ubuntu' and e['role'] == 'archive':
                uris += [u for u in e['uris'] if u not in uris]
                suite = suite or next((s for s in e['suites'] if s.endswith('-updates')), None) \
                    or (e['suites'][0] if e['suites'] else None)
    return uris, suite


def normalize_mirror(uri):
    uri = (uri or '').strip()
    if not MIRROR_URI_RE.match(uri):
        raise SourcesError(_('Адрес зеркала: http(s)://хост/путь/, без пробелов и параметров'))
    return uri if uri.endswith('/') else uri + '/'


def test_mirror(uri, suite, timeout=10):
    """Скачивает InRelease: доступность, время ответа и насколько свежие у зеркала списки."""
    import urllib.request
    from email.utils import parsedate_to_datetime
    url = normalize_mirror(uri) + 'dists/%s/InRelease' % suite
    started = time.time()
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'aapanel-apt-manager'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(2 * 1024 * 1024)
    except Exception as e:  # сеть, DNS, 404, TLS — всё это «зеркало не годится»
        return {'uri': uri, 'ok': False, 'error': str(e)[:200]}
    took = time.time() - started
    date = None
    m = re.search(rb'^Date:\s*(.+)$', body, re.M)
    if m:
        try:
            date = int(parsedate_to_datetime(m.group(1).decode('ascii', 'replace').strip()).timestamp())
        except (TypeError, ValueError):
            date = None
    return {'uri': uri, 'ok': True, 'ms': int(took * 1000), 'kb': len(body) // 1024,
            'date': date, 'age_hours': round((time.time() - date) / 3600, 1) if date else None}


def set_mirror(new_uri):
    new_uri = normalize_mirror(new_uri)
    changes, total = {}, 0
    for f in list_sources()['files']:
        if not any(e['origin'] == 'ubuntu' and e['role'] == 'archive' for e in f['entries']):
            continue
        text = core._read(f['path'])
        new_text, n = replace_archive_uri(f['path'], text, new_uri)
        if n and new_text != text:
            changes[f['path']] = new_text
            total += n
    if not changes:
        raise SourcesError(_('Не нашёл записей основного зеркала Ubuntu, менять нечего'))
    return write_changes(changes, _('Зеркало Ubuntu → %s', new_uri)), total
