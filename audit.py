"""Пост-аудит финального отчёта SR-exp (без вызова модели)."""
from __future__ import annotations

import json
import re
from typing import Any

PMID_RE = re.compile(r"\bPMID[:\s#]*(\d{1,9})\b", re.I)
BARE_PMID_KEY = re.compile(r"^\d{1,9}$")

HUMAN_CHECKLIST = [
    "Выберите 2–3 ключевых тезиса из executive summary / answer_ru.",
    "Сверьте каждый тезис с abstracts и экстрактами указанных PMID (цифры, дозы, N).",
    "Если тезис опирается на данные вне абстракта — пометьте как требующий full text.",
    "Не переносите клинические рекомендации без этой сверки.",
]


def _as_pmid(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    m = re.search(r"(\d{1,9})", s)
    return m.group(1) if m else None


def include_pmids(state: dict) -> list[str]:
    """Финальные INCLUDE (Manager: final_include; standalone: abstract INCLUDE)."""
    out: list[str] = []
    seen: set[str] = set()
    final = state.get("final_include") or []
    if final:
        for item in final:
            pmid = _as_pmid(item.get("pmid") if isinstance(item, dict) else item)
            if pmid and pmid not in seen:
                seen.add(pmid)
                out.append(pmid)
        return out
    for d in state.get("abstract_decisions") or []:
        if not isinstance(d, dict):
            continue
        dec = str(d.get("decision") or "").strip().lower()
        if dec != "include":
            continue
        pmid = _as_pmid(d.get("pmid"))
        if pmid and pmid not in seen:
            seen.add(pmid)
            out.append(pmid)
    return out


def extract_pmids(state: dict) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for e in state.get("extracts") or []:
        if not isinstance(e, dict):
            continue
        pmid = _as_pmid(e.get("pmid"))
        if pmid and pmid not in seen:
            seen.add(pmid)
            out.append(pmid)
    return out


def _walk_collect_pmids(obj: Any, into: set[str]) -> None:
    if obj is None:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in ("pmid", "pmids", "supporting_pmids", "included_pmids") or kl.endswith(
                "_pmid"
            ):
                if isinstance(v, list):
                    for item in v:
                        p = _as_pmid(item)
                        if p:
                            into.add(p)
                else:
                    p = _as_pmid(v)
                    if p:
                        into.add(p)
            _walk_collect_pmids(v, into)
        return
    if isinstance(obj, list):
        for item in obj:
            _walk_collect_pmids(item, into)
        return
    if isinstance(obj, str):
        for m in PMID_RE.finditer(obj):
            into.add(m.group(1))


def synthesis_pmids(state: dict) -> set[str]:
    syn = state.get("synthesis") or {}
    found: set[str] = set()
    _walk_collect_pmids(syn, found)
    return found


def _funnel_counts(state: dict) -> dict[str, Any]:
    funnel = dict(state.get("funnel") or {})
    pubmed = state.get("pubmed_count")
    if pubmed is None:
        pubmed = funnel.get("pubmed_count")
    n_titles = len(state.get("titles") or [])
    title_inc = 0
    for d in state.get("title_decisions") or []:
        if not isinstance(d, dict):
            continue
        if str(d.get("decision") or "").strip().lower() == "include":
            title_inc += 1
    if not title_inc and funnel.get("title_include") is not None:
        title_inc = int(funnel.get("title_include") or 0)
    abs_inc = len(include_pmids(state))
    n_extracts = len(state.get("extracts") or [])
    title_screened = len(state.get("title_decisions") or []) or int(
        funnel.get("title_screened") or 0
    )
    if not title_screened:
        title_screened = n_titles
    abs_screened = len(state.get("abstract_decisions") or []) or int(
        funnel.get("abstract_screened") or 0
    )
    prisma = {}
    syn = state.get("synthesis") or {}
    if isinstance(syn.get("prisma_flow"), dict):
        prisma = syn["prisma_flow"]
    return {
        "pubmed_count": pubmed,
        "titles_loaded": n_titles,
        "title_screened": title_screened,
        "title_include": title_inc,
        "abstract_screened": abs_screened,
        "abstract_include": abs_inc,
        "extracts": n_extracts,
        "synthesis_prisma": prisma,
        "funnel": funnel,
    }


def _empty_holes(state: dict, includes: list[str]) -> list[str]:
    holes: list[str] = []
    syn = state.get("synthesis") or {}
    if not syn:
        holes.append("синтез пуст")
    else:
        text = (
            (syn.get("executive_summary") or "")
            or (syn.get("answer_ru") or "")
            or (syn.get("title") or "")
        ).strip()
        if not text:
            holes.append("в синтезе нет executive_summary / answer_ru")
    amap = state.get("abstract_map") or {}
    items = {str(it.get("pmid")): it for it in (state.get("abstract_items") or []) if isinstance(it, dict)}
    for pmid in includes:
        rec = amap.get(pmid) or items.get(pmid) or {}
        abs_ = (rec.get("abstract") or "").strip()
        # final_include may carry abstract
        if not abs_:
            for fi in state.get("final_include") or []:
                if isinstance(fi, dict) and str(fi.get("pmid")) == pmid:
                    abs_ = (fi.get("abstract") or "").strip()
                    break
        if not abs_:
            holes.append(f"PMID {pmid}: пустой abstract у INCLUDE")
    extracts = [e for e in (state.get("extracts") or []) if isinstance(e, dict)]
    not_reported = 0
    for e in extracts:
        blob = json.dumps(e, ensure_ascii=False).lower()
        if "not reported" in blob or blob.count("null") >= 3:
            not_reported += 1
    if extracts and not_reported >= max(1, len(extracts) // 2):
        holes.append(
            f"много пустых/not reported полей в экстрактах ({not_reported}/{len(extracts)}) — "
            "осторожно с дозами и цифрами"
        )
    return holes


def run_audit(state: dict) -> dict[str, Any]:
    """
    Автопроверка после финального отчёта.

    Возвращает:
      ok: True если нет errors (warnings допустимы)
      errors, warnings: списки строк
      human_checklist: что сверить вручную
      counts, pmid_*: детали
    """
    errors: list[str] = []
    warnings: list[str] = []

    includes = include_pmids(state)
    extracts = extract_pmids(state)
    syn_pmids = synthesis_pmids(state)
    include_set = set(includes)
    extract_set = set(extracts)

    # 1) каждый INCLUDE имеет экстракт
    missing_ext = sorted(include_set - extract_set)
    if missing_ext:
        errors.append(
            "нет экстракта для INCLUDE PMID: " + ", ".join(missing_ext[:40])
            + ("…" if len(missing_ext) > 40 else "")
        )
    extra_ext = sorted(extract_set - include_set)
    if extra_ext:
        warnings.append(
            "экстракт для PMID вне финального INCLUDE: " + ", ".join(extra_ext[:40])
        )

    # 2) PMID синтеза ⊆ INCLUDE ∪ extracts
    allowed = include_set | extract_set
    if syn_pmids and not allowed:
        warnings.append(
            "в синтезе есть PMID, но INCLUDE/extracts пусты — нечего сверить"
        )
    orphan = sorted(syn_pmids - allowed) if allowed else sorted(syn_pmids)
    if orphan and allowed:
        errors.append(
            "PMID в синтезе отсутствуют в INCLUDE/extracts: " + ", ".join(orphan[:40])
            + ("…" if len(orphan) > 40 else "")
        )
    unused = sorted(include_set - syn_pmids)
    if unused and syn_pmids:
        warnings.append(
            "INCLUDE PMID не упомянуты в синтезе: " + ", ".join(unused[:40])
            + ("…" if len(unused) > 40 else "")
        )

    # 3) PRISMA / воронка
    c = _funnel_counts(state)
    pc = c["pubmed_count"]
    tl = c["titles_loaded"]
    ti = c["title_include"]
    ai = c["abstract_include"]
    ne = c["extracts"]
    if pc is not None and tl and int(pc) < int(tl):
        warnings.append(
            f"PubMed count ({pc}) < загруженных titles ({tl}) — странно, проверьте запрос"
        )
    if ti and tl and int(ti) > int(tl):
        errors.append(f"title INCLUDE ({ti}) > titles loaded ({tl})")
    if ai and ti and int(ai) > int(ti):
        # possible if title unclear promoted — warn not error for manager unclear path
        warnings.append(f"abstract INCLUDE ({ai}) > title INCLUDE ({ti})")
    if ne and ai and int(ne) > int(ai) + len(extra_ext):
        warnings.append(f"extracts ({ne}) больше abstract INCLUDE ({ai})")
    prisma = c.get("synthesis_prisma") or {}
    if prisma:
        for key, expected in (
            ("abstract_included", ai),
            ("extracted", ne),
            ("title_included", ti),
        ):
            if key in prisma and prisma[key] is not None and expected:
                try:
                    if int(prisma[key]) != int(expected):
                        warnings.append(
                            f"prisma_flow.{key}={prisma[key]} ≠ фактическому {expected}"
                        )
                except (TypeError, ValueError):
                    warnings.append(f"prisma_flow.{key} нечисловой: {prisma[key]!r}")
    funnel = c.get("funnel") or {}
    if funnel.get("final_include") is not None and ai:
        try:
            if int(funnel["final_include"]) != int(ai):
                warnings.append(
                    f"funnel.final_include={funnel['final_include']} ≠ INCLUDE {ai}"
                )
        except (TypeError, ValueError):
            pass

    # 4) пустые дыры
    for h in _empty_holes(state, includes):
        if h.startswith("синтез") or "executive_summary" in h or "answer_ru" in h:
            errors.append(h)
        else:
            warnings.append(h)

    if not includes:
        warnings.append("финальный INCLUDE пуст — отчёт без включённых работ")

    ok = len(errors) == 0
    result = {
        "ok": ok,
        "errors": errors,
        "warnings": warnings,
        "human_checklist": list(HUMAN_CHECKLIST),
        "counts": c,
        "pmid_include": includes,
        "pmid_extracts": extracts,
        "pmid_synthesis": sorted(syn_pmids),
        "pmid_orphan_in_synthesis": orphan if allowed else sorted(syn_pmids),
        "pmid_missing_extract": missing_ext,
    }
    return result


def format_audit_text(audit: dict[str, Any]) -> str:
    lines = [
        "=== SR-exp audit ===",
        f"Статус: {'OK' if audit.get('ok') else 'ОШИБКИ'}",
        "",
    ]
    errs = audit.get("errors") or []
    warns = audit.get("warnings") or []
    if errs:
        lines.append("Ошибки:")
        for e in errs:
            lines.append(f"  ✗ {e}")
        lines.append("")
    if warns:
        lines.append("Предупреждения:")
        for w in warns:
            lines.append(f"  ! {w}")
        lines.append("")
    if not errs and not warns:
        lines.append("Автопроверки без замечаний.")
        lines.append("")
    lines.append("Ручная сверка (обязательно):")
    for i, item in enumerate(audit.get("human_checklist") or [], 1):
        lines.append(f"  {i}. {item}")
    lines.append("")
    c = audit.get("counts") or {}
    lines.append(
        "Счётчики: "
        f"pubmed={c.get('pubmed_count')} titles={c.get('titles_loaded')} "
        f"title+={c.get('title_include')} abs+={c.get('abstract_include')} "
        f"extracts={c.get('extracts')}"
    )
    return "\n".join(lines)


def format_audit_markdown(audit: dict[str, Any]) -> str:
    lines = ["## Post-report audit", ""]
    lines.append(f"**Status:** {'OK' if audit.get('ok') else 'ERRORS'}")
    lines.append("")
    if audit.get("errors"):
        lines.append("### Errors")
        lines.append("")
        for e in audit["errors"]:
            lines.append(f"- {e}")
        lines.append("")
    if audit.get("warnings"):
        lines.append("### Warnings")
        lines.append("")
        for w in audit["warnings"]:
            lines.append(f"- {w}")
        lines.append("")
    lines.append("### Human checklist")
    lines.append("")
    for item in audit.get("human_checklist") or []:
        lines.append(f"- [ ] {item}")
    lines.append("")
    return "\n".join(lines)
