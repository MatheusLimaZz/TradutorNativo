"""Unified file-routing pipeline for EPUB, PDF, MOBI, and AZW3 translation."""

from __future__ import annotations

import os
from typing import Any, Callable, Optional

from epub_processor import translate_epub
from job_store import JobStore
from mobi_processor import translate_mobi
from pdf_processor import translate_pdf
from translator_engine import BaseTranslator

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
    )
