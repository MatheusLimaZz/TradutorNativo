# Plano de Execução — `book_translator`

> **Para o modelo executor:** este documento é autossuficiente. Siga as tarefas **na ordem**. Cada tarefa traz arquivos, passos, critérios de aceite e testes. Não pule a Fase 0: várias tarefas posteriores dependem dela.
> Documento de visão (o "porquê"): [ROADMAP_FUTURO.md](ROADMAP_FUTURO.md). Este arquivo é o "como".

---

## 0. Contexto do Projeto (leia antes de começar)

### Ambiente
- **SO:** Windows, shell PowerShell. Caminho do projeto contém acento (`João Matheus`) → sempre use aspas em caminhos.
- **Python:** use **somente** `.venv\Scripts\python.exe` (não existe `python` no PATH).
- **Testes:** `.venv\Scripts\python.exe test_pipeline.py` (unittest; **pytest não está instalado**). O PowerShell mostra o stderr do unittest como "erro" (`NativeCommandError`) mesmo quando passa: confira a linha final `OK`.
- **Build do executável:** `build_exe.bat` (PyInstaller `--onedir`, saída em `dist\TradutorNativo\`). O `.exe` empacotado armazena dados persistentes (`cache.db`, `providers.json`, `settings.json`, `translator.log`, `glossaries\`) em `%APPDATA%\TradutorNativo\` (via `app_paths.py`, com migração automática única da pasta legado) para evitar perda de cache em recompilações.
- **Git ativo:** Repositório versionado na branch `master` (commits locais por etapa).

### Arquitetura atual
| Arquivo | Papel |
|---|---|
| `native_app.py` | UI PySide6. `MainWindow`, `TranslationWorker(QThread)` chama `build_translator(...)` e `translate_book(...)`. Configuração montada em `_start_translation` (~linha 890). Seletor de motor em ~581, glossário (`QPlainTextEdit` livre) em ~635. |
| `pipeline.py` | `translate_book()` roteia por extensão para os processadores. |
| `epub_processor.py` | `translate_epub()`: extrai blocos de **todos** os `.xhtml` (ordem **alfabética**, não a do spine!) + rótulos NCX numa lista global, chama **uma única vez** `translator.translate_batch(all_texts)`, depois reescreve. Tags inline viram placeholders `<tN>…</tN>` / `<brN/>` (`protect_inline_tags` / `restore_inline_tags`). |
| `pdf_processor.py` | `translate_pdf()`: mesmo padrão (lista global → 1 chamada → redaction + `insert_htmlbox`). |
| `mobi_processor.py` | Converte MOBI/AZW3 → EPUB (Calibre ou lib `mobi`), chama `translate_epub`, converte de volta. |
| `translator_engine.py` | `TranslationCache` (SQLite WAL, tabela `translations(cache_key, source_text, translated_text, created_at)`), `BaseTranslator.translate_batch` (dedup + cache + `_translate_uncached`), `OllamaTranslator` (`/api/chat`, formato `<seg id="N">`), `LMStudioTranslator` (herda Ollama, usa `/v1/chat/completions`), `GoogleBatchTranslator` (batchexecute + gtx, delimitador `[[[987]]]`, 4 workers), `build_translator()`. |
| `test_pipeline.py` | 8 testes; `MockTranslator` determinístico; cria EPUB/PDF de exemplo. |

### Já corrigido (não refazer)
- `GoogleBatchTranslator._join_batchexecute_sentences`: espaço entre frases (flag `s[2] is True`).
- `fix_glued_punctuation()` e `normalize_quotes_like_source()` aplicados em `GoogleBatchTranslator.translate_batch` (também reparam entradas antigas do cache).

### Regras gerais para TODAS as tarefas
1. **Textos da UI em PT-BR.** Código/identificadores em inglês.
2. **Testes sem rede:** use `unittest.mock.patch` em `requests.post/get` ou `MockTranslator`. Nunca dependa do Google/Ollama reais em `test_pipeline.py`.
3. Ao final de cada tarefa: rodar a suíte inteira; tudo deve passar.
4. **Compatibilidade de cache:** nenhuma mudança pode tornar inútil o `cache.db` existente sem migração/fallback (ver T0.2).
5. Não introduza dependências pesadas. Novas deps permitidas: `keyring`. Qualquer outra → justificar no relatório final.
6. Ao concluir uma tarefa, marque-a como ✅ na seção "Status" no fim deste arquivo e, quando aplicável, no `ROADMAP_FUTURO.md`.
7. Se uma tarefa exigir decisão de produto não prevista aqui, **pare e pergunte ao usuário** em vez de inventar.
8. Não tente contornar bloqueios do Google (HTTP 429 / página "Sorry"/captcha). Apenas faça *backoff* e reporte.

---

## Preparação

### P.1 — Linha de base versionada
- `git init`, criar `.gitignore` (`.venv/`, `dist/`, `build/`, `__pycache__/`, `*.db`, `*.db-wal`, `*.db-shm`, `translator.log`, `outputs/`, `settings.json`, `providers.json`).
- Commit inicial "baseline". Faça **um commit por tarefa** concluída (`T0.1: ...`). Não faça push.
- **Aceite:** `git log` mostra o baseline; suíte passa.

---

## FASE 0 — Fundação

### T0.1 — Ordem de leitura do EPUB pelo *spine* do OPF
**Problema:** `content_files.sort()` usa ordem alfabética; `ch10` pode vir antes de `ch2`, e capítulos fora do spine (nav, capa) se misturam. A Fase 0 depende de "capítulo N" ter significado.

**Passos (`epub_processor.py`):**
1. Criar `_read_spine_order(temp_dir) -> list[str]`: ler `META-INF/container.xml` → caminho do OPF → `manifest` (id→href) + `spine/itemref` → lista de caminhos absolutos na ordem do spine.
2. Arquivos `.xhtml/.html` que não estão no spine vão **ao final** (ordem alfabética), para continuarem sendo traduzidos.
3. Fallback: se não houver OPF/spine válido, manter a ordem alfabética atual.
4. Expor cada capítulo com `chapter_index` (posição no spine) e `title` (primeiro `h1/h2/h3` ou nome do arquivo) — será usado pela Fase 0.3 e pelo Leitor.

**Testes:** EPUB de exemplo com spine `ch2, ch1` → os blocos de `ch2` devem vir primeiro em `all_texts` (verificar via `MockTranslator` que registra a ordem recebida).

---

### T0.2 — Glossário estruturado + chave de cache por termos relevantes
**Problema:** `TranslationCache.make_key` usa o **glossário inteiro** no hash; editar um termo invalida o livro todo.

**Passos:**
1. Novo módulo `glossary.py`:
   ```python
   @dataclass
   class GlossaryEntry:
       source: str            # "Golden Tang Gate"
       target: str            # "Portão Tang Dourado" (== source se manter original)
       strategy: str          # "keep" | "translate" | "adapt" | "auto"
       category: str = ""     # "person" | "place" | "technique" | "idiom" | ""
       gender: str = ""       # "m" | "f" | "" (gênero PT-BR do target)
       note: str = ""

   @dataclass
   class Glossary:
       entries: list[GlossaryEntry]
       global_rules: list[str]    # linhas livres que não são pares termo→tradução
       def relevant_for(self, text: str) -> list[GlossaryEntry]   # match case-insensitive, limite de palavra
       def to_prompt_block(self, entries) -> str
       def fingerprint_for(self, text: str) -> str                # hash estável de (global_rules + relevant_for(text))
       @classmethod
       def parse_text(cls, raw: str) -> "Glossary"                 # compatível com o campo de texto atual
       def to_json / from_json
   ```
   - `parse_text` aceita linhas `termo = tradução`, `termo -> tradução`, `termo → tradução`, `termo: tradução`; linhas `termo = termo` ou `termo = (manter)` → `strategy="keep"`. Demais linhas → `global_rules`.
   - `relevant_for` usa regex com `\b` e `re.escape`, ordenando por termo mais longo primeiro (evita "Li" casar dentro de "Li Ximing" duplicado — ambos podem entrar, tudo bem).
2. `BaseTranslator`: aceitar `glossary: str | Glossary`; internamente sempre `self.glossary_obj: Glossary`.
3. **Nova chave:** `make_key(engine, model, src, tgt, glossary_fingerprint, text)` onde `glossary_fingerprint = self.glossary_obj.fingerprint_for(core_text)`.
   - Se não há glossário, o fingerprint deve ser `""` → **a chave fica idêntica à atual** para quem não usa glossário (compatibilidade automática).
4. **Fallback legado:** em `translate_batch`, para chaves não encontradas, calcular também a chave legada (glossário inteiro, como hoje) e consultar; se achar, regravar com a chave nova (`set_many`). Remover esse fallback é tarefa futura, não agora.
5. Prompt de LLM: `_build_system_prompt` passa a receber os textos do lote e injeta **apenas** `glossary_obj.relevant_for(...)` do lote + `global_rules`.

**Aceite / testes:**
- Sem glossário: chave idêntica à anterior (teste comparando com `hashlib` manual do formato antigo).
- Glossário com 2 termos; alterar o termo B **não** muda a chave de segmentos que só contêm A.
- Entrada gravada com chave legada é encontrada e migrada.
- Prompt de um lote contém só os termos presentes no lote.

---

### T0.3 — Job por livro + processamento por capítulos em ordem
**Problema:** uma única chamada `translate_batch` com o livro inteiro → não há "capítulo pronto", nem progresso real, nem retomada visível.

**Passos:**
1. Novo módulo `job_store.py` usando o **mesmo** arquivo `cache.db` (conexão própria, WAL, lock):
   ```sql
   CREATE TABLE IF NOT EXISTS jobs (
       job_id TEXT PRIMARY KEY,          -- sha256(book_hash|engine|model|src|tgt)
       book_hash TEXT, input_path TEXT, output_path TEXT,
       engine TEXT, model TEXT, src_lang TEXT, tgt_lang TEXT,
       total_chapters INTEGER, status TEXT,            -- running|done|cancelled|failed
       created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMP
   );
   CREATE TABLE IF NOT EXISTS job_chapters (
       job_id TEXT, chapter INTEGER, title TEXT, kind TEXT,   -- kind: chapter|page|toc
       total_segments INTEGER, done_segments INTEGER, status TEXT,  -- queued|translating|done|failed|skipped
       PRIMARY KEY (job_id, chapter)
   );
   CREATE TABLE IF NOT EXISTS job_segments (
       job_id TEXT, chapter INTEGER, idx INTEGER,
       source_text TEXT, cache_key TEXT,
       PRIMARY KEY (job_id, chapter, idx)
   );
   ```
   `book_hash` = sha256 do arquivo de entrada (ler em blocos de 1 MB).
2. Novo módulo `chapter_runner.py` com a lógica comum (EPUB/PDF):
   ```python
   @dataclass
   class Unit:            # um capítulo (EPUB) ou página (PDF) ou TOC
       index: int; title: str; kind: str; texts: list[str]

   def run_units(units, translator, job, *, chapter_range=None,
                 progress_cb=None, chapter_done_cb=None, cancel_check=None) -> list[list[str]]
   ```
   - Processa unidades **em ordem**. Para não perder paralelismo do Google (capítulos curtos geram 1 lote só), **agrupa unidades consecutivas** até atingir `translator.preferred_group_size` segmentos (novo atributo: Google = 300, LLMs = 1 capítulo). Uma chamada `translate_batch` por grupo.
   - Após cada grupo: marca capítulos `done` no job, emite `chapter_done_cb(index)`.
   - Unidades fora de `chapter_range` → `skipped`, texto original devolvido.
   - Grava `job_segments` (source + cache_key) ao iniciar o job (necessário para o Leitor e exportação parcial).
   - Para obter `cache_key` de fora, expor `BaseTranslator.cache_key_for(text) -> str` (reutiliza `_split_outer_whitespace` + `_cache_key`).
3. Refatorar `translate_epub` e `translate_pdf` para: montar `units` → `run_units` → reescrever. **A saída final deve ser byte-a-byte equivalente em conteúdo** à atual para o `MockTranslator`.
   - TOC (NCX/nav) = última unidade, `kind="toc"`.
4. `pipeline.translate_book` ganha parâmetros opcionais `job_store=None`, `chapter_range=None`, `chapter_done_cb=None` e repassa. `None` → comportamento idêntico ao atual (testes existentes não mudam).
5. `TranslationWorker`: cria `JobStore`, novo sinal `chapter_done = Signal(int)`.

**Aceite / testes:**
- Os 8 testes antigos passam sem alteração.
- EPUB com 3 capítulos: `chapter_done_cb` chamado em ordem 0,1,2,(toc); `job_chapters` todos `done`.
- Cancelar no meio: capítulos concluídos ficam `done`, demais `queued`; rodar de novo usa cache (MockTranslator conta chamadas = 0 para os já feitos).
- Google com 20 capítulos de 10 blocos: `translate_batch` recebe grupos ≥ 300 segmentos (mock contando tamanhos).

---

### T0.4 — Seletor de intervalo de capítulos/páginas (UI)
**Passos:**
1. Ao selecionar um arquivo, em thread de fundo, listar unidades (`list_units(path)` em cada processador: EPUB → títulos do spine; PDF → "Página N"; MOBI → após conversão; aceitável mostrar "disponível após iniciar" para MOBI).
2. UI: rádio "Livro inteiro" / "Do capítulo [X] ao [Y]" (dois `QSpinBox` ou combos com títulos).
3. Passar `chapter_range` ao pipeline. Nome de saída: `Livro_traduzido_cap{X}-{Y}.epub` quando parcial.

**Aceite:** traduzir intervalo 2–3 de um EPUB de 4 capítulos → caps 1 e 4 permanecem no original; 2–3 traduzidos.

---

## FASE 1 — Ganhos rápidos

### T1.1 — `OpenAICompatibleTranslator` + perfis de provedor
**Passos:**
1. Em `translator_engine.py`, nova classe `OpenAICompatibleTranslator(BaseTranslator)`:
   - Parâmetros: `base_url` (normalizar para terminar em `/v1`), `api_key` (opcional → header `Authorization: Bearer`), `model`, `temperature=0.2`, `workers=1`, `max_batch_chars=2800`, `max_batch_items=16`, `timeout=180`, `cache_namespace`.
   - Reaproveitar o formato `<seg id="N">` e o fallback por segmento de `OllamaTranslator` (extrair para um mixin/funções comuns em vez de copiar).
   - Lotes em paralelo com `ThreadPoolExecutor(workers)` mantendo a ordem (igual ao Google).
   - `engine_name` = `cache_namespace` (ex.: `"ollama"`, `"lmstudio"`, `"openai:groq"`). **Os perfis embutidos de Ollama e LM Studio usam `"ollama"` e `"lmstudio"`** para reaproveitar o cache existente.
   - `list_models()` → `GET {v1}/models`.
   - Tratar HTTP 429 com *backoff* exponencial (respeitar `Retry-After` se presente).
2. Novo `providers.py`: carregar/salvar `providers.json` (ao lado de `settings.json`, usando `_BASE_RUNTIME_DIR`). Perfis embutidos: Ollama Local (`http://localhost:11434/v1`, workers 1), LM Studio (`http://localhost:1234/v1`, workers 1), Gemini Flash (`https://generativelanguage.googleapis.com/v1beta/openai`, workers 4), Groq (`https://api.groq.com/openai/v1`), OpenRouter (`https://openrouter.ai/api/v1`), Custom.
   - **API keys via `keyring`** (`service="TradutorNativo"`, `username=<nome do perfil>`), nunca no JSON. Adicionar `keyring` ao `requirements.txt` e `--hidden-import keyring.backends.Windows` no `build_exe.bat`.
3. `build_translator`: novo engine `"openai_compat"` recebendo um perfil. Manter `"ollama"`, `"lmstudio"`, `"google"` funcionando (podem internamente virar perfis).
4. UI: combo de perfis + botão "Editar perfis…" (diálogo com nome, URL, chave, modelo com botão "Buscar modelos", workers, temperatura). Manter o botão de *pull* do Ollama.
5. **Auto-descoberta local** no `StatusWorker`: testar `GET http://localhost:{11434,1234,8080,1337}/v1/models` com timeout 250 ms em paralelo; só considerar online se a resposta for JSON com `data`.

**Aceite / testes (mock de `requests`):** payload correto (model, messages, temperature, header Bearer quando há chave); parsing de `choices`; 429 → retry; ordem preservada com `workers=4`; cache do perfil "Ollama Local" acerta entradas gravadas pelo `OllamaTranslator` antigo (mesma chave).

---

### T1.2 — Botão "Testar 1 Parágrafo (Preview)"
- Pega o primeiro parágrafo com ≥ 200 caracteres do livro selecionado (usar `list_units`), traduz **sem gravar no cache** (`translator.translate_preview(text) -> (texto, ms, tokens_por_s | None)`), mostra em diálogo: original, tradução, latência, tokens/s (se a API retornar `usage`).
- Rodar em `QThread`; UI não pode travar.
- **Aceite:** com mock, diálogo mostra o resultado; cache continua com a mesma contagem.

---

### T1.3 — Pós-processamento editorial PT-BR (opcional, todos os motores)
Novo módulo `postprocess.py` com funções puras + checkbox na UI "Padrão editorial brasileiro (travessão em diálogos)" (desligado por padrão; salvar em `settings.json`).
1. `normalize_ellipsis`: `...` → `…` (não mexer em `....`+ ou dentro de placeholders).
2. `normalize_spaces`: espaços duplos → um; remover espaço antes de `, . ; : ! ? …` e depois de `“ (`.
3. `quotes_to_em_dash(paragraph)` — **só** quando o parágrafo **começa** com aspas de abertura (`“` ou `"`). Regras:
   - `“Fala.”` → `— Fala.`
   - `“Fala,” disse ele.` → `— Fala — disse ele.`
   - `“Fala,” disse ele. “Mais fala.”` → `— Fala — disse ele. — Mais fala.`
   - `“Fala?” perguntou ela.` → `— Fala? — perguntou ela.`
   - Parágrafo com aspas internas não iniciais (citação dentro de narração) → **não alterar**.
   - Se a contagem de aspas for ímpar ou houver placeholders `<tN>` dentro das aspas → **não alterar** (segurança).
4. Aplicar no `BaseTranslator.translate_batch` (após o cache, como o Google já faz), controlado por flag do translator, para que o cache guarde a versão crua.

**Testes:** tabela de casos acima + casos negativos.

---

### T1.4 — Google: glossário com nomes protegidos
1. Para entradas `strategy="keep"` presentes no lote: substituir por token antes de enviar e restaurar depois.
2. **Escolher o formato do token empiricamente** com um script em `scripts/probe_google_tokens.py` (fora da suíte de testes, rede real, poucos pedidos): candidatos `ZQX{n}Q`, `[{n}]`, `⟦{n}⟧`, `__{n}__`. Critério: sobreviver intacto em 20 frases variadas. Documentar o vencedor no código.
3. Restauração tolerante (regex aceitando espaços inseridos pelo Google). Se algum token não voltar → retraduzir aquele segmento sem proteção.
4. Entradas `strategy="translate"` no Google: **não** usar placeholder; aplicar substituição pós-tradução apenas quando o termo em inglês ainda aparecer literal na saída. Registrar no log.
5. A chave de cache já inclui o fingerprint relevante (T0.2).

**Testes (mock):** "Li Ximing nodded." com `Li Ximing=keep` → token enviado, nome restaurado; token perdido → fallback.

---

### T1.5 — Google: *backoff* adaptativo para 429
- Contador compartilhado de 429 (lock). Após 3 consecutivos: reduzir workers efetivos para 1 e dormir 10 s/20 s/40 s; após 5 min sem 429, voltar ao normal.
- Não tentar outros truques (proxies, user-agents rotativos, etc.).
- **Teste:** mock retornando 429 três vezes → verificar redução de concorrência e sleeps (patch em `time.sleep`).

---

## FASE 2 — Qualidade

### T2.1 — `book_analyzer.py` (varredura estatística, sem IA)
- `analyze_book(path) -> AnalysisResult` reutilizando `list_units`/extração dos processadores.
- Coleta: n-gramas (1–4) capitalizados **fora do início de frase**, com frequência; termos em `<em>/<i>` e entre aspas simples; top 300 por frequência; 2 frases de contexto por termo.
- Filtrar stopwords capitalizadas comuns (I, The, He, She, But, …) — lista embutida em inglês.
- Meta: < 2 s num livro de 1.000 páginas.
- **Testes:** EPUB sintético onde "Li Ximing" aparece 5× no meio de frase e "The" no início → "Li Ximing" detectado, "The" não.

### T2.2 — Classificação assistida por IA (opcional)
- `classify_terms(result, translator_profile) -> list[GlossaryEntry]`: envia top 150 termos + contextos em **um** prompt pedindo JSON (`source, category, strategy, target, gender`). Validar JSON; em erro, pedir de novo 1×; depois desistir com mensagem.
- Funciona com qualquer perfil da T1.1. Não disponível para Google (botão desabilitado com dica).

### T2.3 — Painel de decisão pré-tradução (UI)
- Nova janela/aba "Glossário do Livro": `QTableView` (Termo, Frequência, Categoria, Estratégia [combo], Tradução, Gênero, Nota). Botões: "Analisar livro", "Classificar com IA", "Aplicar estratégia a todos da categoria…".
- Persistir em `glossaries/<book_hash>.json`. O campo de texto antigo continua existindo como "regras globais" (vira `global_rules`).
- Ao iniciar tradução, o `Glossary` do livro é passado ao translator.

### T2.4 — Glossário por série
- Botões "Exportar glossário…" / "Importar glossário…" (JSON da T0.2). Importar faz *merge* (pergunta em conflito: manter atual / usar importado).

### T2.5 — Contexto entre lotes (LLMs)
- Em `OpenAICompatibleTranslator`, incluir no prompt um bloco "Contexto anterior (NÃO traduzir, apenas referência)" com os 2 segmentos-fonte anteriores ao primeiro do lote (e suas traduções, se já existirem no cache).
- Requer que o lote saiba sua vizinhança: `run_units` (T0.3) passa a lista ordenada; com dedup isso exige mapear o primeiro índice de cada core. Documentar a decisão.
- O contexto **não** entra na chave de cache (decisão consciente; documentar).
- Toggle na UI (ligado por padrão para LLMs).

### T2.6 — QA automático pós-tradução
- `qa.py`: `check_segment(src, dst) -> list[str]` com regras: idêntico ao original (len > 15), vazio, contagem de `<tN>`/`<brN/>` diferente, pontuação colada (`fix_glued_punctuation(dst) != dst`), razão de tamanho fora de [0,4; 2,5], termo `keep` do glossário ausente.
- Após o job: relatório no log + botão "Retraduzir problemáticos" (remove do cache só essas chaves e reprocessa os capítulos afetados).

### T2.7 — Modo híbrido "Google + Revisão por IA"
- Engine `"hybrid"`: `HybridTranslator(google, reviewer_profile)`.
  1. Google traduz o lote (usa o cache do Google normalmente).
  2. Revisor recebe pares `<seg id="N"><src>…</src><draft>…</draft></seg>` e devolve `<seg id="N">texto revisado</seg>`, com instrução de **corrigir fluidez, concordância e glossário, mexendo o mínimo**.
  3. Se a revisão falhar/perder segmentos → usar o rascunho do Google.
- Cache do resultado final com `engine_name="hybrid"`, `model_id="google+<modelo revisor>"`.
- Opção "revisar apenas capítulos X–Y" reaproveita o seletor da T0.4.

---

## FASE 3 — Experiência ao vivo

### T3.1 — `CacheOnlyTranslator` + Exportação parcial
- `CacheOnlyTranslator(base_translator)`: mesma chave/namespace do translator real; em *miss* devolve o original; nunca chama rede.
- `export_partial(job_id, output_path)`: roda o processador normal com `CacheOnlyTranslator` → gera `Livro_parcial_cap1-N.epub/pdf` **sem interromper** o worker (conexão SQLite própria; WAL permite leitura concorrente).
- Botão "Gerar Arquivo Parcial Agora" habilitado durante a tradução.
- **Teste:** traduzir 2 de 4 capítulos (cancelando), exportar parcial → caps 1–2 traduzidos, 3–4 originais; nenhuma chamada ao `_translate_uncached`.

### T3.2 — Aba "Ler Agora" (Leitor ao Vivo)
- Lista lateral alimentada por `job_chapters` (🟢 done · 🟡 translating · ⚪ queued · 🔴 failed · ⏭ skipped), atualizada por sinal `chapter_done` + refresh por `QTimer` (1 s).
- Painel direito: `QTextBrowser`; modos **Leitura** (só tradução) e **Comparação** (tabela 2 colunas, original | tradução), montados a partir de `job_segments` + `cache.get_many`.
- Rodar a montagem em thread se o capítulo tiver > 500 segmentos.

### T3.3 — Edição rápida
- No modo Comparação, duplo clique numa célula da tradução → editor; salvar grava no cache com a mesma chave e marca `manual=1` (nova coluna em `translations`, migração `ALTER TABLE ... ADD COLUMN manual INTEGER DEFAULT 0` protegida por checagem `PRAGMA table_info`).
- `set_many` **não sobrescreve** linhas com `manual=1` (usar `INSERT ... ON CONFLICT(cache_key) DO UPDATE ... WHERE manual = 0`).
- Botão "Corrigir termo no glossário": abre o glossário (T2.3) com o termo; ao salvar, apenas segmentos contendo o termo ficam pendentes (consequência natural da T0.2) → oferecer "Retraduzir capítulos afetados".

### T3.4 — Marcadores compactos `[[N]]` + streaming (LLMs)
- Atrás de uma opção em cada perfil ("Formato compacto"), padrão desligado até validar.
- Formato: linhas `[[N]] texto`. Antes de usar, verificar que nenhum texto do lote contém `[[` (senão, usar `<seg>` naquele lote).
- Validação: contagem de marcadores = tamanho do lote, ids únicos e em ordem; senão dividir o lote ao meio e refazer (recursivo até 1 segmento → `_translate_single`).
- `stream: true` (SSE do `/v1/chat/completions`): parser incremental; a cada `[[N+1]]` recebido, o segmento N está completo → callback `on_segment(idx, text)` → alimenta progresso, tokens/s e Leitor.
- **Testes:** mock de stream SSE em pedaços quebrados no meio do marcador; marcador perdido → divisão do lote.

### T3.5 — Buffer de UI
- Sinais de progresso/log do worker vão para uma `collections.deque`; `QTimer` de 100 ms drena e atualiza barra, log (`appendPlainText` em bloco) e Leitor. Limitar log a 5.000 linhas.

---

## FASE 4 — Detecção Semântica de Capítulos e Elementos do Ebook

### T4.1 — Classificador Semântico de Seções (`section_classifier.py` / `epub_processor.py`)
- Identificar automaticamente os papéis e categorias de cada arquivo/unidade do livro:
  - **Pré-textuais:** `cover` (Capa), `titlepage` (Folha de Rosto), `copyright` (Ficha Catalográfica), `dedication` (Dedicatória), `toc` (Sumário / Índice).
  - **Corpo Narrativo:** `prologue` (Prólogo), `chapter` (Capítulo numerado/nomeado), `epilogue` (Epílogo).
  - **Pós-textuais:** `appendix` (Apêndice), `afterword` (Posfácio), `notes` (Notas), `acknowledgements` (Agradecimentos), `about-author` (Sobre o Autor).
- Heurísticas combinadas:
  1. Metadados do OPF (`<guide><reference type="...">`, manifest `properties="cover-image"`, `properties="nav"`).
  2. Nomes de arquivo padronizados (`cover.xhtml`, `title.xhtml`, `toc.xhtml`, `nav.xhtml`).
  3. Varredura dos primeiros cabeçalhos (`<h1>`–`<h3>`), classes CSS semânticas e texto inicial (ex.: *"All rights reserved"*, *"ISBN"*).

### T4.2 — Extrator do Número e Título Real do Capítulo
- Em vez de atribuir números ordinais cegos a partir do arquivo 1 (onde a Capa virava "Capítulo 1" e o primeiro capítulo virava "Capítulo 7"):
  - Extrair o número real do capítulo via regex em cabeçalhos: `(?:Chapter|Capítulo|Capitulo|Ch\.)\s+(\d+|[IVXLCDM]+|[A-Za-z\-]+)`.
  - Cruzar com itens do `toc.ncx` / `nav.xhtml` para obter o título real (ex.: `"Capítulo 1 — O Despertar"`).
  - Seções pré-textuais e pós-textuais recebem identificador e rótulo explícito sem número de capítulo falso (ex.: `[Capa]`, `[Sumário]`, `[Prólogo]`).

### T4.3 — Seletor de Intervalo Inteligente na Interface (`native_app.py`)
- Substituir o seletor ordinal cego (`Do capítulo 1 ao 52`) por um seletor amigável e semântico:
  - Exibe no combo / spinbox o número narrativo real: ex. `De: Cap. 1 (O Começo) até: Cap. 40 (O Fim)`.
  - Opção checkbox: `[x] Pular elementos não narrativos (Capa, Ficha Técnica, Sumário)` — ativada por padrão para economizar tempo e tokens.
  - Para PDF: manter seleção por páginas físicas, mas permitindo seleção por seção/capítulo se o PDF contiver Outline/Bookmarks estruturados.

### T4.4 — Exibição Semântica no Leitor ao Vivo e Relatórios
- Na aba "Ler Agora", a lista lateral de capítulos exibe ícones e nomes claros:
  - `📘 Capa`
  - `📑 Sumário`
  - `🟢 Prólogo`
  - `🟢 Cap. 1 — O Começo`
  - `🟢 Cap. 2 — A Jornada`
  - `⚪ Cap. 3 — A Batalha`
- Na exportação parcial e nos logs, referenciar sempre pelo nome e número real do capítulo em vez do índice interno do spine.

---

## Adiado (não executar)
- **Pool multi-motor:** mistura estilos entre capítulos e fragmenta o cache. Só reavaliar se o usuário pedir explicitamente.

---

## Entrega e verificação por fase
Ao final de **cada fase**:
1. Suíte completa passando.
2. Teste manual: abrir o app (`.venv\Scripts\python.exe native_app.py`), traduzir o EPUB de exemplo da suíte e um livro real curto com Google; para fases com LLM, usar Ollama se disponível (senão, registrar que não foi testado manualmente).
3. Rodar `build_exe.bat` e confirmar que o `.exe` abre.
4. Atualizar "Status" abaixo e o `ROADMAP_FUTURO.md`.
5. Relatório curto ao usuário: o que mudou, o que não foi possível testar, decisões tomadas.

---

## Status
| Tarefa | Status |
|---|---|
| P.1 Git baseline | ✅ |
| T0.1 Ordem pelo spine | ✅ |
| T0.2 Glossário estruturado + chave relevante | ✅ |
| T0.3 Job por livro + capítulos em ordem | ✅ |
| T0.4 Seletor de intervalo | ✅ |
| T1.1 OpenAICompatibleTranslator + perfis | ✅ |
| T1.2 Testar 1 parágrafo | ✅ |
| T1.3 Pós-processamento editorial | ✅ |
| T1.4 Google: nomes protegidos | ✅ |
| T1.5 Google: backoff 429 | ✅ |
| T2.1 book_analyzer | ✅ |
| T2.2 Classificação por IA | ✅ |
| T2.3 Painel de glossário | ✅ |
| T2.4 Glossário por série | ✅ |
| T2.5 Contexto entre lotes | ✅ |
| T2.6 QA automático | ✅ |
| T2.7 Híbrido Google + IA | ✅ |
| T3.1 CacheOnly + exportação parcial | ✅ |
| T3.2 Leitor ao Vivo | ✅ |
| T3.3 Edição rápida | ✅ |
| T3.4 `[[N]]` + streaming | ✅ |
| T3.5 Buffer de UI | ✅ |
| T4.1 Classificador semântico de seções (Capa, Sumário, Capítulo) | ✅ |
| T4.2 Extrator do número e título real de capítulo | ✅ |
| T4.3 Seletor semântico de intervalo | ✅ |
| T4.4 Exibição semântica no Leitor ao Vivo | ✅ |
| ✅ (já feito) Espaço após pontuação e aspas no Google | ✅ |
