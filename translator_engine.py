"""Translation engine supporting Ollama (local LLM) and Google Translate (batch) with SQLite cache."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time
from typing import Callable, Generator, Optional

import requests
from requests.adapters import HTTPAdapter

from glossary import Glossary, GlossaryEntry

_BASE_RUNTIME_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)
DEFAULT_CACHE_PATH = os.path.join(_BASE_RUNTIME_DIR, "cache.db")
DEFAULT_LOG_PATH = os.path.join(_BASE_RUNTIME_DIR, "translator.log")
_LOG_LOCK = threading.Lock()
_LOG_LISTENERS: list[Callable[[str], None]] = []


def register_log_listener(cb: Callable[[str], None]) -> None:
    with _LOG_LOCK:
        if cb not in _LOG_LISTENERS:
            _LOG_LISTENERS.append(cb)


def unregister_log_listener(cb: Callable[[str], None]) -> None:
    with _LOG_LOCK:
        if cb in _LOG_LISTENERS:
            _LOG_LISTENERS.remove(cb)


def _log_event(message: str) -> None:
    """Append a timestamped diagnostic message to translator.log and notify listeners."""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with _LOG_LOCK:
            with open(DEFAULT_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"[{ts}] {message}\n")
            listeners = list(_LOG_LISTENERS)
    except Exception:
        listeners = []

    for listener in listeners:
        try:
            listener(message)
        except Exception:
            pass


def _should_cache(core: str, translated_core: str) -> bool:
    """Avoid caching untranslated fallback strings after network errors/429s."""
    src = (core or "").strip()
    dst = (translated_core or "").strip()
    if not dst:
        return False
    return dst != src or len(src) <= 15


class TranslationCancelled(Exception):
    """Raised when a translation job is cancelled by the user."""


class TranslationCache:
    """Thread-safe SQLite cache for translated segments."""

    def __init__(self, db_path: str = DEFAULT_CACHE_PATH) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    cache_key TEXT PRIMARY KEY,
                    source_text TEXT NOT NULL,
                    translated_text TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cur = self._conn.execute("PRAGMA table_info(translations)")
            cols = [r[1] for r in cur.fetchall()]
            if "manual" not in cols:
                self._conn.execute("ALTER TABLE translations ADD COLUMN manual INTEGER DEFAULT 0")
            self._conn.commit()

    @staticmethod
    def make_key(
        engine: str,
        model: str,
        source_lang: str,
        target_lang: str,
        glossary: str,
        text: str,
    ) -> str:
        payload = f"{engine}|{model}|{source_lang}|{target_lang}|{glossary.strip()}|{text}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, cache_key: str) -> Optional[str]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT translated_text FROM translations WHERE cache_key = ?",
                (cache_key,),
            )
            row = cur.fetchone()
            return row[0] if row else None

    def get_many(self, cache_keys: list[str]) -> dict[str, str]:
        if not cache_keys:
            return {}
        unique_keys = list(dict.fromkeys(cache_keys))
        found: dict[str, str] = {}
        with self._lock:
            for i in range(0, len(unique_keys), 900):
                chunk = unique_keys[i : i + 900]
                placeholders = ",".join("?" for _ in chunk)
                cur = self._conn.execute(
                    f"SELECT cache_key, translated_text FROM translations WHERE cache_key IN ({placeholders})",
                    chunk,
                )
                for k, v in cur.fetchall():
                    found[k] = v
        return found

    def set(self, cache_key: str, source_text: str, translated_text: str, manual: int = 0) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO translations (cache_key, source_text, translated_text, manual)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    translated_text = excluded.translated_text,
                    manual = excluded.manual
                WHERE translations.manual = 0 OR excluded.manual = 1
                """,
                (cache_key, source_text, translated_text, manual),
            )
            self._conn.commit()

    def set_many(self, rows: list[tuple[str, str, str]]) -> None:
        if not rows:
            return
        with self._lock:
            self._conn.executemany(
                """
                INSERT INTO translations (cache_key, source_text, translated_text, manual)
                VALUES (?, ?, ?, 0)
                ON CONFLICT(cache_key) DO UPDATE SET
                    translated_text = excluded.translated_text
                WHERE translations.manual = 0
                """,
                rows,
            )
            self._conn.commit()

    def delete(self, cache_key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM translations WHERE cache_key = ?", (cache_key,))
            self._conn.commit()

    def delete_many(self, cache_keys: list[str]) -> None:
        if not cache_keys:
            return
        with self._lock:
            for i in range(0, len(cache_keys), 900):
                chunk = cache_keys[i : i + 900]
                placeholders = ",".join("?" for _ in chunk)
                self._conn.execute(
                    f"DELETE FROM translations WHERE cache_key IN ({placeholders})", chunk
                )
            self._conn.commit()

    def count(self) -> int:
        with self._lock:
            cur = self._conn.execute("SELECT COUNT(*) FROM translations")
            row = cur.fetchone()
            return int(row[0]) if row else 0

    def clear(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM translations")
            self._conn.commit()


def _split_outer_whitespace(text: str) -> tuple[str, str, str]:
    match = re.match(r"^(\s*)([\s\S]*?)(\s*)$", text)
    if not match:
        return "", text, ""
    return match.group(1), match.group(2), match.group(3)


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```\s*$", "", cleaned)
    return cleaned.strip()


# lowercase letter (or closing quote/bracket) + sentence punctuation glued to the next sentence.
_GLUED_SENTENCE_RE = re.compile(r"(?<=[a-zà-öø-ÿ0-9\)\]”’])([.!?…]+[”’\"]?)(?=[A-ZÀ-ÖØ-Þ“‘¿¡])")
_GLUED_COMMA_RE = re.compile(r"(?<=[a-zà-öø-ÿ])([,;])(?=[A-Za-zÀ-ÖØ-öø-ÿ])")


def fix_glued_punctuation(text: str) -> str:
    """Insert missing spaces after sentence punctuation (e.g. 'decisão.Os' -> 'decisão. Os')."""
    if not text:
        return text
    text = _GLUED_SENTENCE_RE.sub(r"\1 ", text)
    text = _GLUED_COMMA_RE.sub(r"\1 ", text)
    return text


def normalize_quotes_like_source(source: str, translated: str) -> str:
    """If the source uses typographic quotes, convert straight quotes in the translation to match."""
    if '"' not in translated:
        return translated
    if "“" in source or "”" in source:
        opening, closing = "“", "”"
    else:
        return translated
    out: list[str] = []
    for i, ch in enumerate(translated):
        if ch != '"':
            out.append(ch)
            continue
        prev = translated[i - 1] if i > 0 else ""
        is_open = prev == "" or prev.isspace() or prev in "([{—–-‘>"
        out.append(opening if is_open else closing)
    return "".join(out)


class BaseTranslator:
    """Shared batching, whitespace-preservation, and SQLite caching logic."""

    engine_name = "base"
    preferred_group_size: int = 1
    editorial_ptbr: bool = False

    def __init__(
        self,
        source_lang: str = "auto",
        target_lang: str = "Português do Brasil",
        glossary: str | Glossary = "",
        cache: Optional[TranslationCache] = None,
        editorial_ptbr: bool = False,
    ) -> None:
        self.source_lang = source_lang or "auto"
        self.target_lang = target_lang or "Português do Brasil"
        self.editorial_ptbr = editorial_ptbr
        if isinstance(glossary, Glossary):
            self.glossary_obj = glossary
            self.glossary = glossary.to_text()
        else:
            self.glossary = glossary or ""
            self.glossary_obj = Glossary.parse_text(self.glossary)
        self.cache = cache or TranslationCache()

    @property
    def model_id(self) -> str:
        return "default"

    def _cache_key(self, core_text: str) -> str:
        fp = self.glossary_obj.fingerprint_for(core_text)
        return self.cache.make_key(
            self.engine_name,
            self.model_id,
            self.source_lang,
            self.target_lang,
            fp,
            core_text,
        )

    def _legacy_cache_key(self, core_text: str) -> str:
        return self.cache.make_key(
            self.engine_name,
            self.model_id,
            self.source_lang,
            self.target_lang,
            self.glossary,
            core_text,
        )

    def cache_key_for(self, raw_text: str) -> str:
        """Public helper to compute cache key for a raw segment."""
        if not raw_text or not raw_text.strip():
            return ""
        _lead, core, _trail = _split_outer_whitespace(raw_text)
        return self._cache_key(core)

    def translate_preview(self, text: str) -> tuple[str, float, Optional[float]]:
        """Translate a single snippet for preview without touching the SQLite cache."""
        t0 = time.monotonic()
        lead, core, trail = _split_outer_whitespace(text)
        translated = self._translate_uncached([core])
        t1 = time.monotonic()
        latency_ms = (t1 - t0) * 1000.0
        core_trans = translated[0] if translated else core
        res = f"{lead}{core_trans}{trail}"
        tps = getattr(self, "_last_preview_tps", None)
        return res, latency_ms, tps

    def _translate_uncached(
        self,
        items: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        batch_progress_cb: Optional[Callable[[int, int], None]] = None,
        on_batch_translated: Optional[Callable[[list[str], list[str]], None]] = None,
    ) -> list[str]:
        raise NotImplementedError

    def translate_batch(
        self,
        texts: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> list[str]:
        if not texts:
            return []

        results: list[Optional[str]] = [None] * len(texts)
        outer_ws: list[tuple[str, str]] = [("", "")] * len(texts)
        uncached_core_to_indices: dict[str, list[int]] = {}
        uncached_cores: list[str] = []

        pending_entries: list[tuple[int, str, str, str, str]] = []
        keys_to_lookup: list[str] = []

        for idx, raw in enumerate(texts):
            if cancel_check and cancel_check():
                raise TranslationCancelled("Tradução cancelada pelo usuário.")
            if not raw or not raw.strip():
                results[idx] = raw
                continue

            lead, core, trail = _split_outer_whitespace(raw)
            outer_ws[idx] = (lead, trail)
            key = self._cache_key(core)
            keys_to_lookup.append(key)
            pending_entries.append((idx, lead, core, trail, key))

        cached_map = self.cache.get_many(keys_to_lookup)

        # Legacy fallback migration: if glossary is active and key was missed, check old whole-glossary key
        missing_entries = [e for e in pending_entries if e[4] not in cached_map]
        if missing_entries and self.glossary.strip():
            legacy_keys_map = {self._legacy_cache_key(e[2]): e[4] for e in missing_entries}
            legacy_found = self.cache.get_many(list(legacy_keys_map.keys()))
            if legacy_found:
                migrated_rows = []
                for leg_k, trans_val in legacy_found.items():
                    new_k = legacy_keys_map[leg_k]
                    cached_map[new_k] = trans_val
                    matching_entry = next((e for e in missing_entries if e[4] == new_k), None)
                    if matching_entry:
                        migrated_rows.append((new_k, matching_entry[2], trans_val))
                if migrated_rows:
                    self.cache.set_many(migrated_rows)

        for idx, lead, core, trail, key in pending_entries:
            cached = cached_map.get(key)
            if cached is not None:
                results[idx] = f"{lead}{cached}{trail}"
            else:
                if core not in uncached_core_to_indices:
                    uncached_core_to_indices[core] = []
                    uncached_cores.append(core)
                uncached_core_to_indices[core].append(idx)

        total = len(texts)
        done_count = sum(1 for item in results if item is not None)
        _log_event(
            f"[{self.engine_name}] translate_batch: total={total}, cache_hits={done_count}, uncached_unique={len(uncached_cores)}"
        )
        if progress_cb:
            progress_cb(done_count, total)

        if uncached_cores:
            self._current_ordered_texts = texts
            self._current_results = results
            self._current_core_to_first_idx = {
                core: indices[0] for core, indices in uncached_core_to_indices.items()
            }

            def _on_uncached_progress(done_unique: int, _total_unique: int) -> None:
                if progress_cb:
                    estimated_done = min(
                        total,
                        done_count + int((total - done_count) * (done_unique / max(1, len(uncached_cores)))),
                    )
                    progress_cb(estimated_done, total)

            def _on_batch_translated(src_batch: list[str], dst_batch: list[str]) -> None:
                rows = [
                    (self._cache_key(core), core, translated_core)
                    for core, translated_core in zip(src_batch, dst_batch)
                    if _should_cache(core, translated_core)
                ]
                self.cache.set_many(rows)

            translated_cores = self._translate_uncached(
                uncached_cores,
                cancel_check=cancel_check,
                batch_progress_cb=_on_uncached_progress,
                on_batch_translated=_on_batch_translated,
            )

            remaining_rows = [
                (self._cache_key(core), core, translated_core)
                for core, translated_core in zip(uncached_cores, translated_cores)
                if _should_cache(core, translated_core)
            ]
            self.cache.set_many(remaining_rows)
            for core, translated_core in zip(uncached_cores, translated_cores):
                for idx in uncached_core_to_indices[core]:
                    lead, trail = outer_ws[idx]
                    results[idx] = f"{lead}{translated_core}{trail}"

        if progress_cb:
            progress_cb(total, total)

        final_list = [r if r is not None else texts[i] for i, r in enumerate(results)]
        if getattr(self, "editorial_ptbr", False):
            from postprocess import apply_editorial_postprocess
            final_list = [apply_editorial_postprocess(t, enable_dialogue_dash=True) for t in final_list]
        return final_list


class CacheOnlyTranslator(BaseTranslator):
    """Offline cache-only translator that returns original text on cache miss without any network calls."""

    def __init__(
        self,
        base_translator: BaseTranslator,
        cache: Optional[TranslationCache] = None,
    ) -> None:
        super().__init__(
            source_lang=base_translator.source_lang,
            target_lang=base_translator.target_lang,
            glossary=base_translator.glossary_obj,
            cache=cache or base_translator.cache,
            editorial_ptbr=base_translator.editorial_ptbr,
        )
        self.base_translator = base_translator
        self.engine_name = base_translator.engine_name
        self.preferred_group_size = base_translator.preferred_group_size

    @property
    def model_id(self) -> str:
        return self.base_translator.model_id

    def _translate_uncached(
        self,
        items: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        batch_progress_cb: Optional[Callable[[int, int], None]] = None,
        on_batch_translated: Optional[Callable[[list[str], list[str]], None]] = None,
    ) -> list[str]:
        # On cache miss, return original item as-is without network access
        if batch_progress_cb:
            batch_progress_cb(len(items), len(items))
        return list(items)


class OllamaTranslator(BaseTranslator):
    """Translator backed by local Ollama REST API."""

    engine_name = "ollama"
    DEFAULT_URL = "http://localhost:11434"
    MAX_BATCH_CHARS = 2800
    MAX_BATCH_ITEMS = 16

    def __init__(
        self,
        model: str,
        base_url: str = DEFAULT_URL,
        source_lang: str = "auto",
        target_lang: str = "Português do Brasil",
        glossary: str = "",
        cache: Optional[TranslationCache] = None,
        timeout: int = 180,
        editorial_ptbr: bool = False,
    ) -> None:
        super().__init__(
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
        self.model = model
        self.base_url = (base_url or self.DEFAULT_URL).rstrip("/")
        self.timeout = timeout

    @property
    def model_id(self) -> str:
        return self.model

    @staticmethod
    def check_status(base_url: str = DEFAULT_URL) -> dict:
        url = (base_url or OllamaTranslator.DEFAULT_URL).rstrip("/")
        try:
            resp = requests.get(f"{url}/api/tags", timeout=3)
            resp.raise_for_status()
            data = resp.json()
            models = [m["name"] for m in data.get("models", []) if "name" in m]
            return {"online": True, "models": models, "error": None, "url": url}
        except RuntimeError:
            raise
        except Exception as exc:
            return {"online": False, "models": [], "error": str(exc), "url": url}

    @staticmethod
    def pull_model_stream(
        base_url: str, model_name: str
    ) -> Generator[dict, None, None]:
        url = (base_url or OllamaTranslator.DEFAULT_URL).rstrip("/")
        with requests.post(
            f"{url}/api/pull",
            json={"name": model_name, "stream": True},
            stream=True,
            timeout=600,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    yield {"status": line}

    def _build_system_prompt(self, single: bool = False, batch_texts: Optional[list[str]] = None) -> str:
        src_desc = (
            "the source language detected automatically"
            if self.source_lang.lower() in ("auto", "detect", "automático")
            else self.source_lang
        )
        glossary_block = ""
        if batch_texts:
            rel = self.glossary_obj.relevant_for_batch(batch_texts)
            block = self.glossary_obj.to_prompt_block(rel)
            if block:
                glossary_block = f"\nGlossary / specific terminology rules (follow strictly):\n{block}\n"
        elif not self.glossary_obj.is_empty():
            block = self.glossary_obj.to_prompt_block()
            if block:
                glossary_block = f"\nGlossary / specific terminology rules (follow strictly):\n{block}\n"
        elif self.glossary.strip():
            glossary_block = (
                "\nGlossary / specific terminology rules (follow strictly):\n"
                f"{self.glossary.strip()}\n"
            )

        if single:
            return (
                f"You are an expert literary and technical book translator. "
                f"Translate the user's text from {src_desc} into {self.target_lang}. "
                f"Preserve tone, nuance, punctuation, and any inline XML/HTML placeholder tags "
                f"such as <t0>, </t0>, <br0/>, <em>, <strong> in their exact corresponding positions. "
                f"Do not explain, do not add notes, and do not wrap in markdown code blocks. "
                f"Return ONLY the translated text."
                f"{glossary_block}"
            )

        return (
            f"You are an expert literary and technical book translator. "
            f"Translate every segment from {src_desc} into {self.target_lang}, maintaining natural flow, "
            f"literary quality, tone, and formatting.\n"
            f"Rules:\n"
            f"1. Keep EVERY <seg id=\"N\">...</seg> wrapper intact with its exact numeric id.\n"
            f"2. Keep any inline tags like <t0>, </t0>, <br0/>, <em>, <strong> inside each segment "
            f"in their corresponding translated positions without renaming or deleting them.\n"
            f"3. Output ONLY the translated <seg id=\"N\">...</seg> blocks. No markdown fences, no commentary.\n"
            f"{glossary_block}"
        )

    def _call_chat(self, system_prompt: str, user_prompt: str) -> str:
        resp = requests.post(
            f"{self.base_url}/api/chat",
            json={
                "model": self.model,
                "stream": False,
                "keep_alive": "30m",
                "options": {"temperature": 0.2, "num_ctx": 4096},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("message", {}).get("content", "")

    def _translate_single(self, text: str) -> str:
        system_prompt = self._build_system_prompt(single=True, batch_texts=[text])
        for attempt in range(3):
            try:
                raw = self._call_chat(system_prompt, text)
                cleaned = _strip_code_fences(raw)
                seg_match = re.match(r"^<seg\s+id=[\"']?\d+[\"']?\s*>([\s\S]*?)</seg>$", cleaned)
                if seg_match:
                    cleaned = seg_match.group(1)
                if cleaned:
                    return cleaned
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(1.0 * (attempt + 1))
        return text

    def _translate_group(self, group: list[str]) -> list[str]:
        context_block = ""
        if getattr(self, "use_context", True) and hasattr(self, "_current_core_to_first_idx"):
            first_idx = getattr(self, "_current_core_to_first_idx", {}).get(group[0])
            if first_idx is not None and first_idx > 0:
                start = max(0, first_idx - 2)
                ctx_lines = []
                for k in range(start, first_idx):
                    p_src = getattr(self, "_current_ordered_texts", [])[k].strip()
                    p_dst = getattr(self, "_current_results", [])[k]
                    p_dst_str = p_dst.strip() if p_dst else "(ainda não traduzido)"
                    ctx_lines.append(f"- Original: {p_src}\n  Tradução: {p_dst_str}")
                if ctx_lines:
                    context_block = (
                        "[Contexto anterior imediato - NÃO traduzir, apenas referência de continuidade:]\n"
                        + "\n".join(ctx_lines)
                        + "\n\n[Segmentos a traduzir agora:]\n"
                    )

        prompt_lines = [f'<seg id="{i}">{txt}</seg>' for i, txt in enumerate(group)]
        user_prompt = f"{context_block}" + "\n".join(prompt_lines)
        system_prompt = self._build_system_prompt(single=False, batch_texts=group)

        parsed: dict[int, str] = {}
        try:
            raw = self._call_chat(system_prompt, user_prompt)
            cleaned = _strip_code_fences(raw)
            for match in re.finditer(r'<seg\s+id=[\"\']?(\d+)[\"\']?\s*>([\s\S]*?)</seg>', cleaned):
                seg_id = int(match.group(1))
                if 0 <= seg_id < len(group):
                    parsed[seg_id] = match.group(2).strip()
        except RuntimeError:
            raise
        except Exception as exc:
            _log_event(f"[{self.engine_name}] Falha na resposta em lote: {exc}")
            parsed = {}

        output: list[str] = []
        for idx, original in enumerate(group):
            if idx in parsed and parsed[idx]:
                output.append(parsed[idx])
            else:
                output.append(self._translate_single(original))
        return output

    def _translate_uncached(
        self,
        items: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        batch_progress_cb: Optional[Callable[[int, int], None]] = None,
        on_batch_translated: Optional[Callable[[list[str], list[str]], None]] = None,
    ) -> list[str]:
        batches: list[list[str]] = []
        current_batch: list[str] = []
        current_chars = 0

        for item in items:
            item_len = len(item)
            if current_batch and (
                current_chars + item_len > self.MAX_BATCH_CHARS
                or len(current_batch) >= self.MAX_BATCH_ITEMS
            ):
                batches.append(current_batch)
                current_batch = []
                current_chars = 0
            current_batch.append(item)
            current_chars += item_len

        if current_batch:
            batches.append(current_batch)

        results: list[str] = []
        done_items = 0
        total_items = len(items)

        for batch in batches:
            if cancel_check and cancel_check():
                raise TranslationCancelled("Tradução cancelada pelo usuário.")
            translated_group = self._translate_group(batch)
            if on_batch_translated:
                on_batch_translated(batch, translated_group)
            results.extend(translated_group)
            done_items += len(batch)
            if batch_progress_cb:
                batch_progress_cb(done_items, total_items)

        return results


class LMStudioTranslator(OllamaTranslator):
    """Translator backed by LM Studio's OpenAI-compatible local server."""

    engine_name = "lmstudio"
    DEFAULT_URL = "http://localhost:1234"

    def __init__(
        self,
        model: str = "local-model",
        base_url: str = DEFAULT_URL,
        source_lang: str = "auto",
        target_lang: str = "Português do Brasil",
        glossary: str = "",
        cache: Optional[TranslationCache] = None,
        timeout: int = 180,
        editorial_ptbr: bool = False,
    ) -> None:
        super().__init__(
            model=model or "local-model",
            base_url=base_url or self.DEFAULT_URL,
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            timeout=timeout,
            editorial_ptbr=editorial_ptbr,
        )

    @staticmethod
    def _v1_url(base_url: str) -> str:
        url = (base_url or LMStudioTranslator.DEFAULT_URL).strip().rstrip("/")
        return url if url.endswith("/v1") else f"{url}/v1"

    @staticmethod
    def check_status(base_url: str = DEFAULT_URL) -> dict:
        clean_url = (base_url or LMStudioTranslator.DEFAULT_URL).strip().rstrip("/")
        v1 = LMStudioTranslator._v1_url(clean_url)
        try:
            resp = requests.get(f"{v1}/models", timeout=3)
            resp.raise_for_status()
            data = resp.json()
            models = [m["id"] for m in data.get("data", []) if "id" in m]
            return {"online": True, "models": models, "error": None, "url": clean_url}
        except RuntimeError:
            raise
        except Exception as exc:
            return {"online": False, "models": [], "error": str(exc), "url": clean_url}

    def _call_chat(self, system_prompt: str, user_prompt: str) -> str:
        v1 = self._v1_url(self.base_url)
        resp = requests.post(
            f"{v1}/chat/completions",
            json={
                "model": self.model or "local-model",
                "temperature": 0.2,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return ""
        return choices[0].get("message", {}).get("content", "")


class OpenAICompatibleTranslator(BaseTranslator):
    """Universal translator for OpenAI /v1 compatible servers (Ollama, LM Studio, Gemini, Groq, OpenRouter, etc.)."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434/v1",
        api_key: str = "",
        model: str = "default",
        temperature: float = 0.2,
        workers: int = 1,
        max_batch_chars: int = 2800,
        max_batch_items: int = 16,
        timeout: int = 180,
        cache_namespace: str = "openai",
        source_lang: str = "auto",
        target_lang: str = "Português do Brasil",
        glossary: str | Glossary = "",
        cache: Optional[TranslationCache] = None,
        use_context: bool = True,
        editorial_ptbr: bool = False,
        compact_format: bool = False,
    ) -> None:
        super().__init__(
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
        self.base_url = self._normalize_v1_url(base_url)
        self.api_key = api_key or ""
        self.model = (model or "default").strip().removeprefix("models/")
        self.temperature = float(temperature)
        self.workers = max(1, int(workers))
        self.max_batch_chars = int(max_batch_chars)
        self.max_batch_items = int(max_batch_items)
        self.timeout = int(timeout)
        self._cache_namespace = cache_namespace or "openai"
        self.use_context = bool(use_context)
        self.compact_format = bool(compact_format)

    @property
    def engine_name(self) -> str:
        return self._cache_namespace

    @property
    def model_id(self) -> str:
        return self.model

    @staticmethod
    def _normalize_v1_url(base_url: str) -> str:
        url = (base_url or "http://localhost:11434/v1").strip().rstrip("/")
        if url.endswith("/openai") or url.endswith("/v1"):
            return url
        return f"{url}/v1"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    @classmethod
    def list_models(cls, base_url: str, api_key: str = "") -> list[str]:
        v1 = cls._normalize_v1_url(base_url)
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            resp = requests.get(f"{v1}/models", headers=headers, timeout=5)
            resp.raise_for_status()
            data = resp.json()
            models_data = data.get("data", [])
            return [
                m["id"].removeprefix("models/")
                for m in models_data
                if isinstance(m, dict) and "id" in m
            ]
        except Exception:
            return []

    @classmethod
    def check_status(cls, base_url: str, api_key: str = "") -> dict:
        v1 = cls._normalize_v1_url(base_url)
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            resp = requests.get(f"{v1}/models", headers=headers, timeout=3)
            resp.raise_for_status()
            data = resp.json()
            models = [m["id"] for m in data.get("data", []) if isinstance(m, dict) and "id" in m]
            return {"online": True, "models": models, "error": None, "url": v1}
        except RuntimeError:
            raise
        except Exception as exc:
            return {"online": False, "models": [], "error": str(exc), "url": v1}

    def _build_system_prompt(self, single: bool = False, batch_texts: Optional[list[str]] = None) -> str:
        src_desc = (
            "the source language detected automatically"
            if self.source_lang.lower() in ("auto", "detect", "automático")
            else self.source_lang
        )
        glossary_block = ""
        if batch_texts:
            rel = self.glossary_obj.relevant_for_batch(batch_texts)
            block = self.glossary_obj.to_prompt_block(rel)
            if block:
                glossary_block = f"\nGlossary / specific terminology rules (follow strictly):\n{block}\n"
        elif not self.glossary_obj.is_empty():
            block = self.glossary_obj.to_prompt_block()
            if block:
                glossary_block = f"\nGlossary / specific terminology rules (follow strictly):\n{block}\n"
        elif self.glossary.strip():
            glossary_block = (
                "\nGlossary / specific terminology rules (follow strictly):\n"
                f"{self.glossary.strip()}\n"
            )

        if single:
            return (
                f"You are an expert literary and technical book translator. "
                f"Translate the user's text from {src_desc} into {self.target_lang}. "
                f"Preserve tone, nuance, punctuation, and any inline XML/HTML placeholder tags "
                f"such as <t0>, </t0>, <br0/>, <em>, <strong> in their exact corresponding positions. "
                f"Do not explain, do not add notes, and do not wrap in markdown code blocks. "
                f"Return ONLY the translated text."
                f"{glossary_block}"
            )

        return (
            f"You are an expert literary and technical book translator. "
            f"Translate every segment from {src_desc} into {self.target_lang}, maintaining natural flow, "
            f"literary quality, tone, and formatting.\n"
            f"Rules:\n"
            f"1. Keep EVERY <seg id=\"N\">...</seg> wrapper intact with its exact numeric id.\n"
            f"2. Keep any inline tags like <t0>, </t0>, <br0/>, <em>, <strong> inside each segment "
            f"in their corresponding translated positions without renaming or deleting them.\n"
            f"3. Output ONLY the translated <seg id=\"N\">...</seg> blocks. No markdown fences, no commentary.\n"
            f"{glossary_block}"
        )

    def _call_chat(self, system_prompt: str, user_prompt: str) -> str:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        for attempt in range(4):
            try:
                resp = requests.post(url, headers=self._headers(), json=payload, timeout=self.timeout)
                if resp.status_code == 429:
                    retry_after = resp.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after else (1.5 * (attempt + 1))
                    _log_event(f"[{self.engine_name}] 429 Rate limit. Aguardando {delay:.1f}s...")
                    time.sleep(delay)
                    continue
                if resp.status_code in (400, 401, 403, 404):
                    err_msg = resp.text[:300]
                    _log_event(f"[{self.engine_name}] Erro da API (HTTP {resp.status_code}): {err_msg}")
                    raise RuntimeError(f"Erro da API (HTTP {resp.status_code}): {err_msg}")
                resp.raise_for_status()
                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    return ""
                return choices[0].get("message", {}).get("content", "")
            except requests.exceptions.ConnectionError as exc:
                msg = f"[{self.engine_name}] Não foi possível conectar a {url}. O servidor está ativo?"
                _log_event(msg)
                raise RuntimeError(msg) from exc
            except RuntimeError:
                raise
            except Exception as exc:
                if attempt == 3:
                    _log_event(f"[{self.engine_name}] _call_chat falhou após 4 tentativas: {exc}")
                    raise
                time.sleep(1.0 * (attempt + 1))
        return ""

    def _translate_single(self, text: str) -> str:
        system_prompt = self._build_system_prompt(single=True, batch_texts=[text])
        for attempt in range(3):
            try:
                raw = self._call_chat(system_prompt, text)
                cleaned = _strip_code_fences(raw)
                seg_match = re.match(r"^<seg\s+id=[\"']?\d+[\"']?\s*>([\s\S]*?)</seg>$", cleaned)
                if seg_match:
                    cleaned = seg_match.group(1)
                if cleaned:
                    return cleaned
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(1.0 * (attempt + 1))
        return text

    def _translate_group_compact(self, group: list[str]) -> list[str]:
        context_block = ""
        if getattr(self, "use_context", True) and hasattr(self, "_current_core_to_first_idx"):
            first_idx = getattr(self, "_current_core_to_first_idx", {}).get(group[0])
            if first_idx is not None and first_idx > 0:
                start = max(0, first_idx - 2)
                ctx_lines = []
                for k in range(start, first_idx):
                    p_src = getattr(self, "_current_ordered_texts", [])[k].strip()
                    p_dst = getattr(self, "_current_results", [])[k]
                    p_dst_str = p_dst.strip() if p_dst else "(ainda não traduzido)"
                    ctx_lines.append(f"- Original: {p_src}\n  Tradução: {p_dst_str}")
                if ctx_lines:
                    context_block = (
                        "[Contexto anterior imediato - NÃO traduzir, apenas referência de continuidade:]\n"
                        + "\n".join(ctx_lines)
                        + "\n\n[Segmentos a traduzir agora:]\n"
                    )

        prompt_lines = [f"[[{i}]] {txt}" for i, txt in enumerate(group)]
        user_prompt = f"{context_block}" + "\n".join(prompt_lines)
        base_system = self._build_system_prompt(single=False, batch_texts=group)
        system_prompt = (
            f"{base_system}\n"
            f"Output strictly one line per segment using compact marker format: [[N]] translated text\n"
            f"Where N is from 0 to {len(group) - 1}. Keep ordering and do not skip or combine any markers."
        )

        parsed: dict[int, str] = {}
        try:
            raw = self._call_chat(system_prompt, user_prompt)
            clean = _strip_code_fences(raw)
            matches = list(re.finditer(r"\[\[(\d+)\]\][ \t]*([^\n\r]*)", clean))
            for m in matches:
                idx = int(m.group(1))
                val = m.group(2).strip()
                if 0 <= idx < len(group) and idx not in parsed:
                    parsed[idx] = val
        except RuntimeError:
            raise
        except Exception as exc:
            _log_event(f"[{self.engine_name}] Erro no formato compacto: {exc}")
            parsed = {}

        is_valid = len(parsed) == len(group) and all(i in parsed and parsed[i] for i in range(len(group)))
        if is_valid:
            return [parsed[i] for i in range(len(group))]

        if len(group) > 1:
            mid = len(group) // 2
            left = self._translate_group_compact(group[:mid])
            right = self._translate_group_compact(group[mid:])
            return left + right
        else:
            return [self._translate_single(group[0])]

    def _call_chat_stream(
        self,
        system_prompt: str,
        user_prompt: str,
        on_segment: Optional[Callable[[int, str], None]] = None,
    ) -> str:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "stream": True,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = requests.post(url, headers=self._headers(), json=payload, stream=True, timeout=self.timeout)
        resp.raise_for_status()

        accumulated = ""
        last_emitted_idx = -1
        for line in resp.iter_lines():
            if not line:
                continue
            decoded = line.decode("utf-8", errors="replace")
            if decoded.startswith("data: "):
                data_str = decoded[6:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk_json = json.loads(data_str)
                    delta = chunk_json.get("choices", [{}])[0].get("delta", {}).get("content", "")
                    if delta:
                        accumulated += delta
                        if on_segment:
                            marker_matches = list(re.finditer(r"\[\[(\d+)\]\][ \t]*([^\n\r]*)", accumulated))
                            if len(marker_matches) > 1:
                                for mi in range(len(marker_matches) - 1):
                                    seg_idx = int(marker_matches[mi].group(1))
                                    if seg_idx > last_emitted_idx:
                                        on_segment(seg_idx, marker_matches[mi].group(2).strip())
                                        last_emitted_idx = seg_idx
                except Exception:
                    pass
        if on_segment:
            final_matches = list(re.finditer(r"\[\[(\d+)\]\][ \t]*([^\n\r]*)", accumulated))
            if final_matches:
                last_m = final_matches[-1]
                last_idx = int(last_m.group(1))
                if last_idx > last_emitted_idx:
                    on_segment(last_idx, last_m.group(2).strip())
        return accumulated

    def _translate_group(self, group: list[str]) -> list[str]:
        if getattr(self, "compact_format", False) and not any("[[" in txt for txt in group):
            return self._translate_group_compact(group)

        context_block = ""
        if getattr(self, "use_context", True) and hasattr(self, "_current_core_to_first_idx"):
            first_idx = getattr(self, "_current_core_to_first_idx", {}).get(group[0])
            if first_idx is not None and first_idx > 0:
                start = max(0, first_idx - 2)
                ctx_lines = []
                for k in range(start, first_idx):
                    p_src = getattr(self, "_current_ordered_texts", [])[k].strip()
                    p_dst = getattr(self, "_current_results", [])[k]
                    p_dst_str = p_dst.strip() if p_dst else "(ainda não traduzido)"
                    ctx_lines.append(f"- Original: {p_src}\n  Tradução: {p_dst_str}")
                if ctx_lines:
                    context_block = (
                        "[Contexto anterior imediato - NÃO traduzir, apenas referência de continuidade:]\n"
                        + "\n".join(ctx_lines)
                        + "\n\n[Segmentos a traduzir agora:]\n"
                    )

        prompt_lines = [f'<seg id="{i}">{txt}</seg>' for i, txt in enumerate(group)]
        user_prompt = f"{context_block}" + "\n".join(prompt_lines)
        system_prompt = self._build_system_prompt(single=False, batch_texts=group)

        parsed: dict[int, str] = {}
        try:
            raw = self._call_chat(system_prompt, user_prompt)
            cleaned = _strip_code_fences(raw)
            for match in re.finditer(r'<seg\s+id=[\"\']?(\d+)[\"\']?\s*>([\s\S]*?)</seg>', cleaned):
                seg_id = int(match.group(1))
                if 0 <= seg_id < len(group):
                    parsed[seg_id] = match.group(2).strip()
        except RuntimeError:
            raise
        except Exception as exc:
            _log_event(f"[{self.engine_name}] Falha na resposta em lote: {exc}")
            parsed = {}

        output: list[str] = []
        for idx, original in enumerate(group):
            if idx in parsed and parsed[idx]:
                output.append(parsed[idx])
            else:
                output.append(self._translate_single(original))
        return output

    def _translate_uncached(
        self,
        items: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        batch_progress_cb: Optional[Callable[[int, int], None]] = None,
        on_batch_translated: Optional[Callable[[list[str], list[str]], None]] = None,
    ) -> list[str]:
        batches: list[list[str]] = []
        current_batch: list[str] = []
        current_chars = 0

        for item in items:
            item_len = len(item)
            if current_batch and (
                current_chars + item_len > self.max_batch_chars
                or len(current_batch) >= self.max_batch_items
            ):
                batches.append(current_batch)
                current_batch = []
                current_chars = 0
            current_batch.append(item)
            current_chars += item_len

        if current_batch:
            batches.append(current_batch)

        batch_results: list[Optional[list[str]]] = [None] * len(batches)
        done_items = 0
        total_items = len(items)

        if self.workers <= 1 or len(batches) <= 1:
            for idx, batch in enumerate(batches):
                if cancel_check and cancel_check():
                    raise TranslationCancelled("Tradução cancelada pelo usuário.")
                translated_group = self._translate_group(batch)
                batch_results[idx] = translated_group
                if on_batch_translated:
                    on_batch_translated(batch, translated_group)
                done_items += len(batch)
                if batch_progress_cb:
                    batch_progress_cb(done_items, total_items)
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.workers) as executor:
                future_to_idx = {
                    executor.submit(self._translate_group, batch): idx
                    for idx, batch in enumerate(batches)
                }
                for future in concurrent.futures.as_completed(future_to_idx):
                    if cancel_check and cancel_check():
                        for pending in future_to_idx:
                            pending.cancel()
                        raise TranslationCancelled("Tradução cancelada pelo usuário.")
                    idx = future_to_idx[future]
                    translated_group = future.result()
                    batch_results[idx] = translated_group
                    if on_batch_translated:
                        on_batch_translated(batches[idx], translated_group)
                    done_items += len(batches[idx])
                    if batch_progress_cb:
                        batch_progress_cb(done_items, total_items)

        output: list[str] = []
        for sub in batch_results:
            if sub:
                output.extend(sub)
        return output


class GoogleBatchTranslator(BaseTranslator):
    """Free Google Translate engine via dual endpoint (batchexecute RPC + GTX) with rate-control."""

    engine_name = "google"
    preferred_group_size = 300
    BATCHEXECUTE_URLS = (
        "https://translate.google.com/_/TranslateWebserverUi/data/batchexecute",
        "https://translate.google.com.br/_/TranslateWebserverUi/data/batchexecute",
    )
    GTX_URL = "https://translate.googleapis.com/translate_a/single"
    MAX_BATCH_CHARS = 4500
    MAX_BATCH_ITEMS = 40
    MAX_WORKERS = 4
    DELIMITER = "\n[[[987]]]\n"

    _consecutive_429: int = 0
    _last_429_ts: float = 0.0
    _rate_lock = threading.Lock()

    @classmethod
    def _record_429(cls) -> None:
        with cls._rate_lock:
            cls._consecutive_429 += 1
            cls._last_429_ts = time.monotonic()
            count = cls._consecutive_429
        if count >= 3:
            delay = min(40.0, 10.0 * (2 ** min(count - 3, 2)))
            _log_event(f"[google] {count} erros 429 consecutivos. Reduzindo concorrência para 1 e aguardando {delay:.1f}s...")
            time.sleep(delay)

    @classmethod
    def _record_success(cls) -> None:
        with cls._rate_lock:
            if cls._consecutive_429 > 0 and (time.monotonic() - cls._last_429_ts > 60):
                cls._consecutive_429 = 0

    @classmethod
    def _current_workers(cls) -> int:
        with cls._rate_lock:
            if cls._consecutive_429 >= 3:
                if time.monotonic() - cls._last_429_ts > 300:  # 5 min reset
                    cls._consecutive_429 = 0
                    return cls.MAX_WORKERS
                return 1
            return cls.MAX_WORKERS

    LANG_MAP = {
        "auto": "auto",
        "automático": "auto",
        "português do brasil": "pt",
        "português (brasil)": "pt",
        "portuguese": "pt",
        "pt-br": "pt",
        "pt": "pt",
        "inglês": "en",
        "english": "en",
        "en": "en",
        "espanhol": "es",
        "spanish": "es",
        "es": "es",
        "francês": "fr",
        "french": "fr",
        "fr": "fr",
        "alemão": "de",
        "german": "de",
        "de": "de",
        "italiano": "it",
        "italian": "it",
        "it": "it",
        "japonês": "ja",
        "japanese": "ja",
        "ja": "ja",
        "chinês": "zh-CN",
        "chinese": "zh-CN",
        "zh": "zh-CN",
        "zh-cn": "zh-CN",
        "coreano": "ko",
        "korean": "ko",
        "ko": "ko",
        "russo": "ru",
        "russian": "ru",
        "ru": "ru",
    }

    def _protect_keep_terms(self, text: str, keep_entries: list[GlossaryEntry]) -> tuple[str, dict[int, str]]:
        """Protect strategy='keep' terms with ⟦ZQX{idx}⟧ tokens.

        Candidate probe selected ⟦ZQX{n}⟧ (Unicode white square brackets) as it
        reliably survives Google Translate unaltered without being stripped or translated.
        """
        token_map: dict[int, str] = {}
        for idx, entry in enumerate(keep_entries):
            pattern = re.compile(r"\b" + re.escape(entry.source) + r"\b", re.IGNORECASE)
            if pattern.search(text):
                token = f"⟦ZQX{idx}⟧"
                text = pattern.sub(token, text)
                token_map[idx] = entry.source
        return text, token_map

    def _restore_keep_tokens(self, text: str, token_map: dict[int, str]) -> tuple[str, bool]:
        """Restore tokens using tolerant regex. Returns (restored_text, all_found)."""
        all_ok = True
        for idx, orig_term in token_map.items():
            pattern = re.compile(r"⟦\s*ZQX\s*" + str(idx) + r"\s*⟧", re.IGNORECASE)
            if pattern.search(text):
                text = pattern.sub(orig_term, text)
            else:
                all_ok = False
        return text, all_ok

    def __init__(
        self,
        source_lang: str = "auto",
        target_lang: str = "pt-BR",
        glossary: str | Glossary = "",
        cache: Optional[TranslationCache] = None,
        editorial_ptbr: bool = False,
    ) -> None:
        super().__init__(
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
        self.src_code = self._normalize_lang(source_lang, default="auto")
        self.tgt_code = self._normalize_lang(target_lang, default="pt")
        self._thread_local = threading.local()

    def _get_session(self) -> requests.Session:
        sess = getattr(self._thread_local, "session", None)
        if sess is None:
            sess = requests.Session()
            adapter = HTTPAdapter(pool_connections=12, pool_maxsize=12)
            sess.mount("https://", adapter)
            sess.mount("http://", adapter)
            self._thread_local.session = sess
        return sess

    @property
    def model_id(self) -> str:
        return f"google:{self.src_code}->{self.tgt_code}"

    def translate_batch(
        self,
        texts: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> list[str]:
        """Translate, then clean typical Google artifacts (also repairs older cached entries)."""
        results = super().translate_batch(texts, cancel_check=cancel_check, progress_cb=progress_cb)
        cleaned: list[str] = []
        for src, dst in zip(texts, results):
            if dst and dst is not src and dst != src:
                dst = fix_glued_punctuation(dst)
                dst = normalize_quotes_like_source(src, dst)
            cleaned.append(dst)
        return cleaned

    @classmethod
    def _normalize_lang(cls, lang: str, default: str) -> str:
        if not lang:
            return default
        key = lang.strip().lower()
        return cls.LANG_MAP.get(key, lang.strip())

    @staticmethod
    def _join_batchexecute_sentences(sents: list) -> str:
        """Join batchexecute sentence chunks, restoring the inter-sentence spaces.

        Unlike the GTX endpoint, batchexecute strips the trailing space of each
        sentence and instead flags (index 2 == True) sentences that were preceded
        by a space in the source text.
        """
        out: list[str] = []
        for s in sents:
            if not (isinstance(s, list) and s and s[0]):
                continue
            needs_space = len(s) > 2 and s[2] is True
            if out and needs_space and not out[-1][-1:].isspace() and not s[0][:1].isspace():
                out.append(" ")
            out.append(s[0])
        return "".join(out)

    def _request_batchexecute(self, payload: str, url_idx: int = 0) -> Optional[str]:
        sess = self._get_session()
        url = self.BATCHEXECUTE_URLS[url_idx % len(self.BATCHEXECUTE_URLS)]
        inner_arg = json.dumps([[payload, self.src_code, self.tgt_code, True], [None]], ensure_ascii=False)
        outer_req = json.dumps([[["MkEWBc", inner_arg, None, "generic"]]], ensure_ascii=False)
        resp = sess.post(
            url,
            data={"f.req": outer_req},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=15,
        )
        if resp.status_code == 429:
            self._record_429()
        resp.raise_for_status()
        for line in resp.text.splitlines():
            if "MkEWBc" not in line:
                continue
            outer = json.loads(line)
            inner = json.loads(outer[0][2])
            sents = inner[1][0][0][5]
            translated = self._join_batchexecute_sentences(sents)
            if translated:
                return translated
        return None

    def _request_gtx(self, payload: str) -> Optional[str]:
        sess = self._get_session()
        resp = sess.post(
            self.GTX_URL,
            params={
                "client": "gtx",
                "sl": self.src_code,
                "tl": self.tgt_code,
                "dt": "t",
            },
            data={"q": payload},
            timeout=15,
        )
        if resp.status_code == 429:
            self._record_429()
        resp.raise_for_status()
        data = resp.json()
        chunks = data[0] if isinstance(data, list) and data else []
        translated = "".join(
            part[0] for part in chunks if isinstance(part, list) and part and part[0]
        )
        return translated or None

    def _request_google(self, payload: str) -> str:
        transports = [
            ("batchexecute-com", lambda: self._request_batchexecute(payload, 0)),
            ("gtx", lambda: self._request_gtx(payload)),
            ("batchexecute-br", lambda: self._request_batchexecute(payload, 1)),
            ("gtx-retry", lambda: self._request_gtx(payload)),
        ]
        for attempt, (name, fn) in enumerate(transports):
            try:
                translated = fn()
                if translated:
                    self._record_success()
                    return translated
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code == 429:
                    self._record_429()
                _log_event(f"[google:{name}] tentativa {attempt + 1}/4 falhou ({exc.__class__.__name__}: {exc})")
                if attempt < len(transports) - 1:
                    time.sleep(1.2 * (attempt + 1))
            except Exception as exc:
                _log_event(f"[google:{name}] tentativa {attempt + 1}/4 falhou ({exc.__class__.__name__}: {exc})")
                if attempt < len(transports) - 1:
                    time.sleep(1.2 * (attempt + 1))
        _log_event(f"[google] todas as tentativas falharam para lote de {len(payload)} chars; mantendo texto original sem cachear.")
        return payload

    def _translate_group(
        self,
        group: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        allow_protection: bool = True,
    ) -> list[str]:
        if cancel_check and cancel_check():
            raise TranslationCancelled("Tradução cancelada pelo usuário.")

        # Identify glossary entries
        keep_entries = (
            [e for e in self.glossary_obj.entries if e.strategy == "keep"]
            if (allow_protection and self.glossary_obj)
            else []
        )
        translate_entries = (
            [e for e in self.glossary_obj.entries if e.strategy in ("translate", "adapt")]
            if self.glossary_obj
            else []
        )

        # Apply token protection to keep entries
        protected_group: list[str] = []
        token_maps: list[dict[int, str]] = []
        for s in group:
            if keep_entries:
                p_text, t_map = self._protect_keep_terms(s, keep_entries)
                protected_group.append(p_text)
                token_maps.append(t_map)
            else:
                protected_group.append(s)
                token_maps.append({})

        if len(group) == 1:
            raw_res = [self._request_google(protected_group[0])]
        else:
            joined = self.DELIMITER.join(protected_group)
            translated = self._request_google(joined)
            if translated == joined:
                raw_res = list(protected_group)
            else:
                parts = re.split(r"\s*\[\[\[\s*987\s*\]\]\]\s*", translated)
                if len(parts) == len(group):
                    raw_res = [p.strip() if p.strip() else orig for p, orig in zip(parts, protected_group)]
                else:
                    mid = len(group) // 2
                    return self._translate_group(
                        group[:mid], cancel_check=cancel_check, allow_protection=allow_protection
                    ) + self._translate_group(
                        group[mid:], cancel_check=cancel_check, allow_protection=allow_protection
                    )

        # Restore keep tokens and handle lost tokens fallback
        final_group: list[str] = []
        for i, text in enumerate(raw_res):
            t_map = token_maps[i]
            orig_text = group[i]
            if t_map:
                restored, all_ok = self._restore_keep_tokens(text, t_map)
                if all_ok:
                    seg_res = restored
                else:
                    _log_event("[google:glossary] Token de proteção perdido no segmento. Retraduzindo sem proteção...")
                    seg_res = self._request_google(orig_text)
            else:
                seg_res = text

            # For translate entries: substitute if English source remains literal
            for entry in translate_entries:
                if re.search(r"\b" + re.escape(entry.source) + r"\b", seg_res, flags=re.IGNORECASE):
                    seg_res = re.sub(
                        r"\b" + re.escape(entry.source) + r"\b", entry.target, seg_res, flags=re.IGNORECASE
                    )
                    _log_event(f"[google:glossary] Termo literal '{entry.source}' substituído por '{entry.target}'.")

            final_group.append(seg_res)

        return final_group

    def _translate_uncached(
        self,
        items: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        batch_progress_cb: Optional[Callable[[int, int], None]] = None,
        on_batch_translated: Optional[Callable[[list[str], list[str]], None]] = None,
    ) -> list[str]:
        batches: list[list[str]] = []
        current_batch: list[str] = []
        current_chars = 0

        for item in items:
            item_len = len(item)
            if current_batch and (
                current_chars + item_len > self.MAX_BATCH_CHARS
                or len(current_batch) >= self.MAX_BATCH_ITEMS
            ):
                batches.append(current_batch)
                current_batch = []
                current_chars = 0
            current_batch.append(item)
            current_chars += item_len

        if current_batch:
            batches.append(current_batch)

        batch_results: list[Optional[list[str]]] = [None] * len(batches)
        done_items = 0
        total_items = len(items)

        current_workers = self._current_workers()
        with concurrent.futures.ThreadPoolExecutor(max_workers=current_workers) as executor:
            future_to_idx = {
                executor.submit(self._translate_group, batch, cancel_check): idx
                for idx, batch in enumerate(batches)
            }
            for future in concurrent.futures.as_completed(future_to_idx):
                if cancel_check and cancel_check():
                    for pending in future_to_idx:
                        pending.cancel()
                    raise TranslationCancelled("Tradução cancelada pelo usuário.")
                idx = future_to_idx[future]
                translated_group = future.result()
                batch_results[idx] = translated_group
                if on_batch_translated:
                    on_batch_translated(batches[idx], translated_group)
                done_items += len(batches[idx])
                if batch_progress_cb:
                    batch_progress_cb(done_items, total_items)

        output: list[str] = []
        for sub in batch_results:
            if sub:
                output.extend(sub)
        return output


class HybridTranslator(BaseTranslator):
    """Hybrid translation engine: Google Translate draft + LLM contextual revision."""

    engine_name = "hybrid"

    def __init__(
        self,
        reviewer_profile: Any,
        source_lang: str = "auto",
        target_lang: str = "Português do Brasil",
        glossary: str | Glossary = "",
        cache: Optional[TranslationCache] = None,
        editorial_ptbr: bool = False,
    ) -> None:
        super().__init__(
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
        self.reviewer_profile = reviewer_profile
        self.reviewer_model = getattr(reviewer_profile, "model", "default")
        self.google = GoogleBatchTranslator(
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=False,
        )
        self.reviewer = OpenAICompatibleTranslator(
            base_url=getattr(reviewer_profile, "base_url", "http://localhost:11434/v1"),
            api_key=reviewer_profile.get_api_key() if hasattr(reviewer_profile, "get_api_key") else "",
            model=self.reviewer_model,
            temperature=getattr(reviewer_profile, "temperature", 0.2),
            workers=getattr(reviewer_profile, "workers", 2),
            cache=None,
            editorial_ptbr=False,
        )

    @property
    def model_id(self) -> str:
        return f"google+{self.reviewer_model}"

    def _review_group(self, group: list[tuple[str, str]]) -> list[str]:
        prompt_lines = [
            f'<seg id="{i}"><src>{src}</src><draft>{draft}</draft></seg>'
            for i, (src, draft) in enumerate(group)
        ]
        user_prompt = "\n".join(prompt_lines)
        system_prompt = (
            "You are an expert literary translation editor and proofreader. "
            "You receive pairs of source sentences (<src>) and draft machine translations (<draft>). "
            f"Polish and refine the draft translation into natural, fluent {self.target_lang} with minimal edits, "
            "fixing unnatural phrasing and grammatical agreement while strictly preserving glossary terms "
            "and all placeholder tags like <t0>, </t0>, <br0/>.\n"
            'Return ONLY <seg id="N">revised text</seg> blocks for each segment. No markdown code fences.'
        )

        parsed: dict[int, str] = {}
        try:
            raw = self.reviewer._call_chat(system_prompt, user_prompt)
            clean = _strip_code_fences(raw)
            for match in re.finditer(r'<seg\s+id=[\"\']?(\d+)[\"\']?\s*>([\s\S]*?)</seg>', clean):
                idx = int(match.group(1))
                if 0 <= idx < len(group):
                    parsed[idx] = match.group(2).strip()
        except RuntimeError:
            raise
        except Exception as exc:
            _log_event(f"[hybrid] Falha na revisão por IA ({exc}). Mantendo rascunho do Google.")
            parsed = {}

        output = []
        for i, (_src, draft) in enumerate(group):
            if i in parsed and parsed[i]:
                output.append(parsed[i])
            else:
                output.append(draft)
        return output

    def _translate_uncached(
        self,
        items: list[str],
        cancel_check: Optional[Callable[[], bool]] = None,
        batch_progress_cb: Optional[Callable[[int, int], None]] = None,
        on_batch_translated: Optional[Callable[[list[str], list[str]], None]] = None,
    ) -> list[str]:
        drafts = self.google.translate_batch(items, cancel_check=cancel_check)

        batch_size = 12
        results: list[str] = []
        pairs = list(zip(items, drafts))

        for i in range(0, len(pairs), batch_size):
            if cancel_check and cancel_check():
                raise TranslationCancelled("Tradução cancelada pelo usuário.")
            chunk = pairs[i : i + batch_size]
            reviewed = self._review_group(chunk)
            results.extend(reviewed)
            if batch_progress_cb:
                batch_progress_cb(len(results), len(items))

        if on_batch_translated:
            on_batch_translated(items, results)
        return results


def build_translator(
    engine: str,
    source_lang: str = "auto",
    target_lang: str = "Português do Brasil",
    ollama_url: str = OllamaTranslator.DEFAULT_URL,
    ollama_model: str = "qwen2.5:7b",
    lmstudio_url: str = LMStudioTranslator.DEFAULT_URL,
    lmstudio_model: str = "local-model",
    glossary: str | Glossary = "",
    cache: Optional[TranslationCache] = None,
    openai_base_url: str = "http://localhost:11434/v1",
    openai_api_key: str = "",
    openai_model: str = "default",
    openai_temperature: float = 0.2,
    openai_workers: int = 1,
    openai_cache_namespace: str = "openai",
    provider_profile: Any = None,
    editorial_ptbr: bool = False,
) -> BaseTranslator:
    """Factory to instantiate the requested translator engine."""
    if engine == "hybrid":
        if provider_profile is None:
            from providers import load_profiles
            profs = load_profiles()
            provider_profile = profs[0] if profs else None
        return HybridTranslator(
            reviewer_profile=provider_profile,
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
    if provider_profile is not None:
        compact_fmt = getattr(provider_profile, "compact_format", False)
        return OpenAICompatibleTranslator(
            base_url=provider_profile.base_url,
            api_key=provider_profile.get_api_key(),
            model=provider_profile.model,
            temperature=provider_profile.temperature,
            workers=provider_profile.workers,
            max_batch_chars=provider_profile.max_batch_chars,
            max_batch_items=provider_profile.max_batch_items,
            timeout=provider_profile.timeout,
            cache_namespace=provider_profile.cache_namespace,
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
            compact_format=compact_fmt,
        )
    if engine in ("openai_compat", "openai"):
        return OpenAICompatibleTranslator(
            base_url=openai_base_url,
            api_key=openai_api_key,
            model=openai_model,
            temperature=openai_temperature,
            workers=openai_workers,
            cache_namespace=openai_cache_namespace,
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
    if engine == "ollama":
        return OllamaTranslator(
            model=ollama_model,
            base_url=ollama_url,
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
    if engine == "lmstudio":
        return LMStudioTranslator(
            model=lmstudio_model,
            base_url=lmstudio_url,
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
    if engine == "google":
        return GoogleBatchTranslator(
            source_lang=source_lang,
            target_lang=target_lang,
            glossary=glossary,
            cache=cache,
            editorial_ptbr=editorial_ptbr,
        )
    raise ValueError(f"Motor de tradução desconhecido: {engine}")
