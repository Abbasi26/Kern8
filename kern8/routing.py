"""Slot assignment. The runtime serializes choices and cache updates under its condition."""
from array import array
from collections import OrderedDict
from hashlib import blake2b


ROUTING = ("off", "round_robin", "cache_only", "cache_aware")
BLOCK_SIZE = 16
BLOCKS = 256
SLACK = 1


def prefix_blocks(ids, block_size=BLOCK_SIZE, capacity=BLOCKS):
    """Fingerprint each complete prefix once, outside the queue lock."""
    limit = block_size * capacity
    if isinstance(ids, bytes):
        data = ids[:limit]
        digest = blake2b(b"bytes", digest_size=16)
        stride = block_size
    else:
        data = array("i", ids[:limit])
        digest = blake2b(b"tokens", digest_size=16)
        stride = block_size * data.itemsize
    buf = memoryview(data).cast("B")
    keys = []
    for end in range(stride, len(buf) + 1, stride):
        digest.update(buf[end-stride:end])
        keys.append(digest.digest())
    return tuple(keys)


class PrefixIndex:
    def __init__(self, capacity):
        if capacity < 1:
            raise ValueError("invalid_routing_blocks")
        self.capacity = capacity
        self._blocks = OrderedDict()

    def __len__(self):
        return len(self._blocks)

    def clear(self):
        self._blocks.clear()

    def overlap(self, keys):
        # Probing other slots must not change their eviction order.
        for i, key in enumerate(keys):
            if key not in self._blocks:
                return i
        return len(keys)

    def record(self, keys):
        # Keep parents newer than their descendants, even for oversized prompts.
        for key in reversed(keys[:self.capacity]):
            self._blocks[key] = None
            self._blocks.move_to_end(key)
            if len(self._blocks) > self.capacity:
                self._blocks.popitem(last=False)


class Router:
    def __init__(self, policy, workers, block_size=BLOCK_SIZE, blocks=BLOCKS, slack=SLACK):
        if policy not in ROUTING[1:]:
            raise ValueError("invalid_routing")
        self.policy, self.block_size, self.capacity, self.slack = policy, block_size, blocks, slack
        self.indexes = [PrefixIndex(blocks) for _ in range(workers)]
        self.cursor = 0

    def prepare(self, tokens, messages):
        ids = getattr(tokens, "tokens", None)
        if ids:
            # The native pointer has no bounds of its own.
            ids = ids[:min(tokens.length, self.block_size * self.capacity)]
        elif isinstance(tokens, (tuple, list)):
            ids = tokens
        else:
            # Message validation excludes NUL. Byte keys cannot match token keys.
            ids = b"".join(m["role"].encode() + b"\0" + m["content"].encode() + b"\0"
                           for m in messages)
        return prefix_blocks(ids, self.block_size, self.capacity), getattr(tokens, "length", len(ids))

    def choose(self, keys, loads):
        """Loads map available slot indices to active plus waiting requests."""
        if self.policy == "round_robin":
            n = len(self.indexes)
            slot = min(loads, key=lambda i: (i - self.cursor) % n)
            self.cursor = (slot + 1) % n
            return slot
        candidates = loads
        if self.policy == "cache_aware":
            ceiling = min(loads.values()) + self.slack
            candidates = [i for i in loads if loads[i] <= ceiling]
        return min(candidates, key=lambda i: (-self.indexes[i].overlap(keys), loads[i], i))
