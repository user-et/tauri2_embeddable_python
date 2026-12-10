import json, struct, threading
from typing import Any, BinaryIO
MAX_FRAME_SIZE = 1024 * 1024
_HEADER = struct.Struct("<I")

class ProtocolError(ValueError):
    pass

def read_exact(stream: BinaryIO, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise EOFError if not data else ProtocolError("Truncated frame")
        data.extend(chunk)
    return bytes(data)

def read_frame(stream: BinaryIO) -> dict[str, Any]:
    size = _HEADER.unpack(read_exact(stream, _HEADER.size))[0]
    if not 0 < size <= MAX_FRAME_SIZE:
        raise ProtocolError(f"Invalid frame size: {size}")
    try:
        message = json.loads(read_exact(stream, size), parse_constant=lambda value: (_ for _ in ()).throw(ProtocolError(f"Invalid JSON number: {value}")))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProtocolError(f"Invalid JSON frame: {error}") from error
    if not isinstance(message, dict):
        raise ProtocolError("A frame must contain a JSON object")
    return message

def encode_frame(message: dict[str, Any]) -> bytes:
    try:
        payload = json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError) as error:
        raise ProtocolError(f"Invalid JSON payload: {error}") from error
    if not 0 < len(payload) <= MAX_FRAME_SIZE:
        raise ProtocolError(f"Invalid outgoing frame size: {len(payload)}")
    return _HEADER.pack(len(payload)) + payload

def write_frame(stream: BinaryIO, message: dict[str, Any]) -> None:
    stream.write(encode_frame(message))
    stream.flush()

class ThreadSafeWriter:
    def __init__(self, stream: BinaryIO):
        self.stream = stream
        self.lock = threading.Lock()
    def send(self, kind: str, request_id: str | None, payload: dict[str, Any] | None = None) -> None:
        message = {"v": 1, "request_id": request_id, "type": kind, "payload": payload or {}}
        with self.lock:
            write_frame(self.stream, message)
