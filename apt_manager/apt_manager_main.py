# coding: utf-8
# -----------------------------
# APT Manager для aaPanel: обновления, установка и удаление пакетов apt
# Author: Erney White
# -----------------------------
import json
import os
import re
import sys

PLUGIN_DIR = '/www/server/panel/plugin/apt_manager'
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)

import importlib  # noqa: E402

import apt_core as core  # noqa: E402
import apt_sources as sources  # noqa: E402
import apt_keys as keys  # noqa: E402
import apt_i18n as i18n  # noqa: E402
from apt_i18n import _  # noqa: E402

# Процесс панели живёт долго и держит модули в памяти: без reload новые версии
# после обновления плагина подхватились бы только после перезапуска панели.
i18n = importlib.reload(i18n)
core = importlib.reload(core)
sources = importlib.reload(sources)
keys = importlib.reload(keys)


def ok(data=None, msg=''):
    return {'status': True, 'msg': msg, 'data': data}


def err(msg):
    return {'status': False, 'msg': msg}


def arg(get, name, default=None):
    value = getattr(get, name, default)
    return default if value is None else value


def arg_bool(get, name):
    return str(arg(get, name, '')).lower() in ('1', 'true', 'on', 'yes')


def arg_packages(get):
    raw = arg(get, 'packages', '')
    if isinstance(raw, str) and raw.strip().startswith('['):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise core.AptError(_('Неверный список пакетов'))
    return core.check_packages(raw)


def guarded(fn):
    """Ошибки apt показываем пользователю текстом, а не трейсбеком панели."""
    def wrapper(self, get):
        try:
            return fn(self, get)
        except core.AptError as e:
            return err(str(e))
    wrapper.__name__ = fn.__name__
    return wrapper


class apt_manager_main:

    def __init__(self):
        os.makedirs(core.JOBS_DIR, mode=0o700, exist_ok=True)

    # ------------------------------------------------------------ состояние

    @guarded
    def get_status(self, get):
        return ok({
            'busy': core.apt_busy(),
            'running_job': core.running_job(),
            'reboot': core.reboot_required(),
            'last_update': core.last_update_time(),
            'kernel': os.uname().release,
            'lang': i18n.current(),
        })

    @guarded
    def get_updates(self, get):
        code, out, e = core.run(['apt', 'list', '--upgradable'], timeout=60)
        if code != 0:
            return err(_('apt list завершился с ошибкой: %s', (e or out).strip()[-300:]))
        items = core.parse_upgradable(out)
        sim = core.simulate('upgrade') or {}
        held = set(self._held())
        for it in items:
            it['held'] = it['name'] in held
        return ok({
            'packages': items,
            'kept_back': sim.get('kept_back', []),
            'phasing': sim.get('phasing', []),
            'autoremove': sim.get('no_longer_required', []),
            'last_update': core.last_update_time(),
        })

    # ------------------------------------------------------------ действия

    def _packages_for(self, action, get):
        if action in ('install', 'upgrade_pkgs', 'remove', 'purge'):
            return arg_packages(get)
        return []

    # Действие приходит в поле op: поле action занято роутером панели (/plugin?action=a)
    @guarded
    def simulate_action(self, get):
        action = arg(get, 'op', '')
        if action not in core.ACTIONS:
            return err(_('Неизвестное действие'))
        packages = self._packages_for(action, get)
        sim = core.simulate(action, packages, arg_bool(get, 'recommends'))
        if sim is None:
            return ok({'no_simulation': True, 'action': action, 'title': _(core.ACTIONS[action])})
        sim['action'] = action
        sim['title'] = _(core.ACTIONS[action])
        # Какие конфиги purge удалит, а remove оставит: показываем в окне подтверждения
        touched = [p['name'] for p in sim['purge'] + sim['remove']]
        sim['conffiles'] = core.conffiles_for(touched) if touched else {}
        return ok(sim)

    @guarded
    def run_action(self, get):
        action = arg(get, 'op', '')
        if action not in core.ACTIONS:
            return err(_('Неизвестное действие'))
        packages = self._packages_for(action, get)
        recommends = arg_bool(get, 'recommends')
        # Интерфейсу не доверяем: перед запуском повторяем симуляцию и проверки на сервере
        sim = core.simulate(action, packages, recommends)
        if sim is not None:
            if sim['errors']:
                return err(_('apt не может выполнить операцию: %s', '; '.join(sim['errors'])[:500]))
            if sim['blocks']:
                return err(' '.join(sim['blocks']))
        job_id = core.start_job(action, packages, recommends)
        core.cleanup_jobs()
        return ok({'id': job_id})

    @guarded
    def job_log(self, get):
        job_id = arg(get, 'id', '')
        try:
            offset = int(arg(get, 'offset', 0))
        except ValueError:
            offset = 0
        state = core.job_state(job_id)
        text, new_offset = core.job_log(job_id, offset)
        data = {'job': state, 'text': text, 'offset': new_offset}
        if state['status'] != 'running' and state['action'] in core.CHANGING_ACTIONS:
            data['results'] = core.job_results(job_id)
        return ok(data)

    @guarded
    def job_list(self, get):
        return ok(core.list_jobs())

    @guarded
    def restart_services(self, get):
        job_id = arg(get, 'id', '')
        raw = arg(get, 'services', '[]')
        try:
            services = json.loads(raw) if isinstance(raw, str) else list(raw)
        except ValueError:
            return err(_('Неверный список служб'))
        if not services or not isinstance(services, list) or len(services) > 100:
            return err(_('Не выбраны службы'))
        bad = [s for s in services if not isinstance(s, str) or not core.SERVICE_RE.match(s)]
        if bad:
            return err(_('Неверное имя службы: %s', ', '.join(map(str, bad[:3]))))
        # Перезапускаем только то, что needrestart назвал после этой задачи
        allowed = set(core.job_results(job_id)['services'])
        foreign = [s for s in services if s not in allowed]
        if foreign:
            return err(_('Этих служб нет в списке на перезапуск: %s', ', '.join(foreign[:3])))
        # Одним вызовом: systemd перезапускает их параллельно и ждёт все
        code, out, e = core.run(['systemctl', 'restart'] + services, timeout=180)
        results = {}
        for s in services:
            __, state, __ = core.run(['systemctl', 'is-active', s], timeout=10)
            state = state.strip()
            # oneshot-службы после перезапуска законно стоят в inactive
            results[s] = 'ok' if state in ('active', 'activating', 'inactive') else state or 'unknown'
        failed = [s for s, r in results.items() if r != 'ok']
        done = [s for s in services if s not in failed]
        if done:
            core.mark_restarted(done)
        msg = _('Перезапущено: %d', len(services) - len(failed))
        if failed:
            msg += _('. С ошибкой: %s', ', '.join(failed))
        if code != 0 and not failed:
            msg += '. systemctl: ' + (e or out).strip()[-200:]
        return ok(results, msg)

    # ------------------------------------------------------------ очистка

    @guarded
    def cleanup_status(self, get):
        """Что можно вычистить: ненужные зависимости, остатки удалённых пакетов, кеш скачанных .deb."""
        sim = core.simulate('autoremove') or {'remove': []}
        auto = [p['name'] for p in sim['remove']]
        sizes = core.installed_sizes(auto)
        __, out, __ = core.run(['dpkg-query', '-W', '-f', core.DPKG_FORMAT], timeout=60)
        pkgs = core.parse_dpkg_list(out)
        leftovers = [{'name': p['name'], 'desc': p['desc']} for p in pkgs if p['config_only']]
        sizes_all = {p['name']: p['size_kb'] for p in pkgs if p['installed']}
        headers = [{'name': n, 'size_kb': sizes_all.get(n, 0)}
                   for n in core.orphan_headers([p['name'] for p in pkgs if p['installed']])]
        conf = core.conffiles_for([p['name'] for p in leftovers]) if leftovers else {}
        for p in leftovers:
            p['conffiles'] = len(conf.get(p['name'], []))
        return ok({
            'autoremove': [{'name': n, 'size_kb': sizes.get(n.split(':')[0], 0)} for n in auto],
            'leftovers': leftovers,
            'headers': headers,
            'cache': core.apt_cache_size(),
        })

    # ------------------------------------------------------------ пакеты

    @guarded
    def search(self, get):
        query = arg(get, 'q', '').strip()
        if not core.SEARCH_RE.match(query):
            return err(_('Запрос: от 2 до 64 символов, латиница, цифры, + . -'))
        cmd = ['apt-cache', 'search']
        if arg_bool(get, 'names_only'):
            cmd.append('--names-only')
        code, out, e = core.run(cmd + query.split(), timeout=60)
        if code != 0:
            return err('apt-cache search: ' + (e or out).strip()[-300:])
        items, total = core.parse_search(out, query)
        self._annotate(items)
        return ok({'items': items, 'total': total})

    def _annotate(self, items):
        if not items:
            return
        __, out, __ = core.run(['apt-cache', 'policy'] + [it['name'] for it in items], timeout=60)
        policy = core.parse_policy(out)
        held = set(self._held())
        with_conf = core.conffiles_for([it['name'] for it in items])
        for it in items:
            p = policy.get(it['name'], {})
            it['installed'] = p.get('installed')
            it['candidate'] = p.get('candidate')
            it['held'] = it['name'] in held
            it['has_conffiles'] = it['name'] in with_conf
            it['panel_conflict'] = bool(core.PANEL_CONFLICT_RE.match(it['name']))

    # Имя пакета приходит в поле pkg: поле name занято роутером панели (name=apt_manager)
    @guarded
    def pkg_info(self, get):
        name = core.check_packages([arg(get, 'pkg', '')])[0]
        code, out, e = core.run(['apt-cache', 'show', '--no-all-versions', name], timeout=30)
        if code != 0 or not out.strip():
            return err(_('Пакет не найден: %s', name))
        info, key = {}, None
        for line in out.split('\n\n')[0].splitlines():
            if line.startswith(' ') and key:
                info[key] += '\n' + (line[1:] if line.strip() != '.' else '')
            elif ':' in line:
                key, __, value = line.partition(':')
                info[key] = value.strip()
        item = {'name': name}
        self._annotate([item])
        item.update({k: info.get(k, '') for k in (
            'Version', 'Section', 'Installed-Size', 'Depends', 'Recommends', 'Homepage')})
        item['description'] = info.get('Description') or info.get('Description-en', '')
        return ok(item)

    @guarded
    def installed_list(self, get):
        code, out, e = core.run(['dpkg-query', '-W', '-f', core.DPKG_FORMAT], timeout=60)
        if code != 0:
            return err('dpkg-query: ' + (e or out).strip()[-300:])
        items = core.parse_dpkg_list(out)
        __, manual, __ = core.run(['apt-mark', 'showmanual'], timeout=30)
        manual = set(manual.split())
        held = set(self._held())
        __, upg, __ = core.run(['apt', 'list', '--upgradable'], timeout=60)
        upgradable = {p['name']: p['new'] for p in core.parse_upgradable(upg)}
        with_conf = core.conffiles_for()
        for it in items:
            it['manual'] = it['name'] in manual
            it['held'] = it['name'] in held
            it['candidate'] = upgradable.get(it['name'], it['installed'])
            it['has_conffiles'] = it['name'] in with_conf
            it['conffiles'] = len(with_conf.get(it['name'], []))
        return ok(items)

    def _held(self):
        __, out, __ = core.run(['apt-mark', 'showhold'], timeout=30)
        return [l.strip() for l in out.splitlines() if l.strip()]

    @guarded
    def held_list(self, get):
        items = [{'name': n} for n in self._held()]
        self._annotate(items)
        return ok(items)

    def _mark(self, get, what):
        packages = arg_packages(get)
        busy = core.apt_busy()
        if busy:
            return err(busy['text'])
        code, out, e = core.run(['apt-mark', what] + packages, timeout=60)
        if code != 0:
            return err('apt-mark %s: %s' % (what, (e or out).strip()[-300:]))
        return ok(msg=out.strip())

    @guarded
    def hold(self, get):
        return self._mark(get, 'hold')

    @guarded
    def unhold(self, get):
        return self._mark(get, 'unhold')

    # ------------------------------------------------------------ репозитории
    # Файл приходит в поле file (name занято роутером панели). Все записи идут через
    # sources.write_changes: проверка парсером apt, бэкап, атомарная замена.

    def _editable(self, get):
        path = sources.resolve(arg(get, 'file', ''))
        for f in sources.list_sources()['files']:
            if f['path'] == path and f['managed'] == 'pro':
                raise core.AptError(_('Этот файл пишет команда pro и перезапишет правки. '
                                    'Выключить ESM можно командой pro disable esm-apps или esm-infra.'))
        return path

    @guarded
    def sources_list(self, get):
        data = sources.list_sources()
        data['mirror'], data['suite'] = sources.current_archive()
        data['presets'] = sources.MIRROR_PRESETS
        data['backups'] = sources.list_backups(10)
        data['keys'] = keys.overview() if keys.gpg_available() else None
        return ok(data)

    @guarded
    def key_plan(self, get):
        try:
            pos = int(arg(get, 'pos', -1))
        except ValueError:
            return err(_('Неверная позиция записи'))
        plan = keys.bind_plan(self._editable(get), pos, arg(get, 'uri', ''))
        plan.pop('signers', None)
        return ok(plan)

    @guarded
    def key_bind(self, get):
        try:
            pos = int(arg(get, 'pos', -1))
        except ValueError:
            return err(_('Неверная позиция записи'))
        plan = keys.bind_key(self._editable(get), pos, arg(get, 'uri', ''))
        return ok({'target': plan['target'], 'entries': plan['entries']},
                  _('Ключ привязан: %s. Проверьте обновления, чтобы apt перечитал источники.', plan['target']))

    @guarded
    def key_remove(self, get):
        keys.remove_from_trusted(arg(get, 'key', ''))
        return ok(msg=_('Ключ убран из общего набора, копия в истории правок'))

    @guarded
    def source_toggle(self, get):
        path = self._editable(get)
        try:
            pos = int(arg(get, 'pos', -1))
        except ValueError:
            return err(_('Неверная позиция записи'))
        enable = arg_bool(get, 'enable')
        text = core._read(path)
        new = sources.toggle(path, text, pos, enable, arg(get, 'uri', ''))
        if new == text:
            return ok(msg=_('Ничего не изменилось'))
        base = os.path.basename(path)
        sources.write_changes({path: new}, _('Включён репозиторий в %s', base) if enable
                              else _('Выключен репозиторий в %s', base))
        return ok(msg=_('Репозиторий включён. Чтобы apt увидел изменения, проверьте обновления.') if enable
                  else _('Репозиторий выключен. Чтобы apt увидел изменения, проверьте обновления.'))

    @guarded
    def source_file_get(self, get):
        path = sources.resolve(arg(get, 'file', ''))
        return ok({'path': path, 'format': sources.fmt_of(path), 'text': core._read(path)})

    @guarded
    def source_file_save(self, get):
        path = self._editable(get)
        if sources.write_changes({path: arg(get, 'text', '')}, _('Правка %s', os.path.basename(path))) is None:
            return ok(msg=_('Текст не изменился, сохранять нечего'))
        return ok(msg=_('Сохранено. Чтобы apt увидел изменения, проверьте обновления.'))

    @guarded
    def source_file_delete(self, get):
        path = self._editable(get)
        if path == sources.SOURCES_LIST:
            return err(_('Основной sources.list не удаляется, его можно только отредактировать'))
        if not os.path.exists(path):
            return err(_('Файла уже нет'))
        sources.write_changes({path: None}, _('Удалён %s', os.path.basename(path)))
        return ok(msg=_('Файл удалён, копия осталась в истории правок'))

    @guarded
    def sources_restore(self, get):
        sources.restore_backup(arg(get, 'id', ''))
        return ok(msg=_('Источники возвращены. Чтобы apt увидел изменения, проверьте обновления.'))

    @guarded
    def mirror_test(self, get):
        try:
            uris = json.loads(arg(get, 'uris', '[]'))
        except ValueError:
            return err(_('Неверный список зеркал'))
        if not isinstance(uris, list) or not uris or len(uris) > 20:
            return err(_('Нужно от 1 до 20 зеркал'))
        uris = [sources.normalize_mirror(u) for u in uris]
        __, suite = sources.current_archive()
        suite = suite or 'noble-updates'
        # зеркала проверяем параллельно: по очереди 13 штук с таймаутом 10 секунд это слишком долго
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda u: sources.test_mirror(u, suite), uris))
        return ok({'suite': suite, 'results': results})

    @guarded
    def mirror_set(self, get):
        bid, n = sources.set_mirror(arg(get, 'uri', ''))
        return ok({'backup': bid, 'changed': n},
                  _('Зеркало заменено в %d записи. Проверьте обновления, чтобы apt скачал списки с нового зеркала.', n)
                  if n == 1 else
                  _('Зеркало заменено в %d записях. Проверьте обновления, чтобы apt скачал списки с нового зеркала.', n))

    # ------------------------------------------------------------ unattended-upgrades

    @guarded
    def auto_status(self, get):
        __, enabled, __ = core.run(['systemctl', 'is-enabled', 'unattended-upgrades'], timeout=10)
        __, active, __ = core.run(['systemctl', 'is-active', 'unattended-upgrades'], timeout=10)
        __, dump, __ = core.run(['apt-config', 'dump', 'APT::Periodic'], timeout=10)
        periodic = {}
        for line in dump.splitlines():
            m = re.match(r'^APT::Periodic::(\S+) "([^"]*)";', line)
            if m:
                periodic[m.group(1)] = m.group(2)
        log_path = '/var/log/unattended-upgrades/unattended-upgrades.log'
        tail = ''
        try:
            with open(log_path, 'rb') as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 16 * 1024))
                tail = f.read().decode('utf-8', 'replace')
                tail = '\n'.join(tail.splitlines()[-60:])
        except (OSError, IOError):
            pass
        return ok({
            'installed': os.path.exists('/usr/bin/unattended-upgrade'),
            'enabled': enabled.strip(),
            'active': active.strip(),
            'periodic': periodic,
            'log': tail,
            'kernel': self._kernel_status(),
            'needrestart': core.needrestart_mode(),
        })

    @guarded
    def set_restart_mode(self, get):
        mode = arg(get, 'mode', '')
        if mode not in ('auto', 'list'):
            return err(_('Режим: auto или list'))
        if not core.needrestart_mode()['installed']:
            return err(_('needrestart не установлен'))
        core.set_needrestart_mode(mode == 'auto')
        state = core.needrestart_mode()
        if state['overridden']:
            return err(_('Сохранено, но режим всё равно задаёт %s: он читается позже файла плагина', state['source']))
        return ok(state, _('Службы будут перезапускаться сами') if mode == 'auto'
                  else _('Службы будут только в списке, перезапуск вручную'))

    def _kernel_status(self):
        data = {'running': os.uname().release, 'reboot': core.reboot_required(),
                'livepatch': None, 'pro': None}
        code, out, __ = core.run(['canonical-livepatch', 'status', '--format', 'json'], timeout=20)
        if code == 0:
            data['livepatch'] = core.parse_livepatch(out)
        code, out, __ = core.run(['pro', 'status', '--format', 'json'], timeout=30)
        if code == 0:
            try:
                pro = json.loads(out)
                data['pro'] = {
                    'attached': bool(pro.get('attached')),
                    'contract': (pro.get('contract') or {}).get('name', ''),
                    'services': {s['name']: s['status'] for s in pro.get('services', [])},
                }
            except (ValueError, KeyError, TypeError):
                pass
        return data
