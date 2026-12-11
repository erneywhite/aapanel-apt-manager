# Проверка класса плагина на живом сервере без панели: python3 tests/smoke_panel.py
# Ничего не ставит и не удаляет: только чтение, симуляции и apt-get update.
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'apt_manager'))
os.chdir('/www/server/panel')

import apt_manager_main  # noqa: E402


class Get:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def show(title, res, keys=None):
    data = res.get('data')
    if keys and isinstance(data, dict):
        data = {k: data.get(k) for k in keys}
    print('==', title, 'status=%s' % res['status'], res.get('msg') or '')
    print(json.dumps(data, ensure_ascii=False)[:600])


p = apt_manager_main.apt_manager_main()
show('get_status', p.get_status(Get()))
show('get_updates', p.get_updates(Get()), ['packages', 'kept_back', 'phasing', 'autoremove'])
show('search ncdu', p.search(Get(q='ncdu', names_only='1')))
show('pkg_info htop', p.pkg_info(Get(name='htop')), ['name', 'installed', 'candidate', 'Version', 'Depends'])
show('held_list', p.held_list(Get()))
show('auto_status', p.auto_status(Get()), ['installed', 'enabled', 'active', 'periodic'])
show('sim install certbot-nginx', p.simulate_action(Get(action='install', packages='python3-certbot-nginx')), ['blocks'])
show('sim remove openssh-server', p.simulate_action(Get(action='remove', packages='["openssh-server"]')), ['remove', 'blocks'])
show('sim install tree', p.simulate_action(Get(action='install', packages='tree')), ['install', 'blocks', 'errors'])
show('sim bad name', p.simulate_action(Get(action='install', packages='tree;id')))
show('run blocked remove', p.run_action(Get(action='remove', packages='openssh-server')))
show('run dist-upgrade', p.run_action(Get(action='dist-upgrade')))

if '--update' in sys.argv:
    res = p.run_action(Get(action='update'))
    show('run update', res)
    if res['status']:
        job_id, offset = res['data']['id'], 0
        for _ in range(120):
            r = p.job_log(Get(id=job_id, offset=offset))['data']
            sys.stdout.write(r['text'])
            offset = r['offset']
            if r['job']['status'] != 'running':
                print('== job', r['job']['status'], r['job'].get('exit_code'))
                break
            time.sleep(1)
        show('job_list', p.job_list(Get()))
