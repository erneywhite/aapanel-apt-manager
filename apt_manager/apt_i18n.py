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
}
