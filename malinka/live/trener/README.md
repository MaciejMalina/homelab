# JARVIS Trener

Webappka treningowa na malince: treningi z Huawei Watch GT 5 (Huawei Health → intervals.icu → appka),
zapis siłowni w trakcie treningu, analiza każdego treningu i plan tygodniowy od Claude Sonnet,
biegi z planu wysyłane z powrotem na zegarek.

Cele (edytowalne w Ustawieniach): półmaraton w jak najlepszym czasie + ogólna tężyzna — podciąganie i siłowanie na rękę,
nogi pod bieganie, FBW. Każda siłownia w planie = ok. 30 min bieżni, potem trening siłowy.

- Adres: `https://<PI_HOST>:8444` (tylko tailnet), kontener `jarvis_trener`, port hosta **8082**
- Stos: Next.js 15 (standalone) + Prisma 6 (klient bez silnika Rust, sterownik better-sqlite3) + SQLite w `./data`
- Harmonogram w procesie appki: synchronizacja co 20 min, plan na kolejny tydzień w niedzielę o 19:00 (zmiana w Ustawieniach)
- Powiadomienia: webhook Discorda JARVIS-a; poranny brief n8n pobiera `GET /api/brief`
- Ćwiczenia: ~55 podstawowych (pod podciąganie, armwrestling, nogi biegacza) + biblioteka
  [free-exercise-db](https://github.com/yuhonas/free-exercise-db) (876 ćw., domena publiczna/Unlicense) z nazwami
  przetłumaczonymi na polski (`src/data/exercise-lib.json`). Zdjęcia ładowane z GitHuba dopiero przy oglądaniu (ⓘ).
  Typy serii: kg×powt., masa ciała (+kg), czas (+kg), dystans (kg + m). Po zmianie katalogu podbij `CATALOG_VERSION`
  w `src/lib/exercises.ts` — appka zsynchronizuje bazę przy starcie (historii nie rusza).

## Jednorazowa konfiguracja kont

1. **intervals.icu** — konto (darmowe) → Settings → Connections → **HUAWEI Health → Connect** (zaloguj Huawei ID),
   w tym samym boksie zaznacz **Upload planned workouts**. W aplikacji Huawei Health: Ja → usługi zewnętrzne (3rd Party Services) →
   **Health Service Kit** musi być połączony. W boksie Huawei kliknij **Download Old Data** (rok historii).
   Klucz: Settings → Developer Settings → API key; Athlete ID z adresu profilu (`i123456`).
2. **Claude API** — platform.claude.com (ten sam mail co claude.ai; plan Pro nie daje kredytów API, rozliczenie osobne):
   Settings → Billing → doładuj (np. $5 ≈ 2–3 miesiące na Sonnecie), Settings → Limits → limit miesięczny, API keys → nowy klucz.
3. Webhook Discorda — ten sam, którego używa reszta JARVIS-a.

## Wdrożenie (malinka)

```bash
# z Windowsa, w katalogu repo jarvis-infra
scp -r malinka/live/trener <user>@malinka:~/

ssh <user>@malinka
cd ~/trener
cp .env.example .env && nano .env      # INTERVALS_*, ANTHROPIC_API_KEY, DISCORD_WEBHOOK
mkdir -p data
docker compose up -d --build           # pierwszy build na malince: kilka–kilkanaście minut
docker compose logs -f --tail=50       # czekaj na "[scheduler] sync {...}"
sudo tailscale serve --bg --https=8444 http://localhost:8082
curl -s http://localhost:8082/api/health
```

Na telefonie: otwórz adres w Chrome → menu ⋮ → **Dodaj do ekranu głównego** (instaluje się jak aplikacja) albo zbuduj APK z `android/` — adres hosta podaj w `android/local.properties` (kopia z `android/local.properties.example`, poza gitem) lub w sekretach `TRENER_HOST` / `TRENER_URL` w GitHub Actions.

## Aktualizacja

```bash
scp -r malinka/live/trener <user>@malinka:~/     # .env i data/ na malince zostają nietknięte
ssh <user>@malinka 'cd ~/trener && docker compose up -d --build'
```

Schemat bazy dopasowuje się sam przy starcie (`prisma db push`), dane zostają.

## Rozwój lokalnie

```bash
npm install
cp .env.example .env    # + DATABASE_URL=file:/pełna/ścieżka/data/dev.sqlite
npx prisma db push
npm run dev             # TRENER_SCHEDULER=off wyłącza harmonogram
npm test                # testy dat i szacunków (Epley, Riegel)
```

## Endpointy

| | |
|---|---|
| `GET /api/health` | healthcheck (Kuma, Docker) |
| `GET /api/brief` | linie do porannego briefu n8n |
| `POST /api/sync` | ręczna synchronizacja z intervals.icu |
| `POST /api/plan` `{week: "current"\|"next", uwagi}` | ułóż/przebuduj plan |
| `POST /api/chat` `{message}` | rozmowa z trenerem |
