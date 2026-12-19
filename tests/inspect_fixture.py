"""Read the pinned CI GGUF's metadata to make the exact numerical fixture visible."""
from pathlib import Path
import struct
import sys

with Path(sys.argv[1]).open('rb') as file:
    def unpack(fmt):
        return struct.unpack('<'+fmt, file.read(struct.calcsize('<'+fmt)))[0]

    def string():
        return file.read(unpack('Q')).decode('utf-8',errors='replace')

    def value(kind):
        if kind==8:
            return string()
        if kind==9:
            subtype, count = unpack('I'), unpack('Q')
            return [value(subtype) for _ in range(count)]
        return unpack("BbHhIif?xxQqd"[kind])

    assert file.read(4)==b'GGUF'
    version,n,k=unpack('I'),unpack('Q'),unpack('Q')
    print("GGUF",version,n,k)
    for _ in range(k):
        key=string()
        data=value(unpack('I'))
        if isinstance(data,list):
            print(key,len(data),data[:5],data[-5:])
                if key=='tokenizer.ggml.tokens': print('empty',data.count(''), 'byte fallback',sum('<0x%02X>'%i in data for i in range(256)))
        else:
            print(key,str(data)[:160])
    for _ in range(n):
        name=string()
        shape=[unpack('Q') for _ in range(unpack('I'))]
        kind,offset=unpack('I'),unpack('Q')
        print(name,shape,kind,offset)
