"""CLI entrypoint for translating EPUB, PDF, MOBI, and AZW3 books."""

from __future__ import annotations

import argparse
import os
import sys

from pipeline import translate_book
from translator_engine import (
    LMStudioTranslator,
    OllamaTranslator,
    TranslationCache,
    build_translator,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Tradutor de livros (EPUB, PDF, MOBI, AZW3) preservando layout."
    )
    parser.add_argument("input", help="Caminho do arquivo de entrada (.epub, .pdf, .mobi, .azw3)")
    parser.add_argument("-o", "--output", help="Caminho do arquivo de saída (opcional)")
    parser.add_argument(
        "--engine",
        choices=["ollama", "lmstudio", "google"],
        default="ollama",
        help="Motor de tradução (padrão: ollama)",
    )
    parser.add_argument("--model", default=None, help="Nome do modelo (padrão: qwen2.5:7b no Ollama ou local-model no LM Studio)")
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
        "--mobi-format",
        choices=["mobi", "azw3", "epub"],
        default="mobi",
        help="Formato de saída quando a entrada for MOBI/AZW3 (padrão: mobi)",
    )

    args = parser.parse_args()
    if not os.path.exists(args.input):
        print(f"Erro: arquivo não encontrado: {args.input}", file=sys.stderr)
        return 1

    stem, ext = os.path.splitext(args.input)
    out_ext = ext.lower()
    if out_ext in (".mobi", ".azw3"):
        out_ext = f".{args.mobi_format}"
    output_path = args.output or f"{stem}_traduzido{out_ext}"

    cache = TranslationCache()
    resolved_model = args.model or ("local-model" if args.engine == "lmstudio" else "qwen2.5:7b")
    translator = build_translator(
        engine=args.engine,
        source_lang=args.source,
        target_lang=args.target,
        ollama_url=args.ollama_url,
        ollama_model=resolved_model,
        lmstudio_url=args.lmstudio_url,
        lmstudio_model=resolved_model,
        glossary=args.glossary,
        cache=cache,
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
    )
    print(f"Concluído! Arquivo salvo em: {result}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
