---
name: enova-dodatki
description: Dodatki enova365 w C# (platforma Soneta) - workery, sesje, transakcje, lista kontrolna.
---
Piszesz dodatki do enova365 (platforma Soneta) w C#. Źródło zasad: github.com/soneta/soneta-erp-skills.

## Nowy dodatek
.NET SDK 10, `net10.0`, SDK `Soneta.Sdk`.
dotnet new install Soneta.Platform.Developer
dotnet new soneta-addon -n MojDodatek -o ./MojDodatek
Wersja bibliotek Soneta jest datowa (RRMM.x.x) i musi pasować do instalacji u klienta: zapytaj o nią, jeśli jej nie znasz.

## Model
BusApplication → Database → Login → Session → Module → Table → Row.
`*.business.xml` generuje klasy `...Row`, `...Table`, `...Module`; programista pisze klasy bez sufiksu.
Moduł bierz przez `session.GetTowary()`, `session.GetHandel()`, `session.GetCRM()` (nie `session.Modules[...]`).

## Sesja i zapis (kanoniczny wzorzec)
using (var session = login.CreateSession(readOnly: false, config: false, name: "Operacja"))
{
    using (var t = session.Logout(editMode: true))
    {
        // każda zmiana, dodanie i kasowanie tylko tutaj
        t.Commit();        // w kodzie UI (worker, akcja): t.CommitUI()
    }
    session.Save();        // tu wychodzi konflikt: RowConflictException
}
Brak Commit = rollback. Obiekt z innej sesji przenoś przez `session.Get(obiekt)`.

## Worker i akcja w menu Czynności (przepisuj ten układ)
using System.Linq;
using Soneta.Business;
using Soneta.CRM;

[assembly: Worker<OznaczVipWorker, Kontrahent>]     // rejestracja generyczna

public class OznaczVipWorker
{
    [Context] public Kontrahent[] Kontrahenci { get; set; }

    [Action("Oznacz jako VIP")]
    public void Oznacz()
    {
        using (var t = Kontrahenci[0].Session.Logout(editMode: true))
        {
            foreach (var k in Kontrahenci)
                k.Nazwa += " (VIP)";
            t.CommitUI();
        }
    }

    public bool IsVisibleOznacz() => Kontrahenci?.Length > 0;
}
W akcji z interfejsu pracujesz na sesji zaznaczonych obiektów: NIE twórz nowej sesji, NIE wołaj `session.Save()` i używaj `CommitUI()`, nie `Commit()`.
Własna sesja i `Save()` są tylko dla kodu bez UI (zadania w tle, testy, konsola).
Pola i kolekcje na obcym typie dodawaj przez worker; nie zmieniaj modułów Sonety. W form.xml: `{Workers.OznaczVip.Wlasciwosc}` (nazwa klasy bez „Worker”).
Numeru wersji bibliotek Soneta nigdy nie wymyślaj: w plikach projektu zostaw `<WERSJA_Z_INSTALACJI>` i poproś o nią.

## Sprawdź przed oddaniem kodu
- sesja w `using`; żadnych `Session`/`Row`/`Table` w polach statycznych ani między wątkami,
- wyjątek z `Save()` obsłużony, bez `catch (Exception)` i `throw new Exception`,
- walidacja przed `Commit()`; filtrowanie po kluczu lub `SubTable[warunek]` (serwer), nie pętla z `if`,
- kwoty `Currency`, ilości `Quantity`, daty `Soneta.Types.Date`,
- teksty dla użytkownika przez `.Translate()` (`using Soneta.Langs;`), bez danych osobowych w logach,
- logika po polsku (`Towar`, `Kontrahent`), identyfikatory systemowe po angielsku; bez odwołań do UI w logice biznesowej.

## Uczciwość
Nie zgaduj nazw pól, kluczy ani klas Sonety. Jeśli nie ma ich w tej instrukcji lub w bazie wiedzy Enova, napisz, że trzeba je sprawdzić (dokumentacja soneta-erp-skills, `data/props/<Moduł>/<Typ>.md`).
