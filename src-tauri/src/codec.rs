use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

pub const MAX_FRAME_SIZE: usize = 1024 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Envelope {
    pub v: u8,
    pub request_id: Option<String>,
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(default)]
    pub payload: Map<String, Value>,
}

impl Envelope {
    pub fn new(kind: impl Into<String>, request_id: Option<String>, payload: Map<String, Value>) -> Self {
        Self { v: 1, request_id, kind: kind.into(), payload }
    }

    pub fn error(request_id: Option<String>, code: &str, message: &str) -> Self {
        let payload = Map::from_iter([("code".into(), Value::String(code.into())), ("message".into(), Value::String(message.into()))]);
        Self::new("error", request_id, payload)
    }

    pub fn encode(&self) -> Result<Vec<u8>, String> {
        let payload = serde_json::to_vec(self).map_err(|e| e.to_string())?;
        if payload.is_empty() || payload.len() > MAX_FRAME_SIZE {
            return Err(format!("Invalid outgoing frame size: {}", payload.len()));
        }
        let header = (payload.len() as u32).to_le_bytes();
        Ok([header.as_slice(), payload.as_slice()].concat())
    }
}

#[derive(Default)]
pub struct FrameDecoder {
    buffer: Vec<u8>,
}

impl FrameDecoder {
    pub fn push(&mut self, chunk: &[u8]) -> Result<Vec<Envelope>, String> {
        self.buffer.extend_from_slice(chunk);
        let mut messages = Vec::new();
        let mut offset = 0;
        loop {
            let remaining = &self.buffer[offset..];
            if remaining.len() < 4 {
                break;
            }
            let size = u32::from_le_bytes(remaining[..4].try_into().unwrap()) as usize;
            if size == 0 || size > MAX_FRAME_SIZE {
                return Err(format!("Invalid incoming frame size: {size}"));
            }
            let end = 4 + size;
            if remaining.len() < end {
                break;
            }
            let message: Envelope = serde_json::from_slice(&remaining[4..end]).map_err(|e| format!("Invalid JSON frame: {e}"))?;
            if message.v != 1 || message.kind.is_empty() {
                return Err("Unsupported protocol version or empty message type".into());
            }
            messages.push(message);
            offset += end;
        }
        if offset > 0 {
            self.buffer.drain(..offset);
        }
        Ok(messages)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn message(id: &str, text: &str) -> Envelope {
        Envelope::new("progress", Some(id.into()), Map::from_iter([("text".into(), Value::String(text.into()))]))
    }

    #[test]
    fn protocol_codec() {
        let expected = message("请求-1", "半帧");
        let encoded = expected.encode().unwrap();
        for split in 0..encoded.len() {
            let mut decoder = FrameDecoder::default();
            assert!(decoder.push(&encoded[..split]).unwrap().is_empty());
            assert_eq!(decoder.push(&encoded[split..]).unwrap(), vec![expected.clone()]);
        }
        let first = message("1", "first");
        let second = message("2", "第二帧");
        let bytes = [first.encode().unwrap(), second.encode().unwrap()].concat();
        assert_eq!(FrameDecoder::default().push(&bytes).unwrap(), vec![first.clone(), second.clone()]);
        let mut decoder = FrameDecoder::default();
        let mut decoded = Vec::new();
        for byte in bytes {
            decoded.extend(decoder.push(&[byte]).unwrap());
        }
        assert_eq!(decoded, vec![first, second]);
        for size in [0_u32, (MAX_FRAME_SIZE + 1) as u32] {
            assert!(FrameDecoder::default().push(&size.to_le_bytes()).unwrap_err().contains("frame size"));
        }
        let mut invalid_json = 3_u32.to_le_bytes().to_vec();
        invalid_json.extend_from_slice(b"bad");
        assert!(FrameDecoder::default().push(&invalid_json).is_err());
        let wrong_version = Envelope { v: 2, ..message("3", "bad") }.encode().unwrap();
        assert!(FrameDecoder::default().push(&wrong_version).is_err());
    }
}
