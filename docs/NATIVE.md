# Kern8 direkt ausführen

Im [grünen Lauf auf main](https://github.com/Abbasi26/Kern8/actions/workflows/native.yml?query=branch%3Amain+is%3Asuccess) unter Artifacts **Kern8-Lite-Windows-x64** oder **Kern8-Linux-x64** herunterladen. GitHub verlangt dafür eine Anmeldung und begrenzt die Verfügbarkeit. Die Pakete enthalten keine Gewichte. Nur vertrauenswürdige Modelle und Bibliotheken laden.

## Selbsttest im entpackten Paket

Windows PowerShell 5.1 oder neuer und Linux verwenden dieselben erwarteten Token-IDs für CPU-Inferenz. Für einen einmaligen Test lädt der folgende Befehl eine kleine Modelldatei von Hugging Face in einen temporären Pfad, prüft SHA-256 und entfernt die Datei anschließend. Der normale Programmstart bleibt offline.

~~~powershell
.\Test-Kern8Lite.ps1 -Download
~~~

~~~sh
chmod +x k8lite
sh test-kern8lite.sh --download
~~~

Mit einer lokalen Kopie von stories260K.gguf stattdessen `.\Test-Kern8Lite.ps1 -Model .\tiny.gguf` beziehungsweise `sh test-kern8lite.sh ./tiny.gguf` aufrufen. Bei Erfolg erscheint `Kern8 Lite OK`. Die Tests prüfen volle Präzision, Q8, Q4, wiederholte Eingaben und eine längere Eingabe mit und ohne Entwürfe. Sie prüfen nur die CPU mit dem angegebenen Testmodell.

## Schneller Funktionstest unter Windows x64

PowerShell im entpackten Ordner öffnen. Das kleine englische Testmodell eignet sich für Funktionsprüfungen. Für einen Chatassistenten ist es zu klein.

~~~powershell
$url = 'https://huggingface.co/ggml-org/models-moved/resolve/7ae2acaf51ef0706af00804d8fdd6ae9e70829ae/tinyllamas/stories260K.gguf'
Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile tiny.gguf
if ((Get-FileHash tiny.gguf).Hash -ne '047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b') { throw 'Falsche Modelldatei' }
.\k8lite.exe tiny.gguf --tokens 20 "Once upon a time" "Once upon a time"
~~~

Der zweite Aufruf im selben Prozess verwendet vier der fünf Eingabetokens wieder. Die Fortsetzung beginnt im Referenzlauf mit „, there was a little girl named Lily“. Zum Selbstbau in einer Visual Studio x64 Native Tools Command Prompt `build-lite.cmd` ausführen. Die EXE ist eigenständig. Die DLL dient zur Einbettung.

## TinyLlama 1.1B mit Q4_K_M

Für eine Textfortsetzung mit eigenem Decoder unter Windows x64 im entpackten Ordner ausführen. Der einmalige Download benötigt rund 670 MB. Bei vorhandenem Modell genügen die Prüfsumme und der letzte Aufruf.

~~~powershell
$url = 'https://huggingface.co/TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF/resolve/main/tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf'
curl.exe -fL --retry 4 $url -o billion.gguf
if ($LASTEXITCODE -ne 0) { throw 'Download fehlgeschlagen' }
if ((Get-FileHash billion.gguf).Hash -ne '9fecc3b3cd76bba89d504f29b616eedf7da85b96540e490ca5824d3f7d2776a0') { throw 'Falsche Modelldatei' }
.\k8lite.exe billion.gguf --ctx 2048 --kv-mib 20 --threads 4 --tokens 32 "Once upon a time"
~~~

Unter Linux mit derselben Datei `./k8lite billion.gguf --ctx 2048 --kv-mib 20 --threads 4 --tokens 32 "Once upon a time"` ausführen. Das Budget von 20 MiB gilt nur für den KV-Cache. Bei dieser Datei wählt Lite dafür automatisch `q4-window`. Die Meldung auf stderr zeigt die aktive Variante, Threadzahl und reservierten Bytes. Lite verwendet ohne Vorgabe bis zu vier Threads ab Modellbreite 512. Mit `--threads 1` bis `--threads 64` lässt sich die Teamgröße festlegen. Kleine Matrizen rechnet der aufrufende Thread allein.

### Gemessene Grenzen

[Linux-Vergleich](https://github.com/Abbasi26/Kern8/actions/runs/50510749635/job/155854280512) mit derselben GGUF-Datei auf einem GitHub-Runner. Zwei englische Rohtexte, pro Variante ein Aufwärmlauf je Text, dann Median aus sechs Anfragen mit jeweils 16 Ausgabetokens. Modell geladen, Kontext vor jeder Anfrage geleert. Alle 32 verglichenen Token-IDs waren gleich. [Windows](https://github.com/Abbasi26/Kern8/actions/runs/50510749635/job/155854280166) prüfte die ersten acht IDs pro Text.

| Decoder | Threads | Erstes Token | Gesamt |
|---|---:|---:|---:|
| Lite F32-Cache | 1 | 990 ms | 3.959 ms |
| Lite F32-Cache | 4 | 528 ms | 2.124 ms |
| libllama b13491 F16-Cache | 4 | 90 ms | 559 ms |

Bei 2.048 reservierten Positionen sank der KV-Speicher in Lite von 88 auf 18,24 MiB. [Der separate Q4-Test](../tests/scale.c) verglich pro Starttext 128 Positionen bei gemeinsamer, von F32 vorgegebener Fortsetzung. Nach dem exakten Fenster von 40 Positionen traf Q4 dieselbe Top-1-Entscheidung bei 82/88 (Englisch), 87/88 (Deutsch) und 88/88 (C-Code). Das misst keine Antwortqualität. Schon eine einzelne Abweichung kann die freie Fortsetzung verändern.

Zur Wiederholung unter Actions den Workflow [Billion-parameter CPU validation](../.github/workflows/scale.yml) manuell starten. Die Zeitmessungen stehen im Artefakt TinyLlama-timings. Der zusätzliche Langtest wiederholt einen synthetischen Prompt mit mindestens 1.000 Tokens und vergleicht die Ausgaben mit und ohne Präfixwiederverwendung.

## Linux x86-64

~~~sh
make k8lite libk8lite.so
./k8lite tiny.gguf --tokens 20 "Once upon a time"
./k8lite tiny.gguf --tokens 20 --kv q8 --ids "Once upon a time"
~~~

Nach dem Entpacken des GitHub-Artefakts bei Bedarf `chmod +x k8lite k8native` ausführen. Für den Bau aus den Quellen genügt für Lite ein C17-Compiler mit libm, pthreads und make.

Ohne Prompt-Argumente verarbeitet die CLI stdin zeilenweise (LF oder CRLF, letzte Zeile auch ohne Zeilenumbruch). Leere Zeilen werden übersprungen. NUL, eingebettete Wagenrückläufe und Zeilen über 1 MiB werden abgelehnt, statt versehentlich einen abgeschnittenen Prompt zu verarbeiten. Der Eingabepuffer wächst nur bei Bedarf; bei Prompt-Argumenten wird kein stdin-Zeilenpuffer angelegt.

### Welcher Decoder passt?

| Merkmal | k8lite | k8native |
|---|---|---|
| Laufzeit | Eigener C17-Decoder, parallele CPU-Projektionen, AVX2 für F32 und K-Blöcke auf unterstützten x64-CPUs mit Fallback | Direkt gelinktes libllama, getestet mit [b13491](https://github.com/ggml-org/llama.cpp/releases/tag/b13491) unter Linux |
| Modell | GGUF v3, klassische dichte LLaMA mit standardmäßiger RoPE, RMSNorm, GQA und SwiGLU, SentencePiece mit Byte-Fallback | Decoder mit gleich breiten K/V-Köpfen und regulärem KV-Cache, ohne rekurrente oder hybride Netze |
| Matrizen | F32, F16, Q8_0, Q4_0, Q4_K, Q6_K, Normgewichte F32 | Vom jeweiligen llama.cpp-Build unterstützt |
| Eingabe | Rohe Textfortsetzung | Rohtext, einzelne Nutzernachricht mit Modellvorlage über --chat oder explizit --chatml |
| GPU | Optionaler eigener CUDA-Build | Passendes GPU-Backend von llama.cpp erforderlich |

Lite wertet die booleschen GGUF-Schalter `tokenizer.ggml.add_bos_token`, `add_eos_token` und `add_space_prefix` aus. Fehlen sie, gelten BOS an, EOS aus und ein zusätzliches führendes Leerzeichen. Widersprüchliche oder falsch typisierte Schalter und aktiviertes `remove_extra_whitespaces` führen zu Modellfehler 2. Die C-Schnittstelle erwartet UTF-8 für Pfade und Texte. Die Windows-EXE wandelt Unicode-Argumente direkt in UTF-8 um. Umgeleitete Eingaben als UTF-8 übergeben.

Q4_K_M bezeichnet eine Mischung von Gewichtsformaten. Lite benötigt eine kompatible Architektur und muss jeden Tensor lesen können. Für Qwen und andere Architekturen zuerst k8native mit passender llama.cpp-Version oder [Live](LIVE.md) prüfen. Lite implementiert einen begrenzten Satz an Metadaten und Tokenizer-Regeln. Bei neuen Modellen Token und Ausgabe gegen eine Referenz prüfen. Während des Betriebs die gemappte Datei unverändert lassen.

Für k8native die zu b13491 passenden Header in sdk/ und die entpackten Bibliotheken einschließlich Backends in engine/ bereitstellen. Die [CI](../.github/workflows/native.yml) enthält Download, Prüfsummen und Header-Revision für Linux.

~~~sh
export LD_LIBRARY_PATH="$PWD/engine${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export K8_BACKENDS="$PWD/engine"
make k8native libk8native.so
./k8native model.gguf --ctx 4096 --threads 4 --tokens 128 --chat "Erkläre GQA."
~~~

## Verhalten und Grenzen

- Ein Modell und eine Sequenz pro Instanz. Aufrufe serialisieren. Der CLI-Prozess bleibt ohne Promptargumente für je eine unabhängige Eingabe pro Zeile offen. Für vertrauliche Eingaben die Standardeingabe verwenden. Keine automatische Gesprächshistorie und keine Trennung zwischen Mandanten.
- Die Ausgabe streamt auf stdout. JSON-Zeilen auf stderr melden Tokenzahlen, wiederverwendete Tokens, Vorschläge, Treffer, Auswertungsschritte und Mikrosekunden ab Beginn der Generierung. Laden und Tokenisierung sind darin ausgenommen. --ids zeigt Token-IDs. --cold leert den Kontext vor jeder Anfrage.
- Greedy-Decoding. Bei einem gemeinsamen Präfix bleiben die passenden KV-Zeilen erhalten. Das letzte Prompttoken wird für die Vorhersage erneut ausgewertet. --ctx ist auf den Trainingskontext und 131072 begrenzt. Eingabe und Ausgabelimit zusammen dürfen den effektiven Kontext exakt ausschöpfen; ein zusätzliches Token wird abgewiesen.
- --kv full ist der Normalfall ohne Budget, F32 bei Lite und F16 bei libllama. --kv-mib N wählt mit --kv auto die höchste passende Präzision aus full, q8 und q4. Ein festes Format erzwingt diese Wahl oder gibt Fehler 6 zurück. Quantisierte Zeilen benötigen 32er-Blöcke. Der Betrag umfasst nur KV-Nutzdaten, bei libllama eine Schätzung mit Padding. Modell, Arbeitsbereiche und tatsächliche GPU-Belegung kommen hinzu. Bei Qualitätseinbußen zuerst den Kontext verkleinern.
- --draft 1 bis 8 sucht lokale Wiederholungen und verifiziert Vorschläge per Modell. Drei Fehlschläge hintereinander stoppen die Suche. Lite wertet die Gruppe seriell aus. Bei libllama können Batch-Rundungen Entscheidungen beeinflussen. --tune vergleicht auf dem ersten Prompt nach einem Warmlauf je zwei Versuche mit und ohne vier Vorschläge für höchstens 32 Tokens. Nur bei identischen IDs und über 5 Prozent Zeitgewinn bleibt die Vorschau aktiv. Standard ist aus.
- [C-API](../include/k8_engine.h) und [Beispiel](../tests/test_decoder.c). Größe der Konfiguration und Statistik setzen. Callbacks dürfen die Instanz nicht erneut aufrufen. UTF-8 kann über mehrere Stücke verteilt sein. Abbruch über Callback verwirft den Kontext. Bei der Promptverarbeitung prüft Lite nach jedem Token auf Abbruch. Die libllama-Anbindung arbeitet in Gruppen von bis zu 256 Tokens. Fehlercodes 1 bis 6 stehen für Parameter, Modell, Kontext, Backend, Abbruch und KV-Budget. Beide Bibliotheken exportieren dieselben Symbole, daher pro Anwendung eine auswählen.

## Speicherplan vor dem Start (Kern8 Native / Lite)

Für die eigene C17-Engine stehen ein reiner Planungsmodus und eine optionale Budgetprüfung beim tatsächlichen Start bereit. Sie sind getrennt von der bisherigen KV-Grenze `--kv-mib`.

~~~sh
./k8lite model.gguf --plan --ctx 2048 --threads 4 --ram-mib 6144
./k8lite model.gguf --ctx 2048 --threads 4 --ram-mib 6144 --tokens 32 "Once upon"
./k8lite-cuda model.gguf --plan --ctx 2048 --gpu-layers auto --ram-mib 6144 --vram-mib 6656
~~~

Die MiB-Werte sind Beispielbudgets mit Spielraum für Betriebssystem und Laufzeit auf einer 8-GiB-RAM/8-GiB-VRAM-Maschine, keine gemessenen freien Reserven auf einer RTX 2070. Ohne Angabe oder bei 0 gilt kein explizites Budget in der jeweiligen Speicherdomäne.

- `--plan` liest die GGUF-Metadaten und gibt einmal JSON auf stdout aus, ohne Prompt, KV-Allokation, Worker-Start oder Tensor-Upload. Ein erfolgreicher Plan validiert auch die Vokabularstruktur.
- `host_required_bytes` = vollständige Größe der gemappten Modelldatei + exakter geplanter KV-Nutzspeicher + explizite Hilfspuffer (Engine, Vokabular, Schichttabelle, Decoder, Tokenhistorie und Worker-Verwaltung) + maximaler temporärer Tokenizer-Puffer bei der zulässigen Eingabegröße. Die vollständige Modelldatei bleibt auch bei GPU-Auslagerung eingerechnet. Für die neuen Lite-Limit-APIs ist der Tokenizer-Puffer durch effektiven Kontext × längstes Token in Bytes begrenzt (maximal weiterhin 1 MiB Eingabe). Die Normalisierung kann den Text nicht verkürzen; längere Eingaben können daher nicht in den Kontext passen und werden vor der großen Tokenizer-Allokation mit Fehler 3 abgewiesen. Die ältere unlimitierte API bleibt unverändert.
- Das ist eine Obergrenze für die genannten, explizit modellierten Nutzdaten, **kein** RSS-Messwert und keine komplette Prozess- oder Systemgrenze: Thread-Stacks, Seitengrößen, Heap-/Treiber-Overhead, Bibliotheken, CLI-Eingabepuffer und konkurrierende Anwendungen sind nicht enthalten. Für diese immer zusätzlichen Spielraum lassen.
- `gpu_required_bytes` zählt den Ausgabekopf, sieben Projektionsmatrizen pro effektiv gewählter Schicht und zwei GPU-Aktivierungspuffer. Der KV-Cache bleibt auf der CPU. Bei GPU-Anforderung ohne CUDA-Build ist der Bedarf berechenbar, aber der Plan gibt Fehler 4 und `gpu_status: "not-built"` zurück, niemals einen scheinbaren GPU-Erfolg.
- Der CUDA-Build fragt den aktuellen CUDA-Device, dessen Compute Capability, die Verfügbarkeit des kompilierten Projektionskernels sowie den freien Gerätespeicher ab. `gpu_free_bytes` ist eine Momentaufnahme. Fehlende Laufzeit oder fehlendes Kernel-Image ergeben Fehler 4; zu wenig Gerätebudget bzw. freier VRAM ergibt 6. Auch `available` ist noch kein Test der tatsächlichen Inferenzqualität oder -geschwindigkeit.
- `--gpu-layers auto` wählt den größten passenden Suffix ganzer Modellschichten, einschließlich Ausgabekopf und beider Aktivierungspuffer. Die Nutzdatengrenze ist das Minimum aus explizitem VRAM-Budget (falls angegeben) und aktuell freiem VRAM abzüglich 64 MiB Reserve. Passt keine Schicht, folgt Fehler 6 bei verifiziertem CUDA-Gerät; es gibt keinen stillen CPU-Fallback. Ohne verifiziertes Gerät folgt Fehler 4; ein explizites Budget kann einen rein hypothetischen Suffix im Bericht ergeben, niemals eine Zulassung. Ohne Gerät und Budget bleibt die Auswahl null. Keine GPU-Messung, Beschleunigungs- oder Allokationsgarantie. Feste numerische Anforderungen bleiben unverändert. `K8N_GPU_LAYERS_AUTO` in der C-API gilt nur für die zwei additiven Lite-APIs.
- Ein festes KV-Format muss sowohl das KV- als auch das RAM-Budget erfüllen. Im Auto-Modus wird die erste passende Variante aus full, q8 und q4-window gewählt, einschließlich der gesamten Q4-Rollback-Reserve. Bei Ablehnung beschreibt der Plan, soweit möglich, die kleinste geprüfte Cache-Variante. Der Kontext wird nicht heimlich verkleinert; die Trainingsgrenze gilt weiterhin. Fehler 6 beendet den Start vor KV-Allokation und GPU-Upload.
- Bei normaler Generierung mit explizitem Budget erscheint derselbe Plan zusätzlich auf stderr (vor den bisherigen Statistikzeilen). Ohne neue Optionen bleibt die übliche CLI-Ausgabe unverändert. Ein erfolgreiches Preflight-Ergebnis ist wegen möglicher Änderungen der Speicherbelegung keine Garantie, dass spätere Allokationen gelingen.

Die ABI-1-Erweiterungen [`k8n_plan` und `k8n_open_limited`](../include/k8_engine.h) verlangen bei neuen Strukturen das korrekte `size`-Feld. Limits in der C-Schnittstelle sind Bytes. Bei einer Instanz aus `k8n_open_limited` begrenzt auch `k8n_tokenize` die Tokenzahl auf den effektiven Modellkontext, selbst wenn der Aufrufer einen größeren Ausgabepuffer anbietet. Die alte API `k8n_open` ist unverändert. Der libllama-Wrapper `k8native` meldet für diese beiden neuen APIs explizit Fehler 4, weil externe Allokationen aktuell nicht ausreichend modelliert sind; seine bisherige Ausführung bleibt möglich.

EwokOS/KUDA ist ein möglicher Forschungszweig, kein verfügbarer Turing-PC-Treiber: [Hardware-Matrix](https://github.com/MisaZhu/ewokos.hardwares#platform-support-matrix). Der erste echte CUDA-Hardwaretest muss auf einem unterstützten Gerät wie der RTX 2070 (SM 7.5) mit passendem CUDA-Build die Speicherpläne, gemessenen RAM/VRAM-Spitzen und Tokenparität gegen CPU vergleichen. Keine Übernahme eines fremden Treibers oder Zusage einer bestimmten GPU-Architektur.


## Experimentelle GPU-Ausführung

Mit CUDA 12.8 unter Linux `make k8lite-cuda CUDA_ARCH=sm_75` bauen und z. B. `./k8lite-cuda model.gguf --gpu-layers 2 --tokens 32 "Once upon"` aufrufen. Bei positivem Wert bleiben der Ausgabekopf und die Matrizen der letzten gewählten Schichten auf der GPU. Die Projektionen lesen komprimierte Gewichte direkt. Attention, KV und Normalisierung bleiben auf der CPU. Kopien der Aktivierungen pro Projektion können den Vorteil aufheben. CI prüft die Kompilierung. Messungen und numerische Validierung auf einer RTX 2070 stehen aus.

## Q4 in Lite

~~~sh
./k8lite model.gguf --kv q4 --ctx 4096 --tokens 64 "Once upon a time"
~~~

**Modellgewichte und KV-Cache sind getrennt.** Eine Datei mit Q4_0-Gewichten kann mit vollem KV-Cache laufen. Der Schalter `--kv q4` betrifft die beim Dekodieren erzeugten Schlüssel und Werte. Er konvertiert keine Modelldatei und erweitert die unterstützten Gewichtsformate nicht. In k8native gilt weiterhin die externe Q4_0-Implementierung von libllama.

Lite meldet die tatsächlich aktive Variante in `kv_policy`.

- **q4-window** ist die Lite-Einstellung für `--kv q4`. Die ersten acht und die jüngsten 32 Positionen bleiben in F32. Ab Position 41 wandert pro Schritt eine ältere Zeile ins Archiv. Je 16 Werte belegen dort acht Datenbytes und zwei F16-Werte für Minimum und Schrittweite. Acht zusätzliche Zeilen erlauben das Zurücknehmen von Entwürfen.

  Vor der Ausgabe sichert Lite genau die F32-Zeilen, die bis zum Ausgabelimit aus dem Ring fallen könnten. Dazu nutzt es nur den unbenutzten Teil des bereits reservierten KV-Archivs. Passt die Sicherung hinein, kann die nächste Anfrage bei identischem Präfix bis zum vorletzten Prompttoken auf dem vorhandenen Stand aufsetzen. Das letzte Prompttoken wird erneut ausgewertet. Für eine Verlängerung wird der verbleibende Text neu berechnet. Bei knappem Kontext, einem früheren Abzweig oder nach einem Reset bleibt die vollständige Neuberechnung möglich. Der Speicherplan reserviert dafür keinen zusätzlichen KV-Puffer.
- **q4-raw** ist über `--kv q4-raw` verfügbar. Dieser frühere Modus komprimiert jede Zeile sofort mit einer symmetrischen Skala pro 32 Werten. Die automatische Auswahl verwendet ihn wegen der größeren Abweichung nicht.
- Ohne Speichergrenze bleibt full voreingestellt. Bei knappen Budgets prüft die automatische Auswahl full, Q8 und dann den gesamten hybriden Q4-Cache einschließlich Reserve. Passt keine Variante, bricht der Start mit Code 6 ab. Bis einschließlich 518 reservierte Positionen ist Q8 kleiner als der hybride Modus. Ab 519 Positionen spart Q4 gegenüber Q8 Speicher. Die Auswahl richtet sich nach der reservierten Kapazität.

Für Kontext C, KV-Breite D und L Schichten reserviert der hybride Cache in Bytes
`2 × L × D × (4 × min(C,48) + 0,75 × max(C−40,0))`.
Bei 4.096 Positionen sind das rund 80,3 % weniger als bei F32. Das ist eine Rechnung für KV-Nutzdaten, keine Aussage zum Gesamtverbrauch.

### Prüfung der komprimierten Einträge

[Der Vergleich](../tests/q4_quality.c) verwendet drei Starttexte je Modell. Vollpräzision liefert die gemeinsame Tokenfolge. Alle Varianten sehen nach einer Abweichung weiter dieselbe Eingabe. Gemessen wird, wie oft sie an Position 41 bis 120 das gleiche nächste Token bevorzugen. Diese Messung prüft die Cache-Abweichung innerhalb desselben Modells. Sie bewertet weder die Modellantwort fachlich noch garantiert sie identische frei erzeugte Texte.

| Modell | Q4 bisher | Q4 mit Fenster |
|---|---:|---:|
| stories260K, F32-Gewichte | 106/240 | 230/240 |
| stories15M, Q4_0-Gewichte und Q8_0-Ausgabe | 213/240 | 237/240 |

[Der geprüfte Linux-Lauf](https://github.com/Abbasi26/Kern8/actions/runs/50498825097/job/155817377397) verarbeitete im Speichertest 4.041 Eingabe- und 20 Ausgabetokens mit 1.034.880 Byte KV-Speicher. Die CI verlangt mindestens 95 % Übereinstimmung pro Modell und eine Verbesserung gegenüber dem alten Modus. Beide Modelle besitzen 128 Trainingspositionen. Für den separaten Speichertest wird nur die Kontextangabe einer Testkopie auf 4.096 erweitert. Daraus folgt keine Aussage über die Antwortqualität bei 4.096 Tokens.

## Reproduzierbarer CPU-Vergleich

Lite berechnet die positionsunabhängigen RoPE-Frequenzen einmal beim Öffnen, Sinus und Kosinus einmal pro ausgewerteter Position statt erneut pro Schicht. Die Zahl der transzendenten Funktionsaufrufe sinkt dadurch unabhängig vom KV-Format; die Rechnung und Reihenfolge der Q/K-Rotation bleiben gleich. Der RAM-Plan berücksichtigt die zusätzlichen 6 Byte je Dimension eines Attention-Heads. Der Linux-Test `python3 tests/rope_calls.py tiny.gguf` zählt die tatsächlichen mathematischen Funktionsaufrufe am CLI-Einstieg und prüft gleichzeitig die 20 Referenz-Token-IDs. Daraus allein folgt keine garantierte Beschleunigung auf großen Modellen oder GPUs.

[Messlauf mit stories260K](https://github.com/Abbasi26/Kern8/actions/runs/50488407697/job/155785472537) auf einem GitHub-Linux-Runner. Ein Thread, ein Warmlauf, anschließend Median aus 15 Generierungen mit geleertem Kontext bei geladenem Modell. Prompt „Once upon a time“, 20 Tokens einschließlich Ausgabe der IDs. Lite brauchte 953 µs, libllama 1.822 µs. Die Lite-Datei belegte 56.000 Byte auf dem Datenträger. Die Messung gilt nur für dieses winzige Modell und diesen Lauf. Sie erfasst weder Prozess-RAM noch Energie oder Geschwindigkeit auf großen Modellen.

| Lite KV bei 128 Positionen | Bytes | Identische Folgen gegenüber voller Präzision |
|---|---:|---:|
| F32 | 163.840 | 5/5 |
| Q8 | 43.520 | 4/5 |
| Q4 bisher (q4-raw) | 23.040 | 0/5 |
| Q4 mit Fenster (neuer Lauf) | 82.560 | 5/5 |

Die fünf kurzen Testfälle enthalten eine Wiederholung und bleiben innerhalb des exakten Fensters. Identische IDs sind ein Regressionstest. Für fachliche Qualität sind eigene Aufgaben erforderlich. Reproduktion mit `python3 tests/decoder.py k8lite k8native` im Projektordner mit tiny.gguf und den oben gesetzten Pfaden. Python wird nur für die Tests benötigt.
