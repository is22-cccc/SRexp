# SR-exp-no_batches

Та же пошаговая программа systematic review (9 шагов, без встроенной ИИ), что и основная **SR-exp**, но **без нарезки на батчи**.

На шагах Title screen / Abstract screen / Extract собирается **один большой промпт** на весь список. Удобно для коротких выборок; на сотнях titles риск пропусков и галлюцинаций у модели выше — для этого есть соседняя папка с батчами.

## Отличия от основной SR-exp

| | SR-exp (батчи) | SR-exp-no_batches |
|---|---|---|
| Titles / abstracts / extract | ~30 / ~10 / ~6 | всё сразу |
| Состояние | `~/.sr_exp/` | `~/.sr_exp_no_batches/` |
| Отчёты | `~/Desktop/SR-exp/Отчет/` | `…/SR-exp-no_batches/Отчет/` |

## Запуск (Mac)

Из этой папки:

- двойной клик **`Запуск SR-exp-no_batches.command`**
- или **`SR-exp-no_batches.app`**
- или `./run.sh` / `python3 -m sr_exp_app`

Нужен Python 3.10+ с **tkinter**.

## Шаги

Те же 9: PICO → Expansion → PubMed → Title screen → Abstract fetch → Abstract screen → Extract → Synthesis → Отчёт/аудит.

Подсказки — в окне под заголовком шага. Копирование промпта → внешний чат → «Вставить из буфера» → «Применить JSON».

## Лицензия

MIT — см. [LICENSE](LICENSE).
