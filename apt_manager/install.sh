#!/bin/bash
PATH=/www/server/panel/pyenv/bin:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin
export PATH
install_tmp='/tmp/bt_install.pl'
pluginPath=/www/server/panel/plugin/apt_manager
dataPath=/www/server/panel/data/apt_manager

Install_apt_manager()
{
	if ! command -v apt-get >/dev/null 2>&1; then
		echo 'APT Manager работает только на Debian и Ubuntu' > $install_tmp
		exit 1
	fi
	mkdir -p $pluginPath $dataPath/jobs
	chmod 700 $dataPath $dataPath/jobs
	# Панель держит код плагина в памяти и перечитывает его по времени файла:
	# свежее время гарантирует, что после импорта заработает новая версия
	touch $pluginPath/*.py $pluginPath/*.html
	echo 'Установка завершена' > $install_tmp
}

Uninstall_apt_manager()
{
	rm -rf $pluginPath $dataPath
	# без плагина тумблера нет: возвращаем needrestart к поведению Ubuntu по умолчанию
	rm -f /etc/needrestart/conf.d/50-apt-manager.conf
}

if [ "${1}" == 'install' ] || [ "${1}" == 'update' ]; then
	Install_apt_manager
elif [ "${1}" == 'uninstall' ]; then
	Uninstall_apt_manager
fi
