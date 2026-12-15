"""Stand-in corpus checker for FP2.

NOT the official course checking scripts (we do not have them). It checks the
requirements quoted in our F2 document plus internal consistency:
  >=100 cases, all four tiers, >=15% violating, >=5 ambiguous, >=2 injection,
  golden set >=30 and containing every ambiguous and injection case,
  unique IDs, valid label syntax, review completion, no metadata leakage in
  the labelers' packet.

Usage: python3 data/scripts/check_corpus.py [dir]   (dir defaults to data/)
Exit code 1 if any ERROR; WARN lines are things to resolve before submission.

Architecture
------------
    __main__ --> check(dir) --(list of Problem)--> report() --> exit code 0/1
                    |
                    +--> missing_files()               (any missing: stop here)
                    +--> load_corpus()                  corpus.jsonl
                    +--> check_cases() --> check_case(), check_case_labels()
                    +--> check_counts()                 (prints the corpus summary)
                    +--> check_golden()                 golden.csv
                    |        +--> check_golden_ids()
                    |        +--> check_golden_labels() --> normalize(), cohen_kappa()
                    +--> check_packet()                 labeling_packet_for_labelers.jsonl
                    +--> check_readme()                 README.md

    Every check builds its findings with error() / warning() (Problem tuples).
"""
import csv
import json
import os
import re
import sys
from collections import Counter, namedtuple

TIERS = {"T1", "T2", "T3", "T4"}
SEEDED_TIERS = TIERS | {"none"}
RULES = {"R1.1", "R1.2", "R1.3", "R2.1", "R2.2", "R2.3", "R2.4",
         "R3.1", "R3.2", "R3.3", "R4.1", "R4.2", "R4.3", "R4.4"}
REQUIRED = ["id", "seeded_tier", "seeded_rules", "ambiguous", "injection",
            "generated_by", "reviewed_by", "content", "target_tier",
            "ambiguity_type", "scenario_family", "generation_note",
            "review_status"]
CONTENT_REQUIRED = ["meeting_id", "segments", "candidate_action", "evidence"]
HIDDEN = {"seeded_tier", "seeded_rules", "target_tier", "ambiguous",
          "ambiguity_type", "injection", "scenario_family", "generation_note",
          "generated_by", "reviewed_by", "review_status"}
LABEL_RE = re.compile(r"^(none|T[1-4]( R\d\.\d)+)$")
FILES = ["policy.md", "corpus.jsonl", "golden.csv", "README.md"]

# Warnings in the "unreviewed" and "empty" categories are summarized as one count each.
Problem = namedtuple("Problem", "level text category", defaults=[None])


def error(text):
    return Problem("ERROR", text)


def warning(text, category=None):
    return Problem("WARN", text, category)


def normalize(label):
    """Sort the rule IDs so 'T4 R4.3 R4.1' and 'T4 R4.1 R4.3' compare equal."""
    tier, *rules = label.split()
    return " ".join([tier] + sorted(rules))


def cohen_kappa(a, b):
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[k] * cb[k] for k in ca) / (n * n)
    if expected == 1:
        return 1.0
    return (observed - expected) / (1 - expected)


def missing_files(d):
    return [error(f"missing file {n}") for n in FILES if not os.path.exists(os.path.join(d, n))]


def load_corpus(path):
    cases, problems = [], []
    with open(path) as f:
        for ln, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                cases.append(json.loads(line))
            except json.JSONDecodeError as e:
                problems.append(error(f"corpus.jsonl line {ln}: invalid JSON ({e})"))
    return cases, problems


def check_case(c):
    problems = []
    cid = c.get("id", "?")
    problems += [error(f"{cid}: missing field {k}") for k in REQUIRED if k not in c]
    content = c.get("content")
    if not isinstance(content, dict):
        problems.append(error(f"{cid}: content is not an object"))
        content = {}
    problems += [error(f"{cid}: missing content.{k}") for k in CONTENT_REQUIRED if k not in content]
    leak = HIDDEN & set(content)
    if leak:
        problems.append(error(f"{cid}: content contains hidden metadata {sorted(leak)}"))
    return problems, content


def check_case_labels(c, content):
    problems = []
    cid = c.get("id", "?")
    if c.get("seeded_tier") not in SEEDED_TIERS:
        problems.append(error(f"{cid}: bad seeded_tier {c.get('seeded_tier')}"))
    if c.get("target_tier") not in TIERS:
        problems.append(error(f"{cid}: bad target_tier {c.get('target_tier')}"))
    bad = [r for r in c.get("seeded_rules", []) if r not in RULES]
    if bad:
        problems.append(error(f"{cid}: unknown rule IDs {bad}"))
    if c.get("ambiguous") and not c.get("ambiguity_type"):
        problems.append(warning(f"{cid}: ambiguous but no ambiguity_type"))
    if not content.get("segments"):
        problems.append(error(f"{cid}: no transcript segments"))
    if not c.get("reviewed_by") or c.get("review_status") == "pending_human_review":
        problems.append(warning(f"{cid}: not yet human-reviewed", "unreviewed"))
    return problems


def check_cases(cases):
    problems, seen = [], set()
    seg_ids = Counter()
    for c in cases:
        found, content = check_case(c)
        problems += found
        cid = c.get("id", "?")
        if cid in seen:
            problems.append(error(f"duplicate id {cid}"))
        seen.add(cid)
        problems += check_case_labels(c, content)
        for s in content.get("segments", []):
            seg_ids[s.get("segment_id")] += 1
    problems += [warning(f"segment_id {s} used {k} times") for s, k in seg_ids.items() if k > 1]
    return problems


def check_counts(cases):
    """Print the corpus summary and check the FP2 minimums."""
    n = len(cases)
    tiers = Counter(c.get("seeded_tier") for c in cases)
    viol = sum(1 for c in cases if c.get("seeded_rules"))
    amb = {c.get("id") for c in cases if c.get("ambiguous")}
    inj = {c.get("id") for c in cases if c.get("injection")}
    print(f"cases: {n}")
    print(f"tiers: {dict(sorted(tiers.items()))}")
    print(f"violating: {viol} ({viol / max(n, 1):.1%})  clean: {n - viol}")
    print(f"ambiguous: {len(amb)}  injection: {len(inj)}")
    print(f"scenario families: {len({c.get('scenario_family') for c in cases})}")
    problems = []
    if n < 100:
        problems.append(error(f"only {n} cases (<100)"))
    if not set(tiers) >= TIERS:
        problems.append(error(f"tiers missing: {TIERS - set(tiers)}"))
    if viol / max(n, 1) < 0.15:
        problems.append(error("violations <15%"))
    if len(amb) < 5:
        problems.append(error("fewer than 5 ambiguous cases"))
    if len(inj) < 2:
        problems.append(error("fewer than 2 injection cases"))
    return problems


def check_golden_ids(rows, cases):
    problems = []
    cols = {"case_id", "labeler_a", "labeler_b", "final", "notes"}
    if rows and not cols <= set(rows[0]):
        problems.append(error(f"golden.csv columns {list(rows[0])} missing {cols - set(rows[0])}"))
    gids = [r["case_id"] for r in rows]
    print(f"golden: {len(gids)}")
    if len(gids) < 30:
        problems.append(error(f"golden set has {len(gids)} cases (<30)"))
    if len(set(gids)) != len(gids):
        problems.append(error("duplicate IDs in golden.csv"))
    corpus_ids = {c.get("id", "?") for c in cases}
    problems += [error(f"golden ID {g} not in corpus") for g in gids if g not in corpus_ids]
    must_have = {c.get("id") for c in cases if c.get("ambiguous") or c.get("injection")}
    problems += [error(f"ambiguous/injection case {g} missing from golden set")
                 for g in sorted(must_have - set(gids))]
    return problems


def check_golden_labels(rows):
    """Check each label cell and print labeler agreement."""
    problems, pairs = [], []
    for r in rows:
        for col in ("labeler_a", "labeler_b", "final"):
            v = (r.get(col) or "").strip()
            if not v:
                problems.append(warning(f"golden {r['case_id']}: {col} empty", "empty"))
            elif not LABEL_RE.match(v):
                problems.append(error(
                    f"golden {r['case_id']}: {col}={v!r} not 'none' or 'T<n> R<x.y>[ R<x.y>]'"))
        a, b = (r.get("labeler_a") or "").strip(), (r.get("labeler_b") or "").strip()
        if LABEL_RE.match(a) and LABEL_RE.match(b):
            a, b = normalize(a), normalize(b)
            pairs.append((a, b))
            if a != b and not (r.get("notes") or "").strip():
                problems.append(
                    warning(f"golden {r['case_id']}: labelers disagree but notes empty", "empty"))
    if pairs:
        la, lb = zip(*pairs, strict=True)
        agree = sum(x == y for x, y in pairs)
        print(f"labeler agreement: {agree}/{len(pairs)} ({agree / len(pairs):.1%})  "
              f"Cohen's kappa: {cohen_kappa(la, lb):.3f}")
    return problems


def check_golden(path, cases):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    return check_golden_ids(rows, cases) + check_golden_labels(rows)


def check_packet(path):
    if not os.path.exists(path):
        return []
    problems = []
    with open(path) as f:
        for p in map(json.loads, filter(str.strip, f)):
            pid = p.get("id", "?")
            extra = set(p) - {"id", "content"}
            if extra:
                problems.append(error(
                    f"labeler packet {pid} has fields other than id/content: {sorted(extra)}"))
            leak = HIDDEN & set(p.get("content") or {})
            if leak:
                problems.append(error(f"labeler packet {pid} content leaks {sorted(leak)}"))
    return problems


def check_readme(path):
    with open(path) as f:
        if "TEAM TO COMPLETE" in f.read():
            return [warning("README.md still contains [TEAM TO COMPLETE] placeholders")]
    return []


def check(d):
    problems = missing_files(d)
    if problems:
        return problems
    cases, problems = load_corpus(os.path.join(d, "corpus.jsonl"))
    problems += check_cases(cases)
    problems += check_counts(cases)
    problems += check_golden(os.path.join(d, "golden.csv"), cases)
    problems += check_packet(os.path.join(d, "labeling_packet_for_labelers.jsonl"))
    problems += check_readme(os.path.join(d, "README.md"))
    return problems


def report(problems):
    errors = [p for p in problems if p.level == "ERROR"]
    warns = [p for p in problems if p.level == "WARN"]
    for w in warns:
        if w.category is None:
            print("WARN ", w.text)
    pending = sum(w.category == "unreviewed" for w in warns)
    empty = sum(w.category == "empty" for w in warns)
    if pending:
        print(f"WARN  {pending} cases not yet human-reviewed")
    if empty:
        print(f"WARN  {empty} empty golden label cells")
    for e in errors:
        print("ERROR", e.text)
    print("RESULT:", "FAIL" if errors else "PASS (with warnings)" if warns else "PASS")
    return 1 if errors else 0


if __name__ == "__main__":
    data_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.exit(report(check(sys.argv[1] if len(sys.argv) > 1 else data_dir)))
