# Roadmap Futuro — Tradutor de Livros Nativo (`book_translator`)

Documento de arquitetura e especificações planejadas para próximas versões do aplicativo, com foco em **qualidade literária**, **controle terminológico prévio**, **visualização ao vivo durante a tradução**, **arquitetura agnóstica de provedores (Local/Nuvem)** e **responsividade máxima**.

## Visão Geral das Fases

| Fase | Itens | Status | Por quê nessa ordem |
|---|---|---|---|
| **0 – Fundação** | §0.1 Job por livro, §0.2 Chave de cache por termos relevantes | ✅ Concluído | Pré-requisito do Leitor ao Vivo, Exportação Parcial, Seletor de Intervalo e edição de glossário sem retraduzir tudo |
| **1 – Ganhos rápidos** | §3.1 `OpenAICompatibleProvider`, §4.4 Testar parágrafo, §4.1 Seletor de intervalo, §5 Google Aprimorado | ✅ Concluído | Baixo custo, alto impacto imediato |
| **2 – Qualidade** | §1 Analisador prévio, §1.4 Glossário por série, §6.1 Contexto entre lotes, §6.2 QA automático, §5.5 Híbrido | ✅ Concluído | Maior salto de qualidade literária |
| **3 – UX ao vivo** | §2 Leitor ao Vivo, §2.2 Exportação parcial, §4.2 Streaming, §4.3 Buffer de UI | ✅ Concluído | Depende da Fase 0 |
| **4 – Semântica de Capítulos** | §7 Classificação de seções (Capa, Sumário), número real do capítulo, filtro pré-textual | ✅ Concluído | Evita traduzir capa/sumário por engano e elimina números ordinais cegos |
| **Adiado** | §3.3 Pool multi-motor | ⏸ Adiado | Mistura estilos entre capítulos e fragmenta o cache |

---

## 0. Fundação (pré-requisitos) — ✅ CONCLUÍDO

### 0.1 Job por livro com status por capítulo (✅ CONCLUÍDO)
**Problema resolvido:** `epub_processor.translate_epub` e `pdf_processor.translate_pdf` agora dividem a obra em unidades sequenciais (`Unit`) processadas via `chapter_runner.py` e registradas no `job_store.py` (`jobs`, `job_chapters`, `job_segments`).
- Processa **capítulo a capítulo em ordem**, respeitando `preferred_group_size` (Google agrupa 300 segmentos, LLMs 1 capítulo).
- Suporta retomada, seletor de intervalo de capítulos/páginas e callbacks de conclusão por capítulo.

### 0.2 Chave de cache dependente apenas dos termos relevantes (✅ CONCLUÍDO)
**Problema resolvido:** Implementado `glossary.py` com `Glossary` e `GlossaryEntry`. O fingerprint da chave de cache agora inclui apenas os termos presentes no segmento e regras globais. Alterações em termos não relacionados mantêm o cache intacto. Inclui fallback de migração automática para chaves legadas.

---

## 1. Analisador Prévio de Vocabulário, Nomes, Lugares e Expressões (*Pre-Translation Analyzer*)

### Objetivo
Antes de gastar tempo ou tokens traduzindo um livro inteiro, fazer uma varredura rápida para extrair entidades recorrentes, nomes próprios, termos do universo da obra e ditados/expressões locais — permitindo definir previamente como o motor deve tratá-los.

### Como funciona na prática
1. **Varredura Estatística Instantânea (custo zero de IA, < 1 segundo):**
   - Ao abrir um `.epub`, `.pdf` ou `.mobi`, um módulo `book_analyzer.py` lê todos os blocos e coleta:
     - **Nomes e Entidades Capitalizadas (N-gramas):** sequências de palavras com inicial maiúscula fora do início da frase e sua frequência (ex.: *Li Ximing*, *Golden Tang Gate*, *Dharma Artifact*, *Bright Yang*).
     - **Termos entre aspas ou itálico (`<em>`, `‘...’`, `“...”`):** costumam indicar conceitos-chave, técnicas, títulos ou ditados.
     - **Expressões / provérbios recorrentes** e **gênero/tom estimado**.
2. **Classificação Assistida (Opcional, baixo custo de tokens):**
   - Envia apenas os **Top 150 termos** + 2–3 trechos de contexto para a IA classificar em:
     - **Pessoas / Personagens** (manter original).
     - **Lugares / Seitas / Organizações** (traduzir ou híbrido).
     - **Técnicas, Cultivo, Itens & Conceitos** (glossário padronizado).
     - **Ditados / Expressões Idiomáticas** (literal, adaptar para PT-BR, ou manter).
   - Para termos traduzidos, registrar também o **gênero gramatical** em PT-BR (ex.: *Portão* m., *Seita* f.) — necessário para o Google (ver §5.3).
3. **Painel de Decisão Pré-Tradução (Tabela Interativa no Qt 6):**
   - Estratégias: `Manter Original`, `Traduzir Sentido`, `Adaptar Ditado p/ PT-BR`, `Modo Automático da IA`.
   - **Aplicação:**
     - **Motores de IA:** injetar no *system prompt* **apenas os termos presentes no lote** (economiza tokens e combina com §0.2).
     - **Google Translate:** ver §5.3.
4. **Glossário por Série (novo):**
   - Exportar/importar o glossário como `serie_<nome>.json` para reutilizar entre volumes (ex.: *The Mirror Legacy* Vol. 6 → Vol. 7). Custo baixíssimo, ganho enorme de consistência.

---

## 2. Leitor e Visualizador ao Vivo Durante a Tradução (*Live Reader & Partial Export*)

> Depende da Fase 0 (§0.1).

### Objetivo
Inspecionar a qualidade e começar a ler **enquanto a tradução ainda está em andamento**.

### Recursos planejados
1. **Visualizador Integrado no App Qt 6 (Aba "Ler Agora"):**
   - Lista lateral de capítulos com status: 🟢 Traduzido · 🟡 Traduzindo · ⚪ Na fila · 🔴 Falhou.
   - **Modo Leitura** e **Modo Comparação** (Original ↔ Traduzido, parágrafo a parágrafo).
   - **Edição Rápida:** corrigir um parágrafo grava no `cache.db`; corrigir um termo atualiza o glossário e invalida **apenas** os segmentos afetados (§0.2).
2. **Exportação Parcial Instantânea (Botão "Gerar Arquivo Parcial Agora"):**
   - Sem interromper a fila, gera `Livro_parcial_cap1-35.epub` com os capítulos concluídos (os demais mantidos no original ou omitidos).

---

## 3. Arquitetura Agnóstica de Provedores (Local e Nuvem via Padrão OpenAI `/v1`)

### Componentes
1. **`OpenAICompatibleProvider` (Conector Universal `/v1`):**
   - Substitui `OllamaTranslator` e `LMStudioTranslator` (ambos já expõem `/v1`).
   - Perfis em `providers.json`: nome, Base URL, modelo (via `GET {Base URL}/models`), *workers*, tamanho de lote, temperatura.
   - **API Keys fora do JSON:** armazenar no Cofre de Credenciais do Windows via `keyring`.
   - Perfis sugeridos: `Ollama Local`, `LM Studio`, `Gemini Flash (free tier)`, `Groq`, `OpenRouter`, `DeepSeek`, `Custom`.
2. **Auto-Descoberta Local:** ping assíncrono (< 250 ms) em `11434`, `1234`, `8080`, `1337`, validando com `GET /v1/models` (a porta 8080 é usada por muitos outros serviços).
3. **Modo Cooperativo (Pool Multi-Motor) — ADIADO:**
   - Modelos diferentes produzem estilos diferentes → livro com tom inconsistente; o cache também se fragmenta (a chave inclui engine/modelo). Reavaliar só se houver demanda real.
4. **`FastWebProvider` (Sem Chave / Gratuito):** mantém o Google Translate (ver §5).

---

## 4. Velocidade, Economia de Tokens e Responsividade

1. **Seletor de Intervalo de Capítulos/Páginas:** "Livro inteiro" ou "Do capítulo X ao Y" (depende de §0.1).
2. **Streaming (`stream: true`) + Marcadores Compactos (`[[N]]`):**
   - Economia estimada de ~150k–200k tokens em livros longos.
   - **Riscos a tratar:**
     - Modelos locais pequenos perdem/fundem marcadores curtos com mais frequência → validar contagem de marcadores por lote e, em caso de falha, refazer o lote dividido ao meio (como já ocorre no Google).
     - Garantir que `[[N]]` não colida com os placeholders de tags inline (`<tN>`, `<brN/>`) do `epub_processor`.
3. **Buffer de UI (`QTimer` a 100 ms):** fila em memória drenada a 10 FPS para não travar a janela.
4. **Botão "Testar 1 Parágrafo (Preview)":** mostra resultado, latência (`ms`) e `tokens/s`.

---

## 5. Modo Google Aprimorado (gratuito, sem IA)

> O Google Translate é um tradutor neural **frase a frase**: não enxerga o capítulo, não mantém estilo nem gênero de personagens entre frases. Dá para eliminar os defeitos mecânicos e aproximar bastante, mas não igualar uma IA literária. Para isso, ver §5.5.

1. **✅ Espaço após pontuação (CORRIGIDO):**
   - Causa: o endpoint `batchexecute` devolve cada frase **sem o espaço final** e sinaliza com uma flag (`s[2] == True`) que havia espaço antes; o código fazia `"".join(...)`, gerando `decisão.Os três...`.
   - Correção: `_join_batchexecute_sentences` respeita a flag + pós-processamento `fix_glued_punctuation` (também repara traduções antigas já salvas no cache, sem retraduzir).
2. **✅ Aspas consistentes (CORRIGIDO):** o Google alternava `“...”` e `"..."` no mesmo parágrafo. `normalize_quotes_like_source` padroniza conforme o original.
3. **Glossário via placeholders:**
   - Seguro para **nomes que ficam no original** (personagens): proteger antes, restaurar depois.
   - Para termos **traduzidos**, o placeholder esconde o gênero gramatical (`o ⟦1⟧` vs `a ⟦1⟧`). Alternativa: substituir o termo em inglês por um **substantivo PT-BR de mesmo gênero** como âncora, ou corrigir artigos no pós-processamento usando o gênero registrado no §1.
4. **Pós-processamento editorial PT-BR (opcional):**
   - Converter diálogos entre aspas para **travessão** (padrão editorial brasileiro).
   - Normalizar reticências (`...` → `…`), espaços duplos e espaço antes de pontuação.
5. **Modo Híbrido "Google + Revisão por IA" (pós-edição):**
   - Google gera o rascunho em segundos; uma IA (local ou Gemini Flash) **apenas revisa** fluidez, concordância e glossário.
   - Modelos locais pequenos (7B) costumam pós-editar melhor do que traduzir do zero; a revisão pode ser aplicada só aos capítulos que o usuário escolher.
6. **Observação de robustez:** o fallback `gtx` (`translate.googleapis.com`) passou a responder **HTTP 429** neste ambiente; o `batchexecute` segue funcionando. Considerar reduzir `MAX_WORKERS` ou adicionar *backoff* adaptativo quando houver 429 seguidos.

---

## 6. Qualidade de Tradução (novos)

1. **Contexto entre lotes:** enviar os 1–2 parágrafos anteriores como contexto **somente leitura** no prompt da IA. Melhora muito gênero, pronomes e continuidade de diálogos.
2. **QA automático pós-tradução:** detectar segmentos idênticos ao original, vazios, com marcadores/tags perdidos ou com pontuação colada, e oferecer **"Retraduzir apenas os problemáticos"**.

---

## 7. Detecção Semântica de Capítulos e Elementos do Ebook (✅ CONCLUÍDO)

### 7.1. O Problema da Numeração Ordinal Cega
- Atualmente, tanto no seletor de intervalo quanto no leitor ao vivo, as unidades são numeradas simplesmente pela ordem do arquivo no spine do EPUB (1, 2, 3... até o total).
- Porém, em praticamente todos os ebooks comerciais:
  - O arquivo 1 é a **Capa** (`cover.xhtml`).
  - O arquivo 2 é a **Folha de Rosto** (`titlepage.xhtml`).
  - O arquivo 3 é a **Ficha Catalográfica / Copyright**.
  - O arquivo 4 é a **Dedicatória**.
  - O arquivo 5 é o **Sumário** (`toc.xhtml`).
  - O arquivo 6 é o **Prólogo**.
  - Somente no arquivo 7 começa o verdadeiro **Capítulo 1**.
- Isso causa dois grandes problemas:
  1. O usuário que escolhe traduzir "do capítulo 1 ao 10" acaba traduzindo capa, direitos autorais e sumário, e para no capítulo 4 real.
  2. Para traduzir a partir do capítulo 20, o usuário precisa adivinhar qual o número interno do arquivo correspondente.

### 7.2. Por que "Por Capítulos" é superior a "Por Páginas" em Ebooks
- **EPUB e MOBI são formatos de texto fluido (*reflowable*):** não possuem páginas físicas fixas. O número de páginas muda conforme a tela, o tamanho da fonte e as margens do leitor. Traduzir um EPUB por páginas exigiria uma paginação artificial e arbitrária que quebra parágrafos e perde a coerência semântica.
- **A unidade natural é o Capítulo / Seção.**
- **Para PDF:** Como o PDF possui páginas fixas, mantém-se a seleção por páginas físicas, mas adiciona-se suporte a navegação por Bookmarks/Outline quando disponíveis.

### 7.3. Especificação da Solução
1. **Classificação Automática de Seções (`section_classifier.py`):**
   - **Pré-textuais:** `cover`, `titlepage`, `copyright`, `dedication`, `toc`.
   - **Corpo Narrativo:** `prologue`, `chapter` (numerado ou nomeado), `epilogue`.
   - **Pós-textuais:** `appendix`, `afterword`, `notes`, `acknowledgements`, `about-author`.
2. **Extração do Número e Nome Real:**
   - Analisar cabeçalhos `<h1>` a `<h3>` e títulos do `toc.ncx` / `nav.xhtml` usando regex multilíngue (`Chapter\s+(\d+|[IVXLCDM]+|[A-Za-z\-]+)` / `Capítulo\s+...`).
3. **Interface Inteligente no Seletor de Intervalo:**
   - Checkbox: `[x] Pular elementos não narrativos (Capa, Ficha Técnica, Sumário)` (ativado por padrão).
   - Dropdown / seletor semântico: `De: Cap. 1 — O Início   Até: Cap. 35 — O Confronto`.
4. **Visualização no Leitor ao Vivo:**
   - Lista lateral com ícones semânticos: `📘 Capa`, `📑 Sumário`, `🟢 Prólogo`, `🟢 Cap. 1 — O Início`, etc.
