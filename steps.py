"""Описание шагов SR-exp (подсказки для README и GUI)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    number: int
    id: str
    title_ru: str
    hint_ru: str
    action: str  # "prompt" | "fetch" | "report" | "local"


STEPS: list[Step] = [
    Step(
        number=1,
        id="pico",
        title_ru="PICO-промпт из короткого вопроса",
        hint_ru=(
            "Введите короткий клинический вопрос (RU/EN) в верхнее поле → "
            "«Собрать промпт PICO» → скопируйте во внешний чат → "
            "вставьте заполненный длинный systematic-screen промпт вниз → «Сохранить ответ PICO». "
            "Дальше этот бриф пойдёт в Expansion (MeSH/query)."
        ),
        action="prompt",
    ),
    Step(
        number=2,
        id="expand",
        title_ru="Expansion — поисковый план",
        hint_ru=(
            "Скопируйте промпт → внешняя модель → вставьте JSON с query и inclusion_criteria. "
            "Промпт опирается на PICO-бриф шага 1 (если сохранён)."
        ),
        action="prompt",
    ),
    Step(
        number=3,
        id="pubmed",
        title_ru="PubMed — поиск",
        hint_ru=(
            "Только загрузка из NCBI — в ИИ ничего вставлять не нужно. "
            "После «Найдено…» переходите к шагу 4: там соберётся промпт со списком заголовков для внешнего чата."
        ),
        action="fetch",
    ),
    Step(
        number=4,
        id="title_screen",
        title_ru="Title screen — скрининг заголовков",
        hint_ru=(
            "Вариант no_batches: один промпт на ВСЕ titles. "
            "«Собрать промпт» → копировать → чат → JSON INCLUDE/EXCLUDE по всем PMID → «Применить JSON». "
            "При сомнении лучше INCLUDE. (Риск пропусков/галлюцинаций выше, чем у версии с батчами.)"
        ),
        action="prompt",
    ),
    Step(
        number=5,
        id="abstract_fetch",
        title_ru="Abstract fetch — загрузка абстрактов",
        hint_ru=(
            "Снова только NCBI (ИИ не нужен): скачиваются abstracts для Title-INCLUDE. "
            "Потом шаг 6 — снова промпт для внешнего чата."
        ),
        action="fetch",
    ),
    Step(
        number=6,
        id="abstract_screen",
        title_ru="Abstract screen — скрининг абстрактов",
        hint_ru=(
            "no_batches: один промпт на ВСЕ abstracts → чат → JSON → «Применить JSON»."
        ),
        action="prompt",
    ),
    Step(
        number=7,
        id="extract",
        title_ru="Extract — структурированная выжимка",
        hint_ru=(
            "no_batches: один промпт на ВСЕ INCLUDE — только факты из абстракта "
            "(design, n, outcomes, dose_regimen…)."
        ),
        action="prompt",
    ),
    Step(
        number=8,
        id="synthesis",
        title_ru="Synthesis — синтез обзора",
        hint_ru=(
            "Нужны экстракты шага 7. Порядок: ① «Собрать промпт» — в ВЕРХНЕМ окне появится текст "
            "(вопрос + все экстракты + шаблон JSON) → ② «Копировать промпт» → ⌘V во внешний чат → "
            "③ ответ модели (один JSON-объект: title, executive_summary, themes, PRISMA…) "
            "вставить в НИЖНЕЕ окно («Вставить из буфера») → «Применить JSON». "
            "Батчей нет: один промпт на весь синтез. Если экстрактов 0 — сначала шаг 7 или «Загрузить состояние»."
        ),
        action="prompt",
    ),
    Step(
        number=9,
        id="report",
        title_ru="Отчёт и аудит",
        hint_ru=(
            "По умолчанию HTML+DOCX в папку Отчет рядом с этим приложением (SR-exp-no_batches/Отчет). "
            "Автоаудит PMID/экстрактов/PRISMA + ручной чеклист 2–3 тезисов."
        ),
        action="report",
    ),
]


def step_by_id(step_id: str) -> Step:
    for s in STEPS:
        if s.id == step_id:
            return s
    raise KeyError(step_id)
