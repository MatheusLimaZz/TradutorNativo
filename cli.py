"""CLI entrypoint for translating EPUB, PDF, MOBI, and AZW3 books."""

from __future__ import annotations

import argparse
from dataclasses import replace
import os
import sys
from typing import Optional

from book_analyzer import auto_generate_book_glossary
from glossary import Glossary, load_book_glossary
from job_store import compute_file_hash
from pipeline import translate_book
from providers import get_profile_by_id
from translator_engine import (
    LMStudioTranslator,
    OllamaTranslator,
    TranslationCache,
    build_translator,
)


def _parse_chapter_range(raw: Optional[str]) -> Optional[tuple[int, int]]:
    """Parse 'start-end' (1-based inclusive) chapter/page range string."""
    if not raw or not raw.strip():
        return None
    parts = raw.strip().split("-")
    if len(parts) != 2:
        raise ValueError(f"Intervalo inválido '{raw}'. Use o formato INICIO-FIM (ex.: 1-10).")
    start, end = int(parts[0].strip()), int(parts[1].strip())
    if start < 1 or end < start:
        raise ValueError(f"Intervalo inválido '{raw}': início deve ser >= 1 e fim >= início.")
    return (start, end)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Tradutor de livros (EPUB, PDF, MOBI, AZW3) preservando layout."
    )
    parser.add_argument("input", help="Caminho do arquivo de entrada (.epub, .pdf, .mobi, .azw3)")
    parser.add_argument("-o", "--output", help="Caminho do arquivo de saída (opcional)")
    parser.add_argument(
        "--engine",
        choices=["ollama", "lmstudio", "google", "openai_compat", "hybrid"],
        default="ollama",
        help="Motor de tradução (padrão: ollama)",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="ID do perfil salvo em providers.json (ex.: gemini_flash, groq, openrouter, ollama_local)",
    )
    parser.add_argument("--model", default=None, help="Nome do modelo (sobrescreve o padrão/perfil)")
    parser.add_argument("--base-url", default=None, help="URL Base OpenAI /v1 (para openai_compat/hybrid)")
    parser.add_argument("--api-key", default="", help="Chave de API (opcional; usa keyring do perfil se omitida)")
    parser.add_argument("--workers", type=int, default=None, help="Número de workers paralelos (openai_compat/hybrid)")
    parser.add_argument(
        "--ollama-url",
        default=OllamaTranslator.DEFAULT_URL,
        help="URL da API do Ollama",
    )
    parser.add_argument(
        "--lmstudio-url",
        default=LMStudioTranslator.DEFAULT_URL,
        help="URL do servidor local do LM Studio",
    )
    parser.add_argument("--source", default="auto", help="Idioma de origem (padrão: auto)")
    parser.add_argument(
        "--target",
        default="Português do Brasil",
        help="Idioma de destino (padrão: Português do Brasil)",
    )
    parser.add_argument(
        "--bilingual",
        action="store_true",
        help="Manter texto original acima do traduzido",
    )
    parser.add_argument("--glossary", default="", help="Glossário ou instruções extras para a IA")
    parser.add_argument(
        "--auto-glossary",
        action="store_true",
        help="Gerar automaticamente glossário pré-tradução se ainda não existir",
    )
    parser.add_argument(
        "--chapter-range",
        default=None,
        help="Intervalo de capítulos/páginas 1-based inclusivo (ex.: 1-10)",
    )
    parser.add_argument(
        "--skip-non-narrative",
        action="store_true",
        help="Pular seções pré/pós-textuais (capa, sumário, copyright)",
    )
    parser.add_argument(
        "--editorial-ptbr",
        action="store_true",
        help="Aplicar pós-processamento editorial PT-BR (travessões, reticências, espaços)",
    )
    parser.add_argument(
        "--no-context",
        action="store_true",
        help="Desativar injeção de contexto dos parágrafos anteriores",
    )
    parser.add_argument(
        "--mobi-format",
        choices=["mobi", "azw3", "epub"],
        default="mobi",
        help="Formato de saída quando a entrada for MOBI/AZW3 (padrão: mobi)",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if not os.path.exists(args.input):
        print(f"Erro: arquivo não encontrado: {args.input}", file=sys.stderr)
        return 1

    try:
        chapter_range = _parse_chapter_range(args.chapter_range)
    except ValueError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2

    stem, ext = os.path.splitext(args.input)
    out_ext = ext.lower()
    if out_ext in (".mobi", ".azw3"):
        out_ext = f".{args.mobi_format}"
    output_path = args.output or f"{stem}_traduzido{out_ext}"

    provider_profile = get_profile_by_id(args.profile) if args.profile else None
    if args.profile and provider_profile is None:
        print(f"Erro: perfil '{args.profile}' não encontrado em providers.json.", file=sys.stderr)
        return 2
    if provider_profile is not None:
        overrides: dict = {}
        if args.model:
            overrides["model"] = args.model
        if args.base_url:
            overrides["base_url"] = args.base_url
        if args.workers is not None:
            overrides["workers"] = max(1, args.workers)
        if overrides:
            provider_profile = replace(provider_profile, **overrides)

    book_hash = compute_file_hash(args.input)
    active_glossary = load_book_glossary(book_hash)
    if args.auto_glossary and active_glossary.is_empty():
        active_glossary = auto_generate_book_glossary(
            args.input,
            book_hash,
            profile=provider_profile if args.engine in ("openai_compat", "hybrid") else None,
            progress_cb=lambda m: print(m, flush=True),
        )
    if args.glossary.strip():
        active_glossary.merge(Glossary.from_text(args.glossary), overwrite=True)

    cache = TranslationCache()
    try:
        resolved_model = args.model or (
            provider_profile.model
            if provider_profile is not None
            else ("local-model" if args.engine == "lmstudio" else "qwen2.5:7b")
        )
        translator = build_translator(
            engine=args.engine,
            source_lang=args.source,
            target_lang=args.target,
            ollama_url=args.ollama_url,
            ollama_model=resolved_model,
            lmstudio_url=args.lmstudio_url,
            lmstudio_model=resolved_model,
            glossary=active_glossary if not active_glossary.is_empty() else args.glossary,
            cache=cache,
            openai_base_url=args.base_url or "http://localhost:11434/v1",
            openai_api_key=args.api_key or "",
            openai_model=resolved_model,
            openai_workers=max(1, args.workers) if args.workers is not None else 1,
            provider_profile=provider_profile,
            editorial_ptbr=args.editorial_ptbr,
            use_context=not args.no_context,
        )

        def _on_progress(current: int, total: int, msg: str) -> None:
            pct = int((current / max(1, total)) * 100)
            print(f"[{pct:3d}%] {msg}", flush=True)

        result = translate_book(
            input_path=args.input,
            output_path=output_path,
            translator=translator,
            bilingual=args.bilingual,
            mobi_output_format=args.mobi_format,
            progress_callback=_on_progress,
            chapter_range=chapter_range,
            skip_non_narrative=args.skip_non_narrative,
        )
        if hasattr(translator, "get_usage_summary"):
            usage = translator.get_usage_summary()
            if usage.get("total_tokens", 0) > 0:
                print(
                    f"[Tokens] {usage['prompt_tokens']:,} entrada + {usage['completion_tokens']:,} saída = "
                    f"{usage['total_tokens']:,} tokens ({usage['requests']} reqs)."
                )
        print(f"Concluído! Arquivo salvo em: {result}")
        return 0
    finally:
        cache.close()


if __name__ == "__main__":
    sys.exit(main())
