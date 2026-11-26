"""100% Native Qt 6 (PySide6) Desktop Application for Book Translator (EPUB, PDF, MOBI/AZW3)."""

from __future__ import annotations

from collections import deque
from dataclasses import replace
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Optional

from PySide6.QtCore import QEvent, QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QDragEnterEvent, QDropEvent, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app_paths import get_asset_path, get_data_dir, get_default_output_dir, get_settings_path
from book_analyzer import analyze_book, auto_generate_book_glossary, classify_terms_with_llm
from glossary import Glossary, GlossaryEntry, load_book_glossary, save_book_glossary
from job_store import JobStore, compute_file_hash
from mobi_processor import add_book_to_calibre, find_calibredb, find_ebook_convert
from pipeline import SUPPORTED_EXTENSIONS, export_partial, extract_preview_snippet, list_book_units, translate_book
from providers import (
    ProviderProfile,
    discover_local_servers,
    get_profile_by_id,
    get_profile_models,
    is_local_profile,
    is_ollama_profile,
    load_profiles,
    reset_default_profiles,
    save_profiles,
)
from qa import check_segment, run_qa_batch
from section_classifier import section_icon
from translator_engine import (
    BaseTranslator,
    CacheOnlyTranslator,
    GoogleBatchTranslator,
    HybridTranslator,
    LMStudioTranslator,
    OllamaTranslator,
    OpenAICompatibleTranslator,
    TranslationCache,
    TranslationCancelled,
    build_translator,
    register_log_listener,
    unregister_log_listener,
)

APP_DIR = get_data_dir()
DEFAULT_OUTPUT_DIR = get_default_output_dir()
SETTINGS_PATH = get_settings_path()


DARK_STYLESHEET = """
QMainWindow, QDialog, QWidget#scrollContent {
    background-color: #0b1120;
    color: #e2e8f0;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}
QScrollArea {
    border: none;
    background-color: #0b1120;
}
QScrollBar:vertical {
    background: #0b1120;
    width: 9px;
    margin: 2px;
    border-radius: 4px;
}
QScrollBar::handle:vertical {
    background: #334155;
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #475569;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar:horizontal {
    background: #0b1120;
    height: 9px;
    margin: 2px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal {
    background: #334155;
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: #475569;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QTabWidget#mainTabs::pane {
    border: none;
    border-top: 1px solid #1e2d45;
    background-color: #0b1120;
}
QTabBar::tab {
    background-color: #0f172a;
    color: #94a3b8;
    border: 1px solid #1e2d45;
    border-bottom: none;
    border-top-left-radius: 9px;
    border-top-right-radius: 9px;
    padding: 9px 18px;
    margin-right: 4px;
    font-weight: 600;
}
QTabBar::tab:hover {
    color: #e2e8f0;
    background-color: #162238;
}
QTabBar::tab:selected {
    background-color: #131c31;
    color: #38bdf8;
    border-color: #294164;
    border-bottom: 2px solid #38bdf8;
}
QFrame#headerCard {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #111b30, stop:1 #15223b);
    border: 1px solid #233554;
    border-radius: 14px;
}
QFrame#fileWarningBanner {
    background-color: #2a1c0b;
    border: 1px solid #d97706;
    border-radius: 9px;
    padding: 6px 12px;
}
QGroupBox {
    background-color: #131c31;
    border: 1px solid #22324d;
    border-radius: 12px;
    margin-top: 14px;
    padding: 18px 15px 13px 15px;
    font-weight: 600;
    color: #e2e8f0;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 14px;
    padding: 0 8px;
    color: #38bdf8;
    font-size: 13px;
    font-weight: 700;
}
QLabel {
    color: #cbd5e1;
}
QLabel#titleLabel {
    font-size: 20px;
    font-weight: 700;
    color: #f8fafc;
}
QLabel#subtitleLabel {
    font-size: 12px;
    color: #94a3b8;
}
QLabel#versionBadge {
    background-color: #142847;
    border: 1px solid #0ea5e9;
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 700;
    color: #7dd3fc;
}
QLabel.badge {
    background-color: #10192b;
    border: 1px solid #293b57;
    border-radius: 12px;
    padding: 4px 11px;
    font-size: 12px;
    font-weight: 600;
}
QFrame#dropZone {
    background-color: #0e1628;
    border: 2px dashed #334a6e;
    border-radius: 12px;
    padding: 18px;
}
QFrame#dropZone:hover {
    border-color: #38bdf8;
    background-color: #122038;
}
QFrame#dropZone[dragActive="true"] {
    border-color: #22c55e;
    background-color: #122a36;
}
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {
    background-color: #0b1323;
    color: #f1f5f9;
    border: 1px solid #273854;
    border-radius: 8px;
    padding: 6px 10px;
    selection-background-color: #0284c7;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #38bdf8;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #131c31;
    color: #f1f5f9;
    border: 1px solid #2d4263;
    selection-background-color: #0284c7;
    outline: 0;
}
QListWidget, QTableWidget {
    background-color: #0b1323;
    color: #e2e8f0;
    border: 1px solid #22324d;
    border-radius: 8px;
    gridline-color: #1e2d45;
}
QHeaderView::section {
    background-color: #162238;
    color: #cbd5e1;
    border: none;
    border-bottom: 1px solid #293b57;
    padding: 6px 8px;
    font-weight: 600;
}
QSplitter::handle {
    background-color: #1e2d45;
    width: 3px;
}
QPushButton {
    background-color: #162238;
    color: #e2e8f0;
    border: 1px solid #2d4263;
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover:enabled {
    border-color: #38bdf8;
    background-color: #1d2d4a;
    color: #ffffff;
}
QPushButton:pressed:enabled {
    background-color: #131f35;
}
QPushButton:disabled {
    opacity: 0.45;
    color: #64748b;
}
QPushButton#btnPrimary {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #38bdf8, stop:1 #0ea5e9);
    color: #06253a;
    border: none;
    padding: 10px 20px;
    font-size: 14px;
    font-weight: 700;
}
QPushButton#btnPrimary:hover:enabled {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7dd3fc, stop:1 #38bdf8);
    color: #06253a;
}
QPushButton#btnSuccess {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #22c55e, stop:1 #16a34a);
    color: #042812;
    border: none;
    font-weight: 700;
}
QPushButton#btnSuccess:hover:enabled {
    background-color: #4ade80;
    color: #042812;
}
QPushButton#btnInfo {
    background-color: #152c47;
    color: #7dd3fc;
    border: 1px solid #0284c7;
}
QPushButton#btnInfo:hover:enabled {
    background-color: #1c3b5e;
    border-color: #38bdf8;
}
QPushButton#btnCalibre {
    background-color: #142a2e;
    color: #6ee7b7;
    border: 1px solid #10b981;
}
QPushButton#btnCalibre:hover:enabled {
    background-color: #18383d;
    border-color: #34d399;
}
QPushButton#btnWarning {
    background-color: #3b260b;
    color: #fde68a;
    border: 1px solid #d97706;
}
QPushButton#btnWarning:hover:enabled {
    background-color: #543710;
}
QPushButton#btnDanger {
    background-color: #3b1518;
    color: #fca5a5;
    border: 1px solid #991b1b;
}
QPushButton#btnDanger:hover:enabled {
    background-color: #5c1c20;
}
QCheckBox, QRadioButton {
    color: #e2e8f0;
    spacing: 8px;
}
QProgressBar {
    background-color: #0b1323;
    border: 1px solid #273854;
    border-radius: 8px;
    height: 20px;
    text-align: center;
    color: #f8fafc;
    font-weight: 700;
}
QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0284c7, stop:0.55 #38bdf8, stop:1 #22c55e);
    border-radius: 7px;
}
"""


def load_settings() -> dict[str, Any]:
    data: dict[str, Any] = {"output_dir": DEFAULT_OUTPUT_DIR}
    if os.path.exists(SETTINGS_PATH):
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:
            pass
    if not data.get("output_dir"):
        data["output_dir"] = DEFAULT_OUTPUT_DIR
    return data


def save_settings(updates: dict[str, Any]) -> None:
    data = load_settings()
    data.update(updates)
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def sanitize_output_stem(stem: str) -> str:
    """Clean noisy library/archive suffixes (e.g. Anna's Archive hashes) from output filenames."""
    clean = (stem or "").strip()
    if not clean:
        return "livro"
    # Strip trailing archive attribution & md5/hash blocks like "-- 3e83e15b... -- Anna’s Archive"
    clean = re.sub(r"\s*--\s*(?:anna[’']s archive|z-?lib(?:rary)?|libgen|oceanofpdf).*$", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\s*\((?:z-?library|anna[’']s archive)\)\s*$", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\s*--\s*[0-9a-f]{16,}\s*$", "", clean, flags=re.IGNORECASE)
    # Strip existing translated/partial/chapter-range suffixes so outputs do not double up
    clean = re.sub(r"(?:_(?:traduzido|parcial|pt[-_]?br)|_cap\d+-\d+)+$", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"[\\/:*?\"<>|]+", " ", clean)
    clean = re.sub(r"\s*(?:--\s*){2,}", " -- ", clean)
    clean = re.sub(r"\s{2,}", " ", clean).strip(" -_.")
    if len(clean) > 80:
        truncated = clean[:80].rsplit(" ", 1)[0].strip(" -_.")
        clean = truncated if len(truncated) >= 24 else clean[:80].strip(" -_.")
    return clean or (stem.strip(" -_.") or "livro")


def is_likely_already_translated(path: str) -> tuple[bool, str]:
    """Detect whether the selected input file appears to be an already-translated export."""
    if not path:
        return False, ""
    base = os.path.basename(path)
    stem, _ = os.path.splitext(base)
    if re.search(r"(_traduzido|_parcial|_pt[-_]?br)(_cap\d+-\d+)?$", stem, re.IGNORECASE):
        return True, f"O nome do arquivo '{base}' indica que ele já foi traduzido ou exportado parcialmente."
    try:
        out_dir = os.path.abspath(DEFAULT_OUTPUT_DIR)
        parent = os.path.abspath(os.path.dirname(path))
        if os.path.commonpath([out_dir, parent]) == out_dir:
            return True, "Este arquivo está dentro da pasta de saída de livros traduzidos."
    except Exception:
        pass
    return False, ""


def resolve_clean_output_path(
    output_dir: str,
    stem: str,
    out_ext: str,
    chapter_range: Optional[tuple[int, int]] = None,
) -> str:
    os.makedirs(output_dir, exist_ok=True)
    stem = sanitize_output_stem(stem)
    suffix = f"_cap{chapter_range[0]}-{chapter_range[1]}" if chapter_range else ""
    candidate = os.path.join(output_dir, f"{stem}_traduzido{suffix}{out_ext}")
    if not os.path.exists(candidate):
        return candidate
    try:
        with open(candidate, "r+b"):
            return candidate
    except OSError:
        pass
    counter = 1
    while True:
        alt = os.path.join(output_dir, f"{stem}_traduzido{suffix}_{counter}{out_ext}")
        if not os.path.exists(alt):
            return alt
        try:
            with open(alt, "r+b"):
                return alt
        except OSError:
            counter += 1


def format_duration(seconds: float) -> str:
    secs = max(0, int(seconds))
    mins, rem = divmod(secs, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}h {mins:02d}m {rem:02d}s"
    if mins > 0:
        return f"{mins}m {rem:02d}s"
    return f"{rem}s"


class _NoWheelEventFilter(QObject):
    """Block accidental mouse-wheel value changes on closed combos and spinboxes."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel:
            if isinstance(watched, QComboBox):
                view = watched.view()
                if view is None or not view.isVisible():
                    event.ignore()
                    return True
            elif isinstance(watched, (QSpinBox, QDoubleSpinBox)):
                event.ignore()
                return True
        return super().eventFilter(watched, event)


def install_no_wheel_filters(root: QObject) -> _NoWheelEventFilter:
    """Attach a shared wheel-guard filter to all QComboBox/QSpinBox children of root."""
    filt = getattr(root, "_no_wheel_filter", None)
    if filt is None:
        filt = _NoWheelEventFilter(root)
        setattr(root, "_no_wheel_filter", filt)
    for cls in (QComboBox, QSpinBox, QDoubleSpinBox):
        for widget in root.findChildren(cls):
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            widget.installEventFilter(filt)
    return filt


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
            cache_count = self.cache.count()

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


def _build_translator_from_settings(
    settings: dict[str, Any],
    cache: TranslationCache,
) -> BaseTranslator:
    """Construct a translator instance from a translation settings snapshot."""
    return build_translator(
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


class ProviderConfigDialog(QDialog):
    """Dialog for configuring OpenAI-compatible and cloud LLM providers."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Gerenciar Perfis de Provedores de IA (/v1)")
        self.resize(780, 620)
        self.profiles: list[ProviderProfile] = load_profiles()
        self.current_index: int = -1
        self._init_ui()
        self._load_list()

    def _init_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        content_layout = QHBoxLayout()

        # Left list
        left_layout = QVBoxLayout()
        self.list_widget = QListWidget()
        self.list_widget.currentRowChanged.connect(self._on_profile_selected)
        left_layout.addWidget(self.list_widget)

        btns_list_row = QHBoxLayout()
        self.btn_new = QPushButton("Novo Perfil")
        self.btn_new.clicked.connect(self._create_new_profile)
        self.btn_delete = QPushButton("Excluir")
        self.btn_delete.clicked.connect(self._delete_profile)
        self.btn_reset = QPushButton("Padrões")
        self.btn_reset.clicked.connect(self._reset_defaults)
        btns_list_row.addWidget(self.btn_new)
        btns_list_row.addWidget(self.btn_delete)
        btns_list_row.addWidget(self.btn_reset)
        left_layout.addLayout(btns_list_row)
        content_layout.addLayout(left_layout, 1)

        # Right form
        form_group = QGroupBox("Configurações do Perfil")
        form_layout = QFormLayout(form_group)
        form_layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.edit_name = QLineEdit()
        self.edit_url = QLineEdit()
        self.edit_key = QLineEdit()
        self.edit_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.chk_show_key = QCheckBox("Exibir chave")
        self.chk_show_key.toggled.connect(
            lambda shown: self.edit_key.setEchoMode(
                QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
            )
        )
        key_layout = QHBoxLayout()
        key_layout.addWidget(self.edit_key, 1)
        key_layout.addWidget(self.chk_show_key)

        model_layout = QHBoxLayout()
        self.combo_model = QComboBox()
        self.combo_model.setEditable(True)
        self.btn_fetch_models = QPushButton("Buscar Modelos")
        self.btn_fetch_models.clicked.connect(self._fetch_models)
        model_layout.addWidget(self.combo_model, 1)
        model_layout.addWidget(self.btn_fetch_models)

        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(1, 16)
        self.spin_workers.setValue(1)

        self.spin_temp = QDoubleSpinBox()
        self.spin_temp.setRange(0.0, 1.0)
        self.spin_temp.setSingleStep(0.05)
        self.spin_temp.setValue(0.2)

        self.spin_batch_items = QSpinBox()
        self.spin_batch_items.setRange(1, 200)
        self.spin_batch_items.setValue(16)

        self.spin_batch_chars = QSpinBox()
        self.spin_batch_chars.setRange(500, 40000)
        self.spin_batch_chars.setSingleStep(500)
        self.spin_batch_chars.setValue(2800)

        self.chk_compact = QCheckBox("Formato compacto [[N]] (mais rápido e econômico)")

        self.combo_reasoning = QComboBox()
        self.combo_reasoning.addItem("Padrão do modelo", "")
        self.combo_reasoning.addItem("Desligado (none — mais rápido)", "none")
        self.combo_reasoning.addItem("Mínimo (minimal)", "minimal")
        self.combo_reasoning.addItem("Baixo (low)", "low")

        self.edit_ns = QLineEdit()

        form_layout.addRow("Nome:", self.edit_name)
        form_layout.addRow("URL Base (/v1):", self.edit_url)
        form_layout.addRow("Chave de API:", key_layout)
        form_layout.addRow("Modelo:", model_layout)
        form_layout.addRow("Concorrência (workers):", self.spin_workers)
        form_layout.addRow("Máx. blocos por lote:", self.spin_batch_items)
        form_layout.addRow("Máx. caracteres por lote:", self.spin_batch_chars)
        form_layout.addRow("Raciocínio (Gemini/OpenAI):", self.combo_reasoning)
        form_layout.addRow("", self.chk_compact)
        form_layout.addRow("Temperatura:", self.spin_temp)
        form_layout.addRow("Namespace do Cache:", self.edit_ns)

        content_layout.addWidget(form_group, 2)
        main_layout.addLayout(content_layout, 1)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch(1)
        self.btn_save = QPushButton("Salvar e Fechar")
        self.btn_save.setObjectName("btnPrimary")
        self.btn_save.clicked.connect(self._save_and_close)
        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.clicked.connect(self.reject)
        bottom_row.addWidget(self.btn_save)
        bottom_row.addWidget(self.btn_cancel)
        main_layout.addLayout(bottom_row)
        install_no_wheel_filters(self)

    def _load_list(self) -> None:
        self.list_widget.clear()
        for p in self.profiles:
            self.list_widget.addItem(f"{p.name} ({p.model})")
        if self.profiles:
            self.list_widget.setCurrentRow(0)

    def _save_current_fields_to_profile(self) -> None:
        if 0 <= self.current_index < len(self.profiles):
            p = self.profiles[self.current_index]
            p.name = self.edit_name.text().strip() or p.name
            p.base_url = self.edit_url.text().strip() or p.base_url
            raw_model = self.combo_model.currentText().strip().removeprefix("models/")
            p.model = raw_model or p.model
            p.workers = self.spin_workers.value()
            p.max_batch_items = self.spin_batch_items.value()
            p.max_batch_chars = self.spin_batch_chars.value()
            p.compact_format = self.chk_compact.isChecked()
            p.reasoning_effort = str(self.combo_reasoning.currentData() or "")
            p.temperature = self.spin_temp.value()
            p.cache_namespace = self.edit_ns.text().strip() or p.cache_namespace
            key = self.edit_key.text()
            p.set_api_key(key)

    def _on_profile_selected(self, row: int) -> None:
        if row == self.current_index:
            return
        self._save_current_fields_to_profile()
        self.current_index = row
        if 0 <= row < len(self.profiles):
            p = self.profiles[row]
            self.edit_name.setText(p.name)
            self.edit_url.setText(p.base_url)
            self.edit_key.setText(p.get_api_key())
            self.combo_model.clear()
            if p.model:
                self.combo_model.addItem(p.model)
                self.combo_model.setCurrentText(p.model)
            self.spin_workers.setValue(p.workers)
            self.spin_batch_items.setValue(max(1, min(200, int(getattr(p, "max_batch_items", 16)))))
            self.spin_batch_chars.setValue(max(500, min(40000, int(getattr(p, "max_batch_chars", 2800)))))
            self.chk_compact.setChecked(bool(getattr(p, "compact_format", False)))
            r_eff = (getattr(p, "reasoning_effort", "") or "").strip().lower()
            r_idx = self.combo_reasoning.findData(r_eff)
            self.combo_reasoning.setCurrentIndex(r_idx if r_idx >= 0 else 0)
            self.spin_temp.setValue(p.temperature)
            self.edit_ns.setText(p.cache_namespace)

    def _create_new_profile(self) -> None:
        self._save_current_fields_to_profile()
        import uuid
        new_id = f"custom_{uuid.uuid4().hex[:6]}"
        p = ProviderProfile(
            id=new_id,
            name="Novo Provedor",
            base_url="https://api.openai.com/v1",
            model="gpt-4o-mini",
            cache_namespace=new_id,
            workers=2,
            max_batch_items=30,
            max_batch_chars=6000,
            is_custom=True,
            compact_format=True,
        )
        self.profiles.append(p)
        self._load_list()
        self.list_widget.setCurrentRow(len(self.profiles) - 1)

    def _delete_profile(self) -> None:
        if 0 <= self.current_index < len(self.profiles):
            p = self.profiles[self.current_index]
            p.set_api_key("")
            del self.profiles[self.current_index]
            self.current_index = -1
            self._load_list()

    def _reset_defaults(self) -> None:
        reply = QMessageBox.question(
            self,
            "Restaurar Padrões",
            "Deseja restaurar a lista de perfis para os padrões de fábrica?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.profiles = reset_default_profiles()
            self.current_index = -1
            self._load_list()

    def _fetch_models(self) -> None:
        url = self.edit_url.text().strip()
        key = self.edit_key.text().strip()
        if not url:
            QMessageBox.warning(self, "Aviso", "Informe a URL Base primeiro.")
            return
        self.btn_fetch_models.setEnabled(False)
        self.btn_fetch_models.setText("Buscando...")
        QApplication.processEvents()
        try:
            models = OpenAICompatibleTranslator.list_models(url, key)
            if models:
                prev = self.combo_model.currentText()
                self.combo_model.clear()
                self.combo_model.addItems(models)
                if prev and prev in models:
                    self.combo_model.setCurrentText(prev)
                QMessageBox.information(
                    self, "Sucesso", f"{len(models)} modelo(s) encontrado(s)!"
                )
            else:
                QMessageBox.warning(
                    self, "Aviso", "Nenhum modelo retornado ou servidor inacessível."
                )
        finally:
            self.btn_fetch_models.setEnabled(True)
            self.btn_fetch_models.setText("Buscar Modelos")

    def _save_and_close(self) -> None:
        self._save_current_fields_to_profile()
        save_profiles(self.profiles)
        self.accept()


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
            trans_text, latency_ms, tps = self.translator.translate_preview(self.snippet)
            self.preview_done.emit(self.snippet, trans_text, latency_ms, tps)
        except Exception as exc:
            self.preview_error.emit(str(exc))
        finally:
            self._running = False


class PreviewDialog(QDialog):
    def __init__(
        self,
        orig_text: str,
        trans_text: str,
        latency_ms: float,
        tps: Optional[float],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Prévia de Tradução (1 Parágrafo)")
        self.resize(760, 480)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        top_row = QHBoxLayout()
        lbl_info = QLabel("<b>Prévia de teste • Nenhum dado foi gravado no cache SQLite</b>")
        lbl_info.setStyleSheet("color: #38bdf8;")
        top_row.addWidget(lbl_info)
        top_row.addStretch(1)

        speed_str = f" • ~{tps:.1f} tokens/s" if tps and tps > 0 else ""
        lbl_metrics = QLabel(f"Latência: {latency_ms:.0f} ms{speed_str}")
        lbl_metrics.setStyleSheet(
            "background: #162032; border: 1px solid #10b981; border-radius: 8px; padding: 4px 10px; color: #a3e635; font-weight: 600;"
        )
        top_row.addWidget(lbl_metrics)
        layout.addLayout(top_row)

        splitter = QSplitter(Qt.Orientation.Vertical)

        group_orig = QGroupBox("Texto Original:")
        layout_orig = QVBoxLayout(group_orig)
        edit_orig = QTextEdit()
        edit_orig.setPlainText(orig_text)
        edit_orig.setReadOnly(True)
        layout_orig.addWidget(edit_orig)
        splitter.addWidget(group_orig)

        group_trans = QGroupBox("Texto Traduzido:")
        layout_trans = QVBoxLayout(group_trans)
        edit_trans = QTextEdit()
        edit_trans.setPlainText(trans_text)
        edit_trans.setReadOnly(True)
        layout_trans.addWidget(edit_trans)
        splitter.addWidget(group_trans)

        layout.addWidget(splitter, 1)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch(1)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        bottom_row.addWidget(btn_close)
        layout.addLayout(bottom_row)


class BookGlossaryDialog(QDialog):
    """Interactive pre-translation decision panel for book glossary management."""

    def __init__(
        self,
        book_path: str,
        book_hash: str,
        parent: Optional[QWidget] = None,
        active_profile: Optional[ProviderProfile] = None,
    ) -> None:
        super().__init__(parent)
        self.book_path = book_path
        self.book_hash = book_hash
        self.active_profile = active_profile
        self.glossary: Glossary = load_book_glossary(book_hash)
        self.analysis_result = None
        self.setWindowTitle("Glossário Estruturado do Livro")
        self.resize(880, 560)
        self._init_ui()
        self._load_table()

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)

        top_row = QHBoxLayout()
        base_name = os.path.basename(self.book_path)
        self.lbl_info = QLabel(f"<b>Livro:</b> {base_name}")
        self.lbl_info.setStyleSheet("color: #38bdf8;")
        top_row.addWidget(self.lbl_info)
        top_row.addStretch(1)

        self.btn_analyze = QPushButton("1. Analisar Livro (Estatístico)")
        self.btn_analyze.clicked.connect(self._run_analysis)
        self.btn_ai_classify = QPushButton("2. Classificar com IA")
        self.btn_ai_classify.clicked.connect(self._run_ai_classification)
        self.btn_bulk = QPushButton("Aplicar em Massa...")
        self.btn_bulk.clicked.connect(self._apply_bulk_strategy)

        top_row.addWidget(self.btn_analyze)
        top_row.addWidget(self.btn_ai_classify)
        top_row.addWidget(self.btn_bulk)
        layout.addLayout(top_row)

        self.table = QTableWidget()
        self.table.setColumnCount(7)
        self.table.setHorizontalHeaderLabels([
            "Termo Original (Source)",
            "Freq.",
            "Categoria",
            "Estratégia",
            "Tradução (Target)",
            "Gênero",
            "Nota",
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        btn_row_table = QHBoxLayout()
        self.btn_add_term = QPushButton("+ Adicionar Termo")
        self.btn_add_term.clicked.connect(self._add_term)
        self.btn_remove_term = QPushButton("- Remover Selecionado")
        self.btn_remove_term.clicked.connect(self._remove_term)
        btn_row_table.addWidget(self.btn_add_term)
        btn_row_table.addWidget(self.btn_remove_term)
        btn_row_table.addStretch(1)
        layout.addLayout(btn_row_table)

        bottom_row = QHBoxLayout()
        self.btn_export = QPushButton("Exportar p/ Série...")
        self.btn_export.clicked.connect(self._export_series)
        self.btn_import = QPushButton("Importar de Série...")
        self.btn_import.clicked.connect(self._import_series)
        bottom_row.addWidget(self.btn_export)
        bottom_row.addWidget(self.btn_import)
        bottom_row.addStretch(1)

        self.btn_save = QPushButton("Salvar Glossário")
        self.btn_save.setObjectName("btnPrimary")
        self.btn_save.clicked.connect(self._save_and_close)
        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.clicked.connect(self.reject)
        bottom_row.addWidget(self.btn_save)
        bottom_row.addWidget(self.btn_cancel)
        layout.addLayout(bottom_row)
        install_no_wheel_filters(self)

    def _load_table(self) -> None:
        self.table.setRowCount(0)
        for entry in self.glossary.entries:
            self._add_row_for_entry(entry, freq=1)

    def _add_row_for_entry(self, entry: GlossaryEntry, freq: int = 1) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)

        item_src = QTableWidgetItem(entry.source)
        item_freq = QTableWidgetItem(str(freq))
        item_freq.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

        combo_cat = QComboBox()
        for cat in ["person", "place", "technique", "idiom", "term"]:
            combo_cat.addItem(cat, cat)
        if entry.category in ["person", "place", "technique", "idiom", "term"]:
            combo_cat.setCurrentText(entry.category)

        combo_strat = QComboBox()
        combo_strat.addItem("keep (manter original)", "keep")
        combo_strat.addItem("translate (traduzir)", "translate")
        combo_strat.addItem("adapt (adaptar)", "adapt")
        if entry.strategy in ("keep", "translate", "adapt"):
            idx = 0 if entry.strategy == "keep" else (1 if entry.strategy == "translate" else 2)
            combo_strat.setCurrentIndex(idx)

        edit_tgt = QLineEdit(entry.target)

        combo_gen = QComboBox()
        combo_gen.addItem("—", "")
        combo_gen.addItem("m (masc.)", "m")
        combo_gen.addItem("f (fem.)", "f")
        if entry.gender in ("m", "f"):
            combo_gen.setCurrentIndex(1 if entry.gender == "m" else 2)

        edit_note = QLineEdit(entry.note)

        filt = getattr(self, "_no_wheel_filter", None)
        if filt is not None:
            for cb in (combo_cat, combo_strat, combo_gen):
                cb.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                cb.installEventFilter(filt)

        self.table.setItem(row, 0, item_src)
        self.table.setItem(row, 1, item_freq)
        self.table.setCellWidget(row, 2, combo_cat)
        self.table.setCellWidget(row, 3, combo_strat)
        self.table.setCellWidget(row, 4, edit_tgt)
        self.table.setCellWidget(row, 5, combo_gen)
        self.table.setCellWidget(row, 6, edit_note)

    def _run_analysis(self) -> None:
        self.btn_analyze.setEnabled(False)
        self.btn_analyze.setText("Analisando livro...")
        QApplication.processEvents()
        try:
            res = analyze_book(self.book_path, top_limit=300)
            self.analysis_result = res
            existing_sources = {
                self.table.item(r, 0).text().strip().lower()
                for r in range(self.table.rowCount())
                if self.table.item(r, 0)
            }
            added = 0
            for term_occ in res.top_terms:
                if term_occ.term.lower() not in existing_sources:
                    strat = "keep" if term_occ.category_hint == "person" else "translate"
                    tgt = term_occ.term if strat == "keep" else ""
                    entry = GlossaryEntry(
                        source=term_occ.term,
                        target=tgt,
                        strategy=strat,
                        category=term_occ.category_hint,
                    )
                    self._add_row_for_entry(entry, freq=term_occ.frequency)
                    existing_sources.add(term_occ.term.lower())
                    added += 1
            QMessageBox.information(
                self, "Análise Concluída", f"Foram adicionados {added} termos/entidades detectados no livro!"
            )
        finally:
            self.btn_analyze.setEnabled(True)
            self.btn_analyze.setText("1. Analisar Livro (Estatístico)")

    def _run_ai_classification(self) -> None:
        if not self.analysis_result:
            QMessageBox.warning(self, "Aviso", "Execute a análise estatística primeiro (Passo 1).")
            return
        profiles = load_profiles()
        if not profiles and not self.active_profile:
            QMessageBox.warning(self, "Aviso", "Nenhum perfil de IA configurado.")
            return

        active_prof = self.active_profile or next((p for p in profiles if not is_local_profile(p)), profiles[0])
        self.btn_ai_classify.setEnabled(False)
        self.btn_ai_classify.setText("Classificando com IA...")
        QApplication.processEvents()
        try:
            classified = classify_terms_with_llm(self.analysis_result, active_prof, top_n=150)
            if not classified:
                QMessageBox.warning(self, "Aviso", "A IA não retornou classificações.")
                return

            class_map = {e.source.lower(): e for e in classified}
            for r in range(self.table.rowCount()):
                src_item = self.table.item(r, 0)
                if not src_item:
                    continue
                src = src_item.text().strip().lower()
                if src in class_map:
                    match = class_map[src]
                    cat_widget = self.table.cellWidget(r, 2)
                    if isinstance(cat_widget, QComboBox) and match.category:
                        cat_widget.setCurrentText(match.category)
                    strat_widget = self.table.cellWidget(r, 3)
                    if isinstance(strat_widget, QComboBox) and match.strategy:
                        idx = 0 if match.strategy == "keep" else (1 if match.strategy == "translate" else 2)
                        strat_widget.setCurrentIndex(idx)
                    tgt_widget = self.table.cellWidget(r, 4)
                    if isinstance(tgt_widget, QLineEdit) and match.target:
                        tgt_widget.setText(match.target)
                    gen_widget = self.table.cellWidget(r, 5)
                    if isinstance(gen_widget, QComboBox) and match.gender:
                        idx = 1 if match.gender == "m" else (2 if match.gender == "f" else 0)
                        gen_widget.setCurrentIndex(idx)

            QMessageBox.information(
                self, "Sucesso", f"{len(classified)} termos foram classificados pela IA!"
            )
        except Exception as exc:
            QMessageBox.critical(self, "Erro na Classificação", f"Falha ao chamar IA: {exc}")
        finally:
            self.btn_ai_classify.setEnabled(True)
            self.btn_ai_classify.setText("2. Classificar com IA")

    def _apply_bulk_strategy(self) -> None:
        cat, ok = QInputDialog.getItem(
            self,
            "Aplicar Estratégia em Massa",
            "Selecione a categoria alvo:",
            ["person", "place", "technique", "idiom", "term"],
            0,
            False,
        )
        if not ok:
            return
        strat, ok = QInputDialog.getItem(
            self,
            "Aplicar Estratégia em Massa",
            f"Definir estratégia para todos da categoria '{cat}':",
            ["keep (manter original)", "translate (traduzir)", "adapt (adaptar)"],
            0,
            False,
        )
        if not ok:
            return
        target_idx = 0 if "keep" in strat else (1 if "translate" in strat else 2)
        count = 0
        for r in range(self.table.rowCount()):
            cat_widget = self.table.cellWidget(r, 2)
            strat_widget = self.table.cellWidget(r, 3)
            if isinstance(cat_widget, QComboBox) and cat_widget.currentText() == cat:
                if isinstance(strat_widget, QComboBox):
                    strat_widget.setCurrentIndex(target_idx)
                    count += 1
        QMessageBox.information(self, "Aplicado", f"Estratégia aplicada a {count} termos da categoria '{cat}'.")

    def _add_term(self) -> None:
        entry = GlossaryEntry(source="Novo Termo", target="", strategy="translate")
        self._add_row_for_entry(entry, freq=1)

    def _remove_term(self) -> None:
        selected_rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        for r in selected_rows:
            self.table.removeRow(r)

    def _collect_entries(self) -> list[GlossaryEntry]:
        entries: list[GlossaryEntry] = []
        for r in range(self.table.rowCount()):
            src_item = self.table.item(r, 0)
            if not src_item or not src_item.text().strip():
                continue
            src = src_item.text().strip()
            cat_widget = self.table.cellWidget(r, 2)
            cat = cat_widget.currentText() if isinstance(cat_widget, QComboBox) else ""
            strat_widget = self.table.cellWidget(r, 3)
            strat = strat_widget.currentData() if isinstance(strat_widget, QComboBox) else "translate"
            tgt_widget = self.table.cellWidget(r, 4)
            tgt = tgt_widget.text().strip() if isinstance(tgt_widget, QLineEdit) else ""
            if not tgt and strat == "keep":
                tgt = src
            gen_widget = self.table.cellWidget(r, 5)
            gen = gen_widget.currentData() if isinstance(gen_widget, QComboBox) else ""
            note_widget = self.table.cellWidget(r, 6)
            note = note_widget.text().strip() if isinstance(note_widget, QLineEdit) else ""
            entries.append(GlossaryEntry(
                source=src,
                target=tgt,
                strategy=strat,
                category=cat,
                gender=gen,
                note=note,
            ))
        return entries

    def _export_series(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar Glossário de Série", "serie_glossario.json", "Arquivos JSON (*.json)"
        )
        if path:
            entries = self._collect_entries()
            g = Glossary(entries=entries, global_rules=self.glossary.global_rules)
            with open(path, "w", encoding="utf-8") as f:
                f.write(g.to_json())
            QMessageBox.information(self, "Exportado", f"Glossário exportado com sucesso para: {path}")

    def _import_series(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Importar Glossário de Série", "", "Arquivos JSON (*.json)"
        )
        if path:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    imported = Glossary.from_json(f.read())
            except Exception as exc:
                QMessageBox.critical(self, "Erro", f"Não foi possível ler o arquivo: {exc}")
                return

            reply = QMessageBox.question(
                self,
                "Mesclar Glossário",
                "Deseja sobrescrever termos existentes se houver conflito? (Escolha 'Não' para manter os termos atuais)",
            )
            overwrite = reply == QMessageBox.StandardButton.Yes

            current_entries = self._collect_entries()
            cur_g = Glossary(entries=current_entries, global_rules=self.glossary.global_rules)
            cur_g.merge(imported, overwrite=overwrite)
            self.glossary = cur_g
            self._load_table()
            QMessageBox.information(self, "Mesclagem Concluída", f"Glossário mesclado com {len(self.glossary.entries)} termos totais.")

    def _save_and_close(self) -> None:
        entries = self._collect_entries()
        self.glossary.entries = entries
        save_book_glossary(self.book_hash, self.glossary)
        self.accept()


class DropZoneFrame(QFrame):
    file_dropped = Signal(str)
    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    ext = os.path.splitext(url.toLocalFile())[1].lower()
                    if ext in SUPPORTED_EXTENSIONS:
                        self.setProperty("dragActive", True)
                        self.style().unpolish(self)
                        self.style().polish(self)
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self.setProperty("dragActive", False)
        self.style().unpolish(self)
        self.style().polish(self)

    def dropEvent(self, event: QDropEvent) -> None:
        self.setProperty("dragActive", False)
        self.style().unpolish(self)
        self.style().polish(self)
        for url in event.mimeData().urls():
            if url.isLocalFile():
                fpath = url.toLocalFile()
                if os.path.splitext(fpath)[1].lower() in SUPPORTED_EXTENSIONS:
                    self.file_dropped.emit(fpath)
                    event.acceptProposedAction()
                    return

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("TradutorNativo — EPUB, PDF, MOBI e AZW3")
        icon_path = get_asset_path("app_icon.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.resize(1000, 840)
        self.setMinimumSize(780, 620)
        self.setAcceptDrops(True)

        self.cache = TranslationCache()
        self.job_store = JobStore(self.cache.db_path)
        self.selected_input_path: Optional[str] = None
        self.last_output_path: Optional[str] = None
        self.ollama_models: list[str] = []
        self.lmstudio_models: list[str] = []
        self.status_worker: Optional[StatusWorker] = None
        self.pull_worker: Optional[OllamaPullWorker] = None
        self.trans_worker: Optional[TranslationWorker] = None
        self._qa_worker: Optional[QARetranslateWorker] = None
        self._partial_worker: Optional[PartialExportWorker] = None
        self._calibre_worker: Optional[CalibreAddWorker] = None
        self.trans_started_at: float = 0.0
        self._qa_problematic_segments: list[dict] = []
        self._qa_affected_chapters: list[int] = []
        self._qa_current_job_id: Optional[str] = None
        self._active_glossary: Optional[Glossary] = None
        self._last_run_settings: Optional[dict[str, Any]] = None
        self._book_units: list[dict] = []

        # UI decoupling buffer (T3.5)
        self._log_queue: deque[str] = deque()
        self._progress_queue: deque[tuple[int, int, str]] = deque()
        self.ui_update_timer = QTimer(self)
        self.ui_update_timer.setInterval(100)
        self.ui_update_timer.timeout.connect(self._drain_ui_queues)
        self.ui_update_timer.start()

        # Reader state (T3.2, T3.3)
        self._selected_file_hash: Optional[str] = None
        self._reader_chapters: list[dict] = []
        self._current_reader_job_id: Optional[str] = None
        self._current_reader_chapter: int = 0
        self._current_reader_segments: list[dict] = []
        self._loading_reader: bool = False
        self.reader_refresh_timer = QTimer(self)
        self.reader_refresh_timer.setInterval(1000)
        self.reader_refresh_timer.timeout.connect(self._on_reader_timer_tick)
        self.reader_refresh_timer.start()

        self._build_ui()
        install_no_wheel_filters(self)
        self._load_saved_settings()
        self._on_engine_changed()
        self.refresh_status()

    def _build_ui(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        container.setObjectName("scrollContent")
        root_layout = QVBoxLayout(container)
        root_layout.setContentsMargins(18, 16, 18, 22)
        root_layout.setSpacing(12)

        # Header Card
        header_card = QFrame()
        header_card.setObjectName("headerCard")
        header_row = QHBoxLayout(header_card)
        header_row.setContentsMargins(16, 12, 16, 12)
        header_row.setSpacing(14)

        self.lbl_logo = QLabel()
        self.lbl_logo.setFixedSize(44, 44)
        logo_path = get_asset_path("logo.png")
        if os.path.exists(logo_path):
            pix = QPixmap(logo_path)
            if not pix.isNull():
                self.lbl_logo.setPixmap(
                    pix.scaled(
                        44,
                        44,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        header_row.addWidget(self.lbl_logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_line = QHBoxLayout()
        title_line.setSpacing(8)
        title_lbl = QLabel("TradutorNativo")
        title_lbl.setObjectName("titleLabel")
        version_badge = QLabel("v2.0")
        version_badge.setObjectName("versionBadge")
        title_line.addWidget(title_lbl)
        title_line.addWidget(version_badge)
        title_line.addStretch(1)

        sub_lbl = QLabel(
            "Tradução de Livros EPUB, PDF, MOBI e AZW3 • Google 4x Paralelo, IA em Nuvem & IA Local"
        )
        sub_lbl.setObjectName("subtitleLabel")
        title_col.addLayout(title_line)
        title_col.addWidget(sub_lbl)
        header_row.addLayout(title_col, 1)

        self.btn_open_out_top = QPushButton("Abrir Pasta de Saída")
        self.btn_open_out_top.clicked.connect(lambda: self._open_in_explorer(self.output_dir_edit.text().strip()))
        header_row.addWidget(self.btn_open_out_top)
        root_layout.addWidget(header_card)

        # Status Group (Unified Local AI + Calibre + Cache)
        status_group = QGroupBox("Status do Sistema & IA Local")
        status_layout = QVBoxLayout(status_group)
        status_layout.setSpacing(10)

        badges_row = QHBoxLayout()
        self.lbl_local_ai_badge = QLabel("● IA Local: verificando...")
        self.lbl_local_ai_badge.setProperty("class", "badge")
        self.lbl_calibre_badge = QLabel("● Calibre: verificando...")
        self.lbl_calibre_badge.setProperty("class", "badge")
        self.lbl_cache_badge = QLabel("Cache: 0 segmentos")
        self.lbl_cache_badge.setProperty("class", "badge")

        badges_row.addWidget(self.lbl_local_ai_badge)
        badges_row.addWidget(self.lbl_calibre_badge)
        badges_row.addWidget(self.lbl_cache_badge)
        badges_row.addStretch(1)

        self.btn_refresh = QPushButton("Atualizar Status")
        self.btn_refresh.clicked.connect(self.refresh_status)
        self.btn_clear_cache = QPushButton("Limpar Cache")
        self.btn_clear_cache.clicked.connect(self._clear_cache)
        badges_row.addWidget(self.btn_refresh)
        badges_row.addWidget(self.btn_clear_cache)
        status_layout.addLayout(badges_row)

        urls_grid = QGridLayout()
        urls_grid.addWidget(QLabel("Baixar no Ollama:"), 0, 0)
        self.pull_combo = QComboBox()
        self.pull_combo.addItem("gemma3:4b (Recomendado RTX 3050 ~3.3 GB)", "gemma3:4b")
        self.pull_combo.addItem("qwen2.5:7b (Máxima qualidade ~4.7 GB)", "qwen2.5:7b")
        self.pull_combo.addItem("llama3.2:3b (Ultra leve ~2.0 GB)", "llama3.2:3b")
        urls_grid.addWidget(self.pull_combo, 0, 1, 1, 2)

        self.btn_pull = QPushButton("Baixar Modelo")
        self.btn_pull.clicked.connect(self._pull_ollama_model)
        urls_grid.addWidget(self.btn_pull, 0, 3)

        self.lbl_pull_status = QLabel("URLs dos servidores locais (Ollama/LM Studio) configuráveis em 'Editar Perfis...'.")
        self.lbl_pull_status.setStyleSheet("color: #94a3b8; font-size: 12px;")
        urls_grid.addWidget(self.lbl_pull_status, 1, 0, 1, 4)
        status_layout.addLayout(urls_grid)
        root_layout.addWidget(status_group)

        # File Selection Group
        file_group = QGroupBox("1. Arquivo do Livro")
        file_layout = QVBoxLayout(file_group)
        self.drop_zone = DropZoneFrame()
        dz_layout = QVBoxLayout(self.drop_zone)
        dz_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_drop_title = QLabel("Arraste seu livro (.epub, .pdf, .mobi, .azw3) aqui ou clique para escolher")
        self.lbl_drop_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_drop_title.setStyleSheet("font-weight: 600; font-size: 14px; color: #e2e8f0;")
        self.lbl_selected_file = QLabel("Nenhum arquivo selecionado")
        self.lbl_selected_file.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_selected_file.setStyleSheet("color: #38bdf8; font-weight: 600;")
        dz_layout.addWidget(self.lbl_drop_title)
        dz_layout.addWidget(self.lbl_selected_file)

        self.drop_zone.file_dropped.connect(self._set_input_file)
        self.drop_zone.clicked.connect(self._browse_input_file)
        file_layout.addWidget(self.drop_zone)

        self.file_warning_banner = QFrame()
        self.file_warning_banner.setObjectName("fileWarningBanner")
        warn_layout = QHBoxLayout(self.file_warning_banner)
        warn_layout.setContentsMargins(10, 6, 10, 6)
        self.lbl_file_warning = QLabel("")
        self.lbl_file_warning.setWordWrap(True)
        self.lbl_file_warning.setStyleSheet("color: #fde68a; font-weight: 600; font-size: 12px;")
        warn_layout.addWidget(self.lbl_file_warning)
        self.file_warning_banner.hide()
        file_layout.addWidget(self.file_warning_banner)

        root_layout.addWidget(file_group)

        # Translation Settings Group
        cfg_group = QGroupBox("2. Configurações de Tradução & Pasta de Destino")
        cfg_grid = QGridLayout(cfg_group)
        cfg_grid.setHorizontalSpacing(12)
        cfg_grid.setVerticalSpacing(10)

        cfg_grid.addWidget(QLabel("Motor de Tradução:"), 0, 0)
        self.engine_combo = QComboBox()
        self.engine_combo.addItem("Google Translate (Gratuito — 4x Paralelo)", "google")
        self.engine_combo.addItem("IA em Nuvem (Gemini, Groq, OpenRouter...)", "openai_compat")
        self.engine_combo.addItem("IA Local (Ollama, LM Studio e servidores /v1)", "local_llm")
        self.engine_combo.addItem("Híbrido (Google Rápido + Revisão IA)", "hybrid")
        self.engine_combo.currentIndexChanged.connect(self._on_engine_changed)
        cfg_grid.addWidget(self.engine_combo, 0, 1)

        self.lbl_provider = QLabel("Perfil:")
        self.lbl_provider.hide()
        cfg_grid.addWidget(self.lbl_provider, 0, 2)

        self.provider_row = QHBoxLayout()
        self.provider_combo = QComboBox()
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        self.btn_edit_providers = QPushButton("Editar Perfis...")
        self.btn_edit_providers.clicked.connect(self._open_provider_dialog)
        self.provider_row.addWidget(self.provider_combo, 1)
        self.provider_row.addWidget(self.btn_edit_providers)
        self.provider_widget = QWidget()
        self.provider_widget.setLayout(self.provider_row)
        self.provider_widget.hide()
        cfg_grid.addWidget(self.provider_widget, 0, 3)

        self.lbl_model = QLabel("Modelo Local:")
        self.lbl_model.hide()
        cfg_grid.addWidget(self.lbl_model, 1, 0)
        local_model_row = QHBoxLayout()
        local_model_row.setContentsMargins(0, 0, 0, 0)
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.btn_refresh_local_models = QPushButton("↻")
        self.btn_refresh_local_models.setToolTip("Atualizar lista de modelos locais disponíveis")
        self.btn_refresh_local_models.setFixedWidth(36)
        self.btn_refresh_local_models.clicked.connect(self.refresh_status)
        local_model_row.addWidget(self.model_combo, 1)
        local_model_row.addWidget(self.btn_refresh_local_models)
        self.local_model_widget = QWidget()
        self.local_model_widget.setLayout(local_model_row)
        self.local_model_widget.hide()
        cfg_grid.addWidget(self.local_model_widget, 1, 1, 1, 3)

        cfg_grid.addWidget(QLabel("Idioma de Origem:"), 2, 0)
        self.source_combo = QComboBox()
        for label, val in [
            ("Detectar automaticamente", "auto"),
            ("Inglês (English)", "English"),
            ("Espanhol (Spanish)", "Spanish"),
            ("Francês (French)", "French"),
            ("Alemão (German)", "German"),
            ("Italiano (Italian)", "Italian"),
            ("Japonês (Japanese)", "Japanese"),
            ("Chinês (Chinese)", "Chinese"),
            ("Coreano (Korean)", "Korean"),
            ("Russo (Russian)", "Russian"),
        ]:
            self.source_combo.addItem(label, val)
        cfg_grid.addWidget(self.source_combo, 2, 1)

        cfg_grid.addWidget(QLabel("Idioma de Destino:"), 2, 2)
        self.target_combo = QComboBox()
        for label, val in [
            ("Português (Brasil)", "Português do Brasil"),
            ("Inglês (English)", "English"),
            ("Espanhol (Spanish)", "Spanish"),
            ("Francês (French)", "French"),
            ("Alemão (German)", "German"),
            ("Italiano (Italian)", "Italian"),
        ]:
            self.target_combo.addItem(label, val)
        cfg_grid.addWidget(self.target_combo, 2, 3)

        cfg_grid.addWidget(QLabel("Saída p/ MOBI/AZW3:"), 3, 0)
        self.mobi_combo = QComboBox()
        self.mobi_combo.addItem("Manter .mobi (via Calibre)", "mobi")
        self.mobi_combo.addItem("Gerar .epub (estrutura mais fiel)", "epub")
        self.mobi_combo.addItem("Gerar .azw3 (via Calibre)", "azw3")
        cfg_grid.addWidget(self.mobi_combo, 3, 1)

        opt_row = QHBoxLayout()
        self.bilingual_check = QCheckBox("Modo Bilíngue (original acima)")
        self.editorial_chk = QCheckBox("Padrão editorial PT-BR (travessões)")
        self.editorial_chk.toggled.connect(lambda v: save_settings({"editorial_ptbr": v}))
        self.context_chk = QCheckBox("Contexto entre lotes (LLMs)")
        self.context_chk.setChecked(True)
        self.context_chk.toggled.connect(lambda v: save_settings({"use_context": v}))
        opt_row.addWidget(self.bilingual_check)
        opt_row.addWidget(self.editorial_chk)
        opt_row.addWidget(self.context_chk)
        cfg_grid.addLayout(opt_row, 3, 2, 1, 2)

        self.lbl_glossary = QLabel("Glossário / Instruções p/ IA (opcional):")
        cfg_grid.addWidget(self.lbl_glossary, 4, 0, Qt.AlignmentFlag.AlignTop)
        gloss_row = QHBoxLayout()
        self.glossary_edit = QPlainTextEdit()
        self.glossary_edit.setMaximumHeight(64)
        self.glossary_edit.setPlaceholderText(
            "Ex.: Não traduza nomes próprios como 'Li Ximing'. Traduza 'Dharma Artifact' como 'Artefato do Dharma'."
        )
        gloss_row.addWidget(self.glossary_edit, 1)
        self.btn_manage_glossary = QPushButton("Gerenciar Termos\ndo Livro...")
        self.btn_manage_glossary.setToolTip("Abrir painel visual de termos, entidades e glossário deste livro")
        self.btn_manage_glossary.clicked.connect(self._open_glossary_dialog)
        gloss_row.addWidget(self.btn_manage_glossary)
        cfg_grid.addLayout(gloss_row, 4, 1, 1, 3)

        cfg_grid.addWidget(QLabel("Intervalo:"), 5, 0)
        range_row = QHBoxLayout()
        self.range_group = QButtonGroup(self)
        self.radio_entire_book = QRadioButton("Livro inteiro")
        self.radio_entire_book.setChecked(True)
        self.radio_range_book = QRadioButton("Do capítulo/pág:")
        self.range_group.addButton(self.radio_entire_book)
        self.range_group.addButton(self.radio_range_book)

        self.combo_range_start = QComboBox()
        self.combo_range_start.setMinimumWidth(160)
        self.combo_range_start.setEnabled(False)

        self.lbl_range_to = QLabel("até:")
        self.lbl_range_to.setEnabled(False)

        self.combo_range_end = QComboBox()
        self.combo_range_end.setMinimumWidth(160)
        self.combo_range_end.setEnabled(False)

        self.lbl_units_info = QLabel("")
        self.lbl_units_info.setStyleSheet("color: #64748b; font-size: 11px;")

        self.radio_range_book.toggled.connect(self._on_range_toggled)

        range_row.addWidget(self.radio_entire_book)
        range_row.addWidget(self.radio_range_book)
        range_row.addWidget(self.combo_range_start)
        range_row.addWidget(self.lbl_range_to)
        range_row.addWidget(self.combo_range_end)
        range_row.addWidget(self.lbl_units_info)
        range_row.addStretch(1)
        cfg_grid.addLayout(range_row, 5, 1, 1, 3)

        checks_row6 = QHBoxLayout()
        self.chk_skip_non_narrative = QCheckBox("Pular elementos não narrativos (Capa, Folha de Rosto, Ficha, Sumário)")
        self.chk_skip_non_narrative.setChecked(True)
        self.chk_skip_non_narrative.toggled.connect(self._on_skip_non_narrative_toggled)
        self.auto_glossary_chk = QCheckBox("Gerar glossário automático antes de traduzir")
        self.auto_glossary_chk.setChecked(True)
        self.auto_glossary_chk.setToolTip(
            "Analisa o livro e cria um glossário consistente automaticamente antes da tradução se o livro ainda não tiver um"
        )
        self.auto_glossary_chk.toggled.connect(lambda v: save_settings({"auto_glossary": v}))
        checks_row6.addWidget(self.chk_skip_non_narrative)
        checks_row6.addWidget(self.auto_glossary_chk)
        checks_row6.addStretch(1)
        cfg_grid.addLayout(checks_row6, 6, 1, 1, 3)

        cfg_grid.addWidget(QLabel("Salvar livros em:"), 7, 0)
        out_row = QHBoxLayout()
        self.output_dir_edit = QLineEdit(DEFAULT_OUTPUT_DIR)
        self.output_dir_edit.editingFinished.connect(self._persist_output_dir)
        self.btn_pick_dir = QPushButton("Escolher Pasta...")
        self.btn_pick_dir.clicked.connect(self._pick_output_dir)
        self.btn_open_dir = QPushButton("Abrir Pasta")
        self.btn_open_dir.clicked.connect(lambda: self._open_in_explorer(self.output_dir_edit.text().strip()))
        out_row.addWidget(self.output_dir_edit, 1)
        out_row.addWidget(self.btn_pick_dir)
        out_row.addWidget(self.btn_open_dir)
        cfg_grid.addLayout(out_row, 7, 1, 1, 3)

        btn_start_row = QHBoxLayout()
        self.btn_start = QPushButton("Iniciar Tradução")
        self.btn_start.setObjectName("btnPrimary")
        self.btn_start.clicked.connect(self._start_translation)
        self.btn_preview = QPushButton("Testar 1 Parágrafo (Preview)")
        self.btn_preview.clicked.connect(self._start_preview)
        btn_start_row.addWidget(self.btn_start)
        btn_start_row.addWidget(self.btn_preview)
        btn_start_row.addStretch(1)
        cfg_grid.addLayout(btn_start_row, 8, 0, 1, 4)

        root_layout.addWidget(cfg_group)

        # Progress Group
        prog_group = QGroupBox("3. Progresso, Velocidade e Logs")
        prog_layout = QVBoxLayout(prog_group)
        prog_layout.setSpacing(8)

        prog_top = QHBoxLayout()
        self.lbl_step = QLabel("Pronto para traduzir.")
        self.lbl_step.setStyleSheet("font-weight: 600; color: #f8fafc;")
        self.lbl_metrics = QLabel("")
        self.lbl_metrics.setStyleSheet("color: #38bdf8; font-weight: 600;")
        prog_top.addWidget(self.lbl_step, 1)
        prog_top.addWidget(self.lbl_metrics)
        prog_layout.addLayout(prog_top)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        prog_layout.addWidget(self.progress_bar)

        self.lbl_saved_path = QLabel("")
        self.lbl_saved_path.setStyleSheet("color: #86efac; font-weight: 600;")
        self.lbl_saved_path.setWordWrap(True)
        self.lbl_saved_path.hide()
        prog_layout.addWidget(self.lbl_saved_path)

        self.logs_edit = QPlainTextEdit()
        self.logs_edit.setReadOnly(True)
        self.logs_edit.setMinimumHeight(140)
        self.logs_edit.setStyleSheet(
            "background-color: #080d1a; font-family: Consolas, monospace; font-size: 12px;"
        )
        prog_layout.addWidget(self.logs_edit)

        prog_btns = QHBoxLayout()
        self.btn_cancel = QPushButton("Cancelar / Pausar (Salva Cache)")
        self.btn_cancel.setObjectName("btnDanger")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_translation)

        self.btn_open_book = QPushButton("Abrir Livro")
        self.btn_open_book.setObjectName("btnInfo")
        self.btn_open_book.hide()
        self.btn_open_book.clicked.connect(self._open_translated_book)

        self.btn_show_file = QPushButton("Mostrar na Pasta")
        self.btn_show_file.setObjectName("btnSuccess")
        self.btn_show_file.hide()
        self.btn_show_file.clicked.connect(lambda: self._open_in_explorer(self.last_output_path or ""))

        self.btn_send_calibre = QPushButton("Enviar p/ Calibre")
        self.btn_send_calibre.setObjectName("btnCalibre")
        self.btn_send_calibre.hide()
        self.btn_send_calibre.clicked.connect(self._send_to_calibre)

        self.btn_save_as = QPushButton("Salvar Cópia Como...")
        self.btn_save_as.hide()
        self.btn_save_as.clicked.connect(self._save_copy_as)

        self.btn_export_partial = QPushButton("Gerar Arquivo Parcial Agora")
        self.btn_export_partial.setObjectName("btnInfo")
        self.btn_export_partial.setToolTip("Exportar os capítulos já traduzidos sem interromper o processo")
        self.btn_export_partial.hide()
        self.btn_export_partial.clicked.connect(self._export_partial_now)

        self.btn_retranslate_qa = QPushButton("Retraduzir Problemáticos (QA)")
        self.btn_retranslate_qa.setObjectName("btnWarning")
        self.btn_retranslate_qa.hide()
        self.btn_retranslate_qa.clicked.connect(self._retranslate_qa)

        prog_btns.addWidget(self.btn_cancel)
        prog_btns.addWidget(self.btn_export_partial)
        prog_btns.addWidget(self.btn_open_book)
        prog_btns.addWidget(self.btn_show_file)
        prog_btns.addWidget(self.btn_send_calibre)
        prog_btns.addWidget(self.btn_save_as)
        prog_btns.addWidget(self.btn_retranslate_qa)
        prog_btns.addStretch(1)
        prog_layout.addLayout(prog_btns)

        root_layout.addWidget(prog_group)

        scroll.setWidget(container)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("mainTabs")
        self.tabs.addTab(scroll, "Traduzir Livro")

        reader_widget = self._build_reader_tab()
        self.tabs.addTab(reader_widget, "Ler Agora (Leitor ao Vivo)")
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.setCentralWidget(self.tabs)

    def _build_reader_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        top_bar = QHBoxLayout()
        self.lbl_reader_book = QLabel("<b>Nenhum livro selecionado</b>")
        self.lbl_reader_book.setStyleSheet("font-size: 13px; color: #38bdf8;")
        top_bar.addWidget(self.lbl_reader_book)
        top_bar.addStretch(1)

        top_bar.addWidget(QLabel("Modo:"))
        self.reader_mode_combo = QComboBox()
        self.reader_mode_combo.addItem("Modo Leitura (Texto Fluido)", "reading")
        self.reader_mode_combo.addItem("Modo Comparação (Lado a Lado)", "compare")
        self.reader_mode_combo.currentIndexChanged.connect(self._on_reader_mode_changed)
        top_bar.addWidget(self.reader_mode_combo)

        self.btn_refresh_reader = QPushButton("Atualizar Leitor")
        self.btn_refresh_reader.clicked.connect(self._refresh_reader)
        top_bar.addWidget(self.btn_refresh_reader)

        self.btn_correct_glossary = QPushButton("Corrigir no Glossário...")
        self.btn_correct_glossary.clicked.connect(self._open_glossary_dialog)
        top_bar.addWidget(self.btn_correct_glossary)

        layout.addLayout(top_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_box = QGroupBox("Capítulos do Livro")
        left_layout = QVBoxLayout(left_box)
        left_layout.setContentsMargins(6, 8, 6, 8)
        self.reader_chapter_list = QListWidget()
        self.reader_chapter_list.currentRowChanged.connect(self._on_reader_chapter_selected)
        left_layout.addWidget(self.reader_chapter_list)
        splitter.addWidget(left_box)

        right_box = QGroupBox("Conteúdo do Capítulo")
        right_layout = QVBoxLayout(right_box)
        right_layout.setContentsMargins(6, 8, 6, 8)

        self.reader_stack = QStackedWidget()

        self.reader_browser = QTextBrowser()
        self.reader_browser.setOpenExternalLinks(True)
        self.reader_browser.setStyleSheet(
            "font-size: 15px; line-height: 1.6; padding: 16px; background-color: #0f172a; color: #e2e8f0; border: none;"
        )
        self.reader_stack.addWidget(self.reader_browser)

        self.reader_table = QTableWidget()
        self.reader_table.setColumnCount(3)
        self.reader_table.setHorizontalHeaderLabels([
            "Original (Inglês)",
            "Tradução (PT-BR) [Dê 2 cliques para editar]",
            "Status",
        ])
        self.reader_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.reader_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.reader_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.reader_table.cellChanged.connect(self._on_reader_cell_changed)
        self.reader_stack.addWidget(self.reader_table)

        right_layout.addWidget(self.reader_stack)
        splitter.addWidget(right_box)

        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)

        return widget

    def _get_selected_file_hash(self) -> str:
        if self._selected_file_hash:
            return self._selected_file_hash
        if not self.selected_input_path or not os.path.exists(self.selected_input_path):
            return ""
        self._selected_file_hash = compute_file_hash(self.selected_input_path)
        return self._selected_file_hash

    def _on_reader_timer_tick(self) -> None:
        if (
            hasattr(self, "tabs")
            and self.tabs.currentIndex() == 1
            and self.trans_worker
            and self.trans_worker.isRunning()
        ):
            self._refresh_reader()

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 1:
            self._refresh_reader()

    def _on_reader_mode_changed(self) -> None:
        mode = self.reader_mode_combo.currentData()
        if mode == "reading":
            self.reader_stack.setCurrentIndex(0)
        else:
            self.reader_stack.setCurrentIndex(1)
        self._display_chapter_content(self._current_reader_chapter)

    def _on_chapter_done(self, chapter_idx: int) -> None:
        if hasattr(self, "tabs") and self.tabs.currentIndex() == 1:
            self._refresh_reader()

    def _refresh_reader(self) -> None:
        if not self.selected_input_path or not os.path.exists(self.selected_input_path):
            self.lbl_reader_book.setText("<b>Nenhum livro selecionado</b>")
            self._reader_chapters = []
            self.reader_chapter_list.clear()
            self.reader_browser.clear()
            self.reader_table.setRowCount(0)
            return

        book_hash = self._get_selected_file_hash()
        latest_job = self.job_store.get_latest_job(book_hash)
        if not latest_job:
            base_name = os.path.basename(self.selected_input_path)
            self.lbl_reader_book.setText(f"<b>Livro:</b> {base_name} (inicie a tradução para gerar capítulos)")
            self._reader_chapters = []
            self.reader_chapter_list.clear()
            return

        job_id = latest_job["job_id"]
        self._current_reader_job_id = job_id
        base_name = os.path.basename(self.selected_input_path)
        self.lbl_reader_book.setText(
            f"<b>Livro:</b> {base_name} • Motor: {latest_job['engine']} ({latest_job['model']})"
        )

        chapters = self.job_store.get_chapters(job_id)
        self._reader_chapters = chapters
        cur_row = self.reader_chapter_list.currentRow()

        new_labels = []
        for ch in chapters:
            icon = section_icon(ch.get("section_type", ""), ch["status"])
            ch_title = (ch.get("title") or "").strip() or f"Cap {ch['chapter'] + 1}"
            new_labels.append(f"{icon} {ch_title} ({ch['done_segments']}/{ch['total_segments']})")
        existing_labels = [
            self.reader_chapter_list.item(i).text()
            for i in range(self.reader_chapter_list.count())
        ]
        if new_labels != existing_labels:
            self.reader_chapter_list.blockSignals(True)
            try:
                self.reader_chapter_list.clear()
                for txt in new_labels:
                    self.reader_chapter_list.addItem(txt)
                if chapters:
                    target_row = cur_row if (0 <= cur_row < len(chapters)) else 0
                    self.reader_chapter_list.setCurrentRow(target_row)
            finally:
                self.reader_chapter_list.blockSignals(False)
            if chapters:
                target_row = cur_row if (0 <= cur_row < len(chapters)) else 0
                self._display_chapter_content(chapters[target_row]["chapter"])

    def _on_reader_chapter_selected(self, row: int) -> None:
        if 0 <= row < len(self._reader_chapters):
            chapter_idx = self._reader_chapters[row]["chapter"]
            self._display_chapter_content(chapter_idx)

    def _display_chapter_content(self, chapter_idx: int) -> None:
        if not self._current_reader_job_id:
            return
        self._current_reader_chapter = chapter_idx
        segments = self.job_store.get_segments(self._current_reader_job_id, chapter_idx)
        self._current_reader_segments = segments
        if not segments:
            self.reader_browser.setHtml("<p style='color: #94a3b8;'>Nenhum segmento encontrado neste capítulo.</p>")
            self.reader_table.setRowCount(0)
            return

        keys = [s["cache_key"] for s in segments]
        cached_translations = self.cache.get_many(keys)

        manual_keys = set()
        with self.cache._lock:
            for i in range(0, len(keys), 900):
                chk = keys[i : i + 900]
                ph = ",".join("?" for _ in chk)
                cur = self.cache._conn.execute(
                    f"SELECT cache_key FROM translations WHERE cache_key IN ({ph}) AND manual = 1", chk
                )
                for r in cur.fetchall():
                    manual_keys.add(r[0])

        mode = self.reader_mode_combo.currentData()
        if mode == "reading":
            html_parts = []
            for s in segments:
                tr = cached_translations.get(s["cache_key"])
                text = tr if tr else f"<span style='color: #64748b;'>{s['source_text']}</span>"
                html_parts.append(f"<p style='margin-bottom: 16px; font-size: 15px;'>{text}</p>")
            self.reader_browser.setHtml("".join(html_parts))
        else:
            self._loading_reader = True
            self.reader_table.setUpdatesEnabled(False)
            try:
                self.reader_table.setRowCount(len(segments))
                for r, s in enumerate(segments):
                    src_item = QTableWidgetItem(s["source_text"])
                    src_item.setFlags(src_item.flags() & ~Qt.ItemFlag.ItemIsEditable)

                    tr_text = cached_translations.get(s["cache_key"]) or ""
                    dst_item = QTableWidgetItem(tr_text)
                    dst_item.setFlags(dst_item.flags() | Qt.ItemFlag.ItemIsEditable)

                    is_man = s["cache_key"] in manual_keys
                    st_str = "Manual ✍️" if is_man else ("Traduzido" if tr_text else "Pendente")
                    st_item = QTableWidgetItem(st_str)
                    st_item.setFlags(st_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if is_man:
                        st_item.setForeground(QColor("#38bdf8"))
                    elif tr_text:
                        st_item.setForeground(QColor("#4ade80"))
                    else:
                        st_item.setForeground(QColor("#94a3b8"))

                    self.reader_table.setItem(r, 0, src_item)
                    self.reader_table.setItem(r, 1, dst_item)
                    self.reader_table.setItem(r, 2, st_item)
            finally:
                self.reader_table.setUpdatesEnabled(True)
                self._loading_reader = False

    def _on_reader_cell_changed(self, row: int, col: int) -> None:
        if self._loading_reader or col != 1:
            return
        if not (0 <= row < len(self._current_reader_segments)):
            return
        seg = self._current_reader_segments[row]
        item = self.reader_table.item(row, col)
        if not item:
            return
        new_text = item.text()
        cache_key = seg["cache_key"]
        src = seg["source_text"]
        self.cache.set(cache_key, src, new_text, manual=1)

        st_item = self.reader_table.item(row, 2)
        if st_item:
            st_item.setText("Manual ✍️")
            st_item.setForeground(QColor("#38bdf8"))
        self._on_log_queued(f"[Leitor] Segmento {row + 1} editado e protegido com manual=1.")

    def _on_log_queued(self, msg: str) -> None:
        self._log_queue.append(msg)

    def _on_progress_queued(self, current: int, total: int, message: str) -> None:
        self._progress_queue.append((current, total, message))

    def _drain_ui_queues(self) -> None:
        if self._log_queue:
            batch = []
            while self._log_queue:
                batch.append(self._log_queue.popleft())
            self.logs_edit.appendPlainText("\n".join(batch))
            self.logs_edit.document().setMaximumBlockCount(5000)

        if self._progress_queue:
            current, total, message = self._progress_queue[-1]
            self._progress_queue.clear()
            self._on_progress_changed(current, total, message)

    def _export_partial_now(self) -> None:
        if not self.selected_input_path or not os.path.exists(self.selected_input_path):
            QMessageBox.warning(self, "Aviso", "Nenhum livro selecionado.")
            return
        if self._partial_worker and self._partial_worker.isRunning():
            return

        out_dir = self._persist_output_dir()
        base = os.path.basename(self.selected_input_path)
        stem, ext = os.path.splitext(base)
        stem = sanitize_output_stem(stem)
        ext = ext.lower()
        mobi_fmt = self.mobi_combo.currentData()
        out_ext = ext if ext not in (".mobi", ".azw3") else f".{mobi_fmt}"
        partial_output = os.path.join(out_dir, f"{stem}_parcial{out_ext}")

        try:
            engine = self.engine_combo.currentData()
            provider_profile = self._effective_provider_profile(engine)
            ol_url = self._get_local_url("ollama_local", OllamaTranslator.DEFAULT_URL)
            lm_url = self._get_local_url("lmstudio_local", LMStudioTranslator.DEFAULT_URL)
            model_name = self.model_combo.currentText().strip()

            base_translator = build_translator(
                engine=engine,
                source_lang=self.source_combo.currentData(),
                target_lang=self.target_combo.currentData(),
                ollama_url=ol_url,
                ollama_model=model_name or "qwen2.5:7b",
                lmstudio_url=lm_url,
                lmstudio_model=model_name or "local-model",
                glossary=getattr(self, "_active_glossary", ""),
                cache=self.cache,
                provider_profile=provider_profile,
                editorial_ptbr=self.editorial_chk.isChecked(),
                use_context=self.context_chk.isChecked(),
            )
        except Exception as exc:
            self._on_log_queued(f"[Parcial] Erro ao preparar exportação: {exc}")
            QMessageBox.critical(self, "Erro na Exportação Parcial", str(exc))
            return

        self.btn_export_partial.setEnabled(False)
        self.btn_export_partial.setText("Exportando Parcial...")
        self._on_log_queued(f"[Parcial] Exportando arquivo parcial em segundo plano: {base}...")

        self._partial_worker = PartialExportWorker(
            input_path=self.selected_input_path,
            output_path=partial_output,
            base_translator=base_translator,
            cache=self.cache,
            bilingual=self.bilingual_check.isChecked(),
            mobi_output_format=mobi_fmt,
            chapter_range=self._selected_chapter_range(),
            skip_non_narrative=self.chk_skip_non_narrative.isChecked(),
        )

        def _on_ok(res_path: str) -> None:
            self.btn_export_partial.setEnabled(True)
            self.btn_export_partial.setText("Gerar Arquivo Parcial Agora")
            self._on_log_queued(f"[Parcial] Arquivo parcial gerado com sucesso: {res_path}")
            QMessageBox.information(
                self,
                "Arquivo Parcial Gerado",
                f"O arquivo parcial com todo o conteúdo traduzido até o momento foi salvo em:\n\n{res_path}\n\nA tradução principal continuou em andamento sem qualquer pausa!",
            )

        def _on_err(err: str) -> None:
            self.btn_export_partial.setEnabled(True)
            self.btn_export_partial.setText("Gerar Arquivo Parcial Agora")
            self._on_log_queued(f"[Parcial] Erro ao exportar arquivo parcial: {err}")
            QMessageBox.critical(self, "Erro na Exportação Parcial", err)

        self._partial_worker.export_ok.connect(_on_ok)
        self._partial_worker.export_failed.connect(_on_err)
        self._partial_worker.start()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self.drop_zone.dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.drop_zone.dropEvent(event)

    def _load_saved_settings(self) -> None:
        cfg = load_settings()
        self.output_dir_edit.setText(cfg.get("output_dir") or DEFAULT_OUTPUT_DIR)
        self.editorial_chk.setChecked(bool(cfg.get("editorial_ptbr", False)))
        self.context_chk.setChecked(bool(cfg.get("use_context", True)))
        self.chk_skip_non_narrative.setChecked(bool(cfg.get("skip_non_narrative", True)))
        self.auto_glossary_chk.setChecked(bool(cfg.get("auto_glossary", True)))

    def _persist_output_dir(self) -> str:
        raw = self.output_dir_edit.text().strip() or DEFAULT_OUTPUT_DIR
        abs_path = os.path.abspath(os.path.expanduser(raw))
        os.makedirs(abs_path, exist_ok=True)
        self.output_dir_edit.setText(abs_path)
        save_settings({"output_dir": abs_path})
        return abs_path

    def _pick_output_dir(self) -> None:
        current = self.output_dir_edit.text().strip() or DEFAULT_OUTPUT_DIR
        os.makedirs(current, exist_ok=True)
        chosen = QFileDialog.getExistingDirectory(
            self, "Escolha a pasta para salvar os livros traduzidos", current
        )
        if chosen:
            abs_path = os.path.abspath(chosen)
            self.output_dir_edit.setText(abs_path)
            save_settings({"output_dir": abs_path})

    def _open_in_explorer(self, target: str) -> None:
        if not target:
            target = self._persist_output_dir()
        if os.path.isfile(target):
            subprocess.Popen(f'explorer.exe /select,"{os.path.abspath(target)}"')
        else:
            os.makedirs(target, exist_ok=True)
            subprocess.Popen(["explorer.exe", os.path.abspath(target)])

    def _browse_input_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Selecionar livro para traduzir",
            "",
            "Livros (*.epub *.pdf *.mobi *.azw3);;Todos os arquivos (*.*)",
        )
        if chosen:
            self._set_input_file(chosen)

    def _on_range_toggled(self, checked: bool) -> None:
        self.combo_range_start.setEnabled(checked)
        self.lbl_range_to.setEnabled(checked)
        self.combo_range_end.setEnabled(checked)

    def _on_skip_non_narrative_toggled(self, checked: bool) -> None:
        save_settings({"skip_non_narrative": checked})
        self._populate_range_combos()

    def _selected_chapter_range(self) -> Optional[tuple[int, int]]:
        if not self.radio_range_book.isChecked() or self.combo_range_start.count() == 0:
            return None
        st_val = self.combo_range_start.currentData()
        en_val = self.combo_range_end.currentData()
        if st_val is None or en_val is None:
            return None
        s_i, e_i = int(st_val), int(en_val)
        return (min(s_i, e_i), max(s_i, e_i))

    def _populate_range_combos(self) -> None:
        self.combo_range_start.clear()
        self.combo_range_end.clear()
        units = self._book_units
        if not units:
            return
        skip_nn = self.chk_skip_non_narrative.isChecked()
        filtered = [u for u in units if u.get("is_narrative", True)] if skip_nn else units
        display_units = filtered if filtered else units
        for u in display_units:
            icon = u.get("icon") or ""
            label = u.get("display_label") or u.get("title") or f"Unidade {u['index'] + 1}"
            text = f"{icon} {label}".strip() if icon and icon not in ("⚪", "🟢") else label
            one_based = u["index"] + 1
            self.combo_range_start.addItem(text, one_based)
            self.combo_range_end.addItem(text, one_based)
        if display_units:
            self.combo_range_start.setCurrentIndex(0)
            self.combo_range_end.setCurrentIndex(len(display_units) - 1)

    def _set_input_file(self, path: str) -> None:
        if not os.path.exists(path):
            return
        self.selected_input_path = os.path.abspath(path)
        self._selected_file_hash = None
        try:
            self._selected_file_hash = compute_file_hash(self.selected_input_path)
        except Exception:
            pass
        mb = os.path.getsize(self.selected_input_path) / (1024 * 1024)
        self.lbl_selected_file.setText(
            f"Selecionado: {os.path.basename(self.selected_input_path)} ({mb:.2f} MB)"
        )
        self.btn_open_book.hide()
        self.btn_send_calibre.hide()
        warn, reason = is_likely_already_translated(self.selected_input_path)
        if warn:
            self.lbl_file_warning.setText(
                f"Aviso: {reason} Traduzir este arquivo novamente pode gerar texto retraduzido ou redundante."
            )
            self.file_warning_banner.show()
        else:
            self.lbl_file_warning.clear()
            self.file_warning_banner.hide()
        self._book_units = []
        try:
            units = list_book_units(self.selected_input_path)
            if units:
                self._book_units = units
                self._populate_range_combos()
                narrative_cnt = sum(1 for u in units if u.get("is_narrative", True))
                non_narrative_cnt = len(units) - narrative_cnt
                if non_narrative_cnt > 0:
                    self.lbl_units_info.setText(
                        f"({len(units)} seções: {narrative_cnt} narrativos, {non_narrative_cnt} pré/pós-textuais)"
                    )
                else:
                    self.lbl_units_info.setText(f"(Total detectado: {len(units)} unidades)")
            else:
                self._populate_range_combos()
                self.lbl_units_info.setText("(Contagem disponível após iniciar)")
        except Exception:
            self.lbl_units_info.setText("")
        if hasattr(self, "tabs") and self.tabs.currentIndex() == 1:
            self._refresh_reader()

    def _get_local_url(self, profile_id: str, default_url: str) -> str:
        prof = get_profile_by_id(profile_id)
        if prof and prof.base_url:
            url = prof.base_url.strip().rstrip("/")
            if is_ollama_profile(prof) and url.endswith("/v1"):
                url = url[:-3]
            return url
        return default_url

    def refresh_status(self) -> None:
        if self.status_worker and self.status_worker.isRunning():
            return
        self.btn_refresh.setEnabled(False)
        self.status_worker = StatusWorker(
            self._get_local_url("ollama_local", OllamaTranslator.DEFAULT_URL),
            self._get_local_url("lmstudio_local", LMStudioTranslator.DEFAULT_URL),
            self.cache,
        )
        self.status_worker.status_ready.connect(self._on_status_ready)
        self.status_worker.start()

    def _on_status_ready(self, data: dict) -> None:
        self.btn_refresh.setEnabled(True)
        ol = data["ollama"]
        lm = data["lmstudio"]
        self.ollama_models = ol.get("models", [])
        self.lmstudio_models = lm.get("models", [])

        servers = data.get("servers", [])
        if servers:
            parts = []
            for s in servers:
                cnt = len(s.get("models") or [])
                parts.append(f"{s['name']} ({cnt})" if cnt else s["name"])
            self.lbl_local_ai_badge.setText("● IA Local: " + " • ".join(parts))
            self.lbl_local_ai_badge.setStyleSheet(
                "background:#162032; border:1px solid #22c55e; border-radius:12px; padding:4px 10px; color:#86efac;"
            )
        else:
            self.lbl_local_ai_badge.setText("● IA Local: Offline")
            self.lbl_local_ai_badge.setStyleSheet(
                "background:#162032; border:1px solid #64748b; border-radius:12px; padding:4px 10px; color:#94a3b8;"
            )

        if data["calibre_found"]:
            self.lbl_calibre_badge.setText("● Calibre OK (MOBI/AZW3)")
            self.lbl_calibre_badge.setStyleSheet(
                "background:#162032; border:1px solid #22c55e; border-radius:12px; padding:4px 10px; color:#86efac;"
            )
        else:
            self.lbl_calibre_badge.setText("● Calibre ausente (MOBI→EPUB)")
            self.lbl_calibre_badge.setStyleSheet(
                "background:#162032; border:1px solid #f59e0b; border-radius:12px; padding:4px 10px; color:#fde68a;"
            )

        self.lbl_cache_badge.setText(f"Cache: {data['cache_segments']} segmentos")
        if self.engine_combo.currentData() == "local_llm":
            self._populate_model_combo()

    def _populate_model_combo(self) -> None:
        prof = self.provider_combo.currentData()
        prev = self.model_combo.currentText().strip()
        self.model_combo.clear()
        if isinstance(prof, ProviderProfile):
            if is_ollama_profile(prof):
                models = self.ollama_models or ([prof.model] if prof.model else ["qwen2.5:7b", "gemma3:4b"])
            elif prof.id == "lmstudio_local":
                models = self.lmstudio_models or ([prof.model] if prof.model else ["local-model"])
            else:
                models = get_profile_models(prof) or ([prof.model] if prof.model else ["default"])
            if prof.model and prof.model not in models:
                models = [prof.model, *models]
            self.model_combo.addItems(models)
            if prev and self.model_combo.findText(prev) >= 0:
                self.model_combo.setCurrentText(prev)
            elif prof.model:
                self.model_combo.setCurrentText(prof.model)

    def _open_provider_dialog(self) -> None:
        dlg = ProviderConfigDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._refresh_provider_combo()

    def _refresh_provider_combo(self) -> None:
        eng = self.engine_combo.currentData()
        prev_id = self.provider_combo.currentData().id if self.provider_combo.currentData() else None
        self.provider_combo.blockSignals(True)
        try:
            self.provider_combo.clear()
            profiles = load_profiles()
            if eng == "local_llm":
                filtered = [p for p in profiles if is_local_profile(p)] or profiles
            elif eng == "openai_compat":
                filtered = [p for p in profiles if not is_local_profile(p)] or profiles
            else:
                filtered = profiles
            for p in filtered:
                self.provider_combo.addItem(f"{p.name} ({p.model})", p)
            if prev_id:
                for idx in range(self.provider_combo.count()):
                    p = self.provider_combo.itemData(idx)
                    if p and p.id == prev_id:
                        self.provider_combo.setCurrentIndex(idx)
                        break
        finally:
            self.provider_combo.blockSignals(False)
        if eng == "local_llm":
            self._populate_model_combo()

    def _on_provider_changed(self) -> None:
        if self.engine_combo.currentData() == "local_llm":
            self._populate_model_combo()

    def _on_engine_changed(self) -> None:
        eng = self.engine_combo.currentData()
        is_profile_engine = eng in ("openai_compat", "local_llm", "hybrid")
        is_local = eng == "local_llm"

        self.lbl_provider.setVisible(is_profile_engine)
        self.provider_widget.setVisible(is_profile_engine)
        self.lbl_model.setVisible(is_local)
        self.local_model_widget.setVisible(is_local)

        if eng == "hybrid":
            self.lbl_provider.setText("Revisor IA:")
        elif eng == "local_llm":
            self.lbl_provider.setText("Servidor Local:")
        else:
            self.lbl_provider.setText("Perfil:")

        self.lbl_glossary.setVisible(True)
        self.glossary_edit.setVisible(True)
        if hasattr(self, "btn_manage_glossary"):
            self.btn_manage_glossary.setVisible(True)

        if is_profile_engine:
            self._refresh_provider_combo()

    def _effective_provider_profile(self, engine: str) -> Optional[ProviderProfile]:
        if engine not in ("openai_compat", "local_llm", "hybrid"):
            return None
        prof = self.provider_combo.currentData()
        if not isinstance(prof, ProviderProfile):
            return None
        if engine == "local_llm":
            chosen_model = self.model_combo.currentText().strip()
            if chosen_model and chosen_model != prof.model:
                return replace(prof, model=chosen_model)
        return prof

    def _get_preferred_ai_profile(self) -> Optional[ProviderProfile]:
        prof = self._effective_provider_profile(self.engine_combo.currentData())
        if prof is not None:
            return prof
        profiles = load_profiles()
        if not profiles:
            return None
        return next((p for p in profiles if not is_local_profile(p)), profiles[0])

    def _clear_cache(self) -> None:
        reply = QMessageBox.question(
            self,
            "Limpar Cache",
            "Deseja remover todos os segmentos traduzidos salvos no cache SQLite?",
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.cache.clear()
            self.refresh_status()

    def _pull_ollama_model(self) -> None:
        if self.pull_worker and self.pull_worker.isRunning():
            return
        model_name = self.pull_combo.currentData()
        base_url = self._get_local_url("ollama_local", OllamaTranslator.DEFAULT_URL)
        self.btn_pull.setEnabled(False)
        self.lbl_pull_status.setText(f"Iniciando download de {model_name}...")
        self.pull_worker = OllamaPullWorker(base_url, model_name)
        self.pull_worker.progress_update.connect(
            lambda msg, pct: self.lbl_pull_status.setText(f"{msg} ({pct}%)")
        )
        self.pull_worker.pull_finished.connect(self._on_pull_finished)
        self.pull_worker.start()

    def _on_pull_finished(self, ok: bool, msg: str) -> None:
        self.btn_pull.setEnabled(True)
        self.lbl_pull_status.setText(msg)
        if ok:
            self.refresh_status()

    def _open_glossary_dialog(self) -> None:
        if not self.selected_input_path or not os.path.exists(self.selected_input_path):
            QMessageBox.warning(
                self, "Arquivo necessário", "Selecione ou arraste um arquivo (.epub, .pdf, .mobi ou .azw3) primeiro."
            )
            return
        try:
            book_hash = self._get_selected_file_hash()
            dlg = BookGlossaryDialog(
                self.selected_input_path,
                book_hash,
                self,
                active_profile=self._get_preferred_ai_profile(),
            )
            if dlg.exec() == QDialog.DialogCode.Accepted:
                g = load_book_glossary(book_hash)
                self._active_glossary = g
                self.lbl_units_info.setText(f"Glossário do livro atualizado ({len(g.entries)} termos).")
                if (
                    self.job_store.get_latest_job(book_hash)
                    and not (self.trans_worker and self.trans_worker.isRunning())
                ):
                    reply = QMessageBox.question(
                        self,
                        "Retraduzir trechos alterados?",
                        "Glossário salvo! Somente parágrafos que contenham termos alterados precisarão ser retraduzidos (os demais serão lidos do cache).\n\n"
                        f"Total de termos no glossário: {len(g.entries)}. Deseja aplicar agora?",
                    )
                    if reply == QMessageBox.StandardButton.Yes:
                        self._start_translation()
        except Exception as exc:
            self._on_log_queued(f"[Glossário] Erro ao abrir painel: {exc}")
            QMessageBox.critical(self, "Erro no Glossário", f"Não foi possível abrir os termos do livro:\n\n{exc}")

    def _start_preview(self) -> None:
        if not self.selected_input_path or not os.path.exists(self.selected_input_path):
            QMessageBox.warning(
                self, "Arquivo necessário", "Selecione ou arraste um arquivo (.epub, .pdf, .mobi ou .azw3) primeiro."
            )
            return

        try:
            snippet = extract_preview_snippet(self.selected_input_path, min_chars=200)
        except Exception as exc:
            self._on_log_queued(f"[Prévia] Erro na leitura: {exc}")
            QMessageBox.critical(self, "Erro na Leitura", f"Não foi possível extrair prévia do livro:\n\n{exc}")
            return

        if not snippet:
            QMessageBox.warning(
                self,
                "Aviso",
                "Nenhum parágrafo de texto encontrado para prévia rápida neste formato.",
            )
            return

        engine = self.engine_combo.currentData()
        provider_profile = self._effective_provider_profile(engine)
        model_name = self.model_combo.currentText().strip()
        ol_url = self._get_local_url("ollama_local", OllamaTranslator.DEFAULT_URL)
        lm_url = self._get_local_url("lmstudio_local", LMStudioTranslator.DEFAULT_URL)

        try:
            book_hash = self._get_selected_file_hash()
            active_glossary = load_book_glossary(book_hash)
            quick_notes = self.glossary_edit.toPlainText().strip()
            if quick_notes:
                quick_gloss = Glossary.from_text(quick_notes)
                active_glossary.merge(quick_gloss, overwrite=True)

            translator = build_translator(
                engine=engine,
                source_lang=self.source_combo.currentData(),
                target_lang=self.target_combo.currentData(),
                ollama_url=ol_url,
                ollama_model=model_name or "qwen2.5:7b",
                lmstudio_url=lm_url,
                lmstudio_model=model_name or "local-model",
                glossary=active_glossary,
                cache=self.cache,
                provider_profile=provider_profile,
                editorial_ptbr=self.editorial_chk.isChecked(),
                use_context=self.context_chk.isChecked(),
            )
        except Exception as exc:
            self._on_log_queued(f"[Prévia] Erro de configuração: {exc}")
            QMessageBox.critical(self, "Erro de Configuração", str(exc))
            return

        self.btn_preview.setEnabled(False)
        self.lbl_step.setText("Gerando prévia de 1 parágrafo...")

        self.preview_worker = PreviewWorker(translator, snippet)

        def _on_done(orig: str, trans: str, latency_ms: float, tps: Optional[float]) -> None:
            self.btn_preview.setEnabled(True)
            self.lbl_step.setText("Pronto para traduzir.")
            dlg = PreviewDialog(orig, trans, latency_ms, tps, self)
            dlg.exec()

        def _on_error(err: str) -> None:
            self.btn_preview.setEnabled(True)
            self.lbl_step.setText("Pronto para traduzir.")
            QMessageBox.critical(self, "Erro na Prévia", f"Falha ao gerar prévia: {err}")

        self.preview_worker.preview_done.connect(_on_done)
        self.preview_worker.preview_error.connect(_on_error)
        self.preview_worker.start()

    def _start_translation(self) -> None:
        if not self.selected_input_path or not os.path.exists(self.selected_input_path):
            QMessageBox.warning(
                self, "Arquivo necessário", "Selecione ou arraste um arquivo (.epub, .pdf, .mobi ou .azw3) primeiro."
            )
            return

        warn_translated, warn_reason = is_likely_already_translated(self.selected_input_path)
        if warn_translated:
            reply = QMessageBox.question(
                self,
                "Arquivo já traduzido?",
                f"{warn_reason}\n\nDeseja realmente traduzir este arquivo mesmo assim?",
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        try:
            engine = self.engine_combo.currentData()
            ollama_url = self._get_local_url("ollama_local", OllamaTranslator.DEFAULT_URL)
            lmstudio_url = self._get_local_url("lmstudio_local", LMStudioTranslator.DEFAULT_URL)
            model_name = self.model_combo.currentText().strip()
            provider_profile = self._effective_provider_profile(engine)

            if engine in ("openai_compat", "hybrid"):
                if not provider_profile:
                    QMessageBox.warning(
                        self,
                        "Perfil necessário",
                        "Selecione ou crie um perfil de provedor em 'Editar Perfis...'.",
                    )
                    return
            elif engine == "local_llm":
                if not provider_profile:
                    QMessageBox.warning(
                        self,
                        "Servidor local necessário",
                        "Selecione ou crie um servidor local em 'Editar Perfis...'.",
                    )
                    return
                if is_ollama_profile(provider_profile):
                    ol_base = (provider_profile.base_url or ollama_url).strip().rstrip("/")
                    if ol_base.endswith("/v1"):
                        ol_base = ol_base[:-3]
                    st = OllamaTranslator.check_status(ol_base)
                    if not st["online"]:
                        QMessageBox.warning(
                            self,
                            "Ollama Offline",
                            f"Ollama não está acessível em {ol_base}. Inicie o Ollama ou escolha outro motor.",
                        )
                        return
                    if not provider_profile.model and st.get("models"):
                        provider_profile = replace(provider_profile, model=st["models"][0])
                else:
                    st = OpenAICompatibleTranslator.check_status(
                        provider_profile.base_url,
                        provider_profile.get_api_key(),
                    )
                    if not st["online"]:
                        QMessageBox.warning(
                            self,
                            "Servidor Local Offline",
                            f"{provider_profile.name} não está acessível em {st['url']}. Inicie o servidor local ou escolha outro motor.",
                        )
                        return
                    if not provider_profile.model and st.get("models"):
                        provider_profile = replace(provider_profile, model=st["models"][0])

            chapter_range = self._selected_chapter_range()
            skip_non_narrative = self.chk_skip_non_narrative.isChecked()

            out_dir = self._persist_output_dir()
            base = os.path.basename(self.selected_input_path)
            stem, ext = os.path.splitext(base)
            ext = ext.lower()
            mobi_fmt = self.mobi_combo.currentData()
            out_ext = ext if ext not in (".mobi", ".azw3") else f".{mobi_fmt}"
            output_path = resolve_clean_output_path(out_dir, stem, out_ext, chapter_range=chapter_range)

            book_hash = self._get_selected_file_hash()
            active_glossary = load_book_glossary(book_hash)
            quick_notes = self.glossary_edit.toPlainText().strip()
            if quick_notes:
                quick_gloss = Glossary.from_text(quick_notes)
                active_glossary.merge(quick_gloss, overwrite=True)
            self._active_glossary = active_glossary

            settings = {
                "engine": engine,
                "ollama_url": ollama_url,
                "ollama_model": (provider_profile.model if provider_profile else model_name) or "qwen2.5:7b",
                "lmstudio_url": lmstudio_url,
                "lmstudio_model": (provider_profile.model if provider_profile else model_name) or "local-model",
                "provider_profile": provider_profile,
                "editorial_ptbr": self.editorial_chk.isChecked(),
                "use_context": self.context_chk.isChecked(),
                "skip_non_narrative": skip_non_narrative,
                "source_lang": self.source_combo.currentData(),
                "target_lang": self.target_combo.currentData(),
                "mobi_output_format": mobi_fmt,
                "bilingual": self.bilingual_check.isChecked(),
                "glossary": active_glossary,
                "quick_glossary": quick_notes,
                "auto_glossary": self.auto_glossary_chk.isChecked(),
                "book_hash": book_hash,
                "chapter_range": chapter_range,
            }
            self._last_run_settings = dict(settings)

            self.btn_start.setEnabled(False)
            self.btn_cancel.setEnabled(True)
            self.btn_export_partial.show()
            self.btn_open_book.hide()
            self.btn_show_file.hide()
            self.btn_send_calibre.hide()
            self.btn_save_as.hide()
            self.lbl_saved_path.hide()
            self.logs_edit.clear()
            self.progress_bar.setValue(0)
            self.lbl_step.setText("Iniciando...")
            self.lbl_metrics.setText("")
            self.last_output_path = None
            self.trans_started_at = time.monotonic()

            self.trans_worker = TranslationWorker(
                self.selected_input_path, output_path, settings, self.cache
            )
            self.trans_worker.progress_changed.connect(self._on_progress_queued)
            self.trans_worker.log_added.connect(self._on_log_queued)
            self.trans_worker.chapter_done.connect(self._on_chapter_done)
            self.trans_worker.glossary_updated.connect(lambda g: setattr(self, "_active_glossary", g))
            self.trans_worker.finished_ok.connect(self._on_translation_ok)
            self.trans_worker.cancelled.connect(self._on_translation_cancelled)
            self.trans_worker.failed.connect(self._on_translation_failed)
            self.trans_worker.start()
        except Exception as exc:
            self.btn_start.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self._on_log_queued(f"[Erro Inicialização] {exc}")
            QMessageBox.critical(
                self,
                "Erro ao Iniciar Tradução",
                f"Ocorreu um erro ao preparar a tradução:\n\n{exc}",
            )

    def _on_progress_changed(self, current: int, total: int, message: str) -> None:
        pct = max(0, min(100, int((current / max(1, total)) * 100)))
        self.progress_bar.setValue(pct)
        self.lbl_step.setText(message)
        elapsed = max(0.05, time.monotonic() - self.trans_started_at)
        if current > 0 and total > current:
            rate = current / elapsed
            eta = (total - current) / max(rate, 0.01)
            self.lbl_metrics.setText(
                f"{rate:.1f} blocos/s • Decorrido: {format_duration(elapsed)} • Restante: ~{format_duration(eta)}"
            )
        else:
            self.lbl_metrics.setText(f"Decorrido: {format_duration(elapsed)}")

    def _cancel_translation(self) -> None:
        if self.trans_worker and self.trans_worker.isRunning():
            self.btn_cancel.setEnabled(False)
            self.lbl_step.setText("Cancelando após o lote atual (salvando cache)...")
            self.trans_worker.request_cancel()
        if self._qa_worker and self._qa_worker.isRunning():
            self.btn_cancel.setEnabled(False)
            self.lbl_step.setText("Cancelando retradução QA após o lote atual (salvando cache)...")
            self._qa_worker.request_cancel()

    def _on_translation_ok(self, output_path: str) -> None:
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_export_partial.hide()
        self.progress_bar.setValue(100)
        elapsed = time.monotonic() - self.trans_started_at
        self.lbl_step.setText("Tradução concluída com sucesso!")
        self.lbl_metrics.setText(f"Tempo total: {format_duration(elapsed)}")
        self.last_output_path = output_path
        self.lbl_saved_path.setText(f"Salvo em: {output_path}")
        self.lbl_saved_path.show()
        self.btn_open_book.show()
        self.btn_show_file.show()
        if find_calibredb():
            self.btn_send_calibre.setEnabled(True)
            self.btn_send_calibre.setText("Enviar p/ Calibre")
            self.btn_send_calibre.show()
        else:
            self.btn_send_calibre.hide()
        self.btn_save_as.show()
        self.refresh_status()

        # QA check over actually translated ("done") chapters only
        try:
            book_hash = self._get_selected_file_hash()
            latest_job = self.job_store.get_latest_job(book_hash)
            if latest_job:
                job_id = latest_job["job_id"]
                segments = self.job_store.get_segments_by_status(job_id, ("done",))
                if segments:
                    keys = [s["cache_key"] for s in segments]
                    cached = self.cache.get_many(keys)
                    seg_tuples = [(s["cache_key"], s["source_text"], cached.get(s["cache_key"]) or "") for s in segments]
                    qa_res = run_qa_batch(seg_tuples, glossary=getattr(self, "_active_glossary", None))
                    if qa_res["total_problematic"] > 0:
                        self._qa_problematic_segments = qa_res["problematic"]
                        problematic_keys = {p["cache_key"] for p in qa_res["problematic"]}
                        self._qa_affected_chapters = sorted({
                            s["chapter"] for s in segments
                            if s["cache_key"] in problematic_keys
                        })
                        self._qa_current_job_id = job_id
                        issues_summary = ", ".join(f"{k}: {v}" for k, v in qa_res["issue_counts"].items())
                        self.logs_edit.appendPlainText(
                            f"[QA] Detectados {qa_res['total_problematic']} segmentos problemáticos em {len(self._qa_affected_chapters)} capítulos ({issues_summary})."
                        )
                        self.btn_retranslate_qa.setText(f"Retraduzir Problemáticos ({qa_res['total_problematic']})")
                        self.btn_retranslate_qa.show()
                    else:
                        self._qa_problematic_segments = []
                        self._qa_affected_chapters = []
                        self.btn_retranslate_qa.hide()
                        self.logs_edit.appendPlainText(
                            f"[QA] Validação concluída: 100% dos {qa_res['total_checked']} segmentos conformes!"
                        )
        except Exception as exc:
            self.logs_edit.appendPlainText(f"[QA] Aviso: não foi possível executar QA automático: {exc}")

    def _retranslate_qa(self) -> None:
        if not self._qa_problematic_segments:
            return
        if not self.selected_input_path or not os.path.exists(self.selected_input_path):
            QMessageBox.warning(self, "Arquivo necessário", "Selecione o arquivo original do livro primeiro.")
            return
        if self._qa_worker and self._qa_worker.isRunning():
            return

        settings = dict(self._last_run_settings) if self._last_run_settings else {
            "engine": self.engine_combo.currentData(),
            "ollama_url": self._get_local_url("ollama_local", OllamaTranslator.DEFAULT_URL),
            "ollama_model": self.model_combo.currentText().strip() or "qwen2.5:7b",
            "lmstudio_url": self._get_local_url("lmstudio_local", LMStudioTranslator.DEFAULT_URL),
            "lmstudio_model": self.model_combo.currentText().strip() or "local-model",
            "provider_profile": self._effective_provider_profile(self.engine_combo.currentData()),
            "editorial_ptbr": self.editorial_chk.isChecked(),
            "use_context": self.context_chk.isChecked(),
            "skip_non_narrative": self.chk_skip_non_narrative.isChecked(),
            "source_lang": self.source_combo.currentData(),
            "target_lang": self.target_combo.currentData(),
            "mobi_output_format": self.mobi_combo.currentData(),
            "bilingual": self.bilingual_check.isChecked(),
            "glossary": self._active_glossary or load_book_glossary(self._get_selected_file_hash()),
            "chapter_range": self._selected_chapter_range(),
        }

        out_path = self.last_output_path
        if not out_path:
            out_dir = self._persist_output_dir()
            base = os.path.basename(self.selected_input_path)
            stem, ext = os.path.splitext(base)
            ext = ext.lower()
            mobi_fmt = settings.get("mobi_output_format", "mobi")
            out_ext = ext if ext not in (".mobi", ".azw3") else f".{mobi_fmt}"
            out_path = resolve_clean_output_path(out_dir, stem, out_ext, chapter_range=settings.get("chapter_range"))

        count_probs = len(self._qa_problematic_segments)
        self.btn_retranslate_qa.hide()
        self.btn_start.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.btn_export_partial.hide()
        self.progress_bar.setValue(0)
        self.lbl_step.setText(f"QA Cirúrgico: preparando {count_probs} trecho(s)...")
        self.lbl_metrics.setText("")
        self.trans_started_at = time.monotonic()

        self._qa_worker = QARetranslateWorker(
            input_path=self.selected_input_path,
            output_path=out_path,
            settings=settings,
            cache=self.cache,
            problematic_segments=list(self._qa_problematic_segments),
        )
        self._qa_worker.progress_changed.connect(self._on_progress_queued)
        self._qa_worker.log_added.connect(self._on_log_queued)
        self._qa_worker.finished_ok.connect(self._on_translation_ok)
        self._qa_worker.cancelled.connect(self._on_translation_cancelled)
        self._qa_worker.failed.connect(self._on_translation_failed)
        self._qa_worker.start()

    def _on_translation_cancelled(self) -> None:
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_export_partial.hide()
        self.lbl_step.setText("Pausado/Cancelado — progresso salvo no cache.")
        self.refresh_status()

    def _on_translation_failed(self, err: str) -> None:
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_export_partial.hide()
        self.lbl_step.setText(f"Erro: {err}")
        QMessageBox.critical(self, "Erro na tradução", err)
        self.refresh_status()

    def _save_copy_as(self) -> None:
        if not self.last_output_path or not os.path.exists(self.last_output_path):
            return
        ext = os.path.splitext(self.last_output_path)[1].lstrip(".")
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Salvar cópia do livro traduzido",
            self.last_output_path,
            f"Arquivo {ext.upper()} (*.{ext});;Todos os arquivos (*.*)",
        )
        if chosen and os.path.abspath(chosen) != os.path.abspath(self.last_output_path):
            shutil.copy2(self.last_output_path, chosen)
            self.lbl_saved_path.setText(f"Cópia salva em: {chosen}")

    def _open_translated_book(self) -> None:
        if not self.last_output_path or not os.path.exists(self.last_output_path):
            QMessageBox.warning(self, "Arquivo indisponível", "O arquivo traduzido não foi encontrado no disco.")
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(os.path.abspath(self.last_output_path))
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(self.last_output_path)))
        except Exception as exc:
            QMessageBox.critical(self, "Erro ao abrir livro", f"Não foi possível abrir o livro:\n\n{exc}")

    def _send_to_calibre(self) -> None:
        if not self.last_output_path or not os.path.exists(self.last_output_path):
            QMessageBox.warning(self, "Arquivo indisponível", "O arquivo traduzido não foi encontrado para envio.")
            return
        if self._calibre_worker and self._calibre_worker.isRunning():
            return
        self.btn_send_calibre.setEnabled(False)
        self.btn_send_calibre.setText("Enviando p/ Calibre...")
        self._calibre_worker = CalibreAddWorker(self.last_output_path)
        self._calibre_worker.add_finished.connect(self._on_calibre_finished)
        self._calibre_worker.start()

    def _on_calibre_finished(self, ok: bool, msg: str) -> None:
        self.btn_send_calibre.setEnabled(True)
        self.btn_send_calibre.setText("Enviar p/ Calibre")
        if ok:
            self.logs_edit.appendPlainText(f"[Calibre] {msg}")
            QMessageBox.information(self, "Calibre", f"Livro enviado para a biblioteca do Calibre!\n\n{msg}")
        else:
            self.logs_edit.appendPlainText(f"[Calibre Erro] {msg}")
            QMessageBox.warning(self, "Falha ao enviar p/ Calibre", msg)

    def closeEvent(self, event) -> None:
        for worker in (self.trans_worker, self._qa_worker):
            if worker and worker.isRunning():
                worker.request_cancel()
                worker.wait(5000)
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(DARK_STYLESHEET)
    icon_path = get_asset_path("app_icon.ico")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
