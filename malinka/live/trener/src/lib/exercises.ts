// Katalog ćwiczeń: podstawowy (polski, pod cele Macieja) + biblioteka ExerciseDB (1324 ćw. z animacjami GIF,
// nazwy przetłumaczone na polski, instrukcje po polsku; media © Gym visual — https://gymvisual.com/).
// Typy serii i ich formatowanie w kinds.ts.
import { prisma, kvGet, kvSet } from "./db";
import LIB from "../data/exercisedb-pl.json";
import { IMG_BASE, type Kind } from "./kinds";
export * from "./kinds";

interface LibEntry {
  id: string;
  en: string;
  pl: string;
  kind: Kind;
  cat: string;
  eq: string;
  musc: string[];
  musc2: string[];
  img: string;
  gif: string;
  ins: string[];
  /** 3 klasyk, 2 popularne, 1 zwykłe, 0 rzadkie */
  pop: number;
}
const LIBRARY = LIB as LibEntry[];

/** Pliki biblioteki ExerciseDB (miniatury 180×180 i animacje GIF) — ładuje je dopiero przeglądarka */
export const EXDB_BASE = "https://raw.githubusercontent.com/hasaneyldrm/exercises-dataset/main/";

// [nazwa, kategoria, wielostawowe, przerwa s, typ serii, nazwa w ExerciseDB (EN)]
type Core = [string, string, boolean, number, Kind, string | null];
const KATALOG: Core[] = [
  // --- podciąganie / plecy
  ["Podciąganie nachwytem", "Podciąganie", true, 150, "bodyweight", "pull-up"],
  ["Podciąganie podchwytem", "Podciąganie", true, 150, "bodyweight", "chin-up"],
  ["Podciąganie neutralnym chwytem", "Podciąganie", true, 150, "bodyweight", "pull up (neutral grip)"],
  ["Podciąganie z obciążeniem", "Podciąganie", true, 180, "bodyweight", "weighted pull-up"],
  ["Podciąganie negatywne (5 s w dół)", "Podciąganie", true, 120, "bodyweight", null],
  ["Podciąganie z gumą", "Podciąganie", true, 90, "bodyweight", "band assisted pull-up"],
  ["Australijskie podciąganie", "Podciąganie", true, 90, "bodyweight", "inverted row"],
  ["Zwis na drążku (czas)", "Chwyt", false, 90, "time", null],
  ["Ściąganie drążka wyciągu górnego", "Plecy", true, 90, "weight_reps", "cable pulldown"],
  ["Wiosłowanie sztangą", "Plecy", true, 120, "weight_reps", "barbell bent over row"],
  ["Wiosłowanie hantlem", "Plecy", true, 90, "weight_reps", "dumbbell one arm bent-over row"],
  ["Wiosłowanie na wyciągu dolnym", "Plecy", true, 90, "weight_reps", "cable seated row"],
  ["Face pull", "Barki", false, 60, "weight_reps", "cable rear delt row (with rope)"],
  // --- siłowanie na rękę (armwrestling)
  ["Uginanie nadgarstka z hantlem (flexion)", "Armwrestling", false, 60, "weight_reps", "dumbbell over bench wrist curl"],
  ["Cupping — zwijanie nadgarstka na wyciągu", "Armwrestling", false, 75, "weight_reps", "cable wrist curl"],
  ["Pronacja z młotkiem / hantlem z jednej strony", "Armwrestling", false, 60, "weight_reps", "dumbbell lying pronation"],
  ["Supinacja z młotkiem / hantlem z jednej strony", "Armwrestling", false, 60, "weight_reps", "dumbbell lying supination"],
  ["Rising — odwodzenie promieniowe z młotkiem", "Armwrestling", false, 60, "weight_reps", null],
  ["Side pressure na wyciągu", "Armwrestling", false, 90, "weight_reps", null],
  ["Back pressure na wyciągu", "Armwrestling", false, 90, "weight_reps", null],
  ["Uginanie ramion młotkowe", "Armwrestling", false, 60, "weight_reps", "dumbbell hammer curl"],
  ["Uginanie ramion ze sztangą", "Biceps", false, 60, "weight_reps", "barbell curl"],
  ["Chwyt na grubym gryfie (fat grip)", "Chwyt", false, 75, "time", null],
  ["Spacer farmera", "Chwyt", true, 90, "distance", "farmers walk"],
  ["Ściskanie gripera", "Chwyt", false, 60, "bodyweight", null],
  // --- nogi pod bieganie
  ["Przysiad ze sztangą", "Nogi", true, 150, "weight_reps", "barbell full squat"],
  ["Przysiad przedni", "Nogi", true, 150, "weight_reps", "barbell front squat"],
  ["Martwy ciąg", "Nogi", true, 180, "weight_reps", "barbell deadlift"],
  ["Martwy ciąg rumuński", "Nogi", true, 120, "weight_reps", "barbell romanian deadlift"],
  ["Martwy ciąg na jednej nodze", "Nogi", true, 90, "weight_reps", "dumbbell single leg deadlift"],
  ["Przysiad bułgarski", "Nogi", true, 90, "weight_reps", "dumbbell single leg split squat"],
  ["Wykroki z hantlami", "Nogi", true, 90, "weight_reps", "dumbbell lunge"],
  ["Wejścia na skrzynię (step-up)", "Nogi", true, 90, "weight_reps", "dumbbell step-up"],
  ["Hip thrust", "Nogi", true, 120, "weight_reps", "barbell glute bridge"],
  ["Nordic curl", "Nogi", false, 90, "bodyweight", "glute-ham raise"],
  ["Uginanie nóg na maszynie", "Nogi", false, 60, "weight_reps", "lever lying leg curl"],
  ["Wypychanie na suwnicy", "Nogi", true, 120, "weight_reps", "sled 45° leg press"],
  ["Wspięcia na palce stojąc (jednonóż)", "Łydki", false, 60, "weight_reps", "dumbbell single leg calf raise"],
  ["Wspięcia na palce siedząc", "Łydki", false, 60, "weight_reps", "lever seated calf raise"],
  ["Copenhagen plank", "Core", false, 60, "time", null],
  // --- pchanie / reszta FBW
  ["Pompki", "Klatka", true, 60, "bodyweight", "push-up"],
  ["Pompki na poręczach (dipy)", "Klatka", true, 120, "bodyweight", "chest dip"],
  ["Wyciskanie sztangi leżąc", "Klatka", true, 150, "weight_reps", "barbell bench press"],
  ["Wyciskanie hantli leżąc", "Klatka", true, 120, "weight_reps", "dumbbell bench press"],
  ["Wyciskanie żołnierskie", "Barki", true, 150, "weight_reps", "barbell standing wide military press"],
  ["Wyciskanie hantli nad głowę siedząc", "Barki", true, 120, "weight_reps", "dumbbell seated shoulder press"],
  ["Wznosy hantli bokiem", "Barki", false, 60, "weight_reps", "dumbbell lateral raise"],
  ["Prostowanie ramion na wyciągu", "Triceps", false, 60, "weight_reps", "cable pushdown"],
  // --- core
  ["Plank", "Core", false, 60, "time", null],
  ["Unoszenie nóg w zwisie", "Core", false, 60, "bodyweight", "hanging leg raise"],
  ["Pallof press", "Core", false, 60, "weight_reps", "band horizontal pallof press"],
  ["Dead bug", "Core", false, 45, "bodyweight", "dead bug"],
  ["Allachy (spięcia na wyciągu)", "Core", false, 60, "weight_reps", "cable kneeling crunch"],
];

/** Ćwiczenia spoza katalogu, które już masz w historii — do czego w ExerciseDB je podpiąć */
const MAPA_UZYWANYCH: Record<string, string> = {
  "Supinacja z hantlem / młotkiem": "dumbbell lying supination",
  "Uginanie młotkowe": "dumbbell hammer curl",
  "Wspięcia na palce stojąc": "dumbbell standing calf raise",
  "Wyciskanie sztangi na skosie dodatnim (chwyt średni)": "barbell incline bench press",
  "Prostowanie ramion nad głową z liną (Cable Rope Overhead Triceps Extension)": "cable overhead triceps extension (rope attachment)",
  "Ściąganie drążka jednorącz": "cable one arm pulldown",
  "Uginanie nóg siedząc na maszynie": "lever seated leg curl",
};

export const CORE_NAMES = KATALOG.map(([n, , , , k]) => ({ name: n, kind: k }));

// podnieś przy zmianie katalogu/biblioteki — wtedy przy starcie appka zsynchronizuje bazę
const CATALOG_VERSION = "3";

const libMeta = (e: LibEntry) => ({
  nameEn: e.en,
  dbId: e.id,
  equipment: e.eq,
  muscles: [...e.musc, ...e.musc2.map((m) => `(${m})`)].join(", "),
  level: "",
  images: JSON.stringify([EXDB_BASE + e.img]),
  gif: EXDB_BASE + e.gif,
  instructions: e.ins.length ? JSON.stringify(e.ins) : null,
  pop: e.pop,
});

/** Stare ścieżki zdjęć free-exercise-db -> pełne adresy (dalej działają dla ćwiczeń bez odpowiednika) */
function fullUrls(images: string): string | null {
  try {
    const a = JSON.parse(images);
    if (!Array.isArray(a)) return null;
    return JSON.stringify(a.map((p: string) => (p.startsWith("http") ? p : IMG_BASE + p)));
  } catch {
    return null;
  }
}

/** Synchronizuje katalog podstawowy i bibliotekę z bazą. Nie rusza historii ani ćwiczeń dodanych ręcznie. */
export async function syncCatalog() {
  if ((await kvGet("catalogVersion")) === CATALOG_VERSION) return;
  const byEn = new Map(LIBRARY.map((e) => [e.en.toLowerCase(), e]));
  const existing = await prisma.exercise.findMany({
    select: { id: true, name: true, nameEn: true, libId: true, dbId: true, images: true, core: true, _count: { select: { items: true, templateItems: true } } },
  });
  const usedDb = new Set(existing.map((e) => e.dbId).filter(Boolean) as string[]);
  const byName = new Map(existing.map((e) => [e.name.toLowerCase(), e]));

  // 0) stare zdjęcia: pełne adresy
  for (const e of existing) {
    if (e.images && !e.images.includes("http")) await prisma.exercise.update({ where: { id: e.id }, data: { images: fullUrls(e.images) } });
  }

  const podepnij = async (id: number, lib: LibEntry | undefined, extra: object = {}) => {
    // wpis ExerciseDB zajęty przez inne ćwiczenie (np. Twój duplikat z katalogu) -> te same media i opis, bez powiązania
    const meta = !lib ? {} : usedDb.has(lib.id) ? (({ dbId: _d, pop: _p, ...m }) => m)(libMeta(lib)) : libMeta(lib);
    if (lib) usedDb.add(lib.id);
    await prisma.exercise.update({ where: { id }, data: { ...meta, ...extra } });
  };

  // 1) katalog podstawowy: utwórz brakujące, istniejącym nadaj typ, flagę core i powiązanie z biblioteką
  for (const [name, category, compound, rest, kind, en] of KATALOG) {
    const lib = en ? byEn.get(en) : undefined;
    const row = byName.get(name.toLowerCase());
    if (row) {
      await podepnij(row.id, row.dbId ? undefined : lib, { kind, core: true });
    } else {
      const meta = lib && !usedDb.has(lib.id) ? libMeta(lib) : {};
      if (lib) usedDb.add(lib.id);
      await prisma.exercise.create({ data: { name, category, compound, rest, kind, core: true, ...meta } });
    }
  }

  // 2) ćwiczenia spoza katalogu z historią/szablonów: podepnij do ExerciseDB (nazwa, typ i historia zostają)
  for (const e of existing) {
    if (e.core || e.dbId || !(e._count.items || e._count.templateItems)) continue;
    const en = MAPA_UZYWANYCH[e.name] ?? e.nameEn?.toLowerCase();
    const lib = en ? byEn.get(en) : undefined;
    if (lib) await podepnij(e.id, lib);
  }

  // 3) stara biblioteka: usuń nieużywane wpisy (te z historią zostają)
  const usuniete = await prisma.exercise.deleteMany({
    where: { core: false, libId: { not: null }, dbId: null, items: { none: {} }, templateItems: { none: {} } },
  });

  // 4) nowa biblioteka: dopisz to, czego jeszcze nie ma, z unikalną nazwą
  const names = new Set((await prisma.exercise.findMany({ select: { name: true } })).map((e) => e.name.toLowerCase()));
  const nowe = [];
  for (const e of LIBRARY) {
    if (usedDb.has(e.id)) continue;
    let name = e.pl;
    if (names.has(name.toLowerCase())) name = `${e.pl} (${e.en})`;
    if (names.has(name.toLowerCase())) continue;
    names.add(name.toLowerCase());
    nowe.push({ name, category: e.cat, compound: false, rest: e.kind === "time" ? 60 : 90, kind: e.kind, core: false, ...libMeta(e) });
  }
  for (let i = 0; i < nowe.length; i += 200) await prisma.exercise.createMany({ data: nowe.slice(i, i + 200) });
  await kvSet("catalogVersion", CATALOG_VERSION);
  console.log(`[katalog] v${CATALOG_VERSION}: usunięto ${usuniete.count} starych, dodano ${nowe.length} z ExerciseDB`);
}

/** Typ dla ćwiczenia spoza katalogu — zgadywany z polskiej/angielskiej nazwy */
export function guessKind(name: string): Kind {
  const n = name.toLowerCase();
  if (/deska|plank|zwis|wis\b|trzymani|izometr|hold|hang\b|wall sit|krzesełko/.test(n)) return "time";
  if (/spacer|noszeni|sań|sanie|farmer|yoke|walk|carry|sled/.test(n)) return "distance";
  if (/podciąg|pompk|dip|poręcz|australijsk|muscle|pull-?up|chin|push-?up/.test(n)) return "bodyweight";
  return "weight_reps";
}

