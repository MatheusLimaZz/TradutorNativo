"""Token format probe for Google Translate (diagnostic / standalone script).

Tests multiple placeholder candidates across diverse sentence structures to identify
which token style survives Google translation without alteration, stripping, or corruption.

Candidate tokens:
1. ⟦ZQX0⟧ (Unicode mathematical white square brackets) -> Winner
2. ZQX0Q (alphanumeric synthetic token)
3. [0] (simple bracket number)
4. __0__ (double underscore number)
"""

from __future__ import annotations

import re
import sys
import time

CANDIDATES = [
    ("⟦ZQX{n}⟧", r"⟦\s*ZQX{n}\s*⟧"),
    ("ZQX{n}Q", r"\bZQX{n}Q\b"),
    ("[{n}]", r"\[\s*{n}\s*\]"),
    ("__{n}__", r"__\s*{n}\s*__"),
]

PROBE_SENTENCES = [
    "Hello, my name is {token} and I live in Paris.",
    "{token} walked silently into the grand hall.",
    "Did you see {token} anywhere near the market?",
    "Neither {token} nor his brother could understand the problem.",
    "The secret artifact was guarded by {token}.",
    "Wait for {token}, then proceed immediately.",
    "According to {token}, the realm will collapse tomorrow.",
    "She whispered: '{token} is coming.'",
    "Where is {token}?",
    "{token}! Stop right there!",
    "It belongs to {token}.",
    "Both {token} and Mary decided to stay.",
    "From {token}'s perspective, this was futile.",
    "Why did {token} leave so early?",
    "In honor of {token}, they raised their glasses.",
    "Could {token} be the chosen one?",
    "Never underestimate {token} under pressure.",
    "The legendary warrior {token} drew his glowing sword.",
    "Is {token} truly capable of such magic?",
    "Finally, {token} smiled and nodded.",
]


def test_candidates():
    from translator_engine import GoogleBatchTranslator

    translator = GoogleBatchTranslator(source_lang="en", target_lang="pt")
    results = {}

    for template, pattern_template in CANDIDATES:
        sample_token = template.format(n="0")
        pattern = re.compile(pattern_template.format(n="0"), re.IGNORECASE)
        survived = 0
        total = len(PROBE_SENTENCES)
        print(f"\nProbing candidate: {sample_token} ...")

        for sent in PROBE_SENTENCES:
            src = sent.format(token=sample_token)
            try:
                translated = translator._request_google(src)
                if pattern.search(translated):
                    survived += 1
                else:
                    print(f"  Lost in: '{src}' -> '{translated}'")
                time.sleep(0.3)
            except Exception as e:
                print(f"  Error: {e}")
                time.sleep(1.0)

        rate = (survived / total) * 100
        results[sample_token] = (survived, total, rate)
        print(f"Result for {sample_token}: {survived}/{total} survived ({rate:.1f}%)")

    print("\n=== SUMMARY ===")
    for token, (surv, tot, rate) in results.items():
        print(f"{token}: {surv}/{tot} ({rate:.1f}%)")


if __name__ == "__main__":
    test_candidates()
