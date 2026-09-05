"""Surface form -> canonical form.

Two different jobs, deliberately kept apart:

  normalization_key(term)  a lossy key used ONLY to decide "are these the same
                           concept?" — casing, separators and plurality are all
                           collapsed. Never displayed.

  normalize(term)          the canonical display form that gets stored.

Splitting them is what lets "self attention", "Self Attention" and
"self-attention" collapse to one candidate while the stored form stays a single
readable "Self-Attention". Trying to do both with one string forces a choice
between matching well and reading well.

The bias throughout is conservative: this layer only merges forms that are
morphologically the same word. Synonyms ("intra-attention" vs "self-attention")
are deliberately left as separate candidates — deciding those is the LLM's job
in a later batch, and a wrong merge here is silent and unrecoverable.
"""

from __future__ import annotations

import re
import unicodedata

# Acronyms and product names whose casing must survive Title Casing.
# Matched case-insensitively on whole tokens only.
KNOWN_CASINGS: dict[str, str] = {
    "nlp": "NLP", "ml": "ML", "ai": "AI", "api": "API", "gpu": "GPU",
    "cpu": "CPU", "tpu": "TPU", "rnn": "RNN", "cnn": "CNN", "lstm": "LSTM",
    "gru": "GRU", "gan": "GAN", "vae": "VAE", "mlp": "MLP", "svm": "SVM",
    "knn": "KNN", "pca": "PCA", "sgd": "SGD", "relu": "ReLU", "gelu": "GeLU",
    "bert": "BERT", "gpt": "GPT", "t5": "T5", "llm": "LLM", "rag": "RAG",
    "sql": "SQL", "http": "HTTP", "https": "HTTPS", "rest": "REST",
    "json": "JSON", "yaml": "YAML", "html": "HTML", "css": "CSS",
    "url": "URL", "uuid": "UUID", "io": "IO", "os": "OS", "qkv": "QKV",
    "bleu": "BLEU", "rouge": "ROUGE", "auc": "AUC", "roc": "ROC",
    "pytorch": "PyTorch", "tensorflow": "TensorFlow", "numpy": "NumPy",
    "scikit-learn": "scikit-learn", "javascript": "JavaScript",
    "postgresql": "PostgreSQL", "openai": "OpenAI", "deepmind": "DeepMind",
}

# Combining forms that conventionally bind with a hyphen in technical English.
# This is the rule that turns "self attention" into "Self-Attention" without
# needing a hand-maintained list of every such compound.
HYPHEN_PREFIXES: frozenset[str] = frozenset({
    "self", "multi", "non", "pre", "post", "semi", "sub", "super", "inter",
    "intra", "cross", "co", "anti", "re", "meta", "micro", "macro", "bi",
    "uni", "auto", "de", "un", "over", "under", "well", "high", "low",
    "single", "double", "fine", "end", "state", "real", "open", "closed",
})

# Nouns whose singular already ends in -s, or whose plural is irregular.
# Without these, naive de-pluralisation produces "analysi", "bia", "serie".
_INVARIANT: frozenset[str] = frozenset({
    "analysis", "basis", "bias", "corpus", "data", "media", "series",
    "species", "status", "syntax", "axis", "physics", "mathematics",
    "statistics", "semantics", "linguistics", "ethics", "news", "lens",
    "process", "access", "loss", "class", "bus", "focus", "index",
    "hypothesis", "thesis", "matrix", "vertex", "gradients",
})
_IRREGULAR: dict[str, str] = {
    "indices": "index", "matrices": "matrix", "vertices": "vertex",
    "analyses": "analysis", "bases": "basis", "hypotheses": "hypothesis",
    "theses": "thesis", "corpora": "corpus", "criteria": "criterion",
    "phenomena": "phenomenon", "children": "child", "people": "person",
}

# Identifier-shaped tokens: a code, model number, standard, version or gene
# name. Anything mixing letters and digits, or an all-caps run, or a dotted
# version.
#
# These must survive normalization VERBATIM. "IC-0909" is not two words to be
# title-cased into "Ic 0909" — it is a name, and a reader searching for it or
# recognising it needs the exact string. The same hyphen rule that correctly
# turns "self attention" into "Self-Attention" destroys every part number,
# CVE, RFC, ISO standard and model version it touches.
_IDENTIFIER_TOKEN = re.compile(
    r"""^(?:
        # A letter/digit mix: IC-0909, GPT-4, SHA-256, T5, BRCA1, IPv6,
        # CVE-2021-44228. The lookaheads demand at least one of each, so a
        # bare number ("2021") is not an identifier.
        (?=[^\d]*\d) (?=[^A-Za-z]*[A-Za-z]) [A-Za-z0-9][\w.\-/]*
        # A short all-caps run, whole-token: ISO, RFC, HTTP, DNA.
        # Bounded at 6 and anchored so "TRANSFORMER" is shouting to be
        # normalised, not an acronym to preserve — and so "SELF-ATTENTION"
        # still collapses to "Self-Attention".
      | [A-Z]{2,6}
        # A short base with trailing operator characters: A*, C++, C#, F#.
        # Base capped at 3 so "Term**" (a stray emphasis marker) is not
        # mistaken for a language name.
      | [A-Za-z][A-Za-z0-9]{0,2}[*+\#]{1,2}
        # A caps prefix with a lowercase variant suffix: BERT-base, T5-small.
        # Requiring lowercase after the hyphen is what keeps "SELF-ATTENTION"
        # out — that is shouting, and must still normalise.
      | [A-Z]{2,6}-[a-z][A-Za-z0-9]*
    )$""",
    re.VERBOSE,
)

_WS = re.compile(r"\s+")
_SEPARATORS = re.compile(r"[\s\-_/]+")
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def _strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )


def singularize(word: str) -> str:
    """Conservative de-pluralisation of a single word.

    Rules are applied only where they are unambiguous. Anything uncertain is
    returned unchanged — a missed merge costs one duplicate candidate, whereas
    a wrong merge silently destroys a distinct concept.
    """
    lower = word.lower()

    if lower in _IRREGULAR:
        return _IRREGULAR[lower]
    if lower in _INVARIANT or len(lower) <= 3:
        return word

    if lower.endswith("ies") and len(lower) > 4:
        return word[:-3] + "y"
    if lower.endswith(("sses", "shes", "ches", "xes", "zes")):
        return word[:-2]
    if lower.endswith("s") and not lower.endswith(("ss", "us", "is", "os")):
        return word[:-1]
    return word


def _apply_hyphen_rule(tokens: list[str]) -> list[str]:
    """Join a combining prefix to the word that follows it.

    ["self", "attention"] -> ["self-attention"]
    """
    if len(tokens) < 2:
        return tokens

    out: list[str] = []
    i = 0
    while i < len(tokens):
        current = tokens[i]
        if (
            i + 1 < len(tokens)
            and current.lower() in HYPHEN_PREFIXES
            and len(tokens[i + 1]) > 1
        ):
            out.append(f"{current}-{tokens[i + 1]}")
            i += 2
        else:
            out.append(current)
            i += 1
    return out


def _case_token(token: str, *, demote_caps: bool = False) -> str:
    """Title-case one token, honouring known acronyms and hyphen parts.

    ``demote_caps`` says the caller has decided this token's capitals are
    emphasis rather than an acronym — see _is_shouting.
    """
    if "-" in token:
        return "-".join(
            _case_token(part, demote_caps=demote_caps) for part in token.split("-")
        )

    known = KNOWN_CASINGS.get(token.lower())
    if known is not None:
        return known

    # An existing all-caps or CamelCase form is usually information: "GPT" and
    # "PyTorch" were written that way on purpose. Only re-case plain words.
    if token.isupper() and len(token) > 1:
        return token.capitalize() if demote_caps else token
    if any(c.isupper() for c in token[1:]):
        return token

    return token.capitalize()


def _is_shouting(text: str, tokens: list[str]) -> bool:
    """True when the term's capitals are emphasis, not an acronym.

    "TRANSFORMER" and "SELF-ATTENTION" are shouted words and must normalise to
    "Transformer" and "Self-Attention". "RLHF" is an unknown acronym and must
    survive as "RLHF".

    The discriminator is shape, not a word list: a multi-token all-caps term is
    a shouted phrase (acronyms are single tokens), and a single all-caps token
    longer than six characters is a word (acronyms are short). Known acronyms
    of any length are handled before this is consulted.
    """
    if not text.isupper():
        return False
    if len(tokens) > 1:
        return True
    return len(tokens[0]) > 6


def normalization_key(term: str) -> str:
    """Lossy identity key. Two terms with the same key are the same concept.

    Collapses case, accents, every separator, and plurality of the final word,
    so "Self-Attention", "self attention" and "SELF ATTENTIONS" all key to
    "selfattention".
    """
    text = _strip_accents(term).lower().strip()
    tokens = [t for t in _SEPARATORS.split(text) if t]
    if not tokens:
        return ""
    tokens[-1] = singularize(tokens[-1])
    return _NON_ALNUM.sub("", "".join(tokens))


def is_identifier(term: str) -> bool:
    """True when the term is a code or name that must not be re-cased.

    Checked per token so a mixed phrase like "ISO 27001 standard" keeps ISO and
    27001 intact while still title-casing the ordinary word.
    """
    tokens = [t for t in _WS.split(term.strip()) if t]
    return any(_IDENTIFIER_TOKEN.match(t) for t in tokens)


def normalize(term: str) -> str:
    """Canonical display form.

        "Transformers" | "transformer" | "TRANSFORMER"  ->  "Transformer"
        "self attention" | "Self Attention"             ->  "Self-Attention"
        "IC-0909" | "SHA-256" | "GPT-4"                 ->  unchanged

    Identifiers short-circuit every rule below. Splitting on their hyphens or
    re-casing them produces a string that is no longer the thing it names.
    """
    if is_identifier(term):
        # Whitespace only. Markdown stripping is skipped too: "A*" is a search
        # algorithm, not an unclosed emphasis marker.
        return _WS.sub(" ", term.strip())

    from app.nlp.candidate_filter import strip_markdown

    # LLM responses are markdown. Strip the formatting before canonicalising,
    # or headings and bullets become part of the stored concept name.
    text = _WS.sub(" ", strip_markdown(term).strip())
    if not text:
        return ""

    # A term written as one hyphenated unit keeps its own segmentation.
    tokens = [t for t in _SEPARATORS.split(text) if t]
    if not tokens:
        return ""

    demote = _is_shouting(text, tokens)

    tokens[-1] = singularize(tokens[-1])
    tokens = _apply_hyphen_rule(tokens)

    return " ".join(_case_token(t, demote_caps=demote) for t in tokens)
