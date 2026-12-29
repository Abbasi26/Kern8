# Kern8 Home

Home ist die native C17-Arbeitsumgebung für Kern8 OS und Linux x86-64. Notizen, Aufgaben, Textsuche, Rechner und Sicherungen funktionieren offline ohne Modell. Mit einem kompatiblen GGUF bleibt der Lite-Decoder in derselben Sitzung geladen. Die Anwendungen benötigen im Gast weder Python noch einen HTTP-Server.

Standardmäßig liegen Arbeitsbereiche im Gast auf dem 16-MiB-RAM-Dateisystem unter `/run/home` und gehen beim Abschalten verloren. Für dauerhafte Daten gibt es einen [eigenen ext4-Speicher](#dauerhafter-arbeitsbereich-im-gast) und den manuellen Export. Auf dem Linux-Host bleiben Daten im jeweiligen Arbeitsverzeichnis erhalten.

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

## Dauerhafter Arbeitsbereich im Gast

Ein eigener ext4-Datenträger bewahrt den letzten bestätigten Stand und den letzten
Snapshot auf. Das System lädt weder den Gesprächsverlauf noch den KV-Cache nach
einem Neustart. Das Modell wird separat geöffnet und erneut geprüft.

### Einmalig auf dem Linux-Host

Python 3 und `mkfs.ext4` aus e2fsprogs werden benötigt. Das Hilfsprogramm erzeugt
eine **neue reguläre Datei** mit 64 MiB, privatem Verzeichnis und Kennung.
Es formatiert nur eine selbst angelegte temporäre Datei und verweigert bereits
existierende Ziele. Die Ausgabe benötigt ein Dateisystem mit Hardlinks.
Die Kennung besteht aus 1 bis 32 ASCII-Buchstaben, Ziffern, Bindestrichen oder
Unterstrichen. `--size-mib` erlaubt 32 bis 4096 MiB.

~~~sh
python3 os/store-image.py home.img schreibtisch
~~~

### Bei jedem Start

~~~sh
qemu-system-x86_64 -m 512 -smp 2 -display none -serial stdio -monitor none -nic none \
  -kernel dist/Kern8-OS/bootfiles/vmlinuz -initrd dist/Kern8-OS/bootfiles/initrd.gz \
  -append 'quiet console=ttyS0,115200' -drive if=virtio,format=raw,file=home.img
~~~

Im Beispiel ist nur das neue Image angeschlossen. Geräte vor dem Einhängen
prüfen. Die Kennung schützt vor Verwechslung. Sie ist weder ein Passwort noch
ein Echtheitsnachweis. Nur ein vertrauenswürdiges, exklusiv genutztes Medium
anschließen und während des Betriebs angeschlossen lassen.

~~~sh
kern8-drivers
kern8-store attach /dev/vda schreibtisch &&
  kern8-home --store schreibtisch projekt
~~~

Beim ersten Mal in Home `task test Neustart prüfen` und `snapshot` eingeben.
Mit `quit` zur Konsole wechseln und den Speicher sauber aushängen.

~~~sh
kern8-store detach schreibtisch && poweroff -f
~~~

Danach dieselbe VM mit demselben Image erneut starten, `attach` und
`kern8-home --store schreibtisch projekt` wiederholen. `tasks` zeigt die
gespeicherte Aufgabe. `kern8-home projekt` ohne Option öffnet einen getrennten
RAM-Arbeitsbereich. Die Startmeldung nennt immer den Speicherort.

Der Gast bindet das Volume zunächst mit `ro,noload` ein, prüft Markierung und
Verzeichnis und öffnet es erst dann mit Schreibzugriff. Beide Mounts verlangen
`nosuid,nodev,noexec`. Der Befehl `kern8-store check schreibtisch` prüft das
eingehängte Medium erneut. Bei fehlender oder falscher Kennung schlägt ein
Aufruf mit `--store` fehl. Die Option steht immer vor `--q4` bzw. der Vault-Aktion.

~~~sh
kern8-vault --store schreibtisch ingest projekt /models/guide.txt guide
kern8-home --store schreibtisch --q4 projekt /models/tinyllama.gguf BEKANNTE_SHA256
~~~

Für diese beiden Befehle muss zusätzlich das separate Modellmedium unter
`/models` schreibgeschützt eingehängt sein. Home und Vault schreiben Klartext.
Ein Snapshot auf derselben Platte schützt nicht vor Verlust des Mediums.
Separate Exporte bleiben sinnvoll. Bei einem Fehler beim Synchronisieren
keine weitere Änderung vornehmen, bis der gespeicherte Stand geprüft wurde.

### Snapshot eines beschädigten Arbeitsbereichs retten

Wenn `state` unlesbar ist, kann `restore` in Home nicht mehr gestartet werden.
`recover` prüft den letzten Snapshot unter derselben exklusiven Sperre und
exportiert ihn in eine **neue Datei**. Der defekte Stand bleibt erhalten.
Für dauerhaftes Backup einen separaten beschreibbaren Datenträger einsetzen.
Hier liegt die Zwischenkopie bis zum Abschalten im RAM.

~~~sh
kern8-vault --store schreibtisch recover projekt /tmp/rettung.k8
kern8-vault --store schreibtisch import gerettet /tmp/rettung.k8 AUSGEGEBENE_SHA256
kern8-home --store schreibtisch gerettet
~~~

Auf dem Linux-Host entsprechen die Befehle `k8home projekt recover /abs/rettung.k8`
und `k8home gerettet import /abs/rettung.k8`. Dazu einen gültigen, nicht leeren
Snapshot und ein leeres Ziel verwenden. Die Hostvariante erwartet eine bereits
geprüfte Sicherungsdatei.

## Modell und Dokumente verbinden

Für den erprobten Weg [TinyLlama Q4_K_M](https://huggingface.co/TheBloke/TinyLlama-1.1B-Chat-v1.0-GGUF/blob/main/tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf) und eine Textdatei guide.txt mit der Zeile `Site PC17 is Bonn.` auf ein vertrauenswürdiges Modellmedium legen. Als Dateinamen für das Modell hier tinyllama.gguf verwenden. Im Gast das tatsächlich erkannte Gerät einsetzen. Beispiel für ein FAT-Dateisystem auf der ersten virtio-Partition:

~~~sh
kern8-drivers
kern8-mount /dev/vda1
kern8-vault ingest projekt /models/guide.txt guide
kern8-home --q4 projekt /models/tinyllama.gguf 9fecc3b3cd76bba89d504f29b616eedf7da85b96540e490ca5824d3f7d2776a0
~~~

Das Gastskript prüft den SHA-256-Wert und zieht 64 MiB vom verfügbaren RAM als Reserve ab. Die Schätzung umfasst die gemappte Modelldatei und geplante Decoder-Daten. Sie ist keine harte Betriebssystemgrenze. Das Medium während der Sitzung unverändert lassen. --q4 wählt den hybriden KV-Cache. Ohne diesen Schalter entscheidet der Planer. Maximal 2.048 Kontextpositionen, bei kleineren Modellen entsprechend weniger.
Für knappen Arbeitsspeicher kann der Operator mit `--ctx 256` (128 bis 2048,
Standard 2048) explizit einen kleineren Kontext wählen, zum Beispiel
`kern8-home --ctx 256 --q4 projekt /models/tinyllama.gguf BEKANNTE_SHA256`.
Der effektive Kontext und die KV-Bytes stehen unter `status`.
Das reduziert den KV-Speicher, nicht die Modellgewichte; lange Prompts können
damit früher abgelehnt werden. Nativ entspricht `K8_HOME_CTX=256` der Option.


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

## Ohne bekannte Zeilennummer suchen

~~~text
recall site pc17
research site pc17 | Where is PC17?
documents 0
recall-source guide site pc17
research-source guide site pc17 | Where is PC17?
~~~

`recall` durchsucht ausschließlich importierte Quelltexte. Alle Suchwörter
müssen als ganze Wörter in derselben Zeile stehen. Bis zu acht verschiedene
Wörter sind erlaubt. ASCII-Buchstaben werden ohne Beachtung der Großschreibung
verglichen. Unterstriche und alle Nicht-ASCII-Bytes sind Wortbestandteile,
Umlaute werden bytegenau verglichen. Die engste Wortgruppe gewinnt, bei
Gleichstand entscheidet der Quellschlüssel. Die Ausgabe zeigt bis zu acht
Zeilen mit Schlüsseln und die Gesamtzahl. Es werden keine Embeddings benötigt.

`research` verwendet dieselbe Suche und gibt bei einem bis drei Treffern die
vollständige Auswahl an die lokale Inferenz weiter. Bei null Treffern folgt
`UNKNOWN`, bei mehr als drei Treffern fordert Home eine genauere Auswahl an.
In beiden Fällen bleibt das Modell unbenutzt. Der Betreiber kann alternativ
mit `based` die Zeilen selbst wählen. Zitate müssen wortgetreu mit passenden
Wortgrenzen vorkommen. Eine Fundstelle belegt die Textübereinstimmung,
nicht automatisch die sachliche Richtigkeit. Bei Quellenfragen bleiben
Pins, Notizen und die frühere Unterhaltung außerhalb des Prompts.
Mit `recall-source PREFIX TERMS` und `research-source PREFIX TERMS | QUESTION`
beschränkt der Betreiber dieselbe Suche auf genau ein importiertes Dokument
(PREFIX und kanonische Zeilennummer). Verschachtelte Präfixe, andere Dokumente
und private Notizen sind ausgeschlossen. Ein unbekannter Präfix liefert
`UNKNOWN`, ein ungültiger Präfix einen Fehler. Die Treffergrenzen gelten
innerhalb des Dokuments; es gibt keinen Rückfall auf die globale Suche.
`documents OFFSET` listet bis zu acht Dokumentpräfixe alphabetisch, mit Anzahl und erster/letzter gespeicherter Zeilennummer. Die Ausgabe enthält keinen Quelltext; Lücken durch Leerzeilen bleiben sichtbar. Nicht zu einem kanonischen Dokument gehörende Quellschlüssel aus importierten Sicherungen werden separat als `ungrouped` gezählt. `next` gibt den nächsten Offset oder `end` an. Die neuen Befehle sind dem Betreiber vorbehalten. Mit `rename-source OLD NEW` verschiebt der Operator alle kanonischen Zeilen eines vorhandenen Dokumentpräfixes atomar zu einem freien Präfix (höchstens 24 Zeichen). Zeilennummern, Inhalte und verschachtelte Dokumente bleiben erhalten; ein bereits verwendetes Zielpräfix oder eine Schlüsselkollision verwirft die ganze Umbenennung. Alte Quellenverweise werden ungültig, der Modellkontext wird zurückgesetzt. Ein vorheriger Snapshot bleibt wiederherstellbar. Mit `remove-source PREFIX` entfernt der Operator alle kanonischen Zeilen genau dieses Dokumentpräfixes in einer Transaktion. Andere Dokumente, verschachtelte Präfixe und Notizen bleiben erhalten. Ein unbekanntes oder ungültiges Präfix wird ohne Änderung abgelehnt; erfolgreicher Abbau setzt den Modellkontext zurück. Vorherige Snapshots und exportierte Sicherungen werden nicht verändert (keine sichere Datenlöschung).

Mit `document PREFIX OFFSET` kann der Betreiber die vollständigen Quellzeilen genau eines Dokuments in numerischer Zeilenreihenfolge in Seiten zu höchstens acht Einträgen lesen. Der Offset zählt vorhandene Zeilen, nicht Zeilennummern. `next` gibt den nächsten Offset oder `end` an; unbekannte Präfixe zeigen null Zeilen. Andere Dokumente, verschachtelte Präfixe und Notizen bleiben ausgeschlossen. Die Ausgabe verändert weder den Workspace noch den Modellkontext.

Mit `document-around KEY RADIUS` liest der Betreiber zu einem vorhandenen
kanonischen Quellschlüssel auch dessen Nachbarzeilen. Zum Beispiel zeigt
`document-around guide_17 2` vorhandene Zeilen 15 bis 19 desselben Dokuments,
numerisch sortiert. Der Radius ist 0 bis 3 (maximal sieben Zeilen).
Leerzeilen und fehlende Zeilen werden nicht erfunden oder durch weiter entfernte
Zeilen ersetzt. Verschachtelte Dokumente und private Notizen bleiben ausgeschlossen;
fehlende oder nichtkanonische Schlüssel werden abgelehnt. Die Ausgabe nennt das
Zeilenintervall und die Zahl der vorhandenen Zeilen. Der Befehl ist rein lesend
und verändert weder Workspace noch Modellkontext.

Mit `recall-page OFFSET TERMS` und `recall-source-page PREFIX OFFSET TERMS`
kann der Betreiber auch bei mehr als acht Treffern alle passenden Quellen lesen,
global oder genau in einem Dokument. Beispielsweise liefert
`recall-source-page guide 0 site pc17` die erste Seite und
`recall-source-page guide 8 site pc17` die nächste. Alle Seiten behalten dieselbe
Sortierung (kleinstes Wortfenster, bei Gleichstand Schlüssel alphabetisch), der
Offset zählt Treffer. `MATCH PAGE` meldet die Gesamtzahl und `next` den
nächsten Offset oder `end`, auch bei null Treffern. Nach Workspace-Änderungen
die Suche ab Offset 0 wiederholen. Die bisherigen Recall-Befehle bleiben
unverändert; Research verweigert weiterhin mehr als drei passende Quellen.
Das Blättern ist rein lesend und benötigt kein Modell.

## Anwendungen und Grenzen

| Funktion | Bedienung und Verhalten |
|---|---|
| Gedächtnis | pin, note und task erhalten einen Schlüssel und Text. Neue Schlüssel überschreiben nie vorhandene. update KEY TEXT korrigiert vorhandene Notizen, Pins und Aufgaben atomar, ohne Schlüssel oder Aufgabenstatus zu ändern. Importierte Quellzeilen bleiben unverändert. Nur der Betreiber darf aktualisieren; die Gesprächshistorie und der KV-Cache werden danach geleert. delete KEY entfernt einen Eintrag. |
| Aufgaben | tasks, done KEY und open KEY. T bedeutet offen und D erledigt. Mit done-many KEY[,KEY] oder open-many KEY[,KEY] ändert der Betreiber höchstens acht eindeutige Aufgabenschlüssel in einem atomaren Schreibvorgang. Keine Leerzeichen zwischen Schlüsseln; unbekannte, doppelte oder Nicht-Aufgaben-Schlüssel verwerfen die gesamte Änderung. Inhalt und andere Einträge bleiben erhalten. Nur der Operator darf die Sammelbefehle ausführen. |
| Dokumente | ingest liest höchstens 64 KiB Text, UTF-8 ohne Steuerzeichen, eine Zeile pro Eintrag (LF oder CRLF, die letzte Zeile darf ohne Zeilenumbruch enden). Ein optionaler UTF-8-BOM am Dateianfang (z. B. Windows-Texteditor) wird nicht als Quelltext gespeichert. Der tatsächliche gelesene Inhalt ist ebenfalls auf 64 KiB begrenzt; ein alleinstehendes CR bleibt unzulässig. Sicherungsdateien und Konsoleneingaben benötigen weiterhin vollständige Zeilen. Leerzeilen zählen für die Nummerierung. Fehler, doppelte Schlüssel oder ein bereits vorhandener Dokumentpräfix verwerfen den gesamten Import. Für eine neue Fassung desselben Dokuments `kern8-vault replace-source SPACE /path/source.txt PREFIX` verwenden (nativ `k8home SPACE replace-source ...`). Es ersetzt die vorhandenen importierten Zeilen mit genau diesem Präfix und ihrer dezimalen Zeilennummer gemeinsam; verschachtelte Präfixe und andere Eintragstypen bleiben unverändert. Ein fehlender Präfix, leere Datei, ungültige Zeile oder Schlüsselkollision lässt den bisherigen Inhalt unangetastet. Vor der Ersetzung kann der Operator einen Snapshot anlegen. |
| Suche | get KEY und find TEXT suchen exakt bzw. als Teilzeichenfolge mit Groß- und Kleinschreibung. list zeigt Einträge bis zur Ausgabegrenze. |
| Organisation | rename OLD NEW ändert den Schlüssel einer Notiz, eines Pins oder einer Aufgabe ohne Inhaltsverlust; belegte Schlüssel und Quellen sind ausgeschlossen. promote KEY macht aus einer Notiz einen Pin; unpin KEY macht aus einem Pin eine Notiz. Beide erhalten Schlüssel und Text; der Pin-Wechsel verändert, welche Notizen in den Gesprächskontext gelangen. Nur der Operator darf diese Änderungen ausführen. Fehler ändern den Arbeitsbereich nicht. |
| Quellen | based KEY QUESTION bindet eine importierte Zeile ein; based KEY,KEY QUESTION wählt bis zu drei eindeutige Quellschlüssel in der angegebenen Reihenfolge. Ungültige, doppelte oder nicht importierte Schlüssel verwerfen die gesamte Auswahl. Nur ein wörtlich vorkommender Auszug erscheint als EXTRACT mit jedem passenden Quellschlüssel, sonst UNKNOWN. UNKNOWN bleibt auch dann eine Enthaltung, wenn eine Quelle das Wort enthält. Bei based wählt der Betreiber alle Quellen selbst. Home prüft jedes Zitat in einer einzelnen Zeile. Auch ein passendes Zitat kann sachlich falsch sein. Die Antwort wird auf den verbleibenden Kontext (höchstens 96 Tokens) begrenzt. Bei zu vielen Eingabetokens oder einer abgeschnittenen Antwort wird die Inferenz abgewiesen; keine Quelle wird stillschweigend gekürzt. |
| Rechner | calc und agent mit einem expliziten Ausdruck rechnen in C mit vorzeichenbehafteten 64-Bit-Ganzzahlen. Eine Operation aus +, -, *, / oder %. Division schneidet Richtung null ab. Überlauf und Division durch null werden abgelehnt. |
| Gespräch | raw setzt Text für acht Tokens fort. `budget TEXT` zeigt die exakte Tokenzahl des rohen Prompts (einschließlich der vom Tokenizer gesetzten Startmarke), den Kontext, die verbleibenden Tokens und das zulässige Ausgabelimit an, ohne Inferenz oder Änderung des KV-Caches. `complete LIMIT TEXT` erzeugt bis zu 256 Tokens (kanonische Ganzzahl 1–256) als rohe Fortsetzung, ohne Pins, Verlauf oder Werkzeuge. Passt das angeforderte Limit nicht zum verbleibenden Kontext, wird die Inferenz abgewiesen, nicht still gekürzt. Diese Betreiberbefehle funktionieren nur mit geladenem Modell; wie andere Befehle verwerfen sie einen offenen Modellvorschlag. ask gibt bis zu 96 Tokens aus. `ask-budget QUESTION` berechnet die exakte Tokenzahl einschließlich Pins, vorherigem Gespräch und Formatierung für ask, ohne Inferenz. `ask-limit LIMIT QUESTION` erlaubt bewusst 1–96 Ausgabetokens mit demselben Gesprächskontext. Zu große Limits werden abgewiesen; ein fehlgeschlagenes ask oder ask-limit behält die kurze vorherige Frage und Antwort für den nächsten Versuch. Beide Befehle sind reine Betreiberbefehle ohne Modellwerkzeuge. Eine kurze vorangegangene Frage und Antwort bleiben im Prozess, solange sie zusammen ins Verlaufsfeld passen. Nach jeder gespeicherten Änderung am Arbeitsbereich (auch Aufgabenstatus und akzeptierte Modellvorschläge) wird der bisherige Gesprächskontext samt KV-Cache geleert, damit veraltete Antworten nicht weiterverwendet werden. Reine Abfragen, Momentaufnahmen und fehlgeschlagene Änderungen behalten den Kontext. reset leert den Gesprächskontext manuell. Bei Fehler 3 Kontext durch reset oder weniger Pins reduzieren. |
| Modellwerkzeuge | agent erlaubt maximal drei Modellschritte. `agent-fit QUESTION` begrenzt die Ausgabe jedes Schritts ausdrücklich auf die verbleibenden Kontexttokens (höchstens 96) und zeigt das exakte Budget an. Überlange Eingaben oder abgeschnittene Modellbefehle werden weiterhin abgewiesen; keine Werkzeuge oder Vorschläge werden durch abgeschnittene Befehle ausgelöst. Direkte Ganzzahlrechnungen benötigen kein Modell. GET, FIND und TASKS lesen den Arbeitsbereich. CALC oder = rechnet lokal. NOTE und TASK erzeugen Vorschläge. Nur das unmittelbar folgende accept speichert. reject oder jeder andere Befehl verwirft den Vorschlag. Bei einer einzelnen Ganzzahlrechnung in der Frage verwendet Home nach Auswahl des Rechners den Originalausdruck (INPUT). Das Modell kann Befehle falsch wählen. DIRECT CALC ist eine direkte Benutzereingabe, TOOL eine tatsächlich vom Modell angeforderte Aktion. |
| Zustand | snapshot ersetzt den einen Rücksetzpunkt. restore ersetzt den Inhalt des Arbeitsbereichs durch den Rücksetzpunkt. Eine zweite gleichzeitige Home-Sitzung für denselben Namen wird abgewiesen. |

Pro Arbeitsbereich 128 Einträge mit je 512 Textbytes. Namen und Schlüssel bestehen aus 1 bis 32 ASCII-Buchstaben, Ziffern, Bindestrichen oder Unterstrichen. Dokumentpräfixe dürfen maximal 24 Zeichen lang sein. Speicheränderungen werden zuerst in eine temporäre Datei geschrieben und nach erfolgreichem Schreiben per Umbenennung veröffentlicht. Home synchronisiert die Datei und nach dem Umbenennen auch das Verzeichnis. Gespräch und KV-Cache sind kein Bestandteil der Sicherung.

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
mit dem Gesamtumfang aller Treffer. KIND ist `all`, `notes`, `pins`, `tasks` (alle Aufgaben),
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

### Fortschritt von Aufgaben prüfen

`progress [TEXT]` zählt alle offenen und erledigten Aufgaben, auch wenn
`tasks` wegen langer Inhalte nur einen Teil ausgeben kann. Der optionale
Filter ist dieselbe exakte, groß-/kleinschreibungsabhängige Teilzeichenfolge
in Schlüssel oder Text wie bei `browse tasks OFFSET [TEXT]`. Notizen,
Pins und importierte Quellen zählen nicht. `percent` ist der ganzzahlig
abgerundete Anteil erledigter Aufgaben; bei null Treffern steht `n/a`.

~~~text
progress
progress PC17
browse tasks 0 PC17
~~~

Die kombinierten Seiten zeigen offene und erledigte Aufgaben in derselben
Speicherreihenfolge wie bisher. Nach einer Änderung wieder bei Offset 0
beginnen. Beide Befehle sind rein lesend, benötigen kein Modell und
ändern weder den Gesprächsverlauf noch den KV-Cache.

### Kapazität des Arbeitsbereichs prüfen

`capacity` zeigt die gemeinsam genutzten 128 Plätze, freie Plätze sowie
die Anzahl an Notizen, Pins, offenen und erledigten Aufgaben und
gespeicherten Quellzeilen. Jede gespeicherte Quellzeile belegt einen
Platz (auch aus älteren Importen), nicht ein Platz pro Dokument.
Beispielsweise passt ein Dokument mit 20 nichtleeren Zeilen nur bei
mindestens 20 freien Plätzen hinein; Schlüsselkonflikte und weitere
Importgrenzen werden unverändert geprüft.

~~~text
capacity
CAPACITY used=4 limit=128 free=124 notes=1 pins=1 open=0 done=1 source_lines=1
~~~

Die rein lesende Betreiberansicht zeigt keine Inhalte, verwendet kein
Modell und ändert weder Arbeitsbereich noch KV-Cache. Der Wert beschreibt
Datensätze im aktuellen Arbeitsbereich, nicht RAM, VRAM oder freien
Festplattenspeicher.


### Dokumentimport vorab prüfen

In einem vorhandenen Arbeitsbereich kann der Operator den Import oder die
Ersetzung ohne Schreibzugriff auf den Arbeitsbereich prüfen:

```sh
kern8-vault plan-ingest projekt /models/guide.txt guide
kern8-vault --store schreibtisch plan-replace-source projekt /models/guide.txt guide
# Nativ: k8home projekt plan-ingest /absoluter/pfad/guide.txt guide
```

Die Vorschau verwendet denselben begrenzten Parser, dieselben Schlüssel und
Kapazitätsgrenzen wie der tatsächliche Import. Sie gibt nur die voraussichtliche
Anzahl entfernter und hinzugefügter Zeilen, belegter und freier Plätze aus.
Sie erstellt keinen neuen Arbeitsbereich und ändert weder Zustand noch Snapshot.
Kollisionen, überlaufende Kapazität und unbekannte Ersetzungspräfixe werden
abgewiesen. Die Vorschau ist keine Reservierung: Import und Ersetzung prüfen
Datei und Zustand beim tatsächlichen Aufruf erneut.

### Sicherung vor der Wiederherstellung prüfen

```sh
kern8-vault audit /backup/projekt.k8 HIER_DEN_SHA256_EINSETZEN
```

Der Operator prüft eine begrenzte private Kopie anhand des erwarteten SHA256
und desselben strikten Parsers wie beim Import. Die Ausgabe enthält nur
Datensatzanzahl, freie Plätze und Typenzahlen, keine Schlüssel oder Inhalte.
Es wird kein Workspace angelegt oder geändert. Eine leere, beschädigte oder
nicht zum Hash passende Sicherung wird abgelehnt. Beim tatsächlichen Import
wird erneut geprüft; die Vorschau ist keine Reservierung oder Authentizitätsgarantie.

Nativ unter Linux prüft `k8home audit /absoluter/pfad.k8` dieselbe Struktur
ohne Hashprüfung; für den Hash-gebundenen Ablauf den Vault-Befehl verwenden.

### Sicherung mit vorhandenem Workspace vergleichen

```sh
kern8-vault compare projekt /backup/projekt.k8 HIER_DEN_SHA256_EINSETZEN
kern8-vault --store schreibtisch compare projekt /backup/projekt.k8 HIER_DEN_SHA256_EINSETZEN
```

Der Operator vergleicht eine Hash-geprüfte private Kopie mit dem geladenen
Zustand eines vorhandenen, exklusiv gesperrten Workspace. `added` bedeutet nur
in der Sicherung, `removed` nur im aktuellen Workspace, `changed` gleicher
Schlüssel, aber anderer Typ oder Inhalt; `identical` stimmt exakt überein.
Es werden weder Schlüssel noch Inhalte ausgegeben oder Daten geschrieben;
die Vorschau ist keine Reservierung und bietet keine automatische Zusammenführung.
Nativ prüft `k8home projekt compare /absoluter/pfad.k8` die Struktur ohne Hashprüfung.

### Aufgaben aus einer Arbeitsliste importieren

Eine vorhandene Home-Arbeitsfläche kann der Operator mit einer UTF-8-Textdatei
befüllen, ohne jede Aufgabe separat im Dialog anzulegen. Format: pro nichtleerer
Zeile ein eindeutiger Schlüssel, ein Leerzeichen und der Aufgabentext. LF/CRLF,
optional BOM am Dateianfang und eine letzte Zeile ohne Zeilenumbruch sind
zulässig. Höchstens 64 KiB und insgesamt 128 Datensätze im Workspace;
ungültige Zeilen, bestehende/doppelte Schlüssel und Platzmangel verwerfen den
gesamten Import (auch wenn davor gültige Zeilen stehen).

```text
verify Inspect logs
review Check patch
```

```sh
kern8-vault plan-tasks projekt /models/tasks.txt
kern8-vault ingest-tasks projekt /models/tasks.txt
# Nativ: k8home projekt plan-tasks /absoluter/pfad/tasks.txt
# Nativ: k8home projekt ingest-tasks /absoluter/pfad/tasks.txt
# Persistenter Speicher: kern8-vault --store schreibtisch ingest-tasks projekt /models/tasks.txt
```

Die Planung meldet nur Datensatzanzahl und freien Platz und verändert nichts.
Der Import legt alle Aufgaben als offen in einem atomaren Schreibvorgang an.
Bestehende Einträge und ein vorheriger Snapshot bleiben unverändert. Die
Planung reserviert keinen Platz; die Datei wird beim Import neu validiert.
Nur für Betreiber, nicht als Modellwerkzeug verfügbar.


### Offene Aufgaben gezielt weitergeben

`kern8-vault export-tasks projekt /backup/offen.txt` schreibt nur offene
Aufgaben (Schlüssel und UTF-8-Text), keine erledigten Aufgaben, Notizen,
Pins oder Dokumente. Die Datei enthält ausschließlich Aufgaben im Format
des `ingest-tasks`-Imports. Der Befehl erzeugt keine Datei bei leerer
Auswahl oder wenn die Liste das Importlimit von 64 KiB überschreitet.
Bestehende Zieldateien oder symbolische Links werden nicht überschrieben.
Die Arbeitsfläche und ihr Snapshot bleiben unverändert.

Nativ: `k8home projekt export-tasks /absoluter/pfad/offen.txt`.
Nur der Operator führt den Export bewusst aus; Zielmedien können
vertrauliche Aufgabentexte enthalten. Vor einer Übertragung Empfänger und
Inhalt prüfen. Die OS-Variante meldet den SHA-256-Wert der neuen Datei.
