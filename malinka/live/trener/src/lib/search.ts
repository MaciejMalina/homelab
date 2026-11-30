// Wyszukiwanie ćwiczeń jak w Lyfcie: bez ogonków, po polsku i angielsku, potoczne nazwy (klata, bench, dipy),
// literówki i odmiana („hantle” znajduje „hantlami”), trafność zamiast alfabetu. Czyste funkcje — testy w search.test.ts.

export interface SearchItem {
  id: number;
  name: string;
  nameEn: string | null;
  category: string;
  equipment: string;
  muscles: string;
  /** 3 = klasyk, 2 = popularne, 1 = zwykłe, 0 = rzadkie (pokazywane tylko przy wyszukiwaniu) */
  pop: number;
  core: boolean;
  used: number;
}

/** małe litery, bez polskich znaków i interpunkcji */
export function fold(s: string): string {
  return s
    .toLowerCase()
    .replace(/ł/g, "l")
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

// potoczne i angielskie nazwy -> czego szukać (każda alternatywa to fraza: wszystkie słowa muszą pasować)
const SYN_RAW: Record<string, string[]> = {
  klata: ["klatka"], klatke: ["klatka"], klaty: ["klatka"],
  bench: ["wyciskanie sztangi lezac", "wyciskanie lezac", "bench press"], benchpress: ["wyciskanie sztangi lezac", "wyciskanie lezac"], "bench press": ["wyciskanie lezac", "bench press"],
  ohp: ["wyciskanie zolnierskie", "wyciskanie nad glowe", "military", "overhead press"],
  zolnierskie: ["zolnierskie", "military"], military: ["military", "zolnierskie"],
  dip: ["dipy", "dip"], dips: ["dipy", "dip"], dipy: ["dipy", "dip"], poreczach: ["dipy", "poreczach"],
  pompka: ["pompki"], pompeczki: ["pompki"], pushup: ["pompki", "push up"], pushupy: ["pompki"],
  pull: ["pull up", "podciaganie", "pull"], pullup: ["podciaganie", "pull up"], pullupy: ["podciaganie"], drazek: ["podciaganie", "drazek", "drazka"], chinup: ["podciaganie podchwytem", "chin up"],
  podciaganie: ["podciaganie", "pull up", "chin up"], podciagania: ["podciaganie"],
  deadlift: ["martwy ciag", "deadlift"], martwy: ["martwy", "deadlift"], mc: ["martwy ciag"], rdl: ["rumunski", "romanian"],
  squat: ["przysiad", "squat"], przysiady: ["przysiad"], przysiad: ["przysiad", "squat"],
  biceps: ["biceps", "uginanie ramion", "uginanie ramienia", "mlotkowe"], bic: ["biceps", "uginanie ramion"], bicka: ["biceps", "uginanie ramion"],
  triceps: ["triceps", "prostowanie ramion", "prostowanie ramienia", "francuskie", "dipy"], tric: ["triceps", "prostowanie ramion"], tricek: ["triceps", "prostowanie ramion"],
  francuz: ["francuskie"], francuzy: ["francuskie"], skullcrusher: ["skull crusher", "francuskie"], skull: ["skull", "francuskie"],
  szrugi: ["szrugsy"], szrugsy: ["szrugsy"], shrug: ["szrugsy", "shrug"], shrugs: ["szrugsy"],
  wioslo: ["wioslowanie"], wioslowanie: ["wioslowanie", "row"], row: ["wioslowanie", "row"],
  brzuch: ["brzuch", "brzuszki", "spiecia", "core"], abs: ["brzuch", "brzuszki", "spiecia"], brzuszki: ["brzuszki", "spiecia", "crunch", "sit up"],
  plank: ["deska", "plank"], deska: ["deska", "plank"],
  lydki: ["lydki", "wspiecia na palce"], calves: ["lydki", "calf"], calf: ["lydki", "calf"],
  barki: ["barki", "naramienne"], shoulders: ["barki"], bark: ["barki", "barku"],
  nogi: ["nogi"], legs: ["nogi"], plecy: ["plecy", "najszersze"], back: ["plecy", "back"],
  wypady: ["wykrok"], wykroki: ["wykrok"], lunge: ["wykrok", "lunge"], lunges: ["wykrok"],
  hipthrust: ["hip thrust", "mostek biodrowy"], "hip thrust": ["hip thrust", "mostek biodrowy"], mostek: ["mostek"],
  facepull: ["face pull"], "face pull": ["face pull", "tylne aktony"],
  lat: ["najszersze", "sciaganie"], lats: ["najszersze", "sciaganie"], pulldown: ["sciaganie", "pulldown"], sciaganie: ["sciaganie", "pulldown"],
  "leg press": ["wypychanie", "leg press"], legpress: ["wypychanie"], suwnica: ["suwnica", "wypychanie"], wypychanie: ["wypychanie", "leg press"],
  "leg curl": ["uginanie nog", "leg curl"], legcurl: ["uginanie nog"], "leg extension": ["prostowanie nog", "leg extension"],
  hantle: ["hantle", "hantla", "dumbbell"], hantel: ["hantle", "hantla", "dumbbell"], hantelki: ["hantle", "dumbbell"], dumbbell: ["hantle", "dumbbell"], db: ["hantle", "dumbbell"],
  sztanga: ["sztanga", "barbell"], barbell: ["sztanga", "barbell"], bb: ["sztanga", "barbell"], gryf: ["sztanga", "gryf"],
  wyciag: ["wyciag", "brama", "cable"], linka: ["wyciag", "lina"], linki: ["wyciag", "brama"], cable: ["wyciag", "cable"], brama: ["brama", "wyciag"], kable: ["wyciag", "brama"],
  maszyna: ["maszyna", "maszynie"], machine: ["maszyna", "maszynie"],
  guma: ["guma", "gumy", "gumka", "band"], gumy: ["guma", "gumy"], gumka: ["guma", "gumy"], band: ["guma", "band"],
  kettle: ["kettlebell"], kb: ["kettlebell"], odwaznik: ["kettlebell"], kettlebell: ["kettlebell"],
  smith: ["smitha", "smith"], smitha: ["smitha", "smith"],
  pronacja: ["pronacja", "pronation"], pronation: ["pronacja"], supinacja: ["supinacja", "supination"], supination: ["supinacja"],
  cupping: ["cupping", "nadgarstk"], nadgarstek: ["nadgarstk", "wrist"], nadgarstki: ["nadgarstk", "wrist"], wrist: ["nadgarstk", "wrist"],
  armwrestling: ["armwrestling", "nadgarstk", "pronacja", "supinacja"], silowanie: ["armwrestling", "nadgarstk"],
  rozpietki: ["rozpietki", "fly"], fly: ["rozpietki", "fly"], flyes: ["rozpietki"], butterfly: ["rozpietki maszynie", "butterfly"],
  mlotki: ["mlotkowe"], mlotkowe: ["mlotkowe", "hammer"], hammer: ["mlotkowe", "hammer"],
  modlitewnik: ["modlitewniku", "preacher"], preacher: ["modlitewniku", "preacher"],
  skos: ["skosie", "skos"], incline: ["skosie dodatnim", "incline"], decline: ["skosie ujemnym", "decline"],
  bieznia: ["bieg", "bieznia", "run"], treadmill: ["bieg", "bieznia"], bieg: ["bieg", "run"], rower: ["rower", "bike"], bike: ["rower", "bike"],
  skakanka: ["skakanka", "jump rope"], burpees: ["burpee"], farmer: ["farmera", "farmer"], farmera: ["farmera", "farmer"],
  hiperekstensja: ["hiperekstensja", "prostowanie plecow", "prostowanie tulowia"], tbar: ["t bar"], trapbar: ["trap bar"],
  wznosy: ["unoszenie", "wznosy"], wznosy_bokiem: ["unoszenie bokiem"], boczne: ["bokiem", "boczne"],
};
const SYN = new Map<string, string[][]>(Object.entries(SYN_RAW).map(([k, v]) => [fold(k), v.map((a) => fold(a).split(" "))]));
const SYN_PHRASES = [...SYN.keys()].filter((k) => k.includes(" "));

function lev(a: string, b: string, max: number): number {
  if (Math.abs(a.length - b.length) > max) return max + 1;
  let prev = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const cur = [i];
    let best = i;
    for (let j = 1; j <= b.length; j++) {
      cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      best = Math.min(best, cur[j]);
    }
    if (best > max) return max + 1;
    prev = cur;
  }
  return prev[b.length];
}

/** Jak dobrze słowo zapytania pasuje do słowa z nazwy: 0 = wcale */
function wordScore(t: string, w: string): number {
  if (t === w) return 10;
  if (w.startsWith(t)) return t.length >= 3 ? 8 : 3;
  if (t.length >= 5) {
    // odmiana: wspólny rdzeń bez 2 ostatnich liter („wioslowania” ~ „wioslowanie”, „hantle” ~ „hantlami”)
    const rdzen = t.slice(0, t.length - 2);
    if (w.startsWith(rdzen) && Math.abs(w.length - t.length) <= 4) return 6;
    const max = t.length >= 8 ? 2 : 1;
    if (lev(t, w, max) <= max) return 5;
    if (w.length > t.length && lev(t, w.slice(0, t.length), 1) <= 1) return 4;
  }
  return 0;
}

interface Idx {
  name: string[];
  en: string[];
  extra: string[];
  nameFold: string;
}
const cache = new WeakMap<SearchItem, Idx>();
function idx(e: SearchItem): Idx {
  let x = cache.get(e);
  if (!x) {
    const nameFold = fold(e.name);
    x = {
      name: nameFold.split(" ").filter(Boolean),
      en: fold(e.nameEn ?? "").split(" ").filter(Boolean),
      extra: fold(`${e.category} ${e.equipment} ${e.muscles}`).split(" ").filter(Boolean),
      nameFold,
    };
    cache.set(e, x);
  }
  return x;
}

function bestIn(t: string, words: string[]) {
  let b = 0;
  for (const w of words) {
    const s = wordScore(t, w);
    if (s > b) b = s;
    if (b === 10) break;
  }
  return b;
}

/** wynik jednego słowa (albo frazy) zapytania w ćwiczeniu */
function phraseScore(words: string[], x: Idx) {
  let sum = 0;
  for (const t of words) {
    const s = Math.max(bestIn(t, x.name), bestIn(t, x.en) * 0.9, bestIn(t, x.extra) * 0.5);
    if (!s) return 0;
    sum += s;
  }
  return sum / words.length;
}

type Group = string[][]; // alternatywy, każda to lista słów
export function parseQuery(q: string): Group[] {
  let f = ` ${fold(q)} `;
  const groups: Group[] = [];
  for (const p of SYN_PHRASES) {
    if (f.includes(` ${p} `)) {
      groups.push([p.split(" "), ...SYN.get(p)!]);
      f = f.replace(` ${p} `, " ");
    }
  }
  for (const t of f.split(" ").filter(Boolean)) groups.push([[t], ...(SYN.get(t) ?? [])]);
  return groups;
}

export function score(e: SearchItem, groups: Group[], qFold: string): number {
  const x = idx(e);
  let total = 0;
  for (const g of groups) {
    let best = 0;
    // pierwsze synonimy są „bardziej tym”, o co chodzi (bench -> najpierw wyciskanie sztangi)
    g.forEach((alt, i) => (best = Math.max(best, phraseScore(alt, x) * (1 - 0.03 * Math.max(0, i - 1)))));
    if (!best) return 0;
    total += best;
  }
  if (x.nameFold === qFold) total += 25;
  else if (x.nameFold.startsWith(qFold)) total += 5;
  total += e.pop === 3 ? 9 : e.pop === 2 ? 6 : e.pop === 0 ? -8 : 0;
  if (e.core) total += 5;
  total += Math.min(e.used, 10) * 2;
  total -= x.name.length * 0.6;
  if (/wariant|wersja/.test(x.nameFold)) total -= 4;
  return Math.max(0.01, total);
}

/** Ćwiczenia pasujące do zapytania, najtrafniejsze na górze. Bez zapytania: Twoje, podstawowe i popularne. */
export function searchExercises<T extends SearchItem>(all: T[], q: string, opts: { category?: string; equipment?: string } = {}): T[] {
  let list = all;
  if (opts.category) list = list.filter((e) => e.category === opts.category);
  if (opts.equipment) list = list.filter((e) => e.equipment === opts.equipment);
  const qFold = fold(q);
  if (!qFold) {
    if (!opts.category && !opts.equipment) list = list.filter((e) => e.used > 0 || e.core || e.pop >= 2);
    else list = list.filter((e) => e.pop > 0 || e.used > 0 || e.core);
    return [...list].sort(
      (a, b) => b.used - a.used || Number(b.core) - Number(a.core) || b.pop - a.pop || a.name.localeCompare(b.name, "pl"),
    );
  }
  const groups = parseQuery(q);
  const hits: [T, number][] = [];
  for (const e of list) {
    const s = score(e, groups, qFold);
    if (s > 0) hits.push([e, s]);
  }
  return hits.sort((a, b) => b[1] - a[1] || a[0].name.localeCompare(b[0].name, "pl")).map(([e]) => e);
}
