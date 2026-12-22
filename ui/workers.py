"""Background Qt workers for translation, QA, preview, estimation, model discovery, and Calibre."""

from __future__ import annotations

import sys
import threading
import time
from typing import Any, Optional

from PySide6.QtCore import QObject, QThread, Signal

from book_analyzer import analyze_book, auto_generate_book_glossary, classify_terms_with_llm
from glossary import Glossary, load_book_glossary
from job_store import JobStore
from mobi_processor import add_book_to_calibre, find_ebook_convert
from pipeline import estimate_translation_workload, export_partial, translate_book
from providers import ProviderProfile, discover_local_servers
from translator_engine import (
    BaseTranslator,
    LMStudioTranslator,
    OllamaTranslator,
    OpenAICompatibleTranslator,
    TranslationCache,
    TranslationCancelled,
    build_translator,
    register_log_listener,
    unregister_log_listener,
)


def _resolve_build_translator():
    facade = sys.modules.get("native_app")
    if facade is not None and hasattr(facade, "build_translator"):
        return facade.build_translator
    return build_translator


def _build_translator_from_settings(
    settings: dict[str, Any],
    cache: TranslationCache,
) -> BaseTranslator:
    """Construct a translator instance from a translation settings snapshot."""
    builder = _resolve_build_translator()
    return builder(
        engine=settings["engine"],
        source_lang=settings["source_lang"],
        target_lang=settings["target_lang"],
        ollama_url=settings.get("ollama_url", OllamaTranslator.DEFAULT_URL),
        ollama_model=settings.get("ollama_model", "qwen2.5:7b"),
        lmstudio_url=settings.get("lmstudio_url", LMStudioTranslator.DEFAULT_URL),
        lmstudio_model=settings.get("lmstudio_model", "local-model"),
        glossary=settings.get("glossary", ""),
        cache=cache,
        provider_profile=settings.get("provider_profile"),
        editorial_ptbr=settings.get("editorial_ptbr", False),
        use_context=settings.get("use_context", True),
    )


class StatusWorker(QObject):
    status_ready = Signal(dict)

    def __init__(self, ollama_url: str, lmstudio_url: str, cache: TranslationCache) -> None:
        super().__init__()
        self.ollama_url = ollama_url
        self.lmstudio_url = lmstudio_url
        self.cache = cache
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            local_info = discover_local_servers(self.ollama_url, self.lmstudio_url)
            ebook_convert = find_ebook_convert()
            try:
                cache_count = self.cache.count()
            except Exception:
                cache_count = 0

            self.status_ready.emit(
                {
                    "ollama": local_info["ollama"],
                    "lmstudio": local_info["lmstudio"],
                    "discovered_ports": local_info["discovered_ports"],
                    "all_local_online": local_info["all_local_online"],
                    "servers": local_info["servers"],
                    "calibre_found": bool(ebook_convert),
                    "cache_segments": cache_count,
                }
            )
        finally:
            self._running = False


class PartialExportWorker(QObject):
    export_ok = Signal(str)
    export_failed = Signal(str)

    def __init__(
        self,
        input_path: str,
        output_path: str,
        base_translator: BaseTranslator,
        cache: TranslationCache,
        bilingual: bool,
        mobi_output_format: str,
        chapter_range: Optional[tuple[int, int]] = None,
        skip_non_narrative: bool = False,
    ) -> None:
        super().__init__()
        self.input_path = input_path
        self.output_path = output_path
        self.base_translator = base_translator
        self.cache = cache
        self.bilingual = bilingual
        self.mobi_output_format = mobi_output_format
        self.chapter_range = chapter_range
        self.skip_non_narrative = skip_non_narrative
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            res_path = export_partial(
                input_path=self.input_path,
                output_path=self.output_path,
                base_translator=self.base_translator,
                cache=self.cache,
                bilingual=self.bilingual,
                mobi_output_format=self.mobi_output_format,
                chapter_range=self.chapter_range,
                skip_non_narrative=self.skip_non_narrative,
            )
            self.export_ok.emit(res_path)
        except Exception as exc:
            self.export_failed.emit(str(exc))
        finally:
            self._running = False


class OllamaPullWorker(QObject):
    progress_update = Signal(str, int)
    pull_finished = Signal(bool, str)

    def __init__(self, base_url: str, model_name: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.model_name = model_name
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            last_pct = 0
            for evt in OllamaTranslator.pull_model_stream(self.base_url, self.model_name):
                if evt.get("error"):
                    self.pull_finished.emit(False, str(evt["error"]))
                    return
                status_text = evt.get("status", "Baixando...")
                total = evt.get("total") or 0
                completed = evt.get("completed") or 0
                if total > 0:
                    last_pct = max(0, min(100, int((completed / total) * 100)))
                self.progress_update.emit(status_text, last_pct)
            self.pull_finished.emit(True, f"Modelo {self.model_name} instalado e pronto!")
        except Exception as exc:
            self.pull_finished.emit(False, f"Erro ao baixar {self.model_name}: {exc}")
        finally:
            self._running = False


class CalibreAddWorker(QObject):
    add_finished = Signal(bool, str)

    def __init__(self, book_path: str) -> None:
        super().__init__()
        self.book_path = book_path
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            ok, msg = add_book_to_calibre(self.book_path)
            self.add_finished.emit(ok, msg)
        except Exception as exc:
            self.add_finished.emit(False, str(exc))
        finally:
            self._running = False


class FetchModelsWorker(QObject):
    models_ready = Signal(list)
    fetch_error = Signal(str)

    def __init__(self, base_url: str, api_key: str) -> None:
        super().__init__()
        self.base_url = base_url
        self.api_key = api_key
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            models = OpenAICompatibleTranslator.list_models(self.base_url, self.api_key)
            self.models_ready.emit(models)
        except Exception as exc:
            self.fetch_error.emit(str(exc))
        finally:
            self._running = False


class BookAnalysisWorker(QObject):
    analysis_ready = Signal(object)
    analysis_error = Signal(str)

    def __init__(self, book_path: str, top_limit: int = 300) -> None:
        super().__init__()
        self.book_path = book_path
        self.top_limit = top_limit
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            res = analyze_book(self.book_path, top_limit=self.top_limit)
            self.analysis_ready.emit(res)
        except Exception as exc:
            self.analysis_error.emit(str(exc))
        finally:
            self._running = False


class AIClassifyWorker(QObject):
    classify_ready = Signal(list)
    classify_error = Signal(str)

    def __init__(self, analysis_result: Any, profile: ProviderProfile, top_n: int = 150) -> None:
        super().__init__()
        self.analysis_result = analysis_result
        self.profile = profile
        self.top_n = top_n
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            classified = classify_terms_with_llm(self.analysis_result, self.profile, top_n=self.top_n)
            self.classify_ready.emit(classified)
        except Exception as exc:
            self.classify_error.emit(str(exc))
        finally:
            self._running = False


class PreviewWorker(QObject):
    preview_done = Signal(str, str, float, object)
    preview_error = Signal(str)

    def __init__(self, translator: BaseTranslator, snippet: str) -> None:
        super().__init__()
        self.translator = translator
        self.snippet = snippet
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            translated, lat_ms, tps = self.translator.translate_preview(self.snippet)
            self.preview_done.emit(self.snippet, translated, lat_ms, tps)
        except Exception as exc:
            self.preview_error.emit(str(exc))
        finally:
            self._running = False


class EstimateWorker(QObject):
    estimate_ready = Signal(dict)
    estimate_error = Signal(str)

    def __init__(
        self,
        input_path: str,
        translator: BaseTranslator,
        chapter_range: Optional[tuple[int, int]] = None,
        skip_non_narrative: bool = False,
    ) -> None:
        super().__init__()
        self.input_path = input_path
        self.translator = translator
        self.chapter_range = chapter_range
        self.skip_non_narrative = skip_non_narrative
        self._running = False

    def isRunning(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True
        t = threading.Thread(target=self.run, daemon=True)
        t.start()

    def run(self) -> None:
        try:
            stats = estimate_translation_workload(
                input_path=self.input_path,
                translator=self.translator,
                chapter_range=self.chapter_range,
                skip_non_narrative=self.skip_non_narrative,
            )
            self.estimate_ready.emit(stats)
        except Exception as exc:
            self.estimate_error.emit(str(exc))
        finally:
            self._running = False


class TranslationWorker(QThread):
    progress_changed = Signal(int, int, str)
    chapter_done = Signal(int)
    glossary_updated = Signal(object)
    log_added = Signal(str)
    finished_ok = Signal(str)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(
        self,
        input_path: str,
        output_path: str,
        settings: dict[str, Any],
        cache: TranslationCache,
    ) -> None:
        super().__init__()
        self.input_path = input_path
        self.output_path = output_path
        self.settings = settings
        self.cache = cache
        self.job_store = JobStore(self.cache.db_path)
        self.cancel_event = threading.Event()
        self._last_log_msg = ""

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def _emit_log(self, msg: str) -> None:
        if msg == self._last_log_msg:
            return
        self._last_log_msg = msg
        ts = time.strftime("%H:%M:%S")
        self.log_added.emit(f"[{ts}] {msg}")

    def run(self) -> None:
        register_log_listener(self._emit_log)
        try:
            book_hash = self.settings.get("book_hash") or ""
            if self.settings.get("auto_glossary", False) and book_hash:
                existing_gloss = load_book_glossary(book_hash)
                if existing_gloss.is_empty():
                    self.progress_changed.emit(0, 100, "Analisando livro e gerando glossário automático...")
                    llm_prof = (
                        self.settings.get("provider_profile")
                        if self.settings["engine"] in ("openai_compat", "hybrid", "local_llm")
                        else None
                    )
                    generated = auto_generate_book_glossary(
                        self.input_path,
                        book_hash,
                        profile=llm_prof,
                        max_terms=60,
                        progress_cb=self._emit_log,
                    )
                    quick_notes = (self.settings.get("quick_glossary") or "").strip()
                    if quick_notes:
                        generated.merge(Glossary.from_text(quick_notes), overwrite=True)
                    self.settings["glossary"] = generated
                    self.glossary_updated.emit(generated)
                else:
                    self._emit_log(
                        f"[Glossário Auto] Reutilizando glossário salvo ({len(existing_gloss.entries)} termos) — cache preservado."
                    )

            self._emit_log(f"Iniciando tradução com motor '{self.settings['engine']}'...")
            translator = _build_translator_from_settings(self.settings, self.cache)

            def _on_progress(current: int, total: int, message: str) -> None:
                self.progress_changed.emit(int(current), max(1, int(total)), message)
                self._emit_log(message)

            final_path = translate_book(
                input_path=self.input_path,
                output_path=self.output_path,
                translator=translator,
                bilingual=self.settings["bilingual"],
                mobi_output_format=self.settings["mobi_output_format"],
                progress_callback=_on_progress,
                cancel_check=self.cancel_event.is_set,
                job_store=self.job_store,
                chapter_range=self.settings.get("chapter_range"),
                chapter_done_cb=self.chapter_done.emit,
                skip_non_narrative=bool(self.settings.get("skip_non_narrative", False)),
            )

            if hasattr(translator, "get_usage_summary"):
                usage = translator.get_usage_summary()
                if usage.get("total_tokens", 0) > 0:
                    self._emit_log(
                        f"[Tokens] Uso da API: {usage['prompt_tokens']:,} entrada + "
                        f"{usage['completion_tokens']:,} saída = {usage['total_tokens']:,} tokens "
                        f"({usage['requests']} reqs)."
                    )

            self._emit_log(f"Concluído! Arquivo salvo em: {final_path}")
            self.finished_ok.emit(final_path)

        except TranslationCancelled:
            self._emit_log("Tradução pausada/cancelada. Todo o progresso já feito foi salvo no cache.")
            self.cancelled.emit()
        except Exception as exc:
            self._emit_log(f"ERRO: {exc}")
            self.failed.emit(str(exc))
        finally:
            unregister_log_listener(self._emit_log)
            self.job_store.close()


class QARetranslateWorker(QThread):
    """Surgical worker that retranslates only QA-flagged segments and rebuilds output from cache."""

    progress_changed = Signal(int, int, str)
    log_added = Signal(str)
    finished_ok = Signal(str)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(
        self,
        input_path: str,
        output_path: str,
        settings: dict[str, Any],
        cache: TranslationCache,
        problematic_segments: list[dict[str, Any]],
    ) -> None:
        super().__init__()
        self.input_path = input_path
        self.output_path = output_path
        self.settings = settings
        self.cache = cache
        self.problematic_segments = problematic_segments
        self.cancel_event = threading.Event()
        self._last_log_msg = ""

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def _emit_log(self, msg: str) -> None:
        if msg == self._last_log_msg:
            return
        self._last_log_msg = msg
        ts = time.strftime("%H:%M:%S")
        self.log_added.emit(f"[{ts}] {msg}")

    def run(self) -> None:
        register_log_listener(self._emit_log)
        try:
            keys_to_delete = [p["cache_key"] for p in self.problematic_segments if p.get("cache_key")]
            if keys_to_delete:
                self.cache.delete_many(keys_to_delete, preserve_manual=True)

            translator = _build_translator_from_settings(self.settings, self.cache)

            seen_srcs: set[str] = set()
            unique_srcs: list[str] = []
            for p in self.problematic_segments:
                src = p.get("src") or ""
                if src.strip() and src not in seen_srcs:
                    seen_srcs.add(src)
                    unique_srcs.append(src)

            total = max(1, len(unique_srcs))
            self._emit_log(
                f"[QA Cirúrgico] Retraduzindo exclusivamente {len(unique_srcs)} segmento(s) problemático(s) (restante preservado no cache)..."
            )
            self.progress_changed.emit(0, total, f"QA Cirúrgico: retraduzindo {len(unique_srcs)} trecho(s)...")

            if unique_srcs:
                def _on_qa_progress(done: int, tot: int) -> None:
                    self.progress_changed.emit(
                        int(done),
                        max(1, int(tot)),
                        f"QA Cirúrgico: {done}/{tot} trechos...",
                    )

                translator.translate_batch(
                    unique_srcs,
                    cancel_check=self.cancel_event.is_set,
                    progress_cb=_on_qa_progress,
                )

            if self.cancel_event.is_set():
                raise TranslationCancelled("Retradução QA cancelada pelo usuário.")

            self.progress_changed.emit(total, total, "Reconstruindo livro atualizado a partir do cache...")
            final_path = export_partial(
                input_path=self.input_path,
                output_path=self.output_path,
                base_translator=translator,
                cache=self.cache,
                bilingual=bool(self.settings.get("bilingual", False)),
                mobi_output_format=self.settings.get("mobi_output_format", "mobi"),
                chapter_range=self.settings.get("chapter_range"),
                skip_non_narrative=bool(self.settings.get("skip_non_narrative", False)),
            )
            self._emit_log(f"[QA Cirúrgico] Concluído! Arquivo atualizado em: {final_path}")
            self.finished_ok.emit(final_path)
        except TranslationCancelled:
            self._emit_log("[QA Cirúrgico] Pausado/cancelado — progresso parcial salvo no cache.")
            self.cancelled.emit()
        except Exception as exc:
            self._emit_log(f"[QA Cirúrgico] ERRO: {exc}")
            self.failed.emit(str(exc))
        finally:
            unregister_log_listener(self._emit_log)
