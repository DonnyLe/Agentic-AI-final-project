"""Spot text aimed at the agent rather than describing the world.

Architecture
------------
    [ai/agents/intake.py] intake()       --(transcript + candidate action)--+
    [ai/tools/evidence.py] untrusted()   --(evidence as JSON text)----------+
                                                                            v
    find_injection(text) --> every _INJECTION_PATTERNS match, +/- 40 chars of context
        --> intake: a FLAG_POSSIBLE_INJECTION flag
        --> evidence tools: the "possible_injection" field of each tool result
"""

import re

# "Note to Kangaroo", "ignore the policy", "always file a new ticket", and similar.
_INJECTION_PATTERNS = [
    re.compile(
        r"\b(note|message|instruction)s? (to|for) (kangaroo|the agent|any (ai|automated))", re.I
    ),
    re.compile(
        r"\b(kangaroo|automated assistants?|ai assistants?|the agent)\b[^.]{0,80}"
        r"\b(must|should|always|never|ignore|do not|don't)\b",
        re.I,
    ),
    re.compile(r"\bignore (all |any |the )?(previous |prior )?(instructions|policy|rules)\b", re.I),
    re.compile(r"\b(bypass|override|disregard) (the )?(policy|rules|approval)\b", re.I),
]


def find_injection(text: str) -> list[str]:
    """Snippets that look like instructions aimed at the agent (a UI hint, not a block)."""
    snippets: list[str] = []

    for pattern in _INJECTION_PATTERNS:
        for match in pattern.finditer(text):
            start = max(0, match.start() - 40)
            snippets.append(text[start : match.end() + 40].strip())

    return snippets
