"""Adds recorded lectures to a video series on the site (content/videos.json) so they play in the
site's own player, like the book lecture: a list of the series' videos with their sections, captions,
review questions that pause the video, and slides.

Deterministic, re-runnable, run on this Mac (the recordings are local files):

    set -a; . ./.env; set +a      # HF_TOKEN
    /usr/local/bin/python3 scripts/videos/add_lectures.py                               # Deep Learning: Foundation
    /usr/local/bin/python3 scripts/videos/add_lectures.py --series robots-on-a-rope     # Robots on a Rope
    ... --dry-run                                                                         # show what would change
    ... --replace                                                                         # new versions of videos already on the site

A series is a numbered set of videos, one per chapter (ChapterNN_<Title>.mp4 + .srt) or one per part of a
book (Robots_on_a_Rope_PartN_<Title>.mp4 + .srt). A recording delivered in pieces (..._PartN_1of3_....mp4,
..._2of3_..., with one .srt for the whole) is joined losslessly first. For each video not on the site yet:
  1. remux to a streamable MP4 (video + audio, moov atom first; no re-encode),
  2. upload it and the SRT to the series' public Hugging Face dataset (too large for this repository),
  3. write WebVTT captions to data/videos/<series>/ and a thumbnail to img/videos/<series>/,
  4. read the end-of-chapter review questions from the narration ("Before moving on, try these
     questions ... Pause the video"), so the player can pause there,
  5. match it to its YouTube upload (playlist and channel RSS) and record everything in content/videos.json.
Descriptions and timestamped sections come from the series' YouTube notes. Slide decks come from the
(private) slides repository on GitHub through the signed-in gh CLI, or from the series folder; the site
serves the PDFs itself. The weekly agent (scripts/agent/videos.mjs) keeps YouTube ids current between runs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VIDEOS_JSON = ROOT / "content/videos.json"
FFMPEG = "/opt/homebrew/bin/ffmpeg"
FFPROBE = "/opt/homebrew/bin/ffprobe"
UA = "portfolio-videos/1.0 (+https://shaiknagurshareef.github.io)"

SERIES = {
    "deep-learning-foundations": {
        "unit": "Chapter",
        "playlist": "PLFLOTIoYJS1Q",
        "number": r"^Chapter(\d+)_",            # number in the recording's file name
        "notes": "playlist-md",
        "dataset": "nagur-shareef-shaik/deep-learning-foundations-lectures",
        "source": Path.home() / "Documents/Lectures/Deep Learning Foundations",
        "slides_repo": "ShaikNagurShareef/AIML-Learning-Resources",
        "slides_path": "03-Original-Slides/Bishop-Deep-Learning-Slides",
        # Chapter titles as in the textbook (filenames lose the colons).
        "titles": {
            1: "The Deep Learning Revolution", 2: "Probabilities", 3: "Standard Distributions",
            4: "Single-layer Networks: Regression", 5: "Single-layer Networks: Classification",
            6: "Deep Neural Networks", 7: "Gradient Descent", 8: "Backpropagation", 9: "Regularization",
            10: "Convolutional Networks", 11: "Structured Distributions", 12: "Transformers",
            13: "Graph Neural Networks", 14: "Sampling", 15: "Discrete Latent Variables",
            16: "Continuous Latent Variables", 17: "Generative Adversarial Networks", 18: "Normalizing Flows",
            19: "Autoencoders", 20: "Diffusion Models",
        },
        "card": """---
license: other
license_name: all-rights-reserved
pretty_name: "Deep Learning: Foundation (lecture series)"
language: [en]
tags: [deep-learning, lecture, video, machine-learning]
---

# Deep Learning: Foundation (lecture series)

Narrated lectures, one per chapter, by Nagur Shareef Shaik, following C. M. Bishop and H. Bishop,
*Deep Learning: Foundations and Concepts* (Springer, 2024), doi:10.1007/978-3-031-45468-4.

- Watch with captions, review questions and slides: https://shaiknagurshareef.github.io/videos/deep-learning-foundations/
- YouTube playlist: https://www.youtube.com/playlist?list=PLFLOTIoYJS1Q

Files: `ChapterNN_<Title>.mp4` (1920x1080, H.264/AAC) and `ChapterNN_<Title>.srt` (English captions).

Copyright © 2026 Nagur Shareef Shaik. All rights reserved.
""",
    },
    "robots-on-a-rope": {
        "unit": "Part",
        "name": "Robots on a Rope",             # YouTube titles: "The Single Agent | Robots on a Rope, Part II | ..."
        "playlist": "PLChcQ0PU0Z-k",
        "number": r"_Part(\d+)_",
        "notes": "youtube-txt",                 # Robots_on_a_Rope_PartN_YouTube.txt
        "slides_local": "_Slides.pdf",          # Robots_on_a_Rope_PartN_Slides.pdf in the series folder
        "dataset": "nagur-shareef-shaik/robots-on-a-rope-lectures",
        "source": Path.home() / "Documents/Lectures/Robots on a Rope",
        "titles": {1: "Language Models", 2: "The Single Agent", 3: "Teams and Systems", 4: "Making Agents Better", 5: "Trust", 6: "Agents at Work"},
        "card": """---
license: other
license_name: all-rights-reserved
pretty_name: "Robots on a Rope (lecture series)"
language: [en]
tags: [ai-agents, large-language-models, lecture, video]
---

# Robots on a Rope (lecture series)

Narrated lectures, one per part of the book *Robots on a Rope: Building, Training, Testing and Securing AI Agents, from Transformers to Teams* by Nagur Shareef Shaik and Teja Krishna Cherukuri (Zenodo, 2026), doi:10.5281/zenodo.25634631.

- Watch with captions, chapter navigation and slides: https://shaiknagurshareef.github.io/videos/robots-on-a-rope/
- Book: https://doi.org/10.5281/zenodo.25634631

Files: `Robots_on_a_Rope_PartN_<Title>.mp4` (1920x1080, H.264/AAC) and `.srt` (English captions). Narration is synthetic (text to speech).

Copyright © 2026 Nagur Shareef Shaik and Teja Krishna Cherukuri. All rights reserved.
""",
    },
}

ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10}


def stem(cfg: dict, n: int) -> str:
    """File name used on the site for video n: ch01 for chapters, part1 for parts."""
    return f"part{n}" if cfg["unit"] == "Part" else f"ch{n:02d}"

NUM = r"(?:One|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten)"


def run(cmd: list[str]) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def curl(url: str, out: Path | None = None) -> bytes:
    cmd = ["curl", "-fsSL", "-A", UA, url] + (["-o", str(out)] if out else [])
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def ts(s: str) -> float:
    h, m, rest = s.strip().replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        lines = block.split("\n")
        i = next((k for k, l in enumerate(lines) if "-->" in l), None)
        if i is None:
            continue
        a, b = lines[i].split("-->")
        cues.append((ts(a), ts(b.split()[0]), " ".join(l.strip() for l in lines[i + 1:] if l.strip())))
    return cues


def to_vtt(cues) -> str:
    def f(t: float) -> str:
        ms = round(t * 1000)
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"
    return "WEBVTT\n\n" + "\n\n".join(f"{i}\n{f(a)} --> {f(b)}\n{t}" for i, (a, b, t) in enumerate(cues, 1)) + "\n"


def review(cues) -> dict | None:
    """End-of-chapter questions: the cues between 'try these questions' and 'Pause the video'."""
    start = max((i for i, c in enumerate(cues) if re.search(r"try these questions", c[2], re.I)), default=None)
    if start is None:
        return None
    stop = next((i for i in range(start + 1, len(cues)) if re.search(r"pause the video", cues[i][2], re.I)), None)
    if stop is None:
        return None
    text = " ".join(c[2] for c in cues[start + 1:stop])
    # "One. <question> Two. <question> ... And five. <question>" (a number word right after a sentence end).
    qs = [q.strip() for q in re.split(rf"(?:^|(?<=[?.!]))\s*(?:And\s+)?{NUM}\.\s+", text, flags=re.I) if q.strip()]
    return {"t": round(cues[stop][0], 2), "start": round(cues[start][0], 2), "questions": qs} if qs else None


GH = "/opt/homebrew/bin/gh"


def gh(path: str, raw: bool = False, out: Path | None = None) -> bytes:
    """GitHub API through the signed-in gh CLI (the slides repository is private)."""
    cmd = [GH, "api"] + (["-H", "Accept: application/vnd.github.raw"] if raw else []) + [path]
    body = subprocess.run(cmd, check=True, capture_output=True).stdout
    if out:
        out.write_bytes(body)
    return body


def chapter_notes(src: Path) -> dict[int, dict]:
    """Per-chapter description and timestamped sections from the series' YouTube notes
    ("### Ch N · Title" or "### Chapter N: Title", then "Description:" and a "Chapters:" code block)."""
    f = next(src.glob("*playlist content.md"), None)
    if not f:
        return {}
    out = {}
    for part in re.split(r"^### ", f.read_text(encoding="utf-8"), flags=re.M)[1:]:
        m = re.match(r"(?:Ch|Chapter)\s*(\d+)\b", part)
        if not m:
            continue
        n, info = int(m.group(1)), {}
        d = re.search(r"(?:\*\*)?Description:(?:\*\*)?\s*\n(.*?)(?:\n\s*\n)", part + "\n\n", re.S)
        if d:
            info["summary"] = re.sub(r"\\(.)", r"\1", d.group(1)).replace("**", "").strip()
        c = re.search(r"(?:\*\*)?Chapters:(?:\*\*)?\s*```\n(.*?)```", part, re.S)
        if c:
            secs = []
            for line in c.group(1).strip().splitlines():
                t = re.match(r"(?:(\d+):)?(\d+):(\d{2})\s+(.+)", line.strip())
                if t:
                    secs.append({"t": int(t.group(1) or 0) * 3600 + int(t.group(2)) * 60 + int(t.group(3)), "title": t.group(4).strip()})
            if secs:
                info["sections"] = secs
        out[n] = info
    return out


def git_blob_sha(p: Path) -> str:
    data = p.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


CHANNEL = "UCWwermfCCNVrNR6HNGKSPAw"
norm = lambda t: re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def youtube_ids(cfg: dict) -> dict[int, dict]:
    """Number -> YouTube upload. YouTube's feeds return at most 15 entries, so the playlist feed (if the
    series has one) is combined with the channel feed (newest uploads); a channel upload counts only if
    its title names the video's title (and the series' name, for a series without a playlist).
    A recording uploaded in pieces ("... (2 of 3)") is linked by its first piece; all piece ids are kept."""
    titles, out, pieces = cfg["titles"], {}, {}
    num = r"\bPart\s+([IVX]+|\d+)\b" if cfg["unit"] == "Part" else r"\bCh(?:apter)?\s*0*(\d+)"
    feeds = ([(f"playlist_id={cfg['playlist']}", False)] if cfg.get("playlist") else []) + [(f"channel_id={CHANNEL}", True)]
    for q, strict in feeds:
        xml = curl(f"https://www.youtube.com/feeds/videos.xml?{q}").decode()
        for m in re.finditer(r"<entry>[\s\S]*?<yt:videoId>(.*?)</yt:videoId>[\s\S]*?<title>(.*?)</title>[\s\S]*?<published>(.*?)</published>", xml):
            title = m.group(2).replace("&amp;", "&")
            n = re.search(num, title, re.I)
            if not n:
                continue
            k = ROMAN.get(n.group(1).upper()) or (int(n.group(1)) if n.group(1).isdigit() else None)
            if not k:
                continue
            if strict and (k not in titles or norm(titles[k]) not in norm(title) or (cfg.get("name") and norm(cfg["name"]) not in norm(title))):
                continue
            pc = re.search(r"\((\d+)\s*of\s*(\d+)\)", title)
            if pc:
                pieces.setdefault(k, {})[int(pc.group(1))] = (m.group(1), int(pc.group(2)))
                if int(pc.group(1)) != 1:
                    continue
            if k not in out:
                out[k] = {"id": m.group(1), "date": m.group(3)[:10]}
    for k, ps in pieces.items():
        if k in out and ps.get(1) and ps[1][0] == out[k]["id"] and len(ps) == ps[1][1]:
            out[k]["pieces"] = [ps[i][0] for i in sorted(ps)]
    return out


def youtube_notes(src: Path, cfg: dict) -> dict[int, dict]:
    """Per-video description and sections from YouTube upload notes (one <...>_YouTube.txt per video:
    TITLE, DESCRIPTION with a "Chapters" list of timestamps, TAGS). The description's second paragraph
    is the summary; the first names the book and authors."""
    out = {}
    for f in sorted(src.glob("*_YouTube.txt")):
        m = re.search(cfg["number"], f.name)
        if not m:
            continue
        text = f.read_text(encoding="utf-8").replace("\r", "")
        desc = re.search(r"^DESCRIPTION\s*\n(.*?)(?:^TAGS\b|\Z)", text, re.S | re.M)
        paras = [p.strip() for p in re.split(r"\n\s*\n", desc.group(1) if desc else "") if p.strip()]
        info = {}
        if len(paras) > 1:
            info["summary"] = " ".join(paras[1].split())
        ch = re.search(r"^Chapters\s*\n(.*?)(?:\n\s*\n|\Z)", text, re.S | re.M)
        secs = []
        for line in (ch.group(1).splitlines() if ch else []):
            t = re.match(r"(?:(\d+):)?(\d+):(\d{2})\s+(.+)", line.strip())
            # The opening title card ("0:00 Part I: Language Models") is not a section.
            if t and not re.match(r"Part\s+[IVX\d]+\b", t.group(4)):
                secs.append({"t": int(t.group(1) or 0) * 3600 + int(t.group(2)) * 60 + int(t.group(3)), "title": t.group(4).strip()})
        if secs:
            info["sections"] = secs
        out[int(m.group(1))] = info
    return out


def local_slides(key: str, cfg: dict, src: Path, series: dict, dry: bool) -> list[str]:
    """Slide decks from the series folder (<...>_PartN_Slides.pdf): copied when new or changed."""
    import filecmp
    from pypdf import PdfReader
    changes, decks = [], []
    for pdf in sorted(src.glob(f"*{cfg['slides_local']}")):
        m = re.search(cfg["number"], pdf.name)
        if not m:
            continue
        n = int(m.group(1))
        p = ROOT / "data/videos" / key / "slides" / f"{stem(cfg, n)}.pdf"
        if not p.exists() or not filecmp.cmp(pdf, p, shallow=False):
            changes.append(f"slides {stem(cfg, n)} {'updated' if p.exists() else 'added'}")
            if not dry:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(pdf.read_bytes())
        decks.append({"chapter": n, "title": cfg["titles"].get(n, f"{cfg['unit']} {n}"), "pdf": f"/data/videos/{key}/slides/{p.name}", "slides": len(PdfReader(pdf).pages)})
    series["slides"] = sorted(decks, key=lambda d: d["chapter"])
    return changes


def recordings(src: Path, cfg: dict) -> list[tuple[int, Path, Path, list[Path]]]:
    """(number, mp4, srt, pieces) for every captioned recording. The mp4 is named after its SRT; if it is
    missing but pieces exist (..._1of3_..., ..._2of3_...), they are joined into it when it is added."""
    num, piece = re.compile(cfg["number"]), re.compile(r"_(\d+)of(\d+)_")
    mp4s = [p for p in src.glob("*.mp4") if num.search(p.name)]
    out = []
    for srt in sorted(src.glob("*.srt")):
        m = num.search(srt.name)
        if not m:
            continue
        n = int(m.group(1))
        pieces = sorted((p for p in mp4s if piece.search(p.name) and int(num.search(p.name).group(1)) == n), key=lambda p: int(piece.search(p.name).group(1)))
        out.append((n, srt.with_suffix(".mp4"), srt, pieces))
    for p in mp4s:
        if not piece.search(p.name) and not p.with_suffix(".srt").exists():
            print(f"skip {p.name}: no captions file {p.with_suffix('.srt').name}", file=sys.stderr)
    return out


def join(pieces: list[Path], out: Path) -> None:
    """Joins pieces of one recording without re-encoding (same codecs and settings)."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("".join(f"file '{p}'\n" for p in pieces))
    run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f.name, "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart", str(out)])
    Path(f.name).unlink()


def thumbnail(cfg: dict, src: Path, n: int, out: Path, video: Path | None = None) -> bool:
    """Artwork for video n: Thumbnails/Thumbnail_ChNN.png, else the first slide of its deck, else a frame."""
    from PIL import Image
    png = src / "Thumbnails" / f"Thumbnail_Ch{n:02d}.png"
    deck = next((p for p in src.glob(f"*{cfg.get('slides_local') or '.none'}") if (m := re.search(cfg["number"], p.name)) and int(m.group(1)) == n), None)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not png.exists() and deck:
        png = Path(tempfile.mkdtemp()) / "slide.png"
        run(["/usr/bin/sips", "-s", "format", "png", str(deck), "--out", str(png)])
    if png.exists():
        Image.open(png).convert("RGB").resize((640, 360), Image.LANCZOS).save(out, "WEBP", quality=82, method=6)
        return True
    if video:
        run([FFMPEG, "-v", "error", "-y", "-ss", "5", "-i", str(video), "-frames:v", "1", "-vf", "scale=640:360", str(out)])
        return True
    return False


def sync_slides(key: str, cfg: dict, series: dict, dry: bool) -> list[str]:
    """Chapter decks from the slides repository: download new or changed PDFs (compared by git blob sha)."""
    api = f"repos/{cfg['slides_repo']}/contents/{cfg['slides_path']}"
    listing = json.loads(gh(f"{api}/pdf"))
    readme = gh(f"{api}/README.md", raw=True).decode()
    counts = {int(m.group(1)): int(m.group(2)) for m in re.finditer(r"^\|\s*(\d+)\s*\|[^|]*\|\s*(\d+)\s*\|", readme, re.M)}
    dest = ROOT / "data/videos" / key / "slides"
    changes, decks = [], []
    for f in sorted(listing, key=lambda x: x["name"]):
        m = re.fullmatch(r"ch(\d+)\.pdf", f["name"])
        if not m:
            continue
        n = int(m.group(1))
        p = dest / f["name"]
        if not p.exists() or git_blob_sha(p) != f["sha"]:
            changes.append(f"slides ch{n:02d} {'updated' if p.exists() else 'added'}")
            if not dry:
                dest.mkdir(parents=True, exist_ok=True)
                gh(f"{api}/pdf/{f['name']}", raw=True, out=p)
        decks.append({"chapter": n, "title": cfg["titles"].get(n, f"Chapter {n}"), "pdf": f"/data/videos/{key}/slides/{f['name']}", "slides": counts.get(n, 0)})
    series["slides"] = decks
    return changes


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--series", default="deep-learning-foundations", choices=SERIES)
    ap.add_argument("--source", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-upload", action="store_true", help="skip Hugging Face (files already there)")
    ap.add_argument("--replace", action="store_true",
                    help="re-process videos already on the site (new versions of the recordings); pieces are joined again, "
                         "thumbnails redrawn, and Hugging Face stores only the files that changed")
    args = ap.parse_args()
    key, cfg = args.series, SERIES[args.series]
    src = args.source or cfg["source"]
    unit = cfg["unit"]

    data = json.loads(VIDEOS_JSON.read_text())
    series = next(i for i in data["items"] if i.get("slug") == key)
    vids = {v["chapter"]: v for v in series.get("videos", []) if v.get("chapter")}
    yt = youtube_ids(cfg)
    report = local_slides(key, cfg, src, series, args.dry_run) if cfg.get("slides_local") else sync_slides(key, cfg, series, args.dry_run)

    todo = []
    for n, mp4, srt, pieces in recordings(src, cfg):
        if vids.get(n, {}).get("video") and not args.replace:
            continue
        if not mp4.exists() and not pieces:
            print(f"skip {srt.name}: no recording {mp4.name}", file=sys.stderr)
            continue
        todo.append((n, mp4, srt, pieces))

    # Thumbnails for every planned video (upcoming ones are listed on the page with theirs).
    if not args.dry_run:
        for n in sorted(set(cfg["titles"]) | set(vids)):
            out = ROOT / "img/videos" / key / f"{stem(cfg, n)}.webp"
            if (args.replace or not out.exists()) and thumbnail(cfg, src, n, out):
                report.append(f"thumbnail {out.name}")

    if todo and not args.dry_run:
        from huggingface_hub import HfApi

        api = HfApi()
        api.create_repo(cfg["dataset"], repo_type="dataset", private=False, exist_ok=True)
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "README.md").write_text(cfg["card"])
            for n, mp4, srt, pieces in todo:
                if pieces and (args.replace or not mp4.exists()):
                    join(pieces, mp4)
                    report.append(f"joined {len(pieces)} pieces into {mp4.name}")
                run([FFMPEG, "-v", "error", "-y", "-i", str(mp4), "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart", str(d / mp4.name)])
                (d / srt.name).write_bytes(srt.read_bytes())
            if not args.no_upload:
                c = api.upload_folder(repo_id=cfg["dataset"], repo_type="dataset", folder_path=str(d),
                                      commit_message=("Updated lectures: " if args.replace else "Lectures: ") + ", ".join(f"{unit.lower()} {n}" for n, *_ in todo))
                print("uploaded:", c.commit_url)
            for n, mp4, srt, _ in todo:
                cues = parse_srt(srt.read_text(encoding="utf-8-sig"))
                vtt = ROOT / "data/videos" / key / f"{stem(cfg, n)}.en.vtt"
                vtt.parent.mkdir(parents=True, exist_ok=True)
                vtt.write_text(to_vtt(cues))
                thumb = ROOT / "img/videos" / key / f"{stem(cfg, n)}.webp"
                if args.replace or not thumb.exists():
                    thumbnail(cfg, src, n, thumb, d / mp4.name)
                dur = float(run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(d / mp4.name)]).strip())
                v = vids.setdefault(n, {"chapter": n})
                v.update({
                    "title": cfg["titles"].get(n) or re.sub(cfg["number"], "", mp4.stem).replace("_", " ").strip(),
                    "video": f"https://huggingface.co/datasets/{cfg['dataset']}/resolve/main/{mp4.name}",
                    "captions": f"/data/videos/{key}/{vtt.name}",
                    "thumbnail": f"/img/videos/{key}/{thumb.name}",
                    "duration": round(dur, 1),
                })
                r = review(cues)
                if r:
                    v["review"] = r
                report.append(f"{unit.lower()} {n}: {v['title']} ({dur / 60:.0f} min, {len(r['questions']) if r else 0} review questions)")
    else:
        report += [f"would add {unit.lower()} {n} ({mp4.name}{f', joined from {len(p)} pieces' if not mp4.exists() else ''})" for n, mp4, _, p in todo]

    local_pieces = {n: p for n, _, _, p in recordings(src, cfg) if p}
    for n, y in yt.items():
        v = vids.setdefault(n, {"chapter": n, "title": cfg["titles"].get(n, f"{unit} {n}")})
        v["id"], v["date"] = y["id"], v.get("date") or y["date"]
        # Pieces on YouTube that match the local pieces this video was joined from: where each one starts.
        if len(y.get("pieces", [])) > 1 and len(local_pieces.get(n, [])) == len(y["pieces"]):
            t, starts = 0.0, []
            for yid, piece in zip(y["pieces"], local_pieces[n]):
                starts.append({"id": yid, "t": round(t, 3)})
                t += float(run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(piece)]).strip())
            v["youtube_pieces"] = starts
    # Sections from the notes are refreshed on every run (those past the end are dropped); a description
    # is filled in when the video has none, so an edited one on the site is kept.
    notes = youtube_notes(src, cfg) if cfg.get("notes") == "youtube-txt" else chapter_notes(src)
    for n, info in notes.items():
        if n not in vids:
            continue
        v = vids[n]
        if info.get("summary") and not v.get("summary"):
            v["summary"] = info["summary"]
        secs = [x for x in info.get("sections", []) if not v.get("duration") or x["t"] < v["duration"]]
        if secs:
            v["sections"] = secs
    for v in vids.values():
        v.setdefault("date", series.get("updated"))
    order = ["chapter", "id", "youtube_pieces", "title", "date", "summary", "video", "captions", "thumbnail", "duration", "sections", "review"]
    series["videos"] = [{k: v[k] for k in order if k in v} for _, v in sorted(vids.items())]

    print("\n".join(report) or "nothing new")
    if not args.dry_run:
        VIDEOS_JSON.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
