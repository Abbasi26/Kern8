# Kern8 Home

Home ist die native C17-Arbeitsumgebung für Kern8 OS und Linux x86-64. Notizen, Aufgaben, Textsuche, Rechner und Sicherungen funktionieren offline ohne Modell. Mit einem kompatiblen GGUF bleibt der Lite-Decoder in derselben Sitzung geladen. Die Anwendungen benötigen im Gast weder Python noch einen HTTP-Server.

**Speicherort.** Im Gast liegt die Arbeit in /run/home auf dem 16-MiB-RAM-Dateisystem. Die Daten bleiben beim Verlassen von Home erhalten und gehen beim Ausschalten verloren. Für dauerhafte Daten vor dem Abschalten auf ein ausdrücklich bereitgestelltes, beschreibbares Medium exportieren. Das normale Modellmedium bleibt schreibgeschützt. Auf dem Linux-Host bleibt das Arbeitsverzeichnis auf seinem jeweiligen Dateisystem erhalten.

## Ausprobieren ohne Neustart

Unter Linux im Quellverzeichnis `make k8home` ausführen oder im [erfolgreichen OS-Lauf](https://github.com/Abbasi26/Kern8/actions/workflows/os.yml) das Artefakt Kern8-Home-Linux-x64 entpacken und `chmod +x k8home` ausführen. Für einen Test in einem eigenen Benutzerverzeichnis:

~~~sh
bin="$PWD/k8home"
mkdir -p "$HOME/kern8-local"
cd "$HOME/kern8-local"
"$bin" projekt
~~~

Jetzt in Home eingeben. Die ersten beiden Befehle legen Erinnerungen an. Nur angeheftete Informationen gehen automatisch in ask und agent ein.

~~~text
pin language Antworte auf Deutsch
note device PC17 steht in Bonn
task review Prüfe den Standort von PC17
calc 17 * 23
snapshot
done review
tasks
restore
find PC17
status
quit
~~~

Erwartet werden 391 und nach dem Wiederherstellen wieder die offene Aufgabe. Ein zweiter Start desselben Arbeitsbereichs liest den letzten gespeicherten Stand.

## Eigenes Betriebssystem bauen

Im [Quellverzeichnis](https://github.com/Abbasi26/Kern8) mit Docker für Linux-Container auf x86-64. Der Build lädt Debian trixie sowie die Build-Pakete und einen Kernel aus dem Distributionsarchiv. Keine Gewichte im Image. Keine privilegierten Container, keine physischen Laufwerke. Einen frischen Quellordner ohne private Dateien und ein eigenes leeres Ausgabeverzeichnis verwenden. Nur das Ausgabeziel ist beschreibbar. Das Skript os/build-container.sh ausschließlich im Wegwerfcontainer ausführen.

Windows PowerShell 5.1 mit laufendem Docker Desktop im Linux-Modus:

~~~powershell
.\Build-Kern8OS.ps1
~~~

Linux mit Docker:

~~~sh
mkdir dist
docker run --rm --platform linux/amd64 \
  --mount "type=bind,src=$PWD,dst=/src,readonly" \
  --mount "type=bind,src=$PWD/dist,dst=/out" \
  debian:trixie sh /src/os/build-container.sh
~~~

Das Ziel ist `dist/Kern8-OS/kern8.img` mit UEFI-Systempartition und daneben `bootfiles`. Das Image besitzt keine signierte Bootkette. Zuerst eine isolierte VM verwenden. Für einen schnellen Direktstart unter Linux mit QEMU im Quellverzeichnis:

~~~sh
qemu-system-x86_64 -m 512 -smp 2 -display none -serial stdio -monitor none -nic none \
  -kernel dist/Kern8-OS/bootfiles/vmlinuz -initrd dist/Kern8-OS/bootfiles/initrd.gz \
  -append 'quiet console=ttyS0,115200'
~~~

Am Gastprompt `kern8-home projekt` aufrufen. Nach `quit` beendet `poweroff -f` die VM. Die 512 MiB reichen zum Testen der Apps. Für das 1,1B-Modell mehr RAM einplanen, beispielsweise 2 GiB Gast-RAM, und ein separates Modellmedium anhängen. Details zu externen Medien, UEFI, PXE und Build ohne Docker in [OS.md](OS.md).

## Modell und Dokumente verbinden

Für den erprobten Weg [TinyLlama Q4_K_M](https://huggingface.co/TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF/blob/main/tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf) und eine Textdatei guide.txt mit der Zeile `Site PC17 is Bonn.` auf ein vertrauenswürdiges Modellmedium legen. Als Dateinamen für das Modell hier tinyllama.gguf verwenden. Im Gast das tatsächlich erkannte Gerät einsetzen. Beispiel für ein FAT-Dateisystem auf der ersten virtio-Partition:

~~~sh
kern8-drivers
kern8-mount /dev/vda1
kern8-vault ingest projekt /models/guide.txt guide
kern8-home --q4 projekt /models/tinyllama.gguf 9fecc3b3cd76bba89d504f29b616eedf7da85b96540e490ca5824d3f7d2776a0
~~~

Das Gastskript prüft den SHA-256-Wert und zieht 64 MiB vom verfügbaren RAM als Reserve ab. Die Schätzung umfasst die gemappte Modelldatei und geplante Decoder-Daten. Sie ist keine harte Betriebssystemgrenze. Das Medium während der Sitzung unverändert lassen. --q4 wählt den hybriden KV-Cache. Ohne diesen Schalter entscheidet der Planer. Maximal 2.048 Kontextpositionen, bei kleineren Modellen entsprechend weniger.

Unter Linux ohne Gast zuerst die Modelldatei selbst prüfen. Die native Host-Binärdatei erwartet absolute Dateipfade und ein positives RAM-Budget in MiB. Sie führt keine eigene Hashprüfung durch.

~~~sh
model=/absoluter/pfad/tinyllama.gguf
echo "9fecc3b3cd76bba89d504f29b616eedf7da85b96540e490ca5824d3f7d2776a0  $model" | sha256sum -c - &&
  K8_HOME_KV=q4 "$bin" projekt "$model" 1024
~~~

Für eine eigene Quelle vor dem Start `"$bin" projekt ingest /absoluter/pfad/guide.txt guide` ausführen. In Home:

~~~text
status
get guide_1
based guide_1 Where is PC17?
agent 17 * 23
agent What is 29 * 37?
ask What do you know about this workplace?
reset
quit
~~~

## Anwendungen und Grenzen

| Funktion | Bedienung und Verhalten |
|---|---|
| Gedächtnis | pin, note und task erhalten einen Schlüssel und Text. Neue Schlüssel überschreiben nie vorhandene. update KEY TEXT korrigiert vorhandene Notizen, Pins und Aufgaben atomar, ohne Schlüssel oder Aufgabenstatus zu ändern. Importierte Quellzeilen bleiben unverändert. Nur der Betreiber darf aktualisieren; die Gesprächshistorie und der KV-Cache werden danach geleert. delete KEY entfernt einen Eintrag. |
| Aufgaben | tasks, done KEY und open KEY. T bedeutet offen und D erledigt. |
| Dokumente | ingest liest höchstens 64 KiB Text, UTF-8 ohne Steuerzeichen, eine Zeile pro Eintrag, auch die letzte Zeile mit Zeilenumbruch. Leerzeilen zählen für die Nummerierung. Fehler, doppelte Schlüssel oder ein bereits vorhandener Dokumentpräfix verwerfen den gesamten Import. Für eine neue Fassung desselben Dokuments `kern8-vault replace-source SPACE /path/source.txt PREFIX` verwenden (nativ `k8home SPACE replace-source ...`). Es ersetzt die vorhandenen importierten Zeilen mit genau diesem Präfix und ihrer dezimalen Zeilennummer gemeinsam; verschachtelte Präfixe und andere Eintragstypen bleiben unverändert. Ein fehlender Präfix, leere Datei, ungültige Zeile oder Schlüsselkollision lässt den bisherigen Inhalt unangetastet. Vor der Ersetzung kann der Operator einen Snapshot anlegen. |
| Suche | get KEY und find TEXT suchen exakt bzw. als Teilzeichenfolge mit Groß- und Kleinschreibung. list zeigt Einträge bis zur Ausgabegrenze. |
| Organisation | rename OLD NEW ändert den Schlüssel einer Notiz, eines Pins oder einer Aufgabe ohne Inhaltsverlust; belegte Schlüssel und Quellen sind ausgeschlossen. promote KEY macht aus einer Notiz einen Pin; unpin KEY macht aus einem Pin eine Notiz. Beide erhalten Schlüssel und Text; der Pin-Wechsel verändert, welche Notizen in den Gesprächskontext gelangen. Nur der Operator darf diese Änderungen ausführen. Fehler ändern den Arbeitsbereich nicht. |
| Quellen | based KEY QUESTION bindet eine importierte Zeile ein; based KEY,KEY QUESTION wählt bis zu drei eindeutige Quellschlüssel in der angegebenen Reihenfolge. Ungültige, doppelte oder nicht importierte Schlüssel verwerfen die gesamte Auswahl. Nur ein wörtlich vorkommender Auszug erscheint als EXTRACT mit jedem passenden Quellschlüssel, sonst UNKNOWN. UNKNOWN bleibt auch dann eine Enthaltung, wenn eine Quelle das Wort enthält. Keine automatische Quellenauswahl, kein Zusammenführen von Teilzitaten; eine Textübereinstimmung garantiert keine fachliche Richtigkeit. Die Antwort wird auf den verbleibenden Kontext (höchstens 96 Tokens) begrenzt. Bei zu vielen Eingabetokens oder einer abgeschnittenen Antwort wird die Inferenz abgewiesen; keine Quelle wird stillschweigend gekürzt. |
| Rechner | calc und agent mit einem expliziten Ausdruck rechnen in C mit vorzeichenbehafteten 64-Bit-Ganzzahlen. Eine Operation aus +, -, *, / oder %. Division schneidet Richtung null ab. Überlauf und Division durch null werden abgelehnt. |
| Gespräch | raw setzt Text für acht Tokens fort. ask gibt bis zu 96 Tokens aus. Eine kurze vorangegangene Frage und Antwort bleiben im Prozess, solange sie zusammen ins Verlaufsfeld passen. Nach jeder gespeicherten Änderung am Arbeitsbereich (auch Aufgabenstatus und akzeptierte Modellvorschläge) wird der bisherige Gesprächskontext samt KV-Cache geleert, damit veraltete Antworten nicht weiterverwendet werden. Reine Abfragen, Momentaufnahmen und fehlgeschlagene Änderungen behalten den Kontext. reset leert den Gesprächskontext manuell. Bei Fehler 3 Kontext durch reset oder weniger Pins reduzieren. |
| Modellwerkzeuge | agent erlaubt maximal drei Modellschritte. GET, FIND und TASKS lesen den Arbeitsbereich. CALC oder = rechnet lokal. NOTE und TASK erzeugen Vorschläge. Nur das unmittelbar folgende accept speichert. reject oder jeder andere Befehl verwirft den Vorschlag. Bei einer einzelnen Ganzzahlrechnung in der Frage verwendet Home nach Auswahl des Rechners den Originalausdruck (INPUT). Das Modell kann Befehle falsch wählen. DIRECT CALC ist eine direkte Benutzereingabe, TOOL eine tatsächlich vom Modell angeforderte Aktion. |
| Zustand | snapshot ersetzt den einen Rücksetzpunkt. restore ersetzt den Inhalt des Arbeitsbereichs durch den Rücksetzpunkt. Eine zweite gleichzeitige Home-Sitzung für denselben Namen wird abgewiesen. |

Pro Arbeitsbereich 128 Einträge mit je 512 Textbytes. Namen und Schlüssel bestehen aus 1 bis 32 ASCII-Buchstaben, Ziffern, Bindestrichen oder Unterstrichen. Dokumentpräfixe dürfen maximal 24 Zeichen lang sein. Speicheränderungen werden zuerst in eine temporäre Datei geschrieben und nach erfolgreichem Schreiben per Umbenennung veröffentlicht. Gespräch und KV-Cache sind kein Bestandteil der Sicherung.

## Betreiberfunktionen

Beispiel außerhalb von Home im Gast. /tmp dient hier ausschließlich dem Funktionstest, auch dieser Pfad liegt im RAM.

~~~sh
kern8-vault export projekt /tmp/projekt.k8
kern8-vault import kopie /tmp/projekt.k8 HIER_DEN_SHA256_EINSETZEN
kern8-home kopie
~~~

Der Export erzeugt eine neue Klartextdatei und zeigt die Prüfsumme an. Für eine unabhängige Prüfung die Prüfsumme separat aufbewahren. Der Gastimport prüft die Kopie vor dem Einlesen. Bestehende Exportdateien und gefüllte Ziele werden nicht überschrieben. Der Linux-Host kann mit `"$bin" projekt export /pfad/neu.k8` und `"$bin" kopie import /pfad/neu.k8` arbeiten. Hier die Datei selbst vor dem Import prüfen.

**Vertrauensgrenze.** Der Gast ist eine lokale Einzelbenutzerumgebung mit Root-Konsole. Die Anwendung trennt die erlaubten Modellaktionen vom Befehlsinterpreter. Sie bietet keine Prozess-Sandbox und keine Mandantentrennung. Alle Einträge im ausgewählten Arbeitsbereich können über Modellwerkzeuge gelesen werden. Keine Geheimnisse, fremden Binärdateien oder unkontrollierten Medien verwenden. Kein Netzwerkzugriff, kein automatisches Beschreiben von Datenträgern und keine GPU im Gast.

### Arbeitsbereich nach dem Ausschalten wiederherstellen

Der normale Modellträger bleibt schreibgeschützt. Für eine dauerhafte
Sicherung ein **separates**, bereits vorbereitetes, leeres FAT-Medium
verwenden. Keine Laufwerke formatieren oder automatisch auswählen.
Nach `kern8-drivers` die Geräte anhand von Größe und Anschluss prüfen;
das folgende Beispiel bezieht sich ausschließlich auf zwei vorher
identifizierte virtuelle Datenträger (Modell `/dev/vda`, Sicherung
`/dev/vdb`). Bei Unsicherheit nicht mounten. Erst Home mit `quit` verlassen.

~~~sh
mkdir -p /backup &&
  ! grep -q " /backup " /proc/mounts &&
  mount -t vfat -o rw,nosuid,nodev,noexec /dev/vdb /backup &&
  kern8-vault export projekt /backup/projekt.k8 &&
  sync && umount /backup
~~~

Die ausgegebene SHA-256-Prüfsumme separat auf einem vertrauenswürdigen
System aufbewahren. Erst nach erfolgreichem Aushängen ausschalten. Falls eine Operation
scheitert, die Ursache klären und ein eventuell noch gemountetes
Sicherungsmedium nach `sync` explizit aushängen; die Befehle nicht blind
wiederholen.
In einer frisch gestarteten Sitzung das Sicherungsmedium zunächst nur
lesbar mounten und die zuvor gesicherte Prüfsumme einsetzen:

~~~sh
kern8-drivers
mkdir -p /backup &&
  ! grep -q " /backup " /proc/mounts &&
  mount -t vfat -o ro,nosuid,nodev,noexec /dev/vdb /backup &&
  kern8-vault import projekt /backup/projekt.k8 HIER_DEN_SHA256_EINSETZEN &&
  umount /backup && kern8-home projekt
~~~

Ein falscher Hash oder ein bereits gefülltes Ziel wird abgewiesen.
Notizen, Pins, Aufgabenstatus und importierte Quellen werden übertragen,
nicht der Gesprächsverlauf oder der KV-Cache. Der Export ist Klartext,
nicht verschlüsselt; FAT bietet keine Dateiberechtigungen.
Der QEMU-Test mit `--media-fixture` prüft diesen Ablauf über zwei getrennte
256-MiB-Gäste und eine neu angelegte virtuelle Sicherungsdatei: ein
Ausschalten nach synchronisiertem Export und Aushängen, unabhängige
Prüfung der exportierten Dateibytes, ein frischer Start und Import bei
unverändertem Modellmedium. Dies belegt keine Wiederherstellung nach
abruptem Stromausfall oder Funktion auf physischen USB-Medien.

### Arbeitsbereich gezielt durchsuchen

`browse KIND OFFSET [TEXT]` zeigt bis zu acht vollständige Einträge
mit dem Gesamtumfang aller Treffer. KIND ist `all`, `notes`, `pins`,
`todo` (offene Aufgaben), `done` oder `sources`. Start bei OFFSET 0,
anschließend den Wert aus `PAGE ... next=...` verwenden, bis `next=end`.
Optionaler TEXT ist eine exakte, groß-/kleinschreibungsabhängige
Teilzeichenfolge in Schlüssel oder Text. Zum Beispiel:

~~~text
browse sources 0 Bonn
browse sources 8 Bonn
browse todo 0
~~~

Nur der Betreiber kann diese Seitenansicht aufrufen; das Modell erhält
keinen neuen Werkzeugzugang. Die Suche verändert keine Daten. Nach einer
Änderung des Arbeitsbereichs erneut mit OFFSET 0 beginnen.
