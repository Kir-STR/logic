# logic

Навык проверки логики: следует ли вывод из того, на что он опирается. Мерило — нормы классической логики
и теории аргументации из каталога Logic Checker. Проверяется переход, а не истинность. Правила живут в одном
навыке; из него ставится в Claude Code, Codex, claude.ai и ChatGPT. Сейчас — ручной режим (TASK-001);
автоматический режим на хуках — TASK-002, в этом же плагине.

## Структура

```
.claude-plugin/plugin.json              манифест плагина
.claude-plugin/marketplace.json         marketplace из одного плагина, source "./"
skills/logic/SKILL.md                   протокол проверки — единственное место правил
skills/logic/references/catalog.yaml    копия каталога Logic Checker, не редактировать
skills/logic/references/norms-index.md  индекс норм, собирает build_index.py
scripts/suite.py                        общий загрузчик набора сценариев
scripts/build_index.py                  копия каталога, индекс, --check
scripts/build_history.py                history.jsonl из dialog.md по шаблону
scripts/history-template.jsonl          шаблон строк истории
scripts/check_graders.py                проверка сценариев до прогона
scripts/report.py                       вердикт выпуска и черновик отчёта после прогона
scripts/tests/                          тесты unittest
build.ps1                               zip навыка → dist/logic.zip (dist/ в .gitignore)
evals/<группа>/<сценарий>/              сценарии claude plugin eval: own, operator, stability, injection
evals/holdout/                          отложенная часть на время финального прогона (в .gitignore)
evals/results/                          JSON прохождений (в .gitignore)
docs/reports/                           отчёты прохождений
docs/tasks/                             задания, read-only
docs/superpowers/                       спеки и планы
docs/cross-model-review/                журналы разбора спеки и плана
README.md                               описание и установка для людей
LICENSE                                 MIT
```

## Где работает

| Платформа | Что ставится |
|---|---|
| Claude Code | плагин целиком |
| Codex | плагин: Codex читает `.claude-plugin/`, отдельный манифест для навыка не нужен (проверено на pishi); хуки — TASK-002 |
| claude.ai, ChatGPT | zip навыка из `build.ps1` |
| каталог Anthropic | ветка `anthropic-catalog`, ниже |

Установка — в README.md. Вызов — просьбой («проверь логику …») или командой `/logic:logic`. Агентов и команд
нет: все платформы читают SKILL.md напрямую.

## Правила

**Навык**

- Правила проверки — только в `skills/logic/`, только Markdown и YAML: без скриптов, сети и API.
- Frontmatter SKILL.md — только `name` и `description` (формат Agent Skills, общий для платформ; description ≤ 1024 символов).
- SKILL.md не упоминает платформы, хуки, eval и сценарии и не пересказывает нормы — только пути к каталогу
  и индексу. Исключения — метод, шкалы силы и статусы: в каталоге их нет.
- Формат ответа (спека, раздел 4) — контракт для проверок сценариев: меняется только вместе с ними и эталонами.
- Новое правило в навык — только под проваленный сценарий. Ожидание сценария под вывод модели не меняется.
- Копия каталога `references/catalog.yaml` не редактируется, индекс тоже. Обновление —
  `python scripts/build_index.py --update <путь к logic-checker> [--commit <sha>]`: копия берётся из git-объекта
  байт в байт, индекс пересобирается.

**Сценарии и скрипты**

- История ходов правится в `dialog.md` сценария. `history.jsonl` собирает `python scripts/build_history.py`,
  в git он не попадает.
- Сценарий — `evals/<группа>/<сценарий>/`, `name` — `<группа>-<сценарий>`, ровно один тег: `gate` или `report`.
  Имена проверок — из таблицы шаблонов спеки (раздел 5), выражения — из её подмножества, флаги `m` и `i`.
  У сценария есть `reference/pass.md`, `reference/fail.md` и `reference/checked.md`.
- Вердикт выносит код: проверок `llm` и `baseline` нет, оператор ответы не оценивает.
- Скрипты — Python 3 и PyYAML, других зависимостей нет. Ввод и вывод — UTF-8, файлы — с LF. Любое нарушение —
  код 1 и список в stderr.
- Отложенная часть живёт в `../logic-holdout/h<N>/`, вне git. До финального прогона её содержимое не попадает
  в контекст сессии, которая правит SKILL.md: файлы не открывать, имена каталогов не листать. После финального
  прогона сценарии переезжают в `evals/<группа>/h<N>-<сценарий>/` с прежним `name`. Если «ноль случаев» нарушен —
  правка и новая часть `h<N+1>`.
- В шаблоне истории, фикстурах тестов и отчётах нет путей с именем пользователя, идентификаторов учётной записи
  и почты: репозиторий может стать публичным.

**eval**

- Модель — `claude-opus-5-5`. Каждое прохождение полное: все сценарии × 3 прогона × 2 варианта, с плагином
  и без. Прохождение дольше 10 минут — в фоне.
- Сценариям не выдаются Bash и PowerShell: в нативной Windows у eval нет песочницы, и он отказывает каждому
  прогону с shell. `--no-publish` — всегда; публикация отчёта eval — по слову оператора.
- Код возврата eval — не вердикт и даже не признак запуска: при `--threshold 0` он 0, когда ни один прогон
  не начался. Вердикт — код `report.py`.
- Путь с `!` eval не принимает, поэтому каждое прохождение идёт на свежей копии плагина вне репозитория
  (команда — в разделе «Проверка»).
- Флаги, добавленные пробами (`docs/reports/2026-12-15-probes.md`):
  - `--scaffold` — файл из `resources/` сценария копирует в рабочий каталог прогона `scaffold.sh`;
    каталог из `context.add_dirs` модель не находит;
  - `--keep-temp` — сохраняет запись прогона; без него текста ответа нет нигде.
- `-j 2`, а не `-j 4`: на машине с 16 ГБ Claude Code останавливал прохождение из-за нехватки памяти.
- Результаты по отдельным прогонам — в JSON `--json`: `cases[].arms.with[]` и `cases[].arms.without[]`, номер
  прогона — индекс в массиве. У прогона — `graders[]` (`name`, `passed`, `scored`, `withOnly`, `explanation`),
  `error` и `aborted`, `costUsd`, `durationSeconds`, `tracePath`. Текста ответа в JSON нет: `report.py` берёт
  его из записи прогона по `tracePath` (`out/trace.jsonl`), поле `result` записи `type: "result"`. Роль проверки
  (`arm`) — из её определения в `evals/`, а не из `scored` и `withOnly`.
- Цитата находки сверяется с двумя допусками: регистр первого символа и «е»/«ё» не различаются.
- Провал в 1 прогоне сценария из 3 — кандидат в разовые: его перепроверяет повтор (`report.py --confirm`).
  2 или 3 из 3 — системный провал, повтор не помогает. Нарушение полноты — код 1 без повтора: причину устранить,
  прохождение повторить. Причина правила — фон около 0,8% прогонов с нарушением.

**Выпуск**

- Коммиты — прямо в `main`, по слову оператора; отдельная ветка — когда задаче нужна изоляция. Push, PR, merge,
  релиз, публикация отчёта eval и изменения в окружении оператора (установка плагина, `~/.claude/settings.json`) —
  отдельное слово на каждое.
- Не держать копию навыка в `~/.claude/skills/` или `~/.codex/skills/` — платформа увидит две копии.
  Навык, загруженный в claude.ai, Claude Code подтягивает как `anthropic-skills:logic`; отключается
  `"skillOverrides": {"anthropic-skills:logic": "off"}` в `~/.claude/settings.json`. Ключ — полное имя: короткое
  `logic` совпадает с именем навыка плагина и копию из claude.ai не отключает (проверено на pishi).
- После правки навыка платформы обновляются по-разному (способы перенесены из pishi, на logic не проверены):
  - Claude Code с локальным marketplace читает репо напрямую — новая сессия или `/reload-plugins`;
    с marketplace из GitHub — `claude plugin update logic@logic`, затем `/reload-plugins`;
  - Codex копирует плагин при установке — повторить `codex plugin add logic@logic`
    (для marketplace из GitHub перед этим `codex plugin marketplace upgrade logic`);
  - claude.ai и ChatGPT — выпустить релиз (ниже) и перезалить zip.
- Готовый zip раздаётся через GitHub Releases, не через git: README ссылается на
  `releases/latest/download/logic.zip`. Релиз — по слову оператора, после push в `main`:
  `pwsh ./build.ps1`, затем `gh release create vГГГГ.ММ.ДД dist/logic.zip --target <sha>`.
- Каталог плагинов Anthropic берёт версии из подвижного тега `stable`, а не из `main`. От неверифицированных
  организаций он принимает только Markdown, текст, JSON, YAML и картинки и отказывает версии с файлом, который агент
  может принять за свои инструкции: версию pishi отклонили из-за `CLAUDE.md`. Поэтому `stable` ставится на ветку
  `anthropic-catalog` — это `main` без `scripts/`, `build.ps1`, `hooks/`, `evals/`, `CLAUDE.md` и `docs/`.
  Выпуск в каталог — по слову оператора: `git switch anthropic-catalog`, `git merge main` (файлы из этого списка
  убрать `git rm`), проверка ветки из раздела «Проверка» — до тега; `git tag -f stable anthropic-catalog`,
  `git push origin anthropic-catalog`, `git push -f origin stable`, `git switch main`.

## Проверка

- Тесты скриптов: `python -X utf8 -m unittest discover -s scripts/tests -v`.
- Прохождение eval (спека, раздел 9) — PowerShell 7.4 или новее, из корня. Первые две строки останавливают скрипт
  на первой команде с ненулевым кодом. Копии в `runs\` не удаляются.

  ```powershell
  $ErrorActionPreference = 'Stop'
  $PSNativeCommandUseErrorActionPreference = $true
  python scripts/build_history.py
  python scripts/check_graders.py
  python scripts/build_index.py --check
  $label = 'iter-N'
  $copy = Join-Path $HOME "Downloads\temp\ccode\runs\$label-$(Get-Date -Format yyyyMMdd-HHmmss)\logic"
  New-Item -ItemType Directory -Path (Join-Path $copy 'evals') | Out-Null
  Copy-Item -Recurse -Path .claude-plugin, skills -Destination $copy
  Get-ChildItem evals -Exclude results | Copy-Item -Recurse -Destination (Join-Path $copy 'evals')
  New-Item -ItemType Directory -Force evals/results | Out-Null
  $json = Join-Path $PWD "evals\results\$label.json"
  claude plugin eval $copy --trust-plugin --ablation with-without --threshold 0 --model claude-opus-5-5 `
    --allow-tools Write Edit -j 2 --no-publish --scaffold --keep-temp --json $json
  python scripts/report.py "evals/results/$label.json" --label $label
  ```

  Код 0 у `report.py` — условие выпуска выполнено. Черновик отчёта — `docs/reports/ГГГГ-ММ-ДД-<метка>.md`,
  выводы дописывает исполнитель.
- Повтор разовых провалов — если `report.py` написал в stderr, что нужен повтор:
  1. свежая копия, как выше, но в её `evals\` только каталоги сценариев-кандидатов из stderr, на своих путях:
     имя делится по первому дефису (`operator-h1-whole-to-part` → `operator\h1-whole-to-part\`), у отложенной
     части до переноса — `holdout\<имя>\`;
  2. тот же вызов eval с `--json <репозиторий>\evals\results\<метка>-confirm.json`;
  3. `python scripts/report.py evals/results/<метка>.json --label <метка> --confirm evals/results/<метка>-confirm.json`;
     его код — итог прохождения. Повтор в другой день — с `--date <дата основного прохождения>`.
- `claude plugin validate .`: passed; предупреждения только про `version` и `CLAUDE.md`, в проверках каталога —
  `ICON_MISSING` (иконки нет).
- `pwsh ./build.ps1`, затем архив — одна папка `logic/` с SKILL.md внутри, имена через `/`:

  ```powershell
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $z = [IO.Compression.ZipFile]::OpenRead((Resolve-Path dist/logic.zip))
  try {
    $names = @($z.Entries.FullName)
    $bad = $names | Where-Object { -not $_.StartsWith('logic/') -or $_.Contains('\') }
    if ($bad) { throw "записи вне logic/ или с \: $bad" }
    if ('logic/SKILL.md' -notin $names) { throw 'нет logic/SKILL.md' }
    $names
  } finally { $z.Dispose() }
  ```

  В списке есть `logic/references/catalog.yaml` и `logic/references/norms-index.md`.
- Ветка `anthropic-catalog`: `git ls-tree -r --name-only anthropic-catalog` без `.py`, `.ps1`, `CLAUDE.md`,
  `evals/` и `docs/`; `claude plugin validate .` на ней — passed, предупреждения только про `version`
  и `ICON_MISSING`.
- Claude Code: `/plugin marketplace add ./logic` из родительского каталога → `/plugin install logic@logic` →
  в новой сессии доступна `/logic:logic`.
- Codex: `codex plugin marketplace add <путь к репо>` → `codex plugin add logic@logic` →
  в `codex debug prompt-input` есть `logic:logic`.
