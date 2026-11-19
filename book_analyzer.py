"""Fast statistical book entity & terminology analyzer (< 2s scan, no AI required)."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import os
import re
from typing import Any, Optional

from job_store import compute_file_hash
from pipeline import list_book_units

ENGLISH_STOPWORDS = {
    "A", "About", "Above", "After", "Again", "Against", "All", "Am", "An", "And",
    "Any", "Are", "Aren't", "As", "At", "Be", "Because", "Been", "Before", "Being",
    "Below", "Between", "Both", "But", "By", "Can", "Can't", "Cannot", "Could",
    "Couldn't", "Did", "Didn't", "Do", "Does", "Doesn't", "Doing", "Don't", "Down",
    "During", "Each", "Few", "For", "From", "Further", "Had", "Hadn't", "Has",
    "Hasn't", "Have", "Haven't", "Having", "He", "He'd", "He'll", "He's", "Her",
    "Here", "Here's", "Hers", "Herself", "Him", "Himself", "His", "How", "How's",
    "I", "I'd", "I'll", "I'm", "I've", "If", "In", "Into", "Is", "Isn't", "It",
    "It's", "Its", "Itself", "Just", "Let's", "Me", "More", "Most", "Mustn't",
    "My", "Myself", "No", "Nor", "Not", "Now", "Of", "Off", "On", "Once", "Only",
    "Or", "Other", "Ought", "Our", "Ours", "Ourselves", "Out", "Over", "Own",
    "Same", "Shan't", "She", "She'd", "She'll", "She's", "Should", "Shouldn't",
    "So", "Some", "Such", "Than", "That", "That's", "The", "Their", "Theirs",
    "Them", "Themselves", "Then", "There", "There's", "These", "They", "They'd",
    "They'll", "They're", "They've", "This", "Those", "Through", "To", "Too",
    "Under", "Until", "Up", "Very", "Was", "Wasn't", "We", "We'd", "We'll",
    "We're", "We've", "Were", "Weren't", "What", "What's", "When", "When's",
    "Where", "Where's", "Which", "While", "Who", "Who's", "Whom", "Why", "Why's",
    "With", "Won't", "Would", "Wouldn't", "You", "You'd", "You'll", "You're",
    "You've", "Your", "Yours", "Yourself", "Yourselves",
}

SENTENCE_SPLIT_REGEX = re.compile(r"(?<=[.!?])\s+")
CAP_WORD_REGEX = re.compile(r"\b[A-Z][a-z]+(?:'[a-z]+)?\b")
EMPHASIS_REGEX = re.compile(r"<(?:em|i)[^>]*>(.*?)</(?:em|i)>", re.IGNORECASE)
SINGLE_QUOTE_REGEX = re.compile(r"['‘]([A-Za-z0-9\s]{2,40})['’]")


@dataclass
class TermOccurrence:
    term: str
    frequency: int
    category_hint: str = ""
    contexts: list[str] = field(default_factory=list)


@dataclass
class AnalysisResult:
    book_hash: str
    total_segments: int
    top_terms: list[TermOccurrence]


def _extract_raw_texts(file_path: str) -> list[str]:
    ext = os.path.splitext(file_path)[1].lower()
    texts: list[str] = []
    if ext == ".epub":
        try:
            import zipfile
            from bs4 import BeautifulSoup

            with zipfile.ZipFile(file_path, "r") as zf:
                for name in zf.namelist():
                    if name.lower().endswith((".xhtml", ".html", ".htm")):
                        data = zf.read(name).decode("utf-8", errors="replace")
                        soup = BeautifulSoup(data, "html.parser")
                        for tag in soup.find_all(
                            ["p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote"]
                        ):
                            txt = tag.get_text(" ", strip=True)
                            if txt:
                                texts.append(txt)
        except Exception:
            pass
    elif ext == ".pdf":
        try:
            import pymupdf as fitz

            doc = fitz.open(file_path)
            for page in doc:
                txt = page.get_text()
                for line in txt.split("\n\n"):
                    s = line.strip()
                    if s:
                        texts.append(s)
        except Exception:
            pass
    return texts


def analyze_book(
    file_path: str,
    top_limit: int = 300,
    max_contexts: int = 2,
) -> AnalysisResult:
    """Analyze a book to extract high-frequency capitalized entities, names and terms outside sentence beginnings."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Arquivo não encontrado: {file_path}")

    book_hash = compute_file_hash(file_path)
    all_texts = _extract_raw_texts(file_path)

    freq_counter: Counter[str] = Counter()
    term_contexts: dict[str, list[str]] = defaultdict(list)
    category_hints: dict[str, str] = {}

    for raw_text in all_texts:
        if not raw_text or not raw_text.strip():
            continue

        clean_text = raw_text.strip()

        # 1. Extract emphasized terms (HTML tags like <em>...</em>)
        for em in EMPHASIS_REGEX.findall(clean_text):
            em_clean = em.strip()
            if 2 <= len(em_clean) <= 40 and not em_clean.isnumeric():
                freq_counter[em_clean] += 2  # Boost emphasized terms
                category_hints[em_clean] = "emphasis"
                if len(term_contexts[em_clean]) < max_contexts:
                    term_contexts[em_clean].append(clean_text[:180])

        # 2. Extract terms inside single quotes '...'
        for q in SINGLE_QUOTE_REGEX.findall(clean_text):
            q_clean = q.strip()
            if 2 <= len(q_clean) <= 40 and not q_clean.isnumeric():
                freq_counter[q_clean] += 1
                if q_clean not in category_hints:
                    category_hints[q_clean] = "quoted"
                if len(term_contexts[q_clean]) < max_contexts:
                    term_contexts[q_clean].append(clean_text[:180])

        # 3. Strip inline tags for sentence/n-gram parsing
        text_without_tags = re.sub(r"<[^>]+>", " ", clean_text)
        sentences = SENTENCE_SPLIT_REGEX.split(text_without_tags)

        for sent in sentences:
            sent = sent.strip()
            if not sent:
                continue

            # Tokenize words
            words = re.findall(r"\b[A-Za-z0-9'-]+\b", sent)
            if len(words) < 2:
                continue

            # First word of sentence is ignored for capitalization candidates
            first_word = words[0]

            # Scan words from index 1 onwards
            i = 1
            while i < len(words):
                w = words[i]
                if w[0].isupper() and w not in ENGLISH_STOPWORDS and not w.isnumeric():
                    # Form n-grams of 1 to 4 consecutive capitalized words
                    ngram_words = [w]
                    j = i + 1
                    while j < min(len(words), i + 4) and words[j][0].isupper() and words[j] not in ENGLISH_STOPWORDS:
                        ngram_words.append(words[j])
                        j += 1

                    # Register longest n-gram
                    candidate = " ".join(ngram_words)
                    freq_counter[candidate] += 1
                    if candidate not in category_hints:
                        category_hints[candidate] = "person" if len(ngram_words) >= 2 else "term"
                    if len(term_contexts[candidate]) < max_contexts:
                        term_contexts[candidate].append(sent[:180])

                    # Also register individual multi-word parts if length > 1
                    if len(ngram_words) > 1:
                        for single_w in ngram_words:
                            if single_w not in ENGLISH_STOPWORDS:
                                freq_counter[single_w] += 1

                    i = j
                else:
                    i += 1

    # Filter out stopwords that might have slipped in
    cleaned_items: list[tuple[str, int]] = []
    for term, count in freq_counter.items():
        if term in ENGLISH_STOPWORDS or len(term) < 2:
            continue
        # Filter purely numeric or single character
        if term.isnumeric() or len(term.strip()) <= 1:
            continue
        cleaned_items.append((term, count))

    # Sort by frequency descending
    cleaned_items.sort(key=lambda x: x[1], reverse=True)
    top_slice = cleaned_items[:top_limit]

    results: list[TermOccurrence] = []
    for term, count in top_slice:
        hint = category_hints.get(term, "term")
        ctx = term_contexts.get(term, [])
        results.append(TermOccurrence(term=term, frequency=count, category_hint=hint, contexts=ctx))

    return AnalysisResult(
        book_hash=book_hash,
        total_segments=len(all_texts),
        top_terms=results,
    )


def classify_terms_with_llm(
    analysis_result: AnalysisResult,
    profile: Any,
    top_n: int = 150,
) -> list[Any]:
    """Classify top terms using an LLM provider profile."""
    terms_to_classify = analysis_result.top_terms[:top_n]
    if not terms_to_classify:
        return []

    import json
    from glossary import GlossaryEntry
    from translator_engine import OpenAICompatibleTranslator

    prompt_data = [
        {
            "term": t.term,
            "category_hint": t.category_hint,
            "contexts": t.contexts,
        }
        for t in terms_to_classify
    ]

    system_prompt = (
        "You are an expert literary translation assistant specializing in terminology and entity classification. "
        "Analyze the provided list of terms extracted from a book (including contexts) and return a JSON list of objects with the schema:\n"
        "[\n"
        '  {"source": "term name", "category": "person|place|technique|idiom|other", '
        '"strategy": "keep|translate|adapt", "target": "Portuguese translation or same as source if keep", "gender": "m|f|"}\n'
        "]\n"
        "Rules:\n"
        "- Proper names of people/characters should usually have strategy 'keep' (target == source).\n"
        "- Names of locations, magical techniques, martial arts, or organizations should usually have strategy 'translate' with natural PT-BR target.\n"
        "- Return ONLY valid raw JSON array. Do not include markdown code fences or conversational text."
    )

    user_prompt = json.dumps(prompt_data, ensure_ascii=False, indent=2)

    translator = OpenAICompatibleTranslator(
        base_url=profile.base_url,
        api_key=profile.get_api_key(),
        model=profile.model,
        temperature=0.1,
        timeout=180,
    )

    for attempt in range(2):
        try:
            raw = translator._call_chat(system_prompt, user_prompt)
            clean = raw.strip()
            if clean.startswith("```"):
                clean = re.sub(r"^```(?:json)?\s*", "", clean)
                clean = re.sub(r"\s*```$", "", clean)
            parsed = json.loads(clean)
            if isinstance(parsed, list):
                entries: list[GlossaryEntry] = []
                for item in parsed:
                    if isinstance(item, dict) and "source" in item:
                        src = str(item["source"]).strip()
                        tgt = str(item.get("target", src)).strip()
                        strat = str(item.get("strategy", "keep" if tgt == src else "translate")).strip()
                        cat = str(item.get("category", "")).strip()
                        gen = str(item.get("gender", "")).strip()
                        entries.append(
                            GlossaryEntry(
                                source=src,
                                target=tgt,
                                strategy=strat,
                                category=cat,
                                gender=gen,
                            )
                        )
                return entries
        except Exception:
            if attempt == 1:
                raise
    return []
