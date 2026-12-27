# Kern8 für Agenten

## MCP über stdio

Den Dienst starten. Im Client das Arbeitsverzeichnis auf den Kern8-Ordner setzen und KERN8_TOKEN über dessen private Prozessumgebung bereitstellen. Den tatsächlichen Tokenwert nicht in eine versionierte Konfiguration schreiben. Beispiel für Clients mit einem Feld cwd. Die beiden Pfade sind lokale Beispiele.

~~~json
{
  "mcpServers": {
    "kern8": {
      "command": "C:\\Python312\\python.exe",
      "args": ["-m", "kern8.mcp", "--port", "8787"],
      "cwd": "C:\\Kern8"
    }
  }
}
~~~

Der Adapter implementiert einen [MCP-stdio-Werkzeugserver](https://modelcontextprotocol.io/specification/2025-11-25/server/tools). Er bietet initialize, ping, tools/list und tools/call. kern8_status liest den Dienstzustand. kern8_submit nimmt prompt sowie optional max_tokens, weight und due_ms an. Die zurückgegebene id dient als Argument an kern8_get und kern8_cancel. Das Abbrechen erfolgt explizit über das Werkzeug. Es gibt keinen Datei-, Shell- oder Netzwerkzugriff über frei definierbare Werkzeuge. Antworten bleiben unzuverlässige Modelldaten.

Weitere Werkzeuge: kern8_briefing liefert das Capability-Briefing. kern8_session_open, kern8_sessions, kern8_session_close und kern8_jobs verwalten parallele Arbeitskontexte. Mit --session bleiben Aufträge und Historie nach Session gefiltert. Ein Inhaber des gemeinsamen Tokens kann ohne Filter auf alle Sessions zugreifen. kern8_history_search, kern8_history_sessions, kern8_history_get und kern8_history_ingest lesen und ergänzen die Roh-Historie. Details in [Briefing, Sessions und Historie](AGENT-HOST.md).

## Zwei Hypothesen mit gemeinsamem Verlauf

~~~python
import os
from kern8.client import Client
from kern8.agents import History

client = Client(os.environ["KERN8_TOKEN"])
root = History().append("system", "Prüfe ein synthetisches Installationsprotokoll.")
a = root.fork("Schritt 2 meldet 0x80070002. Welche Datei könnte fehlen?")
b = root.fork("Schritt 2 meldet 0x80070002. Wie prüfe ich den Quellpfad?")
ids = [client.request("POST", "jobs", {"messages": h.messages(), "max_tokens": 256})["id"]
       for h in (a, b)]
for key in ids:
    print(client.wait(key))
~~~

History teilt unveränderliche Vorgängerknoten im Arbeitsspeicher. Beim Versand wird jeder Verlauf vollständig serialisiert. Eine Wiederverwendung des GPU-KV-Speichers hängt vom Backend und den tatsächlich übereinstimmenden Tokenanfängen ab. Für parallele Generierung werden mehrere Slots benötigt.

## Belege automatisch gegen die Quelle prüfen

~~~python
import os
from kern8.client import Client
from kern8.agents import evidence

client = Client(os.environ["KERN8_TOKEN"])
log = "08:00 Setup gestartet\n08:03 Treiber fehlt, Fehler 2\n08:04 Abbruch"
print(evidence(client, log, "Welche Zeile nennt den Fehler?", attempts=2))
~~~

Das Modell liefert eine Zeilennummer und den exakten Zeilentext. Python vergleicht beides mit der Originalquelle. Bei unvollständiger Ausgabe oder ungültiger Fundstelle startet ein weiterer Versuch, bis das Budget ausgeschöpft ist. Mit parallel=True werden bis zu vier Versuche direkt eingereiht. Nach dem ersten gültigen Treffer werden übrige Aufträge zum Abbruch vorgemerkt. Ein bestätigtes Zitat beweist nur die Übereinstimmung mit der Quelle. Die fachliche Relevanz muss separat bewertet werden.

### Zeitlimit für evidence

`timeout` begrenzt die Wartezeit in Sekunden für alle Versuche zusammen. Zulässig sind Werte über null bis 86.400, Standard sind 90 Sekunden. Nach Fristablauf enthält das Ergebnis `verified=False` und `timed_out=True`. Ein späterer Treffer ersetzt es nicht. Der integrierte Client erhält für jeden Aufruf die Restzeit als Obergrenze.

Die Abbruchversuche teilen sich maximal 250 ms zusätzliches Zeitbudget im Hintergrund. Die Rückkehr des Aufrufers wartet höchstens bis zur ursprünglichen Frist. Bereits laufende Generierungen können bis zum Eintreffen des Abbruchs weiterlaufen. Ein blockierter Fremdclient kann seinen Hintergrundthread länger binden. Bei 64 belegten Suchplätzen meldet der Prozess `too_many_searches`. Für den normalen Jobdienst bleibt `due_ms` eine Planungsfrist.
