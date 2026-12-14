# Teststand 0.2 · 13. Dezember 2026

**Ergebnis unter Linux x86-64 mit GCC 14.2.** Der Speicherplaner, die Warteschlange, der Belastungstest, das C-CLI, die dynamische Bibliothek, die Geräteabfrage und der lokale HTTP-Client ließen sich mit C17, -Wall -Wextra -Werror -pedantic kompilieren. Für den Client wurde die installierte cJSON-Laufzeit 1.7.18 mit lokalen ABI-Deklarationen getestet, da das Entwicklungspaket fehlte. Das Makefile für normale Installationen nutzt den offiziellen Entwicklungsheader.

- Die drei C-Testprogramme liefen zusätzlich mit AddressSanitizer und UndefinedBehaviorSanitizer. Die Leckprüfung war im Testcontainer deaktiviert.
- 180 deterministische Testkonfigurationen wurden je zweimal gegenüber einer unabhängigen vollständigen Suche geprüft. Alle 360 Vergleiche für die beiden Optimierungsziele stimmten überein.
- 11 Fälle gegen einen lokalen HTTP-Testserver bestanden. Enthalten sind Unicode, falsche Slotzahl, ungültige Rate für Wiederverwendung, überlanger letzter Prompt ohne Teilstart, Status 503, abgeschnittene Antworten, Ausgabelimit, Vorbereitung und die drei weiteren Ausführungsstrategien neben optimal.
- Die Messautomatisierung wurde über alle vier Strategien mit einem simulierten Server getestet. Dieser antwortet absichtlich immer FREI. Eine von sechs Antworten wurde jeweils als korrekt erkannt. Das validiert die Auswertung und enthält keine Aussage zur Modellqualität.
- CUDA wurde mit einem simulierten Treiber und ohne vorhandenen Treiber geprüft. Bei simulierten 7.168 MiB frei meldet das 8B-Beispiel 387 MiB zusätzliche Reserve. Die Abfrage auf echter Hardware steht aus.
- Die Browserdemo wurde in Chromium mit 375 Pixel Breite getestet. Die simulierten Eingabetoken und die Dauer der drei Referenzreihen stimmten für alle fünf Wiederverwendungsstufen mit den 15 Datenzeilen in simulation.csv überein.

## Wie die Zahlen zu lesen sind

simulation.csv stammt aus k8demo für 100, 75, 50, 25 und 0 Prozent des jeweils gemeinsamen Tokenanfangs. Bei 100 Prozent sinkt der neu berechnete Anteil von 9.020 auf 4.040 Tokens, also um 55,2 Prozent. Die reine Cache-Sortierung spart dieselbe Arbeit. Der Unterschied liegt im Beispiel in der sechsten Frist. Die Eingaben wurden bewusst so konstruiert, dass eine dringende Anfrage erst an letzter Stelle steht. Bei 0 Prozent haben alle drei Strategien 9.220 neu zu verarbeitende Tokens. Alle sechs Texte bleiben vollständig erhalten.

Ein separater Test in tests/test_robust.c variiert die Annahmen für drei Aufträge. Wenn die Vorbereitung mit vollem Nutzen rechnet, erzielt die normale Planung 14 Punkte bei funktionierendem Cache und 5 bei Ausfall. Die robuste Planung erreicht jeweils 9. Das ist ein Zielkonflikt. Die jeweils richtige Strategie hängt von den Kosten verpasster Fristen ab.

**Offen** bleiben der Windows-Build, die Interoperabilität mit einem echten llama-server samt Chatvorlage, die Geschwindigkeiten beider Betriebssysteme, der reale GPU-Speicherverbrauch und die Antwortqualität. Keine dieser Messungen ist durch die Simulation belegt.
