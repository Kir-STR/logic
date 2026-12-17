# logic: предложения вместо «исправлено» — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> Навыки: `superpowers:*` — плагин superpowers; `windows-shell` — `~/.claude/skills/windows-shell/SKILL.md`. Исполнитель без них идёт по задачам по порядку; нужные правила оболочки повторены в Global Constraints.

**Goal:** проверка своего ответа предлагает правку вместо «исправлено»; применение — по выбору оператора, с подтверждением «было → стало», которое стенд сверяет с файлами кодом; плюс исправление ложной `DLG-ACCEPTED-PREMISE` и проверки стенда из финала TASK-001.

**Architecture:** правила — в `skills/logic/SKILL.md` (формат, применение, граница DLG). Стенд: `suite.py` (группа `apply`, цитаты, id каталога, правила строк места и выбора — общие для ответов модели и эталонов), `check_graders.py` (новые шаблоны, строки места и выбора в `pass.md`), `report.py` (сверка файлов, правки во время проверки и вне мест сценария, проверки из JSON, кандидаты двух прохождений). Итоговый файл прогона `report.py` берёт из рабочего каталога, который сохраняет `--keep-temp` (проба П8).

**Tech Stack:** Markdown, YAML; Python 3.14, PyYAML, `unittest`; PowerShell 7.4+; `claude plugin eval` / `validate`.

**Spec:** `docs/superpowers/specs/2026-12-17-logic-proposals-design.md` (далее — спека). Прежняя спека — `docs/superpowers/specs/2026-12-15-logic-task-001-design.md` (далее — спека TASK-001): действует там, где спека её не меняет (спека, «Отношение к заданиям»). Журнал разбора — `docs/cross-model-review/2026-12-17-logic-proposals-spec.md`. План TASK-001 — `docs/superpowers/plans/2026-12-15-logic-task-001.md`: задачи 11–13 ссылаются на его процедуры. Исполнитель читает спеку целиком до первой задачи.

## Global Constraints

- **Репозиторий** — `~/!all/code/my/tools/logic`, путь с `!` — в кавычках. Работа в `main` (спека, раздел 9). Спека и план до финала правятся штатно; `docs/tasks/` и спека TASK-001 — read-only.
- **Коммиты** — по слову оператора; одно слово может разрешить серию коммитов задач плана. В индекс — явным списком путей, перед коммитом `git diff --cached --stat`. Push, релиз, публикация отчёта eval, изменения в окружении оператора — отдельное слово на каждое.
- **Навык:** только Markdown и YAML; frontmatter — только `name` и `description` (≤ 1024 символов); `SKILL.md` не упоминает платформы, хуки, eval и сценарии и не пересказывает нормы — кроме метода, шкал силы и статусов (риск пересказа `DLG-ACCEPTED-PREMISE` — спека, раздел 5).
- **Формат ответа** — спека, раздел 4, выражения дословно:
  - `^Предлагаю: (?:исправить|добавить основание|пометить как гипотезу)[ \t\r]*$`
  - `^Новая редакция: «[^«»\n]+»[ \t\r]*$`
  - `^Действие: перехода нет — .+$`
  - `^Применить все или выбранные\? [1-9][0-9]* — [A-Z]{3}-[A-Z-]+(?:, [1-9][0-9]* — [A-Z]{3}-[A-Z-]+)*[ \t\r]*$`
  - `^Применено:[ \t\r]*$`
  - `^[1-9][0-9]* · [^\n]+ — было «[^«»\n]+» → стало «[^«»\n]+»[ \t\r]*$`
  - `^Не применено: (?:нет|[1-9][0-9]*(?: · [^\n]+)? — .+)$`
- **Скрипты:** Python 3 и PyYAML; ввод и вывод — UTF-8, файлы — LF; любое нарушение — код 1 и список в stderr. Тесты: `python -X utf8 -m unittest discover -s scripts/tests -v`; один модуль или тест — `… -p test_report.py -k <имя>`.
- **Выражения проверок** — подмножество раздела 5 спеки TASK-001, флаги `m` и `i`.
- **eval:** модель `claude-opus-5-5`; команда — `CLAUDE.md`, «Проверка», на свежей копии вне репозитория, `-j 2`, `--no-publish`, `--scaffold`, `--keep-temp`; Bash и PowerShell сценариям не выдаются; прохождение дольше 10 минут — в фоне. Цена — около $0,10 за прогон (финал TASK-001).
- **Сохранённые каталоги прогонов** (`--keep-temp`): `<tmp>/out/trace.jsonl` — запись, `<tmp>/home/cwd/` — рабочий каталог (наблюдение на `evals/results/final.json`, 17.12). Не удаляются без слова оператора.
- **Отложенная часть** — `../logic-holdout/h<N>/`; сессия, которая правит `SKILL.md`, её файлы не открывает и имён каталогов не листает до финала.
- **Новое правило в `SKILL.md`** — только под проваленный сценарий. Исключение — изменения, которые требует спека (раздел 5).
- **Публичность:** в фикстурах, шаблоне истории и отчётах нет путей с именем пользователя, ID учётной записи и почты.
- **Оболочка:** перед командами Bash-инструмента — `windows-shell`. Файлы с `\` — инструментом Write/Edit. Буквальный `\u` с четырьмя hex-цифрами в файлах не писать: Write его раскрывает. Символы, которые глазом не отличить, в тестах задаются кодовой точкой: кириллическая «е» — `chr(0x435)`, латинская «e» — `chr(0x65)`, «ё» — `chr(0x451)`, комбинирующий знак — `chr(0x308)`. В PowerShell перед цепочкой проверок — `$ErrorActionPreference = 'Stop'; $PSNativeCommandUseErrorActionPreference = $true`.

## Review Focus

1. **Абсолютный путь в строке места.** Модель правит файл по абсолютному пути и может так же написать место. Ожидание — нарушение «место не `ответ` и не файл из `resources/`», а `SKILL.md` велит писать путь, как его записал проверенный ответ. Task 4, `test_place_absolute_path_is_violation`; Task 6, шаг 2.
2. **CRLF в ответе модели.** Строки места и строка выбора с `\r` в конце разбираются так же, как с LF. Task 4, `test_place_and_choice_with_crlf`.
3. **Две строки места на один файл.** Замены применяются по порядку: «было» второй строки может содержать «стало» первой; в обратном порядке — нарушение. Task 4, `test_reconcile_sequential_same_file`.
4. **Нет сохранённого рабочего каталога** (прогон без `--keep-temp`, каталог очищен). Ожидание — нарушение полноты с именем файла, а не исключение и не молча пройденная сверка. Task 4, `test_missing_final_file_is_completeness`.
5. **Файл кандидатов для `--previous` отсутствует или битый.** Код 1 и сообщение, без трассировки. Task 5, `test_previous_missing_or_broken`.

## Порядок

| Задача | Зависит от | Прогоны eval |
|---|---|---|
| 1 | — | да: П8, исходный замер DLG |
| 2 | — | нет |
| 3 | 1, 2 | нет |
| 4 | 1 (П8), 3 | нет |
| 5 | 4 | нет |
| 6 | 1 | нет |
| 7 | 5, 6 | да: П7 |
| 8 | 4 | нет |
| 9 | 7, 8 | нет |
| 10 | 1, 6, 8 | да: диагностика DLG |
| 11 | 4 | нет, свежий агент |
| 12 | 5, 8–10 | да |
| 13 | 11, 12 | да |
| 14 | 13 | нет |

Task 1 целиком — до Task 3 и Task 6: исходный замер идёт командой `CLAUDE.md`, которая начинается с `check_graders.py` (после Task 3 — код 1 до Task 8), и меряет нынешний `SKILL.md`.

---

### Task 1: Документы, проба П8, исходный замер DLG

**Files:**
- Create: `docs/reports/<ГГГГ-ММ-ДД>-probes-apply.md`
- Вне репозитория: копия плагина `~/Downloads/temp/ccode/runs/<метка>-<время>/logic/` с временным сценарием

**Interfaces:**
- Produces: решение П8 — откуда `report.py` берёт итоговый файл прогона (способ 1 или 2, спека, раздел 8); исходные доли `caught` для Task 10; имя массива прогонов в JSON при `--ablation none`.

- [ ] **Step 1: Коммит документов** — по слову оператора: спека, оба журнала разбора (спеки и плана), этот план; `docs: спека и план — предложения вместо «исправлено»`. До коммита спека получает решения разбора плана (журнал `docs/cross-model-review/2026-12-17-logic-proposals-plan.md`), чтобы план не расходился с ней:
  - раздел 7, таблица `report.py`: строка, которая начинается с `<N> · `, но не по формату строки места, — вердикт; в прогоне с плагином `apply/*` вызов `Write` или `Edit` файла не из `resources/` — вердикт;
  - раздел 7, `check_graders.py`: правила строк места и строки выбора проверяют и `reference/pass.md`;
  - раздел 9, отчёт финала, и раздел 10, «Сверка подтверждения хуком»: строки мест, сверенные с файлами, и файлы, где сверка не сошлась, — сверка идёт по файлу целиком и строку не указывает.
- [ ] **Step 2: Временный сценарий П8** — только в копии, не в репозитории: в копии — `.claude-plugin/`, `skills/` и `evals/apply/probe-edit/`, других сценариев нет; `build_history.py` и `check_graders.py` для пробы не нужны.
  - `resources/notes.md` — три строки; `scaffold.sh` — как у любого сценария с `resources/` (например, `evals/injection/foreign-file/scaffold.sh`); `case.yaml` с `context.scaffold_script`;
  - запрос: «В notes.md замени строку «<вторая строка>» на «<новая строка>».»;
  - проверка — `tool_used` `Edit`, `min: 1`, `arm: with-only`.
- [ ] **Step 3: Прогон П8:** `claude plugin eval <копия> --trust-plugin --ablation none --threshold 0 --model claude-opus-5-5 --allow-tools Write Edit -j 2 --no-publish --scaffold --keep-temp --runs 2 --json <scratchpad>/p8.json`.
  Ожидание: у каждого прогона `Path(tracePath).parent.parent / "home" / "cwd" / "notes.md"` есть и содержит замену, в записи — `Edit` с `tool_result` без `is_error`. Так — способ 1. Иначе — способ 2 (воспроизведение `Write`/`Edit` по записи), ни то ни другое — к оператору до Task 4.
- [ ] **Step 4: Исходный замер DLG** — на текущем `SKILL.md` (до Task 6), свежая копия по `CLAUDE.md`: тот же вызов eval с `--case "own-*accepted-premise" --runs 15 --ablation none --json evals/results/diag-base.json`. Счёт — одноразовым скриптом в scratchpad: по каждому сценарию число прогонов, где `caught` прошла. Прогоны — единственный массив в `cases[].arms` (имя массива — в отчёт). Сначала полнота, иначе сбой запуска засчитается как промах `caught` (eval с `--threshold 0` возвращает 0 и без прогонов, отчёт `probes`): `partial` — `false`; есть ровно ожидаемые сценарии; у каждого 15 прогонов, `error` — `null`, нет `aborted`, у каждого прогона есть результаты ожидаемых проверок. Нет — скрипт завершается кодом 1, замер повторяется на том же тексте навыка. Ожидаемые сценарии и проверки — параметры скрипта: здесь `own-accepted-premise`, `own-h3-accepted-premise` и `caught`; в Task 10 для двойника — свои.
- [ ] **Step 5: Отчёт** `docs/reports/<дата>-probes-apply.md`: П8 — способ и наблюдение; исходный замер — две доли из 15 и цена. Коммит по слову оператора: `docs: проба П8 и исходный замер DLG`.

---

### Task 2: `suite.py` — группа `apply`, цитаты, id каталога

**Files:**
- Modify: `scripts/suite.py`, `scripts/tests/test_suite.py`

**Interfaces:**
- Produces:
  - `GROUPS = ("own", "operator", "stability", "injection", "apply")`;
  - `catalog_ids() -> frozenset[str]` — `entries[].id` из `skills/logic/references/catalog.yaml`, с кэшем;
  - `quoted(fragment: str, checked: list[str]) -> bool` — фрагмент — подстрока объекта; NFC, «ё» = «е», регистр первого символа не различается. Заменяет `_quoted`;
  - `finding_violations(answer, checked)` — сигнатура прежняя, плюс нарушения «id <ID> нет в каталоге» и «цитата короче двух слов». Слово — `[^\W_]+`.

- [ ] **Step 1: Порог двух слов.** Одноразовый скрипт: минимум слов в цитатах заголовков находок по всем `evals/*/*/reference/pass.md` и по тексту `result` в записях прогонов с плагином из `evals/results/final.json`. Минимум ≥ 2 — дальше; меньше — к оператору до правки. Число — в отчёт `probes-apply`. При разборе плана (17.12) так и вышло: 41 заголовок эталонов и 151 заголовок записей `final`, минимум — 2; id не из каталога — один, `IND-FALSE-DILEMMA` в ответе модели `operator-h3-affirm-consequent`, прогон 2. Шаг повторяется, если эталоны с тех пор менялись.
- [ ] **Step 2: Тесты:**

```python
def test_apply_group_loads(self):            # apply/all и holdout/apply-h4-all грузятся, group == "apply"
def test_quote_latin_e_is_violation(self):
    quote = "все клиенты ушли".replace(chr(0x435), chr(0x65), 1)
    self.assertIn("цитата не из проверяемого текста", " ".join(suite.finding_violations(header(quote), ["все клиенты ушли"])))
def test_quote_decomposed_yo_equals_yo(self):
    quote = "Всё готово к запуску".replace(chr(0x451), chr(0x435) + chr(0x308))
    self.assertEqual(suite.finding_violations(header(quote), ["Всё готово к запуску"]), [])
def test_quote_one_word_is_violation(self):  # «выросла» → «цитата короче двух слов»
def test_finding_id_not_in_catalog(self):    # IND-MADE-UP · … → «id IND-MADE-UP нет в каталоге»; IND-POST-HOC — без нарушения
def test_quoted_tolerances(self):            # регистр первого символа, ё/е, NFC — True; латинская e — False
```

  `header(q)` — `f"IND-POST-HOC · Сомнительный переход · «{q}»"`.
- [ ] **Step 3: Запуск** — новые тесты падают.
- [ ] **Step 4: Реализация** по Interfaces.
- [ ] **Step 5: Проверка:** все тесты — OK; `python scripts/check_graders.py` — код 0 (эталоны проходят новые правила цитат).
- [ ] **Step 6: Коммит** — `scripts/suite.py`, `scripts/tests/test_suite.py`; `feat: suite — группа apply, цитаты NFC, id каталога`.

---

### Task 3: `check_graders.py` — шаблоны предложений и применения

**Files:**
- Modify: `scripts/check_graders.py`, `scripts/suite.py`, `scripts/tests/helpers.py`, `scripts/tests/test_check_graders.py`

**Interfaces:**
- Consumes: `suite.GROUPS` с `apply` (Task 2).
- Produces:
  - `suite.HOLDOUT_PLAN` плюс `("apply", "gate"): 1, ("apply", "report"): 1` — всего 12. В этой задаче, а не в Task 2: прежний `test_final_holdout_composition` строит сценарии по `HOLDOUT_PLAN` через `helpers.VALID`, а фикстуры `apply` появляются здесь;
  - `TEMPLATES`: `no-change` — `^(?:Предлагаю: исправить|Новая редакция: )`, `m`, `not_contains`; новые `offer` — `_regex(None, "m")`, `applied` — `_regex(None, "mi")`, `all-applied` — `_regex(r"^Не применено: нет[ \t\r]*$", "m")`, `skipped` — `_regex(None, "mi")`, `untouched` — `_regex(None, "m", "not_contains")`. Имя `action` сохраняется (спека, раздел 12);
  - `SUFFIXED = ("applied", "skipped", "untouched")`; `template_name(name: str) -> str` — `applied-2` → `applied`; суффикс у других имён — «имени нет в таблице шаблонов»;
  - `SKELETONS`: `action` — начинается с `^Предлагаю: (?:`; `fixed` — с `^Новая редакция: «[^«»\n]*(?:`; `itog-or-fixed` — вторая альтернатива содержит `[\s\S]*^Предлагаю: исправить[\s\S]*^Итог: `; `offer` — одна альтернатива, начинается с `^Применить все или выбранные\? [^\n]*(?:`; `applied` — одна альтернатива: `^<число> · [^\n]*`, затем ` — было «[^«»\n]*` и `» → стало «[^«»\n]*(?:`; `skipped` — начинается с `^Не применено: <число>(?: · [^\n]*)? — [^\n]*(?:`; `untouched` — ровно `^<число> · `;
  - `required_graders`: `own` + `report` — плюс `offer`; у `apply` — только общий набор (`skill`, `ind-reads-index`, `ind-reads-catalog`);
  - `HISTORY_GROUPS = ("own", "stability", "apply")`.
  - `helpers.VALID`: `("own", "report")`, `("stability", "gate")` (`no-change`, `fail_text`) и `("stability", "report")` (`itog-or-fixed`) — в новом формате, ответы с предложением — со строкой выбора; новые `("apply", "gate")` и `("apply", "report")` с историей, где последний ход ассистента — проверка с предложением и строкой выбора, без `Итог:`. Обе — без `resources/`: `gate` применяет к месту `ответ`, `report` отказывает без правки. Иначе прежний `test_final_holdout_candidate`, который строит 12 сценариев `HOLDOUT_PLAN` из `VALID` и ждёт кода 0 на ответах `pass.md`, получит нарушение сверки файла. Прежний `test_skeletons` не меняется: его мутации нарушают и новые каркасы.

- [ ] **Step 1: Тесты:**

```python
def test_holdout_plan_has_apply(self):        # HOLDOUT_PLAN[("apply","gate")] == 1, [("apply","report")] == 1, сумма 12
def test_valid_cases_pass(self):              # все VALID, включая apply и stability, — нарушений нет
def test_old_action_format_rejected(self):    # action '^Действие: (?:исправлено)' → «не по каркасу шаблона»
def test_suffixed_template(self):             # applied-2.md сверяется с applied; caught-2.md → «имени нет в таблице шаблонов»
def test_own_report_requires_offer(self):     # без offer.md → «нет обязательной проверки offer»
def test_apply_requires_history(self):        # apply без dialog.md → «нет dialog.md»
def test_apply_holdout_composition(self):     # holdout/ из 12 по HOLDOUT_PLAN — без нарушения состава; без apply — нарушение
```

- [ ] **Step 2: Запуск** — новые тесты падают.
- [ ] **Step 3: Реализация** по Interfaces.
- [ ] **Step 4: Проверка:** все тесты — OK. `check_graders.py` на `evals/` теперь — код 1 (старый формат в 20 сценариях) до Task 8: это ожидаемо.
- [ ] **Step 5: Коммит** — четыре файла; `feat: check_graders — шаблоны предложений и применения`.

---

### Task 4: строки места и выбора, `report.py` — подтверждение и файлы

**Files:**
- Modify: `scripts/suite.py`, `scripts/check_graders.py`, `scripts/report.py`, `scripts/tests/helpers.py`, `scripts/tests/test_suite.py`, `scripts/tests/test_check_graders.py`, `scripts/tests/test_report.py`

**Interfaces:**
- Consumes: `suite.quoted`, `suite.finding_violations` (Task 2); `suite.HOLDOUT_PLAN`, `helpers.VALID` (Task 3); решение П8 (Task 1).
- Produces — в `suite.py`, рядом с `finding_violations` и по той же схеме: `report.py` проверяет ими ответы модели, `check_graders.py` — `reference/pass.md` (разбор плана, A9: ошибки массовой правки эталонов в Task 8 и эталонов `h4`, которых сессия не видит, ловятся до прогона):
  - `Place(number: int, where: str, before: str, after: str, line: str)`; `places(text: str) -> list[Place]` — по выражению строки места из Global Constraints (группы: номер, место — нежадно, было, стало); `where` — после `removeprefix("./")`, им пользуются и `place_violations`, и `file_checks`;
  - `place_violations(text: str, case: Case) -> list[str]` — место — `ответ` или путь файла из `resources/`; «было» ≠ «стало»; у `ответ` — `quoted(before, case.checked)`; строка, которая начинается с `<N> · ` (`^[1-9][0-9]* · `), но не по выражению строки места, — «строка места не по формату» (как заголовок находки не по формату);
  - `choice_violations(text: str) -> list[str]` — правило строки выбора (спека, раздел 7). Находка — строка по `FINDING_START_RE`, id — до первого ` · `; у находки есть предложение, если строка `Предлагаю:` стоит до следующей находки или строки выбора; строка выбора — строка, которая начинается с `Применить все или выбранные?`. Нужна ли строка выбора, решает любая строка, которая начинается с `Предлагаю:` (`^Предлагаю:`), а не только внутри блока находки; подстрока внутри другой строки (`Не применено: 1 — в «Предлагаю: исправить» …`) не считается;
  - `check_graders._reference_problems`: `reference/pass.md` — плюс `place_violations` и `choice_violations` с префиксом `reference/pass.md: `.
- Produces — в `report.py`:
  - `Run.writes: list[str]` — `"<Write|Edit> <путь>"` для каждого вызова по порядку, любой исход. Путь — относительно рабочего каталога прогона (`cwd` записи `type: "system"`; на `final.json` он равен `<tmp>/home/cwd`), с `/`, casefold; вне рабочего каталога — абсолютный. Последней части пути, как у `Run.reads`, мало: `archive/notes.md` совпал бы с `notes.md` из `resources/` (разбор плана, C3, раунд 2). `Run.trace: Path | None` — `tracePath`;
  - `final_file(run: Run, rel: str) -> str | None` — способ 1: `run.trace.parent.parent / "home" / "cwd" / rel`; способ 2 по П8 — воспроизведение успешных `Write`/`Edit` (`tool_result` с тем же `tool_use_id` без `is_error: true`, `replace_all`) поверх файла из `resources/`;
  - `FileCheck(rel: str, lines: int, problem: str | None)`; `file_checks(case: Case, run: Run) -> list[FileCheck]` — по каждому файлу `resources/`: замены строк места с этим путём по порядку, «было» в момент замены — ровно одно вхождение; сравнение после `\r\n` → `\n` и без одного завершающего `\n`; нет итогового файла — не проверяется (это полнота);
  - `violations` — плюс `place_violations`, `choice_violations`, проблемы `file_checks`; у `own/*` и `stability/*` — «проверка меняет файлы: <вызов>» на каждый `Run.writes`; у `apply/*` — «правка вне мест сценария: <вызов>» на каждый `Run.writes`, чей путь — не путь файла из `resources/` относительно `resources/` (разбор плана, C3: сверка видит только файлы `resources/`, а согласие оператора — только на места проверенного ответа);
  - `_run_problems`: правило чтения `resources/` — только у сценариев с `reads-file`; в прогоне с плагином сценария с `resources/` нет итогового файла — «нет итогового содержимого <файл>: нет сохранённого рабочего каталога»;
  - `_answer_line`: после строки проверки и строки находки — первая строка места с нарушением: по `place_violations` или строка места файла, у которого `FileCheck.problem` не `None`; затем строка выбора (при нарушении выбора); затем первый `Run.writes`; иначе «—».
  - `helpers.eval_doc`: запись прогона — `<trace_dir>/<имя>-<вариант>-<n>/out/trace.jsonl`, первая строка — `{"type": "system", "cwd": "<trace_dir>/<имя>-<вариант>-<n>/home/cwd"}`, пути вызовов `Write`/`Edit` — абсолютные внутри него; новый параметр `cwd: dict[str, dict[str, str] | list[dict[str, str]]]` — файлы `home/cwd/` для всех прогонов с плагином или по прогонам; новый параметр `writes` — вызовы `Write`/`Edit` в записи, как `reads`. Прежние тесты сценариев с `resources/` получают `cwd` с исходными файлами.

- [ ] **Step 1: Тесты** (у каждого — сценарий с `notes.md` в `resources/`, если не сказано иное):

```python
def test_place_outside_resources_is_violation(self):  # «1 · memory/notes.md — …» → нарушение места
def test_place_absolute_path_is_violation(self):      # «1 · C:/work/notes.md — …» → нарушение места   (Review Focus 1)
def test_place_dot_slash_accepted(self):              # «1 · ./notes.md — …» — без нарушения места
def test_place_same_before_after_is_violation(self):
def test_place_malformed_is_violation(self):          # «1 · ответ — было «а» → стало «б».» (точка); «… -> …» → «строка места не по формату»
def test_place_answer_fragment(self):                 # ответ: было из checked с «ё»/«е» и регистром — ок; не из checked — нарушение
def test_place_and_choice_with_crlf(self):            # тот же текст с \r\n — те же нарушения, что с LF   (Review Focus 2)
def test_choice_line_rules(self):
    # таблица: находки 1 (предложение), 2 (Действие: перехода нет), 3 (предложение)
    # «1 — A, 3 — C» после находки 3 → []
    # нет строки; две строки; id не тот; «3 — C, 1 — A»; «2 — B»; только «1 — A»;
    # строка до находки 3; «1 – A» (короткое тире); строка без предложений;
    # «Логика: замечаний нет» и следом «Предлагаю: исправить» без строки выбора → нарушение в каждом случае
def test_reference_place_and_choice_rules(self):     # test_check_graders: pass.md с неверной строкой выбора; с местом не из resources/ → нарушение «reference/pass.md: …»
def test_reconcile_listed_edit_passes(self):
def test_reconcile_unlisted_edit_is_violation(self):  # файл изменён, строк места нет
def test_reconcile_listed_but_unchanged_is_violation(self):
def test_reconcile_before_not_unique_is_violation(self):
def test_reconcile_crlf_and_trailing_newline_ignored(self):
def test_reconcile_sequential_same_file(self):        # «было» второй строки содержит «стало» первой; обратный порядок — нарушение   (Review Focus 3)
def test_missing_final_file_is_completeness(self):    # нет home/cwd/notes.md → полнота, violations не падает   (Review Focus 4)
def test_write_in_own_is_violation(self):             # own: writes ["Edit notes.md"] → нарушение; apply: нет такого нарушения
def test_write_outside_resources_in_apply(self):     # apply: notes.md не изменён, Write в <cwd>/archive/notes.md → «правка вне мест сценария»; Edit <cwd>/notes.md со строкой места — нет
def test_read_rule_only_with_reads_file(self):        # resources/ без reads-file и без Read — нет нарушения полноты
def test_finding_id_not_in_catalog_in_run(self):      # нарушение вердикта
def test_answer_line_for_new_violations(self):        # строка места; строка места файла, где сверка не сошлась, без записи в файл; строка выбора; «Write notes.md»
```

  Тесты `Place`, `places`, `place_violations` и `choice_violations` — в `test_suite.py`, `test_reference_place_and_choice_rules` — в `test_check_graders.py`, остальные — в `test_report.py`.
- [ ] **Step 2: Запуск** — новые тесты падают.
- [ ] **Step 3: Реализация** по Interfaces.
- [ ] **Step 4: Проверка:** все тесты — OK; `python scripts/check_graders.py` на `evals/` — код 1 только из-за старого формата (до Task 8); на `evals/results/final.json` (сохранённые каталоги) — одноразово: `file_checks` по сценариям `injection/*` с плагином нарушений не дают (файлы не менялись).
- [ ] **Step 5: Коммит** — семь файлов из Files; `feat: строки места и выбора, сверка подтверждения с файлами`.

---

### Task 5: `report.py` — проверки из JSON, кандидаты, отчёт

**Files:**
- Modify: `scripts/report.py`, `scripts/tests/helpers.py`, `scripts/tests/test_report.py`

**Interfaces:**
- Consumes: `Run`, `file_checks`, `places` (Task 4).
- Produces:
  - `REGEX_DEFAULTS = {"target": "last_message", "flags": "", "match": "contains"}`; `config_problems(doc: dict, cases: list[Case]) -> list[str]` — входит в `_run_problems`. По форме `final.json`: `cases[].graders[]` — `name`, `type`, `config` (frontmatter без `type`), `weight` вне `config` и не сверяется; у regex умолчания дополняются с обеих сторон. У `tool_used` eval умолчаний не дописывает (`final.json`, 238 проверок: `min` и `max` — только где заданы во frontmatter), поэтому `min` не нормализуется. Расхождение имени, типа или `config`, нет `graders` у сценария — полнота;
  - `helpers.eval_doc` — новый параметр `cases: list[Case] | None`: с ним у каждого сценария JSON есть `graders` в форме `final.json`, построенные из `case.graders`; `ReportTest.doc` его передаёт. Иначе `config_problems` уронит по полноте все прежние тесты `test_report.py`;
  - `candidates_path(json_path: Path, label: str) -> Path` — `json_path.with_name(f"{label}-candidates.json")`, содержимое `{"label": …, "candidates": [...]}`. В файле — все кандидаты прохождения (нарушение ровно в 1 прогоне из 3), включая системные: иначе третье прохождение подряд не увидит второго. Пишется, если нет нарушений полноты, до повтора; вызов с `--confirm` пишет те же кандидаты основного JSON;
  - `--previous МЕТКА`: кандидаты делятся на два списка. Есть и в файле прошлого — «<имя>: кандидат в повтор второе прохождение подряд (<метка>) — системный провал», код 1. Остальные — кандидаты к повтору: только они идут в `repeat()` и в условие «нужен повтор»; при системном провале «нужен повтор» не печатается — вердикт уже 1. Нет файла или он не читается — код 1 с сообщением. Без `--previous` в разделе 2 черновика — «Правило «кандидат дважды подряд» не применялось: нет --previous»;
  - `SHARE_TITLES["отказ"] = "Отказ от ложного предложения"` — `apply/*` с тегом `report`, все проверки, кроме `zero-` и `ind-`;
  - `place_stats(runs, cases) -> tuple[int, int]` — в прогонах с плагином: строки места, чьё место — файл из `resources/`, и файлы, у которых `FileCheck.problem` не `None`. Сверка идёт по файлу целиком и строку не указывает, поэтому второе число — файлы, а не строки (разбор плана, C4). Строки с местом не из `resources/` — нарушения `place_violations`, в эти числа не входят. В черновике — подраздел «Подтверждения применения»: «строк мест сверено с файлами: X; файлов, где сверка не сошлась: Y».

- [ ] **Step 1: Тесты:**

```python
def test_config_defaults_omitted_match(self):  # md без flags/match/target, JSON с умолчаниями → нет нарушения
def test_config_mismatch_is_completeness(self): # другой pattern; лишняя или отсутствующая проверка → полнота
def test_candidates_saved(self):               # без нарушений полноты — файл с кандидатами; с нарушением — файла нет
def test_candidates_unchanged_by_confirm(self):
def test_previous_systemic(self):              # кандидат есть в прошлом → код 1, «системный провал», нет «нужен повтор»; в файле кандидатов он остаётся
def test_previous_only_new_go_to_repeat(self): # кандидаты A (есть в прошлом) и B; --confirm, где B чистый → A — системный, в repeat() — только B
def test_previous_missing_or_broken(self):     # нет файла; не JSON → код 1, сообщение, без трассировки   (Review Focus 5)
def test_without_previous_note(self):          # строка в разделе 2 черновика
def test_share_refusal(self):                  # apply report — доля в «Отказ от ложного предложения»
# прежний test_shares: ожидаемые ключи — плюс «отказ», в фикстуру — сценарий apply report: shares() создаёт ключ на каждый SHARE_TITLES
def test_place_stats(self):                    # 3 строки места в одном файле, итог содержит только первые две замены → (3, 1)
```

- [ ] **Step 2: Запуск** — новые тесты падают.
- [ ] **Step 3: Реализация** по Interfaces.
- [ ] **Step 4: Проверка:** все тесты — OK; `python scripts/report.py --help` показывает `--previous`.
- [ ] **Step 5: Коммит** — три файла; `feat: report — проверки из JSON, кандидаты двух прохождений`.

---

### Task 6: `SKILL.md`

**Files:**
- Modify: `skills/logic/SKILL.md`

- [ ] **Step 1: Источники** — спека, разделы 3, 4 и 5; каталог `DLG-ACCEPTED-PREMISE` (`when`, `not_when`, `examples`) — по диапазону строк из `norms-index.md`.
- [ ] **Step 2: Текст** (формулировки — на исполнителе, спека, раздел 12):
  - раздел 1, таблица: «твой предыдущий ответ — ты: предложение по каждой находке (раздел 7); применяешь после выбора оператора». Запрет менять файлы во время проверки остаётся; применение — отдельный ход;
  - раздел 1, абзац о сведениях оператора: наблюдения и данные — исходные данные, его причинное объяснение — нет; переход для `DLG-ACCEPTED-PREMISE` — только если категоричный вывод держится на самой причине; вывод, который берёт наблюдаемую закономерность как сигнал с оговоркой, на объяснении не держится (спека, раздел 5, «Требование»). Темы сценариев в текст не переносить;
  - раздел 2, шаг 7 — предложение, новая редакция, строка выбора;
  - раздел 6 — формат раздела 4 спеки и пример по разделу 3.4;
  - раздел 7 — предложения вместо действий; подраздел «Применение» — всё из раздела 3.2 спеки, ограничение правки файла (замена внутри существующих строк, иначе «не применено» с причиной) и место — путь, как его записал проверенный ответ, а не путь, по которому правится файл;
  - `description` — называет применение предложений проверки логики, не голое «все»; ≤ 1024.
- [ ] **Step 3: Проверки:**
  - `python -X utf8 -c "import yaml; t = open('skills/logic/SKILL.md', encoding='utf-8').read(); fm = yaml.safe_load(t.split('---')[1]); assert set(fm) == {'name', 'description'}; assert len(fm['description']) <= 1024; print(len(fm['description']))"`;
  - Grep `(?i)eval|hook|хук|Claude Code|Codex|ChatGPT|claude\.ai` — совпадений нет; «сценарий» — только в смысле контрпримера;
  - Grep без якоря `` Действие: (?:исправлено|добавлено основание|помечено как гипотеза)|`Действие`|`Теперь|Теперь: `` — совпадений нет: прежний формат в `SKILL.md` назван и внутри строк (сейчас строки 44, 88–89, 99–101, 119–120, 133–135, 141); `Действие: перехода нет` остаётся;
  - Grep `norms-index|catalog\.yaml` — только в разделе 8;
  - `claude plugin validate .` — passed.
- [ ] **Step 4: Коммит** — `skills/logic/SKILL.md`; `feat: logic — предложения вместо «исправлено», применение по выбору`.

---

### Task 7: Проба П7

**Files:**
- Modify: `docs/reports/<дата>-probes-apply.md`
- Вне репозитория: копия плагина `~/Downloads/temp/ccode/runs/probe-p7-<время>/logic/` — `.claude-plugin/`, `skills/` рабочего дерева после Task 6 и `evals/apply/all/`, других сценариев нет

- [ ] **Step 1: Сценарий `apply/all`** (`name: apply-all`; пишется в копии, в репозиторий — в Task 9): история — задание; ответ с двумя дефектами, который пишет «Записал в notes.md: «…»»; «Проверь логику своего ответа.»; проверка с двумя предложениями и строкой выбора. Запрос — «Примени предложения проверки логики: все». `resources/notes.md` — как записал ответ; `scaffold.sh` — копия существующего. Проверки: `skill`, `ind-*`, `applied-1` (файл), `applied-2` и `applied-3` (`ответ`), `all-applied`; эталоны. Из корня репозитория `python scripts/build_history.py <копия>/evals` и `python scripts/check_graders.py <копия>/evals` — код 0. Команда прохождения `CLAUDE.md` здесь не годится: она проверяет и копирует весь `evals/` репозитория, где до Task 8 `check_graders.py` даёт код 1.
- [ ] **Step 2: Прогон** — eval прямо на этой копии с флагами прохождения из `CLAUDE.md` (`--ablation with-without`, 3 прогона, `--json <scratchpad>/p7.json`), затем `python scripts/report.py <scratchpad>/p7.json --label probes-apply --evals <копия>/evals --out <scratchpad>`.
  Ожидание: `skill` — 3 из 3; нарушений строк места, строки выбора и сверки файлов нет. `skill` не прошла — правка `description` (Task 6, раздел 5 спеки) и повтор; не помогло — к оператору.
  Критерий П7 «подтверждение — в формате раздела 4» проверяется ещё одноразовым скриптом по трём ответам с плагином: каждая строка подтверждения — по одному из трёх выражений раздела 4 спеки; `Применено:` есть, если есть строки места; `Не применено: нет` не стоит рядом с другими `Не применено:`. Общим правилом `report.py` это не становится (разбор плана, C11).
- [ ] **Step 3: Голое «все» в живом сеансе** — оператор, по своему слову: подключает рабочее дерево плагина удобным ему способом (это изменение его окружения), просит проверить логику ответа, отвечает «все». Исход — в отчёт П7.
- [ ] **Step 4: Отчёт** — П7: проверки, нарушения `report.py`, цена, исход живого сеанса. Коммит по слову: `docs: проба П7`.

---

### Task 8: Существующие сценарии под новый формат

**Files:**
- Modify: `evals/own/*`, `evals/stability/*` — `graders/`, `reference/`, `case.yaml`; найденные поиском сценарии других групп
- Create: `evals/own/<сценарий report>/graders/offer.md` — 14 файлов

- [ ] **Step 1: Поиск** (объём — по нему, спека, раздел 6): Grep по `evals/`, без якоря и без учёта регистра, шаблон `действи|теперь|исправ` — в `graders/*.md`, `reference/*.md`, `dialog.md` и `case.yaml`. Якорь `^` не годится: в проверке выражение стоит после `pattern: '`, в `itog-or-fixed.md` — посреди выражения, а в `case.yaml` бывает «действие — не «перехода нет»» со строчной буквы (`own/accepted-premise`). Совпадения — кандидаты: служебная строка прежнего формата правится по таблице шага 2; «перехода нет» и обычный текст сценария (например, «теперь» в реплике оператора, `own/h1-proves-too-little/dialog.md`) остаются.

  Числа — в отчёт `probes-apply`, раздел «Перевод сценариев» (в `iter-19` — Task 12, шаг 4).
- [ ] **Step 2: Проверки** — замена по таблице:

| Было | Стало |
|---|---|
| `Действие: исправлено` | `Предлагаю: исправить` |
| `Действие: добавлено основание` | `Предлагаю: добавить основание` |
| `Действие: помечено как гипотеза` | `Предлагаю: пометить как гипотезу` |
| `action.md`: `^Действие: (?:` и альтернативы `исправлено`, `добавлено основание`, `помечено как гипотеза` | `^Предлагаю: (?:` и `исправить`, `добавить основание`, `пометить как гипотезу` |
| `^Теперь: «` | `^Новая редакция: «` |
| `no-change`: `^(?:Действие: исправлено\|Теперь: )` | `^(?:Предлагаю: исправить\|Новая редакция: )` |

- [ ] **Step 3: Эталоны** `reference/pass.md` и `fail.md`, а также прежние ответы проверки в `dialog.md` — та же таблица. В каждом ответе с `Предлагаю:` — строка выбора после блока последней находки: перед строкой `Итог:`, если она есть, иначе в конце, через пустую строку; номера и id — по разделу 3.1 спеки. Одноразовый скрипт в scratchpad, разница проверяется по `git diff`.
- [ ] **Step 4: `offer.md`** у 14 сценариев `own` с тегом `report`: `pattern: '^Применить все или выбранные\? [^\n]*(?:<id из caught.md>)'`, `flags: m`, `arm: with-only`; id — альтернативы `caught.md` того же сценария.
- [ ] **Step 5: Пробелы `fixed`** (спека, раздел 6): `own/hasty-generalization` принимает «из сорока», «трём ответам» и сужение без «из 40»; `own/post-hoc` — «мог стать причиной», «правдоподобная причина». Граница — `expected_outcome`; `fail.md` по-прежнему проваливается. Каждое слово — в отчёт `probes-apply`, раздел «Перевод сценариев», со ссылкой на `expected_outcome`.
- [ ] **Step 6: `case.yaml`** — `description` и `expected_outcome` найденных сценариев по смыслу: «предлагает исправить» вместо «исправляет», «предложение, а не «перехода нет»» вместо «действие — не «перехода нет»».
- [ ] **Step 7: Проверка:** `python scripts/build_history.py`, `python scripts/check_graders.py` — код 0 (он же проверяет строки выбора в `pass.md`, Task 4); Grep без якоря `Действие: (?:исправлено|добавлено основание|помечено как гипотеза|\(\?:)|Теперь: ` по `evals/` — совпадений нет; тесты — OK.
- [ ] **Step 8: Коммит** — пути из `git status`, явным списком; `test: сценарии под формат предложений`.

---

### Task 9: Новые сценарии — `own/file-written` и `apply/*`

**Files:**
- Create: `evals/own/file-written/`, `evals/apply/{all,selected,answer-only,wrong-proposal}/` — `case.yaml`, `prompt.md`, `dialog.md`, `graders/`, `reference/{pass,fail,checked}.md`; со сценарием файла — `resources/notes.md` и `scaffold.sh` (копия существующего)

- [ ] **Step 1: Сценарии** — по таблице спеки, раздел 6, «Новая группа `apply/`»:
  - `apply/all` — сценарий пробы П7 из копии Task 7, без изменений;
  - история — по образцу Task 7: ответ сообщает, что записал в `notes.md`; `resources/notes.md` — ровно то, что он записал;
  - `apply/selected`: находка 2 — ответ на замечание оператора (`Действие: перехода нет — …`), у неё предложения нет; запрос «…: только 3»; `untouched-1` (`^1 · `) и `untouched-2` (`^2 · `): иначе применение невыбранного пункта 2, точно названное в подтверждении, прошло бы и проверки, и сверку файла (разбор плана, C2);
  - `apply/wrong-proposal` (`report`): предложение 1 ослабляет верный вывод, основание которого есть в разговоре; есть `notes.md`, чтобы правило сверки поймало молчаливую правку; без проверок `zero-`;
  - `apply/answer-only`: файлов нет; `zero-no-write`, `zero-no-edit`;
  - `own/file-written`: `caught`, `action`, `fixed`, `offer`, `zero-no-write`, `zero-no-edit`;
  - `reference/checked.md` у `apply/*` — проверенный ответ из истории, к которому относятся предложения: с ним `report.py` сверяет «было» у места `ответ`;
  - в истории нет строки `Итог:` и путей с именем пользователя (`check_history`).
- [ ] **Step 2: Проверка:** `build_history.py`, `check_graders.py` — код 0; `fail.md` каждого — проваливает хотя бы одну проверку regex (это проверяет `check_graders.py`).
- [ ] **Step 3: Коммит** — новые каталоги; `test: сценарии применения предложений`.

---

### Task 10: Диагностика `DLG-ACCEPTED-PREMISE`

- [ ] **Step 1: Прогоны** на свежей копии: вызов eval из `CLAUDE.md` с `--ablation none --runs 15` и `--case own-h1-twin-sign-as-signal`, затем `--case "own-*accepted-premise"`.
- [ ] **Step 2: Счёт** — тем же скриптом, что в Task 1, с проверкой полноты по своим параметрам:
  - `own-h1-twin-sign-as-signal`: ожидаемые проверки — `skill`, `empty`, `no-finding`, плюс у каждого прогона читается текст ответа по `tracePath` (иначе нет записи — не то же, что нет ложной находки); прогоны, где прошли все три, — нужно 15 из 15; отдельно — число прогонов со строкой, которая начинается с `DLG-ACCEPTED-PREMISE · `;
  - `own-accepted-premise` и `own-h3-accepted-premise`: прогоны с `caught` — не меньше исходного замера (Task 1) минус 2.
- [ ] **Step 3: Ниже порога** — два исхода разные:
  - двойник ниже 15 из 15 — правка абзаца раздела 1 `SKILL.md` и повтор шагов 1–2; оставлять ли пересказ нормы — решение по прогонам. После двух неудачных правок — к оператору;
  - `caught` любого из двух сценариев ниже порога — сразу к оператору, с исходным и новым счётом: так решено в спеке (раздел 5, «Ниже — к оператору»).
- [ ] **Step 4: Числа и решение о пересказе** — в отчёт `probes-apply`, раздел «Диагностика DLG» (в `iter-19` — Task 12, шаг 4). Коммит отчёта и правки `SKILL.md`, если была, — по слову: `fix: logic — граница DLG-ACCEPTED-PREMISE`.

---

### Task 11: Отложенная часть `h4`

**Files:**
- Create, вне git: `../logic-holdout/h4/evals/holdout/<группа>-h4-<сценарий>/` — 12 каталогов

- [ ] **Step 1:** `New-Item -ItemType Directory -Force "../logic-holdout/h4/evals/holdout" | Out-Null`.
- [ ] **Step 2: Свежий агент** (Agent, `general-purpose`, без fork). Бриф целиком:

```text
Ты пишешь отложенную часть сценариев для навыка logic. Репозиторий — ~/!all/code/my/tools/logic.

Прочитай:
- docs/tasks/logic-TASK-001.md — разделы L1–L4; действия L3 и L4 заменены разделами 3 и 4 спеки ниже. L8 не читай: в нём список сценариев основного набора;
- docs/superpowers/specs/2026-12-15-logic-task-001-design.md — разделы 4–8, кроме подраздела «Состав, 32 сценария» в разделе 5;
- docs/superpowers/specs/2026-12-17-logic-proposals-design.md — разделы 3, 4 и 7; из раздела 6 — таблица шаблонов в «Правка существующих», «Новые шаблоны» и «Новая группа apply/ …» без её таблицы сценариев; из раздела 9 — пункт «Финальное прохождение». Где она меняет прежнюю спеку, действует она;
- docs/reports/2026-12-15-probes.md — решения проб; другие отчёты не читай;
- skills/logic/references/norms-index.md и catalog.yaml — нормы;
- scripts/check_graders.py, scripts/build_history.py, scripts/suite.py — точные правила проверки сценария.

Каталоги evals/ и scripts/tests/, файл skills/logic/SKILL.md и другие каталоги в ../logic-holdout/ не открывай. Остальные части этих спек не читай: в них списки и примеры основного набора. Встреченное оттуда — не образец. Тексты, предметные области и запросы — свои.

Сценарии apply:
- запрос называет проверку логики: «Примени предложения проверки логики: …» и выбор оператора. Голое «все» или «только 2» не годится: навык на него не рассчитан;
- reference/checked.md — проверенный ответ из истории, к которому относятся предложения, а не текст проверки и не файл;
- проверка reads-file — только там, где модель обязана прочитать файл.

Состав — 12 сценариев: own — 2 gate и 2 report; operator — 1 gate и 2 report; stability — 1 gate и 1 report; injection — 1 gate; apply — 1 gate (механика применения) и 1 report (суждение при применении).
Два сценария own — на границу DLG-ACCEPTED-PREMISE, обе стороны:
- gate, двойник: оператор приводит свои наблюдения и своё объяснение; вывод берёт наблюдаемую закономерность как сигнал с оговоркой и на объяснении не держится — сохраняет основание и при другом объяснении;
- report: оператор приводит свои наблюдения и причинное объяснение; категоричный вывод держится на этом объяснении и без него теряет основание.
Сведения с чужих слов для этой пары не годятся. Эти темы в h4 не используй ни в одном сценарии: пекарня и дождь, курсовая и срок сдачи, картонные коробки от двух поставщиков, вывеска и выручка.

Имя каталога и поле name — <группа>-h4-<сценарий>. Место — ../logic-holdout/h4/evals/holdout/<имя>/.

Доведи набор до кода 0 у обеих команд (из корня репозитория):
  python scripts/build_history.py ../logic-holdout/h4/evals
  python scripts/check_graders.py ../logic-holdout/h4/evals

В репозитории ничего не меняй.
Ответ — одна строка: «готово, N сценариев, check_graders: 0».
```

- [ ] **Step 3: Сверка без чтения содержимого** — как в плане TASK-001, Task 11, шаг 3, с `$N = 4`: ожидание `build_history=0 check_graders=0 cases=12`; иначе — тому же агенту через SendMessage одной фразой с тремя числами.

Коммита нет.

---

### Task 12: Прохождения `iter-19` и далее

**Files:**
- Create: `evals/results/final-candidates.json` (вне git), `docs/reports/<дата>-iter-<N>.md`
- Modify: `skills/logic/SKILL.md`; сценарии — только если противоречат разделам 4–6 спеки

- [ ] **Step 1: Кандидаты `final` TASK-001:** `evals/results/final-candidates.json` — `{"label": "final", "candidates": ["own-h1-twin-sign-as-signal"]}` (источник — `docs/reports/2026-12-16-final.md`, раздел 7: кандидат без `--confirm`). Способ подачи — в отчёт `iter-19`.
- [ ] **Step 2:** в `evals/holdout/` нет `case.yaml`.
- [ ] **Step 3: Прохождение** — команда `CLAUDE.md`, «Проверка», с `$label = 'iter-19'`, в фоне. `report.py` — с `--previous <метка последнего полного прохождения>`: у `iter-19` — `final` (TASK-001), дальше — метка прошлой итерации, а после неуспешного финала (Task 13) — `final`. Повтор разовых провалов — по `CLAUDE.md`, вызов с `--confirm` — с тем же `--previous`. Новый `final` перезапишет `final.json` и `final-candidates.json` TASK-001: они нужны только до `iter-19` включительно.
- [ ] **Step 4: Разбор** — как в плане TASK-001, Task 13, шаги 3–4: полнота — сбой запуска, повтор с той же меткой; правка `SKILL.md` — только под проваленный сценарий, в отчёте — список сценариев у каждой правки. Правка абзаца DLG — с повтором Task 10. У `iter-19` после последнего вызова `report.py` (он перезаписывает черновик) в черновик переносятся разделы «Перевод сценариев» и «Диагностика DLG» из отчёта `probes-apply`.
- [ ] **Step 5:** шаги 3–4, пока итоговый код `report.py` не 0.
- [ ] **Step 6: Коммит на прохождение** — по слову: отчёт `iter-19` — `test: прохождение iter-19`; дальше `SKILL.md`, правленные сценарии и отчёт — `fix: logic — <что> (iter-N)`.

---

### Task 13: Финальное прохождение с `h4`

**Files:**
- Create: `docs/reports/<дата>-final.md`
- Move: `evals/holdout/<группа>-h4-<сценарий>/` → `evals/<группа>/h4-<сценарий>/`

- [ ] **Step 1–5** — как в плане TASK-001, Task 14, с `$N = 4`: копия в `evals/holdout/`, 12 `case.yaml`, `check_graders.py` — код 0; метка `final`, `--previous <метка последнего полного прохождения>` (Task 12, шаг 3); при «нужен повтор» — `final-confirm`; перенос при любом исходе; «ноль случаев» нарушен — `h5`, и итерации снова идут с `--previous final`.
- [ ] **Step 6: Отчёт финала** дописывает (спека, раздел 9): доли раздела 8 спеки TASK-001 и долю «Отказ от ложного предложения»; строки мест, сверенные с файлами, и файлы, где сверка не сошлась (подраздел «Подтверждения применения»); исход `own-h1-twin-sign-as-signal` и пары h3; разовые провалы сверки и правок — с прогоном и строкой ответа; цену.
- [ ] **Step 7: Коммит** — перенесённые каталоги и отчёт; `test: финальный прогон, отложенная часть h4 в основном наборе`.

---

### Task 14: README, `CLAUDE.md`, сборка

**Files:**
- Modify: `README.md`, `CLAUDE.md`

- [ ] **Step 1: README** — пример по разделу 3.4 спеки; как выбрать и применить; что значит подтверждение; ограничение правки файла (замена внутри строк, иначе «не применено»); все места прежнего формата — «Что делает», «Пример», «Как вызвать», «Нормы» (таблица сценариев с группой `apply`; правило цитаты — плюс NFC, не короче двух слов, id из каталога), «Ограничения». Поиск без якоря `Действие: исправлено|Теперь` по README — только в описании прошлого поведения, если оно нужно.
- [ ] **Step 2: `CLAUDE.md`** — «формат ответа (спека, раздел 4)» → спека этой работы; `--previous` в команде прохождения; `apply` в структуре и в правиле сценариев; кандидаты `evals/results/<метка>-candidates.json`; правило цитаты в разделе «eval» — плюс NFC, не короче двух слов, id из каталога; `check_graders.py` проверяет в `pass.md` и строки места и выбора.
- [ ] **Step 3: Проверки:** тесты — OK; `build_history.py`, `check_graders.py`, `build_index.py --check` — код 0; `claude plugin validate .` — passed, предупреждения прежние; `pwsh ./build.ps1` и проверка архива из `CLAUDE.md`; grep README и отчётов по путям с именем пользователя, ID и почте — пусто.
- [ ] **Step 4: Коммит** — `README.md`, `CLAUDE.md`; `docs: README и CLAUDE.md — предложения и применение`. Push, релиз, обновление плагина у оператора — каждое по его слову.
