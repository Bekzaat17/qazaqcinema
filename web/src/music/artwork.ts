// These are illustrations, not release metadata. Reuse the same artwork across screens.
const illustrations = ["ocean", "arch", "poppies", "rain", "forest", "moon", "airport", "week_hits",
  "day_hits", "love", "shazam_kz", "night", "global", "apple_kz", "new", "nostalgia"];
const chartArt: Record<string, string> = { spotify_kz: "forest", top_kz: "arch" };
const themes: [RegExp, string][] = [
  [/аэропорт|airport|ұшақ|flight/i, "airport"],
  [/махаббат|сүйем|любов|love/i, "love"],
  [/жаңбыр|дожд|rain/i, "rain"],
  [/түн|ночь|night|алматы/i, "night"],
  [/теңіз|море|ocean/i, "ocean"],
  [/гүл|flower|көктем/i, "poppies"],
];

export function artwork(seed: string, key?: string) {
  let hash = 0;
  for (const ch of seed) hash = (Math.imul(hash, 31) + ch.charCodeAt(0)) >>> 0;
  const name = (key && chartArt[key]) ?? key ?? themes.find(([pattern]) => pattern.test(seed))?.[1]
    ?? illustrations[hash % illustrations.length];
  return new URL(`./art/${name}.webp`, import.meta.url).href;
}
