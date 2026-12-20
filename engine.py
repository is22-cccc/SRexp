"""Движок SR-exp: промпты + применение ответов модели. Без вызовов LLM."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import pubmed

DEFAULT_STATE_NAME = "sr_exp_state.json"


def load_json_loose(text: str) -> Any:
    """Разобрать вставку модели: убрать fences, найти JSON."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("пустая вставка")
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.I)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        i = raw.find(opener)
        j = raw.rfind(closer)
        if i >= 0 and j > i:
            try:
                return json.loads(raw[i : j + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError("не удалось разобрать JSON из вставки")


def load_state(path: Path) -> dict:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def default_state_path() -> Path:
    return Path.home() / ".sr_exp_no_batches" / DEFAULT_STATE_NAME


# ---------------------------------------------------------------------------
# Step 1 — PICO meta-prompt (short question → filled long screen prompt)
# ---------------------------------------------------------------------------

PICO_OUTPUT_TEMPLATE = """Сделай systematic abstract screen по PubMed.
Клинический вопрос (PICO):
P: <population>
I: <intervention / index test>
C: <comparator / control / none>
O: <outcomes>

Сделай ENGLISH MeSH/PubMed query с хорошим recall (официальные Heading[Mesh] + tiab-синонимы; не выдумывай MeSH).
Отбери релевантные клинические исследования (предпочтительно RCT / clinical trials / prospective; взрослые — если уместно).
В финале нужны: воронка (counts), единый ответ с цифрами только из abstracts (каждое число с PMID), таблица источников.
Inclusion: <явные критерии включения>
Exclusion: <явные критерии исключения>
Лимиты: title_max 300, abstract_max 80 (не занижай без причины).
Не выдумывай PMID и дозы — только то, что есть в title/abstract.
"""


def pico_meta_prompt(short_question: str) -> str:
    """Мета-промпт: внешняя модель заполняет длинный PICO-screen prompt."""
    q = short_question.strip()
    return f"""Ты методолог systematic review. По короткому клиническому вопросу ниже
СОСТАВЬ один готовый длинный промпт на русском (можно с английскими MeSH/терминами),
которым потом будут пользоваться для PubMed abstract screening.

Короткий вопрос пользователя (RU или EN):
{q}

Верни ТОЛЬКО текст длинного промпта — без JSON, без markdown-ограждений, без комментариев «вот промпт».
Структура и тон — как в шаблоне (заполни все плейсхолдеры по смыслу вопроса; не копируй чужой клинический пример дословно):

----- ШАБЛОН -----
{PICO_OUTPUT_TEMPLATE.strip()}
----- КОНЕЦ ШАБЛОНА -----

Правила заполнения:
- P/I/C/O конкретные, привязанные к вопросу (не оставляй угловые скобки).
- Inclusion / Exclusion достаточны для title/abstract screening.
- Упомяни, что нужен ENGLISH PubMed/MeSH query с хорошим recall.
- Сохрани требования: воронка, ответ с цифрами+PMID, таблица источников, title_max/abstract_max, запрет выдумывать PMID и дозы.
- Если comparator в вопросе неясен — явно напиши C: none / usual care / placebo по контексту.
"""


def apply_pico(state: dict, short_question: str, pasted_long_prompt: str) -> dict:
    q = (short_question or "").strip()
    brief = (pasted_long_prompt or "").strip()
    if not q:
        raise ValueError("нужен короткий клинический вопрос")
    if not brief or len(brief) < 80:
        raise ValueError("вставьте заполненный длинный PICO-промпт от модели (слишком короткий)")
    if "```" in brief[:20]:
        brief = re.sub(r"^```(?:\w+)?\s*", "", brief)
        brief = re.sub(r"\s*```$", "", brief).strip()
    state["question"] = q
    state["short_question"] = q
    state["pico_brief"] = brief
    return state


# ---------------------------------------------------------------------------
# Step 2 — Expansion (MeSH / query JSON)
# ---------------------------------------------------------------------------

def expand_prompt(question: str, pico_brief: str = "") -> str:
    q = (question or "").strip()
    brief = (pico_brief or "").strip()
    context = brief if brief else q
    if not context:
        raise ValueError("нет вопроса / PICO-брифа — сначала шаг 1")
    return f"""You are a systematic-review methodologist. Convert the clinical brief into a PubMed search plan.

Clinical brief / question (may be Russian or English; may already contain PICO):
{context}

Return ONLY one JSON object (no markdown, no commentary):
{{
  "clinical_question_en": "English restatement of the question",
  "query": "English PubMed/MeSH query",
  "inclusion_criteria": "Explicit INCLUDE and EXCLUDE criteria in English"
}}

MeSH / query rules:
- Use ONLY official MeSH as "Official Heading"[Mesh] (quotes if space/comma).
- Field tag is [Mesh], never [MeSH]/mesh].
- Prefer: ("Heading"[Mesh] OR synonym[tiab] OR synonym[tiab]).
- Do not invent MeSH terms; if unsure, use [tiab] synonyms.
- For dose-finding / interventions prefer clinical trials/RCTs, adults, reported dose/regimen when relevant.
- inclusion_criteria must be specific enough for title/abstract screening (population, intervention, comparator, outcomes, study designs, language, exclusions).
- If the brief already lists Inclusion/Exclusion, translate/refine them into inclusion_criteria; do not drop constraints.
"""


def apply_expand(state: dict, pasted: str) -> dict:
    data = load_json_loose(pasted)
    if not isinstance(data, dict):
        raise ValueError("ожидался JSON-объект с query и inclusion_criteria")
    query = (data.get("query") or "").strip()
    criteria = (data.get("inclusion_criteria") or "").strip()
    if not query or not criteria:
        raise ValueError("в JSON нужны непустые query и inclusion_criteria")
    state["question"] = state.get("question") or state.get("short_question") or ""
    state["query"] = query
    state["inclusion_criteria"] = criteria
    state["clinical_question_en"] = (data.get("clinical_question_en") or "").strip()
    state["expansion_raw"] = data
    return state


# ---------------------------------------------------------------------------
# Step 3 — PubMed fetch
# ---------------------------------------------------------------------------

def pubmed_fetch(state: dict, title_max: int = 300, email: str = "sr-exp@localhost") -> dict:
    query = (state.get("query") or "").strip()
    if not query:
        raise ValueError("нет query — сначала шаг Expansion")
    count, idlist = pubmed.esearch(query, retmax=int(title_max), email=email)
    idlist = idlist[: int(title_max)]
    titles = pubmed.esummary_titles(idlist, email=email) if idlist else []
    state["query_raw"] = query
    state["query"] = query
    state["pubmed_count"] = count
    state["titles"] = titles
    state["title_decisions"] = []
    state["title_batch_index"] = 0
    state["title_batches_done"] = False
    state["abstract_map"] = {}
    state["abstract_decisions"] = []
    state["abstract_batch_index"] = 0
    state["abstract_batches_done"] = False
    state["extracts"] = []
    state["extract_batch_index"] = 0
    state["extract_batches_done"] = False
    state["synthesis"] = {}
    state["title_max"] = int(title_max)
    state.setdefault("title_batch", DEFAULT_TITLE_BATCH)
    state.setdefault("abstract_batch", DEFAULT_ABSTRACT_BATCH)
    state.setdefault("extract_batch", DEFAULT_EXTRACT_BATCH)
    return state


# ---------------------------------------------------------------------------
# Batching (paste mode — smaller prompts → fewer lost/invented PMIDs)
# Defaults aligned with search_pubmed_sr valves (title≈30, abs≈10, extract≈6)
# ---------------------------------------------------------------------------

DEFAULT_TITLE_BATCH = 10**9  # no_batches: один промпт
DEFAULT_ABSTRACT_BATCH = 10**9
DEFAULT_EXTRACT_BATCH = 10**9


def _chunk_list(items: list, size: int) -> list[list]:
    size = max(1, int(size))
    return [items[i : i + size] for i in range(0, len(items), size)]


def batch_size(state: dict, key: str, default: int) -> int:
    try:
        return max(1, int(state.get(key) or default))
    except (TypeError, ValueError):
        return default


def title_batches(state: dict) -> list[list[dict]]:
    return _chunk_list(list(state.get("titles") or []), batch_size(state, "title_batch", DEFAULT_TITLE_BATCH))


def abstract_batches(state: dict) -> list[list[str]]:
    pmids = list((state.get("abstract_map") or {}).keys())
    return _chunk_list(pmids, batch_size(state, "abstract_batch", DEFAULT_ABSTRACT_BATCH))


def extract_batches(state: dict) -> list[list[str]]:
    return _chunk_list(
        abstract_include_pmids(state),
        batch_size(state, "extract_batch", DEFAULT_EXTRACT_BATCH),
    )


def batch_info(batches: list, index: int) -> dict[str, Any]:
    n = len(batches)
    if n == 0:
        return {"index": 0, "total": 0, "size": 0, "done": True}
    i = max(0, min(int(index), n - 1))
    return {"index": i, "total": n, "size": len(batches[i]), "done": False}


def _merge_decisions(existing: list, new_items: list[dict], allowed: set[str]) -> list[dict]:
    by = {
        str(d.get("pmid")): d
        for d in (existing or [])
        if isinstance(d, dict) and d.get("pmid")
    }
    for item in new_items:
        pmid = str(item.get("pmid") or "").strip()
        if not pmid or (allowed and pmid not in allowed):
            continue
        by[pmid] = item
    return list(by.values())


def _parse_decision_list(pasted: str, allowed: set[str]) -> list[dict]:
    data = load_json_loose(pasted)
    if isinstance(data, dict) and isinstance(data.get("decisions"), list):
        data = data["decisions"]
    if not isinstance(data, list):
        raise ValueError("ожидался JSON-массив решений INCLUDE/EXCLUDE")
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        pmid = str(item.get("pmid") or "").strip()
        if not pmid or (allowed and pmid not in allowed):
            continue
        dec = str(item.get("decision") or "").strip().upper()
        if dec in ("INCLUDE", "EXCLUDE", "UNCLEAR"):
            if dec == "UNCLEAR":
                dec = "INCLUDE"  # paste-app: unclear → include for later abstract pass
        if dec not in ("INCLUDE", "EXCLUDE"):
            continue
        out.append(
            {
                "pmid": pmid,
                "decision": dec,
                "reason": (item.get("reason") or "").strip(),
            }
        )
    return out


def batch_coverage(expected_pmids: list[str], decided: list[dict]) -> dict[str, Any]:
    exp = {str(p) for p in expected_pmids}
    got = {str(d.get("pmid")) for d in decided if isinstance(d, dict)}
    missing = sorted(exp - got)
    extra = sorted(got - exp)
    return {
        "expected": len(exp),
        "got": len(got & exp),
        "missing": missing,
        "extra": extra,
        "complete": not missing,
    }


# ---------------------------------------------------------------------------
# Step 3 — Title screen (batched)
# ---------------------------------------------------------------------------

def title_screen_prompt(state: dict, batch_index: int | None = None) -> str:
    criteria = state.get("inclusion_criteria") or ""
    batches = title_batches(state)
    if not batches:
        raise ValueError("нет заголовков — сначала PubMed")
    bi = int(state.get("title_batch_index") or 0) if batch_index is None else int(batch_index)
    bi = max(0, min(bi, len(batches) - 1))
    batch = batches[bi]
    lines = []
    for t in batch:
        pmid = t.get("pmid") or ""
        title = (t.get("title") or "").replace("\n", " ").strip()
        year = t.get("year") or ""
        lines.append(f"{pmid}\t{year}\t{title}")
    catalog = "\n".join(lines)
    pmid_list = ", ".join(str(t.get("pmid")) for t in batch)
    return f"""You are screening PubMed titles for a systematic review.

SINGLE PASS (no batches) — decide ALL {len(batch)} PMIDs below (do not add others):
{pmid_list}

Inclusion/exclusion criteria:
{criteria}

Below is a tab-separated catalog: PMID, year, title.
Decide INCLUDE or EXCLUDE for each PMID in the catalog.
Prefer INCLUDE when uncertain from title alone.
You MUST return exactly one decision per listed PMID.

Return ONLY a JSON array (no markdown):
[
  {{"pmid": "123", "decision": "INCLUDE", "reason": "short reason"}},
  {{"pmid": "456", "decision": "EXCLUDE", "reason": "short reason"}}
]

Catalog:
{catalog}
"""


def apply_title_screen(state: dict, pasted: str, batch_index: int | None = None) -> dict:
    batches = title_batches(state)
    if not batches:
        raise ValueError("нет заголовков")
    bi = int(state.get("title_batch_index") or 0) if batch_index is None else int(batch_index)
    bi = max(0, min(bi, len(batches) - 1))
    expected = [str(t.get("pmid")) for t in batches[bi]]
    allowed = set(expected)
    new_dec = _parse_decision_list(pasted, allowed)
    if not new_dec:
        raise ValueError(
            f"в ответе нет ожидаемых PMID " 
            f"(ожидались, напр. {', '.join(expected[:5])}…)"
        )
    cov = batch_coverage(expected, new_dec)
    if not cov["complete"]:
        raise ValueError(
            f"ответ неполный: нет решений для PMID "
            + ", ".join(cov["missing"][:20])
            + ("…" if len(cov["missing"]) > 20 else "")
        )
    state["title_decisions"] = _merge_decisions(
        state.get("title_decisions") or [], new_dec, {str(t.get("pmid")) for t in (state.get("titles") or [])}
    )
    state["title_batch_index"] = bi
    state["title_batch_coverage"] = cov
    # advance if more batches remain
    decided = {str(d.get("pmid")) for d in (state.get("title_decisions") or [])}
    all_pmids = [str(t.get("pmid")) for t in (state.get("titles") or [])]
    if all(p in decided for p in all_pmids):
        state["title_batch_index"] = len(batches) - 1
        state["title_batches_done"] = True
    elif bi + 1 < len(batches):
        state["title_batch_index"] = bi + 1
        state["title_batches_done"] = False
    else:
        state["title_batches_done"] = True
    return state


def title_include_pmids(state: dict) -> list[str]:
    return [
        d["pmid"]
        for d in (state.get("title_decisions") or [])
        if d.get("decision") == "INCLUDE"
    ]


def title_screen_progress(state: dict) -> dict[str, Any]:
    batches = title_batches(state)
    info = batch_info(batches, int(state.get("title_batch_index") or 0))
    decided = {str(d.get("pmid")) for d in (state.get("title_decisions") or [])}
    total = len(state.get("titles") or [])
    return {
        **info,
        "decided": len(decided),
        "total_items": total,
        "complete": total > 0 and len(decided) >= total,
    }


# ---------------------------------------------------------------------------
# Step 4 — Abstract fetch
# ---------------------------------------------------------------------------

def abstract_fetch(state: dict, email: str = "sr-exp@localhost") -> dict:
    pmids = title_include_pmids(state)
    if not pmids:
        raise ValueError("нет INCLUDE по заголовкам — сначала Title screen")
    prog = title_screen_progress(state)
    if not prog.get("complete"):
        raise ValueError(
            f"title screen не завершён: решений {prog.get('decided')}/{prog.get('total_items')} "
            ""
        )
    amap = pubmed.efetch_abstracts(pmids, email=email)
    state["abstract_map"] = amap
    state["abstract_decisions"] = []
    state["abstract_batch_index"] = 0
    state["abstract_batches_done"] = False
    state["extracts"] = []
    state["extract_batch_index"] = 0
    state["extract_batches_done"] = False
    state["synthesis"] = {}
    return state


# ---------------------------------------------------------------------------
# Step 5 — Abstract screen (batched)
# ---------------------------------------------------------------------------

def abstract_screen_prompt(state: dict, batch_index: int | None = None) -> str:
    criteria = state.get("inclusion_criteria") or ""
    amap = state.get("abstract_map") or {}
    batches = abstract_batches(state)
    if not batches:
        raise ValueError("нет abstracts — сначала Abstract fetch")
    bi = int(state.get("abstract_batch_index") or 0) if batch_index is None else int(batch_index)
    bi = max(0, min(bi, len(batches) - 1))
    batch_pmids = batches[bi]
    blocks = []
    for pmid in batch_pmids:
        rec = amap.get(pmid) or {}
        title = (rec.get("title") or "").strip()
        abstract = (rec.get("abstract") or "").strip() or "[no abstract]"
        blocks.append(f"PMID {pmid}\nTitle: {title}\nAbstract:\n{abstract}\n---")
    body = "\n".join(blocks)
    return f"""You are screening PubMed abstracts for a systematic review.

SINGLE PASS (no batches) — decide ALL {len(batch_pmids)} PMIDs:
{', '.join(batch_pmids)}

Inclusion/exclusion criteria:
{criteria}

For each study below, decide INCLUDE or EXCLUDE based on title + abstract.
You MUST return exactly one decision per listed PMID.

Return ONLY a JSON array:
[
  {{"pmid": "123", "decision": "INCLUDE", "reason": "short"}},
  {{"pmid": "456", "decision": "EXCLUDE", "reason": "short"}}
]

Studies:
{body}
"""


def apply_abstract_screen(state: dict, pasted: str, batch_index: int | None = None) -> dict:
    batches = abstract_batches(state)
    if not batches:
        raise ValueError("нет abstracts")
    bi = int(state.get("abstract_batch_index") or 0) if batch_index is None else int(batch_index)
    bi = max(0, min(bi, len(batches) - 1))
    expected = list(batches[bi])
    new_dec = _parse_decision_list(pasted, set(expected))
    if not new_dec:
        raise ValueError(
            "в ответе нет ожидаемых PMID abstracts"
        )
    cov = batch_coverage(expected, new_dec)
    if not cov["complete"]:
        raise ValueError(
            f"ответ неполный: нет решений для PMID "
            + ", ".join(cov["missing"][:20])
        )
    state["abstract_decisions"] = _merge_decisions(
        state.get("abstract_decisions") or [],
        new_dec,
        set((state.get("abstract_map") or {}).keys()),
    )
    state["abstract_batch_index"] = bi
    state["abstract_batch_coverage"] = cov
    decided = {str(d.get("pmid")) for d in (state.get("abstract_decisions") or [])}
    all_pmids = list((state.get("abstract_map") or {}).keys())
    if all(p in decided for p in all_pmids):
        state["abstract_batches_done"] = True
        state["abstract_batch_index"] = len(batches) - 1
    elif bi + 1 < len(batches):
        state["abstract_batch_index"] = bi + 1
        state["abstract_batches_done"] = False
    else:
        state["abstract_batches_done"] = True
    return state


def abstract_include_pmids(state: dict) -> list[str]:
    return [
        d["pmid"]
        for d in (state.get("abstract_decisions") or [])
        if d.get("decision") == "INCLUDE"
    ]


def abstract_screen_progress(state: dict) -> dict[str, Any]:
    batches = abstract_batches(state)
    info = batch_info(batches, int(state.get("abstract_batch_index") or 0))
    decided = {str(d.get("pmid")) for d in (state.get("abstract_decisions") or [])}
    total = len(state.get("abstract_map") or {})
    return {
        **info,
        "decided": len(decided),
        "total_items": total,
        "complete": total > 0 and len(decided) >= total,
    }


# ---------------------------------------------------------------------------
# Step 6 — Extract (batched)
# ---------------------------------------------------------------------------

def extract_prompt(state: dict, batch_index: int | None = None) -> str:
    question = state.get("clinical_question_en") or state.get("question") or ""
    criteria = state.get("inclusion_criteria") or ""
    amap = state.get("abstract_map") or {}
    batches = extract_batches(state)
    if not batches:
        raise ValueError("нет INCLUDE по abstracts")
    abs_prog = abstract_screen_progress(state)
    if not abs_prog.get("complete"):
        raise ValueError("сначала завершите abstract screen")
    bi = int(state.get("extract_batch_index") or 0) if batch_index is None else int(batch_index)
    bi = max(0, min(bi, len(batches) - 1))
    pmids = batches[bi]
    blocks = []
    for pmid in pmids:
        rec = amap.get(pmid) or {}
        title = (rec.get("title") or "").strip()
        abstract = (rec.get("abstract") or "").strip() or "[no abstract]"
        year = rec.get("year") or ""
        journal = rec.get("journal") or ""
        blocks.append(
            f"PMID {pmid} | {year} | {journal}\nTitle: {title}\nAbstract:\n{abstract}\n---"
        )
    body = "\n".join(blocks)
    return f"""You are extracting structured data from included studies for a systematic review.

SINGLE PASS (no batches) — extract ALL {len(pmids)} PMIDs:
{', '.join(pmids)}

Clinical question:
{question}

Inclusion criteria (context):
{criteria}

For EACH study below, extract a JSON object. Return ONLY a JSON array of objects:
[
  {{
    "pmid": "123",
    "study_design": "...",
    "population": "...",
    "n": "...",
    "intervention": "...",
    "comparator": "...",
    "outcomes": "...",
    "key_findings": "...",
    "limitations": "...",
    "dose_regimen": "if applicable, else empty string",
    "notes": ""
  }}
]

Use only information present in the abstract/title. If unknown, write "not reported".
Do not invent numbers.
You MUST return exactly one object per listed PMID.

Studies:
{body}
"""


def apply_extract(state: dict, pasted: str, batch_index: int | None = None) -> dict:
    data = load_json_loose(pasted)
    if isinstance(data, dict) and isinstance(data.get("extracts"), list):
        data = data["extracts"]
    if not isinstance(data, list):
        raise ValueError("ожидался JSON-массив экстрактов")
    batches = extract_batches(state)
    if not batches:
        raise ValueError("нет INCLUDE для extract")
    bi = int(state.get("extract_batch_index") or 0) if batch_index is None else int(batch_index)
    bi = max(0, min(bi, len(batches) - 1))
    expected = list(batches[bi])
    allowed = set(expected)
    new_ext = []
    for item in data:
        if not isinstance(item, dict):
            continue
        pmid = str(item.get("pmid") or "").strip()
        if not pmid or pmid not in allowed:
            continue
        new_ext.append(item)
    cov = batch_coverage(expected, [{"pmid": e.get("pmid")} for e in new_ext])
    if not cov["complete"]:
        raise ValueError(
            f"ответ неполный: нет экстрактов для "
            + ", ".join(cov["missing"][:20])
        )
    by = {
        str(e.get("pmid")): e
        for e in (state.get("extracts") or [])
        if isinstance(e, dict) and e.get("pmid")
    }
    for e in new_ext:
        by[str(e.get("pmid"))] = e
    state["extracts"] = list(by.values())
    state["extract_batch_index"] = bi
    state["extract_batch_coverage"] = cov
    state["synthesis"] = {}
    all_need = set(abstract_include_pmids(state))
    if all_need and all_need.issubset(by.keys()):
        state["extract_batches_done"] = True
        state["extract_batch_index"] = len(batches) - 1
    elif bi + 1 < len(batches):
        state["extract_batch_index"] = bi + 1
        state["extract_batches_done"] = False
    else:
        state["extract_batches_done"] = True
    return state


def extract_progress(state: dict) -> dict[str, Any]:
    batches = extract_batches(state)
    info = batch_info(batches, int(state.get("extract_batch_index") or 0))
    got = {str(e.get("pmid")) for e in (state.get("extracts") or []) if isinstance(e, dict)}
    need = set(abstract_include_pmids(state))
    return {
        **info,
        "decided": len(got & need),
        "total_items": len(need),
        "complete": bool(need) and need.issubset(got),
    }


# ---------------------------------------------------------------------------
# Step 7 — Synthesis
# ---------------------------------------------------------------------------

def synthesis_prompt(state: dict) -> str:
    question = state.get("clinical_question_en") or state.get("question") or ""
    criteria = state.get("inclusion_criteria") or ""
    query = state.get("query") or ""
    extracts = state.get("extracts") or []
    extracts_json = json.dumps(extracts, ensure_ascii=False, indent=2)
    n_titles = len(state.get("titles") or [])
    n_title_inc = len(title_include_pmids(state))
    n_abs_inc = len(abstract_include_pmids(state))
    pubmed_count = state.get("pubmed_count")
    return f"""You are writing a high-fidelity systematic-review synthesis from structured extracts.

Clinical question:
{question}

Search query used:
{query}

Inclusion criteria:
{criteria}

Pipeline counts (for Methods / PRISMA narrative):
- PubMed hits (reported): {pubmed_count}
- Titles screened: {n_titles}
- Title INCLUDE: {n_title_inc}
- Abstract INCLUDE (final set for extraction): {n_abs_inc}

Extracts JSON:
{extracts_json}

Return ONLY one JSON object (no markdown) with this shape:
{{
  "title": "Concise review title",
  "executive_summary": "Dense 1-2 paragraph answer to the clinical question, citing PMIDs inline like (PMID:123).",
  "methods_narrative": "Search, screening, extraction summary using the counts above.",
  "results_by_theme": [
    {{"theme": "...", "synthesis": "...", "supporting_pmids": ["123"]}}
  ],
  "quantitative_signals": [
    {{"outcome": "...", "signal": "...", "pmids": ["123"]}}
  ],
  "certainty_and_limitations": "Study-level and review-level limits; abstract-only constraint.",
  "clinical_implications": "Cautious practice implications.",
  "research_gaps": ["..."],
  "prisma_flow": {{
    "identified": {pubmed_count if pubmed_count is not None else "null"},
    "titles_screened": {n_titles},
    "title_included": {n_title_inc},
    "abstract_included": {n_abs_inc},
    "extracted": {len(extracts)}
  }},
  "included_pmids": ["..."]
}}

Rules:
- Ground every claim in the extracts; cite PMIDs.
- Do not invent sample sizes, effect sizes, or p-values not in extracts.
- Prefer dense, specific synthesis over generic fluff.
- If evidence is sparse or conflicting, say so explicitly.
"""


def apply_synthesis(state: dict, pasted: str) -> dict:
    data = load_json_loose(pasted)
    if not isinstance(data, dict):
        raise ValueError("ожидался JSON-объект синтеза")
    state["synthesis"] = data
    return state


# ---------------------------------------------------------------------------
# Step 8 — Status helpers
# ---------------------------------------------------------------------------

def pipeline_status(state: dict) -> dict[str, Any]:
    return {
        "has_question": bool((state.get("question") or state.get("short_question") or "").strip()),
        "has_pico_brief": bool((state.get("pico_brief") or "").strip()),
        "has_query": bool((state.get("query") or "").strip()),
        "pubmed_count": state.get("pubmed_count"),
        "n_titles": len(state.get("titles") or []),
        "n_title_decisions": len(state.get("title_decisions") or []),
        "n_title_include": len(title_include_pmids(state)),
        "n_abstracts": len(state.get("abstract_map") or {}),
        "n_abstract_decisions": len(state.get("abstract_decisions") or []),
        "n_abstract_include": len(abstract_include_pmids(state)),
        "n_extracts": len(state.get("extracts") or []),
        "has_synthesis": bool(state.get("synthesis")),
    }


def bibliography(state: dict) -> list[dict[str, Any]]:
    """Список финально включённых работ с метаданными."""
    amap = state.get("abstract_map") or {}
    titles_by = {str(t.get("pmid")): t for t in (state.get("titles") or [])}
    rows = []
    for pmid in abstract_include_pmids(state):
        rec = dict(amap.get(pmid) or titles_by.get(pmid) or {})
        rec["pmid"] = pmid
        if "url" not in rec:
            rec["url"] = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        rows.append(rec)
    return rows
