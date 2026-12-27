# Kern8 OS – headless Boot-Preview

[Kern8 Home](HOME.md) enthält die nativen Anwendungen, den lokalen Image-Bau unter Windows und Linux und den Umgang mit Arbeitsbereichen.

Kern8 OS ist eine eigene Betriebsart, kein Ersatz für den vorhandenen Live-Dienst oder den lokalen Windows-/Linux-Decoder. Diese erste experimentelle x86-64 CPU-Variante startet einen kleinen Linux-Kern mit RAM-basierter Root-Umgebung, BusyBox und statisch gebautem Kern8 Lite. Kein Installationsprogramm, keine automatischen Datenträgermounts, kein Netz und keine aktivierten NVIDIA-Komponenten. Ein kontrollierter lokaler Konsolenzugang besitzt Root-Rechte; nicht an fremde Benutzer oder als Mehrmandanten-Server betreiben.

## Home nach dem Neustart

Die [Anleitung für einen privaten ext4-Arbeitsbereich](HOME.md#dauerhafter-arbeitsbereich-im-gast) zeigt das Erstellen einer leeren Image-Datei und die explizite Auswahl in der VM. Das Bootsystem bleibt im RAM. Nur das ausgewählte Home-Medium wird schreibbar eingebunden. Modellmedien bleiben schreibgeschützt.

Der Test mit `--media-fixture` umfasst neben dem FAT-Export separate Starts mit einer neuen ext4-Datei. Geprüft werden falsche Kennung mit anschließendem Bytevergleich, Sperre beim Aushängen, getrennter RAM-Bereich, erneuter Start mit Q4, Snapshot und ein simulierter Abbruch des QEMU-Prozesses nach bestätigter Speicherung. Der Host prüft zum Schluss das Dateisystem mit `e2fsck -fn` und vergleicht den Hash der Modellplatte. Ein Prozessabbruch in der VM simuliert keinen Ausfall des physischen Laufwerks oder seiner Stromversorgung.

## Build ohne Root

Vertrauenswürdige, passende Distributionspakete lokal bereitstellen: Linux-Kernel und dessen Moduldaten gleicher Version, statische BusyBox, C17-Compiler mit statischen C-Bibliotheken, Python 3.11+, kmod/depmod/modinfo. Für UEFI zusätzlich systemd-boot EFI, dosfstools, mtools, sfdisk. Für VM-Tests QEMU x86-64 und OVMF. Keine NVIDIA-Treiber oder Modelldateien im Repository; die jeweiligen Lizenzen und Distributionsbedingungen sind separat zu beachten.

Getestete Ausgangsbasis: Debian trixie, Linux 6.12.122, BusyBox 1.37.0, QEMU 10.0.13. Die Build-Eingaben müssen von einem signierten Distributionsarchiv bezogen und vor Benutzung geprüft werden. Der Builder lädt selbst nichts herunter. Die Module werden auf eine kleine Menge für Dateisystem und Storage beschränkt. Der Kernelname und das Modulverzeichnis müssen übereinstimmen. Das Initramfs enthält festgelegte Gast-Dateimodi, unabhängig von der Host-umask. Mit identischen lokalen Eingaben und derselben Toolchain lässt sich der Build mit `python3 os/test-reproducible.py` und denselben Build-Argumenten (ohne `--out`) zweimal mit umask 022/077 erstellen und bytegenau vergleichen. Der Test umfasst Kernel, Initramfs, optionale EFI-Dateien, Loader-Konfiguration und SHA256SUMS. Das ist kein Nachweis einer identischen Toolchain auf unterschiedlichen Systemen, eines reproduzierbaren GPT/FAT-Images oder einer signierten Bootkette; der Host-Dateizugriff bleibt von der eigenen umask bestimmt.

```sh
python3 os/build.py --kernel /boot/vmlinuz-VERSION \
  --modules /usr/lib/modules/VERSION --busybox /bin/busybox \
  --efi /usr/lib/systemd/boot/efi/systemd-bootx64.efi --out ./kern8-boot
(cd kern8-boot && sha256sum -c SHA256SUMS)
python3 os/uefi-image.py ./kern8-boot ./kern8-os.img
```

`kern8-os.img` ist eine neue gewöhnliche Datei mit GPT und EFI-Systempartition. Der Builder schreibt nie auf einen physischen Datenträger. Ein UEFI-Test in einer VM kommt vor dem Schreiben eines USB-Datenträgers. Vor jeder bewussten manuellen Medienbereitstellung sicherstellen, dass der Zielstick keine benötigten Daten enthält. Secure Boot und Signaturkette dieses Images sind noch nicht validiert; vorhandene Firmware-Sicherheitseinstellungen nicht wegen dieser Preview abschalten. Keine dauerhaft installierten Bootloader, keine Änderungen an der Windows-Platte. Das Image ist weder ein signiertes Release noch eine unveränderliche vertrauenswürdige Produktionsumgebung; der Kernel/Initramfs können bei manipuliertem Bootmedium ersetzt werden.

## Optionaler diskless BIOS-PXE-Start

Ein bewusst getrenntes Werkzeug bereitet aus dem bestehenden Build ein TFTP-Verzeichnis für BIOS-PXELINUX vor. Es prüft Kernel und Initramfs gegen die Build-Prüfsummen, kopiert nur die benötigten Dateien und erzeugt eine eigene SHA256-Liste. Für PXELINUX und das passende BIOS-Modul ldlinux.c32 z. B. die Pakete pxelinux und syslinux-common derselben signierten Debian-Distribution lokal bereitstellen. Die Binärdateien sind nicht Bestandteil des Repositories.

```sh
python3 os/pxe-pack.py ./kern8-boot ./kern8-pxe \
  --pxelinux /usr/lib/PXELINUX/pxelinux.0 \
  --ldlinux /usr/lib/syslinux/modules/bios/ldlinux.c32
(cd kern8-pxe && sha256sum -c SHA256SUMS)
```

Der Builder startet keinen DHCP-/TFTP-Dienst und verändert kein Netzwerk. Standardboot bleibt offline; der PXE-Pfad nutzt nur die Firmware zum Transport des geschlossenen RAM-Images. Die Prüfsummen schützen lokale Staging-Daten, authentifizieren aber keine TFTP-Übertragung. Ein Netzstart auf einem fremden oder unkontrollierten Netz ist unsicher. Nur in einer isolierten Testumgebung verwenden, keine Geheimnisse in den Bootdateien ablegen. Secure Boot, UEFI-PXE, produktive DHCP-/TFTP-Bereitstellung und physische NICs sind nicht geprüft; keine Firmware-Sicherheitseinstellungen ändern.

Der optionale VM-Test verwendet das gepinnte Tiny-Fixture, QEMU-interne DHCP/TFTP-Bereitstellung mit `restrict=on`, ohne Bridge, Portweiterleitung, Datenträger oder externen Server:

```sh
python3 os/test-boot.py ./kern8-boot \
  --pxelinux /usr/lib/PXELINUX/pxelinux.0 \
  --ldlinux /usr/lib/syslinux/modules/bios/ldlinux.c32
```

Nur für diesen Test aktiviert das Staging den Fixture-Selbsttest; der normale PXE-Boot startet die lokale Konsole.

## Offline-Funktionstest

Optional nur den bereits gepinnten kleinen stories260K GGUF aus dem bestehenden Kern8-Test beziehen:

```sh
curl -fL 'https://huggingface.co/ggml-org/models-moved/resolve/7ae2acaf51ef0706af00804d8fdd6ae9e70829ae/tinyllamas/stories260K.gguf' -o tiny.gguf
echo '047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b  tiny.gguf' | sha256sum -c -
```

Beim Bau `--fixture tiny.gguf` ergänzen. Andere Modelle werden ausdrücklich nicht in das Initramfs kopiert; das würde beim Start unnötig RAM und Kopierzeit beanspruchen. Der spezielle Kernelparameter `kern8.selftest=1` führt den realen Lite-Pfad aus, prüft 20 bekannte Token-IDs, weist einen falschen Hash ab und beendet die VM. Der Selbsttest prüft außerdem, dass ein unzureichendes RAM-Budget vor der Inferenz abgelehnt wird. Reguläre Images starten ohne Selbsttest.

```sh
python3 os/test-boot.py ./kern8-boot
python3 os/uefi-image.py ./kern8-boot ./kern8-test.img --size-mib 64 --selftest
python3 os/test-boot.py ./kern8-boot --uefi-image ./kern8-test.img \
  --ovmf-code /usr/share/OVMF/OVMF_CODE_4M.fd \
  --ovmf-vars /usr/share/OVMF/OVMF_VARS_4M.fd --media-fixture tiny.gguf
```

Der kombinierte Test prüft direkten Kernelstart, UEFI-Start und optional zwei virtuelle, beschreibbare FAT- und ext4-Modellmedien (Host-Werkzeuge: mkfs.fat, mcopy, mkfs.ext4, debugfs), die im Gast nur lesend eingebunden werden. Die UEFI-Testvariante schaltet sich nach dem Test ab. Die Prüfung erwartet den Erfolgsmarker und die korrekte Tokenfolge; allein der VM-Exitcode beweist nichts. Der UEFI-Loader wird für diesen Test mit der Testkonfiguration erzeugt, nicht im regulären Image verändert. Beim Verpacken werden alle fünf Bootdateien gegen die beim Build erzeugte SHA256SUMS geprüft; die tatsächlich in FAT kopierten Dateien werden zurückgelesen und erneut geprüft. Für den Selbsttest wird ausschließlich die verifizierte Loader-Konfiguration gezielt angepasst. Das schützt vor versehentlich beschädigten Build-Dateien, nicht vor manipulierten Prüfsummen oder einem unautorisierten Bootloader.

## Verifizierter Preview-Stand (25.12.2026)

In QEMU 10.0.13 (TCG, x86-64, 2 virtuelle CPUs, je 256 MiB RAM, kein Netzwerk) liefen drei reale Tests: direkter Kernelstart ohne Datenträger, UEFI/OVMF-Start von GPT/FAT, und reguläre Konsole mit einem separaten FAT-Modellmedium. Alle drei erzeugten dieselben 20 erwarteten Token-IDs des kleinen stories260K-Fixtures. Beide Selbsttests lehnten einen falschen Modell-Hash und ein RAM-Budget von 1 MiB ab. Beim Konsolentest zeigte das Gast-Dateisystem ro/nosuid/nodev/noexec und der SHA256 des beschreibbaren virtuellen FAT-Datenträgers vor/nach der Inferenz blieb identisch. Initramfs mit Fixture: 4.008.958 Bytes; GPT-Testimage: 66 MiB. Das ist kein Leistungsnachweis für große Modelle oder echte GPU-/USB-Hardware.

Erweiterter Speichertest: vier QEMU-CPU-Abläufe (direkter Start, UEFI, FAT, ext4) mit 256 MiB bestanden. Das ext4-Testmedium war absichtlich mit needs_recovery markiert; der Gast zeigte ro/nosuid/nodev/noexec/norecovery. Beide Medien lieferten die gepinnten 20 Token-IDs; die SHA256-Prüfsumme der jeweils vollständigen, beschreibbaren 32-MiB-Datei blieb unverändert. Unbekannte Dateisystemtypen, falsche explizite Typen und ein zweiter Mount wurden abgelehnt. Initramfs mit Fixture und zusätzlichen ext4-/CRC32C-Modulen: 4.674.497 Bytes. Die Prüfung umfasst keine echte Datei über 4 GiB und keine physische Hardware.

Erweiterter diskless Test: alle fünf QEMU-CPU-Abläufe (direkter Start, UEFI, FAT, ext4, BIOS-PXE) mit 256 MiB bestanden. Die BIOS-PXE-VM hatte kein Laufwerk und keine direkte Kernel-Option; PXELINUX 6.04 wurde im QEMU-internen TFTP-Netz geladen und der echte Tiny-Selbsttest lieferte 20 erwartete Token-IDs, lehnte falschen SHA256 und 1 MiB RAM-Budget ab und schaltete sich ab. Die Staging-Prüfung wies beschädigte Build-Dateien und existierende Zielverzeichnisse zurück; normale Einstellungen aktivieren keinen Selbsttest. Die FAT/ext4-Medienprüfsummen blieben unverändert. Kein physischer Netzwerkboot, kein Secure Boot. Siehe [QEMU User Networking](https://www.qemu.org/docs/master/system/invocation.html).

## Lokale Modelle

An der Konsole explizit `kern8-drivers` aufrufen, Gerätenamen selbst prüfen, nur ein kontrolliertes Modellmedium mit `kern8-mount /dev/DEVICE` schreibgeschützt als /models einhängen. FAT erlaubt einzelne Dateien bis knapp 4 GiB. Alternativ ein bereits vorbereitetes, vertrauenswürdiges ext4-Modellmedium ausdrücklich mit `kern8-mount --type ext4 /dev/DEVICE` einhängen; ext4 unterstützt größere Dateien. Dieser Pfad nutzt ro,noload,nosuid,nodev,noexec und verzichtet auf Journal-Replay, auch wenn das Dateisystem Wiederherstellung verlangt. Bei einem nicht sauber ausgehängten Medium können daher Dateien fehlen oder inkonsistent sein; im Zweifel nicht verwenden, sondern das Medium separat prüfen lassen. Für plattformübergreifende Wechselmedien mit Dateien über 4 GiB kann ein bereits vorbereitetes exFAT-Modellmedium ausdrücklich mit `kern8-mount --type exfat /dev/DEVICE` nur lesend (ro,nosuid,nodev,noexec) eingebunden werden. Der Mount-Helfer formatiert oder repariert nichts, erkennt keine Dateisysteme automatisch, probiert keine Alternativen und lehnt zusätzliche Mounts auf /models ab (vor Medienwechsel ausdrücklich `umount /models`). Das ist zunächst ein experimenteller Pfad, keine Zusage für USB-Hardware oder alle Storagecontroller. Dann:

```sh
kern8-run /models/model.gguf BEKANNTE_SHA256 --ctx 2048 --threads 4 --tokens 64
```

Standardmäßig berechnet der Wrapper aus dem verfügbaren RAM ein konservatives Nutzdatenbudget abzüglich 64 MiB Reserve und übergibt es an die neue Native/Lite-Speicherplanung. Ein einmalig vor dem Prompt gesetztes `--ram-mib N` kann diesen Wert nur senken (positive ganze MiB ohne führende Null). Null, ungültige oder doppelte Werte werden abgelehnt; ein höherer Wert beendet den Start mit Exitcode 6. Der Guard gilt auch für `--plan`. Der eigenständige Native-CLI behält seine bisherige Semantik; die lokale Root-Konsole selbst bleibt keine Sicherheitsgrenze. Der Plan ist keine garantierte RSS-Grenze. Erwarteten Hash aus vertrauenswürdiger Quelle verwenden. Das Medium muss unverändert bleiben; eine Hashprüfung vor dem Laden garantiert keine Integrität bei späterer Änderung der Datei. Der Decoder prüft die unterstützten GGUF-Architekturen wie bisher. Keine automatische Kopie auf interne SSD. Aktive Gewichte und KV-Cache brauchen trotzdem RAM/VRAM.

## Modell ohne eingehängten Quelldatenträger nutzen

Optional ein einzelnes Modell von einem bereits explizit nur lesend eingehängten FAT-/ext4-/exFAT-Quelldatenträger in ein separates flüchtiges tmpfs kopieren. Das ist sinnvoll, wenn das Medium nach dem Laden nicht weiter benötigt wird, nicht um größere Modelle in den gleichen Speicher zu bekommen:

```sh
kern8-stage /models/model.gguf BEKANNTE_SHA256
# Nur nach erfolgreicher Verifikation:
umount /models
kern8-run /ram-model/model.gguf BEKANNTE_SHA256 --ctx 2048 --threads 4 --tokens 64
# Nach Beenden der Inferenz Speicher freigeben:
umount /ram-model
```

Der Befehl akzeptiert ausschließlich Dateien unter dem aufgelösten Pfad /models eines explizit nur lesend gemounteten FAT-, ext4- oder exFAT-Mediums. Das RAM-Dateisystem wird auf die Dateigröße begrenzt, die kopierte Datei gegen den vorgegebenen SHA256 geprüft und anschließend nur lesend mit nosuid/nodev/noexec eingehängt. Ein falscher Hash verwirft den temporären Mount; ein bestehendes Modell wird nie automatisch ersetzt. Ein konkurrierender Staging-Versuch wird gesperrt. Bei einem gewaltsam unterbrochenen Vorgang vor erneutem Versuch den Mount und die Sperre an der lokalen Konsole prüfen.

Das konservative Größenlimit ist die Hälfte des aktuell verfügbaren RAM abzüglich 64 MiB OS-Reserve vor der Halbierung. Der optionale Schalter `--max-mib N` vor dem Modellpfad kann dieses Limit nur weiter senken (positive ganze MiB, kein Abschalten des Limits). Damit bleibt Spielraum für die vollständige Modelldatei in der bisherigen Native-Planung; nicht alle Cache-, Tokenizer- und Treiberkosten sind dadurch abgedeckt. Die eigentliche Inferenz verwendet weiterhin die separate RAM-Zulassungsprüfung von `kern8-run`. Tmpfs belegt realen RAM; das Modell ist nach dem Aushängen oder Neustart weg. Kein Performanceversprechen, kein Swap, kein Export in die Cloud, keine Netzverbindung, keine Schreiboperation am Quelldatenträger. Alle Schritte werden bewusst an der lokalen Root-Konsole ausgelöst; das ist keine Sicherheitsgrenze gegenüber einem Root-Operator.

Der Medien-Integrationstest prüft zusätzlich in QEMU mit 256 MiB: einen zu kleinen expliziten Staging-Cap, falschen Hash mit Bereinigung, Pfadflucht, fehlenden Quelldatenträger, verweigerte Ersetzung, schreibgeschütztes tmpfs, Aushängen der Quelle, dieselben 20 Token-IDs vom RAM-Modell und Freigabe des tmpfs. Der SHA256 des jeweils vollständigen beschreibbaren FAT-/ext4-Testmediums muss unverändert bleiben. Keine physische USB-Abziehprüfung. Der optionale Schalter `--exfat` für `os/test-boot.py --media-fixture tiny.gguf` prüft zusätzlich exFAT: `mkfs.exfat` (exfatprogs) erstellt ausschließlich ein neues temporäres Testimage; eine isolierte VM befüllt es mit dem eingebetteten, gepinnten Tiny-Fixture. Die anschließende getrennte VM benutzt nur die tatsächlichen read-only Mount- und Staging-Helfer; der vollständige Image-Hash wird nach der Inferenz erneut geprüft. Es wird kein physischer Datenträger formatiert. Das ist noch kein Test einer Datei über 4 GiB oder eines echten Windows-/USB-Mediums.

## Nächste Stufen

- GPU-Preview für Turing SM 7.5: minimaler Linux-Userspace, passende offene NVIDIA-Kernelmodule plus dieselbe Treiberversion für GSP-Firmware und CUDA-Userspace; keine manuell nachgebaute CUDA-Firmware. Vulkan als separate Alternative. Reine Kompatibilitätsmessung, keine Behauptung realer RTX-2070-Ergebnisse ohne Hardware.
- Headless privater Dienst: vorhandene Kern8 Live API mit Token authentifizieren; Loopback standardmäßig, Netz nur ausdrücklich freigeschaltet. Kein offener Server und keine Cloud-Zugangsdaten im Image.
- Speichermanagement: separate Limits für Modell, aktiven Kontext, Ladepuffer und OS; USB/NAS/Drive als Quelle, nicht als Ersatz für aktiven VRAM/KV. Inkrementelles Laden und Hash-Verifikation vor Inferenz untersuchen. Modell und Daten bleiben offline, bis eine ausdrücklich konfigurierte Quelle gebraucht wird.
- Benchmarks auf realer RTX 2070 mit 8 GiB VRAM + 8 GiB RAM: vergleichbares Modell, identischer Quantisierung/Kontext, Coldstart, Zeit zum ersten nutzbaren Token, Tokens/s, Spitzen-RAM/VRAM und Energie. Windows und normaler Linux-Betrieb sind Referenzen.
- Produktionsreife: aktualisierbares schreibgeschütztes Root-Dateisystem, verifizierter Boot, Rollback, Zugriffsschutz, reale Gerätematrix. Keine Produktionsbereitstellung in diesem Preview.

Offizielle Referenzen: [NVIDIA Open GPU Kernel Modules](https://github.com/NVIDIA/open-gpu-kernel-modules), [NVIDIA GPU Compute Capability](https://developer.nvidia.com/cuda/gpus), [EwokOS/KUDA](https://github.com/MisaZhu/ewokos/wiki/28-kuda). KUDA ist eine unabhängige CUDA-ähnliche Schnittstelle, kein vollständig offengelegtes NVIDIA CUDA. Der dokumentierte GA10B-Port ist nicht die RTX 2070.
