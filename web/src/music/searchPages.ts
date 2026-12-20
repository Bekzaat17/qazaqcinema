import type { SongHit, Track } from "./api";

export const FIRST_PAGE = 10;
export const PAGE_STEP = 20;
const MAX_RESULTS = 50;

export function searchPage(query: string, local: Track[], limit: number, exhausted: boolean) {
  const external = query.length >= 3 && query.length <= 120 && !local.some(t => t.exact_match);
  return {
    external,
    needed: external ? Math.max(0, limit - local.length) : 0,
    more: limit < MAX_RESULTS && (local.length > limit || (external && !exhausted)),
  };
}

// Токены выдаются заново при каждом ответе. Сохраняем идентификаторы строк,
// которые уже отображены и могут быть добавлены в библиотеку в этот момент.
export function mergeHits(current: SongHit[], incoming: SongHit[], limit: number): SongHit[] {
  const rows = new Map<string, SongHit>();
  for (const item of [...current, ...incoming]) {
    const key = JSON.stringify([item.performer, item.title]);
    if (!rows.has(key)) rows.set(key, item);
  }
  return Array.from(rows.values()).slice(0, limit);
}
