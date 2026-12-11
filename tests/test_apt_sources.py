# Тесты разбора и правки источников apt. fixtures/sources/ — настоящие файлы с сервера на Ubuntu 24.04.
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'apt_manager'))
os.environ.setdefault('APTM_LANG', 'ru')  # сообщения в тестах сверяем по-русски

import apt_sources as src  # noqa: E402

FX = os.path.join(HERE, 'fixtures', 'sources')


def fx(name):
    with open(os.path.join(FX, name), encoding='utf-8') as f:
        return f.read()


class Parse(unittest.TestCase):

    def test_deb822_ubuntu(self):
        e = src.parse_deb822(fx('ubuntu.sources'))
        self.assertEqual(len(e), 2)
        self.assertEqual(e[0]['uris'], ['http://at.archive.ubuntu.com/ubuntu/'])
        self.assertEqual(e[0]['suites'], ['noble', 'noble-updates', 'noble-backports'])
        self.assertEqual(src.classify(e[0]), ('ubuntu', 'archive'))
        self.assertEqual(src.classify(e[1]), ('ubuntu', 'security'))
        self.assertTrue(all(x['enabled'] for x in e))

    def test_deb822_pro(self):
        e = src.parse_deb822(fx('ubuntu-esm-apps.sources'))
        self.assertEqual(src.classify(e[0]), ('pro', ''))

    def test_list_third_party(self):
        e = src.parse_list(fx('rspamd.list'))
        self.assertEqual([x['types'][0] for x in e], ['deb', 'deb-src'])
        self.assertEqual(e[0]['signed_by'], '/etc/apt/keyrings/rspamd.gpg')
        self.assertEqual(e[0]['arch'], 'amd64')
        self.assertEqual(src.classify(e[0]), ('third', ''))
        lst = src.parse_list(fx('lst_debian_repo.list'))
        self.assertEqual(lst[0]['signed_by'], '')

    def test_plain_comment_is_not_entry(self):
        self.assertEqual(src.parse_list(fx('sources.list')), [])

    def test_disabled_list_line(self):
        e = src.parse_list('# deb http://example.org/debian stable main\n# just a comment\n')
        self.assertEqual(len(e), 1)
        self.assertFalse(e[0]['enabled'])

    def test_deb822_enabled_no_and_comment_block(self):
        text = '# header\n# comment only\n\nTypes: deb\nURIs: http://x.org/\nSuites: s\nComponents: main\nEnabled: no\n'
        e = src.parse_deb822(text)
        self.assertEqual(len(e), 1)
        self.assertFalse(e[0]['enabled'])
        self.assertEqual(e[0]['pos'], 0)


class Edit(unittest.TestCase):
    P_LIST = '/etc/apt/sources.list.d/rspamd.list'
    P_SRC = '/etc/apt/sources.list.d/ubuntu.sources'

    def test_toggle_list_roundtrip(self):
        text = fx('rspamd.list')
        off = src.toggle(self.P_LIST, text, 1, False, 'http://rspamd.com/apt-stable/')
        self.assertTrue(off.split('\n')[1].startswith('# deb-src'))
        self.assertEqual(off.split('\n')[0], text.split('\n')[0])
        self.assertFalse(src.parse_list(off)[1]['enabled'])
        self.assertEqual(src.toggle(self.P_LIST, off, 1, True, 'http://rspamd.com/apt-stable/'), text)

    def test_toggle_deb822_roundtrip(self):
        text = fx('ubuntu.sources')
        off = src.toggle(self.P_SRC, text, 1, False, 'http://security.ubuntu.com/ubuntu/')
        e = src.parse_deb822(off)
        self.assertTrue(e[0]['enabled'])
        self.assertFalse(e[1]['enabled'])
        on = src.toggle(self.P_SRC, off, 1, True, 'http://security.ubuntu.com/ubuntu/')
        self.assertTrue(src.parse_deb822(on)[1]['enabled'])

    def test_toggle_refuses_stale_view(self):
        with self.assertRaises(src.SourcesError):
            src.toggle(self.P_LIST, fx('rspamd.list'), 0, False, 'http://other.example/')

    def test_replace_archive_uri_keeps_security(self):
        new, n = src.replace_archive_uri(self.P_SRC, fx('ubuntu.sources'), 'http://de.archive.ubuntu.com/ubuntu/')
        self.assertEqual(n, 1)
        e = src.parse_deb822(new)
        self.assertEqual(e[0]['uris'], ['http://de.archive.ubuntu.com/ubuntu/'])
        self.assertEqual(e[1]['uris'], ['http://security.ubuntu.com/ubuntu/'])

    def test_replace_archive_uri_one_line_format(self):
        text = ('deb http://archive.ubuntu.com/ubuntu noble main\n'
                'deb http://security.ubuntu.com/ubuntu noble-security main\n')
        new, n = src.replace_archive_uri('/etc/apt/sources.list', text, 'http://lv.archive.ubuntu.com/ubuntu/')
        self.assertEqual(n, 1)
        self.assertIn('lv.archive.ubuntu.com', new.split('\n')[0])
        self.assertIn('security.ubuntu.com', new.split('\n')[1])

    def test_resolve_rejects_other_paths(self):
        self.assertEqual(src.resolve('/etc/apt/sources.list'), '/etc/apt/sources.list')
        self.assertEqual(src.resolve(self.P_LIST), self.P_LIST)
        for bad in ['/etc/passwd', '/etc/apt/sources.list.d/../../shadow.list', '/etc/apt/sources.list.d/x.sh',
                    '/tmp/x.list', '/etc/apt/sources.list.d/sub/x.list', '']:
            with self.assertRaises(src.SourcesError, msg=bad):
                src.resolve(bad)

    def test_mirror_uri(self):
        self.assertEqual(src.normalize_mirror('https://mirror.example.com/ubuntu'), 'https://mirror.example.com/ubuntu/')
        for bad in ['ftp://x/ubuntu', 'http://x/ubuntu?a=1', 'http://x /ubuntu', 'javascript:alert(1)']:
            with self.assertRaises(src.SourcesError, msg=bad):
                src.normalize_mirror(bad)


@unittest.skipUnless(shutil.which('apt-get'), 'нужен apt-get')
class ValidateWithApt(unittest.TestCase):
    """Проверка настоящим парсером apt на временной копии каталога источников."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = (src.SOURCES_LIST, src.PARTS_DIR, src.BACKUP_DIR)
        src.PARTS_DIR = os.path.join(self.tmp, 'sources.list.d')
        src.SOURCES_LIST = os.path.join(self.tmp, 'sources.list')
        src.BACKUP_DIR = os.path.join(self.tmp, 'backups')
        os.makedirs(src.PARTS_DIR)
        shutil.copy(os.path.join(FX, 'sources.list'), src.SOURCES_LIST)
        for n in ('docker.list', 'rspamd.list', 'ubuntu.sources'):
            shutil.copy(os.path.join(FX, n), src.PARTS_DIR)
        # write_changes спрашивает, свободен ли apt; в тесте считаем, что свободен
        self.saved_busy = src.core.apt_busy
        src.core.apt_busy = lambda: None

    def tearDown(self):
        src.SOURCES_LIST, src.PARTS_DIR, src.BACKUP_DIR = self.saved
        src.core.apt_busy = self.saved_busy
        shutil.rmtree(self.tmp)

    def test_valid_and_broken(self):
        p = os.path.join(src.PARTS_DIR, 'docker.list')
        self.assertEqual(src.validate({}), [])
        errors = src.validate({p: 'deb htp//broken noble\n'})
        self.assertTrue(errors and 'docker.list' in errors[0], errors)
        self.assertTrue(src.validate({os.path.join(src.PARTS_DIR, 'ubuntu.sources'): 'Types: deb\nURIs: http://x/\n'}))

    def test_write_backup_restore(self):
        p = os.path.join(src.PARTS_DIR, 'docker.list')
        before = src.core._read(p)
        with self.assertRaises(src.SourcesError):
            src.write_changes({p: 'garbage line\n'}, 'broken')
        self.assertEqual(src.core._read(p), before)
        bid = src.write_changes({p: src.toggle(p, before, 0, False, src.parse_list(before)[0]['uris'][0])}, 'off')
        self.assertTrue(src.core._read(p).startswith('# deb'))
        src.restore_backup(bid)
        self.assertEqual(src.core._read(p), before)
        self.assertEqual(len(src.list_backups()), 2)

    def test_same_text_twice_one_backup(self):
        # двойной клик «Сохранить»: второй запрос приходит с тем же текстом
        p = os.path.join(src.PARTS_DIR, 'docker.list')
        new = '# test editor\n' + src.core._read(p)
        self.assertTrue(src.write_changes({p: new}, 'edit'))
        self.assertIsNone(src.write_changes({p: new}, 'edit'))
        self.assertIsNone(src.write_changes({os.path.join(src.PARTS_DIR, 'nope.list'): None}, 'del'))
        self.assertEqual(len(src.list_backups()), 1)
        self.assertEqual(src.core._read(p), new)

    def test_two_changes_same_second_restore_latest(self):
        p = os.path.join(src.PARTS_DIR, 'rspamd.list')
        orig = src.core._read(p)
        uri = 'http://rspamd.com/apt-stable/'
        src.write_changes({p: src.toggle(p, orig, 1, False, uri)}, 'off')
        src.write_changes({p: src.toggle(p, src.core._read(p), 1, True, uri)}, 'on')
        latest = src.list_backups()[0]
        self.assertEqual(latest['reason'], 'on')
        # откат последней правки возвращает состояние до неё, то есть выключенную строку
        src.restore_backup(latest['id'])
        self.assertFalse(src.parse_list(src.core._read(p))[1]['enabled'])


if __name__ == '__main__':
    unittest.main()
