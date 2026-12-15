"""Local review and labeling tool for the FP2 corpus.

Two modes. Nothing is sent anywhere; the server only listens on 127.0.0.1.

review  Shows one case at a time with its seeded label and the generator's
        note, and writes keep/correct/discard into working/review_sheet.csv.
        Golden-set cases are left out unless you pass --include-golden,
        because seeing their seeded labels would unblind a labeler.

label   Blind labeling of the golden set. Shows only id and content from
        labeling_packet_for_labelers.jsonl, and writes your label into one
        column of golden.csv. It never shows the other labeler's column.

Review keys: K keep, C correct, D discard, N notes, left/right previous/next,
P policy panel, Esc leave a text field.
Label mode has a rules panel on the right: pick the tier, tick the broken
rules, Enter saves and moves on. Keys: 0 no rule broken, 1-4 tier,
left/right previous/next.

Architecture
------------
    main() --(args into `settings`)--> ThreadingHTTPServer(Handler) on 127.0.0.1
                                               ^
    [browser: review_ui.html] -----------------+
            |
            +-- GET  /          --> Handler.do_GET  --> PAGE with __CONFIG__ filled in
            +-- GET  /api/data  --> Handler.do_GET  --> load_review_data()  (review mode)
            |                                           load_label_data()   (label mode)
            +-- POST /api/save  --> Handler.do_POST --> save_review() --> review_error()
                                                        save_label()

    load_*_data() --> read_jsonl(), read_csv(), load_rules() / load_tiers()
                          load_rules/tiers --> policy_matches() --> [policy.md]
                      load_review_data() also --> git_user() --> [git config user.name]
    save_*()      --(under lock)--> read_csv() then write_csv() (temp file + rename)

    review mode: corpus.jsonl + working/review_sheet.csv
    label mode:  labeling_packet_for_labelers.jsonl + one column of golden.csv
"""
import argparse
import contextlib
import csv
import json
import os
import re
import subprocess
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(ROOT, "corpus.jsonl")
SHEET = os.path.join(ROOT, "working", "review_sheet.csv")
GOLDEN = os.path.join(ROOT, "golden.csv")
PACKET = os.path.join(ROOT, "labeling_packet_for_labelers.jsonl")
POLICY = os.path.join(ROOT, "policy.md")
PAGE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "review_ui.html")

DECISION = "decision(keep/correct/discard)"
DECISIONS = {"keep", "correct", "discard"}
LABEL_RE = re.compile(r"^(none|T[1-4]( R\d\.\d)+)$")
RULE_RE = re.compile(r"^\*\*(R\d\.\d) · (.+?)\.\*\* (.+)$")
TIER_RE = re.compile(r"^\| (T[1-4]) \| (.+?) \| (.+?) \| (.+?) \| (.+?) \|$")

lock = threading.Lock()
settings = {"mode": "review", "column": None, "include_golden": False}
with open(PAGE_PATH, encoding="utf-8", newline="") as f:
    PAGE = f.read()


def read_csv(path):
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def write_csv(path, fields, rows):
    """Write to a temp file and rename, so a crash never leaves half a CSV."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".csv")
    with os.fdopen(fd, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)


def read_jsonl(path):
    with open(path) as f:
        return {c["id"]: c for c in map(json.loads, filter(str.strip, f))}


def policy_matches(pattern):
    with open(POLICY) as f:
        return [m for m in (pattern.match(line.strip()) for line in f) if m]


def load_rules():
    return [{"id": m[1], "title": m[2], "text": m[3]} for m in policy_matches(RULE_RE)]


def load_tiers():
    return [{"id": m[1], "name": m[2], "evidence": m[3], "action": m[4], "approval": m[5]}
            for m in policy_matches(TIER_RE)]


def git_user():
    try:
        out = subprocess.run(["git", "config", "user.name"], cwd=ROOT,
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip()
    except OSError:
        return ""


def load_review_data():
    cases = read_jsonl(CORPUS)
    _, rows = read_csv(SHEET)
    items = [{"row": row, "case": cases[row["case_id"]]} for row in rows
             if row["case_id"] in cases
             and (settings["include_golden"] or row["in_golden"] != "True")]
    return {"items": items, "rules": load_rules(), "user": git_user()}


def load_label_data():
    """Only id and content leave this function, and only the chosen column."""
    packet = read_jsonl(PACKET)
    _, rows = read_csv(GOLDEN)
    col = settings["column"]
    items = [{"row": {"case_id": r["case_id"], "label": r[col]},
              "case": {"id": r["case_id"], "content": packet[r["case_id"]]["content"]}}
             for r in rows if r["case_id"] in packet]
    return {"items": items, "rules": load_rules(), "tiers": load_tiers(), "column": col}


def save_label(update):
    case_id = update.get("case_id")
    label = " ".join((update.get("label") or "").split())
    if label and not LABEL_RE.match(label):
        return 400, {"error": "label must be 'none' or 'T<n> R<x.y>[ R<x.y>]'"}
    col = settings["column"]
    with lock:
        fields, rows = read_csv(GOLDEN)
        row = next((r for r in rows if r["case_id"] == case_id), None)
        if row is None:
            return 404, {"error": f"no golden row for {case_id}"}
        row[col] = label
        write_csv(GOLDEN, fields, rows)
    return 200, {"row": {"case_id": case_id, "label": label}}


def review_error(decision, label):
    if decision and decision not in DECISIONS:
        return f"bad decision {decision!r}"
    if decision == "correct" and not LABEL_RE.match(label):
        return "corrected label must be 'none' or 'T<n> R<x.y>[ R<x.y>]'"
    return None


def save_review(update):
    case_id = update.get("case_id")
    decision = update.get(DECISION, "")
    label = (update.get("corrected_label") or "").strip()
    if error := review_error(decision, label):
        return 400, {"error": error}
    if decision != "correct":
        label = ""
    with lock:
        fields, rows = read_csv(SHEET)
        row = next((r for r in rows if r["case_id"] == case_id), None)
        if row is None:
            return 404, {"error": f"no row for {case_id}"}
        if row["in_golden"] == "True" and not settings["include_golden"]:
            return 403, {"error": "golden cases are hidden in this session"}
        row["reviewer"] = (update.get("reviewer") or "").strip()
        row[DECISION] = decision
        row["corrected_label"] = label
        row["review_notes"] = (update.get("review_notes") or "").strip()
        write_csv(SHEET, fields, rows)
    return 200, {"row": row}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        label_mode = settings["mode"] == "label"
        if self.path == "/":
            config = json.dumps({"mode": settings["mode"], "column": settings["column"]})
            return self._send(200, PAGE.replace("__CONFIG__", config), "text/html")
        if self.path == "/api/data":
            return self._send(200, load_label_data() if label_mode else load_review_data())
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/save":
            return self._send(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length", 0))
        try:
            update = json.loads(self.rfile.read(length))
        except json.JSONDecodeError:
            return self._send(400, {"error": "invalid JSON"})
        self._send(*(save_label(update) if settings["mode"] == "label" else save_review(update)))

    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser(
        description="Local review and blind labeling UI for the FP2 corpus.")
    parser.add_argument("mode", choices=["review", "label"])
    parser.add_argument("--column", choices=["labeler_a", "labeler_b"],
                        help="label mode: which golden.csv column is yours")
    parser.add_argument("--include-golden", action="store_true",
                        help="review mode: also show golden cases (unblinds them)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if args.mode == "label" and not args.column:
        parser.error("label mode needs --column labeler_a or --column labeler_b")
    settings.update(mode=args.mode, column=args.column, include_golden=args.include_golden)

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    target = (f"golden.csv column {args.column}" if args.mode == "label"
              else os.path.relpath(SHEET, ROOT))
    print(f"{args.mode} tool at {url}  (Ctrl+C to stop)")
    print(f"writes to {target}")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()


if __name__ == "__main__":
    main()
