"""Nauka głosu „Hey Jarvis” — weryfikator mówcy jak custom verifier z openWakeWord.

Telefon liczy cechy (16 embeddingów × 96 = dokładnie wejście modelu hey_jarvis) i przysyła je tutaj; audio
(WAV 16 kHz) zostaje na malince tylko do podglądu, trening idzie na cechach:
  POST /api/glos/nauka     {"poz": [b64 float32 ×1536, ...], "neg": [...], "wav_poz": b64, "wav_neg": b64}
                           -> zastępuje próbki z nauki (fałszywe wybudzenia zostają), trenuje, zwraca {"model"}
  POST /api/glos/falszywe  {"cechy": [b64, ...], "wav": b64, "wynik": 0.41, "p": 0.73}
                           -> dopisuje jako „to nie ja”, trenuje, zwraca {"model"}
  POST /api/glos/cofnij    {} -> usuwa ostatnie fałszywe wybudzenie, trenuje, zwraca {"model"}
  GET  /api/glos/model     -> {"model": {...} | null}
  GET  /api/glos           -> statystyki (bez wag)
Model = StandardScaler + regresja logistyczna (L2, C=0.001) — to samo, co openwakeword.train_custom_verifier,
tylko policzone numpy (metoda Newtona) zamiast sklearn. Telefon liczy p = sigmoid(((x - mean) / scale) · coef + b).
"""
import base64
import glob
import json
import os
import threading
import time

import numpy as np

DIM = 16 * 96
C = 0.001                      # jak w openWakeWord: mocna regularyzacja, bo próbek jest mało
MIN_POZ, MIN_NEG = 3, 20
MAX_FALSZYWE = 400             # najstarsze fałszywe wybudzenia wypadają
_lock = threading.Lock()
_katalog = None


def init(data_dir):
    global _katalog
    _katalog = os.path.join(data_dir, "glos")
    os.makedirs(os.path.join(_katalog, "falszywe"), exist_ok=True)


def _sciezka(*cz):
    if _katalog is None:
        raise RuntimeError("glos_nauka: brak init()")
    return os.path.join(_katalog, *cz)


def _wektory(lista, pole):
    if not isinstance(lista, list):
        raise ValueError(f"{pole}: oczekiwano listy")
    out = []
    for s in lista:
        v = np.frombuffer(base64.b64decode(s), dtype="<f4")
        if v.size != DIM or not np.all(np.isfinite(v)):
            raise ValueError(f"{pole}: zły wektor cech ({v.size} zamiast {DIM})")
        out.append(v)
    return np.array(out, dtype=np.float32).reshape(-1, DIM)


def _zapisz_wav(plik, b64):
    if b64:
        with open(plik, "wb") as f:
            f.write(base64.b64decode(b64))


def _falszywe():
    pliki = sorted(glob.glob(_sciezka("falszywe", "*.npy")))
    return pliki, (np.vstack([np.load(p) for p in pliki]) if pliki else np.zeros((0, DIM), np.float32))


def _trenuj(X, y):
    """0.5·|w|² + C·Σ logloss, wyraz wolny bez kary (jak sklearn LogisticRegression(C=0.001) po StandardScaler)."""
    X = X.astype(np.float64)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    scale = np.where(std < 1e-12, 1.0, std)
    Z = np.hstack([(X - mean) / scale, np.ones((len(X), 1))])
    kara = np.ones(DIM + 1)
    kara[-1] = 0.0
    w = np.zeros(DIM + 1)
    for _ in range(60):
        p = 1.0 / (1.0 + np.exp(-np.clip(Z @ w, -40, 40)))
        g = kara * w + C * (Z.T @ (p - y))
        H = (Z.T * (C * p * (1 - p))) @ Z
        H[np.diag_indices_from(H)] += kara + 1e-9
        krok = np.linalg.solve(H, g)
        w -= krok
        if np.max(np.abs(krok)) < 1e-8:
            break
    p = 1.0 / (1.0 + np.exp(-np.clip(Z @ w, -40, 40)))
    return mean, scale, w[:-1], float(w[-1]), p


def _przelicz():
    """Trening na: próbki z nauki (poz + neg) + wszystkie fałszywe wybudzenia (neg). Zapisuje model.json."""
    if not os.path.exists(_sciezka("nauka.npz")):
        return None
    d = np.load(_sciezka("nauka.npz"))
    poz, neg = d["poz"], d["neg"]
    pliki, fals = _falszywe()
    X = np.vstack([poz, neg, fals])
    y = np.array([1.0] * len(poz) + [0.0] * (len(neg) + len(fals)))
    t0 = time.time()
    mean, scale, coef, b, p = _trenuj(X, y)
    pp, pn = p[: len(poz)], p[len(poz):]
    # próg dla telefonu: środek między „słabym” Hey Jarvis (25. percentyl) a najwyższą inną mową / fałszywką;
    # przy mało próbek i C=0.001 prawdopodobieństwa bywają poniżej 0.5, więc stałe 0.5 odrzucałoby Twój głos
    p25, nmax = float(np.percentile(pp, 25)), float(pn.max()) if len(pn) else 0.0
    prog = (p25 + nmax) / 2 if p25 > nmax else nmax + 0.02
    prog = min(0.9, max(0.05, prog))
    model = {
        "wersja": int(time.time()),
        "dim": DIM,
        "mean": [round(float(v), 6) for v in mean],
        "scale": [round(float(v), 6) for v in scale],
        "coef": [round(float(v), 7) for v in coef],
        "intercept": round(b, 7),
        "prog": round(prog, 3),
        "n_poz": int(len(poz)), "n_neg": int(len(neg)), "n_falszywe": len(pliki),
        # jak dobrze model rozdziela własne dane treningowe (dla podglądu, nie gwarancja)
        "p_poz_min": round(float(pp.min()), 3), "p_poz_mediana": round(float(np.median(pp)), 3),
        "p_neg_max": round(float(pn.max()), 3) if len(pn) else 0.0,
        "trening_s": round(time.time() - t0, 2),
    }
    tmp = _sciezka("model.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(model, f)
    os.replace(tmp, _sciezka("model.json"))
    print(f"glos: model {model['wersja']} poz={model['n_poz']} neg={model['n_neg']} falszywe={model['n_falszywe']} "
          f"p_poz_min={model['p_poz_min']} p_neg_max={model['p_neg_max']} prog={model['prog']} ({model['trening_s']} s)", flush=True)
    return model


def model():
    try:
        with open(_sciezka("model.json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def statystyki():
    m = model()
    pliki = sorted(glob.glob(_sciezka("falszywe", "*.npy")))
    return {"model": None if m is None else {k: v for k, v in m.items() if k not in ("mean", "scale", "coef")},
            "falszywe": len(pliki),
            "ostatnie_falszywe": [os.path.basename(p)[:-4] for p in pliki[-10:]]}


def nauka(b):
    poz, neg = _wektory(b.get("poz"), "poz"), _wektory(b.get("neg"), "neg")
    if len(poz) < MIN_POZ or len(neg) < MIN_NEG:
        raise ValueError(f"za mało próbek: {len(poz)} „Hey Jarvis” (min. {MIN_POZ}), {len(neg)} innych (min. {MIN_NEG})")
    with _lock:
        np.savez(_sciezka("nauka.tmp.npz"), poz=poz, neg=neg)
        os.replace(_sciezka("nauka.tmp.npz"), _sciezka("nauka.npz"))
        _zapisz_wav(_sciezka("nauka-hey-jarvis.wav"), b.get("wav_poz"))
        _zapisz_wav(_sciezka("nauka-mowa.wav"), b.get("wav_neg"))
        return {"model": _przelicz()}


def falszywe(b):
    cechy = _wektory(b.get("cechy"), "cechy")
    if not len(cechy):
        raise ValueError("cechy: pusto")
    with _lock:
        nazwa = time.strftime("%Y%m%d-%H%M%S") + f"-{float(b.get('wynik') or 0):.2f}-{float(b.get('p') or 0):.2f}"
        np.save(_sciezka("falszywe", nazwa + ".npy"), cechy)
        _zapisz_wav(_sciezka("falszywe", nazwa + ".wav"), b.get("wav"))
        pliki = sorted(glob.glob(_sciezka("falszywe", "*.npy")))
        for stary in pliki[:-MAX_FALSZYWE]:
            for p in (stary, stary[:-4] + ".wav"):
                if os.path.exists(p):
                    os.remove(p)
        print(f"glos: fałszywe wybudzenie {nazwa}", flush=True)
        return {"model": _przelicz(), "zapisane": nazwa}


def cofnij(_b):
    with _lock:
        pliki = sorted(glob.glob(_sciezka("falszywe", "*.npy")))
        if not pliki:
            raise ValueError("brak fałszywych wybudzeń do cofnięcia")
        for p in (pliki[-1], pliki[-1][:-4] + ".wav"):
            if os.path.exists(p):
                os.remove(p)
        return {"model": _przelicz(), "usuniete": os.path.basename(pliki[-1])[:-4]}
