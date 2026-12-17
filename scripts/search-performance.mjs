// Node 20+. GOOGLE_APPLICATION_CREDENTIALS points to a local read-only GSC key.
// Usage: node scripts/search-performance.mjs [7|28]
import { readFileSync } from "node:fs";
import { sign } from "node:crypto";

const days = Number(process.argv[2] ?? 28);
if (![7, 28].includes(days)) throw Error("Choose a 7 or 28 day window");
const site = "https://qazaqcinema.kz/";
const encode = data => Buffer.from(JSON.stringify(data)).toString("base64url");

async function authorize() {
  const key = JSON.parse(readFileSync(process.env.GOOGLE_APPLICATION_CREDENTIALS, "utf8"));
  const aud = "https://oauth2.googleapis.com/token";
  const iat = Math.floor(Date.now() / 1000);
  const claims = { iss: key.client_email, aud, iat, exp: iat + 600,
    scope: "https://www.googleapis.com/auth/webmasters.readonly" };
  const msg = encode({ alg: "RS256", typ: "JWT" }) + "." + encode(claims);
  const assertion = msg + "." + sign("sha256", Buffer.from(msg), key.private_key).toString("base64url");
  const response = await fetch(aud, { method: "POST", redirect: "error",
    body: new URLSearchParams({grant_type: "urn:ietf:params:oauth:grant-type:jwt-bearer", assertion}) });
  if (!response.ok) throw Error("Google OAuth " + response.status);
  return (await response.json()).access_token;
}

const token = await authorize();
async function api(path, data) {
  const response = await fetch("https://www.googleapis.com/webmasters/v3/sites" + path, {
    method: data ? "POST" : "GET", redirect: "error", signal: AbortSignal.timeout(30000),
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
    body: JSON.stringify(data)
  });
  if (!response.ok) throw Error("Search Console HTTP " + response.status);
  return response.json();
}

const sites = (await api("")).siteEntry?.map(x => x.siteUrl) ?? [];
const property = [site, "sc-domain:qazaqcinema.kz"].find(x => sites.includes(x));
if (!property) throw Error("No Search Console access to qazaqcinema.kz");
const url = "/" + encodeURIComponent(property) + "/searchAnalytics/query";
const now = Date.now();
const date = n => new Date(now - n * 86400000).toISOString().slice(0, 10);
const groups = {
  "Весь сайт": null,
  "Мультфильмы": "мул[ь]?т|мүлт|mult|cartoon",
  "Disney / Pixar": "дисне|disney|pixar|пиксар",
  "Аниме": "аниме|анимэ|anime",
  "Кино и сериалы": "фил[ь]?м|кино|сериал|kino|movie",
  "Бренд": "qaza[qk] ?cinema|[қк]аза[қк] ?синема|qazaqcinema_bot"
};
for (const offset of [days, 0]) {
  const period = { startDate: date(offset + days + 2), endDate: date(offset + 3) };
  console.log(period.startDate, "—", period.endDate, "· Группы могут пересекаться");
  const totals = [];
  for (const [group, expression] of Object.entries(groups)) {
    const filters = expression ? [{ dimension: "query", operator: "includingRegex", expression }] : [];
    const data = await api(url, { ...period, ...(filters.length ? { dimensionFilterGroups: [{ filters }] } : {}) });
    const row = data.rows?.[0];
    totals.push({ group, impressions: row?.impressions, clicks: row?.clicks,
      ctr: row && (row.ctr * 100).toFixed(1) + "%", position: row?.position.toFixed(1) });
  }
  console.table(totals);
  if (offset) continue;
  const result = await api(url, { ...period, dimensions: ["query"], rowLimit: 25000 });
  console.log("Частые запросы с CTR ниже 8% на позициях 3–15");
  console.table((result.rows ?? []).filter(r => r.impressions >= 30 && r.ctr < .08 &&
    r.position >= 3 && r.position <= 15).sort((a,b) => b.impressions - a.impressions)
    .slice(0, 12).map(r => ({ query: r.keys[0], impressions: r.impressions, clicks: r.clicks,
      ctr: (r.ctr * 100).toFixed(1) + "%", position: r.position.toFixed(1) })));
}
