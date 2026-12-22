"""Automated translation Quality Assurance (QA) validation module."""

from __future__ import annotations

from collections import Counter
import re
from typing import Optional
import unicodedata

from glossary import Glossary
from translator_engine import fix_glued_punctuation


_IGNORABLE_WATERMARK_RE = re.compile(
    r"(freewe[bɓ]novel|novelfull|webnovel|readlightnovel|wuxiaworld)",
    re.IGNORECASE,
)

_HOMOGLYPH_MAP = str.maketrans({
    "ƒ": "f", "ſ": "f",
    "г": "r", "ɾ": "r", "ŕ": "r", "ř": "r", "ʀ": "r",
    "ē": "e", "ё": "e", "е": "e", "ℯ": "e", "є": "e", "э": "e",
    "ɓ": "b", "Ь": "b", "ь": "b", "в": "b",
    "૦": "o", "σ": "o", "ѳ": "o", "ο": "o", "о": "o", "0": "o", "ø": "o",
    "ѵ": "v", "ν": "v",
    "ɭ": "l", "1": "l", "ı": "i", "і": "i", "ι": "i",
    "๓": "m", "м": "m",
    "α": "a", "а": "a",
    "с": "c", "ϲ": "c",
    "η": "n", "п": "n", "и": "n",
    "τ": "t", "т": "t",
    "ω": "w", "ш": "w",
})


def _normalize_homoglyphs(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.lower().translate(_HOMOGLYPH_MAP)


def _is_ignorable_identical(text: str) -> bool:
    """Return True for onomatopoeia repetitions or pirate-site watermarks allowed unchanged."""
    clean = (text or "").strip()
    if not clean:
        return True
    if (
        _IGNORABLE_WATERMARK_RE.search(clean)
        or _IGNORABLE_WATERMARK_RE.search(_normalize_homoglyphs(clean))
        or any(0x1D400 <= ord(ch) <= 0x1D7FF for ch in clean)
    ):
        return True
    if len(clean) <= 45:
        words = [w.lower() for w in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]+", clean)]
        if words and len(set(words)) <= 2:
            return True
    return False


def check_segment(
    src: str,
    dst: str,
    glossary: Optional[Glossary] = None,
) -> list[str]:
    """Check a single translated segment against QA heuristics.

    Returns a list of detected issue messages (empty if compliant).
    """
    issues: list[str] = []

    src_strip = src.strip()
    dst_strip = dst.strip()

    # 1. Empty translation
    if not dst_strip and src_strip:
        issues.append("Tradução vazia.")
        return issues

    # 2. Identical to original (for non-trivial text, excluding onomatopoeia/watermarks)
    if (
        len(src_strip) > 15
        and src_strip.lower() == dst_strip.lower()
        and not _is_ignorable_identical(src_strip)
    ):
        issues.append("Texto traduzido idêntico ao original em inglês.")

    # 3. Mismatched tag counts (<tN>, </tN>, <brN/>)
    src_t_open = Counter(re.findall(r"<t\d+>", src))
    dst_t_open = Counter(re.findall(r"<t\d+>", dst))
    src_t_close = Counter(re.findall(r"</t\d+>", src))
    dst_t_close = Counter(re.findall(r"</t\d+>", dst))
    if src_t_open != dst_t_open or src_t_close != dst_t_close:
        issues.append(
            f"Tags de formatação divergentes: origem={sorted(src_t_open.items())}/{sorted(src_t_close.items())} "
            f"vs destino={sorted(dst_t_open.items())}/{sorted(dst_t_close.items())}"
        )

    src_br = Counter(re.findall(r"<br\d*/>", src))
    dst_br = Counter(re.findall(r"<br\d*/>", dst))
    if src_br != dst_br:
        issues.append(f"Quebras de linha <br/> divergentes: origem={sorted(src_br.items())} vs destino={sorted(dst_br.items())}")

    # 4. Glued punctuation check
    fixed_punct = fix_glued_punctuation(dst)
    if fixed_punct != dst:
        issues.append("Pontuação colada detectada (falta de espaço pós-pontuação).")

    # 5. Length ratio anomaly [0.4, 2.5] (only for paragraphs >= 30 chars)
    if len(src_strip) >= 30:
        ratio = len(dst_strip) / max(1, len(src_strip))
        if ratio < 0.4:
            issues.append(f"Tradução suspeitamente curta (razão {ratio:.2f} < 0.40).")
        elif ratio > 2.5:
            issues.append(f"Tradução suspeitamente longa (razão {ratio:.2f} > 2.50).")

    # 6. Glossary compliance ('keep' preserved and 'translate' not left verbatim)
    if glossary and not glossary.is_empty():
        relevant = glossary.relevant_for(src)
        for entry in relevant:
            if entry.strategy == "keep":
                # Term must appear in destination
                pattern = re.compile(r"\b" + re.escape(entry.source) + r"\b", re.IGNORECASE)
                if not pattern.search(dst):
                    issues.append(f"Termo protegido ausente na tradução: '{entry.source}'.")
            elif (
                entry.strategy == "translate"
                and len(entry.source) >= 4
                and entry.target
                and entry.source.lower() != entry.target.lower()
            ):
                src_pat = re.compile(r"\b" + re.escape(entry.source) + r"\b", re.IGNORECASE)
                tgt_pat = re.compile(r"\b" + re.escape(entry.target) + r"\b", re.IGNORECASE)
                if src_pat.search(dst) and not tgt_pat.search(dst):
                    issues.append(
                        f"Termo do glossário não traduzido: '{entry.source}' (esperado: '{entry.target}')."
                    )

    return issues


def run_qa_batch(
    segments: list[tuple[str, str, str]],  # (cache_key, src, dst)
    glossary: Optional[Glossary] = None,
) -> dict:
    """Run QA over a collection of segments, aggregating statistics and problem keys."""
    problematic: list[dict] = []
    issue_counts: dict[str, int] = {}

    for key, src, dst in segments:
        issues = check_segment(src, dst, glossary)
        if issues:
            problematic.append({
                "cache_key": key,
                "src": src,
                "dst": dst,
                "issues": issues,
            })
            for iss in issues:
                base_iss = iss.split(":")[0]
                issue_counts[base_iss] = issue_counts.get(base_iss, 0) + 1

    return {
        "total_checked": len(segments),
        "total_problematic": len(problematic),
        "problematic": problematic,
        "issue_counts": issue_counts,
    }
