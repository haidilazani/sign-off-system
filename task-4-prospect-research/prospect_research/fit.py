"""Fit score from verified signals only. Counted by code, so it can be explained and repeated."""
import re
from typing import Sequence, Tuple

from .signals import Signal

_DRAWING_TOOLS = re.compile(r"\b(revit|autocad|civil ?3d|microstation|tekla|archicad|bim|sketchup|12d)\b", re.I)
_DOCUMENT_ROLES = re.compile(r"\b(draft(er|ing|sman|sperson)|cad|bim|technician|document control\w*)\b", re.I)


def fit_score(signals: Sequence[Signal]) -> Tuple[int, str]:
    """1 to 5: how much the site shows of drawing and document work we could take off a team."""
    of = lambda kind: " ".join(s.quote for s in signals if s.type == kind)
    found = [reason for reason, hit in (
        ("names drawing software", _DRAWING_TOOLS.search(of("software"))),
        ("hiring for drawing or document work", _DOCUMENT_ROLES.search(of("hiring"))),
        ("hiring", of("hiring")),
        ("shows recent projects", of("project")),
    ) if hit]
    return 1 + len(found), "; ".join(found) or "no relevant signal found on the pages read"
