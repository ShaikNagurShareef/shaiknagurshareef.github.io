/**
 * Typed content collections. Every collection is validated at build time, so malformed
 * data (from a person or from the maintenance agent) fails the build instead of shipping.
 *
 * - data/*.json      machine-maintained data (publications, projects, profile); the agent may edit these
 * - content/*.json   locked facts (experience, education, research, people, honors); edited by hand only
 */
import { defineCollection } from "astro:content";
import { z } from "astro/zod";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const root = process.cwd();
const readJson = (rel: string): unknown => JSON.parse(readFileSync(join(root, rel), "utf8"));

const link = z.object({ label: z.string().min(1), url: z.string().min(1) });
const yearMonth = z.string().regex(/^\d{4}(-\d{2})?(-\d{2})?$/, "use YYYY, YYYY-MM or YYYY-MM-DD");

const slug = (s: string) =>
  s.toLowerCase().normalize("NFKD").replace(/[^\w\s-]/g, "").trim().replace(/\s+/g, "-").slice(0, 80);
const SUPERSCRIPT: Record<string, string> = { "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹" };
const stripHtml = (s = "") =>
  s
    .replace(/<sup>(\d+)<\/sup>/g, (_, d: string) => [...d].map((c) => SUPERSCRIPT[c]).join("")) // C<sup>2</sup>A -> C²A
    .replace(/<[^>]+>/g, "")
    .replace(/\s+/g, " ")
    .trim();

/* ---------------- publications (normalized from the legacy JSON files) ---------------- */
const PUB_SOURCES = [
  { file: "data/conferences.json", kind: "conference" },
  { file: "data/journals.json", kind: "journal" },
  { file: "data/workshops.json", kind: "workshop" },
  { file: "data/under-review.json", kind: "manuscript" },
] as const;

type RawPub = {
  url?: string; title: string; medium?: string; authors?: string; year?: string | number; new?: string;
  /** Verified links (checked against arXiv, Crossref and OpenReview): DOI, arXiv id, OpenReview forum id, official page. */
  doi?: string; arxiv?: string; openreview?: string; official?: string;
  /** Main/architecture figure (WebP under /img/papers/; a "-thumb" variant sits beside it). */
  figure?: string;
};

const ARXIV_RE = /arxiv\.org\/(?:abs|pdf)\/([0-9]{4}\.[0-9]{4,5})/i;
const OPENREVIEW_RE = /openreview\.net\/(?:forum|pdf)\?id=([A-Za-z0-9_-]+)/i;

/** Split a paper's known locations into official / arXiv / OpenReview links. */
function pubLinks(raw: RawPub) {
  const legacy = raw.url && !raw.url.startsWith("#") ? raw.url : null;
  const arxivId = raw.arxiv ?? legacy?.match(ARXIV_RE)?.[1] ?? null;
  const orId = raw.openreview ?? legacy?.match(OPENREVIEW_RE)?.[1] ?? null;
  const legacyOfficial = legacy && !ARXIV_RE.test(legacy) && !OPENREVIEW_RE.test(legacy) ? legacy : null;
  return {
    doi: raw.doi ?? null,
    official: raw.official ?? (raw.doi ? `https://doi.org/${raw.doi}` : legacyOfficial),
    arxiv: arxivId ? `https://arxiv.org/abs/${arxivId}` : null,
    openreview: orId ? `https://openreview.net/forum?id=${orId}` : null,
  };
}

function normalizePub(raw: RawPub, kind: (typeof PUB_SOURCES)[number]["kind"]) {
  const medium = stripHtml(raw.medium);
  const lower = medium.toLowerCase();
  const status =
    kind !== "manuscript" ? "published"
    : lower.startsWith("submitted") ? "submitted"
    : lower.includes("in preparation") ? "in-preparation"
    : "under-review";
  const presentation = /\boral\b/i.test(medium) ? "oral" : /\bposter\b/i.test(medium) ? "poster" : null;
  const venue = medium.replace(/\s*-\s*(Oral|Poster)\b.*$/i, "").trim();
  const links = pubLinks(raw);
  // The title links to the version of record, falling back to the preprint.
  const url = links.official ?? links.arxiv ?? links.openreview;
  return {
    id: slug(stripHtml(raw.title)),
    title: stripHtml(raw.title),
    authors: stripHtml(raw.authors),
    venue,
    year: Number(raw.year) || null,
    kind,
    status,
    presentation,
    url,
    links,
    figure: raw.figure ?? null,
    isNew: Boolean(raw.new && raw.new.trim()),
  };
}

const publications = defineCollection({
  loader: () =>
    PUB_SOURCES.flatMap(({ file, kind }) => (readJson(file) as RawPub[]).map((p) => normalizePub(p, kind))),
  schema: z.object({
    title: z.string().min(5),
    authors: z.string().min(3),
    venue: z.string(),
    year: z.number().int().min(2015).max(2030).nullable(),
    kind: z.enum(["conference", "journal", "workshop", "manuscript"]),
    status: z.enum(["published", "under-review", "submitted", "in-preparation"]),
    presentation: z.enum(["oral", "poster"]).nullable(),
    url: z.string().nullable(),
    links: z.object({
      doi: z.string().nullable(),
      official: z.url().nullable(),
      arxiv: z.url().nullable(),
      openreview: z.url().nullable(),
    }),
    figure: z.string().nullable(),
    isNew: z.boolean(),
  }),
});

/* ---------------- projects + profile (agent-maintained data) ---------------- */
const projects = defineCollection({
  loader: () => readJson("data/projects.json") as Array<{ id: string }>,
  schema: z.object({
    title: z.string(),
    stack: z.array(z.string()),
    description: z.string().min(20).max(600),
    links: z.array(link),
    date: yearMonth,
    featured: z.boolean(),
    tags: z.array(z.string()),
    source: z.enum(["manual", "github", "huggingface"]),
    stars: z.number().int().nonnegative().optional(),
    updatedAt: z.string().optional(),
  }),
});

const profile = defineCollection({
  loader: () => [{ id: "me", ...(readJson("data/profile.json") as object) }],
  schema: z.object({
    name: z.string(),
    /** Post-nominal shown after the name, e.g. "Ph.D." */
    credentials: z.string().optional(),
    headline: z.string(),
    role: z.string(),
    /** Current title, used in headlines and descriptions (matches the current Experience entry). */
    title: z.string(),
    titleOrg: z.string(),
    summary: z.string(),
    email: z.email(),
    phone: z.string(),
    location: z.string(),
    links: z.record(z.string(), z.string().nullable()),
    stats: z.object({
      papers: z.number().int(),
      citations: z.string(),
      h_index: z.number().int(),
      source: z.string(),
      as_of: z.string(),
    }),
    documents: z.record(z.string(), z.string()),
    updated: z.string(),
  }),
});

/* ---------------- locked facts ---------------- */
/** Loads an array file; `order` keeps the file's order (collections are otherwise returned sorted by id). */
const fromArray = (file: string) => () =>
  (readJson(file) as Array<{ id: string }>).map((e, order) => ({ ...e, order }));
const order = z.number().int().nonnegative();

/* ---------------- videos (content/videos.json): YouTube channel, playlists, lectures ---------------- */
const videos = defineCollection({
  loader: () => [{ id: "videos", ...(readJson("content/videos.json") as object) }],
  schema: z.object({
    channel: z.object({ id: z.string(), url: z.url() }),
    items: z.array(z.object({
      id: z.string(), kind: z.enum(["playlist", "series", "lecture"]), title: z.string(), url: z.string(), thumbnail: z.string(),
      youtube: z.url().optional(), minutes: z.number().int().optional(), updated: z.iso.date(),
      /** A series with its own page at /videos/<slug>/ (scripts/videos/add_lectures.py fills the chapters). */
      slug: z.string().optional(),
      /** What one video covers: a chapter (numbered 1, 2, ...) or a part of a book (numbered I, II, ...). */
      unit: z.enum(["Chapter", "Part"]).optional(),
      /** The series follows one of the books on this site (data/books.json id). */
      book: z.string().optional(),
      /** Planned number of chapters (the page shows progress, e.g. "8 of 20", and lists the rest as upcoming). */
      total: z.number().int().positive().optional(),
      textbook: z.object({ title: z.string(), authors: z.string(), publisher: z.string(), year: z.number().int(), doi: z.string(), url: z.url() }).optional(),
      slides: z.array(z.object({ chapter: z.number().int(), title: z.string(), pdf: z.string(), slides: z.number().int() })).optional(),
      videos: z.array(z.object({
        /** YouTube video id (absent until the chapter is on YouTube). */
        id: z.string().optional(), chapter: z.number().int().optional(), title: z.string(), date: z.iso.date(),
        /** Self-hosted copy (Hugging Face dataset) with captions; chapters without one play from YouTube. */
        video: z.url().optional(), captions: z.string().optional(), thumbnail: z.string().optional(), duration: z.number().optional(),
        review: z.object({ t: z.number(), start: z.number(), questions: z.array(z.string()).min(1) }).optional(),
        /** Description and timestamped sections (seconds), from the series' YouTube notes. */
        summary: z.string().optional(), sections: z.array(z.object({ t: z.number(), title: z.string() })).optional(),
        /** A recording that is one video here but several uploads on YouTube: each piece's id and where it
         *  starts on this video's timeline (seconds), so "Watch on YouTube" opens the right piece and time. */
        youtube_pieces: z.array(z.object({ id: z.string(), t: z.number() })).optional(),
      })).optional(),
    })),
  }),
});

/* ---------------- books (data/books.json) ---------------- */
const books = defineCollection({
  loader: fromArray("data/books.json"),
  schema: z.object({ order,
    title: z.string(), subtitle: z.string(), authors: z.string(), edition: z.string(),
    date: z.iso.date(), publisher: z.string(), doi: z.string(), url: z.url(),
    /** The book itself: a URL, or a copy served by this site (/data/books/<id>/...). */
    pdf: z.string().optional(),
    pages: z.number().int().positive(), cover: z.string(), summary: z.string(),
    parts: z.array(z.string()), facts: z.string(), keywords: z.array(z.string()),
    slides: z.object({ pdf: z.string(), pages: z.number().int().positive() }).optional(),
    /** Recorded lecture: video hosted on a Hugging Face dataset; captions and chapter/question data on the site. */
    lecture: z.object({ video: z.url(), captions: z.string(), poster: z.string(), data: z.string(), minutes: z.number().int().positive(), youtube: z.url().optional() }).optional(),
  }),
});

const experience = defineCollection({
  loader: fromArray("content/experience.json"),
  schema: z.object({ order,
    role: z.string(), org: z.string(), orgUrl: z.string().optional(), logo: z.string().optional(), location: z.string(),
    start: yearMonth, end: yearMonth.nullable(), highlights: z.array(z.string()).min(1),
  }),
});

const education = defineCollection({
  loader: fromArray("content/education.json"),
  schema: z.object({ order,
    degree: z.string(), school: z.string(), schoolUrl: z.string().optional(), logo: z.string().optional(), location: z.string(),
    start: yearMonth, end: yearMonth, expected: z.boolean(), gpa: z.string(),
    coursework: z.array(z.string()), note: z.string().optional(),
    /** Public credentials: diploma, thesis, verification page, ceremony video. */
    credentials: z.array(z.object({
      label: z.string(), url: z.string(), kind: z.enum(["document", "image", "verify", "video"]),
    })).optional(),
  }),
});

const people = defineCollection({
  loader: fromArray("content/people.json"),
  schema: z.object({ order,
    name: z.string(), role: z.string(), group: z.enum(["committee", "collaborator"]),
    photo: z.string().nullable(), links: z.array(link), note: z.string().nullable(),
  }),
});

const awards = defineCollection({
  loader: fromArray("content/awards.json"),
  schema: z.object({ order,
    title: z.string(), org: z.string(), year: z.number().int().nullable(),
    /** First year, for awards held over a range (shown as start–year). */
    startYear: z.number().int().optional(),
    category: z.enum(["research", "industry", "academic"]), detail: z.string().nullable(),
    /** Public evidence: a redacted document under /data or a section of the Recognition page. */
    url: z.string().optional(),
  }),
});

const certifications = defineCollection({
  loader: fromArray("content/certifications.json"),
  schema: z.object({
    order, title: z.string(), issuer: z.string(), url: z.string().nullable(),
    /** Issue month "YYYY-MM"; issuer-hosted verification page (Coursera, Credly); short public note. */
    date: z.string().optional(), verify: z.string().nullable().optional(), note: z.string().optional(),
    /** Issuer's badge image, shown on the home page. */
    badge: z.string().optional(),
  }),
});

const participations = defineCollection({
  loader: fromArray("content/participations.json"),
  schema: z.object({ order,
    title: z.string(), host: z.string(), location: z.string(), date: yearMonth,
    dateLabel: z.string(), url: z.string(), detail: z.string(),
  }),
});

const news = defineCollection({
  loader: fromArray("content/news.json"),
  schema: z.object({ order, date: yearMonth, text: z.string() }),
});

const skills = defineCollection({
  loader: () => (readJson("content/skills.json") as Array<{ group: string }>).map((g, order) => ({ id: slug(g.group), order, ...g })),
  schema: z.object({ order, group: z.string(), items: z.array(z.string()) }),
});

const research = defineCollection({
  loader: () => [{ id: "research", ...(readJson("content/research.json") as object) }],
  schema: z.object({
    dissertation: z.object({
      title: z.string(), advisor: z.string(), status: z.string(), summary: z.string(),
      /** Full text: the PDF stays out of git (private/) until released by scripts/release_dissertation.py. */
      document: z.object({ path: z.string(), released: z.boolean(), releasedOn: z.string().nullable() }).optional(),
      /** Public records of the dissertation (GSU ScholarWorks handle, DOI once minted). */
      links: z.array(link).optional(),
      defensePhotos: z.array(z.object({ src: z.string(), alt: z.string(), caption: z.string(), focus: z.enum(["left", "center", "right"]).optional() })).optional(),
      /** Public defense (announced on the site until it ends). Times include the UTC offset. */
      defense: z.object({
        start: z.iso.datetime({ offset: true }), end: z.iso.datetime({ offset: true }),
        venue: z.string(), address: z.string(), mapUrl: z.url(),
        teamsUrl: z.url(), meetingId: z.string(), passcode: z.string(),
      }).optional(),
      scale: z.object({ domains: z.number(), benchmarks: z.number(), architectures: z.number() }),
      stages: z.array(z.object({
        id: z.string(), n: z.number().int(), name: z.string(), question: z.string(), methods: z.array(z.string()),
      })).length(5),
    }),
    thesis: z.object({ title: z.string(), advisor: z.string(), committee: z.array(z.string()).optional(), year: z.number(), summary: z.string(), links: z.array(link) }),
    themes: z.array(z.object({ title: z.string(), text: z.string() })),
  }),
});

/* Recognition: media coverage and awards with public evidence (content/recognition.json). */
const linkItem = z.object({ label: z.string(), url: z.string() });
const recognition = defineCollection({
  loader: () => [{ id: "recognition", ...(readJson("content/recognition.json") as object) }],
  schema: z.object({
    media: z.array(z.object({
      group: z.enum(["press", "ust"]), source: z.string(), kind: z.string(), date: z.string().optional(),
      title: z.string(), url: z.url(), quote: z.string().optional(),
      /** The same story republished by other outlets (shown on one card). */
      also: z.array(linkItem).optional(),
    })),
    awards: z.array(z.object({
      id: z.string(), title: z.string(), org: z.string(), date: z.string(), summary: z.string(),
      /** Section on the Recognition page. */
      category: z.enum(["competition", "academic", "industry"]),
      evidence: z.array(linkItem),
      /** Photos (lightbox); `source` credits and links the original post. */
      images: z.array(z.object({ src: z.string(), caption: z.string(), source: linkItem.optional() })),
      /** Short self-hosted videos (vertical reels), played in place; `source` links the original. */
      reels: z.array(z.object({ src: z.string(), poster: z.string(), caption: z.string(), source: linkItem })).optional(),
      /** A YouTube recording with named clips (seconds); played in place, loaded only on demand. */
      video: z.object({
        id: z.string(), title: z.string(), poster: z.string(),
        clips: z.array(z.object({ label: z.string(), start: z.number().int(), end: z.number().int().optional() })).min(1),
      }).optional(),
    })),
    profiles: z.array(linkItem),
  }),
});

const service = defineCollection({
  loader: () => [{ id: "service", ...(readJson("content/service.json") as object) }],
  schema: z.object({
    summary: z.string(),
    /** count is null while a reviewing cycle is still active (assignments not final). */
    conferences: z.array(z.object({
      name: z.string(), count: z.number().int().nullable(), url: z.string().nullable(), active: z.boolean().optional(),
    })),
    journals: z.array(z.object({ name: z.string(), count: z.number().int(), url: z.string().nullable() })),
    /** Reviewer invitations received (counted from invitation emails; not published). */
    invitations: z.object({ total: z.number().int(), since: z.number().int(), journals: z.number().int() }).optional(),
  }),
});

export const collections = { recognition,
  publications, projects, profile, experience, education, people, awards,
  certifications, participations, news, skills, research, service, books, videos,
};
