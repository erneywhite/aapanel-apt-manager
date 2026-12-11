# Тесты привязки ключей. fixtures/gpg_* — вывод gpg с сервера, fixtures/keys/ — публичный ключ LiteSpeed
# и подпись их репозитория (их раздаёт сам LiteSpeed).
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'apt_manager'))
os.environ.setdefault('APTM_LANG', 'ru')  # сообщения в тестах сверяем по-русски

import apt_keys as keys  # noqa: E402
import apt_sources as src  # noqa: E402

FX = os.path.join(HERE, 'fixtures')
LS_FPR = '3E892522DB44E1B063D366C5011AA62DEDA1F085'


def fx(name):
    with open(os.path.join(FX, name), encoding='utf-8') as f:
        return f.read()


class ParseGpg(unittest.TestCase):

    def test_packets_release_gpg(self):
        s = keys.parse_packets(fx('gpg_packets_release.txt'))
        self.assertEqual(s['fprs'], [LS_FPR])
        self.assertEqual(s['keyids'], ['011AA62DEDA1F085'])

    def test_packets_inrelease(self):
        s = keys.parse_packets(fx('gpg_packets_inrelease.txt'))
        self.assertEqual(s['fprs'], ['F6ECB3762474EDA9D21B7022871920D1991BC93C'])

    def test_keys_with_subkey(self):
        k = keys.parse_keys(fx('gpg_keys_lst_repo.txt'))
        self.assertEqual(len(k), 1)
        self.assertEqual(k[0]['fpr'], LS_FPR)
        self.assertEqual(len(k[0]['fprs']), 2)
        self.assertTrue(k[0]['uid'].startswith('LiteSpeed Technologies Inc'))

    def test_key_signs(self):
        ls = keys.parse_keys(fx('gpg_keys_lst_repo.txt'))[0]
        old = keys.parse_keys(fx('gpg_keys_lst_debian_repo.txt'))[0]
        signers = keys.parse_packets(fx('gpg_packets_release.txt'))
        self.assertTrue(keys.key_signs(ls, signers))
        self.assertFalse(keys.key_signs(old, signers))
        # старая подпись без отпечатка: совпадение по короткому id
        self.assertTrue(keys.key_signs(ls, {'fprs': [], 'keyids': ['011AA62DEDA1F085']}))
        self.assertFalse(keys.key_signs(ls, None))

    def test_lists_prefix(self):
        self.assertEqual(keys.lists_prefix('http://rpms.litespeedtech.com/debian/', 'noble'),
                         'rpms.litespeedtech.com_debian_dists_noble_')
        self.assertEqual(keys.lists_prefix('http://de.archive.ubuntu.com/ubuntu/', 'noble-updates'),
                         'de.archive.ubuntu.com_ubuntu_dists_noble-updates_')

    def test_extract_signature(self):
        sig = keys.extract_signature(fx('inrelease_head.txt'))
        self.assertTrue(sig.startswith('-----BEGIN PGP SIGNATURE-----'))
        self.assertTrue(sig.endswith('-----END PGP SIGNATURE-----'))
        self.assertEqual(keys.extract_signature('no signature here'), '')


class AddSignedBy(unittest.TestCase):
    K = '/etc/apt/keyrings/lst_repo.gpg'

    def test_list_without_options(self):
        new, n = keys.add_signed_by('/etc/apt/sources.list.d/x.list',
                                    'deb http://rpms.litespeedtech.com/debian/ noble main\n',
                                    'http://rpms.litespeedtech.com/debian/', self.K)
        self.assertEqual(n, 1)
        self.assertEqual(new, 'deb [signed-by=%s] http://rpms.litespeedtech.com/debian/ noble main\n' % self.K)

    def test_list_with_options_and_disabled_line(self):
        text = ('deb [arch=amd64] http://r.example/ s main\n'
                '# deb-src [arch=amd64] http://r.example/ s main\n'
                'deb http://other.example/ s main\n')
        new, n = keys.add_signed_by('/etc/apt/sources.list.d/x.list', text, 'http://r.example/', self.K)
        self.assertEqual(n, 2)
        lines = new.split('\n')
        self.assertEqual(lines[0], 'deb [arch=amd64 signed-by=%s] http://r.example/ s main' % self.K)
        self.assertEqual(lines[1], '# deb-src [arch=amd64 signed-by=%s] http://r.example/ s main' % self.K)
        self.assertEqual(lines[2], 'deb http://other.example/ s main')
        e = src.parse_list(new)
        self.assertEqual(e[0]['signed_by'], self.K)
        self.assertFalse(e[1]['enabled'])

    def test_deb822(self):
        text = 'Types: deb\nURIs: http://r.example/\nSuites: s\nComponents: main\n'
        new, n = keys.add_signed_by('/etc/apt/sources.list.d/x.sources', text, 'http://r.example/', self.K)
        self.assertEqual(n, 1)
        self.assertEqual(src.parse_deb822(new)[0]['signed_by'], self.K)

    def test_already_signed_untouched(self):
        text = 'deb [signed-by=/x.gpg] http://r.example/ s main\n'
        new, n = keys.add_signed_by('/etc/apt/sources.list.d/x.list', text, 'http://r.example/', self.K)
        self.assertEqual((new, n), (text, 0))


@unittest.skipUnless(shutil.which('gpg') and shutil.which('apt-get'), 'нужны gpg и apt-get')
class BindEndToEnd(unittest.TestCase):
    """Вся цепочка на временных папках: найти ключ по подписи, привязать, убрать из набора, откатить."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        t = lambda *p: os.path.join(self.tmp, *p)
        self.saved = (src.SOURCES_LIST, src.PARTS_DIR, src.BACKUP_DIR, src.TRUSTED_KEY_RE,
                      keys.TRUSTED_DIR, keys.TRUSTED_FILE, keys.KEYRINGS_DIR, keys.LISTS_DIR, src.core.apt_busy)
        src.SOURCES_LIST, src.PARTS_DIR, src.BACKUP_DIR = t('sources.list'), t('sources.list.d'), t('backups')
        keys.TRUSTED_DIR, keys.TRUSTED_FILE = t('trusted.gpg.d'), t('trusted.gpg')
        keys.KEYRINGS_DIR, keys.LISTS_DIR = t('keyrings'), t('lists')
        src.TRUSTED_KEY_RE = __import__('re').compile('^' + __import__('re').escape(keys.TRUSTED_DIR) + r'/[^/]+\.(gpg|asc)$')
        src.core.apt_busy = lambda: None
        for d in (src.PARTS_DIR, keys.TRUSTED_DIR, keys.LISTS_DIR):
            os.makedirs(d)
        open(src.SOURCES_LIST, 'w').close()
        self.list_file = os.path.join(src.PARTS_DIR, 'lst_debian_repo.list')
        with open(self.list_file, 'w') as f:
            f.write('deb http://rpms.litespeedtech.com/debian/ noble main\n')
        shutil.copy(os.path.join(FX, 'keys', 'lst_repo.gpg'), keys.TRUSTED_DIR)
        shutil.copy(os.path.join(FX, 'keys', 'litespeed_Release.gpg'),
                    os.path.join(keys.LISTS_DIR, 'rpms.litespeedtech.com_debian_dists_noble_Release.gpg'))

    def tearDown(self):
        (src.SOURCES_LIST, src.PARTS_DIR, src.BACKUP_DIR, src.TRUSTED_KEY_RE, keys.TRUSTED_DIR, keys.TRUSTED_FILE,
         keys.KEYRINGS_DIR, keys.LISTS_DIR, src.core.apt_busy) = self.saved
        shutil.rmtree(self.tmp)

    def test_bind_then_remove_then_restore(self):
        uri = 'http://rpms.litespeedtech.com/debian/'
        trusted = os.path.join(keys.TRUSTED_DIR, 'lst_repo.gpg')
        ov = keys.overview()
        self.assertEqual(ov['files'][0]['used_by'], [uri])
        self.assertFalse(ov['files'][0]['removable'])

        plan = keys.bind_plan(self.list_file, 0, uri)
        self.assertEqual((plan['fpr'], plan['key_file']), (LS_FPR, trusted))

        keys.bind_key(self.list_file, 0, uri)
        target = os.path.join(keys.KEYRINGS_DIR, 'lst_repo.gpg')
        self.assertTrue(os.path.exists(target))
        self.assertEqual(src.parse_list(src.core._read(self.list_file))[0]['signed_by'], target)

        # ключ больше ни для кого не нужен в общем наборе: можно убрать
        ov = keys.overview()
        self.assertEqual(ov['files'][0]['used_by'], [])
        self.assertTrue(ov['files'][0]['removable'])
        bid = keys.remove_from_trusted(trusted)
        self.assertFalse(os.path.exists(trusted))

        # откат возвращает ключ на место
        src.restore_backup(bid)
        self.assertTrue(os.path.exists(trusted))

    def test_remove_refused_while_used(self):
        with self.assertRaises(keys.KeysError):
            keys.remove_from_trusted(os.path.join(keys.TRUSTED_DIR, 'lst_repo.gpg'))

    def test_no_signature_on_disk(self):
        os.remove(os.path.join(keys.LISTS_DIR, 'rpms.litespeedtech.com_debian_dists_noble_Release.gpg'))
        with self.assertRaises(keys.KeysError):
            keys.bind_plan(self.list_file, 0, 'http://rpms.litespeedtech.com/debian/')


if __name__ == '__main__':
    unittest.main()
