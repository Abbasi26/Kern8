# Kern8 direkt ausführen

Im [grünen Lauf auf main](https://github.com/Abbasi26/Kern8/actions/workflows/native.yml?query=branch%3Amain+is%3Asuccess) unter Artifacts **Kern8-Lite-Windows-x64** oder **Kern8-Linux-x64** herunterladen. GitHub verlangt dafür eine Anmeldung und begrenzt die Verfügbarkeit. Die Pakete enthalten keine Gewichte. Nur vertrauenswürdige Modelle und Bibliotheken laden.

## Schneller Funktionstest unter Windows x64

PowerShell im entpackten Ordner öffnen. Das kleine englische Testmodell eignet sich für Funktionsprüfungen. Für einen Chatassistenten ist es zu klein.

~~~powershell
$url = 'https://huggingface.co/ggml-org/models-moved/resolve/7ae2acaf51ef0706af00804d8fdd6ae9e70829ae/tinyllamas/stories260K.gguf'
Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile tiny.gguf
if ((Get-FileHash tiny.gguf).Hash -ne '047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b') { throw 'Falsche Modelldatei' }
.\k8lite.exe tiny.gguf --tokens 20 "Once upon a time" "Once upon a time"
~~~

Der zweite Aufruf im selben Prozess verwendet vier der fünf Eingabetokens wieder. Die Fortsetzung beginnt im Referenzlauf mit „, there was a little girl named Lily“. Zum Selbstbau in einer Visual Studio x64 Native Tools Command Prompt `build-lite.cmd` ausführen. Die EXE ist eigenständig. Die DLL dient zur Einbettung.

## Linux x86-64

~~~sh
make k8lite libk8lite.so
./k8lite tiny.gguf --tokens 20 "Once upon a time"
./k8lite tiny.gguf --tokens 20 --kv q8 --ids "Once upon a time"
~~~

Nach dem Entpacken des GitHub-Artefakts bei Bedarf `chmod +x k8lite k8native` ausführen. Für den Bau aus den Quellen genügt für Lite ein C17-Compiler mit libm und make.

### Welcher Decoder passt?

| Merkmal | k8lite | k8native |
|---|---|---|
| Laufzeit | Eigener C17-Decoder, ein CPU-Thread, AVX2 für F32 bei GCC/x86-64 mit Fallback | Direkt gelinktes libllama, getestet mit [b13491](https://github.com/ggml-org/llama.cpp/releases/tag/b13491) unter Linux |
| Modell | GGUF v3, klassische dichte LLaMA mit standardmäßiger RoPE, RMSNorm, GQA und SwiGLU, SentencePiece mit BOS und Byte-Fallback | Decoder mit gleich breiten K/V-Köpfen und regulärem KV-Cache, ohne rekurrente oder hybride Netze |
| Matrizen | F32, F16, Q8_0, Q4_0, Normgewichte F32 | Vom jeweiligen llama.cpp-Build unterstützt |
| Eingabe | Rohe Textfortsetzung | Rohtext, einzelne Nutzernachricht mit Modellvorlage über --chat oder explizit --chatml |
| GPU | Optionaler eigener CUDA-Build | Passendes GPU-Backend von llama.cpp erforderlich |

Q4_K_M und Qwen sind kein Einsatzgebiet für Lite. Dafür zuerst k8native mit passender llama.cpp-Version oder [Live](LIVE.md) prüfen. Lite implementiert einen begrenzten Satz an Metadaten und Tokenizer-Regeln. Bei neuen Modellen Token und Ausgabe gegen eine Referenz prüfen. Während des Betriebs die gemappte Datei unverändert lassen.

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
- Greedy-Decoding. Bei einem gemeinsamen Präfix bleiben die passenden KV-Zeilen erhalten. Das letzte Prompttoken wird für die Vorhersage erneut ausgewertet. --ctx ist auf den Trainingskontext und 131072 begrenzt. Eingabe und Ausgabelimit zusammen müssen kleiner sein.
- --kv full ist der Normalfall ohne Budget, F32 bei Lite und F16 bei libllama. --kv-mib N wählt mit --kv auto die höchste passende Präzision aus full, q8 und q4. Ein festes Format erzwingt diese Wahl oder gibt Fehler 6 zurück. Quantisierte Zeilen benötigen 32er-Blöcke. Der Betrag umfasst nur KV-Nutzdaten, bei libllama eine Schätzung mit Padding. Modell, Arbeitsbereiche und tatsächliche GPU-Belegung kommen hinzu. Bei Qualitätseinbußen zuerst den Kontext verkleinern.
- --draft 1 bis 8 sucht lokale Wiederholungen und verifiziert Vorschläge per Modell. Drei Fehlschläge hintereinander stoppen die Suche. Lite wertet die Gruppe seriell aus. Bei libllama können Batch-Rundungen Entscheidungen beeinflussen. --tune vergleicht auf dem ersten Prompt nach einem Warmlauf je zwei Versuche mit und ohne vier Vorschläge für höchstens 32 Tokens. Nur bei identischen IDs und über 5 Prozent Zeitgewinn bleibt die Vorschau aktiv. Standard ist aus.
- [C-API](../include/k8_engine.h) und [Beispiel](../tests/test_decoder.c). Größe der Konfiguration und Statistik setzen. Callbacks dürfen die Instanz nicht erneut aufrufen. UTF-8 kann über mehrere Stücke verteilt sein. Abbruch über Callback verwirft den Kontext. Fehlercodes 1 bis 6 stehen für Parameter, Modell, Kontext, Backend, Abbruch und KV-Budget. Beide Bibliotheken exportieren dieselben Symbole, daher pro Anwendung eine auswählen.

## Experimentelle GPU-Ausführung

Mit CUDA 12.8 unter Linux `make k8lite-cuda CUDA_ARCH=sm_75` bauen und z. B. `./k8lite-cuda model.gguf --gpu-layers 2 --tokens 32 "Once upon"` aufrufen. Bei positivem Wert bleiben der Ausgabekopf und die Matrizen der letzten gewählten Schichten auf der GPU. Die Projektionen lesen komprimierte Gewichte direkt. Attention, KV und Normalisierung bleiben auf der CPU. Kopien der Aktivierungen pro Projektion können den Vorteil aufheben. CI prüft die Kompilierung. Messungen und numerische Validierung auf einer RTX 2070 stehen aus.

## Reproduzierbarer CPU-Vergleich

[Messlauf mit stories260K](https://github.com/Abbasi26/Kern8/actions/runs/50488407697/job/155785472537) auf einem GitHub-Linux-Runner. Ein Thread, ein Warmlauf, anschließend Median aus 15 Generierungen mit geleertem Kontext bei geladenem Modell. Prompt „Once upon a time“, 20 Tokens einschließlich Ausgabe der IDs. Lite brauchte 953 µs, libllama 1.822 µs. Die Lite-Datei belegte 56.000 Byte auf dem Datenträger. Die Messung gilt nur für dieses winzige Modell und diesen Lauf. Sie erfasst weder Prozess-RAM noch Energie oder Geschwindigkeit auf großen Modellen.

| Lite KV bei 128 Positionen | Bytes | Identische Folgen gegenüber voller Präzision |
|---|---:|---:|
| F32 | 163.840 | 5/5 |
| Q8 | 43.520 | 4/5 |
| Q4 | 23.040 | 0/5 |

Die fünf Testfälle enthalten eine Wiederholung. Identische IDs sind ein Regressionstest. Für fachliche Qualität sind eigene Aufgaben erforderlich. Reproduktion mit `python3 tests/decoder.py k8lite k8native` im Projektordner mit tiny.gguf und den oben gesetzten Pfaden. Python wird nur für die Tests benötigt.
