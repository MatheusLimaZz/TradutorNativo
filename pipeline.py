"""Unified file-routing pipeline for EPUB, PDF, MOBI, and AZW3 translation."""

from __future__ import annotations

import os
from typing import Any, Callable, Optional

from epub_processor import translate_epub
from job_store import JobStore
from mobi_processor import translate_mobi
from pdf_processor import translate_pdf
from translator_engine import BaseTranslator, CacheOnlyTranslator, TranslationCache

SUPPORTED_EXTENSIONS = {".epub", ".pdf", ".mobi", ".azw3"}


def list_book_units(input_path: str) -> list[dict[str, Any]]:
    """Inspect book units (chapters for EPUB, pages for PDF)."""
    ext = os.path.splitext(input_path)[1].lower()
    if ext == ".epub":
        from epub_processor import list_epub_units
        return list_epub_units(input_path)
    if ext == ".pdf":
        from pdf_processor import list_pdf_units
        return list_pdf_units(input_path)
    return []


def extract_preview_snippet(input_path: str, min_chars: int = 200) -> str:
    """Quickly extract a representative paragraph (>= min_chars if available) without parsing the whole book."""
    ext = os.path.splitext(input_path)[1].lower()
    if ext == ".epub":
        from epub_processor import extract_epub_preview_snippet
        return extract_epub_preview_snippet(input_path, min_chars=min_chars)
    if ext == ".pdf":
        from pdf_processor import extract_pdf_preview_snippet
        return extract_pdf_preview_snippet(input_path, min_chars=min_chars)
    return ""


def translate_book(
    input_path: str,
    output_path: str,
    translator: BaseTranslator,
    bilingual: bool = False,
    mobi_output_format: str = "mobi",
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    job_store: Optional[JobStore] = None,
    chapter_range: Optional[tuple[int, int]] = None,
    chapter_done_cb: Optional[Callable[[int], None]] = None,
    skip_non_narrative: bool = False,
) -> str:
    """Route translation to the appropriate structure-preserving processor."""
    ext = os.path.splitext(input_path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Formato não suportado: '{ext}'. Use: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    if ext == ".epub":
        return translate_epub(
            input_path=input_path,
            output_path=output_path,
            translator=translator,
            bilingual=bilingual,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            job_store=job_store,
            chapter_range=chapter_range,
            chapter_done_cb=chapter_done_cb,
            skip_non_narrative=skip_non_narrative,
        )

    if ext == ".pdf":
        return translate_pdf(
            input_path=input_path,
            output_path=output_path,
            translator=translator,
            bilingual=bilingual,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            job_store=job_store,
            chapter_range=chapter_range,
            chapter_done_cb=chapter_done_cb,
            skip_non_narrative=skip_non_narrative,
        )

    return translate_mobi(
        input_path=input_path,
        output_path=output_path,
        translator=translator,
        bilingual=bilingual,
        output_format=mobi_output_format,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
        job_store=job_store,
        chapter_range=chapter_range,
        chapter_done_cb=chapter_done_cb,
        skip_non_narrative=skip_non_narrative,
    )


def export_partial(
    input_path: str,
    output_path: str,
    base_translator: BaseTranslator,
    cache: Optional[TranslationCache] = None,
    bilingual: bool = False,
    mobi_output_format: str = "mobi",
    chapter_range: Optional[tuple[int, int]] = None,
    skip_non_narrative: bool = False,
) -> str:
    """Generate a partial translated book from currently cached segments without making any network calls."""
    cache_translator = CacheOnlyTranslator(base_translator, cache=cache)
    return translate_book(
        input_path=input_path,
        output_path=output_path,
        translator=cache_translator,
        bilingual=bilingual,
        mobi_output_format=mobi_output_format,
        chapter_range=chapter_range,
        skip_non_narrative=skip_non_narrative,
    )
