"""Adds recorded lecture chapters to a video series on the site (content/videos.json) so they play in
the site's own player, like the book lecture: chapter list, captions, review questions that pause the
video, and the chapter's slides.

Deterministic, re-runnable, run on this Mac (the recordings are local files):

    set -a; . ./.env; set +a      # HF_TOKEN
    /usr/local/bin/python3 scripts/videos/add_lectures.py                 # all new chapters
    /usr/local/bin/python3 scripts/videos/add_lectures.py --dry-run       # show what would change

For each ChapterNN_<Title>.mp4 (+ .srt, + Thumbnails/Thumbnail_ChNN.png) in the series' source folder
that is not on the site yet:
  1. remux to a streamable MP4 (video + audio, moov atom first; no re-encode),
  2. upload it and the SRT to the series' public Hugging Face dataset (too large for this repository),
  3. write WebVTT captions to data/videos/<series>/chNN.en.vtt and a thumbnail to img/videos/<series>/,
  4. read the end-of-chapter review questions from the narration ("Before moving on, try these
     questions ... Pause the video"), so the player can pause there,
  5. match the chapter to its YouTube upload (playlist RSS) and record everything in content/videos.json.
It also syncs the chapter slide decks from the (private) slides repository on GitHub through the
signed-in gh CLI, downloading only new or changed PDFs; the site serves the PDFs itself.
The weekly agent (scripts/agent/videos.mjs) keeps YouTube ids and new uploads current between runs.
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
        "playlist": "PLFLOTIoYJS1Q",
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
}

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


def youtube_ids(playlist: str, titles: dict[int, str]) -> dict[int, dict]:
    """Chapter -> YouTube upload. YouTube's feeds return at most 15 entries, so the playlist feed is
    combined with the channel feed (newest uploads); a channel upload counts only if its title names
    the chapter's title."""
    out = {}
    for q, strict in ((f"playlist_id={playlist}", False), (f"channel_id={CHANNEL}", True)):
        xml = curl(f"https://www.youtube.com/feeds/videos.xml?{q}").decode()
        for m in re.finditer(r"<entry>[\s\S]*?<yt:videoId>(.*?)</yt:videoId>[\s\S]*?<title>(.*?)</title>[\s\S]*?<published>(.*?)</published>", xml):
            n = re.search(r"\bCh(?:apter)?\s*0*(\d+)", m.group(2), re.I)
            if not n or int(n.group(1)) in out:
                continue
            k = int(n.group(1))
            if strict and (k not in titles or norm(titles[k]) not in norm(m.group(2).replace("&amp;", "&"))):
                continue
            out[k] = {"id": m.group(1), "date": m.group(3)[:10]}
    return out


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
    args = ap.parse_args()
    key, cfg = args.series, SERIES[args.series]
    src = args.source or cfg["source"]

    data = json.loads(VIDEOS_JSON.read_text())
    series = next(i for i in data["items"] if i.get("slug") == key)
    vids = {v["chapter"]: v for v in series.get("videos", []) if v.get("chapter")}
    yt = youtube_ids(cfg["playlist"], cfg["titles"])
    report = sync_slides(key, cfg, series, args.dry_run)

    todo = []
    for mp4 in sorted(src.glob("Chapter[0-9][0-9]_*.mp4")):
        n = int(mp4.name[7:9])
        if vids.get(n, {}).get("video"):
            continue
        srt = mp4.with_suffix(".srt")
        if not srt.exists():
            print(f"skip {mp4.name}: no captions file {srt.name}", file=sys.stderr)
            continue
        todo.append((n, mp4, srt))

    # Thumbnails for every planned chapter (upcoming chapters are listed on the page with theirs).
    if not args.dry_run:
        from PIL import Image
        for png in sorted((src / "Thumbnails").glob("Thumbnail_Ch[0-9][0-9].png")):
            out = ROOT / "img/videos" / key / f"ch{png.stem[-2:]}.webp"
            if not out.exists():
                out.parent.mkdir(parents=True, exist_ok=True)
                Image.open(png).convert("RGB").resize((640, 360), Image.LANCZOS).save(out, "WEBP", quality=82, method=6)
                report.append(f"thumbnail {out.name}")

    if todo and not args.dry_run:
        from huggingface_hub import HfApi
        from PIL import Image

        api = HfApi()
        api.create_repo(cfg["dataset"], repo_type="dataset", private=False, exist_ok=True)
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "README.md").write_text(cfg["card"])
            for n, mp4, srt in todo:
                run([FFMPEG, "-v", "error", "-y", "-i", str(mp4), "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart", str(d / mp4.name)])
                (d / srt.name).write_bytes(srt.read_bytes())
            if not args.no_upload:
                c = api.upload_folder(repo_id=cfg["dataset"], repo_type="dataset", folder_path=str(d),
                                      commit_message="Lectures: " + ", ".join(f"chapter {n}" for n, *_ in todo))
                print("uploaded:", c.commit_url)
            for n, mp4, srt in todo:
                cues = parse_srt(srt.read_text(encoding="utf-8-sig"))
                vtt = ROOT / "data/videos" / key / f"ch{n:02d}.en.vtt"
                vtt.parent.mkdir(parents=True, exist_ok=True)
                vtt.write_text(to_vtt(cues))
                thumb_src = src / "Thumbnails" / f"Thumbnail_Ch{n:02d}.png"
                thumb = ROOT / "img/videos" / key / f"ch{n:02d}.webp"
                thumb.parent.mkdir(parents=True, exist_ok=True)
                if thumb_src.exists():
                    Image.open(thumb_src).convert("RGB").resize((640, 360), Image.LANCZOS).save(thumb, "WEBP", quality=82, method=6)
                else:
                    run([FFMPEG, "-v", "error", "-y", "-ss", "5", "-i", str(mp4), "-frames:v", "1", "-vf", "scale=640:360", str(thumb)])
                dur = float(run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(d / mp4.name)]).strip())
                v = vids.setdefault(n, {"chapter": n})
                v.update({
                    "title": cfg["titles"].get(n) or mp4.stem[10:].replace("_", " "),
                    "video": f"https://huggingface.co/datasets/{cfg['dataset']}/resolve/main/{mp4.name}",
                    "captions": f"/data/videos/{key}/ch{n:02d}.en.vtt",
                    "thumbnail": f"/img/videos/{key}/ch{n:02d}.webp",
                    "duration": round(dur, 1),
                })
                r = review(cues)
                if r:
                    v["review"] = r
                report.append(f"chapter {n}: {v['title']} ({dur / 60:.0f} min, {len(r['questions']) if r else 0} review questions)")
    else:
        report += [f"would add chapter {n} ({mp4.name})" for n, mp4, _ in todo]

    for n, y in yt.items():
        v = vids.setdefault(n, {"chapter": n, "title": cfg["titles"].get(n, f"Chapter {n}")})
        v["id"], v["date"] = y["id"], v.get("date") or y["date"]
    # Descriptions and sections from the notes (refreshed on every run; sections past the end are dropped).
    for n, info in chapter_notes(src).items():
        if n not in vids:
            continue
        v = vids[n]
        if info.get("summary"):
            v["summary"] = info["summary"]
        secs = [x for x in info.get("sections", []) if not v.get("duration") or x["t"] < v["duration"]]
        if secs:
            v["sections"] = secs
    for v in vids.values():
        v.setdefault("date", series.get("updated"))
    order = ["chapter", "id", "title", "date", "summary", "video", "captions", "thumbnail", "duration", "sections", "review"]
    series["videos"] = [{k: v[k] for k in order if k in v} for _, v in sorted(vids.items())]

    print("\n".join(report) or "nothing new")
    if not args.dry_run:
        VIDEOS_JSON.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
