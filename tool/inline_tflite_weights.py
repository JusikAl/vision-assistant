"""Check that a .tflite keeps its weights where Android reads them, or fix it.

Newer converters store large weights after the flatbuffer (Buffer.offset and
Buffer.size in the TFLite schema; the INT8 exports of the detector had 95 such
buffers). The C API of LiteRT 1.4.0, which the app uses, leaves these tensors
empty: the model loads, then the first inference fails with "Input tensor N
lacks data". The Python runtime reads them, so a check on a PC does not show it.

    python tool/inline_tflite_weights.py model.tflite                  # exit 1 if it would fail
    python tool/inline_tflite_weights.py model.tflite --out fixed.tflite

The rewrite moves the same bytes into the flatbuffer; nothing is converted.
"""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

MODEL_BUFFERS, BUFFER_OFFSET, BUFFER_SIZE = 4, 1, 2  # field numbers in schema.fbs


def external_buffers(data: bytes) -> int:
    """Buffers whose bytes lie outside the flatbuffer. Standard library only."""
    if data[4:8] != b"TFL3":
        raise ValueError("not a .tflite model")

    def field(table: int, number: int) -> int | None:
        vtable = table - struct.unpack_from("<i", data, table)[0]
        slot = 4 + 2 * number
        if slot >= struct.unpack_from("<H", data, vtable)[0]:
            return None
        offset = struct.unpack_from("<H", data, vtable + slot)[0]
        return table + offset if offset else None

    def follow(position: int) -> int:
        return position + struct.unpack_from("<I", data, position)[0]

    buffers = field(follow(0), MODEL_BUFFERS)
    if buffers is None:
        return 0
    vector = follow(buffers)
    count = 0
    for i in range(struct.unpack_from("<I", data, vector)[0]):
        buffer = follow(vector + 4 + 4 * i)
        at, size = field(buffer, BUFFER_OFFSET), field(buffer, BUFFER_SIZE)
        if at is not None and size is not None and struct.unpack_from("<Q", data, size)[0]:
            count += 1
    return count


def inline(data: bytes) -> bytes:
    import flatbuffers
    import numpy as np
    from ai_edge_litert import schema_py_generated as schema

    model = schema.ModelT.InitFromObj(schema.Model.GetRootAsModel(data, 0))
    for buffer in model.buffers:
        if buffer.size:
            buffer.data = np.frombuffer(data, np.uint8, buffer.size, buffer.offset).copy()
            buffer.offset = buffer.size = 0
    builder = flatbuffers.Builder(len(data) + 1024)
    builder.Finish(model.Pack(builder), b"TFL3")
    return bytes(builder.Output())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("model", type=Path)
    parser.add_argument("--out", type=Path, help="write the model with its weights inside")
    args = parser.parse_args(argv)
    data = args.model.read_bytes()
    external = external_buffers(data)
    if args.out:
        data = inline(data)
        if external_buffers(data):
            raise SystemExit("the rewritten model still has external weights")
        args.out.write_bytes(data)
        print(f"{args.out}: moved {external} weight buffers inside, {len(data)} bytes")
        return 0
    print(f"{args.model}: {external} weight buffers outside the flatbuffer"
          + (" - Android cannot run it" if external else ""))
    return 1 if external else 0


if __name__ == "__main__":
    sys.exit(main())
