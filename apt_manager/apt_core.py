# coding: utf-8
"""Работа с apt для плагина APT Manager: разбор вывода, проверки, фоновые задачи.

Модуль не зависит от aaPanel, поэтому его можно тестировать отдельно (tests/).
Все команды запускаются списком аргументов, без shell: имена пакетов из
интерфейса проходят проверку PKG_RE и только потом попадают в apt.
"""
import json
import os
import re
import secrets
import shlex
import subprocess
import time

from apt_i18n import _

DATA_DIR = '/www/server/panel/data/apt_manager'
JOBS_DIR = DATA_DIR + '/jobs'
UNIT_PREFIX = 'apt-manager-'

# Имя пакета Debian плюс необязательная архитектура (libc6:i386)
PKG_RE = re.compile(r'^[a-z0-9][a-z0-9+.\-]{0,127}(:[a-z0-9]+)?$')
SEARCH_RE = re.compile(r'^[a-zA-Z0-9+.\- ]{2,64}$')
SERVICE_RE = re.compile(r'^[a-zA-Z0-9@._:\-]{1,128}\.service$')

APT_ENV = {
    'DEBIAN_FRONTEND': 'noninteractive',
    # needrestart только перечисляет службы, сам ничего не перезапускает
    'NEEDRESTART_MODE': 'l',
    'LC_ALL': 'C.UTF-8',
    'LANG': 'C.UTF-8',
}

APT_OPTS = [
    '-o', 'APT::Color=0',
    '-o', 'Dpkg::Progress-Fancy=0',
    '-o', 'Dpkg::Use-Pty=0',
    '-o', 'DPkg::Lock::Timeout=120',
    # Изменённые конфиги не трогаем: оставляем свои, новые версии apt кладёт рядом как .dpkg-dist
    '-o', 'Dpkg::Options::=--force-confdef',
    '-o', 'Dpkg::Options::=--force-confold',
]

SIM_OPTS = ['-s', '-o', 'Debug::NoLocking=1', '-o', 'APT::Color=0']

# Новые установки этих пакетов конфликтуют с тем, что собирает и запускает aaPanel
# (порты 80/443/3306, свои пути и init-скрипты). Обновлять уже установленные можно.
PANEL_CONFLICT_RE = re.compile(
    r'^(nginx|nginx-.+|libnginx-mod-.+|apache2|apache2-.+|libapache2-mod-.+|'
    r'mysql-server.*|mysql-client.*|mariadb-.+|php[0-9.]*|php[0-9.]*-.+|'
    r'redis-server|pure-ftpd.*|proftpd.*|vsftpd)$'
)

# Удаление этих пакетов может оставить сервер без доступа или без загрузки
CRITICAL_PACKAGES = {
    'openssh-server', 'openssh-sftp-server', 'sudo', 'apt', 'dpkg', 'systemd',
    'systemd-sysv', 'libc6', 'bash', 'coreutils', 'login', 'passwd',
    'ubuntu-minimal', 'netplan.io', 'systemd-resolved', 'ca-certificates',
}

ACTIONS = {
    'update':       'Обновление списков пакетов',
    'upgrade':      'Обновление всех пакетов',
    'upgrade_pkgs': 'Обновление выбранных пакетов',
    'install':      'Установка',
    'remove':       'Удаление',
    'purge':        'Удаление с конфигами',
    'autoremove':   'Удаление ненужных зависимостей',
    'dpkg_repair':  'Починка dpkg',
    'clean':        'Очистка кеша скачанных пакетов',
}
# Действия, после которых имеет смысл проверить autoremove и needrestart
CHANGING_ACTIONS = {'upgrade', 'upgrade_pkgs', 'install', 'remove', 'purge', 'autoremove', 'dpkg_repair'}


class AptError(Exception):
    pass


def run(cmd, timeout=120, env_extra=None):
    """Запускает команду без shell, возвращает (код, stdout, stderr)."""
    env = dict(os.environ)
    env.update(APT_ENV)
    if env_extra:
        env.update(env_extra)
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=timeout, env=env)
    except FileNotFoundError:
        return 127, '', 'command not found: ' + cmd[0]
    except subprocess.TimeoutExpired:
        return 124, '', 'timeout'
    return (p.returncode, p.stdout.decode('utf-8', 'replace'),
            p.stderr.decode('utf-8', 'replace'))


def check_packages(packages):
    """Проверяет имена пакетов. Возвращает список или бросает AptError."""
    if isinstance(packages, str):
        packages = [p for p in re.split(r'[\s,]+', packages) if p]
    if not packages:
        raise AptError(_('Не выбрано ни одного пакета'))
    if len(packages) > 200:
        raise AptError(_('Слишком много пакетов за раз'))
    bad = [p for p in packages if not PKG_RE.match(p)]
    if bad:
        raise AptError(_('Недопустимое имя пакета: %s', ', '.join(bad[:5])))
    # порядок сохраняем, дубли убираем
    return list(dict.fromkeys(packages))


# ---------------------------------------------------------------- разбор вывода

UPGRADABLE_RE = re.compile(
    r'^(?P<name>[^/\s]+)/(?P<suites>\S+)\s+(?P<new>\S+)\s+(?P<arch>\S+)'
    r'(?:\s+\[upgradable from:\s+(?P<old>[^\]]+)\])?'
)


def parse_upgradable(text):
    """Разбирает `apt list --upgradable`."""
    result = []
    for line in text.splitlines():
        m = UPGRADABLE_RE.match(line.strip())
        if not m or m.group('old') is None:
            continue
        suites = m.group('suites').split(',')
        result.append({
            'name': m.group('name'),
            'new': m.group('new'),
            'old': m.group('old').strip(),
            'arch': m.group('arch'),
            'suites': suites,
            'security': any(s.endswith('-security') for s in suites),
        })
    return result


SECTION_RE = re.compile(r'^The following (?P<what>.+?):\s*$')


def parse_sections(text):
    """Разбирает блоки apt вида «The following packages ...:» и пакеты под ними."""
    sections = {}
    current = None
    for line in text.splitlines():
        m = SECTION_RE.match(line)
        if m:
            current = m.group('what')
            sections[current] = []
            continue
        if current and line.startswith('  '):
            sections[current].extend(line.split())
        else:
            current = None
    return sections


def section(sections, *needles):
    """Ищет блок, в заголовке которого есть все подстроки (apt меняет формулировки между версиями)."""
    for title, pkgs in sections.items():
        if all(n in title for n in needles):
            return pkgs
    return []


INST_RE = re.compile(r'^Inst (?P<name>\S+)(?: \[(?P<old>[^\]]+)\])? \((?P<new>\S+)(?: (?P<src>[^\[\)]*?))?(?: \[(?P<arch>[^\]]+)\])?\)')
REMV_RE = re.compile(r'^(?P<op>Remv|Purg) (?P<name>\S+)(?: \[(?P<ver>[^\]]+)\])?')
SIZE_DL_RE = re.compile(r'^Need to get (?P<size>[\d.,]+ [kMG]?B)')
SIZE_DISK_RE = re.compile(r'^After this operation, (?P<size>[\d.,]+ [kMG]?B) (?P<dir>of additional disk space will be used|disk space will be freed)')
SUMMARY_RE = re.compile(r'^(?P<up>\d+) upgraded, (?P<new>\d+) newly installed, (?P<rm>\d+) to remove and (?P<held>\d+) not upgraded')


def parse_simulation(text):
    """Разбирает `apt-get -s ...`: что поставится, обновится и удалится."""
    res = {'install': [], 'upgrade': [], 'remove': [], 'purge': [],
           'download': None, 'disk': None, 'disk_freed': False,
           'not_upgraded': 0, 'errors': []}
    for line in text.splitlines():
        m = INST_RE.match(line)
        if m:
            item = {'name': m.group('name'), 'new': m.group('new'),
                    'old': m.group('old'), 'source': (m.group('src') or '').strip()}
            res['upgrade' if m.group('old') else 'install'].append(item)
            continue
        m = REMV_RE.match(line)
        if m:
            res['purge' if m.group('op') == 'Purg' else 'remove'].append(
                {'name': m.group('name'), 'old': m.group('ver')})
            continue
        m = SIZE_DL_RE.match(line)
        if m:
            res['download'] = m.group('size')
            continue
        m = SIZE_DISK_RE.match(line)
        if m:
            res['disk'] = m.group('size')
            res['disk_freed'] = 'freed' in m.group('dir')
            continue
        m = SUMMARY_RE.match(line)
        if m:
            res['not_upgraded'] = int(m.group('held'))
            continue
        if line.startswith('E: '):
            res['errors'].append(line[3:])
    sec = parse_sections(text)
    res['kept_back'] = section(sec, 'kept back')
    res['phasing'] = section(sec, 'phasing')
    res['no_longer_required'] = section(sec, 'no longer required')
    return res


def parse_needrestart(text):
    """Разбирает `needrestart -b`: службы на перезапуск и состояние ядра."""
    services, kernel = [], None
    for line in text.splitlines():
        if line.startswith('NEEDRESTART-SVC:'):
            services.append(line.split(':', 1)[1].strip())
        elif line.startswith('NEEDRESTART-KSTA:'):
            # 1 = ядро актуально, 2 = ABI-совместимое обновление, 3 = нужна перезагрузка
            try:
                kernel = int(line.split(':', 1)[1].strip())
            except ValueError:
                pass
    return {'services': services, 'kernel_reboot': kernel is not None and kernel > 1}


def parse_policy(text):
    """Разбирает `apt-cache policy a b c`: установленная и доступная версии."""
    result, name = {}, None
    for line in text.splitlines():
        if line and not line.startswith(' ') and line.endswith(':'):
            name = line[:-1]
            result[name] = {'installed': None, 'candidate': None}
        elif name and line.strip().startswith('Installed:'):
            v = line.split(':', 1)[1].strip()
            result[name]['installed'] = None if v == '(none)' else v
        elif name and line.strip().startswith('Candidate:'):
            v = line.split(':', 1)[1].strip()
            result[name]['candidate'] = None if v == '(none)' else v
    return result


DPKG_FORMAT = '${binary:Package}\t${Version}\t${Installed-Size}\t${db:Status-Abbrev}\t${binary:Summary}\n'


def parse_dpkg_list(text):
    """Разбирает dpkg-query -W -f DPKG_FORMAT.

    Второй символ статуса: i — установлен, c — остались только конфиги,
    прочие (U, F, h, W, t) — установка не доделана, это лечит dpkg --configure -a.
    """
    items = []
    for line in text.splitlines():
        parts = line.split('\t')
        if len(parts) < 5:
            continue
        name, version, size, status, summary = parts[:5]
        st = (status + '   ')[1]
        if st == 'n':
            continue
        try:
            size_kb = int(size)
        except ValueError:
            size_kb = 0
        items.append({
            'name': name,
            'installed': version if st == 'i' else None,
            'version': version,
            'size_kb': size_kb,
            'config_only': st == 'c',
            'broken': st not in ('i', 'c'),
            'desc': summary,
        })
    return items


# Конфиги берём из базы dpkg, а не из info/<пакет>.conffiles: у удалённых пакетов (rc)
# этого файла уже нет, а список конфигов в базе остаётся
CONFFILES_FORMAT = '${binary:Package}\n${Conffiles}\n'


def parse_conffiles(text):
    """Разбирает dpkg-query -f CONFFILES_FORMAT в {пакет: [пути]}.

    Строка без отступа — имя пакета, строки с отступом — его конфиги вида
    « /etc/x md5 [obsolete]»; новые dpkg могут писать флаг перед путём.
    """
    result, current = {}, None
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line.startswith(' '):
            current = line.strip()
            continue
        path = next((t for t in line.split() if t.startswith('/')), None)
        if current and path:
            result.setdefault(current, []).append(path)
    return result


def conffiles_for(names=None):
    """{пакет: [конфиги]} для указанных пакетов или для всех, одним вызовом dpkg-query."""
    cmd = ['dpkg-query', '-W', '-f', CONFFILES_FORMAT] + list(names or [])
    # на неизвестное имя dpkg-query ругается, но по остальным выводит, поэтому код не проверяем
    __, out, __ = run(cmd, timeout=60)
    return parse_conffiles(out)


NR_DIR = '/etc/needrestart'
NR_OWN_FILE = '50-apt-manager.conf'
NR_RESTART_RE = re.compile(r"^\s*\$nrconf\{restart\}\s*=\s*['\"]([ail])['\"]\s*;", re.M)


def needrestart_mode():
    """Режим перезапуска служб, который needrestart применит в хуке APT.

    needrestart читает needrestart.conf, потом conf.d/*.conf по алфавиту; последнее значение
    побеждает. Если никто его не задал, в хуке APT Ubuntu перезапускает сам ('a').
    """
    conf_d = os.path.join(NR_DIR, 'conf.d')
    files = [os.path.join(NR_DIR, 'needrestart.conf')]
    try:
        files += [os.path.join(conf_d, f) for f in sorted(os.listdir(conf_d)) if f.endswith('.conf')]
    except OSError:
        pass
    effective, source, own = 'a', None, None
    for path in files:
        found = NR_RESTART_RE.findall(_read(path))
        if found:
            effective, source = found[-1], path
            if os.path.basename(path) == NR_OWN_FILE:
                own = found[-1]
    return {
        'installed': os.path.exists('/usr/sbin/needrestart'),
        'mode': effective,
        'source': source,
        'own': own,
        # чужой файл задаёт режим позже нашего: тумблер его не перебьёт
        'overridden': bool(source and os.path.basename(source) != NR_OWN_FILE
                           and os.path.basename(source) > NR_OWN_FILE),
    }


NR_OVERRIDE_RE = re.compile(r'^\s*qr\((.*)\)\s*=>\s*([01])\s*,', re.M)
# Своё к списку needrestart: перезапуск containerd роняет контейнеры так же, как перезапуск docker
EXTRA_DEFERRED = [r'^containerd']
# Если конфиг needrestart не прочитался, хотя бы самое опасное
DEFAULT_DEFERRED = [r'^dbus', r'^docker', r'^systemd-logind', r'^user@\d+\.service',
                    r'^getty@.+\.service', r'^unattended-upgrades\.service$']


def parse_override_rc(text):
    """Регулярки из $nrconf{override_rc}, которые needrestart сам не перезапускает (=> 0).
    В Perl это qr(...); то, что встречается в стандартном конфиге, Python понимает так же."""
    patterns = []
    for m in NR_OVERRIDE_RE.finditer(text):
        if m.group(2) != '0':
            continue
        try:
            patterns.append(re.compile(m.group(1)))
        except re.error:
            continue
    return patterns


def deferred_patterns():
    conf_d = os.path.join(NR_DIR, 'conf.d')
    files = [os.path.join(NR_DIR, 'needrestart.conf')]
    try:
        files += [os.path.join(conf_d, f) for f in sorted(os.listdir(conf_d)) if f.endswith('.conf')]
    except OSError:
        pass
    patterns = []
    for path in files:
        patterns += parse_override_rc(_read(path))
    if not patterns:
        patterns = [re.compile(p) for p in DEFAULT_DEFERRED]
    return patterns + [re.compile(p) for p in EXTRA_DEFERRED]


def split_services(services, patterns=None):
    """Делит службы на те, что можно перезапустить пачкой, и те, что лучше оставить до перезагрузки."""
    patterns = deferred_patterns() if patterns is None else patterns
    safe, deferred = [], []
    for s in services:
        (deferred if any(p.search(s) for p in patterns) else safe).append(s)
    return safe, deferred


def set_needrestart_mode(auto):
    """auto=True — перезапускать службы самому ('a', как в Ubuntu по умолчанию), False — только список.

    Пишем явное значение даже для 'a': если режим задан в файле раньше нашего,
    простое удаление нашего файла вернуло бы его, а не стандартное поведение.
    """
    path = os.path.join(NR_DIR, 'conf.d', NR_OWN_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    what = ('restart services automatically' if auto
            else 'only list the services that need a restart, do not touch them')
    with open(path + '.tmp', 'w') as f:
        f.write('# Created by the APT Manager plugin (aaPanel), toggle on the Auto-updates tab.\n'
                '# After upgrades: %s.\n'
                "$nrconf{restart} = '%s';\n" % (what, 'a' if auto else 'l'))
    os.replace(path + '.tmp', path)


def parse_livepatch(text):
    """Сводка из canonical-livepatch status --format json по ядру, на котором работает сервер."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    kernels = data.get('Status') or []
    cur = next((k for k in kernels if k.get('Running')), kernels[0] if kernels else {})
    lp = cur.get('Livepatch') or {}
    fixed = data.get('Fixed-CVEs') or {}
    return {
        'kernel': cur.get('Kernel', ''),
        'state': lp.get('State', ''),
        'check_state': lp.get('CheckState', ''),
        'version': lp.get('Version', ''),
        'supported': cur.get('Supported', ''),
        'upgrade_required': cur.get('UpgradeRequiredDate', ''),
        'last_check': data.get('Last-Check', ''),
        'tier': data.get('tier', ''),
        'cves': len(fixed.get('Patched-CVEs') or []),
    }


SEARCH_LIMIT = 500


def parse_search(text, query='', limit=SEARCH_LIMIT):
    """Разбирает apt-cache search. Сначала сортирует, потом режет: apt выдаёт по алфавиту,
    и точное совпадение (tree) иначе тонет за сотней librust-*-tree-dev."""
    items = []
    for line in text.splitlines():
        name, sep, desc = line.partition(' - ')
        if sep and PKG_RE.match(name.strip()):
            items.append({'name': name.strip(), 'desc': desc.strip()})
    q = query.strip().lower()
    items.sort(key=lambda it: (it['name'] != q, not it['name'].startswith(q),
                               q not in it['name'], it['name']))
    return items[:limit], len(items)


# ---------------------------------------------------------------- проверки

def running_kernel_packages():
    rel = os.uname().release
    return {'linux-image-' + rel, 'linux-modules-' + rel, 'linux-modules-extra-' + rel,
            'linux-headers-' + rel}


def check_guards(sim, allow_panel_conflicts=False):
    """Возвращает список блокирующих причин по результату симуляции."""
    blocks = []
    if not allow_panel_conflicts:
        conflicts = [p['name'] for p in sim['install'] if PANEL_CONFLICT_RE.match(p['name'].split(':')[0])]
        if conflicts:
            blocks.append(_('Пакеты конфликтуют с программами, которые ставит aaPanel '
                            '(свои nginx, Apache, MySQL, PHP и т. п.): %s. '
                            'Ставьте их через магазин приложений панели.', ', '.join(conflicts)))
    removing = {p['name'].split(':')[0] for p in sim['remove'] + sim['purge']}
    critical = sorted(removing & (CRITICAL_PACKAGES | running_kernel_packages()))
    if critical:
        blocks.append(_('apt собирается удалить системные пакеты: %s. '
                        'Это может оставить сервер без доступа. Такое делайте вручную в консоли.',
                        ', '.join(critical)))
    return blocks


# ---------------------------------------------------------------- команды

def build_command(action, packages=None, recommends=False):
    """Собирает команду apt-get для действия. packages уже проверены check_packages."""
    packages = packages or []
    if action == 'update':
        return ['apt-get', 'update'] + APT_OPTS[:6]
    if action == 'upgrade':
        return ['apt-get', '-y'] + APT_OPTS + ['upgrade']
    if action == 'upgrade_pkgs':
        # --only-upgrade: не ставит пакет, если его нет; новые зависимости при этом подтянет
        return ['apt-get', '-y'] + APT_OPTS + ['install', '--only-upgrade'] + packages
    if action == 'install':
        rec = [] if recommends else ['--no-install-recommends']
        return ['apt-get', '-y'] + APT_OPTS + ['install'] + rec + packages
    if action == 'remove':
        return ['apt-get', '-y'] + APT_OPTS + ['remove'] + packages
    if action == 'purge':
        return ['apt-get', '-y'] + APT_OPTS + ['purge'] + packages
    if action == 'autoremove':
        return ['apt-get', '-y'] + APT_OPTS + ['autoremove']
    if action == 'clean':
        return ['apt-get', 'clean']
    if action == 'dpkg_repair':
        return ['dpkg', '--configure', '-a', '--force-confdef', '--force-confold']
    raise AptError(_('Неизвестное действие: %s', str(action)))


def build_simulation(action, packages=None, recommends=False):
    """Та же операция, но в режиме симуляции (-s). Для update, clean и dpkg_repair симуляции нет."""
    cmd = build_command(action, packages, recommends)
    if cmd[0] != 'apt-get' or action in ('update', 'clean'):
        return None
    rest = [a for a in cmd[1:] if a != '-y']
    return ['apt-get'] + SIM_OPTS + rest


def simulate(action, packages=None, recommends=False, allow_panel_conflicts=False):
    cmd = build_simulation(action, packages, recommends)
    if cmd is None:
        return None
    code, out, err = run(cmd, timeout=120)
    sim = parse_simulation(out + '\n' + err)
    if code != 0 and not sim['errors']:
        sim['errors'].append((err or out).strip().splitlines()[-1] if (err or out).strip() else _('apt-get завершился с кодом %d', code))
    sim['blocks'] = check_guards(sim, allow_panel_conflicts)
    return sim


# ---------------------------------------------------------------- состояние системы

LOCK_FILES = ['/var/lib/dpkg/lock-frontend', '/var/lib/dpkg/lock',
              '/var/lib/apt/lists/lock', '/var/cache/apt/archives/lock']
APT_PROC_NAMES = {'apt', 'apt-get', 'aptitude', 'dpkg', 'unattended-upgr', 'unattended-upgrade',
                  'packagekitd', 'apt.systemd.dai', 'http', 'gpgv', 'store'}
# Эти процессы висят постоянно и блокировку не держат
IDLE_CMD_MARKERS = ('unattended-upgrade-shutdown', 'packagekitd')


def locked_files():
    """Какие блокировки apt/dpkg сейчас заняты. dpkg и apt берут их через fcntl."""
    import fcntl
    busy = []
    for path in LOCK_FILES:
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError:
            continue
        try:
            fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.lockf(fd, fcntl.LOCK_UN)
        except OSError:
            busy.append(path)
        finally:
            os.close(fd)
    return busy


def lock_holders():
    """Какие процессы сейчас работают с apt/dpkg (по /proc, без внешних утилит)."""
    holders = []
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            with open('/proc/%s/comm' % pid) as f:
                comm = f.read().strip()
            if comm not in APT_PROC_NAMES:
                continue
            with open('/proc/%s/cmdline' % pid, 'rb') as f:
                cmdline = f.read().replace(b'\0', b' ').decode('utf-8', 'replace').strip()
        except (OSError, IOError):
            continue
        if any(m in cmdline for m in IDLE_CMD_MARKERS):
            continue
        holders.append({'pid': int(pid), 'name': comm, 'cmd': cmdline[:200]})
    return holders


def apt_busy():
    """None, если apt свободен, иначе описание, кто его занял."""
    locks = locked_files()
    if not locks:
        return None
    holders = lock_holders()
    who = '; '.join('%s (pid %d)' % (h['name'], h['pid']) for h in holders[:3]) or _('неизвестный процесс')
    return {'locks': locks, 'holders': holders, 'text': _('apt занят: %s', who)}


def reboot_required():
    if not os.path.exists('/var/run/reboot-required'):
        return None
    pkgs = []
    try:
        with open('/var/run/reboot-required.pkgs') as f:
            pkgs = sorted({l.strip() for l in f if l.strip()})
    except (OSError, IOError):
        pass
    return {'packages': pkgs}


UPDATE_STAMP = '/var/lib/apt/periodic/update-success-stamp'


def last_update_time():
    """Когда последний раз успешно обновлялись списки пакетов.

    Ubuntu трогает update-success-stamp после каждого apt-get update (15update-stamp).
    Файлы InRelease для этого не годятся: при «Hit» apt их не перезаписывает.
    """
    try:
        return int(os.path.getmtime(UPDATE_STAMP))
    except OSError:
        pass
    best = 0
    base = '/var/lib/apt/lists'
    try:
        for name in os.listdir(base):
            if name.endswith('InRelease') or name.endswith('_Release'):
                best = max(best, os.path.getmtime(os.path.join(base, name)))
    except OSError:
        return None
    return int(best) or None


# ---------------------------------------------------------------- фоновые задачи

def _job_dir(job_id):
    if not re.match(r'^\d{8}-\d{6}-[0-9a-f]{4}$', job_id or ''):
        raise AptError(_('Неверный id задачи'))
    return os.path.join(JOBS_DIR, job_id)


def _read(path, default=''):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read()
    except (OSError, IOError):
        return default


def _write_json(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def unit_active(job_id):
    code, out, __ = run(['systemctl', 'is-active', UNIT_PREFIX + job_id], timeout=10)
    return out.strip() in ('active', 'activating', 'deactivating')


def job_state(job_id):
    d = _job_dir(job_id)
    meta = json.loads(_read(os.path.join(d, 'meta.json'), '{}') or '{}')
    if not meta:
        raise AptError(_('Задача не найдена'))
    meta['title'] = _(ACTIONS.get(meta.get('action'), meta.get('title', '')))
    code = _read(os.path.join(d, 'exitcode')).strip()
    if code:
        meta['status'] = 'done' if code == '0' else 'failed'
        meta['exit_code'] = int(code) if code.lstrip('-').isdigit() else code
        meta['finished'] = int(os.path.getmtime(os.path.join(d, 'exitcode')))
    elif unit_active(job_id):
        meta['status'] = 'running'
    else:
        # служба завершилась, а код не записан: процесс убили или перезагрузили сервер
        meta['status'] = 'lost'
    return meta


def running_job():
    """Id задачи, которая выполняется сейчас, или None."""
    if not os.path.isdir(JOBS_DIR):
        return None
    for job_id in sorted(os.listdir(JOBS_DIR), reverse=True)[:5]:
        try:
            if job_state(job_id)['status'] == 'running':
                return job_id
        except (AptError, ValueError):
            continue
    return None


def start_job(action, packages=None, recommends=False):
    """Запускает действие через systemd-run, чтобы оно не зависело от процесса панели."""
    if action not in ACTIONS:
        raise AptError(_('Неизвестное действие'))
    busy = running_job()
    if busy:
        raise AptError(_('Уже выполняется другая задача (%s)', busy))
    busy = apt_busy()
    if busy:
        raise AptError(_('%s. Подождите, пока он закончит.', busy['text']))
    cmd = build_command(action, packages, recommends)

    job_id = time.strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(2)
    d = _job_dir(job_id)
    os.makedirs(d, mode=0o700)
    log = os.path.join(d, 'log')
    lines = [
        '#!/bin/bash',
        'exec >>%s 2>&1' % shlex.quote(log),
        ' '.join('export %s=%s' % (k, shlex.quote(v)) for k, v in APT_ENV.items()),
        'printf "%%s\\n" %s' % shlex.quote('$ ' + ' '.join(cmd)),
        ' '.join(shlex.quote(c) for c in cmd),
        'rc=$?',
    ]
    if action in CHANGING_ACTIONS:
        lines += [
            'apt-get -s -o Debug::NoLocking=1 -o APT::Color=0 autoremove > %s 2>&1'
            % shlex.quote(os.path.join(d, 'autoremove.txt')),
            'command -v needrestart >/dev/null && needrestart -b -r l > %s 2>&1'
            % shlex.quote(os.path.join(d, 'needrestart.txt')),
        ]
    lines += [
        'echo',
        'echo "== exit code $rc"',
        'echo $rc > %s' % shlex.quote(os.path.join(d, 'exitcode')),
    ]
    script = os.path.join(d, 'run.sh')
    with open(script, 'w') as f:
        f.write('\n'.join(lines) + '\n')

    _write_json(os.path.join(d, 'meta.json'), {
        'id': job_id, 'action': action, 'title': ACTIONS[action],
        'packages': packages or [], 'recommends': bool(recommends),
        'command': ' '.join(cmd), 'started': int(time.time()),
    })
    code, out, err = run(['systemd-run', '--unit', UNIT_PREFIX + job_id, '--collect',
                          '--description', 'APT Manager: ' + _(ACTIONS[action]),
                          '/bin/bash', script], timeout=20)
    if code != 0:
        with open(log, 'a') as f:
            f.write(_('systemd-run не запустился: %s', err or out) + '\n')
        with open(os.path.join(d, 'exitcode'), 'w') as f:
            f.write('-1\n')
        raise AptError(_('Не удалось запустить задачу: %s', (err or out).strip()))
    return job_id


def job_log(job_id, offset=0, limit=256 * 1024):
    d = _job_dir(job_id)
    path = os.path.join(d, 'log')
    try:
        with open(path, 'rb') as f:
            f.seek(max(0, int(offset)))
            chunk = f.read(limit)
    except (OSError, IOError):
        chunk = b''
    return chunk.decode('utf-8', 'replace'), int(offset) + len(chunk)


def job_results(job_id):
    """Что выяснилось после задачи: autoremove, службы на перезапуск, перезагрузка."""
    d = _job_dir(job_id)
    auto = parse_simulation(_read(os.path.join(d, 'autoremove.txt')))
    nr = parse_needrestart(_read(os.path.join(d, 'needrestart.txt')))
    __, deferred = split_services(nr['services'])
    return {
        'autoremove': [p['name'] for p in auto['remove']],
        'services': nr['services'],
        'deferred': deferred,
        'restarted': restarted_services(job_id),
        'kernel_reboot': nr['kernel_reboot'],
        'reboot': reboot_required(),
    }


RESTART_LOG = DATA_DIR + '/restarted.json'


def _load_json_dict(path):
    try:
        data = json.loads(_read(path, '{}') or '{}')
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def restarted_services(job_id):
    """{служба: время перезапуска} для этой задачи.

    Журнал перезапусков общий, а не по задачам: служба считается сделанной, если её перезапустили
    после окончания задачи, из лога любой задачи. Перезапуск до окончания не считается: обновление
    в этой задаче снова оставило службу со старыми библиотеками.
    """
    d = _job_dir(job_id)
    try:
        finished = int(os.path.getmtime(os.path.join(d, 'exitcode')))
    except OSError:
        return {}
    done = {s: t for s, t in _load_json_dict(RESTART_LOG).items() if isinstance(t, int) and t >= finished}
    # отметки версии 1.4.2 хранились в папке задачи
    for s, t in _load_json_dict(os.path.join(d, 'restarted.json')).items():
        done[s] = max(done.get(s, 0), t)
    return done


def mark_restarted(services):
    data = _load_json_dict(RESTART_LOG)
    now = int(time.time())
    for s in services:
        data[s] = now
    _write_json(RESTART_LOG, data)
    return data


APT_CACHE_DIR = '/var/cache/apt/archives'


def apt_cache_size():
    """Сколько занимают скачанные .deb в кеше apt (то, что убирает apt-get clean)."""
    total, count = 0, 0
    for d in (APT_CACHE_DIR, os.path.join(APT_CACHE_DIR, 'partial')):
        try:
            for n in os.listdir(d):
                if n.endswith('.deb'):
                    total += os.path.getsize(os.path.join(d, n))
                    count += 1
        except OSError:
            continue
    return {'bytes': total, 'files': count}


def installed_sizes(names):
    """{пакет: размер в КБ} по dpkg, чтобы показать, сколько освободит autoremove."""
    if not names:
        return {}
    __, out, __ = run(['dpkg-query', '-W', '-f', '${binary:Package}\t${Installed-Size}\n'] + list(names), timeout=30)
    sizes = {}
    for line in out.splitlines():
        name, __, size = line.partition('\t')
        try:
            sizes[name.split(':')[0]] = int(size)
        except ValueError:
            pass
    return sizes


KVER_RE = r'(\d+\.\d+\.\d+-\d+)'
HEADERS_RE = re.compile(r'^linux-headers-' + KVER_RE + r'(?:-[a-z0-9]+)?$')
KERNEL_PKG_RE = re.compile(r'^linux-(?:image(?:-unsigned)?|modules)-' + KVER_RE + r'-[a-z0-9]+$')


def kernel_version(release):
    """6.8.0-155-generic → 6.8.0-155: под этой версией живут и образ, и заголовки."""
    m = re.match(KVER_RE, release)
    return m.group(1) if m else ''


def orphan_headers(installed, running=None):
    """Заголовки ядер, для которых не установлено ни образа, ни модулей той же версии.

    Метапакеты вроде linux-headers-generic не попадают (у них нет номера версии),
    заголовки работающего ядра не попадают никогда.
    """
    running = kernel_version(running or os.uname().release)
    kernels = {KERNEL_PKG_RE.match(n).group(1) for n in installed if KERNEL_PKG_RE.match(n)}
    out = []
    for n in installed:
        m = HEADERS_RE.match(n)
        if m and m.group(1) not in kernels and m.group(1) != running:
            out.append(n)
    return sorted(out)


def list_jobs(limit=30):
    if not os.path.isdir(JOBS_DIR):
        return []
    jobs = []
    for job_id in sorted(os.listdir(JOBS_DIR), reverse=True)[:limit]:
        try:
            jobs.append(job_state(job_id))
        except (AptError, ValueError):
            continue
    return jobs


def cleanup_jobs(keep=100):
    if not os.path.isdir(JOBS_DIR):
        return
    import shutil
    for job_id in sorted(os.listdir(JOBS_DIR), reverse=True)[keep:]:
        shutil.rmtree(os.path.join(JOBS_DIR, job_id), ignore_errors=True)
