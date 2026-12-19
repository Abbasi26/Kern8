# Kern8 · C17-Prototyp zur Speicherplanung

Der ausführbare Teil berechnet einen Kaltstart mit einer Sequenz für Qwen3-4B oder Qwen3-8B mit FP16-KV. Er braucht weder ein Modell noch eine GPU. Der Prototyp liest keine Gerätedaten und erzeugt keinen Text. Der Header in design/k8_runtime.h ist ein Schnittstellenentwurf ohne Implementierung. Die Statuswerte dieser geplanten API sind von den Exitcodes des Rechners getrennt.

## Linux mit GCC

Im entpackten Ordner Kern8 ausführen.

```sh
gcc -std=c17 -O2 -Wall -Wextra -pedantic -Iinclude src/plan.c src/main.c -o k8
gcc -std=c17 -O2 -Wall -Wextra -pedantic -Iinclude src/plan.c tests/test_plan.c -o test_plan
./test_plan
./k8
./k8 7168 4797 640 768 3585 512
```

## Windows mit MSVC

In der x64 Developer Command Prompt mit C17-Unterstützung ausführen. Die Windows-Befehle wurden hier nicht getestet.

```bat
cl /nologo /std:c17 /W4 /O2 /Iinclude src\plan.c src\main.c /Fe:k8.exe
cl /nologo /std:c17 /W4 /O2 /Iinclude src\plan.c tests\test_plan.c /Fe:test_plan.exe
test_plan.exe
k8.exe
k8.exe 7168 4797 640 768 3585 512
```

## Argumente und Auswertung

Ohne Argumente gelten 7168 4797 640 768 3583 512. Andernfalls alle sechs Werte als ganze Dezimalzahlen angeben.

1. Vor dem Modellstart verfügbarer Speicher in MiB
2. Erwartete GPU-Belegung der Gewichte in MiB. Näherungsweise 4797 für 8B bzw. 2385 für 4B in Q4_K_M
3. Zusätzliche Arbeitspuffer in MiB
4. Sicherheitsreserve in MiB
5. Anzahl aller Eingabetokens einschließlich Vorlage und Spezialtokens
6. Maximale Anzahl neu zu erzeugender Tokens

Der Rechner addiert wie k8local ein Reservetoken zu Eingabe und Ausgabelimit. Die JSON-Ausgabe nennt die kleinste ausreichende Standardstufe und ihre Speicherbilanz. max_context ist die größte passende Standardstufe aus 2048, 4096, 8192, 16384 und 32768. Der Rechner verwendet 144 KiB pro reserviertem Token. Andere Modellfamilien und KV-Formate brauchen eigene Formeln.

| Exitcode | Bedeutung |
| --- | --- |
| 0 | Kandidat für einen realen Ladetest. |
| 1 | Standardstufe zu groß. Ein positiver Wert von alternate_context zeigt eine rechnerisch passende Alternative mit 256er-Ausrichtung. Erst die Engine kann sie bestätigen. |
| 2 | Mehr als 32768 Tokens. Keine Standardstufe gewählt. |
| 3 | Ungültige Eingabe. |

Bei 3584 + 512 + 1 = 4097 Tokens scheitert die Standardstufe mit Exitcode 1. Für 4352 Tokens bleiben rechnerisch 351 MiB zusätzlich zur Reserve. Keine automatischen Änderungen an Modell oder Prompt. Bei 0 in alternate_context existiert kein alternativer Vorschlag.

## Nächster Entwicklungsschritt

Version 0.2 ergänzt einen Client für einen externen llama-server. Der eigene Worker ist noch ein Entwurf. Modell und Backend auf feste Revisionen setzen. Bei einer warmen Sitzung nur den zusätzlichen Bedarf und die Reserve ansetzen. Den Kaltstartrechner nie direkt mit dem Restbudget eines schon geladenen Modells aufrufen.

Modellparameter und Dateien siehe [Qwen3-4B](https://huggingface.co/Qwen/Qwen3-4B/raw/main/config.json), [Qwen3-8B](https://huggingface.co/Qwen/Qwen3-8B/blob/main/config.json), [4B-GGUF](https://huggingface.co/Qwen/Qwen3-4B-GGUF/blob/main/Qwen3-4B-Q4_K_M.gguf) und [8B-GGUF](https://huggingface.co/Qwen/Qwen3-8B-GGUF/blob/main/Qwen3-8B-Q4_K_M.gguf).
