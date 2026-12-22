# Documentação Técnica e Registro de Engenharia — Tradutor de Livros Nativo (`book_translator`)

> **Objetivo deste documento:** Registrar com máximo rigor técnico todas as causas raízes investigadas, decisões de arquitetura, modificações de código, algoritmos implementados, casos de borda tratados e testes criados. Qualquer modelo de IA ou engenheiro futuro poderá ler este documento para auditar, dar manutenção, evoluir ou diagnosticar eventuais problemas no sistema.

---

## 1. Diagnóstico Inicial e Correções no Motor Google Translate

### 1.1. O Bug do "Espaço Faltando Após Pontuação"
- **Sintoma:** O livro traduzido pelo Google Translate continha milhares de palavras coladas após pontuação, como `decisão.Os três...`, `Yang Brilhante.Li Jianglong...`, `afinal?Sim`. No volume 6 de *The Mirror Legacy*, foram detectadas mais de 22.000 ocorrências desse padrão.
- **Causa Raiz Identificada:**
  O `GoogleBatchTranslator` utiliza o endpoint reverso `batchexecute` do Google (`https://translate.google.com/_/TranslateWebserverUi/data/batchexecute`). Esse endpoint devolve as frases traduzidas em uma estrutura de array aninhada:
  `inner[1][0][0][5] = [ [sentence_text, None, preceded_by_space_bool, ...], ... ]`.
  O Google **remove os espaços finais de cada sentença** na resposta e sinaliza no índice `2` (`True`/`None`) se aquela sentença no texto original era antecedida por um espaço.
  O código legado executava um `"".join(...)` direto sobre os textos das sentenças (`s[0]`), colando o ponto final da frase anterior com a primeira letra da frase seguinte.
- **Solução Implementada em Duas Camadas:**
  1. **Na origem da resposta (`_join_batchexecute_sentences` em `translator_engine.py`):**
     Ao reconstruir a resposta do `batchexecute`, verifica `len(s) > 2 and s[2] is True`. Se verdadeiro e a sentença anterior não terminou em espaço nem a atual começa com espaço, insere o caractere de espaço `" "`.
  2. **Pós-processamento universal defensivo (`fix_glued_punctuation` em `translator_engine.py`):**
     Para proteger contra anomalias do endpoint ou corrigir entradas antigas já gravadas no `cache.db` sem necessidade de retraduzir o livro, criamos a função:
     - Regex `_GLUED_SENTENCE_RE`: `(?<=[a-zà-öø-ÿ0-9\)\]”’])([.!?…]+[”’\"]?)(?=[A-ZÀ-ÖØ-Þ“‘¿¡])`
     - Regex `_GLUED_COMMA_RE`: `(?<=[a-zà-öø-ÿ])([,;])(?=[A-Za-zÀ-ÖØ-öø-ÿ])`
     Ela é chamada em `GoogleBatchTranslator.translate_batch` tanto para traduções novas quanto para as recuperadas do cache SQLite.

### 1.2. Inconsistência de Aspas Tipográficas
- **Sintoma:** O Google Translate alternava aleatoriamente entre aspas retas `"` e aspas tipográficas curvas `“` e `”` no mesmo parágrafo.
- **Solução (`normalize_quotes_like_source` em `translator_engine.py`):**
  Se o parágrafo original utilizava aspas tipográficas (`“` ou `”`), converte as aspas retas da tradução de acordo com a posição (abertura se antecedida por espaço, início ou pontuação; fechamento caso contrário).

---

## 2. Reestruturação do Roadmap e Plano de Execução

### 2.1. O Problema da Ordem Invertida
O roadmap anterior previa implementar um "Leitor ao Vivo" e "Exportação Parcial" enquanto o pipeline tratava o livro como um bloco monolítico gigante (extraía todos os 200 capítulos e mandava em uma única chamada `translate_batch`).
Não existia a noção de "Capítulo N está pronto", o que tornava impossível:
- Mostrar o status visual por capítulo;
- Começar a ler o capítulo 1 enquanto o 2 está sendo traduzido;
- Interromper e retomar de onde parou sem reavaliar todo o array;
- Exportar apenas os capítulos 1 a 10.

Por isso, criamos o [PLANO_EXECUCAO.md](PLANO_EXECUCAO.md) com a **Fase 0 (Fundação)** como pré-requisito absoluto de qualquer melhoria de interface.

---

## 3. Implementação da Fase 0 (Fundação)

### 3.1. Tarefa P.1 — Linha de Base Versionada (Git)
- Repositório local inicializado via `git init`.
- Arquivo `.gitignore` configurado para ignorar: `.venv/`, `dist/`, `build/`, `__pycache__/`, `*.db`, `*.db-wal`, `*.db-shm`, `translator.log`, `outputs/`, `settings.json`, `providers.json`.
- Política estrita de commits atômicos para cada tarefa (`T0.1`, `T0.2`, etc.).

### 3.2. Tarefa T0.1 — Ordem de Leitura pelo Spine do OPF (`epub_processor.py`)
- **Problema:** O EPUB era processado ordenando os arquivos alfabeticamente (`content_files.sort()`). Se um livro tinha `ch1.xhtml`, `ch10.xhtml`, `ch2.xhtml`, o capítulo 10 era traduzido antes do 2.
- **Solução Implementada:**
  - Função `_read_spine_order(temp_dir) -> list[str]`:
    1. Abre `META-INF/container.xml` e localiza o atributo `full-path` da tag `<rootfile>` (caminho para o `.opf`).
    2. Lê o arquivo `.opf` e mapeia o `<manifest>`: `id -> href` (aplicando `urllib.parse.unquote`).
    3. Percorre a tag `<spine>` respeitando a ordem exata dos `<itemref idref="...">`.
    4. Converte os hrefs em caminhos absolutos baseados no diretório do `.opf`.
    5. Arquivos `.xhtml/.html` que eventualmente não constem no spine são colocados no final em ordem alfabética para garantir que nenhum texto seja perdido.
    6. Se o spine falhar ou não existir, faz fallback gracioso para a ordem alfabética.
  - Cada capítulo recebe agora metadados: `chapter_index` e `title` (extraído da primeira tag `h1/h2/h3` encontrada ou nome do arquivo).

### 3.3. Tarefa T0.2 — Glossário Estruturado e Isolamento de Chave de Cache
- **Módulos:** `glossary.py` (novo) e `translator_engine.py`.
- **Causa Raiz do Problema Anterior:**
  A chave do cache SQLite era calculada como:
  `sha256(f"{engine}|{model}|{src}|{tgt}|{glossary.strip()}|{text}")`.
  Se o glossário tinha 100 termos e o usuário corrigisse 1 termo, a string `glossary.strip()` mudava por completo. Consequentemente, **todos os milhares de parágrafos do livro tinham sua chave de cache alterada e precisavam ser retraduzidos do zero**!
- **Solução Implementada:**
  1. **Dataclasses em `glossary.py`:**
     - `GlossaryEntry`: `source`, `target`, `strategy` (`keep` | `translate` | `adapt` | `auto`), `category`, `gender` (`m` | `f`), `note`.
     - `Glossary`: lista de `GlossaryEntry` e lista de `global_rules` (regras gerais de tom/estilo).
     - `relevant_for(text)`: busca com regex case-insensitive e limites de palavra (`\b`) ordenando termos mais longos primeiro.
     - `relevant_for_batch(texts)`: união dos termos relevantes para um lote.
     - `fingerprint_for(text)`: gera um hash SHA-256 curto (16 caracteres) **apenas das regras globais e dos termos do glossário que aparecem naquele texto específico**.
     - **Regra de Ouro da Retrocompatibilidade:** Se não há glossário ou nenhum termo bate no texto e não há regras globais, `fingerprint_for(text)` retorna `""`. A chave gerada é **100% idêntica à chave do sistema legado**!
  2. **Fallback e Migração Automática no `BaseTranslator.translate_batch`:**
     Quando um segmento não é encontrado pela chave nova, o tradutor calcula a chave antiga (`_legacy_cache_key`) com o glossário inteiro. Se encontrar no cache histórico, preenche o resultado e executa `self.cache.set_many` para migrar automaticamente para a chave nova.
  3. **Economia de Tokens em LLMs:**
     Em `OllamaTranslator._build_system_prompt`, o prompt de sistema recebe `batch_texts`. O tradutor injeta apenas os termos presentes no lote atual, evitando estourar a janela de contexto.

### 3.4. Tarefa T0.3 — Job Store e Processador Sequencial de Capítulos
- **Módulos:** `job_store.py` (novo), `chapter_runner.py` (novo), `epub_processor.py`, `pdf_processor.py`, `mobi_processor.py`, `pipeline.py`, `native_app.py`.
- **Arquitetura:**
  - `JobStore`: Conexão SQLite própria no arquivo `cache.db` (com WAL e thread-safety).
    - Tabela `jobs`: `job_id`, `book_hash` (sha256 do arquivo em blocos de 1 MB), `status`, timestamps.
    - Tabela `job_chapters`: `job_id`, `chapter`, `title`, `kind` (`chapter` | `page` | `toc`), `total_segments`, `done_segments`, `status` (`queued` | `translating` | `done` | `skipped` | `failed`).
    - Tabela `job_segments`: `job_id`, `chapter`, `idx`, `source_text`, `cache_key`.
  - `Unit`: Dataclass que encapsula `(index, title, kind, texts)`.
  - `chapter_runner.run_units`:
    - Processa as unidades sequencialmente.
    - **Agrupamento Inteligente (`preferred_group_size`):**
      Para LLMs locais, o tamanho padrão é `1` (tradução capítulo por capítulo com prompt contextualizado).
      Para o Google Translate, agrupamentos de 1 capítulo em obras com capítulos curtos (ex.: 5 a 10 parágrafos) destruiriam o paralelismo de rede. Por isso, definimos `GoogleBatchTranslator.preferred_group_size = 300`. Capítulos consecutivos são acumulados até somar ~300 blocos, disparados em paralelo e desmembrados de volta para seus capítulos originais.
    - Atualização de status e callbacks: atualiza `job_chapters` para `done` e aciona `chapter_done_cb(index)` à medida que cada capítulo finaliza.
    - Em caso de cancelamento pelo usuário (`TranslationCancelled`), os capítulos já concluídos permanecem com status `done`. Ao reabrir e reiniciar, esses capítulos são recuperados instantaneamente do cache.

### 3.5. Tarefa T0.4 — Seletor de Intervalo de Capítulos/Páginas
- **Arquivos modificados:** `epub_processor.py`, `pdf_processor.py`, `pipeline.py`, `native_app.py`.
- **Implementação:**
  1. `list_book_units(path)`:
     - Para EPUB: inspeciona o ZIP lendo apenas os manifestos e os primeiros 4KB de cada capítulo para obter os títulos das tags `<h1/h2/h3>` em menos de 100ms.
     - Para PDF: obtém o número de páginas via `fitz.open(path)` instantaneamente.
  2. Interface Gráfica (`native_app.py`):
     - Adicionado grupo de rádio: `Livro inteiro` (padrão) vs `Do capítulo/pág [ X ] ao [ Y ]` (`QSpinBox`).
     - Ao arrastar ou selecionar um arquivo, a interface detecta o total de unidades e ajusta o range de `1` até `total_units`.
  3. Roteamento e Saída:
     - `resolve_clean_output_path` gera automaticamente o sufixo: `Livro_traduzido_capX-Y.epub`.
     - Blocos fora do intervalo são marcados como `skipped` no `JobStore` e preservados no idioma original no arquivo final.

---

## 4. Início da Fase 1 (Ganhos Rápidos)

### 4.1. Tarefa T1.1 — Provedor Universal OpenAI (`/v1`) e Perfis de IA
- **Novo Módulo `providers.py`:**
  - Suporta perfis pré-configurados:
    1. `Ollama Local (v1)` (`http://localhost:11434/v1`, cache_namespace: `"ollama"`)
    2. `LM Studio Local (v1)` (`http://localhost:1234/v1`, cache_namespace: `"lmstudio"`)
    3. `Google Gemini Flash (Nuvem /v1)` (`https://generativelanguage.googleapis.com/v1beta/openai`, 4 workers)
    4. `Groq Cloud (Nuvem /v1)` (`https://api.groq.com/openai/v1`, 2 workers)
    5. `OpenRouter (Universal /v1)` (`https://openrouter.ai/api/v1`, 3 workers)
    6. `Custom (/v1)`
  - **Segurança de Credenciais:** As chaves de API **nunca** são salvas no arquivo `providers.json`. Elas são armazenadas no cofre nativo de senhas do Windows através da biblioteca `keyring` (`service="TradutorNativo"`).
  - Adicionado `keyring>=24.0.0` ao `requirements.txt`.
- **Novo `OpenAICompatibleTranslator` em `translator_engine.py`:**
  - Endpoint padrão: `{base_url}/chat/completions`.
  - Headers com Bearer token automático quando configurado.
  - Tratamento de HTTP 429 (Rate Limit): respeita o header `Retry-After` retornado pela API ou aplica backoff exponencial.
  - Suporte a concorrência via `ThreadPoolExecutor(max_workers=self.workers)`, permitindo múltiplos workers em nuvem (ex.: Gemini Flash com 4 requisições paralelas) mantendo a ordenação rígida dos segmentos.
- **Ajuste no `build_exe.bat`:**
  - Adicionada flag `--hidden-import keyring.backends.Windows`.
  - Tornou o comando `pause` condicional (`if "%1" neq "--no-pause" pause`), evitando que ferramentas e scripts de automação fiquem travados aguardando tecla no terminal.

---

## 5. Como Testar e Validar

### 5.1. Execução da Suíte de Testes Automatizada
Todos os testes são rigorosamente locais e determinísticos (usam `MockTranslator` ou mocks de rede; **nunca fazem chamadas reais que dependem de internet nos testes**).

Comando para rodar:
```powershell
.venv\Scripts\python.exe test_pipeline.py
```

### 5.2. Testes Cobertos (57 testes ao todo + suíte `smoke_test.py`):
1. `test_epub_spine_order`: Valida que o EPUB traduz na ordem exata definida no `<spine>` do OPF, e não na ordem alfabética dos arquivos.
2. `test_epub_translation_and_bilingual`: Valida tradução estrutural e modo bilíngue de EPUB.
3. `test_glossary_backward_compatibility_empty`: Garante que, sem glossário, o hash SHA-256 gerado é byte a byte idêntico ao histórico do aplicativo.
4. `test_glossary_term_isolation`: Garante que alterar um termo B no glossário não altera a chave de cache de frases que contêm apenas o termo A.
5. `test_glossary_legacy_fallback_migration`: Garante que chaves antigas gravadas com glossário completo são encontradas e migradas para o novo formato inteligente.
6. `test_glossary_prompt_filtering`: Garante que o system prompt da IA só recebe os termos presentes no lote atual.
7. `test_job_store_and_chapter_callbacks`: Valida o registro das tabelas `jobs`, `job_chapters`, `job_segments` e a ordem dos callbacks `chapter_done_cb`.
8. `test_job_cancellation_and_resumption`: Simula cancelamento durante a tradução; valida que capítulos concluídos ficam salvos e a retomada utiliza o cache sem retraduzir.
9. `test_chapter_runner_grouping`: Valida o agrupamento de unidades menores até o `preferred_group_size`.
10. `test_chapter_range_partial_translation`: Valida tradução parcial de capítulos (ex.: 2 e 3 traduzidos; 1 e 4 mantidos intactos no original).
11. `test_google_skips_caching_untranslated_fallback`: Valida que falhas temporárias não poluem o cache com textos não traduzidos.
12. `test_lmstudio_chat_payload_and_status`: Valida contratos de chamada HTTP do LM Studio.
13. `test_mobi_translation_via_calibre`: Valida pipeline de conversão MOBI.
14. `test_native_settings_persistence_and_pipeline`: Valida persistência de configurações de saída.
15. `test_ollama_batch_parsing_and_fallback`: Valida parsing de blocos `<seg id="N">` no Ollama.
16. `test_pdf_translation_preserves_graphics_and_accents`: Valida integridade vetorial, acentuação e emissão do progresso final em PDF.
17. `test_restore_inline_tags_preserves_dropped_outer_anchor`: Valida preservação de tags inline HTML `<tN>`.
18. `test_openai_compatible_translator_and_profiles`: Valida payload OpenAI `/v1`, extração de `<seg id="N">`, retentativa automática em HTTP 429, cabeçalho de autenticação Bearer e preservação de ordem em execução multithread.
19. `test_translate_preview_does_not_cache`: Valida tradução isolada para prévia sem alterar contagem de registros do cache SQLite.
20. `test_editorial_postprocess`: Valida reticências tipográficas `…`, normalização de espaços, travessões de diálogo estilo PT-BR e condições de segurança negativas (não alterar citações internas, aspas desbalanceadas ou tags `<tN>`).
21. `test_google_protected_tokens_and_glossary`: Valida substituição de termos `keep` por tokens `⟦ZQX{idx}⟧`, restauração tolerante a espaços do Google, fallback automático de retradução quando token é perdido e pós-substituição de termos literais para estratégia `translate`.
22. `test_google_adaptive_backoff_429`: Valida detecção de 3 erros 429 consecutivos, redução automática de workers para 1 e aplicação de retardo exponencial.
23. `test_qa_validation`: Valida heurísticas de verificação de qualidade pós-tradução.
24. `test_preceding_context_injection`: Valida injeção de contexto deslizante no prompt de motores compatíveis com OpenAI.
25. `test_book_analyzer_statistical`: Valida extração estatística de entidades capitalizadas e filtragem de stopwords.
26. `test_hybrid_translator_success_and_fallback`: Valida tradução híbrida Google + revisão LLM e fallback seguro em caso de falha.
27. `test_cache_only_translator_and_partial_export`: Valida exportação parcial usando apenas o cache local via `CacheOnlyTranslator`.
28. `test_manual_translation_cache_protection`: Valida proteção de edições manuais (`manual=1`) contra sobrescrita automática.
29. `test_compact_format_and_streaming`: Valida parsing de marcadores compactos `[[N]]`, bissecção em falta de marcadores e streaming SSE.
30. `test_book_glossary_persistence`: Valida `load_book_glossary` e `save_book_glossary`.
31. `test_native_app_start_translation_flow`: Valida inicialização da `MainWindow` e disparo de tradução totalmente isolados/offline.
32. `test_build_translator_all_engines_accept_editorial_ptbr`: Valida que todos os motores instanciados via `build_translator` aceitam `editorial_ptbr=True`.
33. `test_app_paths_migration`: Valida migração única para `target_dir` sem sobrescrever arquivos existentes e sem parear `-wal`/`-shm` antigos em banco já existente.
34. `test_openai_preferred_group_size_and_workers`: Valida agrupamento até `max_batch_items * workers` e paralelismo de workers em `OpenAICompatibleTranslator`.
35. `test_openai_429_retry_delay_and_no_silent_passthrough`: Valida leitura de `retryDelay` JSON em HTTP 429 e disparo de `RuntimeError` após esgotar 6 tentativas sem gravar/devolver texto em inglês silenciosamente.
36. `test_openai_reasoning_effort_and_400_fallback`: Valida envio de `reasoning_effort` e remoção permanente após resposta HTTP 400.
37. `test_ollama_dynamic_num_ctx_and_think_false`: Valida dimensionamento dinâmico de `num_ctx` (1536–4096) em `OllamaTranslator` e envio de `think: False` em modelos thinking (`qwen3`, etc.).
38. `test_hybrid_parallel_glossary_and_fallback_not_cached`: Valida injeção de glossário, paralelismo de sub-lotes no `HybridTranslator` e não gravação em cache do rascunho em fallback.
39. `test_delete_many_preserves_manual`: Valida exclusão em massa no cache via `delete_many(..., preserve_manual=True)` mantendo entradas `manual=1`.
40. `test_extract_preview_snippet_and_job_store_batch`: Valida extração rápida para prévia em EPUB/PDF e criação atômica via `JobStore.init_units_batch`.
41. `test_sliding_context_receives_live_translations`: Valida que lotes subsequentes recebem traduções reais no contexto deslizante em vez de `(ainda não traduzido)`.
42. `test_multiline_compact_and_partial_recovery`: Valida parsing compacto `[[N]]` com múltiplos saltos de linha e recuperação parcial reenviando apenas os índices ausentes.
43. `test_reasoning_effort_unsupported_cached_globally`: Valida o cache global por `(base_url, model)` impedindo repetição de erros HTTP 400 de `reasoning_effort` entre múltiplas instâncias.
44. `test_should_cache_short_proper_names`: Valida que nomes próprios curtos e onomatopeias idênticas ao original são salvos no cache sem liberar frases longas não traduzidas.
45. `test_job_store_get_segments_by_status_excludes_skipped`: Valida que `JobStore.get_segments_by_status` exclui capítulos com status `"skipped"` das consultas de QA.
46. `test_section_classifier_and_skip_non_narrative`: Valida classificação semântica OPF/TOC/headings e preservação intacta de capa/ficha/apêndice com `skip_non_narrative=True`.
47. `test_unified_local_provider_routing`: Valida o roteamento do motor unificado `"local_llm"` entre `OllamaTranslator` (com `num_ctx` dinâmico) e `OpenAICompatibleTranslator`.
48. `test_epub_repairs_missing_head_body_and_empty_ncx`: Valida o reparo automático de capítulos XHTML sem `<head>`/`<body>` (traduzidos ou pulados) e reconstrução de `toc.ncx` com `<navMap/>` vazio a partir de `nav.xhtml`.
49. `test_openai_503_retries_with_backoff_and_no_bisection`: Valida retentativas com backoff em `HTTP 503`, fechamento da resposta via `close()` e disparo de `RuntimeError` após 5 tentativas sem entrar em bissecção de lotes.
50. `test_sanitize_output_stem_and_already_translated_detection`: Garante limpeza de sufixos ruidosos (`Anna’s Archive`, hashes longos, `_traduzido`), preservação de nomes limpos e detecção de arquivos já traduzidos.
51. `test_no_wheel_event_filter_blocks_combo_scroll`: Verifica o bloqueio de scroll acidental do mouse em `QComboBox` fechados e `QSpinBox` via `_NoWheelEventFilter`.
52. `test_brand_assets_and_icon_valid`: Verifica integridade de `assets/logo.png` e multi-resolução (`16x16`..`256x256`) de `assets/app_icon.ico` via `get_asset_path()`.
53. `test_calibre_add_book_helper`: Valida integração de `add_book_to_calibre()` com `calibredb.exe` (`add <arquivo>`) e tratamento de caminho ausente.
54. `test_book_analyzer_filters_generic_words_and_watermarks`: Garante filtragem de palavras comuns/honoríficos (`Black`, `Hand`, `Mr`, `Madam`, `Death`) e marcas d'água piratas (`freewebnovel.com`, `novelfull`) mantendo nomes próprios e termos raros.
55. `test_auto_generate_book_glossary_statistical_and_llm_fallback`: Valida criação e persistência automática de glossário pré-tradução (`auto_generate_book_glossary`), fallback estatístico offline e alias `Glossary.from_text()`.
56. `test_qa_ignores_onomatopoeia_and_watermarks`: Garante que onomatopeias repetidas (`Bang! Bang! Bang!`, `Clang! Clang! Clang!`) e marcas d'água spoofadas não geram falsos positivos de texto idêntico no QA.
57. `test_surgical_qa_retranslate_only_translates_problematic_segments`: Verifica que `QARetranslateWorker` envia à API apenas os trechos marcados como problemáticos e reconstrói o livro a partir do cache sem reiniciar ou retraduzir o restante.

### 5.3. Validação do Executável Portável
Para compilar e gerar a pasta portável:
```powershell
.\build_exe.bat --no-pause
```
Saída verificada em: `dist\TradutorNativo\TradutorNativo.exe` (executável gerado com sucesso, contendo todas as novas dependências e módulos).

---

## 6. Fase 1 (Ganhos Rápidos) — Detalhamento e Decisões de Arquitetura

### 6.1. Provedores OpenAI-Compatíveis e Keyring Seguro (`providers.py`)
- **Separação de Chaves e Configuração:** Configurações de perfis são persistidas em `providers.json`, porém **nenhuma chave de API é gravada em texto plano**.
- **Windows Credential Vault:** As chaves são armazenadas no gerenciador seguro de credenciais do Windows via biblioteca `keyring` sob o serviço `"TradutorNativo"` e chave `"profile_{id}"`.
- **Perfis Padrão:** Pré-configurados com Ollama Local (`:11434`), LM Studio (`:1234`), Google Gemini Flash, Groq Cloud, OpenRouter e Perfil Customizável.
- **Auto-descoberta Local:** Em paralelo (timeout de 250ms), o `StatusWorker` verifica portas `:11434`, `:1234`, `:8080`, `:1337` e atualiza a badge de status da UI com as portas ativas.

### 6.2. Botão "Testar 1 Parágrafo (Preview)" (`native_app.py`)
- Permite avaliar a resposta, latência (ms) e velocidade estimada (tokens/s) de qualquer motor/provedor antes de iniciar o livro completo.
- Extrai o primeiro parágrafo com $\ge 200$ caracteres do arquivo carregado.
- Executa em `QThread` (`PreviewWorker`) sem bloquear a UI e **garante que nenhuma entrada é gravada no banco SQLite (`cache.db`)**.

### 6.3. Pós-processamento Editorial PT-BR (`postprocess.py`)
- **Reticências:** Converte `...` em `…` preservando sequências maiores (como `....`).
- **Espaçamento:** Remove espaços antes de pontuações (` , . ; : ! ? … `) e após parênteses/aspas de abertura.
- **Travessão de Diálogo:** Converte aspas iniciais `“Fala,” disse ele.` para o padrão editorial brasileiro: `— Fala — disse ele.`.
- **Garantias de Segurança:** Não atua quando o parágrafo possui número ímpar de aspas, citações internas na narração ou tags inline `<tN>` encapsuladas pelas aspas. Ativado opcionalmente via checkbox na interface.

### 6.4. Nomes Protegidos e Glossário no Google Translate (`GoogleBatchTranslator`)
- **Token Neutro `⟦ZQX{n}⟧`:** Escolhido empiricamente (script `scripts/probe_google_tokens.py`) por usar colchetes matemáticos brancos unicode que o Google Translate não traduz nem remove.
- **Restauração Tolerante:** Expressão regular flexível lida com espaços inseridos pelo Google (ex.: `⟦ ZQX0 ⟧`).
- **Fallback Automático:** Caso o Google descarte o token, o segmento afetado é imediatamente retraduzido no modo original sem proteção, evitando corrupções no texto final.
- **Termos com Tradução Forçada:** Para `strategy="translate"`, termos em inglês que permaneçam literais na saída do Google são pós-substituídos pelo termo em português definido no glossário.

### 6.5. Backoff Adaptativo para HTTP 429 no Google
- Compartilhamento de contador com `threading.Lock`.
- Ao registrar 3 erros 429 consecutivos, reduz os workers concorrentes de 4 para 1 e aplica suspensão progressiva (10s, 20s, 40s).
- Restaura automaticamente a concorrência total após 5 minutos sem incidentes.

---

## 7. Fase 2 (Qualidade Máxima) — Detalhamento e Decisões de Arquitetura

### 7.1. Analisador Estatístico de Entidades e Termos (`book_analyzer.py`)
- **Varredura Instantânea (< 2s):** O módulo `_extract_raw_texts()` realiza leitura direta dos arquivos HTML/XHTML compactados no EPUB (ou blocos do PDF via PyMuPDF) sem inflar arquivos no disco ou instanciar processadores pesados.
- **Detecção Fora de Início de Frase:** Para evitar falsos positivos com a primeira palavra de sentenças, as frases são segmentadas por `SENTENCE_SPLIT_REGEX` e a primeira palavra de cada oração é descartada na contagem de entidades.
- **Extração de N-Gramas Capitalizados (1 a 4 palavras):** Agrupa sequências contíguas como `"Li Ximing"`, `"Sword of Heaven"`, `"Golden Bell"`.
- **Filtro de Stopwords em Inglês:** Um conjunto embutido com 120+ stopwords comuns em inglês (I, The, He, She, It, What, There...) é verificado e ignorado caso ocorra isoladamente.
- **Destaques Tipográficos:** Termos em tags de ênfase (`<em>`, `<i>`) e aspas simples são extraídos como candidatos a jargões técnicos ou feitiços.
- **Armazenamento de Contexto:** Cada termo detectado mantém até 2 frases de ocorrência real para orientar o usuário e a IA na etapa seguinte.

### 7.2. Classificação Assistida por IA (`classify_terms_with_llm`)
- **Batching em Único Prompt:** Os top 150 termos mais frequentes com seus contextos são submetidos em lote ao perfil de IA ativo em um prompt estruturado.
- **Esquema JSON Estrito:** A IA classifica cada termo retornando:
  - `source`: termo original em inglês
  - `category`: `"person"`, `"place"`, `"technique"`, `"idiom"` ou `"term"`
  - `strategy`: `"keep"` (manter inalterado, ex.: nomes próprios), `"translate"` (traduzir) ou `"adapt"`
  - `target`: sugestão de tradução em português
  - `gender`: `"m"` (masculino) ou `"f"` (feminino)
- **Tolerância a Falhas:** Tentativa de correção automática (1 retry) e limpeza de blocos markdown fences (` ```json `).

### 7.3. Painel Interativo de Glossário (`BookGlossaryDialog` & `native_app.py`)
- **Acesso Direto na Interface:** Botão `"Gerenciar Termos do Livro..."` posicionado ao lado do campo de instruções rápidas.
- **Tabela Editável (`QTableWidget`):** Exibe Termo, Frequência, Categoria (combo), Estratégia (combo), Tradução sugerida, Gênero e Notas.
- **Ações em Massa:** Menu `"Aplicar em Massa..."` permite definir rapidamente todos os termos de uma categoria selecionada (ex.: todos `"person"` viram `"keep"`).
- **Persistência Individual por Livro:** Salvo em `glossaries/<book_hash>.json`. No início de qualquer tradução ou prévia, o glossário do livro é automaticamente carregado e mesclado com as notas rápidas do campo de texto.

### 7.4. Glossário de Séries (`Glossary.merge`)
- **Exportação/Importação:** Botões `"Exportar p/ Série..."` e `"Importar de Série..."` geram e consomem arquivos JSON portáteis (`serie_<nome>.json`).
- **Resolução de Conflitos Inteligente:** O método `merge(other, overwrite=False)` permite incorporar termos já padronizados de volumes anteriores da mesma série, perguntando ao usuário se termos conflitantes devem ser sobrescritos ou mantidos.

### 7.5. Injeção de Contexto Narrativo Deslizante (T2.5)
- **Coerência Literária entre Lotes:** Para modelos LLM (`OpenAICompatibleTranslator` e `OllamaTranslator`), cada lote de tradução injeta no `user_prompt` um bloco especial:
  ```text
  [Contexto anterior imediato - NÃO traduzir, apenas referência de continuidade:]
  - Original: First sentence.
    Tradução: Primeira frase.
  - Original: Second sentence.
    Tradução: Segunda frase.

  [Segmentos a traduzir agora:]
  <seg id="0">Third sentence.</seg>
  ```
- **Rastreamento de Vizinhança:** O pipeline passa `_current_ordered_texts`, `_current_results` e o mapa `_current_core_to_first_idx`.
- **Decisão Crítica de Arquitetura (Isolamento de Cache):** O contexto anterior **NÃO** entra na chave SHA-256 do cache SQLite (`cache_key`). Motivo: se o contexto alterasse o hash, uma pequena variação ou retradução do parágrafo anterior invalidaria em cascata todos os parágrafos subsequentes do livro inteiro, destruindo o reaproveitamento global do cache.

### 7.6. Módulo de QA Automático e Retradução Focada (`qa.py`)
- **Heurísticas Automatizadas (`check_segment`):**
  1. *Tradução vazia*: Detecta se a IA devolveu string em branco.
  2. *Texto idêntico ao inglês*: Identifica alucinações onde o texto em inglês foi mantido inalterado (para frases $\ge 15$ caracteres).
  3. *Tags de formatação divergentes*: Divergência entre conjuntos de tags `<t0>`, `</t0>` e `<br/>` entre origem e destino.
  4. *Pontuação colada*: Identifica ausência de espaço após `.`, `,`, `!`, `?` usando `fix_glued_punctuation`.
  5. *Anomalia na razão de tamanho*: Para segmentos $\ge 30$ caracteres, alerta se $\text{len(destino)} / \text{len(origem)} < 0.40$ ou $> 2.50$.
  6. *Conformidade de Glossário*: Garante que termos classificados como `strategy="keep"` estejam presentes no destino.
- **Botão "Retraduzir Problemáticos (QA)":** Quando detectadas não conformidades pós-tradução, exibe o botão na barra de progresso. Ao clicar, o sistema remove do cache SQLite **apenas** as chaves dos segmentos defeituosos (`cache.delete_many`), redefine o status dos capítulos afetados no `job_store` para `"pending"` e reexecuta o pipeline — todos os segmentos perfeitos são lidos instantaneamente do cache em milissegundos.

### 7.7. Modo Híbrido "Google + Revisão por IA" (`HybridTranslator`)
- **Melhor Relação Velocidade/Qualidade:** O motor `"hybrid"` traduz primeiro o lote inteiro com os 4 workers (`MAX_WORKERS = 4`) do `GoogleBatchTranslator`.
- **Polimento Editorial Mínimo em Paralelo:** A IA revisora recebe os pares (`original` + `draft` do Google) com glossário filtrado por relevância no sub-lote, executando os sub-lotes em paralelo conforme `reviewer.workers`, `max_batch_chars` e `max_batch_items`.
- **Fallback Resiliente Sem Poluir Cache:** Erros fatais de configuração no sub-lote 0 falham rapidamente (`RuntimeError`). Caso sub-lotes subsequentes falhem transitoriamente ou devolvam tags malformadas, o `HybridTranslator` preserva o rascunho do Google sem gravar o rascunho não revisado no cache `hybrid` (via `_skip_cache_cores`), permitindo futura retradução quando a IA estiver disponível.
- **Namespace de Cache:** Chave gerada com `engine_name="hybrid"` e `model_id="google+<modelo_revisor>"`.

---

## 8. Fase 3 (UX ao Vivo e Leitor Integrado) — Detalhamento e Decisões de Arquitetura

### 8.1. `CacheOnlyTranslator` e Exportação Parcial Instantânea (`export_partial`)
- **Zero Requisições de Rede:** A classe `CacheOnlyTranslator` herda de `BaseTranslator`, compartilhando namespace, chave de hash e glossário do tradutor ativo. Em caso de *cache miss*, retorna imediatamente o texto original sem realizar qualquer chamada externa ou salvar o miss no banco.
- **Exportação Concorrente sem Interrupção:** Graças ao modo WAL (`PRAGMA journal_mode=WAL`) do SQLite, a função `export_partial(input_path, output_path, base_translator, cache)` é disparada pelo botão `"Gerar Arquivo Parcial Agora"` a qualquer momento durante a tradução. Uma conexão de leitura independente varre o cache e empacota um livro `.epub`, `.pdf` ou `.mobi` funcional contendo todos os capítulos concluídos até o momento (e os pendentes no original), **sem pausar ou interferir no `TranslationWorker`** em execução.

### 8.2. Aba "Ler Agora" (Leitor ao Vivo Integrado)
- **Estrutura por Abas (`QTabWidget`):** A janela principal foi reorganizada em duas abas: `"Traduzir Livro"` e `"Ler Agora (Leitor ao Vivo)"`.
- **Lista Lateral Dinâmica com Status dos Capítulos:**
  - 🟢 `done`: Capítulo totalmente concluído e gravado.
  - 🟡 `translating`: Capítulo em processo de tradução neste instante.
  - ⚪ `pending`: Na fila aguardando processamento.
  - 🔴 `failed`: Erro no processamento.
  - ⏭ `skipped`: Ignorado pelo seletor de intervalo.
- **Modo Leitura Fluida (`QTextBrowser`):** Exibe a tradução contínua do capítulo com tipografia confortável, espaçamento de parágrafos e renderização limpa.
- **Modo Comparação Lado a Lado (`QTableWidget`):** Apresenta três colunas:
  1. *Original (Inglês)*: Texto-fonte protegido contra edição.
  2. *Tradução (PT-BR)*: Célula editável com suporte a duplo clique.
  3. *Status*: Indica se a tradução é proveniente de IA/Cache ou se foi editada manualmente pelo usuário (`Manual ✍️`).

### 8.3. Edição Rápida e Proteção de Modificações Manuais (`manual=1`)
- **Migração Segura do Esquema SQLite:** A tabela `translations` recebeu a coluna `manual INTEGER DEFAULT 0`, adicionada defensivamente via verificação de colunas em `PRAGMA table_info(translations)`.
- **Imunidade a Sobrescritas Automáticas:** Os métodos `TranslationCache.set` e `TranslationCache.set_many` utilizam a cláusula:
  ```sql
  INSERT INTO translations (cache_key, source_text, translated_text, manual)
  VALUES (?, ?, ?, 0)
  ON CONFLICT(cache_key) DO UPDATE SET
      translated_text = excluded.translated_text
  WHERE translations.manual = 0
  ```
  Assim, qualquer ajuste fino ou revisão editorial feita pelo usuário na tabela do Leitor é gravada com `manual=1` e **nunca será sobrescrita** por futuras traduções automáticas ou reprocessamentos em lote.

### 8.4. Marcadores Compactos `[[N]]` e Streaming SSE (`OpenAICompatibleTranslator`)
- **Economia de Tokens:** Em substituição aos blocos XML `<seg id="N">...</seg>`, o modo compacto formata as linhas como `[[N]] texto traduzido`, economizando dezenas de milhares de tokens em volumes longos. Ativado pela flag `compact_format: bool` em `ProviderProfile`.
- **Bissecção Recursiva em Erro:** Caso o modelo omita ou funda marcadores (ex.: devolve menos marcadores do que o tamanho do lote), o lote é automaticamente dividido pela metade e reexecutado até o nível unitário (`_translate_single`), garantindo 100% de confiabilidade.
- **Streaming Server-Sent Events (`_call_chat_stream`):** O conector HTTP processa a resposta `stream: true` linha a linha (`data: {...}`). À medida que o marcador `[[N+1]]` é detectado no buffer acumulado, o segmento `N` é considerado finalizado e despachado imediatamente para o callback `on_segment(idx, text)`.

### 8.5. Buffer Desacoplado de Interface (UI Queue Buffer)
- **Eliminação de Congelamentos de Janela:** Sinais de log e progresso emitidos em alta velocidade pelas threads de tradução não atualizam os componentes gráficos diretamente.
- **Filas `collections.deque`:** Mensagens são enfileiradas em `_log_queue` e tuplas de progresso em `_progress_queue`.
- **Timer de Drenagem a 100ms (`QTimer` a 10 FPS):** A interface consome os buffers em lote, reduzindo o custo de repintura do Qt em mais de 90%.
- **Controle Rígido de Memória:** O log de execução é limitado a 5.000 blocos através de `logs_edit.document().setMaximumBlockCount(5000)`, evitando vazamento de memória ou lentidão em sessões com dezenas de capítulos.

---

## 9. Sumário de Execução e Status do Projeto

Todas as fases planejadas no [PLANO_EXECUCAO.md](PLANO_EXECUCAO.md) (Fases 0–4 e os ciclos de otimização estrutural/velocidade) foram concluídas, testadas e compiladas:
- **Fase 0 (Fundação):** ✅ Concluída (Ordem pelo OPF spine, JobStore sequencial, glossário estruturado isolado por termos, seletor de capítulos).
- **Fase 1 (Ganhos Rápidos):** ✅ Concluída (OpenAICompatibleTranslator, cofre seguro via Windows Credential Vault, prévia de 1 parágrafo, pós-processamento editorial PT-BR com travessões, proteção de nomes `⟦ZQX{n}⟧` e backoff adaptativo 429 no Google).
- **Fase 2 (Qualidade):** ✅ Concluída (Analisador estatístico < 2s, classificação com IA, painel visual de termos, glossários por série, contexto deslizante entre lotes, QA automático com botão de retradução pontual, motor híbrido Google + Revisão IA).
- **Fase 3 (UX ao Vivo):** ✅ Concluída (CacheOnlyTranslator, exportação parcial assíncrona, Leitor ao Vivo em duas abas, edição manual protegida `manual=1`, marcadores compactos `[[N]]` com streaming SSE e recuperação parcial, buffer desacoplado com timer de 100ms e limite de 5.000 linhas).
- **Fase 4 (Semântica de Capítulos):** ✅ Concluída (`section_classifier.py`, extração OPF `<guide>`/`<manifest>` + NCX/EPUB3 `nav.xhtml`, número/título real, seletor semântico de intervalo, checkbox `Pular não narrativos`, ícones semânticos no Leitor ao Vivo e suporte a Bookmarks/Outline em PDF).
- **Ciclos de Velocidade, Provedores Locais Unificados & Estabilidade (Seções 11–12):** ✅ Concluídos.
- **Suíte de Testes:** 57 testes unitários passando + `smoke_test.py` (14 pipelines offline E2E passando, 0 falhas).
- **Executável Final:** Compilado em `dist\TradutorNativo\TradutorNativo.exe`.

---

## 10. Histórico de Correções Críticas, Estabilização e Auditoria de Execução

Esta seção registra em detalhes os erros identificados durante a utilização real do aplicativo, suas causas raízes, as decisões de engenharia tomadas e as soluções implementadas para referência futura de outros modelos ou desenvolvedores.

### 10.1. Correção de `NameError: name 'os' is not defined` no Glossário (`glossary.py`)
- **Sintoma:** Ao clicar no botão **"Iniciar Tradução"** na interface gráfica nativa, nada acontecia (o botão parecia inoperante) com qualquer motor de tradução selecionado.
- **Causa Raiz:** O método `_start_translation()` na interface executava `active_glossary = load_book_glossary(book_hash)`. Dentro de `glossary.py`, as funções `get_book_glossary_path` e `load_book_glossary` utilizavam `os.path.exists` e `os.path.join`, porém faltava a importação `import os` e `import sys` no escopo do módulo. No loop de eventos do Qt/PySide6, exceções lançadas dentro de slots de clique sem tratamento explícito são engolidas silenciosamente, abortando a função antes da inicialização do `TranslationWorker`.
- **Solução Implementada:**
  1. Adicionadas as importações `import os` e `import sys` no topo de [glossary.py](glossary.py).
  2. Implementado bloco defensivo `try ... except Exception as exc` em `MainWindow._start_translation()` em [native_app.py](native_app.py) que reabilita o botão, exibe um `QMessageBox.critical` explicativo e registra a falha na caixa de logs da tela.
  3. Adicionado o teste `test_book_glossary_persistence` e `test_native_app_start_translation_flow` na suíte de testes.

### 10.2. Correção de `NameError: name 'total_blocks' is not defined` no Processamento de PDF (`pdf_processor.py`)
- **Sintoma:** A tradução de arquivos PDF completava 100% da etapa de extração e tradução, mas ao atingir a mensagem `[16:10:15] Reescrevendo páginas do PDF...`, abortava com `ERRO: name 'total_blocks' is not defined`, sem salvar o arquivo final.
- **Causa Raiz:** Na linha 355 de [pdf_processor.py](pdf_processor.py), a chamada de notificação de progresso final executava:
  ```python
  if progress_callback:
      progress_callback(total_blocks, total_blocks, "Salvando arquivo PDF final...")
  ```
  A variável `total_blocks` não havia sido declarada previamente dentro do escopo de `translate_pdf`. O teste unitário anterior não capturou o bug porque não passava uma função de `progress_callback`.
- **Solução Implementada:**
  1. A contagem total foi formalizada como `total_blocks = max(1, sum(len(u.texts) for u in units))`.
  2. O teste unitário `test_pdf_translation_preserves_graphics_and_accents` em [test_pipeline.py](test_pipeline.py) foi atualizado para fornecer obrigatoriamente um `progress_callback` e validar a recepção da mensagem `"Salvando arquivo PDF final..."`.

### 10.3. Compatibilidade e Estabilização com Google AI Studio / Gemini API (`translator_engine.py`)
- **Sintoma:** Ao selecionar motores em nuvem com o Google Gemini Flash, a tradução parecia "não sair do canto" ou ficava indefinidamente travada no bloco 0.
- **Causa Raiz:** Foram descobertos três fatores combinados:
  1. *Normalização incorreta da URL base:* O método `_normalize_v1_url` forçava a inclusão de `/v1` no final da URL. O endpoint oficial do Google AI Studio para OpenAI (`https://generativelanguage.googleapis.com/v1beta/openai`) não aceita `/v1`, resultando em `HTTP 404 Not Found`.
  2. *Prefixo `models/` nos identificadores:* Ao consultar a lista de modelos da API (`/models`), o Google retorna nomes como `models/gemini-2.5-flash`. Porém, ao enviar a requisição de chat para `chat/completions`, o Google exige o identificador limpo `gemini-2.5-flash`.
  3. *Retentativas infinitas em erros fatais do cliente:* Quando a API devolvia `HTTP 404` (modelo/rota inexistente) ou `WinError 10061` (conexão recusada caso o usuário estivesse selecionando perfil local fechado), o conector tentava 4 vezes por requisição e, em seguida, caía no fallback de tradução individual de cada parágrafo, multiplicando as tentativas por 16 segmentos (192 chamadas com sleep).
- **Solução Implementada:**
  1. *Preservação de endpoints `/openai`:* `_normalize_v1_url` verifica se a URL termina com `/openai` ou `/v1` e preserva a raiz intacta.
  2. *Sanitização de Modelos:* Em `OpenAICompatibleTranslator.__init__` e `list_models()`, qualquer prefixo `models/` é automaticamente removido via `.removeprefix("models/")`.
  3. *Falha Rápida (Fail-Fast):* Erros HTTP de cliente (400, 401, 403, 404) e `requests.exceptions.ConnectionError` lançam `RuntimeError` imediatamente, cancelando retentativas inúteis e informando o usuário com clareza.

### 10.4. Transmissão de Diagnósticos e Logs ao Vivo para a Interface Gráfica
- **Problema:** Mensagens de aviso da API (como avisos de rate limit `HTTP 429`, backoff, conexões recusadas e substituições de termos) eram gravadas apenas no arquivo `translator.log` no disco, deixando a caixa de log da janela gráfica estática.
- **Solução Implementada:**
  - Criado o mecanismo `register_log_listener(callback)` e `unregister_log_listener(callback)` no [translator_engine.py](translator_engine.py).
  - O `TranslationWorker` em [native_app.py](native_app.py) registra seu método `_emit_log` durante o ciclo de vida da thread. Toda mensagem diagnóstica gerada pelo motor passa a ser imediatamente canalizada para o buffer de UI e renderizada no painel de logs do aplicativo.

### 10.5. Correção de `TypeError: OllamaTranslator.__init__() got an unexpected keyword argument 'editorial_ptbr'`
- **Sintoma:** Ao iniciar uma tradução selecionando o motor `ollama` ou `lmstudio`, o processo falhava imediatamente aos 0 segundos com o erro `TypeError: ... got an unexpected keyword argument 'editorial_ptbr'`.
- **Causa Raiz:** A fábrica `build_translator()` repassava `editorial_ptbr=editorial_ptbr` para todos os construtores de motor. No entanto, enquanto `BaseTranslator`, `OpenAICompatibleTranslator` e `HybridTranslator` possuíam esse argumento formalmente declarado, as subclasses `OllamaTranslator` e `LMStudioTranslator` sobrescreviam `__init__` sem aceitar `editorial_ptbr`.
- **Solução Implementada:**
  1. Adicionado o parâmetro opcional `editorial_ptbr: bool = False` nas assinaturas de `__init__` de `OllamaTranslator` e `LMStudioTranslator` em [translator_engine.py](translator_engine.py), repassando-o corretamente para `super().__init__(..., editorial_ptbr=editorial_ptbr)`.
  2. Criado o teste unitário `test_build_translator_all_engines_accept_editorial_ptbr` em [test_pipeline.py](test_pipeline.py), que instancia programaticamente todos os 5 motores (`google`, `ollama`, `lmstudio`, `openai_compat`, `hybrid`) com `editorial_ptbr=True` para prevenir qualquer regressão de interface.
  3. Suíte de testes expandida para 32 testes automatizados (100% aprovados no momento da correção; atualmente 41 testes).

---

## 11. Otimizações de Velocidade (Nuvem & Local), Proteção em `%APPDATA%` e Correções Estruturais

Análise dos logs reais de execução (`translator.log` em conjunto com `providers.json` e o banco `cache.db`) identificou os gargalos que derrubavam a vazão tanto na IA em nuvem quanto na IA local, além do risco de perda de dados durante recompilações do executável.

### 11.1. Proteção de Dados Persistentes (`app_paths.py` e `build_exe.bat`)
- **Problema:** Em execuções congeladas via PyInstaller (`--onedir`), `cache.db`, `providers.json`, `settings.json`, `translator.log` e `glossaries/` ficavam dentro de `dist\TradutorNativo\`. Como o script `build_exe.bat` executa `pyinstaller --clean`, qualquer nova compilação podia sobrescrever ou apagar o histórico acumulado (~106.833 linhas de cache e perfis do usuário).
- **Solução Implementada:**
  - Novo módulo [app_paths.py](app_paths.py) com `get_data_dir()`, `get_cache_path()`, `get_log_path()`, `get_providers_path()`, `get_settings_path()`, `get_glossaries_dir()` e `get_default_output_dir()`.
  - Quando congelado (`sys.frozen`), o diretório persistente passa a ser `%APPDATA%\TradutorNativo\`, com migração automática única (`migrate_legacy_data`) dos arquivos da pasta do executável sem sobrescrever arquivos já existentes no destino e sem parear `-wal`/`-shm` antigos sobre um `cache.db` pré-existente.
  - [glossary.py](glossary.py), [providers.py](providers.py), [translator_engine.py](translator_engine.py) e [native_app.py](native_app.py) passaram a consumir `app_paths`.
  - [build_exe.bat](build_exe.bat) passou a verificar `if errorlevel 1` após o PyInstaller para interromper em caso de falha de empacotamento.

### 11.2. Velocidade na Nuvem (`OpenAICompatibleTranslator` e `providers.py`)
- **Diagnóstico nos logs reais:** `OpenAICompatibleTranslator` herdava `preferred_group_size = 1`, impedindo o `ChapterRunner` de agrupar capítulos/unidades pequenas e matando o paralelismo mesmo com `workers > 1`. Além disso, `gemini_flash` estava configurado com micro-lotes (`max_batch_chars=2800`, `max_batch_items=16`, `compact_format=false`, `workers=4`), disparando dezenas de requisições pequenas por livro e provocando rajadas de `HTTP 429` no tier gratuito. Em caso de esgotamento de retries `429`, havia risco de retorno silencioso do original sem falha explícita.
- **Soluções Implementadas:**
  - `OpenAICompatibleTranslator` passou a definir `preferred_group_size = max(max_batch_items * workers, max_batch_items)`, habilitando o paralelismo real dos workers dentro de cada grupo.
  - `ProviderProfile` ganhou o campo `reasoning_effort` (exposto também na `ProviderConfigDialog` em [native_app.py](native_app.py)), e `DEFAULT_PROFILES` foi recalibrado em [providers.py](providers.py):
    - `gemini_flash`: `workers=2`, `max_batch_chars=12000`, `max_batch_items=50`, `compact_format=True`, `reasoning_effort="none"`.
    - `groq`: `workers=2`, `max_batch_chars=6000`, `max_batch_items=30`, `compact_format=True`.
    - `openrouter`: `workers=3`, `max_batch_chars=10000`, `max_batch_items=40`, `compact_format=True`.
    - `ollama_local` / `lmstudio_local`: `workers=1`, `max_batch_chars=3200`, `max_batch_items=20`, `compact_format=True`.
  - `_post_with_retries` em [translator_engine.py](translator_engine.py) reutiliza conexões HTTP keep-alive via `requests.Session` (`_make_session` / `_http_post`), remove automaticamente `reasoning_effort` para sempre se a API devolver `HTTP 400`, realiza até 6 retentativas em `HTTP 429` respeitando `Retry-After` ou `retryDelay` do corpo JSON (`_parse_retry_delay`), falha rapidamente em `400/401/403/404`, realiza até 3 tentativas em `ConnectionError`/`Timeout`, registra aviso em `finish_reason="length"` e lança `RuntimeError` ao esgotar as 6 tentativas `429` em vez de gravar ou devolver o texto original em inglês.
  - Marcadores compactos `[[N]]` e streaming SSE (`_call_chat_stream`, com fallback automático para resposta JSON não-SSE quando necessário) passaram a ser conectados em `_translate_group_compact` quando há callback `on_segment`.

### 11.3. Velocidade Local (Ollama / LM Studio em GPU de 6 GB VRAM)
- **Diagnóstico:** Na RTX 3050 (6 GB VRAM), `num_ctx=4096` fixo em todas as chamadas e lotes sem agrupamento (`preferred_group_size` baixo) ou prompts XML extensos encareciam o *prefill* e causavam trocas/pressão de memória (com ocorrência de `HTTP 500` em picos). Modelos com raciocínio embutido (como `qwen3` / modelos `_is_thinking_model`) também desperdiçavam tokens pensando em cada lote de tradução.
- **Soluções Implementadas:**
  - `OllamaTranslator` e `LMStudioTranslator` agora utilizam `preferred_group_size=24`, keep-alive via `_http_post`, telemetria de tokens por segundo (TPS) e suporte a `compact_format` (ativado por padrão via `build_translator` para `ollama`/`lmstudio`).
  - `_estimate_num_ctx` em `OllamaTranslator` escala dinamicamente `num_ctx` em múltiplos de 512 entre **1536 e 4096** conforme o tamanho real do `system_prompt` e do lote, economizando VRAM em lotes curtos.
  - Envio automático de `think: False` para modelos thinking (`_is_thinking_model`) com fallback transparente caso o servidor retorne `HTTP 400`.
  - `_compose_system_prompt` e `_format_context_block` compartilhados eliminam XML redundante quando `compact=True`.

### 11.4. Correções Estruturais de Pipeline, Contexto, QA e Interface
- **Contexto deslizante vivo (`translator_engine.py`):** `_current_results` passa a ser atualizado incrementalmente dentro de `_on_batch_translated`, garantindo que lotes seguintes recebam as traduções reais no contexto em vez de `(ainda não traduzido)`, e fallback de tradução não grava rascunhos não traduzidos/não revisados no cache graças a `_skip_cache_cores`.
- **Híbrido paralelo (`HybridTranslator`):** sub-lotes revisores executam em paralelo conforme `reviewer.workers`/`max_batch_chars`/`max_batch_items`, com injeção de glossário filtrado por relevância e falha rápida em erro fatal no sub-lote 0.
- **Guard Google (`GoogleBatchTranslator`):** proteção contra `outer[0][2]` nulo em `_request_batchexecute`.
- **Aceleração de pré-processamento (`pdf_processor.py`, `epub_processor.py`, `pipeline.py`, `job_store.py`, `chapter_runner.py`):**
  - Nova função `extract_preview_snippet` (`extract_pdf_preview_snippet` / `extract_epub_preview_snippet`) permite gerar a prévia na UI sem extrair/rasterizar o livro inteiro.
  - `pdf_processor` evita `get_text`/`get_pixmap` em páginas fora de `chapter_range`; `epub_processor` usa `_get_epub_spine_zip_paths` e evita reescrita DOM em capítulos fora do intervalo selecionado.
  - `JobStore.init_units_batch` grava todas as unidades em uma única transação SQLite (`chapter_runner.run_units`).
- **Interface Nativa (`native_app.py`):**
  - `ProviderConfigDialog` passa a editar `max_batch_items`, `max_batch_chars`, `compact_format` e `reasoning_effort`.
  - Cache do hash do arquivo selecionado (`_get_selected_file_hash`), atualização ao vivo do Leitor via `reader_refresh_timer` (1s) com `blockSignals` e mapeamento correto de capítulo/ícone `"queued"`, exclusão seletiva no QA com `TranslationCache.delete_many(..., preserve_manual=True)` em O(N), botão/checkbox para contexto deslizante (`context_chk`) e proteção `try/except` também em `_open_glossary_dialog` e `_start_translation`.

---

## 12. Auditoria de Execução Real, Unificação de Provedores Locais e Fase 4 (Semântica de Capítulos)

### 12.1. Diagnósticos e Correções a Partir da Execução Real (`The Mirror Legacy Vol. 6`)
A auditoria do log e banco `%APPDATA%\TradutorNativo\` após tradução real de 51 capítulos (5.478 segmentos, zero vazamento de marcadores `[[N]]` / `<seg>`) revelou seis pontos estruturais corrigidos:
- **Reenvio repetido de `reasoning_effort` não suportado:** Adicionado cache em módulo (`_UNSUPPORTED_REASONING_MODELS` protegido por `_REASONING_LOCK` por par `(base_url, model)`) evitando um HTTP 400 extra a cada capítulo/instância quando o provedor não aceita `reasoning_effort`.
- **Bissecção desnecessária e segmentos multilinha no modo compacto:** Criados `_find_compact_markers`, `_parse_compact_response` (preserva blocos multilinha e `[[N]]\nTexto`) e `_finalize_compact_group` (quando pelo menos `max(2, len // 2)` marcadores são válidos, preserva os válidos e retraduz **apenas** os índices ausentes).
- **Nombres próprios/onomatopeias curtas sem cache:** Ajustado `_should_cache` para aceitar strings idênticas curtas (`len(src) <= 15` ou `len(src) <= 30 and len(src.split()) <= 3`, como `“Helian Wumeng.”` e `“Clang… clang… clang…”`), mantendo bloqueio para frases longas não traduzidas.
- **Robustez SSE (`_call_chat_stream`):** Passou a aceitar `data:` com ou sem espaço e registrar `finish_reason="length"` em respostas em streaming.
- **Ruído no log ao exportar parcial:** `BaseTranslator.translate_batch` passou a omitir logs quando `isinstance(self, CacheOnlyTranslator)`.
- **QA em livros parciais (`job_store.py` / `native_app.py`):** Adicionado `JobStore.get_segments_by_status(job_id, ("done",))` para o QA validar apenas capítulos realmente traduzidos sem acusar capítulos `skipped` como vazios.

### 12.2. Unificação dos Provedores Locais (`providers.py`, `translator_engine.py`, `native_app.py`)
- Consolidada a barra de status local em um único indicador (`lbl_local_ai_badge`) alimentado por `discover_local_servers()` em paralelo (`Ollama`, `LM Studio` e portas `/v1` `11434, 1234, 8080, 1337`).
- Seletor principal enxugado para 4 opções sem redundância: `google`, `openai_compat`, `local_llm` (unificando Ollama Local, LM Studio Local e servidores `/v1` locais com seletor rápido de modelo) e `hybrid`.
- `build_translator` roteia `local_llm` via `is_ollama_profile(profile)` para `OllamaTranslator` (mantendo `_estimate_num_ctx` dinâmico e `think: False`) ou para `OpenAICompatibleTranslator`.

### 12.3. Fase 4 — Classificação Semântica de Capítulos (`section_classifier.py`) e Melhorias de UX
- Novo módulo [section_classifier.py](section_classifier.py) com leitura de `<guide>`/`<manifest>` do OPF, TOC (`toc.ncx` e EPUB3 `nav.xhtml`), heurísticas de nome de arquivo/título/conteúdo e extração multilíngue de número de capítulo (árabe, romano e por extenso).
- [job_store.py](job_store.py) ganhou coluna `section_type` em `job_chapters`; [chapter_runner.py](chapter_runner.py) ganhou `is_unit_included(..., skip_non_narrative=...)`; [epub_processor.py](epub_processor.py) usa `classify_epub_section`; [pdf_processor.py](pdf_processor.py) enriquece páginas com Outline/Bookmarks (`doc.get_toc()`).
- Interface em [native_app.py](native_app.py): seletores semânticos `combo_range_start`/`combo_range_end`, checkbox persistente `chk_skip_non_narrative`, ícones semânticos no Leitor ao Vivo, exportação parcial assíncrona via `PartialExportWorker`, classificação de termos usando perfil ativo em `BookGlossaryDialog` e oferta de retradução ao salvar glossário alterado.

### 12.4. Suíte Smoke E2E (`smoke_test.py`)
- Criado [smoke_test.py](smoke_test.py) executando 14 pipelines offline completos (`EPUB` e `PDF` para `google`, `ollama`, `lmstudio`, `local_llm [ollama_local]`, `local_llm [lmstudio_local]`, `openai_compat` e `hybrid`) via `TranslationWorker.run()`.

### 12.5. Reparo Estrutural Automático de EPUBs Malformados (`epub_processor.py`)
- **Problema:** Webnovels exportados com XHTML sem `<head>` e sem `<body>` (ex.: `<html xml:lang="en"><title>...</title><h2>...</h2><p>...</p>`) e `toc.ncx` com `<navMap/>` vazio passavam em parsers HTML5 tolerantes, mas ao serem regravados em XML estrito ficavam com `<body>` ausente, impedindo leitores EPUB padrão de renderizarem o conteúdo.
- **Solução Implementada:**
  - `_ensure_valid_xhtml_structure(soup, is_xml_mode)` em [epub_processor.py](epub_processor.py) move tags de cabeçalho (`title`, `meta`, `link`, `style`, `base`) para `<head>` e o restante dos nós para `<body>` (aplicado inclusive em capítulos pulados fora de `chapter_range` quando estruturalmente quebrados).
  - `_repair_empty_ncx_from_nav` preenche `<navMap/>` vazios no `toc.ncx` extraindo os links ordenados do `nav.xhtml`.

### 12.6. Resiliência contra Erros Temporários de Servidor (`HTTP 500/502/503/504`)
- **Problema:** Quando a API da nuvem devolvia `HTTP 503` (sobrecarga temporária), o erro caía no fallback genérico e disparava bissecção recursiva (`50 → 25 → 12 → ...`), multiplicando requisições contra o servidor instável em vez de aguardar recuperação.
- **Solução Implementada ([translator_engine.py](translator_engine.py)):** `_post_with_retries` agora trata explicitamente `500/502/503/504` com até 5 retentativas e backoff exponencial (`5s → 10s → 20s → 40s → 45s`, ou `Retry-After`/`retryDelay`), fecha respostas descartadas (`resp.close()`) inclusive em retentativas e lança `RuntimeError` explícito ao esgotar, evitando bissecção desnecessária.

### 12.7. Identidade Visual, Repaginação Editorial Dark, Proteções UX e Integração com Calibre
- **Identidade Visual & Empacotamento ([assets/](assets/), [app_paths.py](app_paths.py), [build_exe.bat](build_exe.bat)):**
  - Adicionados [assets/logo.png](assets/logo.png) (256×256) e ícone Windows multi-resolução [assets/app_icon.ico](assets/app_icon.ico) (`16, 24, 32, 48, 64, 128, 256` px), resolvidos em desenvolvimento e PyInstaller via `get_asset_path()`.
  - Pasta padrão de saída no executável congelado (`sys.frozen`) direcionada para `~/Documents/TradutorNativo` quando disponível, evitando salvar resultados finais dentro de `AppData`.
- **Interface & Proteções UX ([native_app.py](native_app.py)):**
  - `DARK_STYLESHEET` repaginado para tema midnight editorial (`#0b1120` / `#131c31`), cabeçalho `#headerCard` com logo e badge `v2.0`, abas `QTabBar` estilizadas, scrollbars discretos e botões semânticos com gradientes suaves.
  - `_NoWheelEventFilter` / `install_no_wheel_filters()` impedem alterações acidentais por scroll do mouse em `QComboBox`, `QSpinBox` e `QDoubleSpinBox` fechados.
  - `sanitize_output_stem()` e `is_likely_already_translated()` limpam sufixos de repositórios externos (`Anna’s Archive`, hashes longos) e alertam antes de retraduzir arquivos `_traduzido` / `_parcial`.
- **Integração Direta com Calibre ([mobi_processor.py](mobi_processor.py), [native_app.py](native_app.py)):**
  - `find_calibredb()` e `add_book_to_calibre()` permitem enviar livros finalizados diretamente à biblioteca do Calibre via `CalibreAddWorker` e botão pós-tradução **"Enviar p/ Calibre"**, além do atalho **"Abrir Livro"**.

### 12.8. Glossário Automático Pré-Tradução, QA Cirúrgico e Filtros de Alta Sinalização
- **Glossário Automático Pré-Tradução ([book_analyzer.py](book_analyzer.py), [native_app.py](native_app.py)):**
  - `auto_generate_book_glossary()` analisa estatisticamente os nomes próprios e termos recorrentes antes de iniciar a tradução (quando marcado *"Gerar glossário automático antes de traduzir"* e o livro ainda não possui glossário salvo), classificando via IA em motores LLM ou mantendo nomes próprios em modo estatístico — evitando invalidação tardia do cache no meio ou fim do livro.
  - `_is_noisy_term()` e `GENERIC_COMMON_WORDS` removem substantivos/adjetivos genéricos em inglês (`Black`, `Hand`, `Mr`, `Madam`, `Death`, `Bag`) e marcas d'água de sites (`freewebnovel.com`, caracteres Unicode spoofados) para não poluir nem fragmentar as chaves de cache.
  - Adicionado `Glossary.from_text()` em [glossary.py](glossary.py) como alias de `parse_text()`.
- **QA Cirúrgico & Proteção de Capítulos ([native_app.py](native_app.py), [qa.py](qa.py), [job_store.py](job_store.py)):**
  - `QARetranslateWorker` substituiu a retradução completa no botão **"Retraduzir Problemáticos"**: remove apenas as chaves problemáticas do cache, envia à API exclusivamente os trechos defeituosos e reconstrói o livro final a partir do cache via `export_partial()`.
  - `qa.py` agora ignora onomatopeias repetidas (`Bang! Bang! Bang!`) e marcas d'água spoofadas na checagem de texto idêntico.
  - `JobStore.init_unit()` / `init_units_batch()` rebaixam capítulos `done` para `queued` automaticamente quando as `cache_key`s mudam após edição de glossário.

---

## Evolução v2.1 — Arquitetura Modular, Qualidade, Fila em Lote e Estimativa

- **Modularização retrocompatível (`engine/` e `ui/`):**
  - `engine/cache.py`: `TranslationCache` (com `close()`), `TranslationCancelled`, `_should_cache` e `_log_event` com rotação automática de `translator.log` em 5 MB (`.1`).
  - `engine/prompts.py`: composição de prompts, marcadores compactos `[[N]]`, pontuação colada e contexto deslizante.
  - `ui/theme.py`, `ui/workers.py`, `ui/dialogs.py`: tema escuro, workers assíncronos (`FetchModelsWorker`, `BookAnalysisWorker`, `AIClassifyWorker`, `EstimateWorker`, `TranslationWorker`, `QARetranslateWorker`) e diálogos (`ProviderConfigDialog`, `PreviewDialog`, `BookGlossaryDialog`, `QAInspectionDialog`), mantendo re-exportação completa em `native_app.py` e `translator_engine.py`.
- **Glossário `translate` com concordância de gênero PT-BR no Google Translate:**
  - `GoogleBatchTranslator` agora protege termos `translate`/`adapt` com tokens `⟦ZQY{idx}⟧` antes da tradução e ajusta artigos/contrações PT-BR (`o/a`, `do/da`, `no/na`, `ao/à`, `pelo/pela`, `um/uma`) conforme o campo `gender` (`m`/`f`).
- **Perfil `gemini_flash_lite` (Tier Gratuito):** adicionado em `providers.py` apontando para `gemini-3.5-flash-lite`.
- **Fila de Livros (Batch Queue) & Livros Recentes:**
  - `JobStore.list_recent_jobs()` alimenta o seletor de livros recentes com acesso direto ao Leitor ao Vivo.
  - Multi-seleção e drag-and-drop de vários livros para tradução sequencial com compartilhamento opcional do glossário da série.
- **Estimador de Tokens & Cache (`estimate_translation_workload`):** calcula previamente blocos em cache, blocos pendentes, caracteres, requisições estimadas e tokens de entrada/saída.
- **Inspeção Interativa de QA (`QAInspectionDialog`), Segurança e Paridade:**
  - Revisão visual e edição manual (`manual=1`) de segmentos sinalizados antes da retradução cirúrgica; validação de contagem de tags `<tN>`/`</tN>` e termos do glossário não traduzidos em `qa.py`.
  - Proteção contra Zip Slip em `epub_processor.py`, integração completa de MOBI/AZW3 (hash original, unidades, preview e análise), extração real de `<em>`/`<i>` em `book_analyzer.py`, cache de regex compilados em `glossary.py`, contexto no `HybridTranslator`, contabilização real de tokens, aviso de PDF escaneado e paridade completa de flags em `cli.py`.
