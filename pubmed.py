"""Минимальный клиент NCBI E-utilities (только стандартная библиотека)."""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
USER_AGENT = "sr-exp-app/1.0 (open-source; mailto:sr-exp@localhost)"


def _get(url: str, timeout: int = 45) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception as e:
        raise RuntimeError(
            f"NCBI не ответил за {timeout}с ({type(e).__name__}: {e}). "
            "Проверьте интернет / VPN и повторите."
        ) from e


def esearch(query: str, retmax: int = 300, email: str = "sr-exp@localhost") -> tuple[int, list[str]]:
    """Return (count, pmid list)."""
    params = {
        "db": "pubmed",
        "term": query,
        "retmax": str(int(retmax)),
        "retmode": "json",
        "email": email,
        "tool": "sr_exp_app",
    }
    url = f"{EUTILS}/esearch.fcgi?{urllib.parse.urlencode(params)}"
    raw = json.loads(_get(url).decode("utf-8", errors="replace"))
    result = raw.get("esearchresult") or {}
    count = int(result.get("count") or 0)
    ids = [str(x) for x in (result.get("idlist") or [])]
    return count, ids


def esummary_titles(pmids: list[str], email: str = "sr-exp@localhost") -> list[dict[str, Any]]:
    """Fetch title/journal/year for PMIDs (batches of 200)."""
    out: list[dict[str, Any]] = []
    for i in range(0, len(pmids), 200):
        batch = pmids[i : i + 200]
        if not batch:
            continue
        params = {
            "db": "pubmed",
            "id": ",".join(batch),
            "retmode": "json",
            "email": email,
            "tool": "sr_exp_app",
        }
        url = f"{EUTILS}/esummary.fcgi?{urllib.parse.urlencode(params)}"
        raw = json.loads(_get(url).decode("utf-8", errors="replace"))
        result = raw.get("result") or {}
        for pmid in batch:
            rec = result.get(pmid) or {}
            if not isinstance(rec, dict):
                continue
            year = ""
            pubdate = str(rec.get("pubdate") or "")
            if pubdate:
                year = pubdate[:4]
            out.append(
                {
                    "pmid": str(pmid),
                    "title": (rec.get("title") or "").strip(),
                    "journal": (rec.get("fulljournalname") or rec.get("source") or "").strip(),
                    "year": year,
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                }
            )
        time.sleep(0.34)
    return out


def efetch_abstracts(pmids: list[str], email: str = "sr-exp@localhost") -> dict[str, dict[str, Any]]:
    """Return pmid -> {title, abstract, year, journal}."""
    by: dict[str, dict[str, Any]] = {}
    for i in range(0, len(pmids), 100):
        batch = pmids[i : i + 100]
        if not batch:
            continue
        params = {
            "db": "pubmed",
            "id": ",".join(batch),
            "retmode": "xml",
            "rettype": "abstract",
            "email": email,
            "tool": "sr_exp_app",
        }
        url = f"{EUTILS}/efetch.fcgi?{urllib.parse.urlencode(params)}"
        xml_bytes = _get(url, timeout=120)
        root = ET.fromstring(xml_bytes)
        for art in root.findall(".//PubmedArticle"):
            pmid_el = art.find(".//MedlineCitation/PMID")
            pmid = (pmid_el.text or "").strip() if pmid_el is not None else ""
            if not pmid:
                continue
            title_el = art.find(".//ArticleTitle")
            title = "".join(title_el.itertext()).strip() if title_el is not None else ""
            abstracts = []
            for abs_el in art.findall(".//Abstract/AbstractText"):
                label = abs_el.attrib.get("Label")
                text = "".join(abs_el.itertext()).strip()
                if not text:
                    continue
                abstracts.append(f"{label}: {text}" if label else text)
            journal_el = art.find(".//Journal/Title")
            journal = (journal_el.text or "").strip() if journal_el is not None else ""
            year = ""
            for ypath in (
                ".//Journal/JournalIssue/PubDate/Year",
                ".//ArticleDate/Year",
            ):
                yel = art.find(ypath)
                if yel is not None and (yel.text or "").strip():
                    year = yel.text.strip()
                    break
            by[pmid] = {
                "pmid": pmid,
                "title": title,
                "abstract": "\n".join(abstracts),
                "journal": journal,
                "year": year,
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            }
        time.sleep(0.34)
    return by
