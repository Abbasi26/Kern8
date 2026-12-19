# Live-Tests und Messgrenzen

[GitHub Actions](https://github.com/Abbasi26/Kern8/actions/workflows/test.yml) zeigt den Status pro Commit. Für eine Bewertung immer den geprüften SHA angeben.

| Prüfung | Abdeckung |
|---|---|
| make test integration | C17, Speichergrenzen, robuste Optimierung, 360 Referenzvergleiche, 13 Stapel- und HTTP-Fälle, CUDA-Mock und Diensttests |
| Windows x64 | MSVC, vcpkg, Bibliotheksimport, HTTP- und MCP-Tests, Paketprüfung |
| tests/service.py | Ein oder zwei Slots, Überlast, priorisierte Ankunft, Fehler, Abbruch, UTF-8-Streaming, Status, Fristen, Ablauf und simulierte Speicherknappheit |
| tests/ui.py | Anmeldung, Absenden, Antwort, Ausblenden und Abmelden mit Chromium auf 390 und 1.260 Pixel Breite |
| tests/managed.py | Start und Beenden eines eigenen llama-server mit kleinem CPU-Modell und gestreamter CLI-Ausgabe |
| tests/agents.py | Gemeinsamer Verlauf, Belegvergleich, konkurrierende Kandidaten, MCP-Protokoll sowie simulierte Energie- und VRAM-Werte |

Der CI-Lauf für echte Inferenz verwendet [llama.cpp b13491](https://github.com/ggml-org/llama.cpp/releases/tag/b13491) und [stories260K.gguf](https://huggingface.co/ggml-org/models-moved/blob/7ae2acaf51ef0706af00804d8fdd6ae9e70829ae/tinyllamas/stories260K.gguf). Die SHA256-Werte stehen im Workflow. Der Test prüft die Anbindung. Er misst weder Antwortqualität noch die Leistung einer RTX 2070.

## Eigenes Gerät messen

Einen möglichst unbelasteten Rechner verwenden. Modellrevision, Quantisierung, Treiber, llama.cpp-Build, Slotzahl und Gesamt-Kontext protokollieren. Zunächst mit 4B und einem Slot beginnen. Für die optionale Messung der gesamten NVIDIA-Karte den Dienst mit --monitor-gpu 0 starten.

~~~sh
python -m kern8 serve --server ./llama-server --model ./model.gguf --workers 1 --policy robust --monitor-gpu 0
~~~

Im zweiten Terminal mit demselben KERN8_TOKEN starten.

~~~sh
python scripts/live_benchmark.py --batch examples/office.json --rounds 5 > robust.jsonl
~~~

Jeder Lauf enthält Start- und Endstand der GPU-Zähler, Zeit bis zur ersten Textausgabe, Dauer, technische Vollständigkeit, exakten Antwortvergleich und gewichtete korrekte Fristpunkte. Die Datei enthält keine Eingabe- oder Antworttexte. Über at_ms pro Auftrag lässt sich eine spätere Ankunft in Millisekunden simulieren. Der Client übermittelt die Aufträge der Reihe nach und protokolliert die tatsächliche Absendung. Das Ergebnis muss in der Aufbewahrungszeit abgeholt werden.

Für fifo, prefix, edf_prefix, optimal und robust die gleiche Folge wiederholen. Kaltstart und warme Folgeaufrufe getrennt auswerten. Dasselbe Modell mit dem direkten llama-server als zusätzlicher Referenz testen. Vergleichbare Gesamtbudgets verwenden. Geringe Abstände, unterschiedliche Antwortlängen oder eine Handvoll Testfälle rechtfertigen keine allgemeine Leistungsbehauptung. Die alte Stapelsimulation und TESTS.md dokumentieren den früheren Stand.
