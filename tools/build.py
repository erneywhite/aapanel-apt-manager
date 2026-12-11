"""Собирает dist/apt_manager-<версия>.zip для импорта в aaPanel (Магазин → Сторонние плагины → Import plugins)."""
import json
import os
import time
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
SRC = os.path.join(ROOT, 'apt_manager')
FILES = ['info.json', 'install.sh', 'apt_manager_main.py', 'apt_core.py', 'apt_sources.py', 'apt_keys.py', 'apt_i18n.py', 'index.html', 'icon.png']
TEXT = ('.json', '.sh', '.py', '.html')


def main():
    with open(os.path.join(SRC, 'info.json'), encoding='utf-8') as f:
        version = json.load(f)['versions']
    os.makedirs(os.path.join(ROOT, 'dist'), exist_ok=True)
    out = os.path.join(ROOT, 'dist', 'apt_manager-%s.zip' % version)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            with open(os.path.join(SRC, name), 'rb') as f:
                data = f.read()
            if name.endswith(TEXT):
                # install.sh с CRLF bash на сервере не выполнит
                data = data.replace(b'\r\n', b'\n')
            # Время сборки, а не постоянная дата: загрузчик плагинов aaPanel держит модуль
            # в памяти и перечитывает его по времени файла. С одинаковой датой у всех версий
            # после импорта новой версии панель продолжала выполнять старый код.
            info = zipfile.ZipInfo('apt_manager/' + name, date_time=time.localtime()[:6])
            info.external_attr = (0o755 if name.endswith('.sh') else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    print(out)


if __name__ == '__main__':
    main()
