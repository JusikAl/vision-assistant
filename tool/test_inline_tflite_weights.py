"""The shipped detector must keep its weights where Android reads them."""
from pathlib import Path

import pytest

import inline_tflite_weights as tool

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", ["yolo11n_rod.tflite", "yolo11n_rod_float.tflite"])
def test_shipped_model_runs_on_android(name):
    assert tool.external_buffers((ROOT / "assets/models" / name).read_bytes()) == 0


def test_external_weights_are_found_and_moved_inside():
    np = pytest.importorskip("numpy")
    flatbuffers = pytest.importorskip("flatbuffers")
    schema = pytest.importorskip("ai_edge_litert.schema_py_generated")

    weights = bytes(range(64))
    outside, inside = schema.BufferT(), schema.BufferT()
    outside.offset, outside.size = 1 << 20, len(weights)  # a placeholder of the same width
    inside.data = np.arange(8, dtype=np.uint8)
    model = schema.ModelT()
    model.version, model.buffers = 3, [schema.BufferT(), outside, inside]

    def pack():
        builder = flatbuffers.Builder(256)
        builder.Finish(model.Pack(builder), b"TFL3")
        return bytes(builder.Output())

    outside.offset = len(pack())
    data = pack() + weights
    assert tool.external_buffers(data) == 1

    fixed = tool.inline(data)
    assert tool.external_buffers(fixed) == 0
    buffers = schema.ModelT.InitFromObj(schema.Model.GetRootAsModel(fixed, 0)).buffers
    assert bytes(buffers[1].data) == weights
    assert bytes(buffers[2].data) == bytes(range(8))


def test_other_files_are_refused():
    with pytest.raises(ValueError):
        tool.external_buffers(b"not a model at all")
