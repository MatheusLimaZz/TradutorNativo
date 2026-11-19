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

### 5.2. Testes Cobertos (17 testes ao todo):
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
16. `test_pdf_translation_preserves_graphics_and_accents`: Valida integridade vetorial e textual em PDF.
17. `test_restore_inline_tags_preserves_dropped_outer_anchor`: Valida preservação de tags inline HTML `<tN>`.
18. `test_openai_compatible_translator_and_profiles`: Valida payload OpenAI `/v1`, extração de `<seg id="N">`, retentativa automática em HTTP 429, cabeçalho de autenticação Bearer e preservação de ordem em execução multithread.
19. `test_translate_preview_does_not_cache`: Valida tradução isolada para prévia sem alterar contagem de registros do cache SQLite.
20. `test_editorial_postprocess`: Valida reticências tipográficas `…`, normalização de espaços, travessões de diálogo estilo PT-BR e condições de segurança negativas (não alterar citações internas, aspas desbalanceadas ou tags `<tN>`).
21. `test_google_protected_tokens_and_glossary`: Valida substituição de termos `keep` por tokens `⟦ZQX{idx}⟧`, restauração tolerante a espaços do Google, fallback automático de retradução quando token é perdido e pós-substituição de termos literais para estratégia `translate`.
22. `test_google_adaptive_backoff_429`: Valida detecção de 3 erros 429 consecutivos, redução automática de workers para 1 e aplicação de retardo exponencial.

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

## 7. Próximos Passos (Fase 2 e Fase 3)
Consultar a tabela de status no [PLANO_EXECUCAO.md](PLANO_EXECUCAO.md) para prosseguir:
- **T2.1:** Analisador estatístico prévio (`book_analyzer.py`) para extração rápida de termos e entidades (< 2s).
- **T2.2:** Classificação assistida por IA para os top 150 termos identificados.
- **T2.3:** Painel interativo de glossário no Qt (`QTableView` com filtros e ações em massa).
- **T2.4:** Exportação e importação de glossários de séries (`serie_<nome>.json`).
- **T2.5:** Injeção de contexto deslizante de 2 parágrafos para modelos de linguagem.
- **T2.6:** Módulo de QA automático pós-tradução (`qa.py`).
- **T2.7:** Modo híbrido (Rascunho rápido Google + Revisão e polimento por IA).
- **Fase 3:** Leitor ao Vivo durante a tradução (`job_segments`), edição rápida em tabela e exportação parcial instantânea (`CacheOnlyTranslator`).
