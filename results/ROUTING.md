# Slot-Routing · Simulation

`python3 scripts/routing_benchmark.py --seed 2070`

2048 Anfragen, 4 Slots, 256 Blöcke je Slot, 16 Tokens je Block, --routing-slack 1.

| Routing | Wiederverwendung | Größter Auftragsanteil | Neue Prefill-Tokens | Ø Wartezeit (ms) |
|---|---:|---:|---:|---:|
| round_robin | 78.92% | 25.00% | 110496 | 818.9 |
| cache_only | 92.08% | 70.12% | 41504 | 2568.3 |
| cache_aware | 90.60% | 27.69% | 49296 | 735.6 |

64 Schübe im Abstand von 30 s. Auf eine Anfrage folgen nach 1 s weitere 31 im Abstand
von 50 ms. Eine Sitzung erhält im Mittel 60 % der Anfragen, 32 weitere teilen sich
den Rest. Vier Systempräfixe mit je 64 Tokens, 176 Sitzungstokens, 16 neue Tokens.

Alle Slots starten leer. Wiederverwendung zählt beim Start vorhandene Präfixtokens
geteilt durch alle Eingabetokens. Der größte Anteil zählt Aufträge je Slot.
Die Wartezeit reicht von der Zuweisung bis zum Start in der FIFO-Warteschlange.
Jeder Slot benötigt 1 ms pro neuem Eingabetoken und 25 ms pro Ausgabetoken (8–24).
Die Rechnung nimmt unabhängige Slots an. Es handelt sich um Schätzwerte ohne GPU-Messung.
