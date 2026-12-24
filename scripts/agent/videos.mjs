/**
 * Videos: keeps the YouTube playlists in content/videos.json current from YouTube's public RSS feeds
 * (no API key, no model). For each playlist: its videos (titles and dates), the latest one, and a
 * thumbnail if missing. New uploads on the channel that are in no listed playlist are reported for review.
 * Hand-written titles and the lecture entries are never changed.
 */
import { writeFileSync, existsSync } from "node:fs";
import { readJson, writeJson, http, today } from "./lib.mjs";

const FILE = "content/videos.json";
const feed = (q) => `https://www.youtube.com/feeds/videos.xml?${q}`;
const decode = (s) => s.replace(/&amp;/g, "&").replace(/&#39;/g, "'").replace(/&quot;/g, '"').replace(/&lt;/g, "<").replace(/&gt;/g, ">");
/** "Chapter01 The Deep Learning Revolution" -> "Chapter 1: The Deep Learning Revolution" */
const clean = (t) => decode(t).replace(/^Chapter\s*0*(\d+)\s+/i, "Chapter $1: ").trim();

async function entries(q) {
  const res = await http(feed(q), { retries: 2 });
  if (!res.ok) throw new Error(`YouTube feed ${q}: HTTP ${res.status}`);
  const xml = await res.text();
  return [...xml.matchAll(/<entry>[\s\S]*?<yt:videoId>(.*?)<\/yt:videoId>[\s\S]*?<title>(.*?)<\/title>[\s\S]*?<published>(.*?)<\/published>[\s\S]*?<\/entry>/g)]
    .map((m) => ({ id: m[1], title: clean(m[2]), date: m[3].slice(0, 10) }));
}

export async function run(ctx) {
  const { changes, review, dryRun } = ctx;
  const data = readJson(FILE, null);
  if (!data) return;
  let dirty = false;
  const listed = new Set();

  for (const p of data.items.filter((i) => i.kind === "playlist")) {
    const vids = await entries(`playlist_id=${p.id}`);
    if (!vids.length) { review.push(`YouTube playlist "${p.title}" returned no videos (removed or made private?).`); continue; }
    vids.forEach((v) => listed.add(v.id));
    const before = new Set((p.videos ?? []).map((v) => v.id));
    const added = vids.filter((v) => !before.has(v.id));
    if (added.length || vids.length !== (p.videos ?? []).length) {
      changes.push(`YouTube playlist "${p.title}": ${vids.length} videos${added.length ? ` (new: ${added.map((v) => v.title).join("; ")})` : ""}`);
      p.videos = vids;
      p.updated = today();
      dirty = true;
    }
    // Thumbnail saved on the site (no third-party image requests from visitors).
    const thumb = p.thumbnail?.replace(/^\//, "") ?? `img/videos/${p.id}.webp`;
    if (!existsSync(thumb) && !dryRun) {
      const res = await http(`https://i.ytimg.com/vi/${vids[0].id}/hqdefault.jpg`, { retries: 2 });
      if (res.ok) {
        const jpg = thumb.replace(/\.webp$/, ".jpg");
        writeFileSync(jpg, Buffer.from(await res.arrayBuffer()));
        p.thumbnail = "/" + jpg;
        dirty = true;
      }
    }
  }

  // Uploads on the channel that no listed playlist or lecture covers.
  const covered = new Set([...listed, ...data.items.map((i) => i.youtube?.match(/(?:youtu\.be\/|v=)([\w-]{11})/)?.[1]).filter(Boolean)]);
  const recent = (await entries(`channel_id=${data.channel.id}`)).filter((v) => v.date >= "2026-12-01" && !covered.has(v.id));
  for (const v of recent) review.push(`New YouTube upload not on the site: "${v.title}" (${v.date}, https://youtu.be/${v.id}). Add it to a playlist or to content/videos.json.`);

  if (dirty && !dryRun) writeJson(FILE, data);
}
