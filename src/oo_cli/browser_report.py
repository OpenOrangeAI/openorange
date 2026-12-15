"""A browser run's report (oo agents browser runs report): its records checked, one row per prompt, and a page to read.

It reads the run's folder in the agent's workspace, browser-runs/<run>/ as each batch writes it, and the run's prompt
file, which the Sunport pinned by its sha256 when the run began. It writes three files:
- answers.jsonl: one row per prompt, in the file's order. Each row has the prompt's own fields, what happened to it,
  the answer's text, its sources and where it was asked from. A study's own scoring and maths start from here.
- report.md: the run's checks, coverage, failures, routes, sources and each prompt asked, with its answer.
- report.html: the same, ready to print. A browser's Print saves it as a PDF.

Everything in the folder was written as the agent's own user, so the page escapes it all and links only http(s).
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

# A prompt field becomes a coverage table when it has this many values at most: a study's scenario, brand or wave.
FIELD_VALUES = 20
TOP_DOMAINS = 10


def sha256(data: bytes | str) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def chain(path: Path) -> dict[str, Any]:
    """Whether an append-only record file chains: each row's own hash, and each row naming the one before. A last line a
    stopped batch didn't finish isn't a record, as the batch itself reads it (browser_run_script.Chain)."""
    data = path.read_bytes() if path.exists() else b""
    if data and not data.endswith(b"\n"):
        data = data[:data.rfind(b"\n") + 1]
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    if not all(isinstance(row, dict) for row in rows):
        return {"rows": [row for row in rows if isinstance(row, dict)], "ok": False, "broken_at": "a row that isn't an object"}
    previous, broken = "0" * 64, None
    for row in rows:
        body = {key: value for key, value in row.items() if key != "row_hash"}
        if broken is None and (row.get("prev_hash") != previous
                               or sha256(json.dumps(body, ensure_ascii=False, sort_keys=True)) != row.get("row_hash")):
            broken = row.get("seq")
        previous = row.get("row_hash")
    return {"rows": rows, "ok": broken is None, "broken_at": broken}


def clean_url(url: str) -> str:
    """A source's address without its tracking parameters (utm_*) or fragment, so one page counts once; the rest of its
    query stays as the site wrote it."""
    parts = urlsplit(url)
    query = "&".join(pair for pair in parts.query.split("&") if pair and not pair.lower().startswith("utm_"))
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, query, ""))


def domain(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def sources_of(attempt: dict[str, Any]) -> list[dict[str, str]]:
    """What the site showed as its sources: its sources panel, in order, then the links its answer cites."""
    found, seen = [], set()
    panel = attempt.get("sources") if isinstance(attempt.get("sources"), dict) else {}
    for origin, items in (("panel", panel.get("items")), ("cited", attempt.get("cited"))):
        for item in items if isinstance(items, list) else []:
            url = clean_url(str(item.get("url") or "")) if isinstance(item, dict) else ""
            if not url.startswith(("https://", "http://")) or (origin, url) in seen:
                continue
            seen.add((origin, url))
            found.append({"origin": origin, "url": url, "domain": domain(url), "title": str(item.get("title") or "")})
    return found


def collect(folder: Path, prompts_file: Path, run: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The run's records checked against the Sunport's pin, and one row per prompt."""
    data = prompts_file.read_bytes()
    prompts = read_jsonl(prompts_file)
    attempts, batches = chain(folder / "attempts.jsonl"), chain(folder / "batches.jsonl")
    held = json.loads((folder / "run.json").read_text(encoding="utf-8")) if (folder / "run.json").exists() else {}
    seen = {row.get("batch"): row.get("seen") if isinstance(row.get("seen"), dict) else {} for row in batches["rows"]}
    tries: dict[str, list[dict[str, Any]]] = {}
    for attempt in attempts["rows"]:
        tries.setdefault(str(attempt.get("prompt")), []).append(attempt)
    blocked = {str(row.get("site")) for row in attempts["rows"] if row.get("blocks_site")}
    progress = run.get("progress") if isinstance(run.get("progress"), dict) else {}
    waiting = progress.get("waiting") if isinstance(progress.get("waiting"), dict) else {}
    rows, texts_differ, asked_otherwise = [], [], []
    for prompt in prompts:
        tried = tries.get(prompt["id"], [])
        answer = next((attempt for attempt in tried if attempt.get("status") == "completed"), None)
        last = answer or (tried[-1] if tried else None)
        # A prompt waits while the run's progress says its site's sign-in is required.
        reason = "login_required" if waiting.get(prompt["site"]) == "login_required" else None
        if last:
            reason = None if answer else last.get("class") or last.get("status")
        state = ("answered" if answer else "failed" if tried
                 else "blocked" if prompt["site"] in blocked else "not_asked")
        asked_otherwise += [attempt["attempt"] for attempt in tried if attempt.get("prompt_sha256") != sha256(prompt["prompt"])]
        text = ""
        if answer:
            # The evidence is the run's own: a record naming a path outside its folder has none.
            evidence = str(answer.get("evidence") or "")
            path = folder / evidence / "answer.txt"
            inside = evidence and not evidence.startswith("/") and ".." not in evidence.split("/")
            text = path.read_text(encoding="utf-8") if inside and path.is_file() and not path.is_symlink() else ""
            if sha256(text) != answer.get("answer_sha256"):
                texts_differ.append(answer["attempt"])
        where = seen.get(last.get("batch"), {}) if last else {}
        egress = where.get(last.get("route")) if last and isinstance(where.get(last.get("route")), dict) else {}
        rows.append({
            "id": prompt["id"], "site": prompt["site"], "prompt": prompt["prompt"],
            "fields": {key: value for key, value in prompt.items() if key not in {"id", "site", "prompt"}},
            "state": state, "class": reason,
            "tries": len(tried), "attempt": last.get("attempt") if last else None, "batch": last.get("batch") if last else None,
            "asked_at": last.get("sent") or last.get("at") if last else None, "seconds": last.get("seconds") if last else None,
            "route": last.get("route") if last else None, "egress": {key: egress[key] for key in ("ip", "loc") if key in egress},
            "mode": last.get("mode") if last else None, "banner": answer.get("banner") if answer else None,
            "login": last.get("login_used") if last else None, "search": last.get("search") if last else None,
            "deepthink": last.get("deepthink") if last else None,
            "sources_state": (answer.get("sources") or {}).get("state") if answer and isinstance(answer.get("sources"), dict) else None,
            "text": text, "text_sha256": sha256(text) if answer else None, "sources": sources_of(answer) if answer else [],
            "evidence": str(answer.get("evidence")) if answer else None})
    pin = run.get("promptsSha256")
    answered, asked = sum(row["state"] == "answered" for row in rows), sum(bool(row["tries"]) for row in rows)
    # Each batch told the Sunport its counts. The records may hold more (a batch asking now, or one a stop ended before
    # it said so), never less: fewer means records went missing.
    told = (progress.get("completed"), progress.get("attempted")) if isinstance(progress.get("completed"), int) else None
    checks = {
        "attempts_chain": attempts["ok"], "batches_chain": batches["ok"],
        "prompts_pinned": bool(pin) and sha256(data) == pin and held.get("promptsSha256") == pin,
        "texts_match": not texts_differ, "asked_as_written": not asked_otherwise,
        "counts_match_sunport": told is None or (answered >= told[0] and asked >= (told[1] or 0))}
    times = sorted(str(row["asked_at"]) for row in rows if row["asked_at"])
    summary = {"run": run.get("id"), "agent": run.get("agent"), "state": run.get("state"), "reason": run.get("reason"),
               "prompts": run.get("prompts"), "promptsSha256": pin, "createdBy": run.get("createdBy"),
               "schedule": run.get("schedule"), "checks": checks, "ok": all(checks.values()),
               "broken": {"attempts_at": attempts["broken_at"], "batches_at": batches["broken_at"],
                          "texts": texts_differ[:20], "asked_otherwise": asked_otherwise[:20]},
               "planned": len(rows), "asked": asked, "answered": answered, "batches": len(batches["rows"]),
               "period": {"first": times[0] if times else None, "last": times[-1] if times else None}}
    return rows, summary


def document(rows: list[dict[str, Any]], summary: dict[str, Any]) -> list[tuple]:
    """The report as blocks, which report.md and report.html each lay out."""
    yes = {True: "ok", False: "FAILED"}
    names = {"attempts_chain": "Attempt records chain", "batches_chain": "Batch records chain",
             "prompts_pinned": "Prompt file is the one the Sunport pinned", "texts_match": "Each answer's text matches its record",
             "asked_as_written": "Each prompt was asked as the file has it",
             "counts_match_sunport": "The records hold every answer the Sunport was told of"}
    sites = sorted({row["site"] for row in rows})
    period = summary["period"]
    doc: list[tuple] = [
        ("h1", f"Browser run {summary['run']}"),
        ("p", f"Agent {summary['agent']}, made by {summary['createdBy']}. State: {summary['state']}"
              + (f" ({summary['reason']})" if summary["reason"] else "") + f". Prompts: {summary['prompts']}, "
              f"sha256 {str(summary['promptsSha256'])[:12]}. Asked {summary['asked']} of {summary['planned']}, "
              f"{summary['answered']} answered, in {summary['batches']} batches"
              + (f", from {period['first']} to {period['last']}." if period["first"] else ".")),
        ("h2", "Checks"),
        ("table", ["Check", "Result"], [[names[key], yes[value]] for key, value in summary["checks"].items()]),
        ("h2", "Coverage by site"),
        ("table", ["Site", "Prompts", "Answered", "Failed", "Blocked", "Not asked"],
         [[site] + [sum(row["site"] == site and (state is None or row["state"] == state) for row in rows)
                    for state in (None, "answered", "failed", "blocked", "not_asked")] for site in sites]),
    ]
    failures = Counter((row["site"], row["class"]) for row in rows if row["state"] == "failed")
    if failures:
        doc += [("h2", "Why prompts failed"),
                ("table", ["Site", "Reason", "Prompts"], [[site, reason, count] for (site, reason), count in failures.most_common()])]
    routes = Counter((row["site"], row["route"], row["egress"].get("ip"), row["egress"].get("loc"))
                     for row in rows if row["tries"])
    doc += [("h2", "Where each site was asked from"),
            ("table", ["Site", "Route", "Address", "Country", "Prompts"],
             [[*key, count] for key, count in sorted(routes.items(), key=lambda item: (str(item[0][0]), -item[1]))])]
    doc.append(("h2", "Sources"))
    for site in sites:
        answered = [row for row in rows if row["site"] == site and row["state"] == "answered"]
        with_sources = [row for row in answered if row["sources"]]
        domains = Counter(name for row in with_sources for name in {source["domain"] for source in row["sources"]})
        doc.append(("p", f"{site}: {len(with_sources)} of {len(answered)} answers showed sources."))
        if domains:
            doc.append(("table", ["Domain", "Answers"], [[name, count] for name, count in domains.most_common(TOP_DOMAINS)]))
    for field in dict.fromkeys(key for row in rows for key, value in row["fields"].items()
                               if isinstance(value, (str, int, float, bool))):
        values = Counter(str(row["fields"].get(field)) for row in rows if field in row["fields"])
        if 1 < len(values) <= FIELD_VALUES:
            doc += [("h2", f"Coverage by {field}"),
                    ("table", [field, "Prompts", "Answered"],
                     [[value, count, sum(str(row["fields"].get(field)) == value and row["state"] == "answered" for row in rows)]
                      for value, count in sorted(values.items())])]
    doc.append(("h2", "Answers"))
    for row in rows:
        if not row["tries"]:
            continue
        recorded = {**row["fields"], **{key: row[key] for key in ("login", "search", "deepthink") if row.get(key) is not None}}
        facts = ", ".join(f"{key}: {value}" for key, value in recorded.items() if isinstance(value, (str, int, float, bool)))
        doc += [("h3", f"{row['id']} · {row['site']} · {row['state']}" + (f" ({row['class']})" if row["class"] else "")),
                *([("p", facts)] if facts else []), ("quote", row["prompt"])]
        if row["state"] == "answered":
            doc.append(("text", row["text"]))
            if row["sources"]:
                doc.append(("links", [(source["title"] or source["domain"], source["url"]) for source in row["sources"]]))
    return doc


def inline(value: Any, starts_line: bool = True) -> str:
    """Text the run's folder holds, as plain Markdown text: nothing in it becomes a link, an image, HTML or, at the start
    of a line, a heading or a list."""
    text = re.sub(r"([\\`*_\[\]<>|~])", r"\\\1", str("—" if value is None else value).replace("\n", " "))
    if not starts_line:
        return text
    return re.sub(r"^(\s*)(\d+)([.)])", r"\1\2\\\3", re.sub(r"^(\s*)([#+=-])", r"\1\\\2", text))


def target(url: str) -> str:
    """A source's address as a Markdown link target: sources_of kept only http(s) ones, and these characters would end it."""
    return re.sub(r"[<>\s]", lambda found: "%%%02X" % ord(found.group()), url)


def verbatim(text: str) -> str:
    """Text shown as it is, in a fence longer than any run of backticks inside it."""
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
    return f"{fence}text\n{text}\n{fence}"


def markdown(doc: list[tuple]) -> str:
    out = []
    for block in doc:
        kind = block[0]
        if kind in {"h1", "h2", "h3"}:
            out.append("#" * int(kind[1]) + " " + inline(block[1]))
        elif kind == "p":
            out.append(inline(block[1]))
        elif kind in {"quote", "text"}:
            out.append(verbatim(block[1] or "(empty)"))
        elif kind == "links":
            out.append("\n".join(f"- [{inline(title)}](<{target(url)}>)" for title, url in block[1]))
        elif kind == "table":
            out.append("\n".join(["| " + " | ".join(inline(value, False) for value in block[1]) + " |",
                                  "|" + "---|" * len(block[1])]
                                 + ["| " + " | ".join(inline(value, False) for value in line) + " |" for line in block[2]]))
    return "\n\n".join(out) + "\n"


STYLE = """
body { font: 14px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #1a1a1a; max-width: 60rem;
  margin: 2rem auto; padding: 0 1rem; }
h1 { font-size: 1.6rem; } h2 { font-size: 1.25rem; margin-top: 2rem; border-bottom: 1px solid #ddd; }
h3 { font-size: 1rem; margin-top: 1.5rem; }
table { border-collapse: collapse; margin: .5rem 0; } th, td { border: 1px solid #ccc; padding: .25rem .5rem;
  text-align: left; vertical-align: top; } th { background: #f3f3f3; }
blockquote { margin: .5rem 0; padding: .25rem .75rem; border-left: 3px solid #999; color: #444; }
.answer { white-space: pre-wrap; } a { color: #0b57d0; overflow-wrap: anywhere; }
@page { size: A4; margin: 16mm; }
@media print { body { margin: 0; max-width: none; } h2, h3 { break-after: avoid; } tr, blockquote { break-inside: avoid; } }
"""


def page(doc: list[tuple], title: str) -> str:
    e = lambda value: html.escape("—" if value is None else str(value))
    out = []
    for block in doc:
        kind = block[0]
        if kind in {"h1", "h2", "h3", "p"}:
            out.append(f"<{kind}>{e(block[1])}</{kind}>")
        elif kind == "quote":
            out.append(f"<blockquote class=\"answer\">{e(block[1])}</blockquote>")
        elif kind == "text":
            out.append(f"<div class=\"answer\">{e(block[1])}</div>")
        elif kind == "links":
            # Only the http(s) addresses sources_of kept: never a javascript: or data: link.
            out.append("<ul>" + "".join(f"<li><a href=\"{e(url)}\" rel=\"noreferrer\">{e(name)}</a></li>"
                                        for name, url in block[1]) + "</ul>")
        elif kind == "table":
            out.append("<table><tr>" + "".join(f"<th>{e(value)}</th>" for value in block[1]) + "</tr>"
                       + "".join("<tr>" + "".join(f"<td>{e(value)}</td>" for value in line) + "</tr>" for line in block[2])
                       + "</table>")
    return (f"<!doctype html>\n<html><head><meta charset=\"utf-8\"><title>{e(title)}</title><style>{STYLE}</style></head>"
            f"<body>\n" + "\n".join(out) + "\n</body></html>\n")


def write(out: Path, rows: list[dict[str, Any]], summary: dict[str, Any]) -> dict[str, str]:
    """The three files, each written whole: a reader never sees half of one. The agent's user may have left links in the
    folder: each file is a new one of its own, moved over the old name, so none is written through a link."""
    if out.is_symlink():
        raise ValueError(f"{out} is a link")
    out.mkdir(parents=True, exist_ok=True)
    doc = document(rows, summary)
    files = {"answers": out / "answers.jsonl", "markdown": out / "report.md", "html": out / "report.html"}
    for key, text in (("answers", "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)),
                      ("markdown", markdown(doc)), ("html", page(doc, f"Browser run {summary['run']}"))):
        handle, temporary = tempfile.mkstemp(prefix=f".{files[key].name}.", dir=out)
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(temporary, files[key])
    return {key: str(path) for key, path in files.items()}
