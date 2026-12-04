"""Code-aware identifier and natural-language tokenizer for BM25 retrieval."""

import re

_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_TOKEN_SPLIT_RE = re.compile(r"[A-Za-z0-9_]+")


def tokenize_code_text(text: str) -> list[str]:
    """Tokenize code and natural language preserving both exact identifiers and split subtokens.

    Example: 'OrderController.placeOrder' ->
    ['ordercontroller', 'order', 'controller', 'placeorder', 'place', 'order']
    """
    if not text:
        return []

    tokens: list[str] = []
    for raw in _TOKEN_SPLIT_RE.findall(text):
        lowered = raw.lower()
        tokens.append(lowered)

        # Split snake_case parts
        if "_" in raw:
            for part in raw.split("_"):
                if part:
                    p_low = part.lower()
                    if p_low != lowered:
                        tokens.append(p_low)
                    for camel_part in _CAMEL_BOUNDARY_RE.split(part):
                        cp = camel_part.lower()
                        if cp and cp != p_low and cp != lowered:
                            tokens.append(cp)
        else:
            for camel_part in _CAMEL_BOUNDARY_RE.split(raw):
                cp = camel_part.lower()
                if cp and cp != lowered:
                    tokens.append(cp)

    return tokens
