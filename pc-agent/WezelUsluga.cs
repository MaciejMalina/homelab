using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace JarvisAgent;

/// <summary>
/// Usługa węzła GPU: pętla co 3 s na własnym wątku (SetThreadExecutionState działa per wątek),
/// wykonuje decyzje maszyny stanów, zarządza llama-server, usypianiem i trwałym stanem wezel-stan.json.
/// </summary>
public sealed class WezelUsluga : IDisposable
{
    const int InterwalMs = 3000;
    static readonly JsonSerializerOptions JsonOpcje = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        PropertyNameCaseInsensitive = true,
    };

    readonly KonfiguracjaWezla cfg;
    readonly Sygnaly sygnaly;
    readonly Wezel wezel;
    readonly PlikDziennika dziennik;
    readonly SledzenieDziennikaWezla sledzenie;
    readonly NasluchWejscia nasluchWejscia;
    readonly object blokada = new();
    readonly AutoResetEvent budzik = new(false);
    readonly Thread watek;
    volatile bool zakonczono;
    bool uruchomiono;
    bool trzymamZasilanie;
    long poprzedniNumerRawInput;
    int powercfgWTrakcie;

    static string PlikStanu => Path.Combine(Konfiguracja.Katalog, "wezel-stan.json");

    sealed record TrwalyStan(bool TrybGry, bool Wlaczony);

    public WezelUsluga(KonfiguracjaWezla cfg)
    {
        this.cfg = cfg;
        sygnaly = new Sygnaly(cfg);
        var trwaly = WczytajStan();
        var czasStartu = DateTime.UtcNow;
        var czasStartuSystemu = TimeSpan.FromMilliseconds(Environment.TickCount64);
        wezel = new Wezel(cfg, czasStartu, czasStartuSystemu, trwaly.TrybGry, trwaly.Wlaczony);
        dziennik = new PlikDziennika(Path.Combine(Konfiguracja.Katalog, "logi"), cfg.DniLogow);
        sledzenie = new SledzenieDziennikaWezla(czasStartu);
        nasluchWejscia = new NasluchWejscia();
        watek = new Thread(Petla) { IsBackground = true, Name = "Wezel" };
    }

    public void Start()
    {
        if (uruchomiono) return;
        uruchomiono = true;
        dziennik.PosprzatajStare();
        nasluchWejscia.Start();
        Log.Zapisz($"Węzeł: start (stan={Wezel.StanTekst(wezel.Stan)}, sesja={Wezel.SesjaTekst(wezel.Sesja)}, naSucho={cfg.NaSucho}, wlaczony={wezel.Wlaczony}, trybGry={wezel.TrybGry})");
        dziennik.Zapisz($"start węzła: stan={Wezel.StanTekst(wezel.Stan)}, sesja={Wezel.SesjaTekst(wezel.Sesja)}, naSucho={cfg.NaSucho}, wlaczony={wezel.Wlaczony}, trybGry={wezel.TrybGry}, minutyDoUspienia={cfg.MinutyDoUspienia}, poBezczynnosci={cfg.PoBezczynnosci}, dniLogow={cfg.DniLogow}");
        watek.Start();
    }

    public RaportWezla Stan()
    {
        lock (blokada) return wezel.Raport();
    }

    public RaportWezla UstawTryb(bool? trybGry, bool? wlaczony)
    {
        TrwalyStan doZapisu;
        RaportWezla raport;
        lock (blokada)
        {
            wezel.UstawTryb(trybGry, wlaczony);
            doZapisu = new TrwalyStan(wezel.TrybGry, wezel.Wlaczony);
            raport = wezel.Raport();
        }
        ZapiszStan(doZapisu);
        Log.Zapisz($"Węzeł: zmiana trybu (trybGry={doZapisu.TrybGry}, wlaczony={doZapisu.Wlaczony})");
        dziennik.Zapisz($"zmiana trybu: trybGry={doZapisu.TrybGry}, wlaczony={doZapisu.Wlaczony}");
        budzik.Set();
        return raport;
    }

    public RaportWezla Obudzil(string? zrodlo)
    {
        WynikObudzenia wynik;
        RaportWezla raport;
        StanWezla stanPo;
        SesjaWezla sesjaPo;
        lock (blokada)
        {
            wynik = wezel.Obudzil(DateTime.UtcNow, zrodlo);
            raport = wezel.Raport();
            stanPo = wezel.Stan;
            sesjaPo = wezel.Sesja;
        }
        dziennik.Zapisz(SledzenieDziennikaWezla.FormatujObudzil(zrodlo, wynik, stanPo, sesjaPo));
        if (!wynik.Przyjeto)
        {
            Log.Zapisz($"Węzeł: odrzucono obudzil ({zrodlo ?? "brak"}): {wynik.Powod}");
            throw new InvalidOperationException(wynik.Powod);
        }
        Log.Zapisz($"Węzeł: praca -> wolny ({wynik.Powod})");
        budzik.Set();
        return raport;
    }

    void Petla()
    {
        try
        {
            while (!zakonczono)
            {
                try
                {
                    WykonajTick();
                }
                catch (Exception e)
                {
                    Log.Zapisz($"Węzeł: nieoczekiwany błąd pętli: {e.Message}");
                }
                budzik.WaitOne(InterwalMs);
            }
        }
        finally
        {
            ZwolnijZasilanie();
        }
    }

    void WykonajTick()
    {
        // Zdejmujemy własną blokadę na tym samym wątku przed CallNtPowerInformation
        var byloTrzymane = trzymamZasilanie;
        if (byloTrzymane)
        {
            SetThreadExecutionState(Sygnaly.ES_CONTINUOUS);
            trzymamZasilanie = false;
        }

        MigawkaSygnalow migawka;
        DecyzjaWezla decyzja;
        RaportWezla raport;
        StanWezla poprzedniStan;
        SesjaWezla poprzedniaSesja;
        var odNumeruRaw = poprzedniNumerRawInput;
        try
        {
            var (blokadaSystemu, bladBlokady) = Sygnaly.OdczytajBlokadeSystemu();
            migawka = sygnaly.Odczytaj(DateTime.UtcNow, blokadaSystemu, bladBlokady);
            poprzedniNumerRawInput = nasluchWejscia.AktualnyNumer;

            lock (blokada)
            {
                poprzedniStan = wezel.Stan;
                poprzedniaSesja = wezel.Sesja;
                decyzja = wezel.Krok(migawka);
                raport = wezel.Raport();
            }
        }
        catch
        {
            if (byloTrzymane && !cfg.NaSucho)
                UstawTrzymanieZasilania(true);
            throw;
        }

        // Zarządzanie blokadą uśpienia (w stanie wolny poza trybem na sucho)
        UstawTrzymanieZasilania(decyzja.TrzymajZasilanie && !cfg.NaSucho);

        var zrodla = new ZrodlaSzczegolow
        {
            Llm = () => sygnaly.SzczegolyLlm(),
            Ssh = Sygnaly.SzczegolySsh,
            Pobieranie = () => sygnaly.SzczegolyPobierania(),
            Dzwiek = Sygnaly.SzczegolyAudio,
            PoPojawieniuBlokadySystemu = UruchomPowercfgWTle,
            BladOdczytu = nazwa => sygnaly.KomunikatBledu(nazwa),
            WejscieUzytkownika = () => OpiszWejscieUzytkownika(odNumeruRaw),
        };
        var wpisyDziennika = sledzenie.PrzetworzTick(
            migawka,
            poprzedniStan,
            poprzedniaSesja,
            decyzja,
            raport,
            cfg.PoBezczynnosci,
            zrodla);
        if (wpisyDziennika.Count > 0)
            dziennik.ZapiszWiele(wpisyDziennika);

        if (decyzja.Wybudzono)
            Log.Zapisz("Węzeł: wykryto wybudzenie — sesja właściciela, okno przejęcia 10 min");

        if (decyzja.ZmienionoStan)
        {
            var opisPowodow = decyzja.Powody.Count > 0 ? string.Join(", ", decyzja.Powody) : "-";
            Log.Zapisz($"Węzeł: {Wezel.StanTekst(poprzedniStan)} -> {Wezel.StanTekst(decyzja.Stan)} (sesja={Wezel.SesjaTekst(decyzja.Sesja)}; {opisPowodow})");
        }

        if (decyzja.ZatrzymajLlm) ZatrzymajLlm();
        if (decyzja.UruchomLlm) UruchomLlm();
        if (decyzja.Uspij) UspijKomputer();
    }

    string OpiszWejscieUzytkownika(long odNumeruRaw)
    {
        var zdarzenia = nasluchWejscia.PobierzOd(odNumeruRaw, zapasoweOdUtc: DateTime.UtcNow - TimeSpan.FromSeconds(1));
        if (zdarzenia.Count > 0)
        {
            var maksNumer = zdarzenia[^1].Numer;
            if (maksNumer > poprzedniNumerRawInput) poprzedniNumerRawInput = maksNumer;
        }
        return SledzenieDziennikaWezla.FormatujZdarzeniaWejscia(
            zdarzenia,
            sygnaly.OstatnieWejscieZLastInput,
            sygnaly.OstatnieZmienionePady,
            nasluchWejscia.Blad);
    }

    void UruchomPowercfgWTle()
    {
        if (Interlocked.CompareExchange(ref powercfgWTrakcie, 1, 0) != 0) return;
        _ = Task.Run(() =>
        {
            try
            {
                var (sukces, wpisy, blad) = Sygnaly.PobierzPowercfgRequests();
                if (!sukces)
                {
                    dziennik.Zapisz($"powercfg /requests: błąd ({blad})");
                }
                else if (wpisy.Count == 0)
                {
                    dziennik.Zapisz("powercfg /requests: brak wpisów (żądanie już zwolnione albo nienazwane przez system)");
                }
                else
                {
                    foreach (var wpis in wpisy)
                        dziennik.Zapisz($"powercfg /requests: {wpis}");
                }
            }
            catch (Exception e)
            {
                dziennik.Zapisz($"powercfg /requests: wyjątek ({e.Message})");
            }
            finally
            {
                Interlocked.Exchange(ref powercfgWTrakcie, 0);
            }
        });
    }

    void UstawTrzymanieZasilania(bool trzymaj)
    {
        if (trzymaj)
        {
            SetThreadExecutionState(Sygnaly.ES_CONTINUOUS | Sygnaly.ES_SYSTEM_REQUIRED);
            trzymamZasilanie = true;
        }
        else if (trzymamZasilanie)
        {
            SetThreadExecutionState(Sygnaly.ES_CONTINUOUS);
            trzymamZasilanie = false;
        }
    }

    void ZwolnijZasilanie()
    {
        if (!trzymamZasilanie) return;
        try { SetThreadExecutionState(Sygnaly.ES_CONTINUOUS); }
        catch { /* ignoruj przy zamykaniu */ }
        trzymamZasilanie = false;
    }

    void ZatrzymajLlm()
    {
        if (cfg.NaSucho)
        {
            Log.Zapisz($"Węzeł: na sucho: zatrzymałbym {cfg.ZadanieLlm}");
            dziennik.Zapisz($"LLM: na sucho — zatrzymałbym {cfg.ZadanieLlm}");
            return;
        }

        Log.Zapisz($"Węzeł: zatrzymuję {cfg.ZadanieLlm}");
        dziennik.Zapisz($"LLM: zatrzymuję {cfg.ZadanieLlm}");
        UruchomSchtasks($"/End /TN \"{cfg.ZadanieLlm}\"");

        var zabite = 0;
        foreach (var p in Process.GetProcessesByName("llama-server"))
        {
            using (p)
            {
                try
                {
                    p.Kill(entireProcessTree: true);
                    zabite++;
                }
                catch (Exception e)
                {
                    Log.Zapisz($"Węzeł: nie udało się zakończyć llama-server ({p.Id}): {e.Message}");
                }
            }
        }
        if (zabite > 0) Log.Zapisz($"Węzeł: zakończono pozostałe procesy llama-server ({zabite})");
    }

    void UruchomLlm()
    {
        if (cfg.NaSucho)
        {
            Log.Zapisz($"Węzeł: na sucho: uruchomiłbym {cfg.ZadanieLlm}");
            dziennik.Zapisz($"LLM: na sucho — uruchomiłbym {cfg.ZadanieLlm}");
            return;
        }

        Log.Zapisz($"Węzeł: wznawiam {cfg.ZadanieLlm}");
        dziennik.Zapisz($"LLM: wznawiam {cfg.ZadanieLlm}");
        UruchomSchtasks($"/Run /TN \"{cfg.ZadanieLlm}\"");
    }

    void UspijKomputer()
    {
        if (cfg.NaSucho)
        {
            Log.Zapisz("Węzeł: na sucho: uśpiłbym komputer");
            return;
        }

        ZwolnijZasilanie();
        if (string.Equals(cfg.PoBezczynnosci, "wylacz", StringComparison.OrdinalIgnoreCase))
        {
            // 30 s na ewentualne "shutdown /a"
            Log.Zapisz("Węzeł: wyłączam komputer");
            using var p = Process.Start(new ProcessStartInfo("shutdown.exe", "/s /t 30") { CreateNoWindow = true, UseShellExecute = false });
            return;
        }
        Log.Zapisz("Węzeł: usypiam komputer");
        if (!SetSuspendState(false, false, false))
            Log.Zapisz($"Węzeł: SetSuspendState błąd {Marshal.GetLastWin32Error()}");
    }

    static void UruchomSchtasks(string argumenty)
    {
        try
        {
            using var p = Process.Start(new ProcessStartInfo("schtasks", argumenty)
            {
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardError = true,
            });
            if (p is null) return;
            if (!p.WaitForExit(5000))
            {
                Log.Zapisz($"Węzeł: schtasks {argumenty} — przekroczono 5 s");
                return;
            }
            if (p.ExitCode != 0)
            {
                var err = p.StandardError.ReadToEnd().Trim();
                Log.Zapisz($"Węzeł: schtasks {argumenty} kod {p.ExitCode}: {err}");
            }
        }
        catch (Exception e)
        {
            Log.Zapisz($"Węzeł: schtasks {argumenty}: {e.Message}");
        }
    }

    static TrwalyStan WczytajStan()
    {
        try
        {
            if (File.Exists(PlikStanu))
            {
                var s = JsonSerializer.Deserialize<TrwalyStan>(File.ReadAllText(PlikStanu), JsonOpcje);
                if (s is not null) return s;
            }
        }
        catch (Exception e)
        {
            Log.Zapisz($"Węzeł: błąd odczytu {PlikStanu}: {e.Message}");
        }
        return new TrwalyStan(TrybGry: false, Wlaczony: true);
    }

    static void ZapiszStan(TrwalyStan stan)
    {
        try
        {
            var tmp = PlikStanu + ".tmp";
            File.WriteAllText(tmp, JsonSerializer.Serialize(stan, JsonOpcje));
            File.Move(tmp, PlikStanu, overwrite: true);
        }
        catch (Exception e)
        {
            Log.Zapisz($"Węzeł: błąd zapisu {PlikStanu}: {e.Message}");
        }
    }

    public void Dispose()
    {
        zakonczono = true;
        budzik.Set();
        if (uruchomiono && watek.IsAlive)
            watek.Join(2000);
        nasluchWejscia.Dispose();
        budzik.Dispose();
    }

    [DllImport("kernel32.dll")]
    static extern uint SetThreadExecutionState(uint esFlags);

    [DllImport("powrprof.dll", SetLastError = true)]
    static extern bool SetSuspendState(bool hibernate, bool forceCritical, bool disableWakeEvent);
}
