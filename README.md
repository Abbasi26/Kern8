# Kern8 0.2 · Gemeinsame Nutzung eines lokalen Sprachmodells

Kern8 plant einen Stapel von ein bis neun unabhängigen Anfragen an ein einziges Modell. Typischer Fall ist ein Rechner mit 8 GB VRAM, auf dem mehrere Programme große, teilweise identische Eingaben verarbeiten und gleichzeitig eine kurze Antwort gebraucht wird. Eine einzelne Inferenz wird dadurch nicht schneller.

Öffne [Kern8-Labor.html](Kern8-Labor.html) lokal im Browser für einen Vergleich ohne Installation. Alle Zahlen im Labor und in der Simulations-CSV sind Rechenbeispiele, keine Hardware-Benchmarks. Windows und eine echte RTX 2070 sind noch nicht verifiziert. Modellinferenz erfolgt über einen separaten lokalen llama.cpp-Server.

Der [Architekturentwurf (HTML)](docs/Kern8-Architektur.html) ist ein historischer Entwurf, kein Funktionsnachweis für v0.2. Er ist auch [als PDF](docs/Kern8-Architektur.pdf) verfügbar.

## Was bereits läuft

- **k8** ist der C17-Speicherrechner aus Version 0.1. Die Parameter stehen in PLANER.md.
- **k8probe** sucht den CUDA-Treiber zur Laufzeit, liest freien und gesamten Speicher auf dem Gerät aus und bewertet zwei Qwen3-Beispielprofile. Vor dem Modellstart ausführen. Die 640 MiB für Zwischenspeicher und 768 MiB Reserve sind Annahmen. Windows-DXGI-Budget, Fragmentierung, andere Prozesse und tatsächliche Tensorbelegung können davon abweichen. Kein automatischer Modellstart.
- **k8demo** zeigt ein reproduzierbares Rechenbeispiel. Das Argument 0 bis 100 verändert die unterstellte Wiederverwendung. Keine Treiber oder Modelle erforderlich.
- **kern8.dll / libkern8.so** exportieren die Funktionen k8_plan und k8_schedule. Die Header in include sind verbindlich für diese Version. Der ältere Entwurf unter design ist eine Zukunftsskizze.
- **k8local** ist ein C17-Client für einen lokalen llama-server. Er vergleicht fünf Pläne, lässt optional das Modell antworten und plant die restlichen Aufträge nach jedem Ergebnis neu. Er lädt keine Modelle aus dem Internet. Der Server stellt die Inferenz in C++ und CUDA bereit.

Alle Laufzeitkomponenten des eigenen Projekts sind C17. Für HTTP und JSON verwendet der optionale Client libcurl und cJSON. Python ist nur für zusätzliche Tests und die optionale Messautomatisierung nötig. Die separate Browserdemo nutzt JavaScript.

## Windows x64

In der x64 Native Tools Command Prompt für Visual Studio 2022 oder neuer im Projektordner ausführen.

```bat
build.cmd
k8demo.exe 50
k8probe.exe 0
```

Der optionale Client benötigt eine klassische vcpkg-Installation. VCPKG_ROOT auf den lokalen Pfad setzen. Die Installation der zwei Bibliotheken benötigt bei leerem Paketcache Internetzugang.

```bat
set "VCPKG_ROOT=C:\vcpkg"
"%VCPKG_ROOT%\vcpkg.exe" install curl:x64-windows cjson:x64-windows
set "PATH=%VCPKG_ROOT%\installed\x64-windows\bin;%PATH%"
build.cmd local
```

## Linux x86-64

GCC und Make werden benötigt. Für den lokalen Client zusätzlich die Entwicklungsdateien von libcurl und cJSON installieren, z. B. libcurl4-openssl-dev und libcjson-dev auf Debian. Bei abweichenden Pfaden CJSON_FLAGS und CJSON_LIBS setzen.

```sh
make test libkern8.so
./k8demo 50
./k8probe 0
make k8local
make integration
```

## Einen echten Modelllauf starten

Einen eigenen llama-server mit CUDA-Unterstützung für SM 75 und lokalem Qwen3-4B-Q4_K_M.gguf verwenden. Zuerst 4B testen. Für 8B den Kaltstart separat prüfen. Alle Beispiele sind Startwerte. Der Server muss die unten genannten Endpunkte und Parameter unterstützen. Das Modell und die Serverbinaries sind nicht enthalten.

```sh
llama-server -m Qwen3-4B-Q4_K_M.gguf --host 127.0.0.1 --port 8080 -np 1 -c 4096 -ngl 99 --cache-ram 0
```

Im zweiten Terminal die Prüfung ausführen, anschließend eine Strategie auswählen. Unter Windows die entsprechenden EXE-Dateien aufrufen.

```sh
./k8local check 8080 examples/office.json
./k8local robust 8080 examples/office.json
```

**check** übermittelt alle Texte an den lokalen Server für Vorlage und Tokenisierung. Es löst keine Generierung aus. Der Client verlangt einen dedizierten Server mit einem Slot. Ausschließlich vertrauenswürdige, lokale Eingaben und Modelle aus einem gemeinsamen Berechtigungskontext verwenden. Keine parallelen Fremdclients, kein mandantenübergreifender Cache. Auf dem Server können Prompts im Arbeitsspeicher oder in Logs verbleiben. Der Client selbst schreibt Antworten als JSON Lines nach stdout. Ausgabe und Protokolle können vertrauliche Informationen enthalten. Der Client deaktiviert Proxy und Redirects, unterstützt keinen API-Key und führt keinerlei Modellantworten als Befehle aus.

### Verarbeitung

1. GET /props prüft Slotzahl und Kontext. Für jeden Auftrag baut POST /apply-template eine Nutzernachricht. POST /tokenize erzeugt die Token-IDs mit parse_special=true und add_special=false. Ziel sind Qwen3-Chatvorlagen ohne zusätzlich nötiges BOS. Eingebettete Steuer-Tokens in fremden Texten sind nicht gefiltert.
2. Alle Prompts werden vorab geprüft. Eingabe plus vollständiges Ausgabelimit plus ein Sicherheitstoken müssen in den Kontext passen. Der Client begrenzt ihn auf maximal 32.768. Keine stillen Kürzungen. Die Prüfung deckt Kontextlänge ab und garantiert keine VRAM-Zuteilung. Die Kaltstartrechnung ist bewusst getrennt.
3. Der Planer vergleicht exakte Tokenanfänge. Nur der letzte Prompt zählt als potenziell warm. Mindestens ein Eingabetoken bleibt neu zu berechnen. Identische Teiltexte mitten im Prompt bringen keinen Vorteil. Gleichbleibende Dokumente vorne, wechselnde Fragen hinten platzieren, sofern das die Aufgabe fachlich nicht verändert.
4. POST /completion nutzt die bereits gezählten IDs, Slot 0, cache_prompt=true, Temperatur 0 und die Obergrenze des Auftrags. Die Ausgabe enthält die ursprüngliche Jobnummer ab 1. Das Feld expected wird nie ins Modell gegeben.
5. Die nächste Entscheidung verwendet die abgelaufene Zeit. Bei mindestens 32 gemeinsamen Tokens und einem vollständigen Cache-Fehlschlag oder fehlender prompt_n-Telemetrie sinkt die angenommene Wiederverwendung für den Rest des Stapels auf null. Ein teilweise erreichter Cache-Anteil wird derzeit nicht nachkalibriert.

### Eingabe und Strategie

Die Datei examples/office.json enthält sechs synthetische Aufgaben mit kontrollierbaren Antworten. Prompt und erwarteter Wert sind UTF-8. Die Rate prefill_tps bezeichnet neu verarbeitete Eingabetokens pro Sekunde, decode_tps die Ausgabetokens pro Sekunde. overhead_ms ist ein Aufschlag pro Anfrage. reuse_pct ist der angenommene nutzbare Anteil des gemeinsamen Präfixes. Diese Werte müssen für reale Vorhersagen am Zielgerät bestimmt werden.

Jeder Job hat einen prompt, eine maximale Ausgabe output in Tokens, eine Frist due_ms in Millisekunden ab Beginn der Ausführung nach der Vorbereitung sowie ein positives Gewicht weight bis 1000. Eine Frist von null ist Hintergrundarbeit ohne Fristpunkte. Die Aufträge müssen unabhängig sein. Das System nimmt während eines Stapels keine neuen Anfragen an. Es unterbricht laufende Generierungen nicht.

| Argument | Entscheidung |
|---|---|
| check | Fünf Schätzungen ohne Generierung |
| fifo | Eingangsfolge |
| prefix | Größter unmittelbar nutzbarer gemeinsamer Anfang, bei Gleichstand Eingangsfolge |
| edf_prefix | Früheste Frist zuerst, bei gleicher Frist größter nutzbarer Tokenanfang, dann Eingangsfolge. Aufträge ohne Frist zuletzt. |
| optimal | Maximale gewichtete Fristpunkte im gewählten Zeitmodell, dann Anzahl pünktlicher Aufträge, kürzeste Gesamtdauer, kleinste gewichtete Summe der Fertigstellungszeiten |
| robust | Zuerst gewichtete Punkte und Anzahl pünktlicher Aufträge bei null Wiederverwendung, danach dieselben Kriterien wie optimal |

Die beiden letzten Modi optimieren über alle Reihenfolgen mit den angegebenen Raten und dem vollen Antwortbudget. Ab sechs offenen Aufträgen kann die Suche nachweislich dominierte Teilfolgen überspringen (bis zu 144 KiB temporärer Heap, vollständige Suche bei Speichermangel). permutations zählt alle abgedeckten Varianten einschließlich übersprungener Teilbäume. Bei neun Aufträgen sind das anfänglich 362.880 Varianten. Dieses Optimum gilt nur innerhalb der Modellannahmen. Schwankende Raten, tatsächliche Antwortlängen, Ladezeiten, Fremdlast und Aufwand des Planers beeinflussen den realen Verlauf. Die vorsichtigere Strategie kann bei funktionierendem Cache weniger Fristpunkte erzielen.

### Ereignisse und Grenzen

- prepared nennt die Vorbereitungsdauer einschließlich Tokenisierung. estimate enthält Prognosen einschließlich cold_points und cold_on_time für einen vollständigen Ausfall der Wiederverwendung.
- answer enthält die Ausgabe, die verstrichene Zeit und prompt_n gemäß Servertelemetrie. complete bedeutet nichtleere Ausgabe mit EOS oder Stoppwort. Ein Stopp am Ausgabelimit zählt nicht als vollständig. Die inhaltliche Richtigkeit muss separat geprüft werden.
- measured enthält die Zeit ab Start der Ausführung sowie die technischen Fristtreffer. Bei fehlender Telemetrie steht -1 für die Summe neu berechneter Tokens. Ein fehlerhafter oder abgeschnittener Serveraufruf stoppt den Lauf mit Exitcode 2. Bereits ausgegebene Ergebnisse bleiben bestehen. Keine automatischen Wiederholungen.
- Batch und einzelne HTTP-Nachrichten sind auf 4 MiB begrenzt. Zeitlimit 300 Sekunden je HTTP-Aufruf. Die Laufzeit-Schnittstelle ist ein Prototyp. Keine Dienstinstallation oder Produktivfreigabe.

## Den Vorteil wirklich messen

Das optionale Python-3-Skript startet pro Strategie jeweils einen neuen lokalen Server mit genau einem Slot auf einem freien Loopback-Port. Es beendet nur selbst erzeugte Prozesse. Es nutzt lokale, vom Anwender gewählte Programme und ein lokales Modell. Kein anderer Modellserver sollte dieselbe GPU belegen. Fünf Runden bedeuten 25 Modellstarts mit wechselnder Reihenfolge.

```sh
python3 scripts/benchmark.py /pfad/llama-server /pfad/Qwen3-4B-Q4_K_M.gguf --rounds 5 > messung.csv
```

```bat
py -3 scripts\benchmark.py C:\LLM\llama-server.exe C:\LLM\Qwen3-4B-Q4_K_M.gguf --rounds 5 > messung.csv
```

Der Test misst ab Serverbereitschaft. client_wall_ms enthält die Vorbereitung, service_ms beginnt nach dem Planvergleich. Die Spalten correct und correct_on_time prüfen exakte Sollwerte nach Entfernen äußerer Leerzeichen und eines leeren think-Blocks. Modellantworten mit Begründung werden bei diesen Kurzaufgaben absichtlich nicht akzeptiert. correct_points gewichtet nur pünktliche, vollständige und exakt richtige Antworten. Die CSV enthält keine Antworttexte. Für fachliche Freitexte ist ein eigener Qualitätstest nötig.

Primär die Anzahl korrekter Antworten innerhalb der Frist und die gewichteten Punkte vergleichen. Zusätzlich Clientdauer, prompt_n, generierte Tokens und Ausreißer betrachten. Dieselbe Modellrevision, denselben Serverbuild, Treiber und Hintergrundlast dokumentieren. Eine zweite Serie mit voneinander unabhängigen Eingaben als Negativkontrolle ausführen. Gegen die stärkere der drei Referenzen vergleichen. Wenn nur FIFO geschlagen wird und der Cache-Ansatz gleich gut ist, rechtfertigt dieser Test keine neue Engine.

## Teststand

Siehe results/TESTS.md. Der Entwurf ist kein Nachweis einer wissenschaftlichen Erstentwicklung. Verwandte Arbeiten sind [SGLang](https://arxiv.org/abs/2312.07104) und [TOPAS](https://arxiv.org/abs/2608.25523). Schnittstellen siehe [llama-server](https://github.com/ggml-org/llama.cpp/tree/master/tools/server), [Auto-Fit](https://github.com/ggml-org/llama.cpp/tree/master/tools/fit-params) und [CUDA-Treiber](https://docs.nvidia.com/cuda/cuda-driver-api/).
