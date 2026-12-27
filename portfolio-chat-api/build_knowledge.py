#!/usr/bin/env python3
"""Build portfolio-chat-api/knowledge.md, the single knowledge file the chat agent loads.

Sources (all relative to the repo root):
  - data/NagurShareefShaik_ResearchResume.pdf
  - data/NagurShareefShaik_ResearchStatement.pdf
  - data/{conferences,journals,workshops,under-review}.json
  - data/profile.json + content/experience.json (CURRENT PROFILE; newer than the PDFs)
  - data/citations.json (OpenAlex citation metrics)
  - content/awards.json (honors, with years)
  - content/service.json (peer review, including active reviewing roles)
  - content/recognition.json, content/participations.json, content/research.json (media, evidence, events, dissertation)
  - selected <section> blocks of index.html

Run from anywhere:  python3 portfolio-chat-api/build_knowledge.py
Requires: pypdf  (build-time only; the API itself does not need it)
"""
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "knowledge.md"
SITE = "https://shaiknagurshareef.github.io"

PDFS = [
    ("RESEARCH RESUME", ROOT / "data/NagurShareefShaik_ResearchResume.pdf"),
    ("RESEARCH STATEMENT", ROOT / "data/NagurShareefShaik_ResearchStatement.pdf"),
]
PUB_FILES = [
    ("Conference papers", "conferences.json"),
    ("Journal papers", "journals.json"),
    ("Workshop papers", "workshops.json"),
    ("Under review", "under-review.json"),
]
SECTIONS = [
    "about", "education", "experience", "skills",
    "interests", "participations", "team",
]


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    return re.sub(r"\s+", " ", text).strip()


def pdf_text(path: Path) -> str:
    reader = PdfReader(str(path))
    return "\n".join((p.extract_text() or "").strip() for p in reader.pages).strip()


class SectionExtractor(HTMLParser):
    """Collect visible text and link targets of the <section id=...> blocks."""

    SKIP = {"script", "style", "noscript"}

    def __init__(self, wanted):
        super().__init__(convert_charrefs=True)
        self.wanted = set(wanted)
        self.current = None
        self.depth = 0
        self.skip = 0
        self.out = {}
        self.href = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "section" and a.get("id") in self.wanted and self.current is None:
            self.current, self.depth = a["id"], 1
            self.out[self.current] = []
            return
        if self.current is None:
            return
        if tag == "section":
            self.depth += 1
        if tag in self.SKIP:
            self.skip += 1
        if tag in {"p", "li", "div", "h1", "h2", "h3", "br", "tr"}:
            self.out[self.current].append("\n")
        if tag == "a":
            self.href = a.get("href")

    def handle_endtag(self, tag):
        if self.current is None:
            return
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "a" and self.href:
            if self.href.startswith(("http", "mailto:")):
                self.out[self.current].append(f" ({self.href})")
            elif self.href.startswith("data/"):
                self.out[self.current].append(f" ({SITE}/{self.href})")
            self.href = None
        if tag == "section":
            self.depth -= 1
            if self.depth == 0:
                self.current = None

    def handle_data(self, data):
        if self.current is not None and not self.skip:
            self.out[self.current].append(data)


def tidy(chunks) -> str:
    text = "".join(chunks)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    lines = [ln.strip() for ln in text.split("\n")]
    text = "\n".join(ln for ln in lines if ln)
    return text


def publications() -> str:
    parts = []
    for label, name in PUB_FILES:
        items = json.loads((ROOT / "data" / name).read_text())
        parts.append(f"### {label} ({len(items)})")
        for it in items:
            parts.append(
                f"- \"{strip_html(it.get('title'))}\" — {strip_html(it.get('authors'))}. "
                f"{strip_html(it.get('medium'))}, {it.get('year', '')}. Link: {it.get('url', '')}"
            )
        parts.append("")
    return "\n".join(parts).strip()


def current_profile() -> str:
    """Summary and roles from the site's structured data, which is updated more often than the PDFs."""
    me = json.loads((ROOT / "data/profile.json").read_text())
    lines = [
        f"(Updated {me['updated']}. Where this differs from the PDFs below, this is current.)", "",
        f"Current title at UST: {me['title']}, {me['titleOrg']}.",
        "Professional identity: Applied Scientist (how he describes himself; it is not his UST job title).",
        f"Also: {me['role']}.", "", me["summary"], "",
    ]
    diss = json.loads((ROOT / "content/research.json").read_text())["dissertation"]
    lines += [f"Ph.D. dissertation: \"{diss['title']}\". Status: {diss['status']}."]
    if diss.get("defense"):
        d = diss["defense"]
        lines += [
            "Ph.D. defense: Monday, November 16, 2026, 2:30 PM to 4:00 PM EST (open to friends, family and well-wishers).",
            f"In person: {d['venue']}, {d['address']}. Online: Microsoft Teams {d['teamsUrl']} (Meeting ID {d['meetingId']}, passcode {d['passcode']}).",
            "Full details, calendar file and joining instructions: https://shaiknagurshareef.github.io/defense/",
        ]
    doc = diss.get("document") or {}
    lines += ["The full dissertation PDF: " + ("https://shaiknagurshareef.github.io" + doc["path"] if doc.get("released") else "not public yet; it will be released on the site after the defense."), ""]
    for j in json.loads((ROOT / "content/experience.json").read_text()):
        end = j["end"] or "present"
        lines.append(f"- {j['role']}, {j['org']} ({j['start']} to {end}): " + " ".join(j["highlights"]))
    return "\n".join(lines)


def awards() -> str:
    """Honors from content/awards.json, the same source the website renders."""
    lines = []
    for a in json.loads((ROOT / "content/awards.json").read_text()):
        year = a.get("year")
        span = f"{a['startYear']}–{year}" if a.get("startYear") and year else (str(year) if year else "")
        line = f"- {a['title']}, {a['org']}" + (f" ({span})" if span else "")
        if a.get("detail"):
            line += f". {a['detail']}"
        lines.append(line)
    return "\n".join(lines)


def service() -> str:
    """Peer review from content/service.json, the same source the website renders."""
    d = json.loads((ROOT / "content/service.json").read_text())
    active = [c["name"] for c in d["conferences"] if c.get("active")]
    done = [f"{c['name']} ({c['count']} papers)" for c in d["conferences"] if c.get("count") is not None]
    journals = [f"{j['name']} ({j['count']})" for j in d["journals"]]
    lines = [d["summary"]]
    if active:
        lines.append("Currently an active reviewer for: " + ", ".join(active) + ".")
    lines.append("Completed conference reviewing: " + "; ".join(done) + ".")
    lines.append("Journal reviewing (papers reviewed): " + "; ".join(journals) + ".")
    if d.get("invitations"):
        inv = d["invitations"]
        lines.append(f"Reviewer invitations received since {inv['since']}: {inv['total']}, from {inv['journals']} journals (log: /service/review-log/).")
    return "\n".join(lines)


def recognition() -> str:
    """Media coverage and evidenced achievements from content/recognition.json (the Recognition page)."""
    d = json.loads((ROOT / "content/recognition.json").read_text())
    lines = ["Media coverage (see the Recognition page, /recognition/):"]
    for m in d["media"]:
        lines.append(f"- {m['source']} ({m['kind']}{', ' + m['date'] if m.get('date') else ''}): \"{m['title']}\" {m['url']}")
        for o in m.get("also", []):
            lines.append(f"  Also published by {o['label']}: {o['url']}")
    lines.append("Achievements with public evidence:")
    for a in d["awards"]:
        media = [{"label": f"{m['caption']} ({m['source']['label']})", "url": m["source"]["url"]}
                 for m in a.get("reels", []) + a.get("images", []) if m.get("source")]
        links = "; ".join(f"{e['label']}: {e['url']}" for e in a["evidence"] + media)
        lines.append(f"- {a['title']}, {a['org']} ({a['date']}). {a['summary']}" + (f" Evidence: {links}" if links else ""))
    return "\n".join(lines)


def events() -> str:
    """Events and hackathons from content/participations.json."""
    items = sorted(json.loads((ROOT / "content/participations.json").read_text()), key=lambda e: e["date"], reverse=True)
    return "\n".join(f"- {e['title']}, {e['host']}, {e['location']} ({e['dateLabel']}). {e['detail']}" for e in items)


def dissertation() -> str:
    """Ph.D. dissertation status from content/research.json."""
    r = json.loads((ROOT / "content/research.json").read_text())["dissertation"]
    line = f"Ph.D. dissertation: \"{r['title']}\". Advisor: {r['advisor']}. Status: {r['status']}."
    doc = r.get("document") or {}
    if doc.get("released") and doc.get("path"):
        line += f" Full text: https://shaiknagurshareef.github.io{doc['path']}"
    for l in r.get("links") or []:
        line += f" {l['label']}: {l['url']}"
    return line + "\n" + r["summary"]


def citations() -> str:
    """Citation metrics and most-cited papers from data/citations.json (OpenAlex; the /publications/citations/ page)."""
    path = ROOT / "data/citations.json"
    if not path.exists():
        return "No citation snapshot."
    d = json.loads(path.read_text())
    t = d["totals"]
    lines = []
    gs_path = ROOT / "data/scholar.json"
    if gs_path.exists():
        gs = json.loads(gs_path.read_text())
        g = gs["totals"]
        lines += [
            f"Google Scholar (read {gs['as_of']}; these are the official figures shown on the site): {g['citations']} citations, "
            f"h-index {g['h_index']}, i10-index {g['i10_index']}"
            + (f"; since {g['recent_since']}: {g['citations_recent']} citations" if g.get("recent_since") else "") + ".",
            "Most-cited papers on Google Scholar:",
        ]
        lines += [f"- {w['title']} ({w.get('venue') or 'n/a'}, {w.get('year')}): {w['cited_by']} citations"
                  for w in sorted(gs["works"], key=lambda w: -w["cited_by"])[:10]]
    lines += [
        f"OpenAlex snapshot of {d['as_of']}: {t['citations']} citations from {t['citing_works']} citing papers "
        f"({t['citations'] - t['self_citations']} excluding self-citations), h-index {t['h_index']}, i10-index {t['i10_index']}. "
        "Google Scholar reports slightly higher counts (see CURRENT PROFILE). Full list of citing papers: "
        "https://shaiknagurshareef.github.io/publications/citations/",
        "Most-cited papers:",
    ]
    lines += [f"- {w['title']} ({w.get('venue') or 'n/a'}, {w.get('year')}): {w['cited_by']} citations" for w in d["works"][:10]]
    return "\n".join(lines)


def books() -> str:
    """Books from data/books.json (Publications page, Books section)."""
    items = json.loads((ROOT / "data/books.json").read_text())
    lines = []
    for b in items:
        lines.append(f"- {b['title']}: {b['subtitle']}. Book by {' and '.join(' '.join(reversed([x.strip() for x in a.split(',')])) for a in b['authors'].split(';'))}, {b['edition'].lower()}, {b['publisher']}, published {b['date']}, {b['pages']} pages. "
                     f"DOI {b['doi']} ({b['url']}); PDF: {b.get('pdf', b['url'])}. {b['summary']} Parts: {'; '.join(b['parts'])}. {b['facts']}. "
                     f"Book page: {SITE}/publications/{b['id']}/"
                     + (f". Recorded lecture ({b['lecture']['minutes']} minutes, chapter by chapter, with captions and review questions): {SITE}/publications/{b['id']}/#lecture-h"
                        + (f"; also on YouTube: {b['lecture']['youtube']}" if b["lecture"].get("youtube") else "") if b.get("lecture") else "")
                     + (f". Lecture slides ({b['slides']['pages']} slides, PDF): {SITE}{b['slides']['pdf']}" if b.get("slides") else ""))
    return "\n".join(lines)


def videos() -> str:
    """YouTube channel, lecture series and lectures from content/videos.json (home page Videos section)."""
    d = json.loads((ROOT / "content/videos.json").read_text())
    books = {b["id"]: b for b in json.loads((ROOT / "data/books.json").read_text())}
    roman = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]
    lines = [f"YouTube channel: {d['channel']['url']}"]
    for v in d["items"]:
        if v.get("slug") or v["kind"] == "playlist":
            part = v.get("unit") == "Part"
            units = "parts" if part else "chapters"
            label = lambda n: f"Part {roman[n]}" if part else f"{n}."
            titles = "; ".join(
                (f"{label(x['chapter'])} {x['title']}" if x.get("chapter") else x["title"])
                + (f" (chapters: {', '.join(s['title'] for s in x.get('sections', []))})" if part and x.get("sections") else "")
                for x in v.get("videos", []))
            page = f"{SITE}/videos/{v['slug']}/" if v.get("slug") else v["url"]
            n, total = len(v.get("videos", [])), v.get("total")
            tb, bk = v.get("textbook"), books.get(v.get("book", ""))
            minutes = round(sum(x.get("duration", 0) for x in v.get("videos", [])) / 60)
            lines.append(f"- Lecture series: {v['title']} ({n}{' of ' + str(total) if total and n < total else ''} {units} so far{f', {minutes} minutes' if minutes else ''}: {titles}). Watch with captions and slides: {page}"
                         + (f"; YouTube playlist: {v['youtube']}" if v.get("youtube") else "")
                         + (f". Textbook: {tb['authors']}, {tb['title']} ({tb['publisher']}, {tb['year']}), doi:{tb['doi']}" if tb else "")
                         + (f". On the book {bk['title']} ({SITE}/publications/{bk['id']}/), one lecture per part" if bk else "")
                         + (f". Slides for all {len(v['slides'])} {units}: {page}#slides-h" if v.get("slides") else ""))
        else:
            lines.append(f"- Lecture: {v['title']} ({v.get('minutes')} minutes): {SITE}{v['url']}" + (f"; on YouTube: {v['youtube']}" if v.get("youtube") else ""))
    return "\n".join(lines)


def projects() -> str:
    """Projects from data/projects.json (the Projects page), newest first, with their links."""
    items = sorted(json.loads((ROOT / "data/projects.json").read_text()), key=lambda x: x["date"], reverse=True)
    lines = [f"All projects: {SITE}/projects/"]
    for x in items:
        links = "; ".join(f"{l['label']}: {l['url']}" for l in x["links"])
        lines.append(f"- {x['title']} ({x['date']}; {', '.join(x['stack'])}): {x['description']} {links}")
    return "\n".join(lines)


def certifications() -> str:
    """Certifications from content/certifications.json, newest first as listed."""
    lines = []
    for c in json.loads((ROOT / "content/certifications.json").read_text()):
        when = f", {c['date']}" if c.get("date") else ""
        note = f"; {c['note']}" if c.get("note") else ""
        url = c.get("url") or ""
        url = f"{SITE}{url}" if url.startswith("/") else url
        links = "; ".join(x for x in [f"certificate: {url}" if url else "", f"verify: {c['verify']}" if c.get("verify") else ""] if x)
        lines.append(f"- {c['title']} ({c['issuer']}{when}{note}). {links}".rstrip(". ") )
    return "\n".join(lines)


def main() -> int:
    blocks = ["# Knowledge base: Nagur Shareef Shaik", ""]
    blocks += ["## CURRENT PROFILE", current_profile(), ""]
    for label, path in PDFS:
        if not path.exists():
            print(f"missing: {path}", file=sys.stderr)
            return 1
        blocks += [f"## {label}", pdf_text(path), ""]

    blocks += ["## PUBLICATIONS", publications(), ""]
    blocks += ["## HONORS AND AWARDS", awards(), ""]
    blocks += ["## CITATIONS", citations(), ""]
    blocks += ["## PEER REVIEW AND SERVICE", service(), ""]
    blocks += ["## RECOGNITION AND MEDIA", recognition(), ""]
    blocks += ["## EVENTS AND HACKATHONS", events(), ""]
    blocks += ["## DISSERTATION", dissertation(), ""]
    blocks += ["## BOOKS", books(), ""]
    blocks += ["## VIDEOS", videos(), ""]
    blocks += ["## PROJECTS", projects(), ""]
    blocks += ["## CERTIFICATIONS", certifications(), ""]

    html = (ROOT / "index.html").read_text()
    # Ignore commented-out markup so stale content never leaks into the knowledge base.
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    # Keep the home address out of the knowledge base (phone/email are public on the resume).
    html = re.sub(r"\d+ [A-Za-z ]+ (?:Pl|St|Ave|Rd|Blvd|Dr)\b[^·<]*·", "", html)
    ex = SectionExtractor(SECTIONS)
    ex.feed(html)
    blocks.append("## WEBSITE SECTIONS")
    for sec in SECTIONS:
        if sec in ex.out:
            blocks += [f"### {sec.upper()}", tidy(ex.out[sec]), ""]
        else:
            print(f"warning: section #{sec} not found", file=sys.stderr)

    OUT.write_text("\n".join(blocks).strip() + "\n")
    size = OUT.stat().st_size
    print(f"wrote {OUT.relative_to(ROOT)} ({size:,} bytes, ~{size // 4:,} tokens)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
