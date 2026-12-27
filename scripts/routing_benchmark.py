"""Reproduce the routing comparison with a virtual clock and per-slot FIFO queues."""
import argparse
from collections import deque
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kern8.routing import BLOCK_SIZE, BLOCKS, ROUTING, SLACK, Router, prefix_blocks


SEED = 2070
WORKERS = 4


def workload(seed=SEED):
    rng = random.Random(seed)
    for burst in range(64):
        for i in range(32):
            session = 0 if rng.random() < .6 else rng.randrange(1, 33)
            system = [100 + session % 4] * 64
            history = [1000 + session] * 176
            prompt = system + history + [10000 + burst * 32 + i] * 16
            arrival = burst * 30000 + (0 if i == 0 else 1000 + (i - 1) * 50)
            yield arrival, prefix_blocks(prompt), len(prompt), rng.randint(8, 24)


def simulate(policy, requests):
    router = Router(policy, WORKERS)
    queues = [deque() for _ in range(WORKERS)]
    counts = [0] * WORKERS
    ends = [0] * WORKERS
    total = fresh = wait = 0

    def start(i):
        nonlocal total, fresh, wait
        arrival, keys, length, output = queues[i][0]
        # A previous request may have warmed or evicted blocks since assignment.
        missing = length - router.indexes[i].overlap(keys) * BLOCK_SIZE
        begin = max(arrival, ends[i])
        total += length
        fresh += missing
        wait += begin - arrival
        ends[i] = begin + missing + 25 * output

    def advance(until):
        for i, queue in enumerate(queues):
            while queue and ends[i] <= until:
                router.indexes[i].record(queue.popleft()[1])
                if queue:
                    start(i)

    for request in requests:
        advance(request[0])
        loads = {i: len(q) for i, q in enumerate(queues)}
        slot = router.choose(request[1], loads)
        counts[slot] += 1
        queues[slot].append(request)
        if not loads[slot]:
            start(slot)
    advance(float("inf"))
    return 1 - fresh / total, max(counts) / len(requests), fresh, wait / len(requests)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    requests = list(workload(args.seed))
    print("# Slot-Routing · Simulation\n")
    print(f"`python3 scripts/routing_benchmark.py --seed {args.seed}`\n")
    print(f"{len(requests)} Anfragen, {WORKERS} Slots, {BLOCKS} Blöcke je Slot, "
          f"{BLOCK_SIZE} Tokens je Block, --routing-slack {SLACK}.\n")
    print("| Routing | Wiederverwendung | Größter Auftragsanteil | Neue Prefill-Tokens | Ø Wartezeit (ms) |")
    print("|---|---:|---:|---:|---:|")
    for policy in ROUTING[1:]:
        reuse, busiest, fresh, wait = simulate(policy, requests)
        print(f"| {policy} | {reuse:.2%} | {busiest:.2%} | {fresh} | {wait:.1f} |")
    print("""
64 Schübe im Abstand von 30 s. Auf eine Anfrage folgen nach 1 s weitere 31 im Abstand
von 50 ms. Eine Sitzung erhält im Mittel 60 % der Anfragen, 32 weitere teilen sich
den Rest. Vier Systempräfixe mit je 64 Tokens, 176 Sitzungstokens, 16 neue Tokens.

Alle Slots starten leer. Wiederverwendung zählt beim Start vorhandene Präfixtokens
geteilt durch alle Eingabetokens. Der größte Anteil zählt Aufträge je Slot.
Die Wartezeit reicht von der Zuweisung bis zum Start in der FIFO-Warteschlange.
Jeder Slot benötigt 1 ms pro neuem Eingabetoken und 25 ms pro Ausgabetoken (8–24).
Die Rechnung nimmt unabhängige Slots an. Es handelt sich um Schätzwerte ohne GPU-Messung.""")


if __name__ == "__main__":
    main()
