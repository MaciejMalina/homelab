namespace JarvisAgent;

/// <summary>Konfiguracja agenta węzła GPU (sekcja Wezel w agent.json).</summary>
public sealed class KonfiguracjaWezla
{
    public bool NaSucho { get; set; } = true;
    public int MinutyDoUspienia { get; set; } = 20;
    public int MinutyPoGrze { get; set; } = 5;
    /// <summary>Co zrobić po bezczynności w stanie wolny: "uspij" (S3) albo "wylacz" (S5).</summary>
    public string PoBezczynnosci { get; set; } = "uspij";
    public List<int> IgnorowaneAppId { get; set; } = new() { 431960 };
    public List<string> FolderyGier { get; set; } = new()
    {
        @"C:\Program Files\Epic Games",
        @"C:\Riot Games",
        @"C:\XboxGames",
    };
    public List<string> IgnorowaneFoldery { get; set; } = new()
    {
        "wallpaper_engine",
        "Steamworks Shared",
        "SteamVR",
        "Riot Client",
        "Launcher",
    };
    public List<string> ProcesyGier { get; set; } = new();
    public string ZadanieLlm { get; set; } = "llama-server";
    /// <summary>Ile dni trzymać pliki dziennika węzła (logi/wezel-RRRR-MM-DD.log); domyślnie 14, min 1.</summary>
    public int DniLogow { get; set; } = 14;

    public void UzupelnijDomyslne()
    {
        IgnorowaneAppId ??= new() { 431960 };
        FolderyGier ??= new() { @"C:\Program Files\Epic Games", @"C:\Riot Games", @"C:\XboxGames" };
        IgnorowaneFoldery ??= new() { "wallpaper_engine", "Steamworks Shared", "SteamVR", "Riot Client", "Launcher" };
        ProcesyGier ??= new();
        if (string.IsNullOrWhiteSpace(ZadanieLlm)) ZadanieLlm = "llama-server";
        if (MinutyDoUspienia < 1) MinutyDoUspienia = 20;
        if (MinutyPoGrze < 0) MinutyPoGrze = 5;
        if (DniLogow < 1) DniLogow = 14;
    }
}

public enum StanWezla
{
    Gra,
    Praca,
    Wolny,
}

public enum SesjaWezla
{
    Wlasciciel,
    Wezel,
}

/// <summary>Migawka sygnałów z jednego ticka, przekazywana do czystej logiki węzła.</summary>
public sealed record MigawkaSygnalow(
    DateTime Czas,
    IReadOnlyList<string> SygnalyGry,
    bool WykrytoWejscie,
    int BezczynnoscS,
    bool LlmDziala,
    bool LlmZajety,
    bool SesjaSsh,
    bool Pobieranie,
    double OdbiorMbNaS,
    bool DzwiekGra,
    bool BlokadaSystemu,
    IReadOnlyList<string> BledyOdczytu
)
{
    public static MigawkaSygnalow Pusta(DateTime czas) => new(
        Czas: czas,
        SygnalyGry: Array.Empty<string>(),
        WykrytoWejscie: false,
        BezczynnoscS: 0,
        LlmDziala: false,
        LlmZajety: false,
        SesjaSsh: false,
        Pobieranie: false,
        OdbiorMbNaS: 0,
        DzwiekGra: false,
        BlokadaSystemu: false,
        BledyOdczytu: Array.Empty<string>()
    );
}

/// <summary>Decyzje wyliczone przez maszynę stanów w danym ticku.</summary>
public sealed record DecyzjaWezla(
    StanWezla Stan,
    SesjaWezla Sesja,
    bool ZmienionoStan,
    bool Wybudzono,
    bool ZatrzymajLlm,
    bool UruchomLlm,
    bool Uspij,
    bool TrzymajZasilanie,
    IReadOnlyList<string> Powody
);

public sealed record StanLlm(bool Dziala, bool Zajety);

/// <summary>Stan zwracany przez GET /api/wezel.</summary>
public sealed record RaportWezla(
    string Stan,
    string Sesja,
    List<string> Powody,
    bool TrybGry,
    bool Wlaczony,
    bool NaSucho,
    int BezczynnoscS,
    int? DoUspieniaS,
    List<string> Blokady,
    StanLlm Llm
);

public sealed record WynikObudzenia(bool Przyjeto, string Powod);

/// <summary>
/// Czysta logika węzła GPU (bez wywołań Windows/zegara): stany gra / praca / wolny,
/// przejmowanie sesji po WoL, zatrzymywanie/wznawianie LLM i odliczanie do uśpienia.
/// </summary>
public sealed class Wezel
{
    public static readonly TimeSpan ProgWybudzenia = TimeSpan.FromSeconds(30);
    public static readonly TimeSpan OknoStartuSystemu = TimeSpan.FromMinutes(5);
    public static readonly TimeSpan OknoPrzejecia = TimeSpan.FromMinutes(10);
    public static readonly TimeSpan TolerancjaWejsciaPoWybudzeniu = TimeSpan.FromSeconds(15);
    /// <summary>Wejście liczy się dopiero, gdy powtórzy się w tym oknie (pojedyncze drgnięcie myszy to nie właściciel).</summary>
    public static readonly TimeSpan OknoPotwierdzeniaWejscia = TimeSpan.FromSeconds(60);

    /// <summary>Sygnał pełnoekranowego okna (nie D3D). Sam nie dowodzi gry: potrafi go dać ekran po starcie Windows.</summary>
    public const string SygnalPelnyEkranZajety = "pełny ekran (zajęty)";
    /// <summary>Tak długo po ostatnim wejściu (mysz/klawiatura/pad) pełne okno liczy się jako gra.</summary>
    public static readonly TimeSpan OknoWejsciaDlaPelnegoEkranu = TimeSpan.FromMinutes(10);

    readonly KonfiguracjaWezla cfg;
    DateTime? ostatnieWejscie;
    DateTime? niepotwierdzoneWejscie;

    StanWezla stan = StanWezla.Praca;
    SesjaWezla sesja = SesjaWezla.Wlasciciel;
    bool trybGry;
    bool wlaczony;

    DateTime ostatniTick;
    DateTime? ostatnieWybudzenie;
    bool byloWejsciePoWybudzeniu;
    bool przejecieZablokowane;
    string? zrodloObudzenia;
    string powodPracy = "sesja właściciela";

    DateTime? ostatniSygnalGry;
    bool wznowLlmPoGrze;
    DateTime? ostatnieZatrzymanieLlm;

    DateTime? poczatekBezczynnosciDoUspienia;
    int? doUspieniaS;
    int bezczynnoscS;
    bool llmDziala;
    bool llmZajety;
    List<string> powody = new() { "sesja właściciela" };
    List<string> blokady = new();

    public Wezel(KonfiguracjaWezla cfg, DateTime czasStartu, TimeSpan czasOdStartuSystemu, bool trybGry = false, bool wlaczony = true)
    {
        this.cfg = cfg;
        this.trybGry = trybGry;
        this.wlaczony = wlaczony;
        ostatniTick = czasStartu;

        if (czasOdStartuSystemu < OknoStartuSystemu)
        {
            ostatnieWybudzenie = czasStartu;
            powodPracy = "po starcie systemu (sesja właściciela)";
        }
        else
        {
            ostatnieWybudzenie = null;
            powodPracy = "start na działającym systemie";
        }
        powody = trybGry ? new() { "tryb gry (ręczny)" } : new() { powodPracy };
    }

    public StanWezla Stan => stan;
    public SesjaWezla Sesja => sesja;
    public bool TrybGry => trybGry;
    public bool Wlaczony => wlaczony;

    public void UstawTryb(bool? nowyTrybGry, bool? nowyWlaczony)
    {
        if (nowyTrybGry.HasValue) trybGry = nowyTrybGry.Value;
        if (nowyWlaczony.HasValue)
        {
            wlaczony = nowyWlaczony.Value;
            if (!wlaczony)
            {
                poczatekBezczynnosciDoUspienia = null;
                doUspieniaS = null;
            }
        }
    }

    /// <summary>Żądanie przejęcia sesji dla węzła (POST /api/wezel/obudzil).</summary>
    public WynikObudzenia Obudzil(DateTime teraz, string? zrodlo)
    {
        if (stan == StanWezla.Gra || trybGry)
            return new(false, "trwa gra lub włączony tryb gry");

        if (ostatnieWybudzenie is null)
            return new(false, "brak świeżego wybudzenia (agent uruchomiony na działającym systemie)");

        if (teraz - ostatnieWybudzenie.Value >= OknoPrzejecia)
            return new(false, "minęło ponad 10 min od wybudzenia");

        if (byloWejsciePoWybudzeniu)
            return new(false, "wykryto wejście właściciela po wybudzeniu");

        if (przejecieZablokowane)
            return new(false, "sesja została przejęta przez właściciela");

        sesja = SesjaWezla.Wezel;
        stan = StanWezla.Wolny;
        zrodloObudzenia = string.IsNullOrWhiteSpace(zrodlo) ? "wol" : zrodlo.Trim();
        powody = new() { $"obudzony przez: {zrodloObudzenia}" };
        return new(true, $"przejęto sesję węzła ({zrodloObudzenia})");
    }

    /// <summary>Wykonuje jeden krok maszyny stanów na podstawie migawki sygnałów.</summary>
    public DecyzjaWezla Krok(MigawkaSygnalow m)
    {
        var poprzedniStan = stan;
        var poprzedniaSesja = sesja;
        var wybudzono = false;

        var dt = m.Czas - ostatniTick;
        if (dt > ProgWybudzenia)
        {
            wybudzono = true;
            sesja = SesjaWezla.Wlasciciel;
            ostatnieWybudzenie = m.Czas;
            byloWejsciePoWybudzeniu = false;
            przejecieZablokowane = false;
            zrodloObudzenia = null;
            powodPracy = "wybudzenie (sesja właściciela)";
            poczatekBezczynnosciDoUspienia = null;
            doUspieniaS = null;
            ostatniSygnalGry = null;
            niepotwierdzoneWejscie = null;
            ostatnieWejscie = null;
        }
        ostatniTick = m.Czas;

        bezczynnoscS = Math.Max(0, m.BezczynnoscS);
        llmDziala = m.LlmDziala;
        llmZajety = m.LlmZajety;

        // Wejście właściciela: dopiero drugie wykrycie w oknie potwierdzenia
        var potwierdzone = false;
        if (m.WykrytoWejscie)
        {
            potwierdzone = niepotwierdzoneWejscie is DateTime pierwsze && m.Czas - pierwsze <= OknoPotwierdzeniaWejscia;
            niepotwierdzoneWejscie = m.Czas;
            ostatnieWejscie = m.Czas;
        }

        if (potwierdzone)
        {
            if (sesja == SesjaWezla.Wezel)
            {
                sesja = SesjaWezla.Wlasciciel;
                byloWejsciePoWybudzeniu = true;
                przejecieZablokowane = true;
                zrodloObudzenia = null;
                powodPracy = "wejście właściciela";
                poczatekBezczynnosciDoUspienia = null;
                doUspieniaS = null;
            }
            else if (ostatnieWybudzenie is DateTime wyb && m.Czas - wyb > TolerancjaWejsciaPoWybudzeniu)
            {
                byloWejsciePoWybudzeniu = true;
                powodPracy = "wejście właściciela";
            }
        }

        // Sygnały gry i odstęp po grze (domyślnie 5 min)
        var ktosPrzyKomputerze = ostatnieWejscie is DateTime ow && m.Czas - ow < OknoWejsciaDlaPelnegoEkranu;
        var sygnalyGry = m.SygnalyGry.Where(s => ktosPrzyKomputerze || s != SygnalPelnyEkranZajety).ToList();
        var aktywneSygnalyGry = sygnalyGry.Count > 0;
        if (aktywneSygnalyGry)
            ostatniSygnalGry = m.Czas;

        var okresPoGrze = TimeSpan.FromMinutes(Math.Max(0, cfg.MinutyPoGrze));
        var wOdstepiePoGrze = !aktywneSygnalyGry
            && ostatniSygnalGry is DateTime ostGra
            && m.Czas - ostGra < okresPoGrze;

        var jestGra = trybGry || aktywneSygnalyGry || wOdstepiePoGrze;

        StanWezla nowyStan;
        var nowePowody = new List<string>();
        if (jestGra)
        {
            nowyStan = StanWezla.Gra;
            sesja = SesjaWezla.Wlasciciel;
            przejecieZablokowane = true;
            zrodloObudzenia = null;
            powodPracy = "po grze (sesja właściciela)";

            if (trybGry) nowePowody.Add("tryb gry (ręczny)");
            if (aktywneSygnalyGry) nowePowody.AddRange(sygnalyGry);
            else if (wOdstepiePoGrze && ostatniSygnalGry is DateTime og)
            {
                var zostalo = (int)Math.Ceiling((okresPoGrze - (m.Czas - og)).TotalSeconds);
                nowePowody.Add($"odstęp po grze ({Math.Max(1, zostalo)} s)");
            }
        }
        else if (sesja == SesjaWezla.Wezel)
        {
            nowyStan = StanWezla.Wolny;
            nowePowody.Add(string.IsNullOrWhiteSpace(zrodloObudzenia)
                ? "sesja węzła"
                : $"obudzony przez: {zrodloObudzenia}");
        }
        else
        {
            nowyStan = StanWezla.Praca;
            nowePowody.Add(powodPracy);
        }

        // Przejścia LLM przy wejściu/wyjściu z gry
        var zatrzymajLlm = false;
        var uruchomLlm = false;
        if (nowyStan == StanWezla.Gra)
        {
            // Nie tylko przy wejściu w grę: LLM uruchomiony w trakcie gry też zatrzymujemy (ponawiamy co minutę).
            if (m.LlmDziala && (ostatnieZatrzymanieLlm is not DateTime oz || m.Czas - oz >= TimeSpan.FromMinutes(1)))
            {
                zatrzymajLlm = true;
                wznowLlmPoGrze = true;
                ostatnieZatrzymanieLlm = m.Czas;
            }
        }
        else if (poprzedniStan == StanWezla.Gra)
        {
            ostatnieZatrzymanieLlm = null;
            if (wznowLlmPoGrze)
            {
                uruchomLlm = true;
                wznowLlmPoGrze = false;
            }
        }

        stan = nowyStan;
        powody = nowePowody;

        // Blokady uśpienia
        var noweBlokady = new List<string>();
        if (!wlaczony) noweBlokady.Add("węzeł wyłączony");
        if (m.LlmZajety) noweBlokady.Add("LLM zajęty");
        if (m.SesjaSsh) noweBlokady.Add("sesja SSH");
        if (m.Pobieranie) noweBlokady.Add($"pobieranie ({m.OdbiorMbNaS:0.0} MB/s)");
        if (m.DzwiekGra) noweBlokady.Add("dźwięk");
        if (m.BlokadaSystemu) noweBlokady.Add("blokada uśpienia przez inną aplikację");
        foreach (var blad in m.BledyOdczytu)
            noweBlokady.Add($"błąd odczytu: {blad}");
        blokady = noweBlokady;

        // Odliczanie do uśpienia — tylko w stanie wolny, gdy węzeł włączony i bez blokad
        var uspij = false;
        var mozeUsypiac = stan == StanWezla.Wolny && wlaczony && noweBlokady.Count == 0;
        if (!mozeUsypiac)
        {
            poczatekBezczynnosciDoUspienia = null;
            doUspieniaS = null;
        }
        else
        {
            poczatekBezczynnosciDoUspienia ??= m.Czas;
            var progUspienia = TimeSpan.FromMinutes(Math.Max(1, cfg.MinutyDoUspienia));
            var minelo = m.Czas - poczatekBezczynnosciDoUspienia.Value;
            if (minelo >= progUspienia)
            {
                uspij = true;
                doUspieniaS = 0;
                // Zerujemy licznik po wyzwoleniu uśpienia (w trybie na sucho albo przy nieudanym uśpieniu nie spamuje co 3 s)
                poczatekBezczynnosciDoUspienia = null;
            }
            else
            {
                doUspieniaS = (int)Math.Ceiling((progUspienia - minelo).TotalSeconds);
            }
        }

        var zmieniono = stan != poprzedniStan || sesja != poprzedniaSesja;
        var trzymajZasilanie = stan == StanWezla.Wolny && wlaczony && !uspij;

        return new DecyzjaWezla(
            Stan: stan,
            Sesja: sesja,
            ZmienionoStan: zmieniono,
            Wybudzono: wybudzono,
            ZatrzymajLlm: zatrzymajLlm,
            UruchomLlm: uruchomLlm,
            Uspij: uspij,
            TrzymajZasilanie: trzymajZasilanie,
            Powody: powody
        );
    }

    public RaportWezla Raport() => new(
        Stan: StanTekst(stan),
        Sesja: SesjaTekst(sesja),
        Powody: new List<string>(powody),
        TrybGry: trybGry,
        Wlaczony: wlaczony,
        NaSucho: cfg.NaSucho,
        BezczynnoscS: bezczynnoscS,
        DoUspieniaS: doUspieniaS,
        Blokady: new List<string>(blokady),
        Llm: new StanLlm(llmDziala, llmZajety)
    );

    public static string StanTekst(StanWezla s) => s switch
    {
        StanWezla.Gra => "gra",
        StanWezla.Praca => "praca",
        StanWezla.Wolny => "wolny",
        _ => "praca",
    };

    public static string SesjaTekst(SesjaWezla s) => s switch
    {
        SesjaWezla.Wlasciciel => "wlasciciel",
        SesjaWezla.Wezel => "wezel",
        _ => "wlasciciel",
    };
}
