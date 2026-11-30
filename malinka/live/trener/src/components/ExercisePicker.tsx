"use client";
// Wybór ćwiczeń jak w Lyfcie: szukanie po polsku i angielsku (bez ogonków, potoczne nazwy, literówki),
// filtry partii i sprzętu, miniatury z animacją po dotknięciu, wybór kilku naraz.
import { useEffect, useMemo, useRef, useState } from "react";
import { KIND_LABEL, KINDS, type Kind } from "@/lib/kinds";
import { searchExercises } from "@/lib/search";
import Icon from "./Icon";

export interface Ex {
  id: number;
  name: string;
  nameEn: string | null;
  category: string;
  equipment: string;
  kind: Kind;
  rest: number;
  core: boolean;
  muscles: string;
  pop: number;
  info: boolean;
  thumb: string | null;
  used: number;
}

export function Thumb({ src, name, sm, onClick }: { src: string | null; name: string; sm?: boolean; onClick?: () => void }) {
  const [ok, setOk] = useState(true);
  const cls = `thumb ${sm ? "sm" : ""} ${src && ok ? "" : "none"}`;
  // eslint-disable-next-line @next/next/no-img-element
  const inner = src && ok ? <img src={src} alt="" loading="lazy" onError={() => setOk(false)} /> : name.trim()[0]?.toUpperCase();
  return onClick ? <button className={cls} onClick={onClick} aria-label={`Jak wykonać: ${name}`}>{inner}</button> : <span className={cls}>{inner}</span>;
}

// lista ćwiczeń trzymana między otwarciami okna (odświeżana w tle)
let CACHE: Ex[] | null = null;

const PARTIE = ["Klatka", "Plecy", "Podciąganie", "Barki", "Biceps", "Triceps", "Przedramiona", "Armwrestling", "Nogi", "Łydki", "Core", "Chwyt", "Cardio", "Rozciąganie"];
const SPRZET = ["sztanga", "hantle", "wyciąg", "maszyna", "masa ciała", "kettlebell", "suwnica Smitha", "łamany gryf", "guma", "obciążenie", "suwnica"];
const NA_STRONE = 60;

export default function ExercisePicker({ onPick, onInfo, onClose }: { onPick: (e: Ex[]) => void; onInfo: (id: number) => void; onClose: () => void }) {
  const [all, setAll] = useState<Ex[]>(CACHE ?? []);
  const [wybrane, setWybrane] = useState<Ex[]>([]);
  const toggle = (e: Ex) => setWybrane((w) => (w.some((x) => x.id === e.id) ? w.filter((x) => x.id !== e.id) : [...w, e]));
  const [q, setQ] = useState("");
  const [kat, setKat] = useState("");
  const [sprzet, setSprzet] = useState("");
  const [ile, setIle] = useState(NA_STRONE);
  const [nowyTyp, setNowyTyp] = useState<Kind | "">("");
  const lista = useRef<HTMLDivElement>(null);
  useEffect(() => {
    fetch("/api/exercises")
      .then((r) => r.json())
      .then((x) => {
        if (Array.isArray(x)) {
          CACHE = x;
          setAll(x);
        }
      })
      .catch(() => {});
  }, []);
  useEffect(() => {
    setIle(NA_STRONE);
    lista.current?.scrollTo?.({ top: 0 });
  }, [q, kat, sprzet]);

  const partie = useMemo(() => {
    const jest = new Set(all.map((e) => e.category));
    return [...PARTIE.filter((p) => jest.has(p)), ...[...jest].filter((p) => !PARTIE.includes(p)).sort((a, b) => a.localeCompare(b, "pl"))];
  }, [all]);
  const wyniki = useMemo(() => searchExercises(all, q, { category: kat || undefined, equipment: sprzet || undefined }), [all, q, kat, sprzet]);
  const bezFiltra = !q.trim() && !kat && !sprzet;
  const twoje = bezFiltra ? wyniki.filter((e) => e.used > 0) : [];
  const reszta = bezFiltra ? wyniki.filter((e) => e.used === 0) : wyniki;
  const exact = all.some((e) => e.name.toLowerCase() === q.trim().toLowerCase());

  const wiersz = (e: Ex) => {
    const nr = wybrane.findIndex((x) => x.id === e.id);
    return (
      <div key={e.id} className="row" style={{ flexWrap: "nowrap", gap: 10, padding: "7px 0", borderBottom: "1px solid var(--line)" }}>
        <Thumb src={e.thumb} name={e.name} sm onClick={e.info ? () => onInfo(e.id) : undefined} />
        <button className="grow" onClick={() => toggle(e)} style={{ background: "none", border: "none", padding: "2px 0", justifyContent: "flex-start", textAlign: "left", display: "block", minWidth: 0 }}>
          <div style={{ fontWeight: 600, lineHeight: 1.3 }}>{e.name}</div>
          <div className="mut small" style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
            {[e.category, e.equipment, e.kind !== "weight_reps" && !(e.kind === "bodyweight" && e.equipment === "masa ciała") ? KIND_LABEL[e.kind] : "", e.used ? `${e.used}×` : ""]
              .filter(Boolean)
              .join(" · ")}
          </div>
          {e.nameEn && <div className="mut" style={{ fontSize: 11.5, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{e.nameEn}</div>}
        </button>
        <button className={`tick ${nr >= 0 ? "on" : ""}`} onClick={() => toggle(e)} aria-label={nr >= 0 ? "Odznacz" : "Zaznacz"} style={{ width: 38, height: 38, flex: "none" }}>
          {nr >= 0 ? nr + 1 : <Icon name="plus" size={18} />}
        </button>
      </div>
    );
  };

  return (
    <>
      <div className="sheet-bg" onClick={onClose} />
      <div className="sheet" ref={lista} style={{ maxHeight: "90dvh", paddingTop: 0 }}>
        <div style={{ position: "sticky", top: 0, background: "var(--card)", paddingTop: 14, zIndex: 2 }}>
          <div className="row" style={{ marginBottom: 8, flexWrap: "nowrap" }}>
            <div className="grow" style={{ position: "relative" }}>
              <input
                autoFocus
                placeholder="Szukaj: np. bench, klata, podciąganie, wiosłowanie hantlem…"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                enterKeyHint="search"
                style={{ paddingRight: 36 }}
              />
              {q && (
                <button onClick={() => setQ("")} aria-label="Wyczyść" style={{ position: "absolute", right: 4, top: 4, padding: 6, background: "none", border: "none" }}>
                  <Icon name="close" size={16} />
                </button>
              )}
            </div>
            <button className="ibtn" onClick={onClose} aria-label="Zamknij"><Icon name="close" size={18} /></button>
          </div>
          <div className="row" style={{ marginBottom: 6, flexWrap: "nowrap", overflowX: "auto", paddingBottom: 2 }}>
            {partie.map((k) => (
              <button key={k} className={`tag ${kat === k ? "acc" : ""}`} style={{ border: "none", whiteSpace: "nowrap", padding: "6px 10px" }} onClick={() => setKat(kat === k ? "" : k)}>
                {k}
              </button>
            ))}
          </div>
          <div className="row" style={{ marginBottom: 8, flexWrap: "nowrap", overflowX: "auto", paddingBottom: 4 }}>
            {SPRZET.map((k) => (
              <button key={k} className={`tag ${sprzet === k ? "acc" : ""}`} style={{ border: "none", whiteSpace: "nowrap", padding: "6px 10px" }} onClick={() => setSprzet(sprzet === k ? "" : k)}>
                {k}
              </button>
            ))}
          </div>
        </div>

        {!all.length && <div className="small mut">Wczytuję ćwiczenia…</div>}
        {twoje.length > 0 && <div className="small mut" style={{ fontWeight: 700, margin: "6px 0 2px" }}>TWOJE</div>}
        {twoje.map(wiersz)}
        {bezFiltra && reszta.length > 0 && <div className="small mut" style={{ fontWeight: 700, margin: "12px 0 2px" }}>POPULARNE</div>}
        {!bezFiltra && all.length > 0 && <div className="small mut" style={{ margin: "4px 0" }}>{wyniki.length} wyników</div>}
        {reszta.slice(0, ile).map(wiersz)}
        {reszta.length > ile && (
          <button className="block" style={{ marginTop: 8 }} onClick={() => setIle((n) => n + NA_STRONE)}>
            Pokaż więcej ({reszta.length - ile})
          </button>
        )}

        {q.trim() && !exact && all.length > 0 && (
          <div className="card" style={{ marginTop: 12, padding: 12 }}>
            <div className="small mut" style={{ marginBottom: 6 }}>{wyniki.length ? "Nie ma tego, czego szukasz?" : "Nic nie znaleziono."} Dodaj własne ćwiczenie:</div>
            <div className="row" style={{ flexWrap: "nowrap" }}>
              <select value={nowyTyp} onChange={(e) => setNowyTyp(e.target.value as Kind | "")} style={{ width: "auto" }} aria-label="Typ nowego ćwiczenia">
                <option value="">typ: auto</option>
                {KINDS.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
              </select>
              <button
                className="grow"
                onClick={async () => {
                  const e = await fetch("/api/exercises", {
                    method: "POST",
                    headers: { "content-type": "application/json" },
                    body: JSON.stringify({ name: q.trim(), kind: nowyTyp || undefined }),
                  }).then((r) => r.json());
                  if (e?.id) {
                    CACHE = null;
                    onPick([...wybrane, e]);
                  }
                }}
              >
                <Icon name="plus" size={16} /> „{q.trim()}”
              </button>
            </div>
          </div>
        )}

        {wybrane.length > 0 && (
          <div style={{ position: "sticky", bottom: 0, paddingTop: 10, background: "var(--card)" }}>
            <button className="pri block big-start" onClick={() => onPick(wybrane)}>
              Dodaj {wybrane.length} {wybrane.length === 1 ? "ćwiczenie" : wybrane.length < 5 ? "ćwiczenia" : "ćwiczeń"}
            </button>
          </div>
        )}
      </div>
    </>
  );
}
