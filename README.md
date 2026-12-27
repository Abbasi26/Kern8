# Kern8 · Lokale LLM-Inferenz in C17

[![Tests](https://github.com/Abbasi26/Kern8/actions/workflows/test.yml/badge.svg)](https://github.com/Abbasi26/Kern8/actions/workflows/test.yml)

[Modelltests für 8 GB RAM und VRAM, Colibrì und Windows-Anleitung](docs/ENGINE-LAB.md) · [Testskript](scripts/engine_lab.py)

[Kern8 OS: offline bootfähige CPU-Preview](docs/OS.md) · [Kern8 Native: Speicherplanung und Budgetkontrolle](docs/NATIVE.md#speicherplan-vor-dem-start-kern8-native--lite)

**[Kern8 Home starten](docs/HOME.md)** · Native C17-Arbeitsbereiche mit Notizen, Aufgaben, Quellensuche und lokaler Lite-Inferenz. [Dauerhafter Speicher und Snapshot-Rettung](docs/HOME.md#dauerhafter-arbeitsbereich-im-gast) sind optional. [OS-Build und Tests](https://github.com/Abbasi26/Kern8/actions/workflows/os.yml)

## Direkt ohne Modellserver

[Selbsttest im entpackten Paket](docs/NATIVE.md#selbsttest-im-entpackten-paket) · **[Anleitung, Pakete und Messungen](docs/NATIVE.md)** · [Builds für Windows und Linux](https://github.com/Abbasi26/Kern8/actions/workflows/native.yml?query=branch%3Amain+is%3Asuccess)

- **k8lite** führt klassische dichte LLaMA-Modelle mit SentencePiece in eigenem C17-Code aus. Die Windows-EXE braucht nur eine kompatible GGUF-Datei. Unter Linux genügt `make k8lite`.
- [**TinyLlama 1.1B mit Q4_K_M**](docs/NATIVE.md#tinyllama-11b-mit-q4_k_m) läuft auf Windows und Linux direkt in Lite. Der Decoder verarbeitet Q4_K und Q6_K parallel aus der Modelldatei.
- [**Q4-Cache in Lite**](docs/NATIVE.md#q4-in-lite) schützt den Anfang und die jüngsten Tokens vor Quantisierung. Mit `--kv q4` aktivieren. Der bisherige Modus bleibt über `--kv q4-raw` vergleichbar.
- **k8native** bindet llama.cpp direkt ein und deckt weitere GGUF-Varianten ab. Beide Varianten bieten eine [C-Schnittstelle](include/k8_engine.h), Streaming, Präfixwiederverwendung und ein wählbares KV-Budget.
- **Kern8 Live 0.4** bietet die Oberfläche, Warteschlange für mehrere lokale Anwendungen und MCP über einen separaten Modellserver.

## Kern8 Live

Kern8 nimmt interaktive Fragen und Hintergrundaufträge gleichzeitig an. Der C17-Kern plant die nächsten Aufrufe, verarbeitet den Tokenstream von llama.cpp und korrigiert seine Laufzeitschätzung nach jeder Antwort. Eine lokale Weboberfläche, ein Kommandozeilenprogramm, eine HTTP-API und ein MCP-Adapter nutzen dieselbe Warteschlange.

Mit `--workers 4 --routing cache_aware` berücksichtigt die [Slot-Zuordnung](docs/LIVE.md#slot-routing) gemeinsame Prompt-Präfixe und die Last pro Slot. Standard ist `off`. [Vergleich der drei Routing-Verfahren ohne Modell](results/ROUTING.md).

**Für einen Rechner und einen vertrauenswürdigen Benutzer.** Das Modell bleibt in einem lokalen llama-server geladen. Zum Start gehören ein eigener llama-server, ein passendes GGUF-Modell und Python 3.10 oder neuer. Der Python-Dienst verwendet nur die Standardbibliothek. Die native Bibliothek braucht libcurl und cJSON. Kein Modell-Download beim Start.

## Windows x64

1. Im [aktuellen erfolgreichen Lauf auf main](https://github.com/Abbasi26/Kern8/actions/workflows/test.yml?query=branch%3Amain+is%3Asuccess) unter Artifacts das Paket **Kern8-Windows-x64** laden und entpacken. GitHub verlangt für Artefakte eine Anmeldung und begrenzt die Aufbewahrung. Alternativ aus dem Quellcode bauen.
2. [llama.cpp](https://github.com/ggml-org/llama.cpp/releases/tag/b13491) mit den zugehörigen DLLs separat entpacken und ein lokales Modell bereitstellen. Für den ersten Versuch auf 8 GB bietet sich Qwen3-4B Q4_K_M an. Die konkrete GPU-Belegung hängt vom Backend und den übrigen Programmen ab.
3. Im Kern8-Ordner in PowerShell starten. Die Pfade an die eigene Installation anpassen. Das Startskript erstellt bei Bedarf ein temporäres Token und zeigt es im Terminal an.

~~~powershell
.\Start-Kern8.ps1 -Server C:\LLM\llama-server.exe -Model C:\LLM\Qwen3-4B-Q4_K_M.gguf -MonitorGpu 0
~~~

[Lokale Oberfläche öffnen](http://127.0.0.1:8787/) und das Token eingeben. Es bleibt im Speicher des Tabs. Ein Neustart des Tabs löscht die lokale Ansicht. Mit Strg+C den Dienst und den von ihm gestarteten Server beenden.

Falls die Skriptausführung eingeschränkt ist, lässt sich die CLI direkt verwenden. Die Anzeige des Tokens nur in einem privaten Terminal vornehmen.

~~~powershell
$env:KERN8_TOKEN = python -m kern8 key
Write-Output $env:KERN8_TOKEN
python -m kern8 serve --server C:\LLM\llama-server.exe --model C:\LLM\Qwen3-4B-Q4_K_M.gguf --monitor-gpu 0
~~~

Für den Quellbau in der x64 Native Tools Command Prompt von Visual Studio nach der Initialisierung VCPKG_ROOT auf eine klassische vcpkg-Installation setzen.

~~~bat
set "VCPKG_ROOT=C:\vcpkg"
"%VCPKG_ROOT%\vcpkg.exe" install curl:x64-windows cjson:x64-windows
set "PATH=%VCPKG_ROOT%\installed\x64-windows\bin;%PATH%"
build.cmd local
python tests\check.py
python tests\service.py
python tests\agents.py
~~~

## Linux x86-64

~~~sh
sudo apt-get install build-essential python3 libcurl4-openssl-dev libcjson-dev
make test integration
export KERN8_TOKEN="$(python3 -m kern8 key)"
printf '%s\n' "$KERN8_TOKEN"
python3 -m kern8 serve --server ./llama-server --model ./model.gguf
~~~

Für reinen CPU-Betrieb beim verwalteten Start --cpu ergänzen. Ein bereits laufender dedizierter Server ist ebenfalls möglich. In diesem Fall nur `python -m kern8 serve --backend 8080` starten. Ein externer Server bleibt beim Beenden erhalten. Die Zugangsdaten für die Kern8-API gelten ausschließlich für Port 8787.

## Direkt arbeiten

Im Clientterminal muss KERN8_TOKEN denselben Wert wie beim Dienst haben. Für ein abweichendes Frontend steht --port vor dem Unterbefehl.

~~~sh
python -m kern8 status
python -m kern8 ask "Erkläre die drei wichtigsten Zeilen dieses Logs." --tokens 256
python -m kern8 submit "Prüfe die folgende Zusammenfassung." --due-ms 5000 --weight 10
python -m kern8 get JOB-ID
python -m kern8 cancel JOB-ID
~~~

Für sensible Texte besser die Oberfläche oder die Standardeingabe mit `python -m kern8 ask -` verwenden. Kommandozeilenargumente können in der Shell-Historie stehen.

| Schnittstelle | Verwendung |
|---|---|
| Weboberfläche | Aufträge einreichen, Tokenbudget und Frist setzen, Zwischenstände lesen, abbrechen und Slotbelegung beobachten |
| HTTP | [Asynchrone Aufträge und Chat-Completions mit SSE](docs/LIVE.md) |
| Agenten | [MCP über stdio, verzweigte Dialoge und quellengeprüfte Zeilenauswahl](docs/AGENTS-LIVE.md) |
| Parallele Agenten | [Briefing, Sitzungsfilter und optionale lokale Historie](docs/AGENT-HOST.md) |
| Dedizierter Knoten | [Headless-Linux-Rechner mit systemd, Watchdog und optional nur im Tailnet](docs/NODE.md) |
| C17 | [Native ABI](include/k8_live.h) und [ausführbares Beispiel](tests/test_live.c) |
| Bestehender Stapelmodus | [k8local, k8probe, k8demo und Messskript](BATCH.md) |
| Speicherplanung | [Kaltstartrechner](PLANER.md) und [Simulation im Browser](Kern8-Labor.html) |

## Was die Tests zeigen

GitHub Actions baut den C-Code unter Windows und Linux. Die Inferenzprüfung nutzt eine kleine echte GGUF-Datei auf der CPU. Sie prüft Transport, Streaming, Abbruch, MCP und Prozessverwaltung. Die lokale Oberfläche wird bei 390 und 1.260 Pixel Breite getestet. [Tests und Messgrenzen](results/LIVE.md).

Eine echte RTX 2070, die fachliche Qualität des eigenen Modells und Vorteile unter produktiver Last sind separat zu messen. Der Scheduler beschleunigt keine einzelne Matrixmultiplikation. Die Projektversion bezeichnet den Quellstand. Ein externer Sicherheits- oder Produktionsnachweis steht aus.
