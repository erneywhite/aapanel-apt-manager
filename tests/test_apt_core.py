# Тесты разбора вывода apt и проверок. Файлы в fixtures/ сняты с сервера (Ubuntu 24.04, apt 2.8.4),
# кроме synthetic_*: на сервере не было обновлений, их формат взят из вывода apt 2.8.
# Запуск: python3 -m unittest discover -s tests
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'apt_manager'))
os.environ.setdefault('APTM_LANG', 'ru')  # сообщения в тестах сверяем по-русски

import apt_core as core  # noqa: E402


def fx(name):
    with open(os.path.join(HERE, 'fixtures', name), encoding='utf-8') as f:
        return f.read()


class PackageNames(unittest.TestCase):

    def test_valid(self):
        self.assertEqual(core.check_packages('ncdu htop,libc6:i386 g++'),
                         ['ncdu', 'htop', 'libc6:i386', 'g++'])

    def test_dedup(self):
        self.assertEqual(core.check_packages(['ncdu', 'ncdu']), ['ncdu'])

    def test_rejects_injection_and_options(self):
        for bad in ['ncdu;rm', '-o', '--purge', '$(id)', 'a`b`', 'Upper', '../x', 'a|b']:
            with self.assertRaises(core.AptError, msg=bad):
                core.check_packages([bad])

    def test_empty(self):
        with self.assertRaises(core.AptError):
            core.check_packages('  ')


class Parsers(unittest.TestCase):

    def test_upgradable(self):
        items = core.parse_upgradable(fx('synthetic_upgradable.txt'))
        self.assertEqual([i['name'] for i in items], ['openssl', 'curl', 'libc6'])
        self.assertTrue(items[0]['security'])
        self.assertFalse(items[1]['security'])
        self.assertEqual(items[0]['old'], '3.0.13-0ubuntu3.18')
        self.assertEqual(items[0]['new'], '3.0.13-0ubuntu3.19')

    def test_upgradable_empty_real(self):
        self.assertEqual(core.parse_upgradable(fx('upgradable.txt')), [])

    def test_upgrade_kept_back_and_phasing(self):
        sim = core.parse_simulation(fx('synthetic_upgrade_kept.txt'))
        self.assertEqual(sim['kept_back'], ['linux-generic', 'linux-headers-generic'])
        self.assertEqual(sim['phasing'], ['libfoo1', 'foo-tools'])
        self.assertEqual(sim['no_longer_required'], ['linux-headers-6.8.0-140', 'linux-headers-6.8.0-140-generic'])
        self.assertEqual([p['name'] for p in sim['upgrade']], ['openssl'])
        self.assertEqual(sim['upgrade'][0]['old'], '3.0.13-0ubuntu3.18')
        self.assertEqual(sim['not_upgraded'], 4)

    def test_install_new_with_deps(self):
        sim = core.parse_simulation(fx('certbot_nginx.txt'))
        names = [p['name'] for p in sim['install']]
        self.assertEqual(len(names), 11)
        self.assertIn('nginx', names)
        self.assertEqual(sim['upgrade'], [])
        nginx = [p for p in sim['install'] if p['name'] == 'nginx'][0]
        self.assertEqual(nginx['new'], '1.24.0-2ubuntu7.21')
        self.assertIn('noble-security', nginx['source'])

    def test_remove_and_purge(self):
        sim = core.parse_simulation(fx('remove_ssh.txt'))
        self.assertEqual([p['name'] for p in sim['remove']], ['openssh-server'])
        self.assertEqual(sim['no_longer_required'], ['openssh-sftp-server'])
        sim = core.parse_simulation(fx('purge_missing.txt'))
        self.assertEqual([p['name'] for p in sim['purge']], ['ncdu'])

    def test_nothing_to_do(self):
        sim = core.parse_simulation(fx('install.txt'))
        self.assertEqual(sim['install'] + sim['upgrade'] + sim['remove'], [])
        self.assertEqual(sim['errors'], [])

    def test_errors(self):
        sim = core.parse_simulation(fx('missing.txt'))
        self.assertEqual(sim['errors'], ['Unable to locate package nosuchpackage-xyz'])

    def test_policy(self):
        p = core.parse_policy(fx('policy.txt'))
        self.assertEqual(p['openssl']['installed'], '3.0.13-0ubuntu3.18')
        self.assertEqual(p['ncdu']['candidate'], '1.19-0.1')
        self.assertNotIn('nosuchpackage-xyz', p)

    def test_search(self):
        self.assertEqual(core.parse_search(fx('search.txt'), 'ncdu'),
                         ([{'name': 'ncdu', 'desc': 'ncurses disk usage viewer'}], 1))

    def test_search_exact_match_survives_limit(self):
        # apt выдаёт по алфавиту: сотня librust-*-tree-dev раньше самого tree
        lines = ['librust-x%03d-tree-dev - Rust crate' % i for i in range(150)]
        lines += ['tree - displays an indented directory tree', 'treeline - tree outliner']
        items, total = core.parse_search('\n'.join(lines), 'tree', limit=100)
        self.assertEqual(total, 152)
        self.assertEqual(len(items), 100)
        self.assertEqual([i['name'] for i in items[:2]], ['tree', 'treeline'])

    def test_needrestart(self):
        nr = core.parse_needrestart(fx('synthetic_needrestart.txt'))
        self.assertEqual(nr['services'], ['cron.service', 'ssh.service'])
        self.assertTrue(nr['kernel_reboot'])
        # needrestart не установлен: в файле только ошибка оболочки
        self.assertEqual(core.parse_needrestart(fx('needrestart.txt')),
                         {'services': [], 'kernel_reboot': False})


class InstalledAndKernel(unittest.TestCase):

    def test_dpkg_list(self):
        items = core.parse_dpkg_list(fx('dpkg_list.txt'))
        by = {i['name']: i for i in items}
        self.assertEqual(by['adduser']['installed'], '3.137ubuntu1')
        self.assertEqual(by['adduser']['size_kb'], 452)
        self.assertFalse(by['adduser']['config_only'])
        self.assertEqual(by['adduser']['desc'], 'add and remove users and groups')
        old = by['linux-image-6.8.0-101-generic']
        self.assertTrue(old['config_only'])
        self.assertIsNone(old['installed'])
        self.assertFalse(old['broken'])

    def test_dpkg_list_broken_and_foreign_arch(self):
        text = 'libfoo:i386\t1.0\t10\tii \tfoo\nhalf\t2.0\t5\tiF \tbroken one\ngone\t1\t0\tun \tnot installed\n'
        items = {i['name']: i for i in core.parse_dpkg_list(text)}
        self.assertIn('libfoo:i386', items)
        self.assertTrue(items['half']['broken'])
        self.assertNotIn('gone', items)

    def test_parse_conffiles_real(self):
        # cron установлен, needrestart удалён (rc), у tree и старого модуля ядра конфигов нет
        conf = core.parse_conffiles(fx('dpkg_conffiles.txt'))
        self.assertEqual(sorted(conf), ['cron', 'needrestart'])
        self.assertEqual(len(conf['cron']), 5)
        self.assertEqual(conf['cron'][0], '/etc/default/cron')
        self.assertEqual(len(conf['needrestart']), 17)

    def test_parse_conffiles_flags(self):
        text = 'foo\n /etc/foo.conf abc123 obsolete\n remove-on-upgrade /etc/foo.old def456\nbar\n\n'
        self.assertEqual(core.parse_conffiles(text), {'foo': ['/etc/foo.conf', '/etc/foo.old']})

    def _nr_dir(self, files):
        import tempfile
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, 'conf.d'))
        for rel, body in files.items():
            with open(os.path.join(d, rel), 'w') as f:
                f.write(body)
        return d

    def test_needrestart_mode(self):
        import shutil
        saved = core.NR_DIR
        default_conf = "# Restart mode\n#$nrconf{restart} = 'i';\n"
        try:
            # ничего не задано: в хуке APT Ubuntu перезапускает сам
            core.NR_DIR = self._nr_dir({'needrestart.conf': default_conf})
            m = core.needrestart_mode()
            self.assertEqual((m['mode'], m['own'], m['overridden']), ('a', None, False))
            # тумблер выключили
            core.set_needrestart_mode(False)
            m = core.needrestart_mode()
            self.assertEqual((m['mode'], m['own'], m['overridden']), ('l', 'l', False))
            # включили обратно: явное 'a' перебивает 'l' из файла, который читается раньше
            with open(os.path.join(core.NR_DIR, 'conf.d', '10-admin.conf'), 'w') as f:
                f.write("$nrconf{restart} = 'l';\n")
            core.set_needrestart_mode(True)
            self.assertEqual(core.needrestart_mode()['mode'], 'a')
            # файл, который читается позже нашего, тумблер не перебьёт
            with open(os.path.join(core.NR_DIR, 'conf.d', '90-admin.conf'), 'w') as f:
                f.write("$nrconf{restart} = 'i';\n")
            m = core.needrestart_mode()
            self.assertEqual((m['mode'], m['overridden']), ('i', True))
            shutil.rmtree(core.NR_DIR)
        finally:
            core.NR_DIR = saved

    def test_deferred_services(self):
        patterns = core.parse_override_rc(fx('needrestart.conf'))
        patterns += [__import__('re').compile(p) for p in core.EXTRA_DEFERRED]
        # службы со скриншота второго сервера
        services = ['atd.service', 'BT-FirewallServices.service', 'containerd.service', 'cron.service',
                    'dbus.service', 'docker.service', 'ModemManager.service', 'ssh.service',
                    'systemd-journald.service', 'systemd-logind.service', 'unattended-upgrades.service',
                    'user@0.service', 'getty@tty1.service']
        safe, deferred = core.split_services(services, patterns)
        self.assertEqual(deferred, ['containerd.service', 'dbus.service', 'docker.service',
                                    'ModemManager.service', 'systemd-logind.service',
                                    'unattended-upgrades.service', 'user@0.service', 'getty@tty1.service'])
        self.assertEqual(safe, ['atd.service', 'BT-FirewallServices.service', 'cron.service',
                                'ssh.service', 'systemd-journald.service'])

    def test_override_rc_nested_parens_and_enabled(self):
        text = "$nrconf{override_rc} = {\n    qr(^(open|free)swan) => 0,\n    qr(^foo) => 1,\n#   qr(^bar) => 0,\n};\n"
        pats = core.parse_override_rc(text)
        self.assertEqual(len(pats), 1)
        self.assertTrue(pats[0].search('strongswan') is None and pats[0].search('openswan.service'))

    def test_livepatch(self):
        lp = core.parse_livepatch(fx('livepatch.json'))
        self.assertEqual(lp['kernel'], '6.8.0-155.155-generic')
        self.assertEqual(lp['state'], 'nothing-to-apply')
        self.assertEqual(lp['supported'], 'supported')
        self.assertEqual(lp['upgrade_required'], '2028-01-02')
        self.assertIsNone(core.parse_livepatch('not json'))


class OrphanHeaders(unittest.TestCase):
    # как на netcup: ядра 147 и 155 стоят, от 101 остались только заголовки
    INSTALLED = ['linux-headers-6.8.0-101', 'linux-headers-6.8.0-101-generic',
                 'linux-headers-6.8.0-155', 'linux-headers-6.8.0-155-generic', 'linux-headers-generic',
                 'linux-image-6.8.0-147-generic', 'linux-modules-6.8.0-147-generic',
                 'linux-image-6.8.0-155-generic', 'linux-modules-6.8.0-155-generic', 'linux-generic', 'ncdu']

    def test_finds_headers_without_kernel(self):
        self.assertEqual(core.orphan_headers(self.INSTALLED, '6.8.0-155-generic'),
                         ['linux-headers-6.8.0-101', 'linux-headers-6.8.0-101-generic'])

    def test_running_kernel_headers_never_listed(self):
        # даже если пакета образа почему-то нет, заголовки работающего ядра не трогаем
        self.assertEqual(core.orphan_headers(['linux-headers-6.8.0-155-generic'], '6.8.0-155-generic'), [])

    def test_unsigned_and_cloud_flavours(self):
        installed = ['linux-image-unsigned-6.8.0-160-generic', 'linux-headers-6.8.0-160-generic',
                     'linux-headers-6.8.0-1012-aws', 'linux-image-6.8.0-1012-aws', 'linux-headers-6.8.0-1009-aws']
        self.assertEqual(core.orphan_headers(installed, '6.8.0-160-generic'), ['linux-headers-6.8.0-1009-aws'])

    def test_kernel_version(self):
        self.assertEqual(core.kernel_version('6.8.0-155-generic'), '6.8.0-155')
        self.assertEqual(core.kernel_version('6.8.0-1012-aws'), '6.8.0-1012')


class Guards(unittest.TestCase):

    def test_panel_conflict_blocked(self):
        blocks = core.check_guards(core.parse_simulation(fx('certbot_nginx.txt')))
        self.assertEqual(len(blocks), 1)
        self.assertIn('nginx', blocks[0])
        self.assertIn('nginx-common', blocks[0])

    def test_panel_conflict_regex(self):
        for name in ['nginx', 'nginx-common', 'libnginx-mod-http-geoip', 'php8.3-cli', 'php-fpm',
                     'apache2', 'mariadb-server', 'mysql-server-8.0', 'redis-server']:
            self.assertTrue(core.PANEL_CONFLICT_RE.match(name), name)
        for name in ['python3-certbot-nginx', 'phpmyadmin-ish', 'redis-tools', 'ncdu', 'mysql-common']:
            self.assertFalse(core.PANEL_CONFLICT_RE.match(name), name)

    def test_upgrade_of_installed_conflict_package_allowed(self):
        sim = {'install': [], 'upgrade': [{'name': 'nginx'}], 'remove': [], 'purge': []}
        self.assertEqual(core.check_guards(sim), [])

    def test_critical_removal_blocked(self):
        blocks = core.check_guards(core.parse_simulation(fx('remove_ssh.txt')))
        self.assertEqual(len(blocks), 1)
        self.assertIn('openssh-server', blocks[0])

    def test_running_kernel_removal_blocked(self):
        rel = os.uname().release
        sim = {'install': [], 'upgrade': [], 'remove': [{'name': 'linux-image-' + rel}], 'purge': []}
        self.assertEqual(len(core.check_guards(sim)), 1)

    def test_plain_purge_allowed(self):
        self.assertEqual(core.check_guards(core.parse_simulation(fx('purge_missing.txt'))), [])


class Commands(unittest.TestCase):

    def test_install_no_recommends_by_default(self):
        cmd = core.build_command('install', ['ncdu'])
        self.assertEqual(cmd[:2], ['apt-get', '-y'])
        self.assertIn('--no-install-recommends', cmd)
        self.assertEqual(cmd[-1], 'ncdu')
        self.assertNotIn('--no-install-recommends', core.build_command('install', ['ncdu'], recommends=True))

    def test_keeps_configs(self):
        cmd = core.build_command('upgrade')
        self.assertIn('Dpkg::Options::=--force-confold', cmd)

    def test_simulation_has_no_yes(self):
        sim = core.build_simulation('upgrade_pkgs', ['openssl'])
        self.assertNotIn('-y', sim)
        self.assertIn('-s', sim)
        self.assertEqual(sim[-2:], ['--only-upgrade', 'openssl'])

    def test_no_simulation_for_update_and_repair(self):
        self.assertIsNone(core.build_simulation('update'))
        self.assertIsNone(core.build_simulation('dpkg_repair'))

    def test_clean_has_no_simulation(self):
        self.assertEqual(core.build_command('clean'), ['apt-get', 'clean'])
        self.assertIsNone(core.build_simulation('clean'))

    def test_unknown_action(self):
        with self.assertRaises(core.AptError):
            core.build_command('dist-upgrade')

    def test_restarted_services_shared_between_jobs(self):
        import tempfile, shutil, json as _json
        saved = (core.JOBS_DIR, core.RESTART_LOG)
        base = tempfile.mkdtemp()
        core.JOBS_DIR, core.RESTART_LOG = os.path.join(base, 'jobs'), os.path.join(base, 'restarted.json')
        try:
            def job(job_id, finished):
                d = os.path.join(core.JOBS_DIR, job_id)
                os.makedirs(d)
                with open(os.path.join(d, 'exitcode'), 'w') as f:
                    f.write('0\n')
                os.utime(os.path.join(d, 'exitcode'), (finished, finished))
                return job_id
            now = int(__import__('time').time())
            old = job('20261211-160200-aaaa', now - 3600)    # задача закончилась час назад
            new = job('20261211-162200-bbbb', now + 600)     # «будущая» задача, закончилась после перезапуска
            self.assertEqual(core.restarted_services(old), {})
            core.mark_restarted(['cron.service', 'ssh.service'])
            # перезапуск из любого лога засчитывается задаче, которая закончилась раньше
            self.assertEqual(sorted(core.restarted_services(old)), ['cron.service', 'ssh.service'])
            # а задаче, закончившейся позже, нет: её обновление снова устарило службы
            self.assertEqual(core.restarted_services(new), {})
            # отметки 1.4.2 из папки задачи не теряются
            with open(os.path.join(core.JOBS_DIR, new, 'restarted.json'), 'w') as f:
                _json.dump({'atd.service': now}, f)
            self.assertEqual(list(core.restarted_services(new)), ['atd.service'])
        finally:
            shutil.rmtree(base)
            core.JOBS_DIR, core.RESTART_LOG = saved

    def test_job_id_validated(self):
        for bad in ['../etc', '20261211-150000-zzzz', '', None]:
            with self.assertRaises(core.AptError):
                core._job_dir(bad)


if __name__ == '__main__':
    unittest.main()
