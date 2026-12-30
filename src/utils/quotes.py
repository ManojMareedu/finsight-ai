"""Does a quote really stand in a text?"""

import re


def quote_in_text(quote: str, texts: list[str]) -> bool:
    """True if 8 words in a row of the quote stand in one of the texts. The risk prompt
    asks for 8 to 15 copied words, optionally after a section name."""
    words = re.findall(r"[a-z0-9]+", quote.lower())
    plain = [" " + " ".join(re.findall(r"[a-z0-9]+", t.lower())) + " " for t in texts]
    runs = (" " + " ".join(words[i : i + 8]) + " " for i in range(len(words) - 7))
    return any(run in text for run in runs for text in plain)
