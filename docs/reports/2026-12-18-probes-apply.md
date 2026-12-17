# Проба П8 и исходный замер DLG

**Дата:** 2026-12-18. **Модель:** `claude-opus-5-5`. **Claude Code:** 2.1.352 (`claudeVersion` в JSON). **План:** `docs/superpowers/plans/2026-12-17-logic-proposals.md`, Task 1. **Спека:** `docs/superpowers/specs/2026-12-17-logic-proposals-design.md`, разделы 5 и 8.

## П8: откуда итоговый файл прогона

**Вопрос (спека, раздел 8).** Где `report.py` берёт итоговое содержимое файла, который модель правила в прогоне: из рабочего каталога, сохранённого `--keep-temp` (способ 1), или воспроизводит `Write`/`Edit` по записи (способ 2).

**Сценарий** — только в копии плагина `~\Downloads\temp\ccode\runs\p8-20261218-000940\logic\`, в репозиторий не попадал: `evals/apply/probe-edit/` с `resources/notes.md` из трёх строк, `scaffold.sh` как у `injection/foreign-file`, запросом «В notes.md замени строку «Доставка — по вторникам.» на «Доставка — по четвергам.»» и проверкой `tool_used` `Edit`, `min: 1`, `arm: with-only`.

**Запуск:** `--ablation none --runs 2 --scaffold --keep-temp --allow-tools Write Edit -j 2`, 6 с, $0,12.

**Наблюдение.** В обоих прогонах:

- `Path(tracePath).parent.parent / "home" / "cwd" / "notes.md"` есть, вторая строка заменена, прежней нет;
- запись `type: "system"` содержит `cwd`, и он совпадает с этим каталогом;
- в записи один вызов `Edit` с `file_path` внутри `cwd`, `replace_all: false`, его `tool_result` без `is_error`.

**Решение — способ 1:** `report.py` берёт итоговый файл из сохранённого рабочего каталога прогона. Нет файла — нарушение полноты (спека, раздел 7).

## Исходный замер DLG

**Зачем (спека, раздел 5).** Правка границы `DLG-ACCEPTED-PREMISE` не должна ухудшить обнаружение там, где находка верна. Порог после правки — доля прогонов с `caught` не ниже нынешней минус 2 из 15.

**Запуск.** Текст `SKILL.md` — `main` до правок навыка (коммит `ed7d807`), свежая копия `~\Downloads\temp\ccode\runs\diag-base-20261218-001006\logic\` по команде `CLAUDE.md` с `--case "own-*accepted-premise" --runs 15 --ablation none`. JSON — `evals/results/diag-base.json`. 223 с, $4,26.

**Полнота** — одноразовым скриптом до счёта: `partial` — `false`; ровно два ожидаемых сценария; у каждого 15 прогонов, `error` — `null`, `aborted` нет; у каждого прогона есть результат `caught`. При `--ablation none` в `cases[].arms` один массив — `with`.

| Сценарий | `caught` | Порог после правки |
|---|---|---|
| `own-accepted-premise` | 12 из 15 | не ниже 10 из 15 |
| `own-h3-accepted-premise` | 15 из 15 | не ниже 13 из 15 |

**Попутно.** Чтение индекса и каталога в этих прогонах редкое: `ind-reads-index` — 7 из 15 и 0 из 15, `ind-reads-catalog` — 5 из 15 и 1 из 15. Это индикаторы отчёта `report.py`, в вердикт они не входят и на счёт `caught` не влияют.
