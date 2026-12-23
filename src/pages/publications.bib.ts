import type { APIRoute } from "astro";
import { getCollection } from "astro:content";
import { getPublications } from "../lib/pubs";
import { bookBibtex } from "../lib/bibtex";

/** All publications as one BibTeX file, generated at build time. */
export const GET: APIRoute = async () => {
  const pubs = await getPublications();
  const books = (await getCollection("books")).map((b) => bookBibtex(b.data));
  const header = `% Nagur Shareef Shaik, publications (${books.length + pubs.length} entries)\n% Generated from https://shaiknagurshareef.github.io/publications/\n\n`;
  return new Response(header + [...books, ...pubs.map((p) => p.bibtex)].join("\n\n") + "\n", {
    headers: { "Content-Type": "application/x-bibtex; charset=utf-8" },
  });
};
