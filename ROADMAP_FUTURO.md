# Roadmap Futuro — Tradutor de Livros Nativo (`book_translator`)

Documento de arquitetura e especificações planejadas para próximas versões do aplicativo, com foco em **qualidade literária**, **controle terminológico prévio**, **visualização ao vivo durante a tradução**, **arquitetura agnóstica de provedores (Local/Nuvem)** e **responsividade máxima**.

## Visão Geral das Fases

| Fase | Itens | Por quê nessa ordem |
|---|---|---|
| **0 – Fundação** | §0.1 Job por livro, §0.2 Chave de cache por termos relevantes | Pré-requisito do Leitor ao Vivo, Exportação Parcial, Seletor de Intervalo e edição de glossário sem retraduzir tudo |
| **1 – Ganhos rápidos** | §3.1 `OpenAICompatibleProvider`, §4.4 Testar parágrafo, §4.1 Seletor de intervalo, §5 Google Aprimorado | Baixo custo, alto impacto imediato |
| **2 – Qualidade** | §1 Analisador prévio, §1.4 Glossário por série, §6.1 Contexto entre lotes, §6.2 QA automático | Maior salto de qualidade literária |
| **3 – UX ao vivo** | §2 Leitor ao Vivo, §2.2 Exportação parcial, §4.2 Streaming, §4.3 Buffer de UI | Depende da Fase 0 |
| **Adiado** | §3.3 Pool multi-motor | Mistura estilos entre capítulos e fragmenta o cache |

---

## 0. Fundação (pré-requisitos)

### 0.1 Job por livro com status por capítulo
**Problema atual:** `epub_processor.translate_epub` e `pdf_processor.translate_pdf` enviam **todos os blocos do livro em uma única chamada** `translator.translate_batch(...)`, deduplicados globalmente e sem vínculo com o capítulo. Não existe o estado "capítulo X pronto".

**Proposta:**
- Nova tabela no `cache.db`:
  ```sql
  CREATE TABLE job_segments (
      book_hash  TEXT,     -- sha256 do arquivo de entrada
      chapter    INTEGER,  -- índice do capítulo/página
      idx        INTEGER,  -- índice do bloco dentro do capítulo
      cache_key  TEXT,
      status     TEXT,     -- queued | translating | done | failed
      PRIMARY KEY (book_hash, chapter, idx)
  );
  ```
- Processar **capítulo a capítulo em ordem** (mantendo paralelismo de lotes dentro do capítulo).
- Benefícios: retomada após crash, Leitor ao Vivo, exportação parcial, intervalo de capítulos, progresso real por capítulo.

### 0.2 Chave de cache dependente apenas dos termos relevantes
**Problema atual:** `TranslationCache.make_key` inclui o **texto inteiro do glossário** no hash. Qualquer alteração no glossário invalida o cache do livro inteiro.

**Proposta:** incluir na chave apenas as entradas do glossário **que aparecem no segmento** (ordenadas). Alterar um termo invalida somente os parágrafos que o contêm.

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
