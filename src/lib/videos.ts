/** Labels for lecture series in content/videos.json: one video per chapter (1, 2, ...) or per part of a book (I, II, ...). */
type Series = { unit?: "Chapter" | "Part"; total?: number; videos?: { review?: unknown }[] };
const ROMAN = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"];

export const unitOf = (s: Series) => s.unit ?? "Chapter";
export const unitsOf = (s: Series) => (unitOf(s) === "Part" ? "parts" : "chapters");
/** "Chapter 4", "Part II". */
export const videoLabel = (s: Series, n?: number) => `${unitOf(s)} ${unitOf(s) === "Part" ? ROMAN[n ?? 0] || String(n) : String(n)}`;
/** "8 of 20" while the series is incomplete, else "20". */
export const progress = (s: Series) => { const n = s.videos?.length ?? 0; return s.total && n < s.total ? `${n} of ${s.total}` : String(n); };
/** "captions and slides", "captions, review questions and slides". */
export const features = (s: Series & { slides?: unknown[] }) => {
  const f = ["captions", ...(s.videos?.some((v) => v.review) ? ["review questions"] : []), ...(s.slides?.length ? ["slides"] : [])];
  return f.length > 1 ? `${f.slice(0, -1).join(", ")} and ${f.at(-1)}` : f[0];
};
