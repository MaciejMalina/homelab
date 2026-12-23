using System.Diagnostics;
using System.Net.NetworkInformation;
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

    // Stan próbek CPU llama-server
    DateTime poprzedniCzasLlm = DateTime.MinValue;
    Dictionary<int, TimeSpan> poprzednieCzasyLlm = new();
    bool ostatniLlmZajety;

    // Stan próbek odbioru sieci
    DateTime poprzedniCzasSieci = DateTime.MinValue;
    Dictionary<string, long> poprzednieBajtySieci = new();
    readonly Queue<double> probkiSieciMbNaS = new();
    double ostatniOdbiorMbNaS;

    // Tłumienie powtarzających się logów błędów
    readonly HashSet<string> zalogowaneBledy = new(StringComparer.Ordinal);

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
            if (zalogowaneBledy.Add(nazwa))
                Log.Zapisz($"Węzeł: błąd odczytu [{nazwa}]: {e.Message}");
        }
    }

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
            QUERY_USER_NOTIFICATION_STATE.QUNS_BUSY => Environment.TickCount64 - startMs < RozruchMs ? null : "pełny ekran (zajęty)",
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
        if (!bylPierwszyInput)
        {
            bylPierwszyInput = true;
            poprzedniInputTick = lii.dwTime;
        }
        else if (lii.dwTime != poprzedniInputTick)
        {
            wykryto = true;
            poprzedniInputTick = lii.dwTime;
        }

        var terazTick = unchecked((uint)Environment.TickCount64);
        var bezczynnoscMs = unchecked(terazTick - lii.dwTime);
        var bezczynnoscS = (int)(bezczynnoscMs / 1000);

        if (OdczytajPady())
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

    bool OdczytajPady()
    {
        if (brakXInput) return false;
        var wykryto = false;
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
                return false;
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
                wykryto = true;
                poprzedniePady[i] = norm;
            }
            else if (norm.wButtons == 0 && norm.bLeftTrigger == 0 && norm.bRightTrigger == 0
                && norm.sThumbLX == 0 && norm.sThumbLY == 0 && norm.sThumbRX == 0 && norm.sThumbRY == 0)
            {
                poprzedniePady[i] = norm;
            }
        }
        return wykryto;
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
                    if (poprzednieCzasyLlm.TryGetValue(p.Id, out var stary))
                        przyrostCpuS += Math.Max(0, (czas - stary).TotalSeconds);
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
        poprzedniCzasLlm = teraz;
        ostatniLlmZajety = bladOdczytuCpu || przyrostCpuS > ProgCpuLlmS;
        if (bladOdczytuCpu) throw new InvalidOperationException("brak dostępu do czasu CPU llama-server");
        return (true, ostatniLlmZajety);
    }

    // ------------------------------------------------------------------ 7. SSH (TCP ESTABLISHED na porcie 22)
    static bool OdczytajSsh() =>
        IPGlobalProperties.GetIPGlobalProperties()
            .GetActiveTcpConnections()
            .Any(c => c.State == TcpState.Established && c.LocalEndPoint.Port == 22);

    // ------------------------------------------------------------------ 8. Odbiór sieci z fizycznych kart
    (bool pobieranie, double mbNaS) OdczytajSiec(DateTime teraz)
    {
        var dt = (teraz - poprzedniCzasSieci).TotalSeconds;
        if (poprzedniCzasSieci != DateTime.MinValue && dt < 2.0)
            return (ostatniOdbiorMbNaS >= ProgPobieraniaMbNaS, ostatniOdbiorMbNaS);

        var biezace = new Dictionary<string, long>();
        long przyrostBajtow = 0;

        foreach (var nic in NetworkInterface.GetAllNetworkInterfaces())
        {
            if (!CzyFizycznaKarta(nic)) continue;
            var odebrane = nic.GetIPStatistics().BytesReceived;
            biezace[nic.Id] = odebrane;
            if (poprzednieBajtySieci.TryGetValue(nic.Id, out var stare) && odebrane >= stare)
                przyrostBajtow += odebrane - stare;
        }

        if (poprzedniCzasSieci != DateTime.MinValue && dt > 0 && dt <= 30)
        {
            var mbNaS = przyrostBajtow / dt / 1_000_000.0;
            probkiSieciMbNaS.Enqueue(mbNaS);
            while (probkiSieciMbNaS.Count > RozmiarOknaSieci) probkiSieciMbNaS.Dequeue();
            ostatniOdbiorMbNaS = probkiSieciMbNaS.Average();
        }
        else
        {
            probkiSieciMbNaS.Clear();
            ostatniOdbiorMbNaS = 0;
        }

        poprzednieBajtySieci = biezace;
        poprzedniCzasSieci = teraz;
        return (ostatniOdbiorMbNaS >= ProgPobieraniaMbNaS, ostatniOdbiorMbNaS);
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

    // ------------------------------------------------------------------ 10. SystemExecutionState (wywoływane na wątku usługi)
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
}
