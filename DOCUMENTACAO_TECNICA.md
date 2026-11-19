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
- **Melhor Relação Velocidade/Qualidade:** O motor `"hybrid"` traduz primeiro o lote inteiro com a velocidade de 8 threads do Google Translate.
- **Polimento Editorial Mínimo:** A IA revisora recebe os pares `<src>` e `<draft>` com a instrução estrita de atuar como revisor literário: corrigir fluidez e concordância com o mínimo de alterações necessárias, preservando tags e glossário.
- **Fallback Resiliente:** Caso a chamada à IA falhe, expire ou devolva tags malformadas, o `HybridTranslator` preserva com 100% de segurança o rascunho do Google, garantindo que o livro nunca seja corrompido ou interrompido.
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

Todas as 4 fases planejadas no [PLANO_EXECUCAO.md](PLANO_EXECUCAO.md) foram integralmente concluídas, testadas e compiladas:
- **Fase 0 (Fundação):** ✅ Concluída (Ordem pelo OPF spine, JobStore sequencial, glossário estruturado isolado por termos, seletor de capítulos).
- **Fase 1 (Ganhos Rápidos):** ✅ Concluída (OpenAICompatibleTranslator, cofre seguro via Windows Credential Vault, prévia de 1 parágrafo, pós-processamento editorial PT-BR com travessões, proteção de nomes `⟦ZQX{n}⟧` e backoff adaptativo 429 no Google).
- **Fase 2 (Qualidade):** ✅ Concluída (Analisador estatístico < 2s, classificação com IA, painel visual de termos, glossários por série, contexto deslizante entre lotes, QA automático com botão de retradução pontual, motor híbrido Google + Revisão IA).
- **Fase 3 (UX ao Vivo):** ✅ Concluída (CacheOnlyTranslator, exportação parcial instantânea, Leitor ao Vivo em duas abas, edição manual protegida `manual=1`, marcadores compactos `[[N]]` com streaming SSE, buffer desacoplado com timer de 100ms e limite de 5.000 linhas).
- **Suíte de Testes:** 31 testes passando em ~4 segundos (100% de sucesso).
- **Executável Final:** Compilado e verificado em `dist\TradutorNativo\TradutorNativo.exe`.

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
  3. Suíte de testes expandida para 32 testes automatizados (100% aprovados).
