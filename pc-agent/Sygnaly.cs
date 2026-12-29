using System.Diagnostics;
using System.Globalization;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32;
using NAudio.CoreAudioApi;

namespace JarvisAgent;

/// <summary>Odczyt sygnałów Windows dla węzła GPU (gry, wejście, LLM, SSH, sieć, audio, blokady uśpienia).</summary>
public sealed class Sygnaly
{
    const string SciezkaSunshine = @"C:\Program Files\Sunshine\config\sunshine.log";
    const int ProgSpustu = 30;
    const int MartwaStrefaGalki = 8000;
    const int ProgZmianyGalki = 1000;
    const int ProgZmianySpustu = 5;
    const float ProgAudio = 0.001f;
    const double ProgPobieraniaMbNaS = 1.0;
    const double ProgCpuLlmS = 0.5;
    const int RozmiarOknaSieci = 5;
    const int LimitOgonaSunshine = 256 * 1024;
    const int HResultBrakUrzadzeniaAudio = unchecked((int)0x80070490);

    static readonly Regex RegexSciezkaVdf = new("\"path\"\\s+\"([^\"]+)\"", RegexOptions.IgnoreCase | RegexOptions.Compiled);
    static readonly string[] WirtualneKarty =
    {
        "virtual", "vethernet", "hyper-v", "vmware", "vbox", "virtualbox",
        "loopback", "tap-", "wintun", "tailscale", "wireguard", "zerotier",
        "teredo", "isatap", "bluetooth", "npcap", "wsl", "docker", "tunnel",
    };

    readonly KonfiguracjaWezla cfg;
    // Zaraz po starcie (logowanie) Windows przez kilka sekund zgłasza QUNS_BUSY mimo braku gry
    readonly long startMs = Environment.TickCount64;
    const long RozruchMs = 60_000;
    readonly HashSet<int> ignorowaneAppId;
    readonly HashSet<string> ignorowaneFoldery;
    readonly HashSet<string> procesyGier;

    // Cache folderów gier z VDF + configu
    List<string> folderyGier = new();
    DateTime ostatnieOdswiezenieFolderow = DateTime.MinValue;
    DateTime? czasVdf;

    // Stan przyrostowego odczytu sunshine.log
    long sunshinePozycja;
    bool sunshineAktywna;
    bool sunshineZainicjalizowany;

    // Stan wejścia (klawiatura/mysz + XInput 0..3)
    bool bylPierwszyInput;
    uint poprzedniInputTick;
    readonly XINPUT_GAMEPAD?[] poprzedniePady = new XINPUT_GAMEPAD?[4];
    DateTime? ostatniInputPad;
    bool brakXInput;
    bool ostatnieWejscieZLastInput;
    List<int> ostatnieZmienionePady = new();

    // Stan próbek CPU llama-server
    DateTime poprzedniCzasLlm = DateTime.MinValue;
    Dictionary<int, TimeSpan> poprzednieCzasyLlm = new();
    bool ostatniLlmZajety;
    List<(int Pid, double PrzyrostCpuS, double DtS)> ostatnieProcesyLlm = new();

    // Stan próbek odbioru sieci
    DateTime poprzedniCzasSieci = DateTime.MinValue;
    Dictionary<string, long> poprzednieBajtySieci = new();
    readonly Queue<double> probkiSieciMbNaS = new();
    double ostatniOdbiorMbNaS;
    List<(string Nazwa, string Opis, double MbNaS)> ostatnieKartySieci = new();

    // Tłumienie powtarzających się logów błędów + ostatnie komunikaty wyjątków dla dziennika węzła
    readonly HashSet<string> zalogowaneBledy = new(StringComparer.Ordinal);
    readonly Dictionary<string, string> ostatnieKomunikatyBledow = new(StringComparer.Ordinal);

    public Sygnaly(KonfiguracjaWezla cfg)
    {
        this.cfg = cfg;
        ignorowaneAppId = new HashSet<int>(cfg.IgnorowaneAppId);
        ignorowaneFoldery = new HashSet<string>(cfg.IgnorowaneFoldery, StringComparer.OrdinalIgnoreCase);
        procesyGier = new HashSet<string>(
            cfg.ProcesyGier.Select(n => n.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ? n[..^4] : n),
            StringComparer.OrdinalIgnoreCase);
    }

    public MigawkaSygnalow Odczytaj(DateTime teraz, bool blokadaSystemu, string? bladBlokadySystemu)
    {
        var gry = new List<string>();
        var bledy = new List<string>();
        ostatnieKomunikatyBledow.Clear();
        ostatnieWejscieZLastInput = false;
        ostatnieZmienionePady = new List<int>();
        if (bladBlokadySystemu is not null) bledy.Add(bladBlokadySystemu);

        Wykonaj("steam", bledy, () =>
        {
            var powod = OdczytajSteam();
            if (powod is not null) gry.Add(powod);
        });

        Wykonaj("procesy-gier", bledy, () =>
        {
            OdczytajProcesyGier(teraz, gry);
        });

        Wykonaj("pelny-ekran", bledy, () =>
        {
            var powod = OdczytajStanPowiadomien();
            if (powod is not null) gry.Add(powod);
        });

        Wykonaj("sunshine", bledy, () =>
        {
            if (OdczytajSunshine()) gry.Add("Sunshine: aktywna sesja");
        });

        var wykrytoWejscie = false;
        var bezczynnoscS = 0;
        Wykonaj("wejscie", bledy, () =>
        {
            (wykrytoWejscie, bezczynnoscS) = OdczytajWejscie(teraz);
        });

        var llmDziala = false;
        var llmZajety = false;
        Wykonaj("llm", bledy, () =>
        {
            (llmDziala, llmZajety) = OdczytajLlm(teraz);
        });

        var ssh = false;
        Wykonaj("ssh", bledy, () =>
        {
            ssh = OdczytajSsh();
        });

        var pobieranie = false;
        var odbiorMbNaS = ostatniOdbiorMbNaS;
        Wykonaj("siec", bledy, () =>
        {
            (pobieranie, odbiorMbNaS) = OdczytajSiec(teraz);
        });

        var dzwiekGra = false;
        Wykonaj("audio", bledy, () =>
        {
            dzwiekGra = OdczytajAudio();
        });

        // Oczyść logowane błędy dla źródeł, które znów działają poprawnie
        var biezaceBledy = new HashSet<string>(bledy, StringComparer.Ordinal);
        zalogowaneBledy.RemoveWhere(k => !biezaceBledy.Contains(k));

        return new MigawkaSygnalow(
            Czas: teraz,
            SygnalyGry: gry,
            WykrytoWejscie: wykrytoWejscie,
            BezczynnoscS: bezczynnoscS,
            LlmDziala: llmDziala,
            LlmZajety: llmZajety,
            SesjaSsh: ssh,
            Pobieranie: pobieranie,
            OdbiorMbNaS: odbiorMbNaS,
            DzwiekGra: dzwiekGra,
            BlokadaSystemu: blokadaSystemu,
            BledyOdczytu: bledy
        );
    }

    void Wykonaj(string nazwa, List<string> bledy, Action akcja)
    {
        try
        {
            akcja();
        }
        catch (Exception e)
        {
            bledy.Add(nazwa);
            ostatnieKomunikatyBledow[nazwa] = e.Message;
            if (zalogowaneBledy.Add(nazwa))
                Log.Zapisz($"Węzeł: błąd odczytu [{nazwa}]: {e.Message}");
        }
    }

    public bool OstatnieWejscieZLastInput => ostatnieWejscieZLastInput;
    public IReadOnlyList<int> OstatnieZmienionePady => ostatnieZmienionePady;
    public string? KomunikatBledu(string nazwa) => ostatnieKomunikatyBledow.TryGetValue(nazwa, out var msg) ? msg : null;

    // ------------------------------------------------------------------ 1. Steam RunningAppID
    string? OdczytajSteam()
    {
        using var klucz = Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam");
        var wartosc = klucz?.GetValue("RunningAppID");
        if (wartosc is null) return null;
        var appId = Convert.ToInt32(wartosc);
        if (appId == 0 || ignorowaneAppId.Contains(appId)) return null;
        return $"Steam: gra {appId}";
    }

    // ------------------------------------------------------------------ 2. Procesy w folderach gier
    void OdczytajProcesyGier(DateTime teraz, List<string> gry)
    {
        OdswiezFolderyGier(teraz);
        var znalezione = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        foreach (var p in Process.GetProcesses())
        {
            using (p)
            {
                try
                {
                    if (procesyGier.Contains(p.ProcessName))
                    {
                        var opis = $"proces gry: {p.ProcessName}";
                        if (znalezione.Add(opis)) gry.Add(opis);
                        continue;
                    }

                    if (folderyGier.Count == 0) continue;
                    var sciezka = SciezkaProcesu(p.Id);
                    if (string.IsNullOrEmpty(sciezka)) continue;

                    foreach (var folder in folderyGier)
                    {
                        if (!sciezka.StartsWith(folder, StringComparison.OrdinalIgnoreCase)) continue;
                        var reszta = sciezka[folder.Length..];
                        var sep = reszta.IndexOf(Path.DirectorySeparatorChar);
                        var podfolder = sep > 0 ? reszta[..sep] : Path.GetFileNameWithoutExtension(reszta);
                        if (sep > 0 && ignorowaneFoldery.Contains(podfolder)) break;

                        var opis = $"gra: {podfolder}";
                        if (znalezione.Add(opis)) gry.Add(opis);
                        break;
                    }
                }
                catch
                {
                    // proces zdążył się zakończyć albo brak dostępu do pojedynczego procesu
                }
            }
        }
    }

    void OdswiezFolderyGier(DateTime teraz)
    {
        var sciezkaSteam = ZnajdzSciezkeSteam();
        var plikVdf = sciezkaSteam is not null ? Path.Combine(sciezkaSteam, "steamapps", "libraryfolders.vdf") : null;
        DateTime? nowyCzasVdf = plikVdf is not null && File.Exists(plikVdf) ? File.GetLastWriteTimeUtc(plikVdf) : null;

        if (folderyGier.Count > 0 && teraz - ostatnieOdswiezenieFolderow < TimeSpan.FromMinutes(5) && nowyCzasVdf == czasVdf)
            return;

        var lista = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        void DodajFolder(string? sciezka)
        {
            if (string.IsNullOrWhiteSpace(sciezka)) return;
            try
            {
                var pelna = Path.GetFullPath(sciezka.Trim());
                if (!pelna.EndsWith(Path.DirectorySeparatorChar)) pelna += Path.DirectorySeparatorChar;
                lista.Add(pelna);
            }
            catch { /* błędna ścieżka w configu/VDF */ }
        }

        if (sciezkaSteam is not null)
            DodajFolder(Path.Combine(sciezkaSteam, "steamapps", "common"));

        if (plikVdf is not null && File.Exists(plikVdf))
        {
            try
            {
                var tresc = File.ReadAllText(plikVdf);
                foreach (Match m in RegexSciezkaVdf.Matches(tresc))
                {
                    var biblioteka = m.Groups[1].Value.Replace(@"\\", @"\");
                    DodajFolder(Path.Combine(biblioteka, "steamapps", "common"));
                }
            }
            catch { /* uszkodzony/zajęty VDF — zostają pozostałe foldery */ }
        }

        foreach (var f in cfg.FolderyGier) DodajFolder(f);

        folderyGier = lista.ToList();
        ostatnieOdswiezenieFolderow = teraz;
        czasVdf = nowyCzasVdf;
    }

    static string? ZnajdzSciezkeSteam()
    {
        using (var k = Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam"))
        {
            if (k?.GetValue("SteamPath") is string s && !string.IsNullOrWhiteSpace(s)) return s;
        }
        using (var k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\WOW6432Node\Valve\Steam"))
        {
            if (k?.GetValue("InstallPath") is string s && !string.IsNullOrWhiteSpace(s)) return s;
        }
        const string domyslny = @"C:\Program Files (x86)\Steam";
        return Directory.Exists(domyslny) ? domyslny : null;
    }

    static string? SciezkaProcesu(int pid)
    {
        var uchwyt = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
        if (uchwyt == IntPtr.Zero) return null;
        try
        {
            var sb = new StringBuilder(512);
            var dlugosc = sb.Capacity;
            return QueryFullProcessImageNameW(uchwyt, 0, sb, ref dlugosc) ? sb.ToString() : null;
        }
        finally
        {
            CloseHandle(uchwyt);
        }
    }

    // ------------------------------------------------------------------ 3. SHQueryUserNotificationState
    string? OdczytajStanPowiadomien()
    {
        var hr = SHQueryUserNotificationState(out var stan);
        if (hr != 0) throw new InvalidOperationException($"SHQueryUserNotificationState zwrócił 0x{hr:X8}");
        return stan switch
        {
            QUERY_USER_NOTIFICATION_STATE.QUNS_BUSY => Environment.TickCount64 - startMs < RozruchMs ? null : Wezel.SygnalPelnyEkranZajety,
            QUERY_USER_NOTIFICATION_STATE.QUNS_RUNNING_D3D_FULL_SCREEN => "pełny ekran",
            QUERY_USER_NOTIFICATION_STATE.QUNS_PRESENTATION_MODE => "tryb prezentacji",
            _ => null,
        };
    }

    // ------------------------------------------------------------------ 4. Sunshine log
    bool OdczytajSunshine()
    {
        if (!File.Exists(SciezkaSunshine))
        {
            sunshineAktywna = false;
            sunshinePozycja = 0;
            sunshineZainicjalizowany = false;
            return false;
        }

        using var fs = new FileStream(SciezkaSunshine, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        var dlugosc = fs.Length;

        if (!sunshineZainicjalizowany || dlugosc < sunshinePozycja)
        {
            sunshineAktywna = false;
            var start = Math.Max(0, dlugosc - LimitOgonaSunshine);
            fs.Seek(start, SeekOrigin.Begin);
            using var sr = new StreamReader(fs, Encoding.UTF8, detectEncodingFromByteOrderMarks: true, leaveOpen: true);
            if (start > 0) sr.ReadLine(); // pomiń potencjalnie uciętą pierwszą linię
            PrzetworzLinieSunshine(sr);
            sunshinePozycja = fs.Position;
            sunshineZainicjalizowany = true;
            return sunshineAktywna;
        }

        if (dlugosc > sunshinePozycja)
        {
            fs.Seek(sunshinePozycja, SeekOrigin.Begin);
            using var sr = new StreamReader(fs, Encoding.UTF8, detectEncodingFromByteOrderMarks: false, leaveOpen: true);
            PrzetworzLinieSunshine(sr);
            sunshinePozycja = fs.Position;
        }

        return sunshineAktywna;
    }

    void PrzetworzLinieSunshine(StreamReader sr)
    {
        while (sr.ReadLine() is string linia)
        {
            if (linia.Contains("CLIENT CONNECTED", StringComparison.OrdinalIgnoreCase))
                sunshineAktywna = true;
            else if (linia.Contains("CLIENT DISCONNECTED", StringComparison.OrdinalIgnoreCase))
                sunshineAktywna = false;
        }
    }

    // ------------------------------------------------------------------ 5. Wejście właściciela (mysz/klawiatura + XInput)
    (bool wykryto, int bezczynnoscS) OdczytajWejscie(DateTime teraz)
    {
        var lii = new LASTINPUTINFO { cbSize = (uint)Marshal.SizeOf<LASTINPUTINFO>() };
        if (!GetLastInputInfo(ref lii))
            throw new InvalidOperationException($"GetLastInputInfo błąd {Marshal.GetLastWin32Error()}");

        var wykryto = false;
        var wykrytoLastInput = false;
        if (!bylPierwszyInput)
        {
            bylPierwszyInput = true;
            poprzedniInputTick = lii.dwTime;
        }
        else if (lii.dwTime != poprzedniInputTick)
        {
            wykryto = true;
            wykrytoLastInput = true;
            poprzedniInputTick = lii.dwTime;
        }
        ostatnieWejscieZLastInput = wykrytoLastInput;

        var terazTick = unchecked((uint)Environment.TickCount64);
        var bezczynnoscMs = unchecked(terazTick - lii.dwTime);
        var bezczynnoscS = (int)(bezczynnoscMs / 1000);

        var zmienionePady = OdczytajPady();
        ostatnieZmienionePady = zmienionePady;
        if (zmienionePady.Count > 0)
        {
            wykryto = true;
            ostatniInputPad = teraz;
        }

        if (ostatniInputPad is DateTime padCzas)
        {
            var padS = Math.Max(0, (int)(teraz - padCzas).TotalSeconds);
            if (padS < bezczynnoscS) bezczynnoscS = padS;
        }

        return (wykryto, bezczynnoscS);
    }

    List<int> OdczytajPady()
    {
        var zmienione = new List<int>();
        if (brakXInput) return zmienione;
        for (uint i = 0; i < 4; i++)
        {
            uint wynik;
            XINPUT_STATE stan;
            try
            {
                wynik = XInputGetState(i, out stan);
            }
            catch (DllNotFoundException)
            {
                brakXInput = true;
                return zmienione;
            }

            if (wynik != 0)
            {
                poprzedniePady[i] = null;
                continue;
            }

            var norm = NormalizujPad(stan.Gamepad);
            if (poprzedniePady[i] is not XINPUT_GAMEPAD poprz)
            {
                poprzedniePady[i] = norm;
                continue;
            }

            if (CzyZmienionyPad(poprz, norm))
            {
                zmienione.Add((int)i + 1);
                poprzedniePady[i] = norm;
            }
            else if (norm.wButtons == 0 && norm.bLeftTrigger == 0 && norm.bRightTrigger == 0
                && norm.sThumbLX == 0 && norm.sThumbLY == 0 && norm.sThumbRX == 0 && norm.sThumbRY == 0)
            {
                poprzedniePady[i] = norm;
            }
        }
        return zmienione;
    }

    static XINPUT_GAMEPAD NormalizujPad(XINPUT_GAMEPAD g) => new()
    {
        wButtons = g.wButtons,
        bLeftTrigger = g.bLeftTrigger > ProgSpustu ? g.bLeftTrigger : (byte)0,
        bRightTrigger = g.bRightTrigger > ProgSpustu ? g.bRightTrigger : (byte)0,
        sThumbLX = Math.Abs((int)g.sThumbLX) > MartwaStrefaGalki ? g.sThumbLX : (short)0,
        sThumbLY = Math.Abs((int)g.sThumbLY) > MartwaStrefaGalki ? g.sThumbLY : (short)0,
        sThumbRX = Math.Abs((int)g.sThumbRX) > MartwaStrefaGalki ? g.sThumbRX : (short)0,
        sThumbRY = Math.Abs((int)g.sThumbRY) > MartwaStrefaGalki ? g.sThumbRY : (short)0,
    };

    static bool CzyZmienionyPad(XINPUT_GAMEPAD a, XINPUT_GAMEPAD b) =>
        a.wButtons != b.wButtons
        || Math.Abs(a.bLeftTrigger - b.bLeftTrigger) > ProgZmianySpustu
        || Math.Abs(a.bRightTrigger - b.bRightTrigger) > ProgZmianySpustu
        || Math.Abs((int)a.sThumbLX - b.sThumbLX) > ProgZmianyGalki
        || Math.Abs((int)a.sThumbLY - b.sThumbLY) > ProgZmianyGalki
        || Math.Abs((int)a.sThumbRX - b.sThumbRX) > ProgZmianyGalki
        || Math.Abs((int)a.sThumbRY - b.sThumbRY) > ProgZmianyGalki;

    // ------------------------------------------------------------------ 6. llama-server
    (bool dziala, bool zajety) OdczytajLlm(DateTime teraz)
    {
        var procesy = Process.GetProcessesByName("llama-server");
        if (procesy.Length == 0)
        {
            poprzednieCzasyLlm.Clear();
            ostatnieProcesyLlm.Clear();
            poprzedniCzasLlm = teraz;
            ostatniLlmZajety = false;
            return (false, false);
        }

        // Gdy tick wywołano wcześniej niż po ~2,5 s (np. z endpointu HTTP), zachowaj poprzedni wynik zajętości
        var dt = (teraz - poprzedniCzasLlm).TotalSeconds;
        if (poprzedniCzasLlm != DateTime.MinValue && dt < 2.5)
        {
            foreach (var p in procesy) p.Dispose();
            return (true, ostatniLlmZajety);
        }

        var nowe = new Dictionary<int, TimeSpan>();
        var szczegolyProcesow = new List<(int Pid, double PrzyrostCpuS, double DtS)>();
        double przyrostCpuS = 0;
        var bladOdczytuCpu = false;

        foreach (var p in procesy)
        {
            using (p)
            {
                try
                {
                    var czas = p.TotalProcessorTime;
                    nowe[p.Id] = czas;
                    double delta = 0;
                    if (poprzednieCzasyLlm.TryGetValue(p.Id, out var stary))
                    {
                        delta = Math.Max(0, (czas - stary).TotalSeconds);
                        przyrostCpuS += delta;
                    }
                    szczegolyProcesow.Add((p.Id, delta, dt > 0 ? dt : 0));
                }
                catch (InvalidOperationException)
                {
                    // proces zakończył się w trakcie odczytu
                }
                catch
                {
                    bladOdczytuCpu = true;
                }
            }
        }

        poprzednieCzasyLlm = nowe;
        ostatnieProcesyLlm = szczegolyProcesow;
        poprzedniCzasLlm = teraz;
        ostatniLlmZajety = bladOdczytuCpu || przyrostCpuS > ProgCpuLlmS;
        if (bladOdczytuCpu) throw new InvalidOperationException("brak dostępu do czasu CPU llama-server");
        return (true, ostatniLlmZajety);
    }

    public string SzczegolyLlm()
    {
        if (ostatnieProcesyLlm.Count == 0) return "brak aktywnych procesów llama-server";
        var rdzenie = Math.Max(1, Environment.ProcessorCount);
        var czesci = new List<string>(ostatnieProcesyLlm.Count);
        foreach (var (pid, przyrost, dt) in ostatnieProcesyLlm)
        {
            if (dt > 0)
            {
                var procRdzenia = przyrost / dt * 100.0;
                var procCaly = procRdzenia / rdzenie;
                czesci.Add(string.Create(CultureInfo.InvariantCulture,
                    $"llama-server PID {pid}: +{przyrost:0.00} s CPU w {dt:0.0} s ({procRdzenia:0}% 1 rdzenia, {procCaly:0.0}% CPU)"));
            }
            else
            {
                czesci.Add(string.Create(CultureInfo.InvariantCulture, $"llama-server PID {pid}: +{przyrost:0.00} s CPU"));
            }
        }
        return string.Join("; ", czesci);
    }

    // ------------------------------------------------------------------ 7. SSH (TCP ESTABLISHED na porcie 22)
    static bool OdczytajSsh() =>
        IPGlobalProperties.GetIPGlobalProperties()
            .GetActiveTcpConnections()
            .Any(c => c.State == TcpState.Established && c.LocalEndPoint.Port == 22);

    /// <summary>Wywoływane wyłącznie przy pojawieniu się blokady SSH — zbiera zdalne adresy:port.</summary>
    public static string SzczegolySsh()
    {
        try
        {
            var polaczenia = IPGlobalProperties.GetIPGlobalProperties()
                .GetActiveTcpConnections()
                .Where(c => c.State == TcpState.Established && c.LocalEndPoint.Port == 22)
                .Select(c => FormatujEndpoint(c.RemoteEndPoint))
                .ToList();
            return polaczenia.Count > 0 ? string.Join(", ", polaczenia) : "brak połączeń (zdążyło się zamknąć)";
        }
        catch (Exception e)
        {
            return $"błąd odczytu połączeń SSH: {e.Message}";
        }
    }

    static string FormatujEndpoint(IPEndPoint ep)
    {
        var ip = ep.Address.IsIPv4MappedToIPv6 ? ep.Address.MapToIPv4() : ep.Address;
        return ip.AddressFamily == AddressFamily.InterNetworkV6 ? $"[{ip}]:{ep.Port}" : $"{ip}:{ep.Port}";
    }

    // ------------------------------------------------------------------ 8. Odbiór sieci z fizycznych kart
    (bool pobieranie, double mbNaS) OdczytajSiec(DateTime teraz)
    {
        var dt = (teraz - poprzedniCzasSieci).TotalSeconds;
        if (poprzedniCzasSieci != DateTime.MinValue && dt < 2.0)
            return (ostatniOdbiorMbNaS >= ProgPobieraniaMbNaS, ostatniOdbiorMbNaS);

        var biezace = new Dictionary<string, long>();
        var karty = new List<(string Nazwa, string Opis, double MbNaS)>();
        long przyrostBajtow = 0;

        foreach (var nic in NetworkInterface.GetAllNetworkInterfaces())
        {
            if (!CzyFizycznaKarta(nic)) continue;
            var odebrane = nic.GetIPStatistics().BytesReceived;
            biezace[nic.Id] = odebrane;
            if (poprzednieBajtySieci.TryGetValue(nic.Id, out var stare) && odebrane >= stare)
            {
                var przyrost = odebrane - stare;
                przyrostBajtow += przyrost;
                if (poprzedniCzasSieci != DateTime.MinValue && dt > 0 && dt <= 30)
                    karty.Add((nic.Name, nic.Description, przyrost / dt / 1_000_000.0));
            }
        }

        if (poprzedniCzasSieci != DateTime.MinValue && dt > 0 && dt <= 30)
        {
            var mbNaS = przyrostBajtow / dt / 1_000_000.0;
            probkiSieciMbNaS.Enqueue(mbNaS);
            while (probkiSieciMbNaS.Count > RozmiarOknaSieci) probkiSieciMbNaS.Dequeue();
            ostatniOdbiorMbNaS = probkiSieciMbNaS.Average();
            ostatnieKartySieci = karty;
        }
        else
        {
            probkiSieciMbNaS.Clear();
            ostatnieKartySieci.Clear();
            ostatniOdbiorMbNaS = 0;
        }

        poprzednieBajtySieci = biezace;
        poprzedniCzasSieci = teraz;
        return (ostatniOdbiorMbNaS >= ProgPobieraniaMbNaS, ostatniOdbiorMbNaS);
    }

    public string SzczegolyPobierania()
    {
        var aktywneKarty = ostatnieKartySieci
            .OrderByDescending(k => k.MbNaS)
            .Where(k => k.MbNaS >= 0.01)
            .Select(k => string.Create(CultureInfo.InvariantCulture, $"{k.Nazwa} ({k.Opis}): {k.MbNaS:0.0} MB/s"))
            .ToList();
        var srednia = string.Create(CultureInfo.InvariantCulture, $"średnia {ostatniOdbiorMbNaS:0.0} MB/s");
        return aktywneKarty.Count > 0 ? $"{srednia}; karty: {string.Join(", ", aktywneKarty)}" : srednia;
    }

    static bool CzyFizycznaKarta(NetworkInterface nic)
    {
        if (nic.OperationalStatus != OperationalStatus.Up) return false;
        if (nic.NetworkInterfaceType is not (
            NetworkInterfaceType.Ethernet or
            NetworkInterfaceType.Wireless80211 or
            NetworkInterfaceType.GigabitEthernet or
            NetworkInterfaceType.FastEthernetT or
            NetworkInterfaceType.FastEthernetFx or
            NetworkInterfaceType.Ethernet3Megabit))
            return false;

        var opis = $"{nic.Name} {nic.Description}";
        foreach (var slowo in WirtualneKarty)
        {
            if (opis.Contains(slowo, StringComparison.OrdinalIgnoreCase)) return false;
        }
        return true;
    }

    // ------------------------------------------------------------------ 9. Audio (szczyt na domyślnym wyjściu)
    static bool OdczytajAudio()
    {
        try
        {
            using var en = new MMDeviceEnumerator();
            using var dom = en.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);
            return dom.AudioMeterInformation.MasterPeakValue > ProgAudio;
        }
        catch (COMException e) when (e.HResult == HResultBrakUrzadzeniaAudio)
        {
            return false;
        }
    }

    /// <summary>Wywoływane wyłącznie przy pojawieniu się blokady dźwięku — odczytuje sesje audio powyżej progu.</summary>
    public static string SzczegolyAudio()
    {
        try
        {
            using var en = new MMDeviceEnumerator();
            using var dom = en.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);
            var szczytGlowny = dom.AudioMeterInformation.MasterPeakValue;
            var aktywne = new List<(string Nazwa, float Szczyt)>();

            var mgr = dom.AudioSessionManager;
            mgr.RefreshSessions();
            var sesje = mgr.Sessions;
            for (var i = 0; i < sesje.Count; i++)
            {
                try
                {
                    var s = sesje[i];
                    var szczyt = s.AudioMeterInformation.MasterPeakValue;
                    if (szczyt <= ProgAudio) continue;

                    string nazwa;
                    if (s.IsSystemSoundsSession)
                    {
                        nazwa = "Dźwięki systemowe";
                    }
                    else
                    {
                        var pid = s.GetProcessID;
                        nazwa = NazwaProcesuAudio(pid, s.DisplayName);
                    }
                    aktywne.Add((nazwa, szczyt));
                }
                catch
                {
                    // pojedyncza sesja mogła się zamknąć
                }
            }

            var glownyTekst = string.Create(CultureInfo.InvariantCulture, $"szczyt główny {szczytGlowny:0.000}");
            if (aktywne.Count == 0)
                return $"{glownyTekst}; brak sesji powyżej progu";

            var lista = aktywne
                .OrderByDescending(a => a.Szczyt)
                .Select(a => string.Create(CultureInfo.InvariantCulture, $"{a.Nazwa}: {a.Szczyt:0.000}"));
            return $"{glownyTekst}; sesje: {string.Join(", ", lista)}";
        }
        catch (COMException e) when (e.HResult == HResultBrakUrzadzeniaAudio)
        {
            return "brak domyślnego urządzenia audio";
        }
        catch (Exception e)
        {
            return $"błąd odczytu sesji audio: {e.Message}";
        }
    }

    static string NazwaProcesuAudio(uint pid, string? wyswietlana)
    {
        if (pid > 0)
        {
            try
            {
                using var p = Process.GetProcessById((int)pid);
                return $"{p.ProcessName} (PID {pid})";
            }
            catch
            {
                // proces zdążył się zakończyć
            }
        }
        if (!string.IsNullOrWhiteSpace(wyswietlana) && !wyswietlana.StartsWith('@'))
            return pid > 0 ? $"{wyswietlana} (PID {pid})" : wyswietlana;
        return pid > 0 ? $"PID {pid}" : "nieznany proces";
    }

    // ------------------------------------------------------------------ 10. SystemExecutionState + powercfg /requests
    public static (bool blokada, string? blad) OdczytajBlokadeSystemu()
    {
        var status = CallNtPowerInformation(
            SystemExecutionStateInfoLevel,
            IntPtr.Zero,
            0,
            out var stan,
            sizeof(uint));
        if (status != 0)
            return (true, $"zasilanie (0x{status:X8})");
        return ((stan & (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)) != 0, null);
    }

    /// <summary>
    /// Uruchamia `powercfg /requests` z limitem 5 s (wywoływane poza wątkiem pętli węzła, raz przy pojawieniu się blokady).
    /// </summary>
    public static (bool Sukces, List<string> Wpisy, string? Blad) PobierzPowercfgRequests()
    {
        try
        {
            using var p = Process.Start(new ProcessStartInfo("powercfg.exe", "/requests")
            {
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
            });
            if (p is null)
                return (false, new List<string>(), "nie udało się uruchomić powercfg.exe");

            var stdoutTask = WczytajWszystkieBajtyAsync(p.StandardOutput.BaseStream);
            var stderrTask = WczytajWszystkieBajtyAsync(p.StandardError.BaseStream);

            if (!p.WaitForExit(5000))
            {
                try { p.Kill(entireProcessTree: true); } catch { /* ignoruj */ }
                return (false, new List<string>(), "przekroczono limit 5 s");
            }

            Task.WaitAll(new Task[] { stdoutTask, stderrTask }, 1000);
            var wyjscie = DekodujOem(stdoutTask.IsCompletedSuccessfully ? stdoutTask.Result : Array.Empty<byte>());
            var bladTekst = DekodujOem(stderrTask.IsCompletedSuccessfully ? stderrTask.Result : Array.Empty<byte>()).Trim();

            if (p.ExitCode != 0)
            {
                var szczegol = !string.IsNullOrWhiteSpace(bladTekst) ? bladTekst : wyjscie.Trim();
                return (false, new List<string>(), $"kod {p.ExitCode}: {szczegol}");
            }

            return (true, SledzenieDziennikaWezla.ParsujPowercfgRequests(wyjscie), null);
        }
        catch (Exception e)
        {
            return (false, new List<string>(), e.Message);
        }
    }

    static async Task<byte[]> WczytajWszystkieBajtyAsync(Stream strumien)
    {
        using var ms = new MemoryStream();
        await strumien.CopyToAsync(ms);
        return ms.ToArray();
    }

    static string DekodujOem(byte[] bajty)
    {
        if (bajty.Length == 0) return "";
        const uint CP_OEMCP = 1;
        var liczbaZnakow = MultiByteToWideChar(CP_OEMCP, 0, bajty, bajty.Length, null, 0);
        if (liczbaZnakow <= 0)
            return Encoding.UTF8.GetString(bajty);

        var znaki = new char[liczbaZnakow];
        var wynik = MultiByteToWideChar(CP_OEMCP, 0, bajty, bajty.Length, znaki, znaki.Length);
        return wynik > 0 ? new string(znaki, 0, wynik) : Encoding.UTF8.GetString(bajty);
    }

    // ------------------------------------------------------------------ P/Invoke
    const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    const int SystemExecutionStateInfoLevel = 16;
    public const uint ES_SYSTEM_REQUIRED = 0x00000001;
    public const uint ES_DISPLAY_REQUIRED = 0x00000002;
    public const uint ES_CONTINUOUS = 0x80000000;

    enum QUERY_USER_NOTIFICATION_STATE
    {
        QUNS_NOT_PRESENT = 1,
        QUNS_BUSY = 2,
        QUNS_RUNNING_D3D_FULL_SCREEN = 3,
        QUNS_PRESENTATION_MODE = 4,
        QUNS_ACCEPTS_NOTIFICATIONS = 5,
        QUNS_QUIET_TIME = 6,
        QUNS_APP = 7,
    }

    [StructLayout(LayoutKind.Sequential)]
    struct LASTINPUTINFO
    {
        public uint cbSize;
        public uint dwTime;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct XINPUT_GAMEPAD
    {
        public ushort wButtons;
        public byte bLeftTrigger;
        public byte bRightTrigger;
        public short sThumbLX;
        public short sThumbLY;
        public short sThumbRX;
        public short sThumbRY;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct XINPUT_STATE
    {
        public uint dwPacketNumber;
        public XINPUT_GAMEPAD Gamepad;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, int dwProcessId);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool QueryFullProcessImageNameW(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref int lpdwSize);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr hObject);

    [DllImport("shell32.dll")]
    static extern int SHQueryUserNotificationState(out QUERY_USER_NOTIFICATION_STATE pquns);

    [DllImport("user32.dll", SetLastError = true)]
    static extern bool GetLastInputInfo(ref LASTINPUTINFO plii);

    [DllImport("xinput1_4.dll")]
    static extern uint XInputGetState(uint dwUserIndex, out XINPUT_STATE pState);

    [DllImport("powrprof.dll")]
    static extern uint CallNtPowerInformation(
        int informationLevel,
        IntPtr inputBuffer,
        uint inputBufferLength,
        out uint outputBuffer,
        uint outputBufferLength);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern int MultiByteToWideChar(
        uint codePage,
        uint dwFlags,
        byte[] lpMultiByteStr,
        int cbMultiByte,
        [Out] char[]? lpWideCharStr,
        int cchWideChar);
}
