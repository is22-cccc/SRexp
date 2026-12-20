"""Отчёты: HTML + DOCX. Папка по умолчанию — Desktop/Отчет."""
from __future__ import annotations

import html
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from . import audit, engine


def default_report_dir() -> Path:
    """Папка Отчет рядом с этим приложением (SR-exp-no_batches/Отчет)."""
    return Path(__file__).resolve().parents[1] / "Отчет"


def _esc(s: Any) -> str:
    return html.escape("" if s is None else str(s))


def _report_stem(state: dict) -> str:
    syn = state.get("synthesis") or {}
    raw = (syn.get("title") or state.get("question") or "sr_exp_report").strip()
    slug = re.sub(r"[^\w\-]+", "_", raw, flags=re.U).strip("_")[:60] or "sr_exp_report"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{slug}_{stamp}"


def _plain_sections(state: dict, audit_result: dict | None = None) -> list[tuple[str, str]]:
    """Секции отчёта: (заголовок, текст) для HTML/DOCX."""
    syn = state.get("synthesis") or {}
    st = engine.pipeline_status(state)
    ar = audit_result if audit_result is not None else audit.run_audit(state)
    sections: list[tuple[str, str]] = []

    audit_lines = [
        f"Статус: {'OK' if ar.get('ok') else 'ОШИБКИ'}",
        "",
    ]
    if ar.get("errors"):
        audit_lines.append("Ошибки:")
        audit_lines.extend(f"• {e}" for e in ar["errors"])
        audit_lines.append("")
    if ar.get("warnings"):
        audit_lines.append("Предупреждения:")
        audit_lines.extend(f"• {w}" for w in ar["warnings"])
        audit_lines.append("")
    audit_lines.append("Ручная сверка:")
    audit_lines.extend(f"☐ {item}" for item in (ar.get("human_checklist") or []))
    sections.append(("Аудит отчёта", "\n".join(audit_lines)))

    q = state.get("clinical_question_en") or state.get("question") or ""
    if q:
        sections.append(("Клинический вопрос", q))
    if state.get("query"):
        sections.append(("Поисковый запрос", state["query"]))
    if state.get("inclusion_criteria"):
        sections.append(("Критерии включения / исключения", state["inclusion_criteria"]))

    counts = (
        f"PubMed hits: {st.get('pubmed_count')}\n"
        f"Titles screened: {st.get('n_titles')}\n"
        f"Title INCLUDE: {st.get('n_title_include')}\n"
        f"Abstracts fetched: {st.get('n_abstracts')}\n"
        f"Abstract INCLUDE: {st.get('n_abstract_include')}\n"
        f"Extracts: {st.get('n_extracts')}"
    )
    sections.append(("Счётчики пайплайна", counts))

    if syn.get("executive_summary") or syn.get("answer_ru"):
        sections.append(
            (
                "Резюме / ответ",
                (syn.get("executive_summary") or syn.get("answer_ru") or "").strip(),
            )
        )
    if syn.get("methods_narrative"):
        sections.append(("Methods", syn["methods_narrative"]))
    for th in syn.get("results_by_theme") or []:
        if not isinstance(th, dict):
            continue
        body = (th.get("synthesis") or "").strip()
        pmids = th.get("supporting_pmids") or []
        if pmids:
            body = (body + "\n\nPMIDs: " + ", ".join(str(p) for p in pmids)).strip()
        sections.append((th.get("theme") or "Theme", body))
    if syn.get("certainty_and_limitations"):
        sections.append(("Certainty and limitations", syn["certainty_and_limitations"]))
    if syn.get("clinical_implications"):
        sections.append(("Clinical implications", syn["clinical_implications"]))
    gaps = syn.get("research_gaps") or []
    if gaps:
        sections.append(("Research gaps", "\n".join(f"• {g}" for g in gaps)))

    bib_lines = []
    for row in engine.bibliography(state):
        pmid = row.get("pmid")
        url = row.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        bib_lines.append(
            f"PMID {pmid} ({row.get('year') or ''}) "
            f"{row.get('title') or ''} — {row.get('journal') or ''} — {url}"
        )
    if bib_lines:
        sections.append(("Included studies", "\n".join(bib_lines)))

    # evidence_table from Manager-shaped synthesis
    table = syn.get("evidence_table") or []
    if table:
        lines = []
        for row in table:
            if not isinstance(row, dict):
                continue
            lines.append(
                f"PMID {row.get('pmid')}: {row.get('main_result') or row.get('one_line') or json.dumps(row, ensure_ascii=False)}"
            )
        if lines:
            sections.append(("Evidence table", "\n".join(lines)))

    return sections


def build_html(state: dict, audit_result: dict | None = None) -> str:
    syn = state.get("synthesis") or {}
    ar = audit_result if audit_result is not None else audit.run_audit(state)
    title = syn.get("title") or "SR-exp report"
    parts: list[str] = [
        "<!DOCTYPE html><html lang='ru'><head><meta charset='utf-8'>",
        f"<title>{_esc(title)}</title>",
        "<style>"
        "body{font-family:Georgia,serif;max-width:860px;margin:2rem auto;padding:0 1rem;"
        "line-height:1.55;color:#1a1a1a;background:#f7f4ef;}"
        "h1,h2{font-family:system-ui,sans-serif;color:#0f2a1d;}"
        "pre{white-space:pre-wrap;background:#ebe6dc;padding:1rem;border-radius:4px;}"
        ".meta{color:#555;font-size:.95rem;}"
        ".audit{border:1px solid #c4b8a5;padding:1rem;margin:1rem 0;background:#fff;}"
        ".audit.bad{border-color:#a33;background:#fff5f5;}"
        ".audit.ok{border-color:#2a6;background:#f4fff8;}"
        "a{color:#0b5fff;}"
        "</style></head><body>",
        f"<h1>{_esc(title)}</h1>",
        f"<p class='meta'>Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}</p>",
    ]
    for heading, body in _plain_sections(state, audit_result=ar):
        cls = ""
        if heading.startswith("Аудит"):
            cls = f" class='audit {'ok' if ar.get('ok') else 'bad'}'"
        parts.append(f"<section{cls}><h2>{_esc(heading)}</h2>")
        parts.append(f"<pre>{_esc(body)}</pre></section>")
    parts.append("</body></html>")
    return "\n".join(parts)


def _docx_paragraphs(text: str) -> str:
    chunks = []
    for line in (text or "").splitlines() or [""]:
        chunks.append(
            "<w:p><w:r><w:t xml:space=\"preserve\">"
            + xml_escape(line)
            + "</w:t></w:r></w:p>"
        )
    return "".join(chunks)


def build_docx(state: dict, path: Path, audit_result: dict | None = None) -> Path:
    """Минимальный DOCX (OOXML) без внешних зависимостей."""
    syn = state.get("synthesis") or {}
    ar = audit_result if audit_result is not None else audit.run_audit(state)
    title = syn.get("title") or "SR-exp report"
    body_xml = [
        "<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>"
        + xml_escape(title)
        + "</w:t></w:r></w:p>",
        "<w:p><w:r><w:t>"
        + xml_escape(datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
        + "</w:t></w:r></w:p>",
        "<w:p/>",
    ]
    for heading, text in _plain_sections(state, audit_result=ar):
        body_xml.append(
            "<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>"
            + xml_escape(heading)
            + "</w:t></w:r></w:p>"
        )
        body_xml.append(_docx_paragraphs(text))
        body_xml.append("<w:p/>")

    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        + "".join(body_xml)
        + "</w:body></w:document>"
    )
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>
"""
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document)
    return path


def write_reports(
    state: dict,
    out_dir: Path | None = None,
    stem: str | None = None,
) -> dict[str, Path]:
    """Пишет только HTML и DOCX в out_dir (по умолчанию Desktop/Отчет)."""
    out = Path(out_dir) if out_dir else default_report_dir()
    out.mkdir(parents=True, exist_ok=True)
    ar = audit.run_audit(state)
    state = dict(state)
    state["audit"] = ar
    name = stem or _report_stem(state)
    html_path = out / f"{name}.html"
    docx_path = out / f"{name}.docx"
    html_path.write_text(build_html(state, audit_result=ar), encoding="utf-8")
    build_docx(state, docx_path, audit_result=ar)
    return {"html": html_path, "docx": docx_path, "dir": out}
