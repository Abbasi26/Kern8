# Kern8 Live · Betrieb und API

## Verhalten

Der Dienst akzeptiert standardmäßig 32 offene Aufträge, konfigurierbar mit --capacity von 1 bis 64. Bis zu zwei Vorbereitungsthreads erzeugen die Chatvorlage und Token-IDs. Eine fertige Anfrage kann vor einer noch in Vorbereitung befindlichen ausgeführt werden. Der Server meldet über /props den Kontext pro Slot. Kern8 begrenzt ihn auf 32.768 und reserviert ein zusätzliches Token. Eine Überschreitung führt zu context_limit.

Bei jedem freien Slot entscheidet k8_choose neu. In optimal und robust werden bis zu acht bereite Anfragen abwechselnd nach Frist, Gewicht, gemeinsamem Tokenanfang und Alter ausgewählt. Die Suche bewertet dieses Fenster exakt unter den momentanen Annahmen. Die letzte Eingabe des Slots dient als Ausgangspunkt. Die Gesamtplanung über mehrere Slots ist heuristisch. fifo, prefix und edf_prefix stehen zum Vergleich bereit. Mit --max-wait 30000 wird beim nächsten freien Slot ein mindestens 30 Sekunden wartender ältester Auftrag vorgezogen. Null deaktiviert diese Regel.

Die Frist beginnt vor dem Lesen des HTTP-Bodys. Sie beeinflusst die Auswahl, beendet aber keine laufende Antwort. Bei einem Slot muss eine neu eintreffende Anfrage auf dessen Freigabe warten. Abbruch beendet die lokale Übertragung. Die tatsächliche Freigabe im Backend kann später erfolgen. Es gibt keine automatische Wiederholung. Bei Fehlern verwirft Kern8 die Präfixannahme für diesen Slot.

Pro Slot beginnen die Schätzungen mit 250 Eingabe- und 20 Ausgabetokens/s, 50 ms Aufschlag sowie 80 Prozent Präfixnutzung. Über --prefill, --decode, --overhead und --reuse überschreibbar. Hinreichend große Zeitmessungen gehen mit 25 Prozent Gewicht in die Raten ein. Bei mindestens 32 gemeinsamen Tokens geht die beobachtete Wiederverwendung mit 50 Prozent Gewicht ein. Fehlende Telemetrie senkt dann die Annahme. Kalibrierung, Verlauf und Tokens verbleiben im Prozessspeicher. Nur mit --history-db schreibt Kern8 Anfragen und Antworten in eine lokale SQLite-Datei, siehe [Briefing, Sessions und Historie](AGENT-HOST.md).

## Slot-Routing

Mit `python -m kern8 serve --backend 8080 --workers 4 --routing cache_aware` einen lokalen Server mit mindestens vier Slots nutzen. Die Zuordnung erfolgt nach der Tokenisierung. Innerhalb des Slots wählt weiterhin `k8_choose` gemäß `--policy`.

| `--routing` | Zuordnung |
|---|---|
| `off` (Standard) | Jeder freie Slot sieht alle bereiten Aufträge. |
| `round_robin` | Reihum in der Reihenfolge der abgeschlossenen Vorbereitung. |
| `cache_only` | Längstes gespeichertes Präfix, bei Gleichstand geringste Last, dann kleinster Slot-Index. |
| `cache_aware` | Dieselbe Auswahl unter Slots, deren Last vor der Zuweisung höchstens um `--routing-slack` über dem Minimum liegt. |

Die Last zählt laufende und zugeordnete wartende Aufträge. `--routing-slack 1` (0–64) erlaubt bei einem freien Slot noch einen Auftrag auf einem Slot mit Last 1. Bei Last 2 scheidet dieser aus. Mit 0 kommen nur Slots mit minimaler Last infrage. Auch bei voller Belegung bleibt der am wenigsten belastete Slot wählbar.

Pro Slot speichert der Dienst nach erfolgreicher Generierung Fingerabdrücke vollständiger Präfixe in Schritten von `--routing-block-size 16` Tokens. `--routing-blocks 256` begrenzt die Anzahl pro Slot (beide Optionen 1–32768). Bei Platzmangel entfallen die am längsten ungenutzten Blöcke zuerst. Ohne Token-IDs dienen Rollen und Text in UTF-8 als Ersatz. Der Index schätzt die Wiederverwendung. Die tatsächliche Belegung des KV-Caches kann abweichen. Bei aktivem Routing meldet `/v1/status` die Methode und je Slot `online`, `load` und `cached_blocks`.

Bei Fehler oder Abbruch einer laufenden Anfrage verwirft der Slot seine Präfixannahmen. Andere verfügbare Slots übernehmen wartende Aufträge. Fällt der letzte Worker aus, enden offene Anfragen mit einem Fehler. Die Altersgrenze `--max-wait` gilt slotübergreifend und kann eine Zuordnung aufheben.

Die [Simulation](../results/ROUTING.md) läuft mit `python3 scripts/routing_benchmark.py` ohne Modell oder GPU. Bei Seed 2070 erreicht `cache_aware` 90,60 % Wiederverwendung gegenüber 92,08 % mit `cache_only`. Der größte Auftragsanteil pro Slot sinkt von 70,12 % auf 27,69 %. Der Vorteil hängt davon ab, auf wie vielen Slots das häufige Präfix bereits vorliegt. Mit `--seed 2065` fällt der Anteil nur von 28,56 % auf 27,98 %.

## Gerätespeicher

Beim verwalteten Start ruft Kern8 llama-server mit einem lokalen GGUF, --offline, festem Gesamtkontext, getrennten Slots und --fit on auf. Der Backendparameter --fit-target erhält den Wert von --reserve in MiB. llama.cpp bestimmt die Platzierung der Gewichte. --context 4096 --workers 2 fordert zusammen 8.192 Tokens an. Zunächst mit einem Slot testen. Ein zweiter Slot erhöht den möglichen Speicherbedarf. Den RAM-Promptcache kann --cache-ram in MiB aktivieren. Dann ist die letzte Eingabe nur ein Näherungswert für die tatsächliche Wiederverwendung.

Optional liest --monitor-gpu 0 ungefähr sekündlich nvidia-smi für den angegebenen physischen Index. Dies wählt die GPU im Backend nicht aus. Bei weniger freiem Speicher als --reserve (Standard 768 MiB) starten weitere Aufträge erst, wenn alle aktuellen Aufträge beendet sind. Bereits reservierte KV-Puffer bleiben bestehen. Die Funktion begrenzt gleichzeitige Arbeit und kann eine Speicherüberlastung nicht ausschließen. Bei fehlenden oder veralteten Messdaten gilt die konfigurierte Parallelität. Der Status meldet available=false. Die Überwachung erfasst die ganze Karte inklusive fremder Anwendungen. Spitzen zwischen Messpunkten können fehlen. Joule sind über gültige Leistungspaare geschätzt. energy_seconds zeigt die abgedeckte Zeit.

## HTTP

Alle API-Routen erwarten Authorization mit Bearer und KERN8_TOKEN. Standardmäßig nur 127.0.0.1, Port 8787. serve --host bindet alternativ an genau eine Schnittstellenadresse, etwa die Tailscale-IP. Platzhalter wie 0.0.0.0 sind ausgeschlossen. JSON als UTF-8. 512 KiB pro Body, bis 128 Nachrichten mit zusammen 256 KiB Text. Keine Weiterleitung an fremde Hosts. Das statische Frontend ist ohne Token abrufbar und enthält keine Benutzerdaten.

| Methode und Pfad | Ergebnis |
|---|---|
| GET /v1/status | Kapazität, Zustände, Slotprofile, Gerätewerte, Zähler und p95 der letzten 256 beendeten Generierungen |
| POST /v1/jobs | 202 mit id. Genau eines von prompt oder messages übergeben. |
| GET /v1/jobs/{id} | Zustand, Teiltext oder Ergebnis, Fehlertyp, Zeit- und Tokenwerte |
| DELETE /v1/jobs/{id} | Abbruch anfordern. Bei bereits beendeten Jobs bleibt das Resultat bis zum Ablauf verfügbar. |
| GET /v1/models | Lokaler Alias kern8 |
| POST /v1/chat/completions | Textnachrichten mit role und content. model ist kern8. stream=true nutzt SSE. |
| GET /v1/jobs | Aufträge ohne Inhalt, mit X-Kern8-Session nur die eigenen |
| GET /v1/briefing | Capability-Briefing als JSON, mit format=markdown kompakt für Agenten |
| GET, POST /v1/sessions · GET, DELETE /v1/sessions/{id} | Sitzungsfilter für parallele Agenten im gemeinsamen Vertrauensbereich |
| GET /v1/history/... · POST /v1/history/ingest | Dauerhafte Roh-Historie, nur mit --history-db |

~~~powershell
$headers = @{ Authorization = "Bearer $env:KERN8_TOKEN" }
$uri = 'http://127.0.0.1:8787/v1/jobs'
$data = @{prompt='Antworte nur mit OK'; max_tokens=64; due_ms=5000; weight=10} | ConvertTo-Json
$job = Invoke-RestMethod -Uri $uri -Method Post -Headers $headers -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($data))
Invoke-RestMethod -Uri "$uri/$($job.id)" -Headers $headers
~~~

Der Python-Client sendet UTF-8 ohne unnötige ASCII-Escapes. Ausgeschriebene JSON-Sequenzen wie `\u0000` sind als Text erlaubt. Reale Nullzeichen werden abgewiesen.

Der C-Transport begrenzt den eingehenden SSE-Strom vom Modellserver auf 128 MiB einschließlich Metadaten. Eine einzelne Zeile und die Summe der ausgegebenen Textbytes sind jeweils auf 4 MiB begrenzt. Bei Überschreitung gilt der Auftrag als fehlgeschlagen. Vorher zugestellte Fragmente sind dann keine vollständige Antwort. Normale JSON-Antworten des Modellservers bleiben auf 4 MiB begrenzt.

Weitere Felder sind temperature von 0 bis 2 und seed von 0 bis 2147483647. max_tokens reicht von 1 bis 32767, Standard 128. weight reicht von 1 bis 1000, due_ms von 0 bis 86400000. Rollen sind system, user und assistant. Unbekannte Optionen werden abgewiesen. Das ist eine Teilmenge des Chat-Completions-Formats. Die Tokenisierung setzt eine Chatvorlage voraus, die kein nachträgliches BOS benötigt.

Zustände sind preparing, tokenizing, queued, running, done, failed und cancelled. Bei done bezeichnet complete eine nichtleere Ausgabe mit eos oder word. Ein Ausgabelimit liefert stop=limit und complete=false. on_time setzt eine Frist und eine technisch vollständige Antwort voraus. Korrektheit ist separat zu bewerten. ttft_ms reicht bis zum ersten nichtleeren Textstück. prepare_ms enthält Wartezeit vor der Tokenisierung. queue_ms beginnt nach der Vorbereitung.

401 bedeutet ungültiges Token, 404 unbekannte oder abgelaufene ID, 429 volle Warteschlange. Asynchrone Fehler stehen in der Jobantwort. Ein nach Beginn eines SSE-Streams auftretender Fehler erscheint als error-Ereignis. Die CLI unterstützt `python -m kern8 serve --help`.

## Betriebsgrenzen

Eine Vertrauensdomäne pro Prozess. Alle Inhaber desselben Tokens teilen Ressourcen. Der separate llama-server hat auf seinem Loopback-Port keinen Kern8-Zugriffsschutz. Kein Portforwarding und keine gemeinsamen, nicht vertrauenswürdigen Hosts. Prompts können beim Backend in Logs, im Cache oder Speicher verbleiben. Der letzte Tokenanfang je Slot bleibt zur Planung erhalten. Ergebnisse werden im Dienst nach --retention Sekunden (Standard 300) oder nach mehr als 64 abgeschlossenen Aufträgen entfernt. Die Ansicht eines offenen Tabs bleibt bis zum Ausblenden oder Neuladen bestehen. Ein Neustart verliert alle Aufträge. Keine Zusage für harte Echtzeit, Mandantentrennung oder dauerhafte Zustellung.
