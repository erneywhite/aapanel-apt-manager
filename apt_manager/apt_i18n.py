# coding: utf-8
"""Перевод сообщений бэкенда APT Manager.

Исходный язык — русский: в коде строки пишутся по-русски и оборачиваются в _(). Если панель
на русском, строка возвращается как есть, при любом другом языке панели — английский вариант
из словаря EN. Строки с подстановками: _('Не удалось перезапустить %s: %s', svc, err).
tests/test_i18n.py проверяет, что у каждой строки из _() в коде есть английский вариант.
"""
import json
import os
import time

SETTINGS = '/www/server/panel/BTPanel/languages/settings.json'
_cache = {'lang': None, 'at': 0}


def current():
    """ru или en. Язык панели берём так же, как сама панель (public.get_set_language),
    а не из config.json: там остаётся язык установки. APTM_LANG переопределяет (для тестов)."""
    forced = os.environ.get('APTM_LANG')
    if forced:
        return 'ru' if forced.startswith('ru') else 'en'
    now = time.time()
    if _cache['lang'] and now - _cache['at'] < 5:
        return _cache['lang']
    lang = 'en'
    try:
        with open(SETTINGS, encoding='utf-8') as f:
            lang = 'ru' if str(json.load(f).get('default', '')).startswith('ru') else 'en'
    except (OSError, ValueError, AttributeError):
        pass
    _cache.update(lang=lang, at=now)
    return lang


def _(text, *args):
    if current() != 'ru':
        text = EN.get(text, text)
    return text % args if args else text


# Русский → английский. Ключ — строка ровно как в _() в коде.
EN = {
    # apt_core
    'Обновление списков пакетов': 'Updating package lists',
    'Обновление всех пакетов': 'Upgrading all packages',
    'Обновление выбранных пакетов': 'Upgrading selected packages',
    'Установка': 'Installing',
    'Удаление': 'Removing',
    'Удаление с конфигами': 'Removing with configs',
    'Удаление ненужных зависимостей': 'Removing unneeded dependencies',
    'Починка dpkg': 'Repairing dpkg',
    'Очистка кеша скачанных пакетов': 'Cleaning the downloaded package cache',
    'Неизвестное действие: %s': 'Unknown action: %s',
    'Неизвестное действие': 'Unknown action',
    'неизвестный процесс': 'unknown process',
    'apt занят: %s': 'apt is busy: %s',
    'Не выбрано ни одного пакета': 'No packages selected',
    'Слишком много пакетов за раз': 'Too many packages at once',
    'Недопустимое имя пакета: %s': 'Invalid package name: %s',
    'apt собирается удалить системные пакеты: %s. Это может оставить сервер без доступа. Такое делайте вручную в консоли.':
        'apt is about to remove system packages: %s. This could leave the server unreachable. Do this manually in the console.',
    'Пакеты конфликтуют с программами, которые ставит aaPanel (свои nginx, Apache, MySQL, PHP и т. п.): %s. Ставьте их через магазин приложений панели.':
        'These packages conflict with software that aaPanel installs itself (its own nginx, Apache, MySQL, PHP, etc.): %s. Install them from the panel app store.',
    'apt-get завершился с кодом %d': 'apt-get exited with code %d',
    'Неверный id задачи': 'Invalid job id',
    'Задача не найдена': 'Job not found',
    'Уже выполняется другая задача (%s)': 'Another job is already running (%s)',
    '%s. Подождите, пока он закончит.': '%s. Wait until it finishes.',
    'Не удалось запустить задачу: %s': 'Could not start the job: %s',
    'systemd-run не запустился: %s': 'systemd-run failed to start: %s',
    # apt_sources
    'Недопустимый файл источников: %s': 'Invalid sources file: %s',
    'ключ внутри файла': 'key embedded in the file',
    'Файл изменился с момента загрузки списка, обновите его': 'The file changed since the list was loaded, refresh it',
    'apt не смог прочитать источники (код %d)': 'apt could not read the sources (code %d)',
    'Пустой текст': 'Empty text',
    'Файл больше %d КБ': 'The file is larger than %d KB',
    'В тексте есть нулевые байты': 'The text contains null bytes',
    'Недопустимый файл ключа: %s': 'Invalid key file: %s',
    'apt не примет такие источники: %s': 'apt will not accept these sources: %s',
    'Неверный id бэкапа': 'Invalid backup id',
    'Бэкап не найден': 'Backup not found',
    'Откат к состоянию до: %s': 'Rollback to the state before: %s',
    'Адрес зеркала: http(s)://хост/путь/, без пробелов и параметров': 'Mirror address: http(s)://host/path/, no spaces or query parameters',
    'Не нашёл записей основного зеркала Ubuntu, менять нечего': 'No entries for the main Ubuntu mirror found, nothing to change',
    'Зеркало Ubuntu → %s': 'Ubuntu mirror → %s',
    # apt_keys
    'Нужен gpg, а его на сервере нет': 'gpg is required but is not installed on the server',
    'У этой записи ключ уже указан': 'This entry already has a key set',
    'Подписи этого репозитория на диске нет. Нажмите «Проверить обновления», чтобы apt скачал его списки, и попробуйте снова.':
        'There is no signature for this repository on disk. Click "Check for updates" so apt downloads its lists, then try again.',
    'Ключа, которым подписан репозиторий, нет в общем наборе. Привязывать нечего: такой репозиторий apt и так не примет.':
        'The key that signs this repository is not in the shared keyring. There is nothing to bind: apt would reject this repository anyway.',
    'gpg не смог выгрузить ключ: %s': 'gpg could not export the key: %s',
    'Не нашёл записей без ключа с этим адресом': 'No entries without a key found for this address',
    'Ключ %s привязан к %s': 'Key %s bound to %s',
    'Такого файла ключей в общем наборе нет': 'No such key file in the shared keyring',
    'Этот ключ поставил пакет %s, его не трогаем': 'This key was installed by the %s package, leaving it alone',
    'Ключом ещё подписаны репозитории без signed-by: %s': 'Repositories without signed-by are still signed with this key: %s',
    'Этот файл убирать нельзя': 'This file cannot be removed',
    'Ключ «%s» убран из общего набора': 'Key "%s" removed from the shared keyring',
    # apt_manager_main
    'Неверный список пакетов': 'Invalid package list',
    'apt list завершился с ошибкой: %s': 'apt list failed: %s',
    'apt не может выполнить операцию: %s': 'apt cannot perform the operation: %s',
    'Неверный список служб': 'Invalid service list',
    'Не выбраны службы': 'No services selected',
    'Неверное имя службы: %s': 'Invalid service name: %s',
    'Этих служб нет в списке на перезапуск: %s': 'These services are not in the restart list: %s',
    'Перезапущено: %d': 'Restarted: %d',
    '. С ошибкой: %s': '. Failed: %s',
    'Запрос: от 2 до 64 символов, латиница, цифры, + . -': 'Query: 2 to 64 characters, Latin letters, digits, + . -',
    'Пакет не найден: %s': 'Package not found: %s',
    'Этот файл пишет команда pro и перезапишет правки. Выключить ESM можно командой pro disable esm-apps или esm-infra.':
        'This file is managed by the pro command and will overwrite your edits. You can disable ESM with pro disable esm-apps or esm-infra.',
    'Неверная позиция записи': 'Invalid entry position',
    'Ключ привязан: %s. Проверьте обновления, чтобы apt перечитал источники.': 'Key bound: %s. Check for updates so apt re-reads the sources.',
    'Ключ убран из общего набора, копия в истории правок': 'Key removed from the shared keyring, a copy is in the edit history',
    'Ничего не изменилось': 'Nothing changed',
    'Включён репозиторий в %s': 'Enabled repository in %s',
    'Выключен репозиторий в %s': 'Disabled repository in %s',
    'Репозиторий включён. Чтобы apt увидел изменения, проверьте обновления.': 'Repository enabled. Check for updates so apt picks up the change.',
    'Репозиторий выключен. Чтобы apt увидел изменения, проверьте обновления.': 'Repository disabled. Check for updates so apt picks up the change.',
    'Правка %s': 'Edit of %s',
    'Сохранено. Чтобы apt увидел изменения, проверьте обновления.': 'Saved. Check for updates so apt picks up the change.',
    'Текст не изменился, сохранять нечего': 'Nothing to save, the text has not changed',
    'Основной sources.list не удаляется, его можно только отредактировать': 'The main sources.list cannot be deleted, only edited',
    'Файла уже нет': 'The file is already gone',
    'Удалён %s': 'Deleted %s',
    'Файл удалён, копия осталась в истории правок': 'File deleted, a copy is kept in the edit history',
    'Источники возвращены. Чтобы apt увидел изменения, проверьте обновления.': 'Sources restored. Check for updates so apt picks up the change.',
    'Неверный список зеркал': 'Invalid mirror list',
    'Нужно от 1 до 20 зеркал': 'Provide 1 to 20 mirrors',
    'Зеркало заменено в %d записи. Проверьте обновления, чтобы apt скачал списки с нового зеркала.':
        'Mirror replaced in %d entry. Check for updates so apt downloads the lists from the new mirror.',
    'Зеркало заменено в %d записях. Проверьте обновления, чтобы apt скачал списки с нового зеркала.':
        'Mirror replaced in %d entries. Check for updates so apt downloads the lists from the new mirror.',
    'Режим: auto или list': 'Mode: auto or list',
    'needrestart не установлен': 'needrestart is not installed',
    'Сохранено, но режим всё равно задаёт %s: он читается позже файла плагина': 'Saved, but the mode is still set by %s: it is read after the plugin file',
    'Службы будут перезапускаться сами': 'Services will be restarted automatically',
    'Службы будут только в списке, перезапуск вручную': 'Services will only be listed, restart them manually',
}
