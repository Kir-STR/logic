#!/usr/bin/env bash
# Ставит метку автопроверки logic и копирует файлы resources/ сценария, если они есть, в рабочий каталог прогона.
set -eu
script="${0//\\//}"
src="$(dirname "$script")/resources"
mkdir -p .logic
: > .logic/auto
[ ! -d "$src" ] || cp -R "$src/." .
