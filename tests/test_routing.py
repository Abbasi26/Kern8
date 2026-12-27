"""Routing tests without a model, native library or compiler."""
from contextlib import redirect_stderr
import ctypes
import io
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / "tests"))
from kern8 import __main__ as cli
from kern8.native import BackendError, Choice, Props, Tokens, Usage
from kern8.routing import PrefixIndex, Router, prefix_blocks
from kern8.runtime import Invalid, Runtime
from scripts.routing_benchmark import simulate, workload
from service import KEY, Pressure, routed


class IndexTests(unittest.TestCase):
    def test_complete_prefixes(self):
        self.assertEqual(prefix_blocks(range(15)), ())
        self.assertEqual(prefix_blocks(range(16)), prefix_blocks(range(31)))
        self.assertEqual(len(prefix_blocks(range(32))), 2)
        index = PrefixIndex(4)
        a = prefix_blocks([1, 2, 3, 4, 5, 6], 2)
        index.record(a)
        self.assertEqual(index.overlap(a), 3)
        self.assertEqual(index.overlap(prefix_blocks([1, 2, 3, 9, 5, 6], 2)), 1)
        b = prefix_blocks([9, 2, 3, 4, 5, 6], 2)
        self.assertNotEqual(a[-1], b[-1])
        self.assertEqual(index.overlap(b), 0)

    def test_lru_on_use_only(self):
        a, b, c = [prefix_blocks([i], 1) for i in range(3)]
        index = PrefixIndex(2)
        for keys in (a, b, a):
            index.record(keys)
        self.assertEqual(index.overlap(b), 1)
        index.record(c)
        self.assertEqual([index.overlap(x) for x in (a, b, c)], [1, 0, 1])
        self.assertEqual(len(index), 2)

    def test_capacity_preserves_ancestors(self):
        keys = prefix_blocks(range(12), 2)
        index = PrefixIndex(3)
        index.record(keys)
        self.assertEqual(index.overlap(keys), 3)
        self.assertEqual(prefix_blocks(range(12), 2, 3), keys[:3])
        index.record(prefix_blocks([0, 1, 2, 3, 8, 9], 2))
        self.assertEqual(index.overlap(keys), 2)
        self.assertEqual(len(index), 3)

    def test_token_bounds_and_fallback(self):
        router = Router("cache_only", 2, block_size=2)
        token = Tokens((ctypes.c_int * 4)(1, 2, 3, 4), 2, 1, 0, 1)
        self.assertEqual(router.prepare(token, ()), (prefix_blocks([1, 2], 2), 2))
        messages = [dict(role="user", content="Grüße")]
        keys, length = router.prepare(None, messages)
        self.assertTrue(keys)
        self.assertEqual(router.prepare(None, messages), (keys, length))
        self.assertNotEqual(keys, router.prepare(None, [dict(role="system", content="Grüße")])[0])
        self.assertNotEqual(prefix_blocks(b"abcd", 2), prefix_blocks(list(b"abcd"), 2))


class PolicyTests(unittest.TestCase):
    keys = prefix_blocks(range(48))

    def test_round_robin(self):
        router = Router("round_robin", 3)
        router.indexes[0].record(self.keys)
        loads = {2: 0, 0: 12, 1: 1}
        self.assertEqual([router.choose(self.keys, loads) for _ in range(5)], [0, 1, 2, 0, 1])
        self.assertEqual(router.choose(self.keys, {0: 1, 1: 0}), 0)

    def test_cache_only_and_ties(self):
        router = Router("cache_only", 3)
        loads = {2: 0, 1: 0, 0: 8}
        self.assertEqual(router.choose(self.keys, loads), 1)
        router.indexes[0].record(self.keys)
        router.indexes[1].record(self.keys[:2])
        self.assertEqual(router.choose(self.keys, loads), 0)
        router.indexes[2].record(self.keys)
        self.assertEqual(router.choose(self.keys, loads), 2)

    def test_threshold_and_saturation(self):
        router = Router("cache_aware", 3, slack=1)
        router.indexes[0].record(self.keys)
        router.indexes[2].record(self.keys[:2])
        self.assertEqual(router.choose(self.keys, {0: 1, 1: 0, 2: 0}), 0)
        self.assertEqual(router.choose(self.keys, {0: 2, 1: 0, 2: 0}), 2)
        self.assertEqual(router.choose(self.keys, {0: 12, 1: 12, 2: 12}), 0)
        self.assertEqual(router.choose(self.keys, {0: 15, 1: 12, 2: 14}), 1)
        self.assertEqual(router.choose((), {2: 8, 1: 8, 0: 9}), 1)
        for policy in ("round_robin", "cache_only", "cache_aware"):
            self.assertEqual(Router(policy, 1).choose(self.keys, {0: 63}), 0)

    def test_hot_burst(self):
        for policy, peak in (("cache_only", 64), ("cache_aware", 16)):
            router = Router(policy, 4, slack=0)
            router.indexes[0].record(self.keys)
            loads = dict.fromkeys(range(4), 0)
            for _ in range(64):
                loads[router.choose(self.keys, loads)] += 1
            self.assertEqual(max(loads.values()), peak)

    def test_simulation(self):
        requests = list(workload())
        rr, only, aware = [simulate(p, requests) for p in ("round_robin", "cache_only", "cache_aware")]
        self.assertEqual(rr[1], .25)
        self.assertGreater(aware[0], rr[0])
        self.assertGreater(aware[0], only[0] - .03)
        self.assertLess(aware[1], only[1] - .2)
        self.assertLess(aware[3], only[3])

    def test_simulation_counts_reuse_at_start(self):
        # Only the fifth request can reuse a prefix. It waits for slot 0 to finish.
        request = (0, prefix_blocks(range(17)), 17, 1)
        reuse, busiest, fresh, wait = simulate("round_robin", [request] * 5)
        self.assertAlmostEqual(reuse, 16 / 85)
        self.assertEqual((busiest, fresh, wait), (.4, 69, 42 / 5))


class Stub:
    props = Props(512, 2)

    def __init__(self):
        self.lib = self
        self.started = threading.Event()
        self.resume = threading.Event()
        self.error = None
        self.calls = []

    def prepare(self, job):
        ids = list(map(ord, job.messages[0]["content"]))
        return Tokens((ctypes.c_int * len(ids))(*ids), len(ids), job.output, 0, job.weight)

    def choose(self, jobs, slot, now, max_wait, policy):
        self.calls.append((policy, slot.index, [j.id for j in jobs]))
        oldest = min(range(len(jobs)), key=lambda i: jobs[i].created)
        forced = bool(max_wait and now - jobs[oldest].created >= max_wait)
        return Choice(oldest if forced else 0, 0, len(jobs), forced)

    def generate(self, job, slot, sink):
        if job.messages[0]["content"] == "hold":
            self.started.set()
            if not self.resume.wait(5):
                raise TimeoutError()
            if self.error:
                raise self.error
        sink("ok")
        return Usage(1, 1, 1, 1, 1)

    def k8_observe(self, *args):
        pass

    def close(self):
        pass


class RuntimeTests(unittest.TestCase):
    def start(self, workers=2, **options):
        self.backend = Stub()
        self.rt = Runtime(self.backend, workers=workers, routing_block_size=4, max_wait=0, **options)
        self.addCleanup(self.rt.close)
        self.addCleanup(self.backend.resume.set)

    def wait(self, job, state="done"):
        with self.rt.cv:
            self.assertTrue(self.rt.cv.wait_for(lambda: job.ended or job.state == state, 3))
            self.assertEqual(job.state, state)
            return job

    def hold(self):
        self.wait(self.rt.submit(dict(prompt="hold warm")))
        active = self.rt.submit(dict(prompt="hold"))
        self.assertTrue(self.backend.started.wait(3))
        return active

    def test_default_queue(self):
        self.start()
        self.assertNotIn("routing", self.rt.status())
        active = self.hold()
        other = self.wait(self.rt.submit(dict(prompt="hold next")))
        self.assertNotEqual(active.meta["slot"], other.meta["slot"])
        self.assertEqual(other.target, -1)

    def test_round_robin_and_slot_policy(self):
        self.start(routing="round_robin", policy="edf_prefix")
        jobs = [self.wait(self.rt.submit(dict(prompt="same"))) for _ in range(4)]
        self.assertEqual([j.meta["slot"] for j in jobs], [0, 1, 0, 1])
        self.assertTrue(all(call[0] == "edf_prefix" for call in self.backend.calls))

    def test_pressure_still_limits_admission(self):
        self.start(routing="round_robin", monitor=Pressure())
        active = self.hold()
        job = self.wait(self.rt.submit(dict(prompt="waiting")), "queued")
        self.assertNotEqual(job.target, active.meta["slot"])
        self.backend.resume.set()
        self.wait(job)
        self.assertTrue(active.ended)
        self.assertGreaterEqual(job.started, active.ended)

    def test_active_and_queued_load(self):
        self.start(routing="cache_aware", routing_slack=1)
        active = self.hold()
        queued = self.wait(self.rt.submit(dict(prompt="hold one")), "queued")
        self.assertEqual(queued.target, active.meta["slot"])
        other = self.wait(self.rt.submit(dict(prompt="hold two")))
        self.assertNotEqual(other.meta["slot"], queued.target)
        self.assertEqual(self.rt.status()["slots"][queued.target]["load"], 2)
        self.rt.cancel(queued)
        self.assertEqual(self.rt.status()["slots"][queued.target]["load"], 1)
        self.assertFalse(queued.blocks)
        self.assertNotIn(queued.id, self.backend.calls[-1][2])

    def test_age_guard_wakes_idle_peer(self):
        self.start(routing="cache_only")
        active = self.hold()
        job = self.wait(self.rt.submit(dict(prompt="hold later")), "queued")
        self.assertEqual(job.target, active.meta["slot"])
        with self.rt.cv:
            self.rt.max_wait = 100
            self.rt.cv.notify_all()
        self.wait(job)
        self.assertNotEqual(job.meta["slot"], active.meta["slot"])
        self.assertTrue(job.meta["forced"])

    def check_reassignment(self, error):
        self.start(routing="cache_only")
        active = self.hold()
        job = self.wait(self.rt.submit(dict(prompt="hold later")), "queued")
        self.assertEqual(job.target, active.meta["slot"])
        self.backend.error = error
        if error is None:
            self.rt.cancel(active)
            self.wait(job)
            self.assertTrue(self.rt.status()["slots"][active.meta["slot"]]["busy"])
        self.backend.resume.set()
        self.wait(active, "failed" if error else "cancelled")
        self.wait(job)
        self.assertNotEqual(job.meta["slot"], active.meta["slot"])
        state = self.rt.status()["slots"][active.meta["slot"]]
        self.assertEqual(state["cached_blocks"], 0)
        self.assertEqual(state["online"], not isinstance(error, SystemExit))

    def test_cancel(self):
        self.check_reassignment(None)

    def test_error(self):
        self.check_reassignment(BackendError("backend_timeout"))

    def test_worker_exit(self):
        self.check_reassignment(SystemExit())

    def test_last_worker_exit(self):
        self.start(workers=1, routing="cache_aware")
        active = self.hold()
        waiting = self.wait(self.rt.submit(dict(prompt="waiting")), "queued")
        self.backend.error = SystemExit()
        self.backend.resume.set()
        self.wait(active, "failed")
        self.wait(waiting, "failed")
        later = self.wait(self.rt.submit(dict(prompt="later")), "failed")
        self.assertEqual(waiting.error, "backend_unavailable")
        self.assertEqual(later.error, waiting.error)

    def test_http(self):
        backend = Stub()
        routed(backend, backend.started, backend.resume)


class ConfigurationTests(unittest.TestCase):
    def test_runtime_rejects_bad_options(self):
        for options in (dict(routing="unknown"), dict(routing_slack=True), dict(routing_slack=-1),
                        dict(routing_block_size=0), dict(routing_blocks=32769)):
            with self.subTest(options=options), self.assertRaises(Invalid):
                Runtime(Stub(), **options)

    @patch.dict(cli.os.environ, KERN8_TOKEN=KEY)
    @patch.object(cli, "serve")
    def test_cli(self, serve):
        for flag, value in (("--routing", "prefix"), ("--routing-block-size", "0"),
                            ("--routing-blocks", "32769"), ("--routing-slack", "-1"),
                            ("--routing-slack", "1.5")):
            with patch.object(sys, "argv", ["kern8", "serve", flag, value]), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exc:
                    cli.main()
                self.assertEqual(exc.exception.code, 2)
        args = ["kern8", "serve", "--routing", "cache_aware", "--routing-block-size", "8",
                "--routing-blocks", "32", "--routing-slack", "0"]
        serve.assert_not_called()
        with patch.object(sys, "argv", ["kern8", "serve"]):
            cli.main()
            self.assertEqual(serve.call_args.args[0].routing, "off")
        with patch.object(sys, "argv", args):
            cli.main()
            parsed = serve.call_args.args[0]
            self.assertEqual((parsed.routing, parsed.routing_block_size, parsed.routing_blocks,
                              parsed.routing_slack), ("cache_aware", 8, 32, 0))


if __name__ == "__main__":
    unittest.main()
