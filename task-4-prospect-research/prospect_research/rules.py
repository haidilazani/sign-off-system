"""The brief's drafting rules, enforced by code. Each check returns plain reasons the model can act on."""
import re
import unicodedata
from typing import List, Sequence

from kcommon.numbers import find_numbers

from .signals import Signal, contains, norm

MAX_SUBJECT_WORDS = 7  # "under 8 words"

# "offers", "offered" and "offering" are banned too: they read as a sales pitch just as "offer" does.
_FORBIDDEN = (
    ('the word "free"', re.compile(r"(?<!\w)free(?!\w)", re.I)),
    ('a form of "offer"', re.compile(r"(?<!\w)offer(s|ed|ing|ings)?(?!\w)", re.I)),
    ('"AI"', re.compile(r"artificial intelligence|(?<!\w)(gen\s?ai|a i)(?!\w)", re.I)),
    ('"AI"', re.compile(r"(?<!\w)(a\.\s?i\.|a\.?i(?:['\u2019]?s)?(?!\w))", re.I)),
)
_EXCLAMATION = "!\u00a1\u01c3\u203c\u2049\u2757\u2755\ufe57\uff01"
_OTHER_DASHES = "\u2212\u2043\u00ad\u2500\u2501\u30fc"


def has_dash(text: str) -> bool:
    return any(unicodedata.category(c) == "Pd" or c in _OTHER_DASHES for c in text)


def word_problems(text: str) -> List[str]:
    plain = unicodedata.normalize("NFKC", text)
    out = [f"contains {name}" for name, pattern in _FORBIDDEN if pattern.search(plain)]
    if any(c in _EXCLAMATION for c in text):
        out.append("contains an exclamation mark")
    if has_dash(text):
        out.append("contains a dash or hyphen")
    return out


# A full stop after these is not the end of a sentence ...
_NEVER_ENDS = r"mr|mrs|ms|dr|prof|ir|ar|e\.g|i\.e|vs|approx|no|mt|jln|fig|[a-z]"
# ... and after these it is one only if a new sentence visibly starts.
_MAY_END = r"ltd|pte|sdn|bhd|co|inc|corp|llc|st|rd|ave|etc|dept"
_STARTERS = (r"we|i|it|this|that|these|would|could|can|may|is|are|do|does|did|has|have|your|you|the|how|what|"
             r"if|happy|our|seeing|reading|noticed|congratulations|when|which|with|as|on|in|after")


def sentences(text: str) -> List[str]:
    text = " ".join(text.split())
    out, start = [], 0
    for m in re.finditer(r"[.?\u2026]+[\"'\u201d\u2019)\]]*(?=\s|$)", text):
        before, after = text[start:m.start()], text[m.end():].lstrip()
        if after and m.group(0).startswith("."):
            if re.search(rf"(?<![\w.])({_NEVER_ENDS})$", before, re.I) or after[0].islower():
                continue
            if re.search(rf"(?<![\w.])({_MAY_END})$", before, re.I) \
                    and not re.match(rf"({_STARTERS})\b", after, re.I):
                continue
        out.append(text[start:m.end()].strip())
        start = m.end()
    if text[start:].strip():
        out.append(text[start:].strip())
    return out


# Words that on their own point at no particular thing.
_GENERIC = set("""a an and the of for in at to our we new senior junior graduate engineer engineers engineering
architect architects architecture design designer designers project projects team teams staff people employees
software tool tools firm company practice consultant consultants consultancy services service work works role
roles position job office building buildings development group civil structural""".split())


def term_is_specific(term: str, company: str) -> bool:
    words = re.findall(r"\w+", norm(term))
    own = set(re.findall(r"\w+", norm(company)))
    return bool(words) and not all(w in own for w in words) and not all(w in _GENERIC for w in words)


def usable(signal: Signal, company: str) -> bool:
    """A fact can be quoted only if its name passes the rules as written: names are never altered."""
    # A full job title ("Senior Civil Engineer") is a real fact about this firm, even though its words are common.
    # The second model still judges whether the finished draft could go to anyone.
    title = signal.type == "hiring" and len(signal.term.split()) >= 2 and norm(signal.term) != norm(company)
    return (title or term_is_specific(signal.term, company)) and not word_problems(signal.term)


def _squash(text: str) -> str:
    return "".join(re.findall(r"\w", norm(text)))


def check_draft(subject: str, opening: str, signals: Sequence[Signal], company: str) -> List[str]:
    """Every rule that fails. signals are all the verified ones."""
    problems: List[str] = []
    words = subject.split()
    if not words:
        problems.append("subject is empty")
    elif len(words) > MAX_SUBJECT_WORDS:
        problems.append(f"subject has {len(words)} words; use {MAX_SUBJECT_WORDS} or fewer")
    for name, text in (("subject", subject), ("opening", opening)):
        problems += [f"{name} {p}" for p in word_problems(text)]
    found = sentences(opening)
    if len(found) != 2:
        problems.append(f"opening has {len(found)} sentences; write exactly 2")
    elif not all(re.search(r"[.?][\"'\u201d\u2019)]*$", s) for s in found):
        problems.append("each sentence of the opening must end with a full stop or question mark")
    if not any(contains(opening, s.term) for s in signals if usable(s, company)):
        problems.append("opening does not use the exact name from any fact")
    draft = f"{subject} {opening}"
    for s in signals:
        # "Kuala-Selangor" written as "Kuala Selangor" would slip past the dash rule by changing the name.
        if s.term and word_problems(s.term) and _squash(s.term) in _squash(draft):
            problems.append("alters a name that cannot be used as written; choose another fact")
    known = {n.value for s in signals for n in find_numbers(s.quote)}
    extra = [n.raw for n in find_numbers(draft) if n.value not in known]
    if extra:
        problems.append(f"uses numbers that are in no fact: {', '.join(extra)}")
    return list(dict.fromkeys(problems))
