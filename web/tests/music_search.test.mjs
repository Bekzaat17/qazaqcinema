import test from "node:test";
import assert from "node:assert/strict";
import { FIRST_PAGE, PAGE_STEP, searchPage, mergeHits } from "../src/music/searchPages.ts";

test("Порции по кнопке учитывают локальный трек в общем лимите", () => {
  const pages = [0, 1, 2].map(i => searchPage("Kendrick", [{}], FIRST_PAGE + PAGE_STEP * i, false));
  assert.deepEqual(pages.map(p => p.needed), [9, 29, 49]);
  assert.deepEqual(pages.map(p => p.more), [true, true, false]);
  assert.equal(searchPage("Kendrick", Array(12).fill({}), 10, false).needed, 0);
  assert.equal(searchPage("Kendrick", [{}], 30, true).more, false);
  assert.equal(searchPage("N95", [{ exact_match: true }], 10, false).external, false);
});

test("Повторная выдача сохраняет ID добавленной песни и разные версии", () => {
  const first = { performer: "Kendrick Lamar", title: "N95", id: "one" };
  const live = { ...first, title: "N95 (Live)", id: "two" };
  assert.deepEqual(mergeHits([first], [{ ...first, id: "new" }, live], 29), [first, live]);
});
