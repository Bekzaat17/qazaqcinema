import type { SongHit, Track } from "./api";

export const FIRST_PAGE = 10;
export const PAGE_STEP = 20;
const MAX_RESULTS = 50;

export function searchPage(query: string, local: Track[], limit: number, exhausted: boolean) {
  const external = query.length >= 3 && query.length <= 120 && !local.some(t => t.specific_match);
  const matches = local.filter(t => !t.suggestion);
  const suggestions = matches.length ? [] : local.slice(0, FIRST_PAGE);
  return {
    matches, suggestions, external,
    needed: external ? Math.max(0, limit - matches.length) : 0,
    more: limit < MAX_RESULTS && (matches.length > limit || (external && !exhausted)),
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
  const results = Array.from(rows.values());
  const strong = results.filter(item => !item.suggestion);
  return (strong.length ? strong : results).slice(0, limit);
}

// Повторяем только короткую паузу и только один раз на действие слушателя.
export function retryPlan(seconds: number, repeated: boolean) {
  if (seconds <= 0) return null;
  return {
    automatic: !repeated && seconds <= 10,
    delayMs: seconds * 1000 + Math.random() * 1500,
  };
}
