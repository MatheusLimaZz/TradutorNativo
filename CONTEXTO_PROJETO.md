# Contexto do Projeto — TradutorNativo (`book_translator`) v2.2

> Arquivo de handoff para continuar o trabalho em um novo chat sem perda de contexto.
> Atualizado em: 2026-12-28

---

## 1. Estado Atual do Repositório e Build

* **Branch:** `master`
* **Último commit base:** `1039a3d` (`fix(google,qa,glossary): prevent keep-term clobbering, detect homoglyph watermarks, and add glossary noise cleaner`)
* **Histórico recente:**
  * `1039a3d` — Fix colisão `keep` × `translate` no Google, detecção de watermarks homóglifos no QA e botão "Limpar Ruído" no glossário.
  * `f4a40f4` — Responsividade completa da UI (grade de 2 colunas, `FlowLayout`, `make_combo_responsive()`, escape `&&`, teste automatizado em 720px).
  * `aa2ed61` — v2.1: arquitetura modular (`engine/`, `ui/`), glossário `translate` com concordância de gênero PT-BR no Google, Fila de Livros (Batch Queue), Livros Recentes, Estimador de Tokens/Cache, `QAInspectionDialog`, perfil `gemini_flash_lite`, CLI completa e integração total de MOBI/AZW3.
* **Testes verificados (v2.2):**
  * **89/89 testes unitários** passando (`test_pipeline.py`).
  * **14/14 pipelines** passando (`smoke_test.py` cobrindo `google`, `ollama`, `lmstudio`, `local_llm`, `openai_compat`, `hybrid` em EPUB e PDF).
  * **Teste real com livro (`Circle of Inevitability - Volume 8`, caps. 1116–1117):** 180 segmentos em 5,58s (`32,3 blocos/s`), **100% conforme no QA (180/180)**, 2/2 watermarks removidas no EPUB final e inspeção visual em `1000x840` e `720x760` (`hscroll_max = 0`).
* **Melhorias v2.2 (pendentes de commit):**
  * **Desempenho em todos os motores e storage (`translator_engine.py`, `providers.py`, `glossary.py`, `engine/cache.py`, `engine/prompts.py`, `job_store.py`, `chapter_runner.py`):**
    * `BaseTranslator.translate_batch`: reutilização do mapa `core_to_key` (evita recomputar `glossary_obj.fingerprint_for` + SHA-256 3× por segmento) e rastreamento de `written_cores` para eliminar escritas SQLite duplicadas entre `_on_batch_translated` e flush final (-50% escritas `set_many`).
    * `OpenAICompatibleTranslator`: regexes XML pré-compiladas, correção de O(N²) no streaming SSE, backoff inicial reduzido para erros transitórios 500/502/504 (`2.0s`) e `ConnectionError`/`Timeout` (`1.5s`), e `workers` padrão ajustados em `providers.py` (`gemini_flash=3`, `gemini_flash_lite=3`, `groq=3`, `openrouter=4`, mantendo `max_batch_items=25` / `max_batch_chars=7000` nos perfis Gemini).
    * `GoogleBatchTranslator`: pré-compilação e cache de regexes de glossário e concordância de gênero PT-BR, fast-path sem glossário, `_make_session` unificado com keep-alive, `preferred_group_size = 320` e failover mais rápido (`0.4s`) em erros não-429.
    * `HybridTranslator` / `OllamaTranslator` / `LMStudioTranslator`: `preferred_group_size` ampliado (`>=64` no Híbrido, `>=24` nos locais), lotes de revisão maiores e prompt mais enxuto no Híbrido.
    * `Glossary.relevant_for_batch` em passada única, pragmas SQLite (`WAL`, `synchronous=NORMAL`, `cache_size=-32000`, `temp_store=MEMORY`, `busy_timeout=5000`) e `JobStore.set_chapters_status_batch` em `chapter_runner.py` (1 commit por grupo).
  * **Qualidade 1-clique "Melhor Versão" (`epub_processor.py`, `pipeline.py`, `book_analyzer.py`, `ui/workers.py`, `cli.py`):**
    * `strip_pirate_watermarks(text)` em `epub_processor.py` reutilizando `_normalize_homoglyphs` e `_IGNORABLE_WATERMARK_RE` de `engine.cache`: remove watermarks normais, homóglifas (ex.: `… ƒгeeweɓn૦vel.com`, `freewebnovel.cσ๓`) e frases promocionais, removendo parágrafos puros de watermark sem quebrar XML/HTML do EPUB e preservando parágrafos mistos e prosa normal. Controlado por `strip_watermarks: bool = True` em `translate_epub`, `translate_book`, `export_partial`, `PartialExportWorker`, `QARetranslateWorker`, `TranslationWorker` e `--strip-watermarks` / `--no-strip-watermarks` na CLI.
    * `auto_generate_book_glossary()` em `book_analyzer.py` passa termos gerados (LLM e fallback estatístico) por `clean_glossary_entries()` antes de salvar.
    * **Auto-QA integrado** no `TranslationWorker` (`auto_qa_fix=True`) e `--auto-qa` na CLI: roda `run_qa_batch` nos segmentos `done` (incluindo segmentos ausentes no `cache.db` / `"Tradução vazia."`), executa a lógica cirúrgica compartilhada com `QARetranslateWorker` (`use_context=False`, lotes `<=10` / `<=4000`, `_qa_feedback_map`, Pass 1 + Pass 2 individual 1-a-1 em LLMs, `fix_glued_punctuation`) e reconstrói o arquivo final via `export_partial(..., strip_watermarks=strip_watermarks)`. Além disso, `_finalize_compact_group` detecta e recupera imediatamente lotes ecoados no idioma original.
    * **QA e cache sem falsos positivos:** `engine/cache.py` unifica `is_ignorable_identical` para `_should_cache()` e `qa.py`; `qa.py` faz checagem case-aware para termos `keep` capitalizados e suprime sub-termos cobertos por termos mais longos.
  * **Interface 1-Clique, Responsividade e Ferramentas (`native_app.py`, `ui/theme.py`, `ui/dialogs.py`):**
    * Barra de Presets 1-Clique (`✨ Melhor Qualidade (IA Nuvem)`, `⚡ Rápido e Grátis (Google)`, `🏠 100% Local (Offline)`, `⚖️ Híbrido (Google + IA)`) + resumo dinâmico em 1 linha (`lbl_preset_summary`).
    * Padrões "melhor versão" ativos por default (`editorial_ptbr`, `auto_glossary`, `skip_non_narrative`, `strip_watermarks`, `auto_qa_fix`, `use_context`) e persistidos em `settings.json` junto com `engine`, `provider_id`, `source_lang`, `target_lang` e `output_dir`.
    * Seções retráteis `"⚙ Personalizar Opções Avançadas"` (fechada por padrão) e `"⬇ Baixar no Ollama"`, trazendo `🚀 Traduzir Livro`, `Preview` e `Estimar` acima da dobra, com **0 overflow horizontal** verificado em `680px`, `720px`, `1000px` e `1440px` (colapsado e expandido).
    * Aba **Leitor ao Vivo** com controles `A-` / `A+` (zoom de fonte) e `← Cap. Anterior` / `Próximo Cap. →`.
    * `QAInspectionDialog` com resumo por tipo de problema, busca rápida, filtro por categoria e botão **✓ Aprovar / Ignorar** (`manual=1` via `TranslationCache.get_manual_keys`, permanentemente respeitado pelo QA e Auto-QA).
    * `apply_dark_palette(app)` (tema escuro Fusion com checkboxes/radios nativos nítidos), badge `v2.2`, barra de progresso visível acima da dobra em `1000x840`, seletor `Saída MOBI/AZW3` contextual, backoff/cooldown global compartilhado em HTTP 429, progresso estritamente monotônico em streaming paralelo, logs de progresso sem flood, perfil nativo `llamacpp_local` (:8080, `workers=2`) e launcher `Iniciar_LlamaServer_RTX3050.bat`.
* **Build portátil atualizada:** `dist\TradutorNativo\TradutorNativo.exe` (gerada via `build_exe.bat --no-pause`).

---

## 2. Arquitetura Atual

* **Pacote `engine/`** (re-exportado por `translator_engine.py` para manter 100% de compatibilidade):
  * `engine/cache.py`: `TranslationCache` (SQLite WAL + pragmas de performance + `close()`), `TranslationCancelled`, `_normalize_homoglyphs`, `_IGNORABLE_WATERMARK_RE`, `is_ignorable_identical`, `_should_cache`, `_log_event` com rotação automática em 5 MB (`translator.log.1`).
  * `engine/prompts.py`: composição de prompts, marcadores compactos `[[N]]`, `fix_glued_punctuation`, `normalize_quotes_like_source`, `_split_outer_whitespace`, contexto deslizante (`_format_context_block`).
* **Pacote `ui/`** (re-exportado por `native_app.py`):
  * `ui/theme.py`: `DARK_STYLESHEET` (com estilos de presets, resumo e painéis retráteis), `FlowLayout`, `make_combo_responsive`, `format_reader_html` (com escape seguro de HTML), `_NoWheelEventFilter`, helpers de nome de arquivo/duração.
  * `ui/workers.py`: workers assíncronos (`StatusWorker`, `PartialExportWorker`, `OllamaPullWorker`, `CalibreAddWorker`, `FetchModelsWorker`, `BookAnalysisWorker`, `AIClassifyWorker`, `PreviewWorker`, `EstimateWorker`, `TranslationWorker` com Auto-QA integrado, `QARetranslateWorker`).
  * `ui/dialogs.py`: `ProviderConfigDialog`, `PreviewDialog`, `BookGlossaryDialog` (com botão **Limpar Ruído**), `QAInspectionDialog` (resumo por categoria + busca rápida + edição manual `manual=1` + seleção de trechos).
* **Módulos principais na raiz:**
  * `native_app.py`: `DropZoneFrame` (múltiplos arquivos), `MainWindow` (Presets 1-Clique, Opções Avançadas retráteis, Recentes, Fila de Livros, Estimador, Leitor ao Vivo com `A-`/`A+` e navegação de capítulos) e `main()`.
  * `translator_engine.py`: `BaseTranslator` (cache sem escrita dupla), `CacheOnlyTranslator`, `OllamaTranslator`, `LMStudioTranslator`, `OpenAICompatibleTranslator` (SSE otimizado + `usage_stats`), `GoogleBatchTranslator` (regexes em cache + proteção `⟦ZQX⟧`/`⟦ZQY⟧` com concordância PT-BR), `HybridTranslator`.
  * `epub_processor.py` (`strip_pirate_watermarks`, `_safe_extract_zip`, `book_hash_override`), `pdf_processor.py` (aviso de PDF escaneado), `mobi_processor.py` (unidades, preview, estimativa e hash original), `pipeline.py` (`translate_book`, `export_partial`, `estimate_translation_workload`).
  * `glossary.py` (`relevant_for_batch` em passada única + cache de regex/regras), `book_analyzer.py` (extração DOM de `<em>`/`<i>` + `clean_glossary_entries` integrado ao `auto_generate_book_glossary`), `qa.py`, `job_store.py` (`set_chapters_status_batch`, `list_recent_jobs`), `providers.py`, `cli.py` (`--strip-watermarks`, `--no-strip-watermarks`, `--auto-qa`).

---

## 3. Ambiente Real de Uso do Usuário

* **Dados do executável congelado (`TradutorNativo.exe`):** ficam em `%APPDATA%\TradutorNativo\` (`cache.db`, `translator.log`, `providers.json`, `settings.json`, `glossaries\`).
* **Livro em uso nos testes recentes:** *Circle of Inevitability - Volume 5 Demoness* (`book_hash = ac049fa11e8f`, 150/152 capítulos narrativos, 11.887 segmentos, glossário limpo com 219 termos):
  * **Google Translate:** 99,93% conforme no QA.
  * **Gemini (`gemini-3.5-flash-lite` via perfil `openai:gemini-flash`):** testado em 6 capítulos (403 segmentos em ~32s), **0 erros 429**, qualidade literária excelente.

---

## 4. Próximas Melhorias Opcionais (Backlog)

1. **PDF — preservar estilos inline (`<em>`/`<strong>`)** dentro do mesmo parágrafo no `insert_htmlbox`.

---

## 5. Comandos Rápidos de Verificação e Build (PowerShell)

```powershell
# Testes unitários (89 testes)
$env:QT_QPA_PLATFORM="offscreen"; .venv\Scripts\python.exe -m unittest test_pipeline.py -q

# Smoke test ponta a ponta (14 pipelines)
$env:QT_QPA_PLATFORM="offscreen"; .venv\Scripts\python.exe smoke_test.py

# Gerar nova build portátil
cmd /c build_exe.bat --no-pause
```
