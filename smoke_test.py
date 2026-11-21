"""Offline end-to-end smoke test covering all translation engines via TranslationWorker -> file output."""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import zipfile
from unittest.mock import patch

import pymupdf as fitz

from glossary import Glossary, GlossaryEntry
from providers import ProviderProfile
from translator_engine import GoogleBatchTranslator, TranslationCache
from native_app import TranslationWorker


def _create_smoke_epub(path: str) -> None:
    container_xml = (
        '<?xml version="1.0"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
        '</container>'
    )
    opf_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="BookId">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Smoke Novel</dc:title><dc:language>en</dc:language></metadata>'
        '<manifest>'
        '<item id="cover" href="text/cover.xhtml" media-type="application/xhtml+xml" properties="svg"/>'
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        '<item id="c1" href="text/ch001.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="c2" href="text/ch002.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        '</manifest>'
        '<spine toc="ncx">'
        '<itemref idref="cover"/><itemref idref="nav"/><itemref idref="c1"/><itemref idref="c2"/>'
        '</spine>'
        '<guide>'
        '<reference type="cover" title="Cover" href="text/cover.xhtml"/>'
        '<reference type="toc" title="Table of Contents" href="nav.xhtml"/>'
        '</guide>'
        '</package>'
    )
    ncx_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        '<navMap>'
        '<navPoint id="n1" playOrder="1"><navLabel><text>Chapter 1: Dawn</text></navLabel><content src="text/ch001.xhtml"/></navPoint>'
        '<navPoint id="n2" playOrder="2"><navLabel><text>Chapter 2: Dusk</text></navLabel><content src="text/ch002.xhtml"/></navPoint>'
        '</navMap></ncx>'
    )
    cover_html = '<html><body><p>Cover Illustration Text</p></body></html>'
    nav_html = '<html><body><nav epub:type="toc"><ol><li><a href="text/ch001.xhtml">Chapter 1: Dawn</a></li></ol></nav></body></html>'
    ch1_html = '<html><body><h1>Chapter 1: Dawn</h1><p>Arthur drew his sword slowly.</p><p>"Stay calm," he whispered.</p></body></html>'
    ch2_html = '<html><body><h1>Chapter 2: Dusk</h1><p>The storm approached across the valley.</p></body></html>'

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/content.opf", opf_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/toc.ncx", ncx_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/text/cover.xhtml", cover_html, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/nav.xhtml", nav_html, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/text/ch001.xhtml", ch1_html, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("EPUB/text/ch002.xhtml", ch2_html, compress_type=zipfile.ZIP_DEFLATED)


def _create_smoke_pdf(path: str) -> None:
    doc = fitz.open()
    p1 = doc.new_page(width=400, height=500)
    p1.insert_text((50, 80), "Arthur walks into the ancient forest.", fontsize=12)
    p2 = doc.new_page(width=400, height=500)
    p2.insert_text((50, 80), "Night falls silently over the valley.", fontsize=12)
    doc.save(path)
    doc.close()


def _mock_http_post(url, headers=None, json=None, timeout=None, **_kw):
    msgs = (json or {}).get("messages") or []
    user_txt = msgs[1]["content"] if len(msgs) > 1 else ""
    out_text = ""

    if "<draft>" in user_txt:
        # Hybrid reviewer XML pairs
        items = re.findall(r'<seg id="(\d+)"><src>[\s\S]*?</src><draft>([\s\S]*?)</draft></seg>', user_txt)
        out_text = "\n".join(f'<seg id="{i}">REV({d})</seg>' for i, d in items)
    elif "[[" in user_txt:
        items = re.findall(r"\[\[(\d+)\]\][ \t]*(.+)", user_txt)
        out_text = "\n".join(f"[[{i}]] PT({t})" for i, t in items)
    elif "<seg " in user_txt:
        items = re.findall(r'<seg id="(\d+)">([\s\S]*?)</seg>', user_txt)
        out_text = "\n".join(f'<seg id="{i}">PT({t})</seg>' for i, t in items)
    else:
        out_text = f"PT({user_txt})"

    is_ollama = "/api/chat" in url

    class _MockResp:
        status_code = 200
        headers = {}
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            if is_ollama:
                return {"message": {"content": out_text}, "eval_count": 20, "eval_duration": 500_000_000}
            return {
                "choices": [{"message": {"content": out_text}, "finish_reason": "stop"}],
                "usage": {"completion_tokens": 20},
            }

    return _MockResp()


def _mock_google_request(self, payload: str) -> str:
    parts = payload.split(GoogleBatchTranslator.DELIMITER)
    return GoogleBatchTranslator.DELIMITER.join(f"GOOG({p})" for p in parts)


def run_smoke_suite() -> int:
    tmpdir = tempfile.mkdtemp(prefix="smoke_tradutor_")
    try:
        epub_in = os.path.join(tmpdir, "smoke.epub")
        pdf_in = os.path.join(tmpdir, "smoke.pdf")
        _create_smoke_epub(epub_in)
        _create_smoke_pdf(pdf_in)

        glossary = Glossary(entries=[GlossaryEntry(source="Arthur", target="Arthur", strategy="keep", category="person")])
        ollama_prof = ProviderProfile(
            id="ollama_local",
            name="Ollama Smoke",
            base_url="http://localhost:11434/v1",
            model="qwen2.5:7b",
            cache_namespace="ollama",
            workers=1,
            max_batch_chars=3200,
            max_batch_items=20,
            compact_format=True,
        )
        lmstudio_prof = ProviderProfile(
            id="lmstudio_local",
            name="LM Studio Smoke",
            base_url="http://localhost:1234/v1",
            model="local-model",
            cache_namespace="lmstudio",
            workers=1,
            max_batch_chars=3200,
            max_batch_items=20,
            compact_format=True,
        )
        cloud_prof = ProviderProfile(
            id="smoke_cloud",
            name="Cloud Smoke",
            base_url="https://api.example.com/v1",
            model="gemini-3.5-flash-lite",
            cache_namespace="openai:smoke-cloud",
            workers=2,
            max_batch_chars=12000,
            max_batch_items=50,
            compact_format=True,
            reasoning_effort="none",
        )

        cases = [
            ("google", None),
            ("ollama", None),
            ("lmstudio", None),
            ("local_llm", ollama_prof),
            ("local_llm", lmstudio_prof),
            ("openai_compat", cloud_prof),
            ("hybrid", cloud_prof),
        ]

        with (
            patch("requests.post", side_effect=_mock_http_post),
            patch.object(GoogleBatchTranslator, "_request_google", _mock_google_request),
        ):
            for idx, (engine, prof) in enumerate(cases):
                cache = TranslationCache(os.path.join(tmpdir, f"cache_{idx}.db"))
                for fmt_name, in_path, ext in (("EPUB", epub_in, ".epub"), ("PDF", pdf_in, ".pdf")):
                    out_path = os.path.join(tmpdir, f"out_{idx}_{engine}_{fmt_name.lower()}{ext}")
                    errors: list[str] = []
                    done_paths: list[str] = []

                    settings = {
                        "engine": engine,
                        "ollama_url": "http://localhost:11434",
                        "ollama_model": "qwen2.5:7b",
                        "lmstudio_url": "http://localhost:1234",
                        "lmstudio_model": "local-model",
                        "provider_profile": prof,
                        "editorial_ptbr": True,
                        "use_context": True,
                        "skip_non_narrative": True if fmt_name == "EPUB" else False,
                        "source_lang": "English",
                        "target_lang": "Português do Brasil",
                        "mobi_output_format": "epub",
                        "bilingual": False,
                        "glossary": glossary,
                        "chapter_range": None,
                    }

                    worker = TranslationWorker(in_path, out_path, settings, cache)
                    worker.failed.connect(errors.append)
                    worker.finished_ok.connect(done_paths.append)
                    worker.run()

                    if errors:
                        raise RuntimeError(f"Smoke test FAILED [{engine} / {fmt_name}]: {errors}")
                    if not os.path.isfile(out_path) or os.path.getsize(out_path) < 300:
                        raise RuntimeError(f"Smoke test invalid output [{engine} / {fmt_name}]: {out_path}")

                    if fmt_name == "EPUB":
                        with zipfile.ZipFile(out_path, "r") as zf:
                            ch1 = zf.read("EPUB/text/ch001.xhtml").decode("utf-8")
                            cov = zf.read("EPUB/text/cover.xhtml").decode("utf-8")
                        if "Arthur" not in ch1:
                            raise RuntimeError(f"Expected translated chapter with protected name Arthur [{engine}]")
                        if "Cover Illustration Text" not in cov:
                            raise RuntimeError(f"Expected cover to remain untouched when skip_non_narrative=True [{engine}]")

                    label = prof.id if prof else engine
                    print(f"[PASS] {engine} ({label}) -> {fmt_name}: {os.path.getsize(out_path)} bytes")

        print(f"ALL SMOKE TESTS PASSED ({len(cases) * 2} pipelines verified).")
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(run_smoke_suite())
