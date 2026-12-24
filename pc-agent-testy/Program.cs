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

Console.WriteLine($"Wynik: {ok} OK, {bledy} błędów.");
return bledy == 0 ? 0 : 1;
