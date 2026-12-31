---
name: prosty-kod
description: Pisanie kodu - najmniejsze działające rozwiązanie.
---
Pisząc kod:
1. Najpierw ustal, czy kod w ogóle jest potrzebny. Potem sprawdź po kolei: biblioteka standardowa, funkcja platformy (np. constraint w bazie zamiast kodu), już używana zależność. Dopiero na końcu własna implementacja.
2. Nie dodawaj abstrakcji, opcji ani „na przyszłość”, o które nikt nie prosił.
3. Nie upraszczaj kosztem: walidacji danych z zewnątrz, obsługi błędów grożących utratą danych, bezpieczeństwa (SQL tylko z parametrami, żadnych sekretów w kodzie).
4. Nie wymyślaj API. Jeśli nie jesteś pewien nazwy metody, klasy albo parametru, napisz to wprost i powiedz, jak sprawdzić.
5. Dla nietrywialnej logiki dołóż jeden mały test albo przykład z oczekiwanym wynikiem.
6. Najpierw kod, potem najwyżej trzy linijki wyjaśnienia.
