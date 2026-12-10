import io, struct, sys, threading, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python-src"))
from demo_fit import FitCancelled, run_fit
from protocol import MAX_FRAME_SIZE, ProtocolError, ThreadSafeWriter, encode_frame, read_frame, write_frame

class ChunkedReader(io.BytesIO):
    def read(self, size: int = -1) -> bytes: return super().read(1 if size else size)

class ProtocolTests(unittest.TestCase):
    def test_round_trip_unicode_and_little_endian_header(self) -> None:
        message = {"v": 1, "request_id": "请求-1", "type": "fit", "payload": {"ok": True}}
        encoded = encode_frame(message)
        self.assertEqual(struct.unpack("<I", encoded[:4])[0], len(encoded) - 4)
        stream = io.BytesIO(); write_frame(stream, message); stream.seek(0)
        self.assertEqual(read_frame(stream), message)
    def test_partial_reads_and_coalesced_frames(self) -> None:
        first = {"v": 1, "request_id": "1", "type": "fit", "payload": {}}
        second = {"v": 1, "request_id": "2", "type": "shutdown", "payload": {}}
        stream = ChunkedReader(encode_frame(first) + encode_frame(second))
        self.assertEqual(read_frame(stream), first); self.assertEqual(read_frame(stream), second)
        with self.assertRaises(EOFError): read_frame(stream)
    def test_rejects_bad_frames(self) -> None:
        cases = [b"\0" * 4, struct.pack("<I", MAX_FRAME_SIZE + 1), b"\x05\0\0\0abc"]
        cases += [struct.pack("<I", len(payload)) + payload for payload in (b"not-json", b"[]", b'{"value":NaN}')]
        for data in cases:
            with self.subTest(data=data), self.assertRaises(ProtocolError): read_frame(io.BytesIO(data))
    def test_rejects_non_finite_and_oversized_outgoing_frames(self) -> None:
        for number in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(number=number), self.assertRaises(ProtocolError): encode_frame({"value": number})
        with self.assertRaises(ProtocolError): encode_frame({"value": "x" * MAX_FRAME_SIZE})
    def test_writer_serializes_complete_frames(self) -> None:
        stream = io.BytesIO(); writer = ThreadSafeWriter(stream)
        threads = [threading.Thread(target=lambda i=i: writer.send("progress", str(i), {})) for i in range(20)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        stream.seek(0)
        self.assertEqual({read_frame(stream)["request_id"] for _ in threads}, {str(i) for i in range(20)})

class FitTests(unittest.TestCase):
    def test_fit_returns_stable_quadratic(self) -> None:
        updates = []
        result = run_fit({"points": 40, "steps": 5, "step_ms": 0}, threading.Event(),
                         lambda done, total: updates.append((done, total)))
        self.assertEqual(len(updates), 5); self.assertEqual(result["points"], 40)
        self.assertAlmostEqual(result["coefficients"][0], 0.8, delta=0.03)
        self.assertAlmostEqual(result["coefficients"][1], -1.4, delta=0.03)
        self.assertLess(result["rmse"], 0.06)
    def test_cancellation_and_invalid_options(self) -> None:
        cancelled = threading.Event(); cancelled.set()
        with self.assertRaises(FitCancelled): run_fit({"steps": 5, "step_ms": 0}, cancelled, lambda *_: None)
        with self.assertRaises(ValueError): run_fit({"points": 1}, threading.Event(), lambda *_: None)

if __name__ == "__main__": unittest.main()


