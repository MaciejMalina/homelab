// JARVIS Agent — Windows (laptop i gaming PC). Panel na malince pyta go o czujniki, audio i multimedia
// oraz wysyła polecenia (uśpij/wyłącz, głośność, play/pauza, wycisz w Discordzie).
// Dostęp: tylko adresy z agent.json → DozwoloneIp + nagłówek X-Agent-Token. Do tego reguła zapory (install.ps1).
using System.Net;
using System.Text.Json;
using JarvisAgent;

var cfg = Konfiguracja.Wczytaj();
Log.Zapisz($"Start {cfg.Nazwa}, port {cfg.Port}");

var builder = WebApplication.CreateBuilder(new WebApplicationOptions
{
    Args = args,
    ContentRootPath = Konfiguracja.Katalog,
});
builder.Logging.ClearProviders();
builder.WebHost.UseUrls($"http://0.0.0.0:{cfg.Port}");
builder.Services.ConfigureHttpJsonOptions(o => o.SerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.CamelCase);
builder.Services.AddSingleton(new Sprzet(cfg.PingHost));
builder.Services.AddSingleton(new DiscordRpc(cfg));
builder.Services.AddSingleton(new Procesy());
builder.Services.AddSingleton(new PowiadomieniaClaude());
builder.Services.AddSingleton(new WezelUsluga(cfg.Wezel));

var app = builder.Build();
app.Services.GetRequiredService<DiscordRpc>().Start();
app.Services.GetRequiredService<WezelUsluga>().Start();

// ------------------------------------------------------------------ bramka: IP + token
app.Use(async (ctx, next) =>
{
    var ip = ctx.Connection.RemoteIpAddress ?? IPAddress.None;
    if (!cfg.CzyDozwolone(ip))
    {
        Log.Zapisz($"Odrzucono {ip} {ctx.Request.Path}");
        ctx.Response.StatusCode = 403;
        return;
    }
    if (!cfg.CzyDobryToken(ctx.Request.Headers["X-Agent-Token"]))
    {
        ctx.Response.StatusCode = 401;
        return;
    }
    try
    {
        await next();
    }
    catch (ArgumentException e)
    {
        ctx.Response.StatusCode = 400;
        await ctx.Response.WriteAsJsonAsync(new { error = e.Message });
    }
    catch (InvalidOperationException e)
    {
        ctx.Response.StatusCode = 409;
        await ctx.Response.WriteAsJsonAsync(new { error = e.Message });
    }
    catch (Exception e)
    {
        Log.Zapisz($"{ctx.Request.Method} {ctx.Request.Path}: {e}");
        ctx.Response.StatusCode = 500;
        await ctx.Response.WriteAsJsonAsync(new { error = $"{e.GetType().Name}: {e.Message}" });
    }
});

// ------------------------------------------------------------------ odczyt
app.MapGet("/api/health", () => Results.Json(new { ok = true, nazwa = cfg.Nazwa, wersja = "1.3" }));

app.MapGet("/api/stan", (Sprzet s) =>
{
    var st = s.Stan;
    var moc = (st.Cpu?.Moc ?? 0) + (st.Gpu?.Moc ?? 0);
    return Results.Json(new
    {
        nazwa = cfg.Nazwa,
        host = Environment.MachineName,
        uptimeS = Environment.TickCount64 / 1000,
        cpu = st.Cpu,
        gpu = st.Gpu,
        ramUzyteGb = st.RamUzyteGb,
        ramRazemGb = st.RamRazemGb,
        dyski = st.Dyski,
        pingMs = st.PingMs,
        mocW = moc > 0 ? (float?)moc : null,
        odczyt = st.Odczyt,
    });
});

app.MapGet("/api/audio", () => Results.Json(Dzwiek.Stan()));
app.MapGet("/api/media", async () => Results.Json(await Media.Stan()));
app.MapGet("/api/media/okladka/{id}", (string id) =>
{
    var o = Media.Okladka(id);
    return o.HasValue ? Results.Bytes(o.Value.Dane, o.Value.Typ) : Results.NotFound();
});

// ------------------------------------------------------------------ polecenia
app.MapPost("/api/audio/glosnosc", (ZadanieGlosnosci z) =>
{
    Dzwiek.UstawGlosnosc(z.Wartosc);
    return Results.Json(new { ok = true });
});
app.MapPost("/api/audio/wycisz", (ZadanieWyciszenia z) => Results.Json(new { ok = true, wyciszony = Dzwiek.PrzelaczWyciszenie(z.Wyciszony) }));
app.MapPost("/api/audio/wyjscie", (ZadanieWyjscia z) =>
{
    Dzwiek.UstawWyjscie(z.Id);
    return Results.Json(new { ok = true });
});
app.MapPost("/api/audio/aplikacja", (ZadanieAplikacji z) =>
{
    Dzwiek.UstawAplikacje(z.Pid, z.Glosnosc, z.Wyciszona);
    return Results.Json(new { ok = true });
});
app.MapPost("/api/media/{akcja}", async (string akcja) => Results.Json(new { ok = await Media.Akcja(akcja) }));
app.MapPost("/api/zasilanie/{akcja}", (string akcja) => Results.Json(new { ok = true, msg = Zasilanie.Wykonaj(akcja) }));
app.MapGet("/api/discord/stan", (DiscordRpc rpc) => Results.Json(rpc.Stan()));
app.MapPost("/api/discord/{akcja}", async (string akcja, DiscordRpc rpc) =>
{
    if (akcja == "rozlacz")
        return Results.Json(new { ok = true, via = "rpc", stan = await rpc.Rozlacz() });
    var co = akcja switch
    {
        "mikrofon" => "mute",
        "sluchawki" => "deaf",
        _ => throw new ArgumentException("akcja: mikrofon | sluchawki | rozlacz"),
    };
    if (rpc.Gotowy)
        return Results.Json(new { ok = true, via = "rpc", stan = await rpc.Przelacz(co) });
    Klawisze.Nacisnij(co == "mute" ? cfg.DiscordMikrofon : cfg.DiscordSluchawki);
    return Results.Json(new { ok = true, via = "skrot" });
});
app.MapPost("/api/speedtest", async () => Results.Json(await Speedtest.Uruchom()));
app.MapGet("/api/procesy", (Procesy p) => Results.Json(p.Lista()));
// powiadomienia aplikacji Claude z centrum powiadomień Windows (zero tokenów) — panel zbiera je do zakładki Claude
app.MapGet("/api/claude/powiadomienia", (PowiadomieniaClaude p) => Results.Json(p.Lista()));
app.MapPost("/api/procesy/zakoncz", (ZadanieZakonczenia z, Procesy p) => Results.Json(new { ok = true, msg = p.Zakoncz(z.Nazwa, z.Pid) }));

// węzeł GPU: stany gra/praca/wolny, tryb gry, przejęcie sesji po WoL, usypianie
app.MapGet("/api/wezel", (WezelUsluga w) => Results.Json(w.Stan()));
app.MapPost("/api/wezel/tryb", (ZadanieTrybuWezla z, WezelUsluga w) => Results.Json(new { ok = true, stan = w.UstawTryb(z.TrybGry, z.Wlaczony) }));
app.MapPost("/api/wezel/obudzil", (ZadanieObudzenia z, WezelUsluga w) => Results.Json(new { ok = true, stan = w.Obudzil(z.Zrodlo) }));

app.Run();

record ZadanieGlosnosci(int Wartosc);
record ZadanieWyciszenia(bool? Wyciszony);
record ZadanieWyjscia(string Id);
record ZadanieAplikacji(uint Pid, int? Glosnosc, bool? Wyciszona);
record ZadanieZakonczenia(string Nazwa, int? Pid);
record ZadanieTrybuWezla(bool? TrybGry, bool? Wlaczony);
record ZadanieObudzenia(string? Zrodlo);
