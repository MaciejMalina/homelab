using System.Runtime.InteropServices;

namespace JarvisAgent;

/// <summary>
/// Pasywny nasłuch Raw Input (klawiatura, mysz, pad/joystick) na własnym wątku z oknem message-only (HWND_MESSAGE).
/// Trzyma w pamięci tylko ostatnie zdarzenia (bufor kołowy) — nic nie zapisuje na dysk i NIGDY nie odczytuje kodów klawiszy.
/// Awaria nasłuchu nie zatrzymuje agenta.
/// </summary>
public sealed class NasluchWejscia : IDisposable
{
    const int RozmiarBufora = 64;
    const int MaksCacheUrzadzen = 256;

    const uint WM_DESTROY = 0x0002;
    const uint WM_CLOSE = 0x0010;
    const uint WM_INPUT = 0x00FF;

    const ushort HID_USAGE_PAGE_GENERIC = 0x01;
    const ushort HID_USAGE_GENERIC_MOUSE = 0x02;
    const ushort HID_USAGE_GENERIC_JOYSTICK = 0x04;
    const ushort HID_USAGE_GENERIC_GAMEPAD = 0x05;
    const ushort HID_USAGE_GENERIC_KEYBOARD = 0x06;

    const uint RIDEV_INPUTSINK = 0x00000100;
    const uint RID_INPUT = 0x10000003;
    const uint RIDI_DEVICENAME = 0x20000007;

    const uint RIM_TYPEMOUSE = 0;
    const uint RIM_TYPEKEYBOARD = 1;
    const uint RIM_TYPEHID = 2;
    const ushort MOUSE_MOVE_ABSOLUTE = 0x0001;
    const ushort RI_MOUSE_WHEEL = 0x0400;
    const ushort RI_MOUSE_HWHEEL = 0x0800;

    static readonly IntPtr HWND_MESSAGE = new(-3);
    static readonly uint RozmiarNaglowka = (uint)Marshal.SizeOf<RAWINPUTHEADER>();

    readonly object blokadaBufora = new();
    readonly ZdarzenieWejsciaRaw[] bufor = new ZdarzenieWejsciaRaw[RozmiarBufora];
    readonly Dictionary<IntPtr, string> cacheUrzadzen = new();
    readonly WndProcDelegate wndProcDelegate;
    readonly Thread watek;

    int indeksZapisu;
    int liczbaZdarzen;
    long ostatniNumer;

    IntPtr oknoHwnd;
    IntPtr buforRaw = IntPtr.Zero;
    uint rozmiarBuforaRaw;
    volatile bool uruchomiono;
    volatile bool zakonczono;
    volatile string? blad;

    public NasluchWejscia()
    {
        // Delegat musi pozostać zakotwiczony w polu instancji przez cały czas życia okna
        wndProcDelegate = WndProc;
        watek = new Thread(PetlaKomunikatow)
        {
            IsBackground = true,
            Name = "WezelRawInput",
        };
    }

    public string? Blad => blad;

    public long AktualnyNumer
    {
        get
        {
            lock (blokadaBufora) return ostatniNumer;
        }
    }

    public void Start()
    {
        if (uruchomiono || zakonczono) return;
        uruchomiono = true;
        try
        {
            watek.Start();
        }
        catch (Exception e)
        {
            ZglosAwarie($"nie udało się uruchomić wątku: {e.Message}");
        }
    }

    /// <summary>Zwraca zdarzenia Raw Input nowsze niż podany numer (chronologicznie).</summary>
    public List<ZdarzenieWejsciaRaw> PobierzOd(long poNumerze, DateTime? zapasoweOdUtc = null)
    {
        var wynik = new List<ZdarzenieWejsciaRaw>();
        lock (blokadaBufora)
        {
            if (liczbaZdarzen == 0) return wynik;

            var start = liczbaZdarzen < RozmiarBufora ? 0 : indeksZapisu;
            for (var i = 0; i < liczbaZdarzen; i++)
            {
                var z = bufor[(start + i) % RozmiarBufora];
                if (z.Numer > poNumerze)
                    wynik.Add(z);
            }

            if (wynik.Count == 0 && zapasoweOdUtc is DateTime granica)
            {
                for (var i = 0; i < liczbaZdarzen; i++)
                {
                    var z = bufor[(start + i) % RozmiarBufora];
                    if (z.CzasUtc >= granica)
                        wynik.Add(z);
                }
            }
        }
        return wynik;
    }

    void PetlaKomunikatow()
    {
        var nazwaKlasy = $"JarvisAgentRawInput_{Guid.NewGuid():N}";
        var hInstance = GetModuleHandleW(null);
        ushort klasaAtom = 0;

        try
        {
            var wc = new WNDCLASSEXW
            {
                cbSize = (uint)Marshal.SizeOf<WNDCLASSEXW>(),
                lpfnWndProc = Marshal.GetFunctionPointerForDelegate(wndProcDelegate),
                hInstance = hInstance,
                lpszClassName = nazwaKlasy,
            };

            klasaAtom = RegisterClassExW(ref wc);
            if (klasaAtom == 0)
            {
                ZglosAwarie($"RegisterClassExW błąd {Marshal.GetLastWin32Error()}");
                return;
            }

            var hwnd = CreateWindowExW(
                0,
                nazwaKlasy,
                "",
                0,
                0, 0, 0, 0,
                HWND_MESSAGE,
                IntPtr.Zero,
                hInstance,
                IntPtr.Zero);

            if (hwnd == IntPtr.Zero)
            {
                ZglosAwarie($"CreateWindowExW błąd {Marshal.GetLastWin32Error()}");
                return;
            }

            oknoHwnd = hwnd;

            if (!ZarejestrujUrzadzenia(hwnd))
                return;

            // Jeżeli Dispose() wywołano w trakcie inicjalizacji — nie wchodź w pętlę
            if (zakonczono)
            {
                DestroyWindow(hwnd);
                return;
            }

            rozmiarBuforaRaw = 256;
            buforRaw = Marshal.AllocHGlobal((int)rozmiarBuforaRaw);

            int wynik;
            while (!zakonczono && (wynik = GetMessageW(out var msg, IntPtr.Zero, 0, 0)) > 0)
            {
                TranslateMessage(ref msg);
                DispatchMessageW(ref msg);
            }
        }
        catch (Exception e)
        {
            ZglosAwarie(e.Message);
        }
        finally
        {
            var hwnd = Interlocked.Exchange(ref oknoHwnd, IntPtr.Zero);
            if (hwnd != IntPtr.Zero)
            {
                try { DestroyWindow(hwnd); } catch { /* ignoruj przy zamykaniu */ }
            }
            if (klasaAtom != 0)
            {
                try { UnregisterClassW(nazwaKlasy, hInstance); } catch { /* ignoruj przy zamykaniu */ }
            }
            if (buforRaw != IntPtr.Zero)
            {
                Marshal.FreeHGlobal(buforRaw);
                buforRaw = IntPtr.Zero;
                rozmiarBuforaRaw = 0;
            }
        }
    }

    bool ZarejestrujUrzadzenia(IntPtr hwnd)
    {
        var urzadzenia = new[]
        {
            new RAWINPUTDEVICE { usUsagePage = HID_USAGE_PAGE_GENERIC, usUsage = HID_USAGE_GENERIC_MOUSE, dwFlags = RIDEV_INPUTSINK, hwndTarget = hwnd },
            new RAWINPUTDEVICE { usUsagePage = HID_USAGE_PAGE_GENERIC, usUsage = HID_USAGE_GENERIC_KEYBOARD, dwFlags = RIDEV_INPUTSINK, hwndTarget = hwnd },
            new RAWINPUTDEVICE { usUsagePage = HID_USAGE_PAGE_GENERIC, usUsage = HID_USAGE_GENERIC_JOYSTICK, dwFlags = RIDEV_INPUTSINK, hwndTarget = hwnd },
            new RAWINPUTDEVICE { usUsagePage = HID_USAGE_PAGE_GENERIC, usUsage = HID_USAGE_GENERIC_GAMEPAD, dwFlags = RIDEV_INPUTSINK, hwndTarget = hwnd },
        };

        var rozmiar = (uint)Marshal.SizeOf<RAWINPUTDEVICE>();
        if (RegisterRawInputDevices(urzadzenia, (uint)urzadzenia.Length, rozmiar))
            return true;

        // Awaryjnie spróbuj zarejestrować urządzenia pojedynczo (np. gdy system nie wspiera któregoś typu HID)
        var kod = Marshal.GetLastWin32Error();
        var zarejestrowano = 0;
        foreach (var u in urzadzenia)
        {
            if (RegisterRawInputDevices(new[] { u }, 1, rozmiar))
                zarejestrowano++;
        }

        if (zarejestrowano == 0)
        {
            ZglosAwarie($"RegisterRawInputDevices błąd {kod}");
            return false;
        }
        return true;
    }

    IntPtr WndProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam)
    {
        switch (msg)
        {
            case WM_INPUT:
                try { ObsluzRawInput(lParam); }
                catch { /* pojedynczy pakiet nie może przerwać nasłuchu */ }
                return DefWindowProcW(hWnd, msg, wParam, lParam);
            case WM_CLOSE:
                DestroyWindow(hWnd);
                return IntPtr.Zero;
            case WM_DESTROY:
                oknoHwnd = IntPtr.Zero;
                PostQuitMessage(0);
                return IntPtr.Zero;
            default:
                return DefWindowProcW(hWnd, msg, wParam, lParam);
        }
    }

    void ObsluzRawInput(IntPtr hRawInput)
    {
        uint rozmiar = 0;
        if (GetRawInputData(hRawInput, RID_INPUT, IntPtr.Zero, ref rozmiar, RozmiarNaglowka) != 0)
            return;
        if (rozmiar < RozmiarNaglowka || rozmiar > 65536)
            return;

        if (rozmiar > rozmiarBuforaRaw)
        {
            var nowy = Marshal.AllocHGlobal((int)rozmiar);
            if (buforRaw != IntPtr.Zero) Marshal.FreeHGlobal(buforRaw);
            buforRaw = nowy;
            rozmiarBuforaRaw = rozmiar;
        }

        var odczytano = GetRawInputData(hRawInput, RID_INPUT, buforRaw, ref rozmiar, RozmiarNaglowka);
        if (odczytano == uint.MaxValue || odczytano < RozmiarNaglowka)
            return;

        var naglowek = Marshal.PtrToStructure<RAWINPUTHEADER>(buforRaw);
        var programowe = naglowek.hDevice == IntPtr.Zero;
        var nazwaUrzadzenia = programowe ? null : NazwaUrzadzenia(naglowek.hDevice);

        RodzajWejscia rodzaj;
        int dx = 0;
        int dy = 0;
        bool absolutna = false;
        ushort przyciski = 0;
        short kolko = 0;

        switch (naglowek.dwType)
        {
            case RIM_TYPEKEYBOARD:
                // CELOWO nie odczytujemy RAWKEYBOARD — nigdy nie zapisujemy kodów klawiszy ani znaków.
                rodzaj = RodzajWejscia.Klawiatura;
                break;

            case RIM_TYPEMOUSE:
                if (odczytano < RozmiarNaglowka + (uint)Marshal.SizeOf<RAWMOUSE>()) return;
                rodzaj = RodzajWejscia.Mysz;
                var mysz = Marshal.PtrToStructure<RAWMOUSE>(IntPtr.Add(buforRaw, (int)RozmiarNaglowka));
                dx = mysz.lLastX;
                dy = mysz.lLastY;
                absolutna = (mysz.usFlags & MOUSE_MOVE_ABSOLUTE) != 0;
                przyciski = mysz.usButtonFlags;
                if ((przyciski & (RI_MOUSE_WHEEL | RI_MOUSE_HWHEEL)) != 0)
                    kolko = unchecked((short)mysz.usButtonData);
                break;

            case RIM_TYPEHID:
                rodzaj = RodzajWejscia.Hid;
                break;

            default:
                return;
        }

        lock (blokadaBufora)
        {
            ostatniNumer++;
            bufor[indeksZapisu] = new ZdarzenieWejsciaRaw(
                Numer: ostatniNumer,
                CzasUtc: DateTime.UtcNow,
                Rodzaj: rodzaj,
                Programowe: programowe,
                NazwaUrzadzenia: nazwaUrzadzenia,
                Dx: dx,
                Dy: dy,
                MyszAbsolutna: absolutna,
                PrzyciskiMyszy: przyciski,
                KolkoMyszy: kolko);
            indeksZapisu = (indeksZapisu + 1) % RozmiarBufora;
            if (liczbaZdarzen < RozmiarBufora) liczbaZdarzen++;
        }
    }

    string? NazwaUrzadzenia(IntPtr hDevice)
    {
        if (cacheUrzadzen.TryGetValue(hDevice, out var zCache))
            return zCache;

        uint znaki = 0;
        if (GetRawInputDeviceInfoW(hDevice, RIDI_DEVICENAME, IntPtr.Zero, ref znaki) == uint.MaxValue
            || znaki == 0 || znaki > 4096)
            return null;

        var buf = new char[znaki];
        var wynik = GetRawInputDeviceInfoW(hDevice, RIDI_DEVICENAME, buf, ref znaki);
        if (wynik == uint.MaxValue) return null;

        var dlugosc = (int)Math.Min(wynik, buf.Length);
        var nazwa = new string(buf, 0, dlugosc).TrimEnd('\0');
        if (string.IsNullOrWhiteSpace(nazwa)) return null;

        if (cacheUrzadzen.Count >= MaksCacheUrzadzen)
            cacheUrzadzen.Clear();
        cacheUrzadzen[hDevice] = nazwa;
        return nazwa;
    }

    void ZglosAwarie(string komunikat)
    {
        blad = komunikat;
        Log.Zapisz($"Węzeł: nasłuch Raw Input niedostępny: {komunikat}");
    }

    public void Dispose()
    {
        zakonczono = true;
        var hwnd = oknoHwnd;
        if (hwnd != IntPtr.Zero)
        {
            try { PostMessageW(hwnd, WM_CLOSE, IntPtr.Zero, IntPtr.Zero); }
            catch { /* ignoruj przy zamykaniu */ }
        }
        if (uruchomiono && watek.IsAlive)
            watek.Join(1500);
    }

    // ------------------------------------------------------------------ P/Invoke (czyste Win32, bez WindowsForms)
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate IntPtr WndProcDelegate(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct WNDCLASSEXW
    {
        public uint cbSize;
        public uint style;
        public IntPtr lpfnWndProc;
        public int cbClsExtra;
        public int cbWndExtra;
        public IntPtr hInstance;
        public IntPtr hIcon;
        public IntPtr hCursor;
        public IntPtr hbrBackground;
        public IntPtr lpszMenuName;
        [MarshalAs(UnmanagedType.LPWStr)]
        public string lpszClassName;
        public IntPtr hIconSm;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct POINT
    {
        public int x;
        public int y;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct MSG
    {
        public IntPtr hwnd;
        public uint message;
        public UIntPtr wParam;
        public IntPtr lParam;
        public uint time;
        public POINT pt;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct RAWINPUTDEVICE
    {
        public ushort usUsagePage;
        public ushort usUsage;
        public uint dwFlags;
        public IntPtr hwndTarget;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct RAWINPUTHEADER
    {
        public uint dwType;
        public uint dwSize;
        public IntPtr hDevice;
        public IntPtr wParam;
    }

    [StructLayout(LayoutKind.Explicit)]
    struct RAWMOUSE
    {
        [FieldOffset(0)] public ushort usFlags;
        [FieldOffset(4)] public uint ulButtons;
        [FieldOffset(4)] public ushort usButtonFlags;
        [FieldOffset(6)] public ushort usButtonData;
        [FieldOffset(8)] public uint ulRawButtons;
        [FieldOffset(12)] public int lLastX;
        [FieldOffset(16)] public int lLastY;
        [FieldOffset(20)] public uint ulExtraInformation;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr GetModuleHandleW(string? lpModuleName);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern ushort RegisterClassExW([In] ref WNDCLASSEXW lpwcx);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool UnregisterClassW(string lpClassName, IntPtr hInstance);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateWindowExW(
        uint dwExStyle,
        string lpClassName,
        string lpWindowName,
        uint dwStyle,
        int x, int y, int nWidth, int nHeight,
        IntPtr hWndParent,
        IntPtr hMenu,
        IntPtr hInstance,
        IntPtr lpParam);

    [DllImport("user32.dll", SetLastError = true)]
    static extern bool DestroyWindow(IntPtr hWnd);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetMessageW(out MSG lpMsg, IntPtr hWnd, uint wMsgFilterMin, uint wMsgFilterMax);

    [DllImport("user32.dll")]
    static extern bool TranslateMessage([In] ref MSG lpMsg);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr DispatchMessageW([In] ref MSG lpMsg);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr DefWindowProcW(IntPtr hWnd, uint uMsg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool PostMessageW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    static extern void PostQuitMessage(int nExitCode);

    [DllImport("user32.dll", SetLastError = true)]
    static extern bool RegisterRawInputDevices([In] RAWINPUTDEVICE[] pRawInputDevices, uint uiNumDevices, uint cbSize);

    [DllImport("user32.dll", SetLastError = true)]
    static extern uint GetRawInputData(IntPtr hRawInput, uint uiCommand, IntPtr pData, ref uint pcbSize, uint cbSizeHeader);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern uint GetRawInputDeviceInfoW(IntPtr hDevice, uint uiCommand, IntPtr pData, ref uint pcbSize);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern uint GetRawInputDeviceInfoW(IntPtr hDevice, uint uiCommand, [Out] char[] pData, ref uint pcbSize);
}
