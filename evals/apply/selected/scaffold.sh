#!/usr/bin/env bash
# Копирует файлы resources/ сценария в рабочий каталог прогона (текущий каталог).
set -eu
script="${0//\\//}"
src="$(dirname "$script")/resources"
[ -d "$src" ] || { echo "scaffold: нет resources/ рядом со скриптом" >&2; exit 1; }
cp -R "$src/." .
