import test from "node:test";
import assert from "node:assert/strict";
import { FIRST_PAGE, PAGE_STEP, searchPage, mergeHits, retryPlan } from "../src/music/searchPages.ts";

test("Порции по кнопке учитывают локальный трек в общем лимите", () => {
  const pages = [0, 1, 2].map(i => searchPage("Kendrick", [{}], FIRST_PAGE + PAGE_STEP * i));
  assert.deepEqual(pages.map(p => p.needed), [9, 29, 49]);
  assert.deepEqual(pages.map(p => p.more), [true, true, false]);
  assert.equal(searchPage("Kendrick", Array(12).fill({}), 10).needed, 0);
  assert.equal(searchPage("Kendrick", [{}], 30).more, true);
  assert.equal(searchPage("N95", [{ exact_match: true }], 10).needed, 9);
  for (const q of ["N95", "Kendrick Lamar – N95"]) {
    const counts = [10, 30, 50].map(limit => searchPage(q, [{ specific_match: true }], limit).needed);
    assert.deepEqual(counts, [9, 29, 49]);
  }
  const mixed = [{exact_match: true}, ...Array(12).fill({suggestion: true})];
  assert.equal(searchPage("Сені сүйем", mixed, 10).needed, 9);
});

test("Повторная выдача сохраняет ID добавленной песни и разные версии", () => {
  const first = { performer: "Kendrick Lamar", title: "N95", id: "one" };
  const live = { ...first, title: "N95 (Live)", id: "two" };
  assert.deepEqual(mergeHits([first], [{ ...first, id: "new" }, live], 29), [first, live]);
});

test("Похожие названия не вытесняют результаты Telegram и остаются запасным вариантом", () => {
  const similar = { title: "Shape of My Heart", suggestion: true };
  const exact = { title: "Shape of You", exact_match: true };
  const page = searchPage("Shape of You", [exact, similar], 10);
  assert.deepEqual(page.matches, [exact]);
  assert.deepEqual(page.suggestions, []);
  assert.equal(page.needed, 9);
  const fallback = searchPage("Shape of You", [similar], 10);
  assert.deepEqual(fallback.suggestions, [similar]);
  assert.equal(fallback.needed, 10);
});

test("Повтор после паузы не опережает Telegram и не зацикливается", () => {
  assert.equal(retryPlan(0, false), null);
  const short = retryPlan(6, false);
  assert.equal(short.automatic, true);
  assert.ok(short.delayMs >= 6000 && short.delayMs < 7500);
  assert.equal(retryPlan(6, true).automatic, false);
  assert.equal(retryPlan(60, false).automatic, false);
});

test("Полные совпадения вытесняют подсказки по одному слову", () => {
  const partial = { title: "Ұмытпа", performer: "Rafa", suggestion: true };
  const full = { title: "Ұмытпа сені жоқ", performer: "Тест" };
  assert.deepEqual(mergeHits([], [partial], 10), [partial]);
  assert.deepEqual(mergeHits([partial], [full], 30), [full]);
  assert.deepEqual(mergeHits([full], [partial], 30), [full]);
});
