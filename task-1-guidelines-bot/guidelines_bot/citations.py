"""Turn "(doc, p. 14-16; other, pp. 2, 5)" into (doc, page) pairs that code can check.

Known document names are swapped for markers first, so brackets, commas or digits in a file name
cannot confuse the parsing.
"""
import re

GROUP = re.compile(r"[(\[]([^()\[\]]*)[)\]]")
_NUM = r"\d+(?:\s*(?:-|\u2013|\u2014|to)\s*\d+)?"
PAGES = re.compile(rf"\b(?:pp\.|p\.|pages?\s|pp\s|p\s)\s*({_NUM}(?:\s*(?:,|and|&)\s*{_NUM}(?!\d|\.\d))*)",
                   re.IGNORECASE)
ONE = re.compile(r"(\d+)(?:\s*(?:-|\u2013|\u2014|to)\s*(\d+))?")
MARK = re.compile("\x00(\\d+)\x00")
# Some models cite with lenticular brackets and typographic hyphens
_STYLES = str.maketrans({"\u3010": "[", "\u3011": "]", "\u2010": "-", "\u2011": "-"})
CONNECTORS = {"see", "also", "and", "of", "in", "from", "the"}
JUST_NAMED = re.compile("\x00(\\d+)\x00[\\s,:*_\"'`]*$")  # "guide (p. 4)"
ELSEWHERE = re.compile(r"\s*(?:of|in|from)\s+(?!the\s+\x00)[^\x00]*[a-z]{2}", re.IGNORECASE)


def _mask(answer: str, docs: list[str]) -> str:
    """Longest names first, so "guide" does not eat part of "guide (2024)"."""
    for i in sorted(range(len(docs)), key=lambda i: len(docs[i]), reverse=True):
        name = rf"(?<![\w-]){re.escape(docs[i])}(?:\.pdf)?(?![\w-])"
        answer = re.sub(name, f"\x00{i}\x00", answer, flags=re.IGNORECASE)
    return answer


def _pages(listing: str) -> list[int]:
    out = []
    for first, last in ONE.findall(listing):
        a, b = int(first), int(last or first)
        out += range(a, b + 1) if 0 <= b - a <= 200 else [a, b]
    return out


def parse(answer: str, docs: list[str]) -> tuple[list[tuple], list[str]]:
    """Returns (cites, unknown). A cite is (doc, page); doc is None for a bare "(p. 4)".
    `unknown` lists citations that name something which is not a loaded document."""
    cites, unknown = [], []
    text = _mask(answer.translate(_STYLES), [d.translate(_STYLES) for d in docs])
    # Innermost brackets first, then cut them out, so "(guide, p. 3 (Table 1))" is still read
    while match := GROUP.search(text):
        before, group = text[:match.start()], match.group(1)
        text = before + " " + text[match.end():]
        refs = list(PAGES.finditer(group))
        if not refs:
            continue
        named = {int(n) for n in MARK.findall(group)}
        outside = JUST_NAMED.search(before)
        if not named and outside:
            named = {int(outside.group(1))}
        tail = group[refs[-1].end():]
        if not MARK.search(tail) and ELSEWHERE.match(tail):  # "(p. 3 of some other book)"
            unknown.append(tail.strip(" ,;:"))
            continue
        doc, end = None, 0
        for ref in refs:
            gap = group[end:ref.start()]
            end = ref.end()
            marks = MARK.findall(gap)
            if marks:
                doc = docs[int(marks[-1])]
            elif set(re.findall(r"[a-z]{2,}", gap.lower())) - CONNECTORS:
                doc = None
                unknown.append(gap.strip(" ,;:"))
                continue
            # "(p. 3 of guide)": the name follows the page
            owner = doc or (docs[next(iter(named))] if len(named) == 1 else None)
            cites += [(owner, page) for page in _pages(ref.group(1))]
    return list(dict.fromkeys(cites)), unknown


def check(answer: str, docs: list[str], sent: set[tuple]) -> tuple[list[tuple], str]:
    """(cites, problem). Every (doc, page) cited must be one that was sent to the model."""
    cites, unknown = parse(answer, docs)
    resolved, problems = [], [f'cites "{name}", which is not a loaded document' for name in unknown]
    for doc, page in cites:
        if doc is None:
            owners = sorted(d for d, p in sent if p == page)
            if len(owners) > 1:
                problems.append(f"p. {page} does not say which document")
                continue
            doc = owners[0] if owners else None
        resolved.append((doc, page))
        if (doc, page) not in sent:
            problems.append(f"cites {doc + ' ' if doc else ''}p. {page}, which was not sent to the model")
    if not cites and not unknown:
        problems.append("answer has no page citation")
    return resolved, "; ".join(problems)
