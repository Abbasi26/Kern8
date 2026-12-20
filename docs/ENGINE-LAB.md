# Kern8 auf 8 GiB VRAM und 8 GiB RAM testen

Das [Testprogramm](../scripts/engine_lab.py) läuft ab Python 3.10 mit der Standardbibliothek im Repository oder entpackten Live-Paket. Es schickt ausschließlich fest eingebaute Testfragen an 127.0.0.1. Die generierten Antworten werden nie als Code ausgeführt. Nur der Unterbefehl `download` lädt ein Modell herunter. Er braucht lokalen Platz, ein Dateisystem mit Hardlinks (z. B. NTFS) und einen freien Zieldateinamen. Die SHA-256-Prüfung erfolgt vor der Freigabe. Mit `--dir` lässt sich ein anderes Ziel wählen.

| Schlüssel und Datei | Einsatz |
|---|---|
| [tiny](https://huggingface.co/TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF/blob/main/tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf) | TinyLlama 1.1B für den eigenen C17-Decoder. Zwei Rohtexte, jeweils acht bekannte IDs bei F32- und Q4-Cache. |
| [qwen](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/blob/main/qwen2.5-1.5b-instruct-q4_k_m.gguf) | Qwen2.5 1.5B Instruct als kleiner Live-Vergleich. |
| [nanbeige](https://huggingface.co/Nanbeige/Nanbeige4.3-3B-GGUF/blob/main/Nanbeige4.3-3B-Q4_K_M.gguf) | Nanbeige4.3 3B mit eigenem Architekturtyp. Erfordert Unterstützung im llama-server. |
| [olmoe](https://huggingface.co/bartowski/OLMoE-1B-7B-0924-Instruct-GGUF/blob/main/OLMoE-1B-7B-0924-Instruct-Q4_K_M.gguf) | OLMoE 1B-7B Instruct 0924 als separater MoE-Test mit Colibrì. |
| [lfm](https://huggingface.co/LiquidAI/LFM3-VL-2B-GGUF/blob/main/LFM3-VL-2B-Q4_K_M.gguf) | LFM3-VL-2B für Colibrì, hier nur Text. Prüft den API-Zugriff, kein MoE-Benchmark. |

Die Lizenz des jeweiligen Modells vor dem Einsatz prüfen. Q4_K_M benennt die Gewichtsquantisierung. Daraus folgen weder Architekturkompatibilität noch die Präzision des KV-Caches.

## Live unter Windows

Nur einen Modellserver gleichzeitig betreiben. Im ersten PowerShell-Fenster aus dem Live-Ordner starten. Modell und Pfad zum entpackten [llama-server b13491](https://github.com/ggml-org/llama.cpp/releases/tag/b13491) anpassen. Für den ersten Lauf den CUDA-Build mit passender Treiberunterstützung verwenden, für den zweiten den Vulkan-Build. Jeweils im Serverprotokoll prüfen, welches Gerät tatsächlich wie viele Schichten übernimmt.

~~~powershell
python scripts/engine_lab.py list
python scripts/engine_lab.py download --key qwen
.\Start-Kern8.ps1 -Server C:\LLM\llama-server.exe -Model .\models\qwen2.5-1.5b-instruct-q4_k_m.gguf -Workers 1 -Context 2048 -MonitorGpu 0
~~~

Im zweiten Fenster denselben Ordner öffnen. Das temporäre Token aus dem ersten Fenster am verdeckten Prompt eingeben. Nur Live erhält dieses Token.

~~~powershell
$env:KERN8_TOKEN = [Net.NetworkCredential]::new('', (Read-Host 'Kern8 Token' -AsSecureString)).Password
python scripts/engine_lab.py live --gpu 0 --long --repeat 2 --answers | Set-Content -Encoding UTF8 live.json
python scripts/engine_lab.py live --gpu 0 --no-stream --long | Set-Content -Encoding UTF8 usage.json
python scripts/engine_lab.py llama --port 8080 --long --answers | Set-Content -Encoding UTF8 direct.json
Remove-Item Env:KERN8_TOKEN
~~~

Der direkte Aufruf umgeht die Warteschlange. Währenddessen keine anderen Anfragen senden. Zwischen Vergleichen den Server neu starten, je Variante eigene Ergebnisdateien verwenden. Für Nanbeige `download --key nanbeige` und `-Model .\models\Nanbeige4.3-3B-Q4_K_M.gguf` verwenden. Bei genügend Reserve 4096 statt 2048 testen. Ein Worker, 768 MiB VRAM-Zielreserve und deaktivierter zusätzlicher RAM-Promptcache sind die verwalteten Standardwerte. Das ist keine Garantie gegen Paging. Bei RAM-Druck zuerst Kontext oder Modell reduzieren.

## Colibrì separat auf Windows

Das [Windows-x86_64-Archiv v2.4.0](https://github.com/JustVugg/colibri/releases/tag/v2.4.0) entpacken. Auf Turing zuerst Vulkan testen. Das vorgefertigte [Windows-CUDA-Paket](https://github.com/JustVugg/colibri/blob/main/docs/windows.md) setzt Compute Capability 8.0 voraus. Der GPU-Monitor beobachtet die Karte, er wählt kein Backend.

~~~powershell
python scripts/engine_lab.py download --key lfm
$coli = 'C:\LLM\colibri\coli.cmd'
$gguf = (Resolve-Path .\models\LFM3-VL-2B-Q4_K_M.gguf).Path
& $coli import $gguf
$dir = [IO.Path]::ChangeExtension($gguf, 'colibri')
& $coli info --model $dir
& $coli plan --model $dir
& $coli doctor --model $dir
$env:COLI_PREFIX_STORE = '0'
& $coli serve --model $dir --ctx 2048
~~~

Den von import gemeldeten Ordner prüfen, die GGUF-Datei behalten. Nach dem Start im zweiten Fenster:

~~~powershell
python scripts/engine_lab.py colibri --gpu 0 --long --answers
python scripts/engine_lab.py colibri --gpu 0 --no-stream
~~~

Der Test liest die Modell-ID über GET /v1/models und verwendet POST /v1/chat/completions. Bei mehreren IDs `--model ID` angeben. Der [Live-Backendcode](../src/backend.c) benötigt zusätzlich /props, /apply-template, /tokenize und /completion mit Slotsteuerung. Colibrì läuft über den Testclient separat. Eine Integration in die Warteschlange muss Tokenzählung, Kontextgrenzen und Abbruch je Backend behandeln. Geschätzte Tokenmengen dürfen keine exakten Slotwerte vortäuschen.

## Lite

Die separate [Lite-EXE](NATIVE.md) neben dem Skriptordner im Arbeitsverzeichnis ablegen oder über `--exe` angeben.

~~~powershell
python scripts/engine_lab.py download --key tiny
python scripts/engine_lab.py lite --gguf .\models\tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf
~~~

Die kurzen Lite-Aufgaben bleiben im exakten Fenster. Für ältere komprimierte Positionen gibt es den [Langtest](../.github/workflows/scale.yml).

## Auswertung

Der Chat-Test verlangt exakte Antworten für Multiplikation, Fehlerrechner, JSON-Typen, PowerShell-Ausgabe, fehlende Belege und Gesprächsverlauf. `--long` ergänzt die Suche nach einer Ticketnummer. Die Wertung ist bewusst streng. Erklärungen neben einer geforderten Zahl oder Markdown um JSON zählen als Fehler. Mit `--answers` lassen sich Fehlbewertungen untersuchen. Ohne diese Option bleibt der Antworttext aus dem Bericht. Ein Abbruch am Tokenlimit zählt als verfehlte Aufgabe. Exitcode 0 bedeutet abgeschlossene Messung, 1 einen Laufzeitfehler und 2 ungültige Argumente oder Abweichungen bei Lite bzw. mit `--strict`.

- first_text_ms misst die Zeit bis zum ersten sichtbaren Text im Stream. Bei ausgelagertem Reasoning kann zuvor schon gerechnet worden sein.
- end_to_end_tps verwendet gemeldete Ausgabetokens geteilt durch die gesamte Anfragezeit inklusive Prompt. Fehlende Nutzungsdaten ergeben null. Dafür einen separaten Lauf mit --no-stream verwenden. Das ist keine reine Decode-Rate.
- min_available_ram_mib erfasst die kleinste beobachtete verfügbare Systemspeichermenge. GPU-Werte stammen aus nvidia-smi für die ganze Karte. Die Abtastung kann Spitzen verpassen. Serverstart, Prozessspitzen, Datei- und Netzwerkzugriffe werden nicht erfasst.
- Vergleichbare Messungen brauchen denselben Modellhash, Kontext, Build, Backend, Prompt und Tokenrahmen. GPU-Messwerte erst nach Prüfung des Offload-Protokolls dem Gerät zuordnen. Der [Workflow](../.github/workflows/lab.yml) führt CPU-Vergleiche mit eigenen Modell-Downloads durch.
