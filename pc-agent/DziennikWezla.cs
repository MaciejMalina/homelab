using System.Globalization;
using System.Text;

namespace JarvisAgent;

public enum RodzajWejscia
{
    Klawiatura,
    Mysz,
    Hid,
}

/// <summary>
/// Pojedyncze zdarzenie Raw Input trzymane wyłącznie w pamięci (ring buffer).
/// Celowo nie zawiera kodów klawiszy ani znaków.
/// </summary>
public readonly record struct ZdarzenieWejsciaRaw(
    long Numer,
    DateTime CzasUtc,
    RodzajWejscia Rodzaj,
    bool Programowe,
    string? NazwaUrzadzenia,
    int Dx,
    int Dy,
    bool MyszAbsolutna,
    ushort PrzyciskiMyszy,
    short KolkoMyszy
);

/// <summary>Leniwe źródła szczegółów — wywoływane wyłącznie przy pojawieniu się blokady lub wejściu w sesji węzła.</summary>
public sealed class ZrodlaSzczegolow
{
    public Func<string?>? Llm { get; init; }
    public Func<string?>? Ssh { get; init; }
    public Func<string?>? Pobieranie { get; init; }
    public Func<string?>? Dzwiek { get; init; }
    public Action? PoPojawieniuBlokadySystemu { get; init; }
    public Func<string, string?>? BladOdczytu { get; init; }
    public Func<string?>? WejscieUzytkownika { get; init; }
}

/// <summary>
/// Dzienny plik logu węzła: logi/wezel-RRRR-MM-DD.log, czas lokalny, samousuwanie po N dniach, limit 5 MB/dobę.
/// Czysty System.IO bez wywołań Windows — testowany bezpośrednio w pc-agent-testy.
/// </summary>
public sealed class PlikDziennika
{
    public const long DomyslnyLimitBajtow = 5L * 1024 * 1024;
    const string PrefiksPliku = "wezel-";
    const string RozszerzeniePliku = ".log";
    const string KomunikatLimitu = "limit dzienny osiągnięty";
    static readonly Encoding Utf8BezBom = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);

    readonly object blokada = new();
    readonly string katalogLogow;
    readonly int dniLogow;
    readonly long limitBajtow;
    readonly Func<DateTime> zegarLokalny;

    DateOnly? ostatniaDoba;
    bool limitOsiagniety;

    public PlikDziennika(
        string katalogLogow,
        int dniLogow = 14,
        long limitBajtow = DomyslnyLimitBajtow,
        Func<DateTime>? zegarLokalny = null)
    {
        this.katalogLogow = katalogLogow;
        this.dniLogow = Math.Max(1, dniLogow);
        this.limitBajtow = Math.Max(64, limitBajtow);
        this.zegarLokalny = zegarLokalny ?? (() => DateTime.Now);
    }

    public string SciezkaDlaDaty(DateOnly data) =>
        Path.Combine(katalogLogow, $"{PrefiksPliku}{data:yyyy-MM-dd}{RozszerzeniePliku}");

    /// <summary>Kasuje pliki pasujące dokładnie do wzorca wezel-RRRR-MM-DD.log starsze niż DniLogow dni.</summary>
    public void PosprzatajStare(DateTime? terazLokalnie = null)
    {
        try
        {
            var dzis = DateOnly.FromDateTime(terazLokalnie ?? zegarLokalny());
            lock (blokada)
            {
                PosprzatajStareWewnatrz(dzis);
            }
        }
        catch
        {
            // błędy kasowania nie mogą wywrócić agenta
        }
    }

    public void Zapisz(string tekst, DateTime? terazLokalnie = null)
    {
        if (string.IsNullOrEmpty(tekst)) return;
        try
        {
            var teraz = terazLokalnie ?? zegarLokalny();
            var doba = DateOnly.FromDateTime(teraz);
            lock (blokada)
            {
                if (ostatniaDoba != doba)
                {
                    ostatniaDoba = doba;
                    limitOsiagniety = false;
                    PosprzatajStareWewnatrz(doba);
                }

                if (limitOsiagniety) return;

                Directory.CreateDirectory(katalogLogow);
                var sciezka = SciezkaDlaDaty(doba);
                var linia = $"{teraz:yyyy-MM-dd HH:mm:ss} {tekst}{Environment.NewLine}";
                var bajtyLinii = Utf8BezBom.GetByteCount(linia);
                var aktualnyRozmiar = File.Exists(sciezka) ? new FileInfo(sciezka).Length : 0L;

                if (aktualnyRozmiar + bajtyLinii > limitBajtow)
                {
                    limitOsiagniety = true;
                    if (!CzyKonczySieLimitem(sciezka))
                    {
                        var granica = $"{teraz:yyyy-MM-dd HH:mm:ss} {KomunikatLimitu}{Environment.NewLine}";
                        File.AppendAllText(sciezka, granica, Utf8BezBom);
                    }
                    return;
                }

                File.AppendAllText(sciezka, linia, Utf8BezBom);
            }
        }
        catch
        {
            // błędy zapisu nie mogą wywrócić agenta
        }
    }

    public void ZapiszWiele(IEnumerable<string> linie, DateTime? terazLokalnie = null)
    {
        var teraz = terazLokalnie ?? zegarLokalny();
        foreach (var linia in linie)
            Zapisz(linia, teraz);
    }

    void PosprzatajStareWewnatrz(DateOnly dzis)
    {
        if (!Directory.Exists(katalogLogow)) return;
        var granica = dzis.AddDays(-dniLogow);
        IEnumerable<string> pliki;
        try
        {
            pliki = Directory.EnumerateFiles(katalogLogow);
        }
        catch
        {
            return;
        }

        foreach (var sciezka in pliki)
        {
            var nazwa = Path.GetFileName(sciezka);
            if (!SprobujOdczytacDatePliku(nazwa, out var dataPliku)) continue;
            if (dataPliku >= granica) continue;
            try
            {
                File.Delete(sciezka);
            }
            catch
            {
                // pojedynczy zablokowany plik nie przerywa sprzątania
            }
        }
    }

    static bool CzyKonczySieLimitem(string sciezka)
    {
        try
        {
            if (!File.Exists(sciezka)) return false;
            using var fs = new FileStream(sciezka, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
            var doOdczytu = (int)Math.Min(fs.Length, 160);
            if (doOdczytu <= 0) return false;
            fs.Seek(-doOdczytu, SeekOrigin.End);
            var bufor = new byte[doOdczytu];
            var wczytano = fs.Read(bufor, 0, doOdczytu);
            var ogon = Utf8BezBom.GetString(bufor, 0, wczytano).TrimEnd();
            return ogon.EndsWith(KomunikatLimitu, StringComparison.Ordinal);
        }
        catch
        {
            return false;
        }
    }

    /// <summary>Sprawdza dokładny wzorzec wezel-RRRR-MM-DD.log oraz poprawność daty kalendarzowej.</summary>
    public static bool SprobujOdczytacDatePliku(string nazwaPliku, out DateOnly data)
    {
        data = default;
        if (nazwaPliku.Length != PrefiksPliku.Length + 10 + RozszerzeniePliku.Length) return false;
        if (!nazwaPliku.StartsWith(PrefiksPliku, StringComparison.Ordinal)) return false;
        if (!nazwaPliku.EndsWith(RozszerzeniePliku, StringComparison.Ordinal)) return false;

        var czescDaty = nazwaPliku.AsSpan(PrefiksPliku.Length, 10);
        if (czescDaty[4] != '-' || czescDaty[7] != '-') return false;
        for (var i = 0; i < 10; i++)
        {
            if (i == 4 || i == 7) continue;
            if (!char.IsAsciiDigit(czescDaty[i])) return false;
        }

        return DateOnly.TryParseExact(czescDaty, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out data);
    }
}

/// <summary>
/// Czysta logika wykrywania zmian między tickami węzła (blokady uśpienia, odliczanie,
/// stany/sygnały gry, wejście w sesji węzła, wybudzenie) — bez wywołań Windows.
/// </summary>
public sealed class SledzenieDziennikaWezla
{
    readonly Dictionary<string, (string Nazwa, DateTime Poczatek)> aktywneBlokady = new(StringComparer.Ordinal);
    readonly HashSet<string> aktywneSygnalyGry = new(StringComparer.Ordinal);

    DateTime ostatniTick;
    DateTime? niepotwierdzoneWejscie;
    bool odliczanieAktywne;
    int? ostatnieDoUspieniaS;

    public SledzenieDziennikaWezla(DateTime czasStartu)
    {
        ostatniTick = czasStartu;
    }

    public List<string> PrzetworzTick(
        MigawkaSygnalow migawka,
        StanWezla poprzedniStan,
        SesjaWezla poprzedniaSesja,
        DecyzjaWezla decyzja,
        RaportWezla raport,
        string poBezczynnosci = "uspij",
        ZrodlaSzczegolow? szczegoly = null)
    {
        var wpisy = new List<string>();

        var dt = migawka.Czas - ostatniTick;
        ostatniTick = migawka.Czas;

        // 1. Wybudzenie (przerwa > 30 s między tickami)
        if (decyzja.Wybudzono)
        {
            niepotwierdzoneWejscie = null;
            var przerwaS = Math.Max(0, (int)Math.Round(dt.TotalSeconds));
            wpisy.Add($"wybudzenie: przerwa między tickami {przerwaS} s (sesja właściciela, okno przejęcia 10 min)");
        }

        // 2. Wejście użytkownika — śledzimy okno potwierdzenia identycznie jak Wezel.cs,
        //    ale zapisujemy WYŁĄCZNIE w sesji węzła oraz w momencie, gdy ją odbiera.
        var potwierdzone = false;
        if (migawka.WykrytoWejscie)
        {
            potwierdzone = niepotwierdzoneWejscie is DateTime pierwsze
                && migawka.Czas - pierwsze <= Wezel.OknoPotwierdzeniaWejscia;
            niepotwierdzoneWejscie = migawka.Czas;
        }

        if (migawka.WykrytoWejscie && poprzedniaSesja == SesjaWezla.Wezel && !decyzja.Wybudzono)
        {
            var opisWejscia = szczegoly?.WejscieUzytkownika?.Invoke();
            if (string.IsNullOrWhiteSpace(opisWejscia)) opisWejscia = "nieznane";
            var etap = potwierdzone ? "potwierdzone — przejęcie sesji" : "pierwsze (niepotwierdzone)";
            wpisy.Add($"wejście użytkownika [{etap}]: {opisWejscia}");
        }

        // 3. Zmiany stanu i sygnałów gry
        var noweSygnalyGry = new HashSet<string>(migawka.SygnalyGry, StringComparer.Ordinal);
        var dodaneGry = noweSygnalyGry.Where(s => !aktywneSygnalyGry.Contains(s)).OrderBy(s => s, StringComparer.Ordinal).ToList();
        var usunieteGry = aktywneSygnalyGry.Where(s => !noweSygnalyGry.Contains(s)).OrderBy(s => s, StringComparer.Ordinal).ToList();
        aktywneSygnalyGry.Clear();
        foreach (var s in noweSygnalyGry) aktywneSygnalyGry.Add(s);

        if (decyzja.ZmienionoStan)
        {
            var sesjaOpis = poprzedniaSesja != decyzja.Sesja
                ? $"{Wezel.SesjaTekst(poprzedniaSesja)} -> {Wezel.SesjaTekst(decyzja.Sesja)}"
                : Wezel.SesjaTekst(decyzja.Sesja);
            var powody = decyzja.Powody.Count > 0 ? string.Join(", ", decyzja.Powody) : "-";
            var czescGry = migawka.SygnalyGry.Count > 0
                ? $"; sygnały gry: {string.Join(", ", migawka.SygnalyGry)}"
                : "";
            wpisy.Add($"stan: {Wezel.StanTekst(poprzedniStan)} -> {Wezel.StanTekst(decyzja.Stan)} (sesja: {sesjaOpis}; powody: {powody}{czescGry})");
        }
        else if (dodaneGry.Count > 0 || usunieteGry.Count > 0)
        {
            var czesci = new List<string>();
            if (dodaneGry.Count > 0) czesci.Add($"pojawiły się: {string.Join(", ", dodaneGry)}");
            if (usunieteGry.Count > 0) czesci.Add($"zniknęły: {string.Join(", ", usunieteGry)}");
            wpisy.Add($"sygnały gry: {string.Join("; ", czesci)}");
        }

        // 4. Blokady uśpienia — klucze kanoniczne (zmiana samych liczb np. MB/s nie generuje wpisu)
        var biezaceBlokady = ZbierzBlokady(migawka, raport.Wlaczony);

        // Pojawienie się nowych blokad (leniwe szczegóły wyłącznie przy pojawieniu się!)
        foreach (var (klucz, nazwa) in biezaceBlokady)
        {
            if (aktywneBlokady.ContainsKey(klucz)) continue;

            aktywneBlokady[klucz] = (nazwa, migawka.Czas);
            var detale = PobierzSzczegolyBlokady(klucz, migawka, szczegoly);
            wpisy.Add(string.IsNullOrWhiteSpace(detale)
                ? $"blokada początek: {nazwa}"
                : $"blokada początek: {nazwa} ({detale})");
        }

        // Zniknięcie dotychczasowych blokad (z czasem trwania)
        var zakonczone = aktywneBlokady.Keys.Where(k => !biezaceBlokady.ContainsKey(k)).ToList();
        foreach (var klucz in zakonczone)
        {
            var (nazwa, poczatek) = aktywneBlokady[klucz];
            aktywneBlokady.Remove(klucz);
            var czasTrwania = migawka.Czas - poczatek;
            if (czasTrwania < TimeSpan.Zero) czasTrwania = TimeSpan.Zero;
            wpisy.Add($"blokada koniec: {nazwa} (trwała {FormatujCzas(czasTrwania)})");
        }

        // 5. Odliczanie do uśpienia / wyłączenia
        var jestWylaczenie = string.Equals(poBezczynnosci, "wylacz", StringComparison.OrdinalIgnoreCase);
        var nazwaAkcjiDopelniacz = jestWylaczenie ? "wyłączenia" : "uśpienia";
        var nazwaAkcjiBiernik = jestWylaczenie ? "wyłączenie" : "uśpienie";

        if (decyzja.Uspij)
        {
            var tryb = raport.NaSucho ? " (na sucho)" : "";
            wpisy.Add($"odliczanie do {nazwaAkcjiDopelniacz}: wyzwolono {nazwaAkcjiBiernik}{tryb}");
            odliczanieAktywne = false;
            ostatnieDoUspieniaS = null;
        }
        else if (!odliczanieAktywne && raport.DoUspieniaS is int startS && startS > 0)
        {
            wpisy.Add($"odliczanie do {nazwaAkcjiDopelniacz}: start ({startS} s)");
            odliczanieAktywne = true;
            ostatnieDoUspieniaS = startS;
        }
        else if (odliczanieAktywne && raport.DoUspieniaS is null)
        {
            var powodyPrzerwania = new List<string>();
            if (decyzja.Wybudzono)
                powodyPrzerwania.Add("wybudzenie");
            if (decyzja.ZmienionoStan)
            {
                var p = decyzja.Powody.Count > 0 ? string.Join(", ", decyzja.Powody) : "-";
                powodyPrzerwania.Add($"zmiana stanu {Wezel.StanTekst(poprzedniStan)} -> {Wezel.StanTekst(decyzja.Stan)} ({p})");
            }
            if (biezaceBlokady.Count > 0)
                powodyPrzerwania.Add($"blokady: {string.Join(", ", biezaceBlokady.Values)}");
            if (powodyPrzerwania.Count == 0)
                powodyPrzerwania.Add("utrata warunków uśpienia");

            var zostalo = ostatnieDoUspieniaS.HasValue ? $"{ostatnieDoUspieniaS.Value} s" : "?";
            wpisy.Add($"odliczanie do {nazwaAkcjiDopelniacz}: przerwane (zostało {zostalo}; powód: {string.Join("; ", powodyPrzerwania)})");
            odliczanieAktywne = false;
            ostatnieDoUspieniaS = null;
        }
        else if (odliczanieAktywne && raport.DoUspieniaS is int biezaceS && biezaceS > 0)
        {
            if (ostatnieDoUspieniaS is int poprzS && biezaceS > poprzS)
                wpisy.Add($"odliczanie do {nazwaAkcjiDopelniacz}: reset (zostało {poprzS} s -> {biezaceS} s)");
            ostatnieDoUspieniaS = biezaceS;
        }

        return wpisy;
    }

    static Dictionary<string, string> ZbierzBlokady(MigawkaSygnalow m, bool wlaczony)
    {
        var wynik = new Dictionary<string, string>(StringComparer.Ordinal);
        if (!wlaczony) wynik["wezel-wylaczony"] = "węzeł wyłączony";
        if (m.LlmZajety) wynik["llm"] = "LLM zajęty";
        if (m.SesjaSsh) wynik["ssh"] = "sesja SSH";
        if (m.Pobieranie) wynik["pobieranie"] = "pobieranie";
        if (m.DzwiekGra) wynik["dzwiek"] = "dźwięk";
        if (m.BlokadaSystemu) wynik["blokada-systemu"] = "blokada uśpienia przez inną aplikację";
        foreach (var blad in m.BledyOdczytu)
            wynik[$"blad:{blad}"] = $"błąd odczytu: {blad}";
        return wynik;
    }

    static string? PobierzSzczegolyBlokady(string klucz, MigawkaSygnalow m, ZrodlaSzczegolow? szczegoly)
    {
        try
        {
            if (klucz == "blokada-systemu")
            {
                szczegoly?.PoPojawieniuBlokadySystemu?.Invoke();
                return null;
            }

            return klucz switch
            {
                "llm" => szczegoly?.Llm?.Invoke(),
                "ssh" => szczegoly?.Ssh?.Invoke(),
                "pobieranie" => szczegoly?.Pobieranie?.Invoke() ?? $"{m.OdbiorMbNaS.ToString("0.0", CultureInfo.InvariantCulture)} MB/s",
                "dzwiek" => szczegoly?.Dzwiek?.Invoke(),
                _ when klucz.StartsWith("blad:", StringComparison.Ordinal) =>
                    szczegoly?.BladOdczytu?.Invoke(klucz["blad:".Length..]),
                _ => null,
            };
        }
        catch (Exception e)
        {
            return $"błąd pobierania szczegółów: {e.Message}";
        }
    }

    public static string FormatujObudzil(string? zrodlo, WynikObudzenia wynik, StanWezla stan, SesjaWezla sesja)
    {
        var z = string.IsNullOrWhiteSpace(zrodlo) ? "brak" : zrodlo.Trim();
        return wynik.Przyjeto
            ? $"obudzil przyjęte (źródło: {z}): {wynik.Powod}; stan: praca -> {Wezel.StanTekst(stan)} (sesja: {Wezel.SesjaTekst(sesja)})"
            : $"obudzil odrzucone (źródło: {z}): {wynik.Powod} (stan={Wezel.StanTekst(stan)}, sesja={Wezel.SesjaTekst(sesja)})";
    }

    public static string FormatujCzas(TimeSpan czas)
    {
        var sekundy = Math.Max(0, (long)Math.Round(czas.TotalSeconds));
        if (sekundy < 60) return $"{sekundy} s";
        var minuty = sekundy / 60;
        var resztaS = sekundy % 60;
        if (minuty < 60) return resztaS == 0 ? $"{minuty} min" : $"{minuty} min {resztaS} s";
        var godziny = minuty / 60;
        var resztaMin = minuty % 60;
        return resztaS == 0
            ? $"{godziny} h {resztaMin} min"
            : $"{godziny} h {resztaMin} min {resztaS} s";
    }

    /// <summary>
    /// Parsuje wynik `powercfg /requests` (wersja EN i PL): pomija sekcje z "None."/"Brak",
    /// zwraca dokładnie jedną linię na każdy aktywny wpis (łącząc linię [TYP] z opisem poniżej).
    /// </summary>
    public static List<string> ParsujPowercfgRequests(string wyjscie)
    {
        var wynik = new List<string>();
        if (string.IsNullOrWhiteSpace(wyjscie)) return wynik;

        string? sekcja = null;
        string? biezacyWpis = null;

        void ZapiszBiezacy()
        {
            if (biezacyWpis is not null && sekcja is not null)
                wynik.Add($"[{sekcja}] {biezacyWpis}");
            biezacyWpis = null;
        }

        foreach (var surowa in wyjscie.Split(new[] { "\r\n", "\n" }, StringSplitOptions.None))
        {
            var linia = surowa.Trim();
            if (linia.Length == 0)
            {
                ZapiszBiezacy();
                continue;
            }

            if (CzyNaglowekSekcjiPowercfg(linia))
            {
                ZapiszBiezacy();
                sekcja = linia[..^1].Trim();
                continue;
            }

            if (sekcja is null) continue;
            if (CzyBrakPowercfg(linia))
            {
                ZapiszBiezacy();
                continue;
            }

            if (linia.StartsWith('['))
            {
                ZapiszBiezacy();
                biezacyWpis = linia;
            }
            else if (biezacyWpis is not null)
            {
                biezacyWpis = $"{biezacyWpis} — {linia}";
            }
            else
            {
                wynik.Add($"[{sekcja}] {linia}");
            }
        }

        ZapiszBiezacy();
        return wynik;
    }

    static bool CzyNaglowekSekcjiPowercfg(string linia) =>
        linia.Length is >= 2 and <= 40
        && linia.EndsWith(':')
        && !linia.StartsWith('[')
        && !linia.Contains('\\');

    static bool CzyBrakPowercfg(string linia) =>
        string.Equals(linia, "None.", StringComparison.OrdinalIgnoreCase)
        || string.Equals(linia, "None", StringComparison.OrdinalIgnoreCase)
        || string.Equals(linia, "Brak.", StringComparison.OrdinalIgnoreCase)
        || string.Equals(linia, "Brak", StringComparison.OrdinalIgnoreCase);

    /// <summary>
    /// Formatuje zebrane zdarzenia wejścia (Raw Input + XInput) do jednej czytelnej linii logu.
    /// Nigdy nie wypisuje kodów klawiszy ani znaków.
    /// </summary>
    public static string FormatujZdarzeniaWejscia(
        IReadOnlyList<ZdarzenieWejsciaRaw> zdarzeniaRaw,
        bool wykrytoLastInput,
        IReadOnlyList<int> zmienionePady,
        string? bladNasluchu)
    {
        var czesci = new List<string>();

        // 1. Pady wykryte przez XInput (pad numer 1..4) + ewentualna ścieżka urządzenia HID z Raw Input
        var sciezkiHid = zdarzeniaRaw
            .Where(z => z.Rodzaj == RodzajWejscia.Hid && !z.Programowe && !string.IsNullOrWhiteSpace(z.NazwaUrzadzenia))
            .Select(z => z.NazwaUrzadzenia!)
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .ToList();

        if (zmienionePady.Count > 0)
        {
            var urzHid = sciezkiHid.Count > 0 ? $" [{string.Join(", ", sciezkiHid)}]" : "";
            foreach (var nr in zmienionePady)
                czesci.Add($"pad numer {nr}{urzHid}");
        }

        // 2. Zgrupowane zdarzenia Raw Input (mysz, klawiatura, PROGRAMOWE, ewentualnie HID bez XInput)
        var istotneRaw = zdarzeniaRaw
            .Where(z => !(z.Rodzaj == RodzajWejscia.Hid && zmienionePady.Count > 0 && !z.Programowe))
            .ToList();

        foreach (var grupa in istotneRaw.GroupBy(z => (z.Rodzaj, z.Programowe, Urzadzenie: z.NazwaUrzadzenia ?? "")))
        {
            var lista = grupa.ToList();
            var ile = lista.Count;
            var urzadzenie = grupa.Key.Programowe
                ? "brak urządzenia"
                : (string.IsNullOrWhiteSpace(grupa.Key.Urzadzenie) ? "nieznane urządzenie" : grupa.Key.Urzadzenie);

            switch (grupa.Key.Rodzaj)
            {
                case RodzajWejscia.Klawiatura:
                {
                    var mnoznik = ile > 1 ? $" (zdarzeń={ile})" : "";
                    var prefix = grupa.Key.Programowe ? "PROGRAMOWE/klawiatura" : "klawiatura";
                    czesci.Add($"{prefix}{mnoznik} [{urzadzenie}]");
                    break;
                }
                case RodzajWejscia.Mysz:
                {
                    var absolutna = lista.Any(z => z.MyszAbsolutna);
                    var dx = absolutna ? lista[^1].Dx : lista.Sum(z => z.Dx);
                    var dy = absolutna ? lista[^1].Dy : lista.Sum(z => z.Dy);
                    ushort przyciski = 0;
                    int kolko = 0;
                    int kolkoH = 0;
                    foreach (var z in lista)
                    {
                        przyciski |= z.PrzyciskiMyszy;
                        if ((z.PrzyciskiMyszy & 0x0400) != 0) kolko += z.KolkoMyszy;
                        if ((z.PrzyciskiMyszy & 0x0800) != 0) kolkoH += z.KolkoMyszy;
                    }
                    var opisRuchu = absolutna ? $"abs x={dx}, y={dy}" : $"dx={dx}, dy={dy}";
                    var opisPrzyciskow = FormatujPrzyciskiMyszy(przyciski, kolko, kolkoH);
                    var mnoznik = ile > 1 ? $", zdarzeń={ile}" : "";
                    var prefix = grupa.Key.Programowe ? "PROGRAMOWE/mysz" : "mysz";
                    czesci.Add($"{prefix} ({opisRuchu}, przyciski={opisPrzyciskow}{mnoznik}) [{urzadzenie}]");
                    break;
                }
                case RodzajWejscia.Hid:
                {
                    var mnoznik = ile > 1 ? $" (zdarzeń={ile})" : "";
                    var prefix = grupa.Key.Programowe ? "PROGRAMOWE/pad" : "pad/HID";
                    czesci.Add($"{prefix}{mnoznik} [{urzadzenie}]");
                    break;
                }
            }
        }

        // 3. Gdy GetLastInputInfo zarejestrował zmianę, ale Raw Input nie ma zdarzeń (awaria lub wejście bez Raw Input)
        if (wykrytoLastInput && !istotneRaw.Any(z => z.Rodzaj is RodzajWejscia.Klawiatura or RodzajWejscia.Mysz))
        {
            if (!string.IsNullOrWhiteSpace(bladNasluchu))
                czesci.Add($"nieznane (awaria nasłuchu Raw Input: {bladNasluchu})");
            else
                czesci.Add("PROGRAMOWE (brak zdarzenia Raw Input — zmiana GetLastInputInfo bez urządzenia)");
        }

        if (czesci.Count == 0)
            return !string.IsNullOrWhiteSpace(bladNasluchu)
                ? $"nieznane (awaria nasłuchu Raw Input: {bladNasluchu})"
                : "nieznane";

        return string.Join("; ", czesci);
    }

    static string FormatujPrzyciskiMyszy(ushort flagi, int kolko, int kolkoH)
    {
        if (flagi == 0) return "brak";
        var lista = new List<string>();
        if ((flagi & 0x0001) != 0) lista.Add("LPM↓");
        if ((flagi & 0x0002) != 0) lista.Add("LPM↑");
        if ((flagi & 0x0004) != 0) lista.Add("PPM↓");
        if ((flagi & 0x0008) != 0) lista.Add("PPM↑");
        if ((flagi & 0x0010) != 0) lista.Add("ŚPM↓");
        if ((flagi & 0x0020) != 0) lista.Add("ŚPM↑");
        if ((flagi & 0x0040) != 0) lista.Add("B4↓");
        if ((flagi & 0x0080) != 0) lista.Add("B4↑");
        if ((flagi & 0x0100) != 0) lista.Add("B5↓");
        if ((flagi & 0x0200) != 0) lista.Add("B5↑");
        if ((flagi & 0x0400) != 0) lista.Add($"kółko={kolko}");
        if ((flagi & 0x0800) != 0) lista.Add($"kółkoH={kolkoH}");
        return lista.Count > 0 ? string.Join(",", lista) : $"0x{flagi:X4}";
    }
}
