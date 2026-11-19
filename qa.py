"""Automated translation Quality Assurance (QA) validation module."""

from __future__ import annotations

import re
from typing import Optional

from glossary import Glossary
from translator_engine import fix_glued_punctuation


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

    # 2. Identical to original (for non-trivial text)
    if len(src_strip) > 15 and src_strip.lower() == dst_strip.lower():
        issues.append("Texto traduzido idêntico ao original em inglês.")

    # 3. Mismatched tag counts (<tN>, </tN>, <brN/>)
    src_t_open = set(re.findall(r"<t\d+>", src))
    dst_t_open = set(re.findall(r"<t\d+>", dst))
    if src_t_open != dst_t_open:
        issues.append(f"Tags de formatação divergentes: origem={sorted(src_t_open)} vs destino={sorted(dst_t_open)}")

    src_br = set(re.findall(r"<br\d*/>", src))
    dst_br = set(re.findall(r"<br\d*/>", dst))
    if src_br != dst_br:
        issues.append(f"Quebras de linha <br/> divergentes: origem={sorted(src_br)} vs destino={sorted(dst_br)}")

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

    # 6. Glossary 'keep' terms preserved
    if glossary and not glossary.is_empty():
        relevant = glossary.relevant_for(src)
        for entry in relevant:
            if entry.strategy == "keep":
                # Term must appear in destination
                pattern = re.compile(r"\b" + re.escape(entry.source) + r"\b", re.IGNORECASE)
                if not pattern.search(dst):
                    issues.append(f"Termo protegido ausente na tradução: '{entry.source}'.")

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
