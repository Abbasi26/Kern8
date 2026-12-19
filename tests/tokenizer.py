"""Check actual IDs from the shipped C ABI with GGUF metadata overrides."""
import ctypes as c
from pathlib import Path
import struct
import sys
import tempfile

lib = c.CDLL(str(Path(sys.argv[1]).resolve()))
ptr, u, i = c.c_void_p, c.c_uint32, c.c_int32
lib.k8n_open.argtypes = [c.c_char_p, c.POINTER(u), c.POINTER(ptr)]
lib.k8n_close.argtypes = [ptr]
lib.k8n_close.restype = None
lib.k8n_tokenize.argtypes = [ptr, c.c_char_p, c.c_int, c.POINTER(i), u, c.POINTER(u)]
cfg = (u*7)(28, 128, 1, 0, 0, 0, 0)
raw = Path(sys.argv[2]).read_bytes()


def field(name, value):
    key = ('tokenizer.ggml.' + name).encode()
    return struct.pack('<Q', len(key)) + key + struct.pack('<IB', 7, value)


def variant(path, flags):
    # Insert a whole number of 32-byte blocks, leaving tensor offsets intact.
    extra = b''.join(field(k, v) for k, v in flags)
    pad = (-(len(extra)+20)) % 32 + 32
    extra += struct.pack('<Q', pad) + b'p'*pad + struct.pack('<IQ', 8, 0)
    count = struct.unpack_from('<Q', raw, 16)[0]
    path.write_bytes(raw[:16]+struct.pack('<Q', count+len(flags)+1)+extra+raw[24:])


def encode(engine, text):
    ids, n = (i*128)(), u()
    assert lib.k8n_tokenize(engine, text.encode(), 0, ids, 128, c.byref(n)) == 0
    return list(ids[:n.value])


with tempfile.TemporaryDirectory(dir='.') as tmp:
    path = Path(tmp)/'variant.gguf'
    engine = ptr()
    assert lib.k8n_open(sys.argv[2].encode(), cfg, c.byref(engine)) == 0
    # Compare complete vectors, including leading and embedded whitespace.
    inputs = ['ab', ' Grüße\nWelt', '🌍']
    expected = {s: encode(engine, s) for s in inputs}
    lib.k8n_close(engine)
    for bos in (0, 1):
        for space in (0, 1):
            for eos in (0, 1):
                variant(path, [('add_bos_token', bos), ('add_space_prefix', space),
                               ('add_eos_token', eos)])
                assert lib.k8n_open(str(path).encode(), cfg, c.byref(engine)) == 0
                for text in inputs:
                    actual = encode(engine, text if space else ' '+text)
                    assert actual == expected[text][1-bos:] + [2]*eos
                if not space:
                    assert encode(engine, '🌍') == [1]*bos + [3+b for b in '🌍'.encode()] + [2]*eos
                lib.k8n_close(engine)
    for flags in [[('add_bos_token', 2)], [('add_space_prefix', 0)]*2,
                  [('remove_extra_whitespaces', 1)]]:
        variant(path, flags)
        assert lib.k8n_open(str(path).encode(), cfg, c.byref(engine)) == 2 and not engine.value
print('BOS, EOS, space prefix, UTF-8 byte IDs and invalid metadata OK')
