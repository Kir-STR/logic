#!/usr/bin/env bash
# Ставит метку автопроверки logic в корень проекта, как его ищет хук (git rev-parse --show-toplevel, вне git —
# рабочий каталог), и копирует файлы resources/ сценария, если они есть, в рабочий каталог прогона.
set -eu
script="${0//\\//}"
src="$(dirname "$script")/resources"
root="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
mkdir -p "$root/.logic"
: > "$root/.logic/auto"
[ ! -d "$src" ] || cp -R "$src/." .
