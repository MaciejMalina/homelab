using JarvisAgent;

var t0 = new DateTime(2026, 12, 22, 12, 0, 0, DateTimeKind.Utc);
var ok = 0;
var bledy = 0;

void Test(string nazwa, Action cialo)
{
    try
    {
        cialo();
        ok++;
        Console.WriteLine($"[OK]   {nazwa}");
    }
    catch (Exception e)
    {
        bledy++;
        Console.Error.WriteLine($"[BŁĄD] {nazwa}: {e.Message}");
    }
}

void Asert(bool warunek, string opis)
{
    if (!warunek) throw new Exception(opis);
}

void AsertRowne<T>(T oczekiwane, T aktualne, string opis)
{
    if (!EqualityComparer<T>.Default.Equals(oczekiwane, aktualne))
        throw new Exception($"{opis}: oczekiwano '{oczekiwane}', jest '{aktualne}'");
}

Wezel NowyWezel(TimeSpan? odStartu = null, KonfiguracjaWezla? cfg = null, bool trybGry = false, bool wlaczony = true) =>
    new(cfg ?? new KonfiguracjaWezla(), t0, odStartu ?? TimeSpan.FromMinutes(1), trybGry, wlaczony);

DecyzjaWezla Przewin(Wezel w, ref DateTime t, TimeSpan czas, Func<DateTime, MigawkaSygnalow>? fabryka = null, int krokS = 10)
{
    var koniec = t + czas;
    DecyzjaWezla? ost = null;
    while (t < koniec)
    {
        var nast = t + TimeSpan.FromSeconds(krokS);
        if (nast > koniec) nast = koniec;
        t = nast;
        ost = w.Krok(fabryka is not null ? fabryka(t) : MigawkaSygnalow.Pusta(t));
    }
    return ost ?? w.Krok(fabryka is not null ? fabryka(t) : MigawkaSygnalow.Pusta(t));
}

// ------------------------------------------------------------------ testy

Test("Domyślnie stan praca i sesja właściciela", () =>
{
    var w = NowyWezel();
    var d = w.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(3)));
    AsertRowne(StanWezla.Praca, d.Stan, "stan");
    AsertRowne(SesjaWezla.Wlasciciel, d.Sesja, "sesja");
    Asert(!d.Uspij, "nie usypia");
    Asert(!d.TrzymajZasilanie, "nie trzyma zasilania w pracy");
    AsertRowne<int?>(null, w.Raport().DoUspieniaS, "doUspieniaS null w pracy");
});

Test("Przejęcie sesji przez węzeł po świeżym starcie systemu (< 5 min)", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(45));
    var r = w.Obudzil(t0 + TimeSpan.FromSeconds(20), "n8n-wol");
    Asert(r.Przyjeto, $"powinno przyjąć: {r.Powod}");
    AsertRowne(StanWezla.Wolny, w.Stan, "stan wolny");
    AsertRowne(SesjaWezla.Wezel, w.Sesja, "sesja węzła");

    var d = w.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(23)));
    AsertRowne(StanWezla.Wolny, d.Stan, "utrzymuje stan wolny");
    Asert(d.TrzymajZasilanie, "trzyma zasilanie w wolny");
    Asert(w.Raport().DoUspieniaS is > 0, "odlicza do uśpienia");
});

Test("Przejęcie sesji po wybudzeniu (przerwa > 30 s między tickami)", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromHours(2));
    var rPrzed = w.Obudzil(t0 + TimeSpan.FromSeconds(5), "wol");
    Asert(!rPrzed.Przyjeto, "przed wybudzeniem na działającym systemie odrzucone");

    // Wybudzenie: przerwa 45 s
    var tWybudzenia = t0 + TimeSpan.FromSeconds(45);
    var d = w.Krok(MigawkaSygnalow.Pusta(tWybudzenia));
    Asert(d.Wybudzono, "powinno wykryć wybudzenie");
    AsertRowne(SesjaWezla.Wlasciciel, d.Sesja, "po wybudzeniu domyślnie właściciel");

    var rPo = w.Obudzil(tWybudzenia + TimeSpan.FromSeconds(10), "malinka");
    Asert(rPo.Przyjeto, $"po wybudzeniu powinno przyjąć: {rPo.Powod}");
    AsertRowne(StanWezla.Wolny, w.Stan, "stan wolny");
});

Test("Przejęcie odrzucone bez wybudzenia (restart agenta przy uptime >= 5 min)", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromMinutes(10));
    var r = w.Obudzil(t0 + TimeSpan.FromSeconds(5), "wol");
    Asert(!r.Przyjeto, "powinno odrzucić przy braku świeżego startu");
    AsertRowne(StanWezla.Praca, w.Stan, "pozostaje praca");
});

Test("Przejęcie odrzucone po 10 min od wybudzenia", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(30));
    var t = t0;
    Przewin(w, ref t, TimeSpan.FromMinutes(10));
    var r = w.Obudzil(t, "wol");
    Asert(!r.Przyjeto, "po 10 min powinno odrzucić");
    AsertRowne(StanWezla.Praca, w.Stan, "pozostaje praca");
});

Test("Tolerancja 15 s po wybudzeniu vs wejście po 15 s blokuje przejęcie", () =>
{
    // Wejście w 10. sekundzie (<= 15 s) NIE blokuje przejęcia
    var w1 = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    w1.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(7)) with { WykrytoWejscie = true });
    w1.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(10)) with { WykrytoWejscie = true });
    var r1 = w1.Obudzil(t0 + TimeSpan.FromSeconds(20), "wol");
    Asert(r1.Przyjeto, $"wejście w 15 s tolerancji nie powinno blokować: {r1.Powod}");

    // Wejście w 16. sekundzie (> 15 s) BLOKUJE przejęcie
    var w2 = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    w2.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(13)) with { WykrytoWejscie = true });
    w2.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(16)) with { WykrytoWejscie = true });
    var r2 = w2.Obudzil(t0 + TimeSpan.FromSeconds(20), "wol");
    Asert(!r2.Przyjeto, "wejście po 15 s powinno zablokować przejęcie");
});

Test("Przejęcie odrzucone podczas gry", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    w.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(3)) with { SygnalyGry = new[] { "Steam: gra 730" } });
    AsertRowne(StanWezla.Gra, w.Stan, "stan gra");
    var r = w.Obudzil(t0 + TimeSpan.FromSeconds(5), "wol");
    Asert(!r.Przyjeto, "podczas gry przejęcie musi być odrzucone");
});

Test("Wejście właściciela w sesji węzła → praca na stałe (do kolejnego wybudzenia)", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    Asert(w.Obudzil(t0 + TimeSpan.FromSeconds(5), "wol").Przyjeto, "przejęcie");

    w.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(8)) with { WykrytoWejscie = true });
    var d = w.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(11)) with { WykrytoWejscie = true });
    AsertRowne(StanWezla.Praca, d.Stan, "natychmiast wraca do pracy");
    AsertRowne(SesjaWezla.Wlasciciel, d.Sesja, "sesja właściciela");
    Asert(!d.TrzymajZasilanie, "zdejmuje blokadę zasilania");

    // Kolejne obudzil przed następnym uśpieniem musi być odrzucone
    var r2 = w.Obudzil(t0 + TimeSpan.FromSeconds(30), "wol");
    Asert(!r2.Przyjeto, "nie wolno ponownie przejąć sesji po wejściu właściciela");
});

Test("Pojedyncze drgnięcie myszy nie przejmuje sesji węzła", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    Asert(w.Obudzil(t0 + TimeSpan.FromSeconds(5), "wol").Przyjeto, "przejęcie");

    var d = w.Krok(MigawkaSygnalow.Pusta(t0 + TimeSpan.FromSeconds(8)) with { WykrytoWejscie = true });
    AsertRowne(StanWezla.Wolny, d.Stan, "jedno zdarzenie nie przejmuje");

    // Drugie, ale dopiero po oknie potwierdzenia, to nadal pojedyncze drgnięcie
    var t = t0 + TimeSpan.FromSeconds(8);
    Przewin(w, ref t, TimeSpan.FromSeconds(90));
    d = w.Krok(MigawkaSygnalow.Pusta(t + TimeSpan.FromSeconds(3)) with { WykrytoWejscie = true });
    AsertRowne(StanWezla.Wolny, d.Stan, "rzadkie drgnięcia nie przejmują");
});

Test("Gra zatrzymuje LLM i wznawia po 5 min (gdy działał przed grą)", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromHours(1));
    var t = t0;

    // Przed grą LLM działa
    t += TimeSpan.FromSeconds(3);
    var d0 = w.Krok(MigawkaSygnalow.Pusta(t) with { LlmDziala = true });
    Asert(!d0.ZatrzymajLlm && !d0.UruchomLlm, "w pracy nie ruszamy LLM");

    // Wykryto grę -> zatrzymuje LLM
    t += TimeSpan.FromSeconds(3);
    var dGra = w.Krok(MigawkaSygnalow.Pusta(t) with { LlmDziala = true, SygnalyGry = new[] { "Steam: gra 730" } });
    AsertRowne(StanWezla.Gra, dGra.Stan, "stan gra");
    Asert(dGra.ZatrzymajLlm, "wejście w grę zatrzymuje LLM");
    Asert(!dGra.UruchomLlm, "nie wznawia przy wejściu");

    // Kolejny tick w grze (np. tryb na sucho: LLM dalej działa) nie powtarza ZatrzymajLlm
    t += TimeSpan.FromSeconds(3);
    var dGra2 = w.Krok(MigawkaSygnalow.Pusta(t) with { LlmDziala = true, SygnalyGry = new[] { "Steam: gra 730" } });
    Asert(!dGra2.ZatrzymajLlm, "nie powtarza zatrzymania LLM co tick");

    // Sygnały znikają -> przez 4 min 50 s wciąż gra i bez wznowienia LLM
    var dCzekaj = Przewin(w, ref t, TimeSpan.FromMinutes(4) + TimeSpan.FromSeconds(50));
    AsertRowne(StanWezla.Gra, dCzekaj.Stan, "w odstępie 5 min wciąż gra");
    Asert(!dCzekaj.UruchomLlm, "nie wznawia przed upływem 5 min");

    // Mija pełne 5 min -> wychodzi z gry i wznawia LLM
    t += TimeSpan.FromSeconds(10);
    var dPo = w.Krok(MigawkaSygnalow.Pusta(t));
    AsertRowne(StanWezla.Praca, dPo.Stan, "po 5 min wraca do pracy");
    Asert(dPo.UruchomLlm, "wznawia LLM po wyjściu z gry");
});

Test("Pełne okno bez wejścia to nie gra (ekran po starcie Windows)", () =>
{
    var w = NowyWezel();
    var t = t0;
    var d = Przewin(w, ref t, TimeSpan.FromMinutes(1),
        c => MigawkaSygnalow.Pusta(c) with { SygnalyGry = new[] { Wezel.SygnalPelnyEkranZajety }, LlmDziala = true });
    AsertRowne(StanWezla.Praca, d.Stan, "bez wejścia nie ma gry");
    Asert(!d.ZatrzymajLlm, "LLM zostaje");
});

Test("Pełne okno z wejściem to gra, po 10 min ciszy przestaje nią być", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromHours(1));
    var t = t0 + TimeSpan.FromSeconds(3);
    var okno = new[] { Wezel.SygnalPelnyEkranZajety };
    var d = w.Krok(MigawkaSygnalow.Pusta(t) with { SygnalyGry = okno, WykrytoWejscie = true });
    AsertRowne(StanWezla.Gra, d.Stan, "ktoś gra");
    d = Przewin(w, ref t, TimeSpan.FromMinutes(9), c => MigawkaSygnalow.Pusta(c) with { SygnalyGry = okno });
    AsertRowne(StanWezla.Gra, d.Stan, "przerwa krótsza niż 10 min");
    d = Przewin(w, ref t, TimeSpan.FromMinutes(7), c => MigawkaSygnalow.Pusta(c) with { SygnalyGry = okno });
    AsertRowne(StanWezla.Praca, d.Stan, "10 min ciszy i 5 min odstępu");
});

Test("Gra NIE wznawia LLM po wyjściu, jeśli LLM nie działał przed grą", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromHours(1));
    var t = t0;

    t += TimeSpan.FromSeconds(3);
    var dGra = w.Krok(MigawkaSygnalow.Pusta(t) with { LlmDziala = false, SygnalyGry = new[] { "pełny ekran" } });
    AsertRowne(StanWezla.Gra, dGra.Stan, "stan gra");
    Asert(!dGra.ZatrzymajLlm, "nie zatrzymuje gdy LLM nie działał");

    var dPo = Przewin(w, ref t, TimeSpan.FromMinutes(5));
    AsertRowne(StanWezla.Praca, dPo.Stan, "po 5 min wraca do pracy");
    Asert(!dPo.UruchomLlm, "nie wznawia LLM skoro nie działał przed grą");
});

Test("LLM uruchomiony w trakcie gry też jest zatrzymywany, ponowienie najwcześniej po minucie", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromHours(1));
    var t = t0 + TimeSpan.FromSeconds(3);
    var gra = new[] { "Steam: gra 730" };
    w.Krok(MigawkaSygnalow.Pusta(t) with { SygnalyGry = gra });

    t += TimeSpan.FromSeconds(3);
    Asert(w.Krok(MigawkaSygnalow.Pusta(t) with { SygnalyGry = gra, LlmDziala = true }).ZatrzymajLlm, "zatrzymuje w trakcie gry");
    t += TimeSpan.FromSeconds(29);
    Asert(!w.Krok(MigawkaSygnalow.Pusta(t) with { SygnalyGry = gra, LlmDziala = true }).ZatrzymajLlm, "nie co tick");
    t += TimeSpan.FromSeconds(29);
    w.Krok(MigawkaSygnalow.Pusta(t) with { SygnalyGry = gra, LlmDziala = true });
    t += TimeSpan.FromSeconds(3);
    Asert(w.Krok(MigawkaSygnalow.Pusta(t) with { SygnalyGry = gra, LlmDziala = true }).ZatrzymajLlm, "ponawia po minucie");
});

Test("Po wyjściu z gry sesja zawsze należy do właściciela (nawet gdy wcześniej był wolny)", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    var t = t0 + TimeSpan.FromSeconds(5);
    Asert(w.Obudzil(t, "wol").Przyjeto, "start w wolny");
    AsertRowne(StanWezla.Wolny, w.Stan, "wolny");

    // Gra ma pierwszeństwo nad sesją węzła
    t += TimeSpan.FromSeconds(3);
    var dGra = w.Krok(MigawkaSygnalow.Pusta(t) with { SygnalyGry = new[] { "Sunshine: aktywna sesja" } });
    AsertRowne(StanWezla.Gra, dGra.Stan, "gra ma pierwszeństwo");
    AsertRowne(SesjaWezla.Wlasciciel, dGra.Sesja, "sesja właściciela");

    // Po 5 min od zniknięcia gry wraca do pracy (nie do wolny!)
    var dPo = Przewin(w, ref t, TimeSpan.FromMinutes(5));
    AsertRowne(StanWezla.Praca, dPo.Stan, "po grze praca");
    AsertRowne(SesjaWezla.Wlasciciel, dPo.Sesja, "sesja właściciela po grze");

    // Przejęcie po grze (mimo < 10 min od wybudzenia) odrzucone
    var r = w.Obudzil(t + TimeSpan.FromSeconds(5), "wol");
    Asert(!r.Przyjeto, "po grze nie można przejąć sesji");
});

Test("Uśpienie dopiero po 20 min nieprzerwanych w stanie wolny (bez powtarzania co tick)", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    var t = t0 + TimeSpan.FromSeconds(5);
    Asert(w.Obudzil(t, "wol").Przyjeto, "wolny");

    // Pierwszy tick uruchamia licznik
    t += TimeSpan.FromSeconds(3);
    var dStart = w.Krok(MigawkaSygnalow.Pusta(t));
    Asert(!dStart.Uspij, "nie usypia od razu");
    AsertRowne<int?>(1200, w.Raport().DoUspieniaS, "20 min = 1200 s");

    // Po 19 min 50 s jeszcze nie usypia
    var dPrzed = Przewin(w, ref t, TimeSpan.FromMinutes(19) + TimeSpan.FromSeconds(50));
    Asert(!dPrzed.Uspij, "nie usypia przed 20 min");
    AsertRowne<int?>(10, w.Raport().DoUspieniaS, "zostało 10 s");

    // Po pełnych 20 min -> uśpij!
    t += TimeSpan.FromSeconds(10);
    var dUspij = w.Krok(MigawkaSygnalow.Pusta(t));
    Asert(dUspij.Uspij, "usypia po 20 min");
    Asert(!dUspij.TrzymajZasilanie, "zdejmuje blokadę przy uśpieniu");

    // W kolejnym ticku (np. tryb na sucho) nie spamuje Uspij co 3 s
    t += TimeSpan.FromSeconds(3);
    var dPo = w.Krok(MigawkaSygnalow.Pusta(t));
    Asert(!dPo.Uspij, "nie spamuje uśpienia w następnym ticku");
});

Test("Każda blokada zeruje 20-minutowy licznik uśpienia", () =>
{
    var blokady = new (string nazwa, Func<DateTime, MigawkaSygnalow> sygnal)[]
    {
        ("LLM zajęty", c => MigawkaSygnalow.Pusta(c) with { LlmDziala = true, LlmZajety = true }),
        ("sesja SSH", c => MigawkaSygnalow.Pusta(c) with { SesjaSsh = true }),
        ("pobieranie", c => MigawkaSygnalow.Pusta(c) with { Pobieranie = true, OdbiorMbNaS = 4.5 }),
        ("dźwięk", c => MigawkaSygnalow.Pusta(c) with { DzwiekGra = true }),
        ("blokada systemu", c => MigawkaSygnalow.Pusta(c) with { BlokadaSystemu = true }),
        ("błąd odczytu", c => MigawkaSygnalow.Pusta(c) with { BledyOdczytu = new[] { "audio" } }),
    };

    foreach (var (nazwa, sygnal) in blokady)
    {
        var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
        var t = t0 + TimeSpan.FromSeconds(5);
        Asert(w.Obudzil(t, "wol").Przyjeto, $"{nazwa}: przejęcie");

        // 15 min czystej bezczynności
        t += TimeSpan.FromSeconds(3);
        w.Krok(MigawkaSygnalow.Pusta(t));
        Przewin(w, ref t, TimeSpan.FromMinutes(15));
        AsertRowne<int?>(300, w.Raport().DoUspieniaS, $"{nazwa}: po 15 min zostało 5 min");

        // 1 tick z blokadą zeruje licznik
        t += TimeSpan.FromSeconds(3);
        var dBlok = w.Krok(sygnal(t));
        Asert(!dBlok.Uspij, $"{nazwa}: nie usypia podczas blokady");
        AsertRowne<int?>(null, w.Raport().DoUspieniaS, $"{nazwa}: doUspieniaS null podczas blokady");
        Asert(w.Raport().Blokady.Count > 0, $"{nazwa}: raportuje blokadę");

        // Kolejne 19 min 50 s bez blokad — wciąż za mało, bo licznik był wyzerowany!
        t += TimeSpan.FromSeconds(3);
        w.Krok(MigawkaSygnalow.Pusta(t));
        var d19 = Przewin(w, ref t, TimeSpan.FromMinutes(19) + TimeSpan.FromSeconds(50));
        Asert(!d19.Uspij, $"{nazwa}: nie może uśpić przed pełnymi nowymi 20 min");

        // Po pełnych 20 min od ustąpienia blokady -> usypia
        t += TimeSpan.FromSeconds(10);
        var d20 = w.Krok(MigawkaSygnalow.Pusta(t));
        Asert(d20.Uspij, $"{nazwa}: usypia po pełnych 20 min od ustąpienia blokady");
    }
});

Test("Nigdy nie usypia w stanie praca ani gra", () =>
{
    // Stan praca przez 40 min bez blokad -> zero uśpienia
    var wPraca = NowyWezel(odStartu: TimeSpan.FromHours(1));
    var t = t0;
    for (var i = 0; i < 240; i++)
    {
        t += TimeSpan.FromSeconds(10);
        var d = wPraca.Krok(MigawkaSygnalow.Pusta(t));
        Asert(!d.Uspij, "nigdy uśpienia w pracy");
    }

    // Stan gra (ręczny tryb gry) przez 40 min -> zero uśpienia
    var wGra = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    t = t0 + TimeSpan.FromSeconds(5);
    Asert(wGra.Obudzil(t, "wol").Przyjeto, "start wolny");
    wGra.UstawTryb(nowyTrybGry: true, nowyWlaczony: null);
    for (var i = 0; i < 240; i++)
    {
        t += TimeSpan.FromSeconds(10);
        var d = wGra.Krok(MigawkaSygnalow.Pusta(t));
        AsertRowne(StanWezla.Gra, d.Stan, "stan gra");
        Asert(!d.Uspij, "nigdy uśpienia w grze");
    }
});

Test("Węzeł wyłączony → bez uśpienia i bez trzymania zasilania", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20), wlaczony: false);
    var t = t0 + TimeSpan.FromSeconds(5);
    Asert(w.Obudzil(t, "wol").Przyjeto, "wolny");

    for (var i = 0; i < 180; i++)
    {
        t += TimeSpan.FromSeconds(10);
        var d = w.Krok(MigawkaSygnalow.Pusta(t));
        Asert(!d.Uspij, "wyłączony węzeł nie usypia");
        Asert(!d.TrzymajZasilanie, "wyłączony węzeł nie trzyma zasilania");
    }
    AsertRowne<int?>(null, w.Raport().DoUspieniaS, "doUspieniaS null gdy wyłączony");
});

Test("Wybudzenie resetuje sesję i licznik uśpienia", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    var t = t0 + TimeSpan.FromSeconds(5);
    Asert(w.Obudzil(t, "wol").Przyjeto, "wolny");

    // 18 min odliczania
    t += TimeSpan.FromSeconds(3);
    w.Krok(MigawkaSygnalow.Pusta(t));
    Przewin(w, ref t, TimeSpan.FromMinutes(18));
    AsertRowne<int?>(120, w.Raport().DoUspieniaS, "zostały 2 min");

    // Skok czasu o 2 min (> 30 s) = wybudzenie po uśpieniu
    t += TimeSpan.FromMinutes(2);
    var dWyb = w.Krok(MigawkaSygnalow.Pusta(t));
    Asert(dWyb.Wybudzono, "wykryto wybudzenie");
    AsertRowne(StanWezla.Praca, dWyb.Stan, "wraca do pracy");
    AsertRowne(SesjaWezla.Wlasciciel, dWyb.Sesja, "sesja właściciela");
    AsertRowne<int?>(null, w.Raport().DoUspieniaS, "licznik zresetowany");
    Asert(!dWyb.Uspij, "nie usypia po wybudzeniu");

    // Ponowne przejęcie po wybudzeniu zaczyna pełne 20 min od zera
    Asert(w.Obudzil(t + TimeSpan.FromSeconds(5), "wol-2").Przyjeto, "ponowne przejęcie po wybudzeniu");
    t += TimeSpan.FromSeconds(10);
    w.Krok(MigawkaSygnalow.Pusta(t));
    AsertRowne<int?>(1200, w.Raport().DoUspieniaS, "nowe pełne 20 min");
});

// ------------------------------------------------------------------ testy dziennika węzła

List<string> KrokZDziennikiem(
    Wezel w,
    SledzenieDziennikaWezla dz,
    MigawkaSygnalow m,
    string poBezczynnosci = "uspij",
    ZrodlaSzczegolow? szczegoly = null)
{
    var poprzStan = w.Stan;
    var poprzSesja = w.Sesja;
    var dec = w.Krok(m);
    var rap = w.Raport();
    return dz.PrzetworzTick(m, poprzStan, poprzSesja, dec, rap, poBezczynnosci, szczegoly);
}

Test("KonfiguracjaWezla: DniLogow domyślnie 14, min 1", () =>
{
    var cfg = new KonfiguracjaWezla();
    AsertRowne(14, cfg.DniLogow, "domyślnie 14");

    cfg.DniLogow = 1;
    cfg.UzupelnijDomyslne();
    AsertRowne(1, cfg.DniLogow, "min 1 akceptowane");

    cfg.DniLogow = 0;
    cfg.UzupelnijDomyslne();
    AsertRowne(14, cfg.DniLogow, "0 wraca do domyślnych 14");

    cfg.DniLogow = -5;
    cfg.UzupelnijDomyslne();
    AsertRowne(14, cfg.DniLogow, "ujemne wraca do domyślnych 14");
});

Test("Dziennik: pojawienie i zniknięcie blokad z czasem trwania, bez spamu przy zmianie MB/s", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromHours(1));
    var dz = new SledzenieDziennikaWezla(t0);
    var t = t0 + TimeSpan.FromSeconds(3);

    var wpisy1 = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { Pobieranie = true, OdbiorMbNaS = 3.5 },
        szczegoly: new ZrodlaSzczegolow { Pobieranie = () => "średnia 3.5 MB/s; karty: Ethernet: 4.0 MB/s" });
    Asert(wpisy1.Any(l => l.Contains("blokada początek: pobieranie") && l.Contains("Ethernet")), "loguje pojawienie pobierania ze szczegółami");

    // Kolejne ticki ze zmieniającymi się liczbami MB/s NIE generują wpisów (kroki <= 30 s, bez wybudzenia)
    t += TimeSpan.FromSeconds(30);
    var wpisy2 = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { Pobieranie = true, OdbiorMbNaS = 12.4 });
    AsertRowne(0, wpisy2.Count, "zmiana MB/s to nie zmiana");

    t += TimeSpan.FromSeconds(30);
    var wpisy3 = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { Pobieranie = true, OdbiorMbNaS = 1.8 });
    AsertRowne(0, wpisy3.Count, "nadal brak spamu");

    t += TimeSpan.FromSeconds(30);
    var wpisy3b = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { Pobieranie = true, OdbiorMbNaS = 6.2 });
    AsertRowne(0, wpisy3b.Count, "wciąż brak spamu");

    // Po 93 s pobieranie znika
    var wpisy4 = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t + TimeSpan.FromSeconds(3)));
    Asert(wpisy4.Any(l => l.Contains("blokada koniec: pobieranie") && l.Contains("1 min 33 s")),
        $"powinno zalogować koniec z czasem trwania, było: {string.Join(" | ", wpisy4)}");
});

Test("Dziennik: kosztowne szczegóły blokad wywoływane wyłącznie raz przy pojawieniu się", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromHours(1));
    var dz = new SledzenieDziennikaWezla(t0);
    int liczLlm = 0, liczSsh = 0, liczPob = 0, liczAudio = 0, liczPowercfg = 0, liczBlad = 0;

    var szczegoly = new ZrodlaSzczegolow
    {
        Llm = () => { liczLlm++; return "llama-server PID 100: +2.00 s CPU"; },
        Ssh = () => { liczSsh++; return "203.0.113.10:51234"; },
        Pobieranie = () => { liczPob++; return "średnia 5.0 MB/s; karty: Wi-Fi: 5.0 MB/s"; },
        Dzwiek = () => { liczAudio++; return "szczyt główny 0.250; sesje: chrome (PID 200): 0.240"; },
        PoPojawieniuBlokadySystemu = () => { liczPowercfg++; },
        BladOdczytu = nazwa => { liczBlad++; return $"wyjątek w {nazwa}"; },
    };

    var t = t0;
    for (var i = 0; i < 5; i++)
    {
        t += TimeSpan.FromSeconds(3);
        var m = MigawkaSygnalow.Pusta(t) with
        {
            LlmDziala = true,
            LlmZajety = true,
            SesjaSsh = true,
            Pobieranie = true,
            OdbiorMbNaS = 5.0 + i,
            DzwiekGra = true,
            BlokadaSystemu = true,
            BledyOdczytu = new[] { "audio" },
        };
        var wpisy = KrokZDziennikiem(w, dz, m, szczegoly: szczegoly);
        if (i == 0)
        {
            Asert(wpisy.Any(l => l.Contains("LLM zajęty") && l.Contains("PID 100")), "szczegóły LLM");
            Asert(wpisy.Any(l => l.Contains("sesja SSH") && l.Contains("203.0.113.10:51234")), "szczegóły SSH");
            Asert(wpisy.Any(l => l.Contains("pobieranie") && l.Contains("Wi-Fi")), "szczegóły pobierania");
            Asert(wpisy.Any(l => l.Contains("dźwięk") && l.Contains("chrome")), "szczegóły dźwięku");
            Asert(wpisy.Any(l => l.Contains("blokada uśpienia przez inną aplikację")), "blokada systemu");
            Asert(wpisy.Any(l => l.Contains("błąd odczytu: audio") && l.Contains("wyjątek w audio")), "szczegóły błędu");
        }
        else
        {
            AsertRowne(0, wpisy.Count, $"tick {i} bez zmian nie powinien logować");
        }
    }

    AsertRowne(1, liczLlm, "LLM wywołany raz");
    AsertRowne(1, liczSsh, "SSH wywołany raz");
    AsertRowne(1, liczPob, "pobieranie wywołane raz");
    AsertRowne(1, liczAudio, "audio wywołane raz");
    AsertRowne(1, liczPowercfg, "powercfg wywołany raz");
    AsertRowne(1, liczBlad, "błąd wywołany raz");

    // Zniknięcie wszystkich blokad, potem ponowne pojawienie się dźwięku
    t += TimeSpan.FromSeconds(3);
    var koniec = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t), szczegoly: szczegoly);
    AsertRowne(6, koniec.Count, "6 wpisów zakończenia blokad");
    AsertRowne(1, liczAudio, "zniknięcie nie wywołuje szczegółów audio");

    t += TimeSpan.FromSeconds(3);
    KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { DzwiekGra = true }, szczegoly: szczegoly);
    AsertRowne(2, liczAudio, "ponowne pojawienie dźwięku znów pobiera szczegóły");
});

Test("Dziennik: odliczanie do uśpienia — start, przerwanie blokadą, przerwanie zmianą stanu i wyzwolenie", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    var dz = new SledzenieDziennikaWezla(t0);
    var t = t0 + TimeSpan.FromSeconds(5);
    Asert(w.Obudzil(t, "wol").Przyjeto, "przejęcie");

    // Start odliczania
    t += TimeSpan.FromSeconds(3);
    var start = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t));
    Asert(start.Any(l => l.Contains("odliczanie do uśpienia: start (1200 s)")), $"start 1200 s: {string.Join(" | ", start)}");

    // Normalne tykanie przez 5 min — brak wpisów
    for (var i = 0; i < 30; i++)
    {
        t += TimeSpan.FromSeconds(10);
        var cisza = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t));
        AsertRowne(0, cisza.Count, "brak wpisów w trakcie normalnego odliczania");
    }

    // Blokada SSH przerywa odliczanie przy 900 s
    t += TimeSpan.FromSeconds(3);
    var przerwaBlok = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { SesjaSsh = true });
    Asert(przerwaBlok.Any(l => l.Contains("odliczanie do uśpienia: przerwane") && l.Contains("900 s") && l.Contains("sesja SSH")),
        $"przerwanie przez SSH: {string.Join(" | ", przerwaBlok)}");

    // Zniknięcie SSH -> nowy start odliczania
    t += TimeSpan.FromSeconds(3);
    var nowyStart = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t));
    Asert(nowyStart.Any(l => l.Contains("odliczanie do uśpienia: start (1200 s)")), "restart odliczania po ustąpieniu SSH");

    // Przewijamy pełne 20 min -> wyzwolenie uśpienia (na sucho)
    var koniecCzasu = t + TimeSpan.FromMinutes(20);
    List<string> ostatnie = new();
    while (t < koniecCzasu)
    {
        t += TimeSpan.FromSeconds(10);
        if (t > koniecCzasu) t = koniecCzasu;
        ostatnie = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t));
    }
    Asert(ostatnie.Any(l => l.Contains("wyzwolono uśpienie (na sucho)")), $"wyzwolenie uśpienia: {string.Join(" | ", ostatnie)}");

    // Po wyzwoleniu kolejny tick znów startuje odliczanie, a gra je przerywa
    t += TimeSpan.FromSeconds(3);
    KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t));
    t += TimeSpan.FromSeconds(10);
    KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t));
    t += TimeSpan.FromSeconds(3);
    var gra = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { SygnalyGry = new[] { "Steam: gra 730" } });
    Asert(gra.Any(l => l.Contains("stan: wolny -> gra") && l.Contains("Steam: gra 730")), $"zmiana stanu na grę: {string.Join(" | ", gra)}");
    Asert(gra.Any(l => l.Contains("odliczanie do uśpienia: przerwane") && l.Contains("1190 s") && l.Contains("wolny -> gra")),
        $"przerwanie odliczania przez grę: {string.Join(" | ", gra)}");
});

Test("Dziennik: wejście użytkownika logowane tylko w sesji węzła (pierwsze i potwierdzone)", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromSeconds(20));
    var dz = new SledzenieDziennikaWezla(t0);
    var wywolaniaWejscia = 0;
    var szczegoly = new ZrodlaSzczegolow
    {
        WejscieUzytkownika = () => { wywolaniaWejscia++; return "mysz (dx=5, dy=-2, przyciski=brak) [HID#VID_046D&PID_C08B]"; },
    };

    // W pracy (poza sesją węzła) — NIE zapisuj wejścia i nie pytaj o szczegóły!
    var t = t0 + TimeSpan.FromSeconds(3);
    var wPracy = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { WykrytoWejscie = true }, szczegoly: szczegoly);
    AsertRowne(0, wywolaniaWejscia, "poza sesją węzła nie pobiera szczegółów wejścia");
    Asert(!wPracy.Any(l => l.Contains("wejście użytkownika")), "poza sesją węzła brak wpisów wejścia");

    // Odczekaj ponad okno potwierdzenia (60 s), żeby pierwsze wejście w sesji węzła było niepotwierdzone
    t += TimeSpan.FromSeconds(70);
    // Przewiń po 10 s żeby nie wywołać wybudzenia (>30 s)
    t = t0 + TimeSpan.FromSeconds(3);
    for (var i = 0; i < 7; i++)
    {
        t += TimeSpan.FromSeconds(10);
        KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t), szczegoly: szczegoly);
    }

    // Przejęcie sesji węzła (byloWejsciePoWybudzeniu jest false, bo wejście było w 3. s <= 15 s)
    Asert(w.Obudzil(t + TimeSpan.FromSeconds(2), "wol").Przyjeto, "przejęcie sesji");
    t += TimeSpan.FromSeconds(5);
    KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t), szczegoly: szczegoly);

    // 1. wejście w sesji węzła — niepotwierdzone
    t += TimeSpan.FromSeconds(3);
    var pierwsze = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { WykrytoWejscie = true }, szczegoly: szczegoly);
    AsertRowne(1, wywolaniaWejscia, "pierwsze wejście w sesji węzła wywołuje szczegóły");
    Asert(pierwsze.Any(l => l.Contains("wejście użytkownika [pierwsze (niepotwierdzone)]") && l.Contains("VID_046D")),
        $"niepotwierdzone wejście: {string.Join(" | ", pierwsze)}");

    // 2. wejście w oknie 60 s — potwierdzone (przejęcie sesji!)
    t += TimeSpan.FromSeconds(5);
    var drugie = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { WykrytoWejscie = true }, szczegoly: szczegoly);
    AsertRowne(2, wywolaniaWejscia, "potwierdzone wejście wywołuje szczegóły");
    Asert(drugie.Any(l => l.Contains("wejście użytkownika [potwierdzone — przejęcie sesji]") && l.Contains("VID_046D")),
        $"potwierdzone wejście: {string.Join(" | ", drugie)}");
    Asert(drugie.Any(l => l.Contains("stan: wolny -> praca")), "zmiana stanu po przejęciu");

    // Kolejne wejście już w sesji właściciela — znowu cisza!
    t += TimeSpan.FromSeconds(3);
    var znowuPraca = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(t) with { WykrytoWejscie = true }, szczegoly: szczegoly);
    AsertRowne(2, wywolaniaWejscia, "po powrocie do pracy nie loguje wejścia");
    Asert(!znowuPraca.Any(l => l.Contains("wejście użytkownika")), "brak wpisów wejścia po przejęciu");
});

Test("Dziennik: wybudzenie z przerwą między tickami i formatowanie obudzil", () =>
{
    var w = NowyWezel(odStartu: TimeSpan.FromHours(1));
    var dz = new SledzenieDziennikaWezla(t0);

    var tWyb = t0 + TimeSpan.FromSeconds(75);
    var wpisy = KrokZDziennikiem(w, dz, MigawkaSygnalow.Pusta(tWyb));
    Asert(wpisy.Any(l => l.Contains("wybudzenie: przerwa między tickami 75 s")), $"wybudzenie 75 s: {string.Join(" | ", wpisy)}");

    var przyjete = SledzenieDziennikaWezla.FormatujObudzil("n8n", new WynikObudzenia(true, "przejęto sesję węzła (n8n)"), StanWezla.Wolny, SesjaWezla.Wezel);
    Asert(przyjete.Contains("obudzil przyjęte") && przyjete.Contains("n8n"), $"obudzil przyjęte: {przyjete}");

    var odrzucone = SledzenieDziennikaWezla.FormatujObudzil("wol", new WynikObudzenia(false, "minęło ponad 10 min"), StanWezla.Praca, SesjaWezla.Wlasciciel);
    Asert(odrzucone.Contains("obudzil odrzucone") && odrzucone.Contains("minęło ponad 10 min"), $"obudzil odrzucone: {odrzucone}");
});

Test("Dziennik: ParsujPowercfgRequests (EN i PL, jedna linia na wpis, pomija None/Brak)", () =>
{
    var en = """
        DISPLAY:
        None.

        SYSTEM:
        [DRIVER] Realtek High Definition Audio (HDAUDIO\FUNC_01)
        An audio stream is currently in use.
        [PROCESS] \Device\HarddiskVolume3\Program Files\VLC\vlc.exe
        Playing video

        AWAYMODE:
        None.

        EXECUTION:
        None.

        PERFBOOST:
        [DRIVER] Legacy Kernel Caller
        Power Manager

        ACTIVELOCKSCREEN:
        None.
        """;

    var wynikEn = SledzenieDziennikaWezla.ParsujPowercfgRequests(en);
    AsertRowne(3, wynikEn.Count, "3 wpisy w wersji EN");
    Asert(wynikEn[0].Contains("[SYSTEM]") && wynikEn[0].Contains("Realtek") && wynikEn[0].Contains("audio stream"), $"EN[0]: {wynikEn[0]}");
    Asert(wynikEn[1].Contains("[SYSTEM]") && wynikEn[1].Contains("vlc.exe") && wynikEn[1].Contains("Playing video"), $"EN[1]: {wynikEn[1]}");
    Asert(wynikEn[2].Contains("[PERFBOOST]") && wynikEn[2].Contains("Legacy Kernel Caller") && wynikEn[2].Contains("Power Manager"), $"EN[2]: {wynikEn[2]}");

    var pl = """
        DISPLAY:
        Brak.

        SYSTEM:
        [PROCESS] \Device\HarddiskVolume3\Windows\System32\MoUsoCoreWorker.exe
        USO Worker

        AWAYMODE:
        Brak.
        """;

    var wynikPl = SledzenieDziennikaWezla.ParsujPowercfgRequests(pl);
    AsertRowne(1, wynikPl.Count, "1 wpis w wersji PL");
    Asert(wynikPl[0].Contains("[SYSTEM]") && wynikPl[0].Contains("MoUsoCoreWorker.exe") && wynikPl[0].Contains("USO Worker"), $"PL[0]: {wynikPl[0]}");

    var puste = "DISPLAY:\nNone.\nSYSTEM:\nBrak.\n";
    AsertRowne(0, SledzenieDziennikaWezla.ParsujPowercfgRequests(puste).Count, "same None/Brak dają pustą listę");
});

Test("Dziennik: FormatujZdarzeniaWejscia (mysz, klawiatura, pad, PROGRAMOWE, awaria)", () =>
{
    var rawMysz = new[]
    {
        new ZdarzenieWejsciaRaw(1, t0, RodzajWejscia.Mysz, false, @"\\?\HID#VID_046D&PID_C08B", 3, -1, false, 0x0001, 0),
        new ZdarzenieWejsciaRaw(2, t0, RodzajWejscia.Mysz, false, @"\\?\HID#VID_046D&PID_C08B", 7, 4, false, 0x0002, 0),
    };
    var opisMyszy = SledzenieDziennikaWezla.FormatujZdarzeniaWejscia(rawMysz, true, Array.Empty<int>(), null);
    Asert(opisMyszy.Contains("dx=10, dy=3") && opisMyszy.Contains("LPM↓,LPM↑") && opisMyszy.Contains("VID_046D"), $"mysz: {opisMyszy}");

    var rawProg = new[]
    {
        new ZdarzenieWejsciaRaw(3, t0, RodzajWejscia.Klawiatura, true, null, 0, 0, false, 0, 0),
    };
    var opisProg = SledzenieDziennikaWezla.FormatujZdarzeniaWejscia(rawProg, true, Array.Empty<int>(), null);
    Asert(opisProg.Contains("PROGRAMOWE/klawiatura") && opisProg.Contains("brak urządzenia"), $"programowe: {opisProg}");

    var rawPad = new[]
    {
        new ZdarzenieWejsciaRaw(4, t0, RodzajWejscia.Hid, false, @"\\?\HID#VID_045E&PID_02FF", 0, 0, false, 0, 0),
    };
    var opisPad = SledzenieDziennikaWezla.FormatujZdarzeniaWejscia(rawPad, false, new[] { 2 }, null);
    Asert(opisPad.Contains("pad numer 2") && opisPad.Contains("VID_045E"), $"pad: {opisPad}");

    var opisAwaria = SledzenieDziennikaWezla.FormatujZdarzeniaWejscia(Array.Empty<ZdarzenieWejsciaRaw>(), true, Array.Empty<int>(), "RegisterRawInputDevices błąd 87");
    Asert(opisAwaria.Contains("nieznane") && opisAwaria.Contains("błąd 87"), $"awaria: {opisAwaria}");
});

Test("PlikDziennika: zapis dzienny, dokładny wzorzec kasowania starych plików i zmiana doby", () =>
{
    var kat = Path.Combine(Path.GetTempPath(), $"jarvis-test-logi-{Guid.NewGuid():N}");
    Directory.CreateDirectory(kat);
    try
    {
        // Pliki testowe
        File.WriteAllText(Path.Combine(kat, "wezel-2026-12-09.log"), "15 dni temu");
        File.WriteAllText(Path.Combine(kat, "wezel-2026-12-10.log"), "14 dni temu");
        File.WriteAllText(Path.Combine(kat, "wezel-2026-12-23.log"), "wczoraj");
        File.WriteAllText(Path.Combine(kat, "wezel-2020-01-01.log.bak"), "nie kasuj bak");
        File.WriteAllText(Path.Combine(kat, "wezel-2020-99-99.log"), "nie kasuj złej daty");
        File.WriteAllText(Path.Combine(kat, "agent.log"), "nie kasuj agent.log");
        File.WriteAllText(Path.Combine(kat, "WEZEL-2020-01-01.log"), "nie kasuj wielkich liter");

        var dzien1 = new DateTime(2026, 12, 24, 13, 51, 14);
        var plik = new PlikDziennika(kat, dniLogow: 14);
        plik.PosprzatajStare(dzien1);

        Asert(!File.Exists(Path.Combine(kat, "wezel-2026-12-09.log")), "plik sprzed 15 dni skasowany przy starcie");
        Asert(File.Exists(Path.Combine(kat, "wezel-2026-12-10.log")), "plik sprzed dokładnie 14 dni zachowany");
        Asert(File.Exists(Path.Combine(kat, "wezel-2026-12-23.log")), "wczorajszy zachowany");
        Asert(File.Exists(Path.Combine(kat, "wezel-2020-01-01.log.bak")), "plik .bak nienaruszony");
        Asert(File.Exists(Path.Combine(kat, "wezel-2020-99-99.log")), "plik ze złą datą nienaruszony");
        Asert(File.Exists(Path.Combine(kat, "agent.log")), "agent.log nienaruszony");
        Asert(File.Exists(Path.Combine(kat, "WEZEL-2020-01-01.log")), "wielkie litery nienaruszone");

        plik.Zapisz("test wpisu", dzien1);
        var tresc1 = File.ReadAllText(Path.Combine(kat, "wezel-2026-12-24.log"));
        Asert(tresc1.Contains("2026-12-24 13:51:14 test wpisu"), $"format linii: {tresc1}");

        // Zmiana doby: 2026-12-25 -> plik 2026-12-10 ma już 15 dni i powinien zostać skasowany!
        var dzien2 = new DateTime(2026, 12, 25, 0, 0, 5);
        plik.Zapisz("nowa doba", dzien2);
        Asert(!File.Exists(Path.Combine(kat, "wezel-2026-12-10.log")), "przy zmianie doby kasuje plik starszy niż 14 dni");
        Asert(File.Exists(Path.Combine(kat, "wezel-2026-12-25.log")), "tworzy plik na nową dobę");
    }
    finally
    {
        try { Directory.Delete(kat, recursive: true); } catch { /* ignoruj */ }
    }
});

Test("PlikDziennika: limit dzienny zapisuje jedną linię i wznawia następnej doby", () =>
{
    var kat = Path.Combine(Path.GetTempPath(), $"jarvis-test-limit-{Guid.NewGuid():N}");
    Directory.CreateDirectory(kat);
    try
    {
        var plik = new PlikDziennika(kat, dniLogow: 14, limitBajtow: 140);
        var d1 = new DateTime(2026, 12, 24, 10, 0, 0);

        for (var i = 1; i <= 6; i++)
            plik.Zapisz($"zdarzenie numer {i} z dłuższym opisem blokady", d1.AddSeconds(i));

        var linie1 = File.ReadAllLines(Path.Combine(kat, "wezel-2026-12-24.log"));
        var ileLimitow = linie1.Count(l => l.Contains("limit dzienny osiągnięty"));
        AsertRowne(1, ileLimitow, "dokładnie jedna linia limitu dziennego");
        Asert(!linie1.Any(l => l.Contains("zdarzenie numer 6")), "po limicie nie zapisuje kolejnych linii");

        // Następna doba -> znów zapisuje normalnie
        var d2 = new DateTime(2026, 12, 25, 0, 1, 0);
        plik.Zapisz("pierwszy wpis nowej doby", d2);
        var tresc2 = File.ReadAllText(Path.Combine(kat, "wezel-2026-12-25.log"));
        Asert(tresc2.Contains("2026-12-25 00:01:00 pierwszy wpis nowej doby"), $"zapis po zmianie doby: {tresc2}");
    }
    finally
    {
        try { Directory.Delete(kat, recursive: true); } catch { /* ignoruj */ }
    }
});

Console.WriteLine($"Wynik: {ok} OK, {bledy} błędów.");
return bledy == 0 ? 0 : 1;
