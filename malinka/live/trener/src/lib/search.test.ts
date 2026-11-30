import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fold, searchExercises, type SearchItem } from "./search.ts";

const lib = JSON.parse(readFileSync(new URL("../data/exercisedb-pl.json", import.meta.url), "utf8")) as {
  pl: string; en: string; cat: string; eq: string; musc: string[]; pop: number;
}[];
const all: SearchItem[] = lib.map((e, i) => ({
  id: i, name: e.pl, nameEn: e.en, category: e.cat, equipment: e.eq, muscles: e.musc.join(", "), pop: e.pop, core: false, used: 0,
}));
const top = (q: string, n = 3) => searchExercises(all, q).slice(0, n).map((e) => e.nameEn);

test("fold: bez ogonków i znaków", () => {
  assert.equal(fold("Podciąganie  nachwytem!"), "podciaganie nachwytem");
  assert.equal(fold("Łydki"), "lydki");
});

test("bez polskich znaków znajduje to samo", () => {
  assert.deepEqual(top("podciaganie", 5), top("podciąganie", 5));
  assert.ok(top("podciaganie", 5).some((n) => /pull-?up/i.test(n!)));
});

test("potoczne i angielskie nazwy", () => {
  assert.equal(top("bench")[0], "Barbell bench press");
  assert.deepEqual(top("wyciskanie lezac", 2).sort(), ["Barbell bench press", "Dumbbell bench press"]);
  assert.ok(top("klata", 15).every((n) => n), "klata coś zwraca");
  assert.ok(top("dipy", 5).some((n) => /dip/i.test(n!)));
  assert.ok(top("ohp", 5).some((n) => /military|overhead|shoulder press/i.test(n!)));
  assert.equal(top("deadlift")[0], "Barbell deadlift");
  assert.equal(top("martwy")[0], "Barbell deadlift");
  assert.ok(/romanian/i.test(top("rdl")[0]!));
  assert.ok(/pull-?up|chin-?up/i.test(top("pull")[0]!), top("pull").join(" | "));
  assert.ok(/calf/i.test(top("lydki")[0]!));
});

test("odmiana i literówki", () => {
  assert.ok(top("wioslowanie hantle", 5).some((n) => /dumbbell.*row/i.test(n!)));
  assert.ok(top("wyciskanie hantli", 5).some((n) => /dumbbell.*press/i.test(n!)));
  assert.ok(top("przysiat", 5).some((n) => /squat/i.test(n!)), "literówka");
  assert.ok(top("pronacja", 3).some((n) => /pronation/i.test(n!)));
  assert.ok(top("hammer curl", 3).some((n) => /hammer curl/i.test(n!)));
});

test("rzadkie ćwiczenia nie wypychają popularnych", () => {
  const t = top("rozpietki", 5);
  assert.ok(t.every((n) => !/female|v\d/.test(n!)), t.join(" | "));
});

test("bez zapytania: tylko popularne", () => {
  const l = searchExercises(all, "");
  assert.ok(l.length > 100 && l.length < 200, String(l.length));
});
