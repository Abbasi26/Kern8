# Kern8 Node · Dedizierter Headless-Rechner

Ein freier Linux-Rechner (Ubuntu oder Debian mit systemd) wird zum festen Kern8-Live-Knoten: der Dienst startet beim Booten, kommt nach Abstürzen selbst wieder hoch und ist auf Wunsch nur im Tailnet erreichbar. Das Profil ist bewusst vom minimalen [Kern8 OS](OS.md) getrennt. Das RAM-Image bleibt unverändert und schlank.

Das Profil formatiert, partitioniert oder löscht keine Datenträger. Es liest keine Tokens aus und schreibt den Dienst-Token weder in Unit-Dateien noch in Prozessargumente oder die Ausgabe.

## Ablauf

~~~bash
# 1. Nur ansehen: Plan und alle Dateien ausgeben, ohne Root und ohne Änderung
python3 scripts/node/provision_node.py --repo /opt/kern8 \
  --server /opt/llama/llama-server --model /srv/models/model.gguf --workers 2 \
  --history --host-tuning

# 2. Optional: dieselben Dateien in einen Prüfordner schreiben
python3 scripts/node/provision_node.py --repo /opt/kern8 --out ./node-preview

# 3. Erst jetzt den Rechner ändern (Bestätigung mit APPLY oder --yes)
sudo python3 scripts/node/provision_node.py --repo /opt/kern8 --tailnet --history --host-tuning --apply
~~~

Ohne --apply ändert das Skript nichts. --apply verlangt Linux mit systemd, Root und eine ausdrückliche Bestätigung. --apply und --out schließen sich aus.

## Was erzeugt wird

| Datei | Inhalt |
|---|---|
| /etc/systemd/system/kern8-live.service | python -m kern8 serve als eigener Benutzer kern8, Type=notify mit READY und Watchdog (Standard 30 s), Restart=always ohne Startlimit, OOMPolicy=stop, OOMScoreAdjust=-500, optional MemoryMax, ProtectSystem=strict, NoNewPrivileges, PrivateTmp, UMask 0077 |
| /etc/kern8/kern8.env | KERN8_TOKEN, nur beim ersten --apply zufällig erzeugt (Modus 0640, root:kern8). Ein vorhandener Wert bleibt erhalten. |
| /etc/kern8/AGENTS.md | Kurzes Maschinen-Briefing für Agenten: Adresse, Dienst, Sessions, Historie, Logs und Host-Tuning |
| /etc/systemd/system/kern8-cpu-performance.service | nur mit --governor: CPU-Governor performance beim Booten |
| /etc/sysctl.d/90-kern8-node.conf | nur mit --panic-reboot: kernel.panic=10 und kernel.panic_on_oops=1 |
| /etc/systemd/logind.conf.d/90-kern8-node.conf | nur mit --no-sleep: Deckel, Suspend-Taste und Leerlauf ignorieren. Zusätzlich werden die Schlaf-Targets maskiert. |

--host-tuning schaltet alle drei Host-Optionen ein. Ohne diese Schalter bleibt der Host unverändert.

## Netzwerk

Standard ist 127.0.0.1. Mit --tailnet ermittelt das Skript die Tailscale-IPv4 über tailscale ip -4, mit --tailnet-ip wird sie direkt angegeben. Der Dienst bindet dann nur an diese Adresse und startet nach tailscaled. Platzhalteradressen wie 0.0.0.0 und :: lehnen Skript und Dienst ab. Firewall, ACLs und Tailscale Serve werden nicht verändert.

Clients auf dem Knoten oder im Tailnet setzen die Adresse über --host oder KERN8_HOST:

~~~bash
KERN8_HOST=100.x.y.z python3 -m kern8 briefing --markdown
~~~

## Betrieb

~~~bash
systemctl status kern8-live.service
journalctl -u kern8-live.service -f
sudo systemctl restart kern8-live.service
~~~

Der Watchdog greift, wenn die Hauptschleife des Dienstes hängt. Ein beendeter llama-server im verwalteten Modus beendet Kern8, systemd startet danach beides neu. Die Historie liegt mit --history in /var/lib/kern8/history.sqlite3.
