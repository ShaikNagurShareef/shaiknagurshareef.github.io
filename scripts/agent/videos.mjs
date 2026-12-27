/**
 * Videos: keeps the YouTube playlists in content/videos.json current from YouTube's public RSS feeds
 * (no API key, no model).
 *
 * Lecture series (items with a `slug`, shown at /videos/<slug>/): every "ChapterNN ..." upload in the
 * playlist becomes a chapter. Existing chapters only gain their YouTube id; their titles, self-hosted
 * video, captions and review questions (written by scripts/videos/add_lectures.py) are never changed.
 * A chapter that is only on YouTube plays from YouTube on the page until the script hosts it; it is
 * listed for review so the recording gets added with captions and review questions.
 *
 * A self-hosted series (kind "series", e.g. one lecture per part of a book) is matched against the channel's
 * uploads and, when its `youtube` URL names a playlist, that playlist's videos: an upload belongs to it if
 * its title names the series, the number ("Part II", "Chapter 4") and that video's title. A recording
 * uploaded in pieces ("(2 of 3)") is linked by its first piece; the piece times come from add_lectures.py.
 *
 * Other playlists: videos merged by id. New uploads on the channel that no listed playlist or lecture
 * covers are reported for review.
 */
import { writeFileSync, existsSync, mkdirSync } from "node:fs";
import { readJson, writeJson, http, today } from "./lib.mjs";

const FILE = "content/videos.json";
const feed = (q) => `https://www.youtube.com/feeds/videos.xml?${q}`;
const ROMAN = { I: 1, II: 2, III: 3, IV: 4, V: 5, VI: 6, VII: 7, VIII: 8, IX: 9, X: 10 };
const decode = (s) => s.replace(/&amp;/g, "&").replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&lt;/g, "<").replace(/&gt;/g, ">");

async function entries(q) {
  const res = await http(feed(q), { retries: 2 });
  if (!res.ok) throw new Error(`YouTube feed ${q}: HTTP ${res.status}`);
  const xml = await res.text();
  return [...xml.matchAll(/<entry>[\s\S]*?<yt:videoId>(.*?)<\/yt:videoId>[\s\S]*?<title>(.*?)<\/title>[\s\S]*?<published>(.*?)<\/published>[\s\S]*?<\/entry>/g)]
    .map((m) => {
      const raw = decode(m[2]).trim();
      const ch = raw.match(/\bCh(?:apter)?\s*0*(\d+)\b/i);
      const part = raw.match(/\bPart\s+([IVX]+|\d+)\b/i);
      const piece = raw.match(/\((\d+)\s*of\s*\d+\)/i);
      const rest = raw.match(/^Chapter\s*0*\d+[\s:._-]+(.*)$/i)?.[1];
      return { id: m[1], chapter: ch ? Number(ch[1]) : undefined, part: part ? ROMAN[part[1].toUpperCase()] ?? Number(part[1]) : undefined, piece: piece ? Number(piece[1]) : undefined, title: (rest ?? raw).replace(/_/g, " ").trim(), raw, date: m[3].slice(0, 10) };
    });
}

/** Saves the YouTube thumbnail on the site (no third-party image requests from visitors). */
async function saveThumb(id, path) {
  if (existsSync(path)) return true;
  const res = await http(`https://i.ytimg.com/vi/${id}/hqdefault.jpg`, { retries: 2 });
  if (!res.ok) return false;
  mkdirSync(path.replace(/\/[^/]+$/, ""), { recursive: true });
  writeFileSync(path, Buffer.from(await res.arrayBuffer()));
  return true;
}

export async function run(ctx) {
  const { changes, review, dryRun } = ctx;
  const data = readJson(FILE, null);
  if (!data) return;
  let dirty = false;
  const listed = new Set();
  const norm = (t) => t.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  // YouTube feeds return at most 15 entries: long series also look at the channel's newest uploads.
  const channel = await entries(`channel_id=${data.channel.id}`);

  for (const p of data.items.filter((i) => i.kind === "playlist")) {
    const inFeed = await entries(`playlist_id=${p.id}`);
    if (!inFeed.length) { review.push(`YouTube playlist "${p.title}" returned no videos (removed or made private?).`); continue; }
    const titleOf = (n) => p.slides?.find((d) => d.chapter === n)?.title ?? p.videos?.find((x) => x.chapter === n)?.title;
    // A channel upload belongs to the series if it names a chapter number and that chapter's title.
    const extra = p.slug && inFeed.length >= 15
      ? channel.filter((v) => v.chapter && !inFeed.some((x) => x.id === v.id) && titleOf(v.chapter) && norm(v.raw).includes(norm(titleOf(v.chapter))))
      : [];
    const vids = [...inFeed, ...extra];
    vids.forEach((v) => listed.add(v.id));
    p.videos ??= [];
    const added = [];

    for (const v of vids) {
      const have = p.videos.find((x) => x.id === v.id) ?? (p.slug && v.chapter ? p.videos.find((x) => x.chapter === v.chapter) : undefined);
      if (have) {
        if (!have.id) { have.id = v.id; dirty = true; changes.push(`"${p.title}": chapter ${have.chapter} linked to YouTube (${v.id})`); }
        continue;
      }
      const entry = p.slug && v.chapter ? { chapter: v.chapter, id: v.id, title: titleOf(v.chapter) ?? v.title, date: v.date } : { id: v.id, title: v.title, date: v.date };
      if (p.slug && v.chapter && !dryRun) {
        // The series' own chapter artwork when it exists, else YouTube's thumbnail saved on the site.
        const own = `img/videos/${p.slug}/ch${String(v.chapter).padStart(2, "0")}.webp`;
        const thumb = existsSync(own) ? own : `img/videos/${p.slug}/yt-${v.id}.jpg`;
        if (existsSync(own) || (await saveThumb(v.id, thumb))) entry.thumbnail = "/" + thumb;
      }
      p.videos.push(entry);
      added.push(entry);
    }
    if (p.slug) p.videos.sort((a, b) => (a.chapter ?? 999) - (b.chapter ?? 999));

    // Only a playlist feed below the 15-entry cap is complete enough to say a video was removed.
    for (const x of inFeed.length < 15 ? p.videos : []) {
      if (x.id && !listed.has(x.id)) review.push(`"${p.title}": "${x.title}" (https://youtu.be/${x.id}) is no longer in the YouTube playlist; it is still on the site.`);
    }
    if (added.length) {
      changes.push(`"${p.title}": ${added.length} new on YouTube (${added.map((v) => (v.chapter ? `chapter ${v.chapter}: ` : "") + v.title).join("; ")})`);
      p.updated = today();
      dirty = true;
    }
    if (p.slug) {
      for (const x of p.videos.filter((v) => v.chapter && !v.video)) {
        review.push(`"${p.title}" chapter ${x.chapter} (${x.title}) plays from YouTube only. To host it with captions, review questions and slides, put the recording in the series folder and run scripts/videos/add_lectures.py on the Mac.`);
      }
    }

    // Playlist thumbnail.
    const thumb = p.thumbnail?.replace(/^\//, "") ?? `img/videos/${p.id}.webp`;
    if (!existsSync(thumb) && !dryRun) {
      const jpg = thumb.replace(/\.webp$/, ".jpg");
      if (await saveThumb(vids[0].id, jpg)) { p.thumbnail = "/" + jpg; dirty = true; }
    }
  }

  // Self-hosted series: matched against the channel's uploads and the series' playlist, if it has one.
  for (const p of data.items.filter((i) => i.kind === "series" && i.slug)) {
    const list = p.youtube?.match(/[?&]list=([\w-]+)/)?.[1];
    const inList = list ? await entries(`playlist_id=${list}`) : [];
    if (list && !inList.length) review.push(`YouTube playlist of "${p.title}" returned no videos (removed or made private?).`);
    const uploads = [...inList, ...channel.filter((v) => !inList.some((x) => x.id === v.id))];
    const isPart = p.unit === "Part";
    const name = norm(p.title.split(" — ")[0]);
    // Titles of planned videos: slide decks, recorded videos, or the parts of the book the series follows.
    const parts = p.book ? (readJson("data/books.json", []).find((b) => b.id === p.book)?.parts ?? []) : [];
    const titleOf = (n) => p.slides?.find((d) => d.chapter === n)?.title ?? p.videos?.find((x) => x.chapter === n)?.title ?? (isPart ? parts[n - 1]?.split(":")[0] : undefined);
    const label = (n) => (isPart ? `part ${Object.keys(ROMAN)[n - 1] ?? n}` : `chapter ${n}`);
    p.videos ??= [];
    const added = [];
    for (const v of uploads) {
      const n = isPart ? v.part : v.chapter;
      if (!n || !norm(v.raw).includes(name) || !titleOf(n) || !norm(v.raw).includes(norm(titleOf(n)))) continue;
      listed.add(v.id);
      if (v.piece && v.piece !== 1) continue;
      const have = p.videos.find((x) => x.id === v.id || x.chapter === n);
      if (have) {
        if (!have.id) { have.id = v.id; dirty = true; changes.push(`"${p.title}": ${label(n)} linked to YouTube (${v.id})`); }
        continue;
      }
      const entry = { chapter: n, id: v.id, title: titleOf(n), date: v.date };
      const own = `img/videos/${p.slug}/${isPart ? `part${n}` : `ch${String(n).padStart(2, "0")}`}.webp`;
      if (!dryRun) {
        const thumb = existsSync(own) ? own : `img/videos/${p.slug}/yt-${v.id}.jpg`;
        if (existsSync(own) || (await saveThumb(v.id, thumb))) entry.thumbnail = "/" + thumb;
      }
      p.videos.push(entry);
      added.push(entry);
    }
    p.videos.sort((a, b) => (a.chapter ?? 999) - (b.chapter ?? 999));
    if (added.length) {
      changes.push(`"${p.title}": ${added.length} new on YouTube (${added.map((v) => `${label(v.chapter)}: ${v.title}`).join("; ")})`);
      p.updated = today();
      dirty = true;
    }
    for (const x of p.videos.filter((v) => v.chapter && !v.video)) {
      review.push(`"${p.title}" ${label(x.chapter)} (${x.title}) plays from YouTube only. To host it with captions and slides, put the recording in the series folder and run scripts/videos/add_lectures.py --series ${p.slug} on the Mac.`);
    }
  }

  // Uploads on the channel that no listed playlist or lecture covers.
  const covered = new Set([...listed, ...data.items.map((i) => i.youtube?.match(/(?:youtu\.be\/|v=)([\w-]{11})/)?.[1]).filter(Boolean)]);
  const recent = channel.filter((v) => v.date >= "2026-12-01" && !covered.has(v.id));
  for (const v of recent) review.push(`New YouTube upload not on the site: "${v.title}" (${v.date}, https://youtu.be/${v.id}). Add it to a playlist or to content/videos.json.`);

  if (dirty && !dryRun) writeJson(FILE, data);
}
