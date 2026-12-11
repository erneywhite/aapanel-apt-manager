# coding: utf-8
"""Ключи репозиториев для плагина APT Manager.

Репозиторий без signed-by принимает подпись любым ключом из общего набора (/etc/apt/trusted.gpg.d),
а ключ из общего набора действует для всех таких репозиториев. Модуль умеет:
- узнать, каким ключом подписан репозиторий, по уже скачанной подписи (без сети);
- привязать этот ключ к репозиторию: копия в /etc/apt/keyrings и signed-by в записи;
- убрать ключ из общего набора, если ни один репозиторий без signed-by им больше не подписан.

Новых ключей модуль не добавляет никогда, только сужает доверие к тем, что уже есть.
Ключи, которые поставил системный пакет (ubuntu-keyring и т. п.), не трогает.
"""
import os
import re
import shutil
import subprocess
import tempfile

import apt_core as core
import apt_sources as src
from apt_i18n import _

TRUSTED_DIR = '/etc/apt/trusted.gpg.d'
TRUSTED_FILE = '/etc/apt/trusted.gpg'
KEYRINGS_DIR = '/etc/apt/keyrings'
LISTS_DIR = '/var/lib/apt/lists'
KEYFILE_RE = re.compile(r'^[A-Za-z0-9_.:+-]{1,128}\.(gpg|asc)$')

ISSUER_FPR_RE = re.compile(r'issuer fpr v\d ([0-9A-F]{40,64})')
SIG_KEYID_RE = re.compile(r'^:signature packet: algo \d+, keyid ([0-9A-F]{16})', re.M)


class KeysError(core.AptError):
    pass


def gpg_available():
    return bool(shutil.which('gpg'))


def _gpg(args):
    """gpg с временной домашней папкой: связку ключей root не трогаем и ничего в неё не пишем."""
    home = tempfile.mkdtemp(prefix='aptm-gpg-')
    try:
        p = subprocess.run(['gpg', '--homedir', home, '--batch', '--no-autostart'] + args,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        return p.returncode, p.stdout.decode('utf-8', 'replace'), p.stderr.decode('utf-8', 'replace')
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, '', str(e)
    finally:
        shutil.rmtree(home, ignore_errors=True)


# ---------------------------------------------------------------- разбор вывода gpg

def parse_packets(text):
    """Кем подписано: отпечатки из «issuer fpr» и короткие id для старых подписей без отпечатка."""
    return {'fprs': sorted(set(ISSUER_FPR_RE.findall(text))), 'keyids': sorted(set(SIG_KEYID_RE.findall(text)))}


def parse_keys(text):
    """gpg --show-keys --with-colons: ключи файла с отпечатками основного ключа и подключей."""
    keys, cur, pending = [], None, None
    for line in text.splitlines():
        f = line.split(':')
        if f[0] == 'pub':
            cur = {'fpr': '', 'fprs': [], 'uid': '', 'keyid': f[4] if len(f) > 4 else ''}
            keys.append(cur)
            pending = 'pub'
        elif f[0] == 'sub' and cur:
            pending = 'sub'
        elif f[0] == 'fpr' and cur and len(f) > 9:
            cur['fprs'].append(f[9])
            if pending == 'pub' and not cur['fpr']:
                cur['fpr'] = f[9]
            pending = None
        elif f[0] == 'uid' and cur and not cur['uid'] and len(f) > 9:
            cur['uid'] = f[9].replace('\\x3a', ':')
    return keys


def key_signs(key, signers):
    if not signers:
        return False
    if any(fp in signers['fprs'] for fp in key['fprs']):
        return True
    return any(fp[-16:] in signers['keyids'] for fp in key['fprs'])


# ---------------------------------------------------------------- где лежат подписи и ключи

def lists_prefix(uri, suite):
    """Как apt называет скачанные файлы репозитория в /var/lib/apt/lists (URItoFileName)."""
    u = re.sub(r'^[a-z0-9+]+://', '', uri)
    u = re.sub(r'^[^@/]*@', '', u).rstrip('/')
    return u.replace('/', '_') + '_dists_' + suite.replace('/', '_') + '_'


def extract_signature(inrelease_text):
    m = re.search(r'-----BEGIN PGP SIGNATURE-----.*?-----END PGP SIGNATURE-----', inrelease_text, re.S)
    return m.group(0) if m else ''


def repo_signers(entry):
    """Ключи, которыми подписан репозиторий, по последнему скачанному InRelease или Release.gpg.
    None — подписи на диске нет (apt update для него ещё не скачивал списки)."""
    for uri in entry['uris']:
        for suite in entry['suites']:
            if suite.endswith('/'):
                continue  # плоский репозиторий: имена файлов другие, такие не разбираем
            prefix = os.path.join(LISTS_DIR, lists_prefix(uri, suite))
            sig_file, tmp = None, None
            if os.path.exists(prefix + 'InRelease'):
                sig = extract_signature(core._read(prefix + 'InRelease'))
                if sig:
                    fd, tmp = tempfile.mkstemp(suffix='.asc')
                    with os.fdopen(fd, 'w') as fh:
                        fh.write(sig)
                    sig_file = tmp
            elif os.path.exists(prefix + 'Release.gpg'):
                sig_file = prefix + 'Release.gpg'
            if not sig_file:
                continue
            try:
                __, out, err = _gpg(['--list-packets', sig_file])
            finally:
                if tmp:
                    os.remove(tmp)
            signers = parse_packets(out + '\n' + err)
            if signers['fprs'] or signers['keyids']:
                return signers
    return None


def key_files():
    files = []
    if os.path.exists(TRUSTED_FILE):
        files.append(TRUSTED_FILE)
    try:
        files += [os.path.join(TRUSTED_DIR, n) for n in sorted(os.listdir(TRUSTED_DIR)) if KEYFILE_RE.match(n)]
    except OSError:
        pass
    return files


def read_keys(path):
    __, out, __ = _gpg(['--show-keys', '--with-colons', '--with-fingerprint', '--with-subkey-fingerprints', path])
    return parse_keys(out)


def owner_package(path):
    code, out, __ = core.run(['dpkg', '-S', path], timeout=20)
    return out.split(':', 1)[0].strip() if code == 0 and out.strip() else ''


def overview():
    """Ключи общего набора: чьи, кто ими пользуется, можно ли убрать. Плюс подписи непривязанных репо."""
    unpinned = []
    for f in src.list_sources()['files']:
        for e in f['entries']:
            if e['enabled'] and not e['signed_by']:
                unpinned.append({'file': f['path'], 'pos': e['pos'], 'uri': e['uris'][0] if e['uris'] else '',
                                 'signers': repo_signers(e)})
    result = []
    for path in key_files():
        keys = read_keys(path)
        pkg = owner_package(path)
        used_by = [u['uri'] for u in unpinned if any(key_signs(k, u['signers']) for k in keys)]
        result.append({
            'path': path, 'keys': [{'fpr': k['fpr'], 'uid': k['uid']} for k in keys], 'package': pkg,
            'used_by': used_by,
            # убирать можно только своё (не из пакета), из trusted.gpg.d и если на нём ничего не держится
            'removable': not pkg and path.startswith(TRUSTED_DIR + '/') and not used_by,
        })
    return {'files': result, 'unpinned': [{'uri': u['uri'], 'found': u['signers'] is not None} for u in unpinned]}


# ---------------------------------------------------------------- привязка ключа

def add_signed_by(path, text, uri, keypath):
    """Добавляет signed-by во все записи файла с этим адресом, где его нет. Остальной текст не трогает."""
    changed = 0
    if src.fmt_of(path) == 'list':
        lines = text.split('\n')
        for e in src.parse_list(text):
            if uri not in e['uris'] or e['signed_by']:
                continue
            line = lines[e['pos']]
            if re.search(r'^(\s*#*\s*deb(?:-src)?\s+)\[', line):
                line = re.sub(r'^(\s*#*\s*deb(?:-src)?\s+\[[^\]]*?)\s*\]', r'\1 signed-by=%s]' % keypath, line, count=1)
            else:
                line = re.sub(r'^(\s*#*\s*deb(?:-src)?\s+)', r'\1[signed-by=%s] ' % keypath, line, count=1)
            lines[e['pos']] = line
            changed += 1
        return '\n'.join(lines), changed
    lines, blocks = src._paragraphs(text)
    inserts = []
    for a, b in blocks:
        f = src._fields(lines, a, b)
        if 'uris' in f and uri in f['uris'][0].split() and 'signed-by' not in f:
            inserts.append(f['uris'][1] + 1)
    for at in sorted(inserts, reverse=True):
        lines.insert(at, 'Signed-By: ' + keypath)
    return '\n'.join(lines), len(inserts)


def _entry(path, pos, uri):
    for f in src.list_sources()['files']:
        if f['path'] != path:
            continue
        for e in f['entries']:
            if e['pos'] == pos and uri in e['uris']:
                return e
    raise KeysError(_('Файл изменился с момента загрузки списка, обновите его'))


def bind_plan(path, pos, uri):
    """Что именно сделает привязка: какой ключ, откуда, куда. Ничего не меняет."""
    if not gpg_available():
        raise KeysError(_('Нужен gpg, а его на сервере нет'))
    path = src.resolve(path)
    e = _entry(path, pos, uri)
    if e['signed_by']:
        raise KeysError(_('У этой записи ключ уже указан'))
    signers = repo_signers(e)
    if not signers:
        raise KeysError(_('Подписи этого репозитория на диске нет. Нажмите «Проверить обновления», '
                        'чтобы apt скачал его списки, и попробуйте снова.'))
    for kf in key_files():
        for k in read_keys(kf):
            if key_signs(k, signers):
                target = os.path.join(KEYRINGS_DIR, os.path.basename(kf))
                if kf == TRUSTED_FILE:
                    target = os.path.join(KEYRINGS_DIR, 'aptm-%s.gpg' % k['fpr'][-16:].lower())
                return {'file': path, 'uri': uri, 'key_file': kf, 'target': target,
                        'fpr': k['fpr'], 'uid': k['uid'], 'signers': signers}
    raise KeysError(_('Ключа, которым подписан репозиторий, нет в общем наборе. Привязывать нечего: '
                    'такой репозиторий apt и так не примет.'))


def _export_key(kf, fpr, target):
    """Копия ключа для signed-by. Из файла с одним ключом копируем файл целиком, из общего
    trusted.gpg вытаскиваем только нужный ключ."""
    if kf != TRUSTED_FILE and len(read_keys(kf)) == 1:
        shutil.copyfile(kf, target)
        return
    home = tempfile.mkdtemp(prefix='aptm-gpg-')
    try:
        p = subprocess.run(['gpg', '--homedir', home, '--batch', '--no-autostart', '--no-default-keyring',
                            '--keyring', kf, '--export', fpr], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if p.returncode != 0 or not p.stdout:
            raise KeysError(_('gpg не смог выгрузить ключ: %s', p.stderr.decode('utf-8', 'replace')[-200:]))
        with open(target, 'wb') as fh:
            fh.write(p.stdout)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def bind_key(path, pos, uri):
    plan = bind_plan(path, pos, uri)
    os.makedirs(KEYRINGS_DIR, mode=0o755, exist_ok=True)
    target = plan['target']
    created = False
    if os.path.exists(target):
        # файл с таким именем уже есть: годится, только если в нём тот же ключ
        if not any(k['fpr'] == plan['fpr'] for k in read_keys(target)):
            target = os.path.join(KEYRINGS_DIR, 'aptm-%s.gpg' % plan['fpr'][-16:].lower())
            plan['target'] = target
    if not os.path.exists(target):
        _export_key(plan['key_file'], plan['fpr'], target)
        os.chmod(target, 0o644)
        created = True
    text = core._read(plan['file'])
    new, n = add_signed_by(plan['file'], text, uri, target)
    if not n:
        raise KeysError(_('Не нашёл записей без ключа с этим адресом'))
    try:
        src.write_changes({plan['file']: new}, _('Ключ %s привязан к %s', plan['uid'] or plan['fpr'][-16:], uri))
    except Exception:
        if created:
            os.remove(target)
        raise
    plan['entries'] = n
    return plan


def remove_from_trusted(keypath):
    """Убирает файл ключа из общего набора, если на нём ничего не держится. Копия идёт в историю правок."""
    info = next((f for f in overview()['files'] if f['path'] == keypath), None)
    if not info:
        raise KeysError(_('Такого файла ключей в общем наборе нет'))
    if info['package']:
        raise KeysError(_('Этот ключ поставил пакет %s, его не трогаем', info['package']))
    if info['used_by']:
        raise KeysError(_('Ключом ещё подписаны репозитории без signed-by: %s', ', '.join(info['used_by'])))
    if not info['removable']:
        raise KeysError(_('Этот файл убирать нельзя'))
    name = (info['keys'][0]['uid'] if info['keys'] else '') or os.path.basename(keypath)
    return src.write_changes({}, _('Ключ «%s» убран из общего набора', name), remove_keys=[keypath])
