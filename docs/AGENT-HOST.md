# Kern8 für parallele Agenten · Briefing, Sessions und Historie

Drei Bausteine für mehrere Coding-Agenten an einem gemeinsamen Kern8-Live-Host. Alle laufen in der Python-Standardbibliothek und brauchen den Bearer-Token wie die übrigen Routen.

## Capability-Briefing

Ein Agent fragt beim Start einmal ab, was der Host kann, statt Limits zu raten.

| Zugang | Aufruf |
|---|---|
| HTTP | GET /v1/briefing (JSON), GET /v1/briefing?format=markdown oder Accept: text/markdown |
| CLI | python -m kern8 briefing [--markdown] |
| MCP | kern8_briefing mit optional format=markdown |

Inhalt: Kern8-Version, Host (Name, OS, Architektur, CPUs, Python), Adresse, Backend-Modus und Modelldatei, Tokens pro Slot, Worker, Kapazität, Policy, Wartegrenze, GPU-Überwachung, Routing-Modus (off, solange keiner aktiv ist), Body-, Nachrichten- und Tokenlimits, Sessions mit Portpool, Zustand der Historie, alle Endpunkte, MCP-Werkzeuge und CLI-Befehle sowie vier Regeln. Der Inhalt enthält keine Zeitstempel und ist bei gleichem Zustand identisch. Der Token erscheint nie im Briefing.

## Session-Isolation

Eine Session ist ein eigener Arbeitskontext innerhalb derselben Vertrauensdomäne.

| Zugang | Aufruf |
|---|---|
| Kopfzeilen | X-Kern8-Session, optional X-Kern8-Agent und X-Kern8-Workspace (prozentkodiert) |
| JSON | session_id, agent, workspace in POST /v1/jobs und /v1/chat/completions |
| HTTP | GET /v1/sessions, POST /v1/sessions, GET /v1/sessions/{id}, DELETE /v1/sessions/{id}, GET /v1/jobs |
| CLI | --session, --agent, --workspace (oder KERN8_SESSION, KERN8_AGENT, KERN8_WORKSPACE); python -m kern8 sessions list, open [ID] [--ports], close ID; python -m kern8 jobs |
| MCP | python -m kern8.mcp --session ID bindet alle Aufrufe; kern8_session_open bindet den Adapter, kern8_session_close löst ihn; kern8_sessions, kern8_jobs |

Regeln:

- Mit Session sieht ein Aufrufer in GET /v1/jobs, GET /v1/jobs/{id} und DELETE /v1/jobs/{id} nur eigene Aufträge. Fremde Aufträge liefern 404, ihr Bestehen bleibt verborgen. Eine Session kann daher keine Aufträge einer anderen abbrechen.
- Eine Session darf nur sich selbst schließen (sonst 403). Schließen bricht ihre offenen Aufträge ab.
- Unbekannte Session-IDs im Kopf legen die Session implizit an. POST /v1/sessions mit bestehender ID ergibt 409.
- Mit --session-ports BASIS erhält jede Session auf Wunsch (ports=true) einen eigenen Portblock, Standard acht Ports. Kern8 bindet diese Ports nicht, sie sind ein kollisionsfreier Bereich für Dev-Server oder Browser des Agenten.
- slot_hint ist ein stabiler Hinweis auf einen bevorzugten Slot für Präfixwiederverwendung. Die Planung bleibt bei der eingestellten Policy.
- Aufrufe ohne Session verhalten sich wie bisher und sehen alle Aufträge.
- Standardgrenze 32 Sessions, mit --max-sessions bis 256.

## Dauerhafte Roh-Historie

Angelehnt an [huggingface/funes](https://github.com/huggingface/funes): Übernommene Runden bleiben ohne Zusammenfassung durchsuchbar. Ein zweiter Agent kann mitten in einer Aufgabe die exakte Historie des ersten abrufen.

Einschalten mit python -m kern8 serve --history-db PFAD. Ohne diese Option schreibt Kern8 wie bisher keine Prompts oder Antworten auf die Festplatte. SQLite mit FTS5, sonst oder mit --no-fts eine LIKE-Suche.

| Zugang | Aufruf |
|---|---|
| HTTP | GET /v1/history/sessions?agent=&workspace=&limit=, GET /v1/history/sessions/{id}?format=json oder markdown oder jsonl, GET /v1/history/search?q=&session_id=&agent=&workspace=&role=&limit=, POST /v1/history/ingest mit {"turns": [...]} |
| CLI | python -m kern8 history list, show ID [--format markdown oder jsonl], search TEXT [--in-session --by-agent --in-workspace --role], ingest DATEI oder -. Mit --db PFAD direkt auf der Datenbank, ohne laufenden Dienst. |
| MCP | kern8_history_search, kern8_history_sessions, kern8_history_get (json, markdown, jsonl), kern8_history_ingest |

Aufzeichnung: Bei aktivem Speicher schreibt Kern8 jede Anfrage (alle Nachrichten mit Rolle) und jede Antwort samt Zustand, Fehler, Token- und Slotwerten im Hintergrund mit. Erneut gesendete Gesprächsverläufe einer Session werden über eine stabile turn_uuid nur einmal gespeichert. Aufträge ohne Session landen in einer eigenen Session mit der Auftrags-ID.

Format: Eingaben folgen der [funes-JSONL-Runde](https://github.com/huggingface/funes/blob/main/docs/funes-jsonl.md): session_id, role, harness oder agent, cwd oder workspace, model, ts, turn_uuid sowie blocks (Text, Werkzeugaufrufe, Werkzeugausgaben) oder content. Der Export jsonl liefert dasselbe Format, markdown ein lesbares Übergabedokument. Die Datenbank ist append-only, Änderungen und Löschungen lehnt ein Trigger ab. seq ist ein dichter Zähler pro Session.

### Zugriffe und Grenzen

Eine gesetzte Session filtert Aufträge und gespeicherte Runden. Das gilt für
Listen, Suche, Export und Import. Eine gemischte Importliste wird als Ganzes
abgelehnt. Ein mit `--session` gestarteter MCP-Adapter behält den Filter auch
nach dem Schließen dieser Session. Für eine Übergabe zwischen Sessions kann
ein bewusst ungebundener Client die ursprüngliche Historie abrufen. Die
gemeinsame Autorisierung erlaubt Anfragen ohne Session. **Der Filter bietet
keine Mandantentrennung.** Nur vertrauenswürdige Clients dürfen den Token
erhalten.

Die Datenbank enthält Klartext. Kern8 maskiert bekannte Muster wie den
Dienst-Token, Bearer-Werte und ausgewählte JSON-Felder. Freitext kann
weiterhin vertrauliche Angaben enthalten. Ein neues SQLite-Archiv erhält
unter POSIX Modus 0600. Vorhandene Dateien mit Gruppen- oder Fremdzugriff
werden abgelehnt. Auf Windows die Berechtigungen des Ordners selbst prüfen.
Die Datenbank und ihre Journaldateien gehören in ein privates Verzeichnis.

Die Live-Aufzeichnung ist asynchron. Der Schreiber fasst bis zu 16
Anfrage- oder Antwortstapel in einer SQLite-Transaktion zusammen.
Maximal 512 Stapel warten auf die Verarbeitung. Für die Textobjekte
der wartenden und gerade geschriebenen Runden gelten zusammen 8 MiB.
Metadaten und SQLite-Puffer kommen hinzu. Das Briefing zeigt die
Textbelegung in `history.pending_text_bytes` an.
Bei Überlast oder einem Schreibfehler wird `history.dropped` im Briefing
erhöht. Die Historie hat keine automatische Löschfrist. Ein Abbruch kann
noch nicht geschriebene Runden verlieren. Beim ersten Wechsel von LIKE
zu FTS5 indexiert Kern8 vorhandene Runden mit. Die Option `--no-fts` wählt
auch bei vorhandenem Index die LIKE-Suche. Für die Pflege eines bereits
angelegten FTS5-Index muss SQLite FTS5 weiterhin unterstützen.

Der Regressionstest in `tests/sessions.py` führt 192 Aufträge über zwei
Slots und acht parallele Sessions aus. Er prüft Reihenfolge und Inhalt
aller 384 Runden nach erneutem Öffnen der Datenbank. Das Test-Backend
simuliert die Modellantworten. Die Werte beschreiben den Testumfang.

~~~bash
python -m kern8 serve --history-db ~/.kern8/history.sqlite3
python -m kern8 --session fix-login --agent codex --workspace ~/src/app ask "Analysiere den Fehler"
python -m kern8 history search "Fehler login" --by-agent codex
python -m kern8 history show fix-login --format markdown > handoff.md
~~~
