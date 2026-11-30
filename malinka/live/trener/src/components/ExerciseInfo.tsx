"use client";
// Karta ćwiczenia: animacja (ExerciseDB) albo zdjęcia (stara biblioteka), mięśnie, sprzęt, instrukcja.
// Media ładowane z GitHuba dopiero tutaj.
import { useEffect, useState } from "react";
import { KIND_LABEL, asKind } from "@/lib/kinds";
import Icon from "./Icon";

interface Full {
  id: number;
  name: string;
  nameEn: string | null;
  category: string;
  kind: string;
  equipment: string;
  muscles: string;
  level: string;
  images: string[];
  gif: string | null;
  instructions: string[];
}

const POZIOM: Record<string, string> = { beginner: "początkujący", intermediate: "średniozaawansowany", expert: "zaawansowany" };

export default function ExerciseInfo({ id, onClose }: { id: number; onClose: () => void }) {
  const [e, setE] = useState<Full | null>(null);
  const [img, setImg] = useState(0);
  const [gifOk, setGifOk] = useState(true);
  useEffect(() => {
    fetch(`/api/exercises/${id}`).then((r) => r.json()).then(setE).catch(() => {});
  }, [id]);
  // stara biblioteka: dwa zdjęcia = pozycja startowa i końcowa — przełączamy je jak animację
  useEffect(() => {
    if (!e || e.gif || e.images.length < 2) return;
    const t = setInterval(() => setImg((i) => (i + 1) % e.images.length), 1200);
    return () => clearInterval(t);
  }, [e]);
  const media = e?.gif && gifOk ? e.gif : e?.images[img];
  const [glowne, pomocnicze] = (() => {
    const m = (e?.muscles ?? "").split(",").map((x) => x.trim()).filter(Boolean);
    return [m.filter((x) => !x.startsWith("(")), m.filter((x) => x.startsWith("(")).map((x) => x.replace(/[()]/g, ""))];
  })();
  return (
    <>
      <div className="sheet-bg" onClick={onClose} style={{ zIndex: 50 }} />
      <div className="sheet" style={{ zIndex: 51 }}>
        <div className="row" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
          <div className="grow">
            <h3 style={{ margin: 0 }}>{e?.name ?? "…"}</h3>
            {e?.nameEn && <div className="small mut">{e.nameEn}</div>}
          </div>
          <button className="ibtn" onClick={onClose} aria-label="Zamknij"><Icon name="close" size={18} /></button>
        </div>
        {e && (
          <>
            {media && (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={media}
                alt={e.name}
                onError={() => e.gif && setGifOk(false)}
                style={{ width: "100%", borderRadius: 14, marginTop: 12, background: "#fff", aspectRatio: "1 / 1", objectFit: "contain", maxHeight: 360 }}
              />
            )}
            <div className="row small" style={{ margin: "10px 0 6px" }}>
              <span className="tag acc">{KIND_LABEL[asKind(e.kind)]}</span>
              <span className="tag">{e.category}</span>
              {e.equipment && <span className="tag">{e.equipment}</span>}
              {e.level && <span className="tag">{POZIOM[e.level] ?? e.level}</span>}
            </div>
            {glowne.length > 0 && <div className="small"><b>Mięśnie:</b> {glowne.join(", ")}</div>}
            {pomocnicze.length > 0 && <div className="small mut">Pomocniczo: {pomocnicze.join(", ")}</div>}
            {e.instructions.length > 0 && (
              <>
                <h2 style={{ marginTop: 16, fontSize: 16 }}>Jak wykonać</h2>
                <ol style={{ paddingLeft: 20, margin: 0 }} className="small">
                  {e.instructions.map((s, i) => <li key={i} style={{ marginBottom: 6 }}>{s}</li>)}
                </ol>
              </>
            )}
            {!media && !e.instructions.length && <p className="mut small">Brak opisu w bazie dla tego ćwiczenia.</p>}
            {e.gif && <div className="small mut" style={{ marginTop: 10 }}>Animacja: © Gym visual (gymvisual.com), baza ExerciseDB</div>}
          </>
        )}
      </div>
    </>
  );
}
