//! `text/event-stream` incremental decoder and reqwest response adapter.

use std::collections::VecDeque;
use std::future::Future;
use std::pin::Pin;

use futures_util::stream::BoxStream;
use futures_util::StreamExt;

use crate::error::FachuanError;
use crate::models::{AgentStreamEvent, SSEFrame};

/// Future that produces a replayed HTTP response after a 401 refresh.
pub type SseRetryFuture =
    Pin<Box<dyn Future<Output = Result<reqwest::Response, FachuanError>> + Send>>;
/// One-shot callback that refreshes credentials and replays the SSE request.
pub type SseRetry = Box<dyn FnOnce() -> SseRetryFuture + Send>;

/// Incremental SSE frame parser. Bytes are assembled into lines at `0x0A`, so
/// multi-byte UTF-8 characters split across network chunks are decoded only
/// after the whole line is available.
#[derive(Default)]
pub struct SseDecoder {
    line_bytes: Vec<u8>,
    parser: SseFrameParser,
}

impl SseDecoder {
    pub fn new() -> Self {
        Self::default()
    }

    /// Feed arbitrary byte chunks; returns any frames completed by this chunk.
    pub fn push(&mut self, chunk: &[u8]) -> Vec<SSEFrame> {
        let mut frames = Vec::new();
        for &byte in chunk {
            if byte == 0x0A {
                let line = decode_line(&self.line_bytes);
                if let Some(frame) = self.parser.consume(&line) {
                    frames.push(frame);
                }
                self.line_bytes.clear();
            } else {
                self.line_bytes.push(byte);
            }
        }
        frames
    }

    /// Flush an unterminated final line and any residual frame at EOF.
    pub fn finish(&mut self) -> Vec<SSEFrame> {
        let mut frames = Vec::new();
        if !self.line_bytes.is_empty() {
            let line = decode_line(&self.line_bytes);
            if let Some(frame) = self.parser.consume(&line) {
                frames.push(frame);
            }
            self.line_bytes.clear();
        }
        if let Some(frame) = self.parser.finish() {
            frames.push(frame);
        }
        frames
    }
}

#[derive(Default)]
struct SseFrameParser {
    frame_id: Option<i64>,
    data_lines: Vec<String>,
}

impl SseFrameParser {
    fn consume(&mut self, line: &str) -> Option<SSEFrame> {
        if line.is_empty() {
            return self.dispatch();
        }
        if line.starts_with(':') {
            return None;
        }
        let (field, value) = match line.split_once(':') {
            Some((field, rest)) => (
                field,
                rest.strip_prefix(' ').unwrap_or(rest),
            ),
            None => (line, ""),
        };
        match field {
            "id" => {
                if let Ok(parsed) = value.trim().parse::<i64>() {
                    self.frame_id = Some(parsed);
                }
            }
            "data" => self.data_lines.push(value.to_string()),
            // The frame type comes from the JSON `type` field; ignore `event:`.
            _ => {}
        }
        None
    }

    fn finish(&mut self) -> Option<SSEFrame> {
        self.dispatch()
    }

    /// Malformed frames are skipped without terminating the stream.
    fn dispatch(&mut self) -> Option<SSEFrame> {
        if self.data_lines.is_empty() {
            self.frame_id = None;
            return None;
        }
        let payload = self.data_lines.join("\n");
        let id = self.frame_id.take();
        self.data_lines.clear();
        match AgentStreamEvent::parse(&payload) {
            Ok(event) => Some(SSEFrame { id, event }),
            Err(_) => None,
        }
    }
}

fn decode_line(bytes: &[u8]) -> String {
    let slice = if bytes.last() == Some(&0x0D) {
        &bytes[..bytes.len() - 1]
    } else {
        bytes
    };
    let mut line = String::from_utf8_lossy(slice).into_owned();
    if let Some(stripped) = line.strip_prefix('\u{feff}') {
        line = stripped.to_string();
    }
    line
}

/// Validate the response status, optionally refresh+replay once on 401, and
/// turn the successful response body into a stream of `SSEFrame`.
pub async fn parse_sse_stream(
    response: reqwest::Response,
    mut retry: Option<SseRetry>,
) -> Result<BoxStream<'static, Result<SSEFrame, FachuanError>>, FachuanError> {
    let mut current = response;
    loop {
        let status = current.status();
        if status.is_success() {
            return Ok(stream_from_response(current));
        }
        let body = read_error_body(current).await;
        if status.as_u16() == 401 {
            if let Some(retry_fn) = retry.take() {
                current = retry_fn().await?;
                continue;
            }
            // Second 401 after a successful refresh replay: surface Unauthorized
            // (same semantics as the JSON client) so the UI can return to login.
            return Err(FachuanError::Unauthorized);
        }
        return Err(FachuanError::Http {
            status: status.as_u16(),
            body: crate::error::truncate_utf8_bytes(&body, 2000),
        });
    }
}

async fn read_error_body(response: reqwest::Response) -> Vec<u8> {
    let mut stream = response.bytes_stream();
    let mut out = Vec::new();
    while let Some(chunk) = stream.next().await {
        match chunk {
            Ok(bytes) => {
                out.extend_from_slice(&bytes);
                if out.len() >= 2048 {
                    out.truncate(2048);
                    break;
                }
            }
            Err(_) => break,
        }
    }
    out
}

fn stream_from_response(
    response: reqwest::Response,
) -> BoxStream<'static, Result<SSEFrame, FachuanError>> {
    let bytes = response.bytes_stream();
    let state = (
        SseDecoder::new(),
        bytes,
        VecDeque::<SSEFrame>::new(),
        false,
    );
    futures_util::stream::unfold(
        state,
        |(mut decoder, mut stream, mut queue, mut done)| async move {
            loop {
                if let Some(frame) = queue.pop_front() {
                    return Some((Ok(frame), (decoder, stream, queue, done)));
                }
                if done {
                    return None;
                }
                match stream.next().await {
                    Some(Ok(chunk)) => {
                        queue.extend(decoder.push(&chunk));
                    }
                    Some(Err(error)) => {
                        done = true;
                        return Some((
                            Err(FachuanError::Network(error.to_string())),
                            (decoder, stream, queue, done),
                        ));
                    }
                    None => {
                        done = true;
                        queue.extend(decoder.finish());
                        if queue.is_empty() {
                            return None;
                        }
                    }
                }
            }
        },
    )
    .boxed()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sse_lines(frames: &[&str]) -> Vec<u8> {
        frames.join("").into_bytes()
    }

    #[test]
    fn decoder_handles_utf8_split_across_chunks() {
        let payload = sse_lines(&[
            "id: 42\r\n",
            "data: {\"type\":\"delta\",\"content\":\"你好，世界\"}\r\n",
            "\r\n",
        ]);
        // Split inside a multi-byte Chinese character.
        let split_points = [1usize, 30, 31, 32, 50];
        let mut decoder = SseDecoder::new();
        let mut frames = Vec::new();
        let mut prev = 0;
        for point in split_points {
            if point <= payload.len() {
                frames.extend(decoder.push(&payload[prev..point]));
                prev = point;
            }
        }
        frames.extend(decoder.push(&payload[prev..]));
        frames.extend(decoder.finish());
        assert_eq!(frames.len(), 1);
        assert_eq!(frames[0].id, Some(42));
        assert_eq!(frames[0].event.event_type, "delta");
        assert_eq!(frames[0].event.content.as_deref(), Some("你好，世界"));
    }

    #[test]
    fn decoder_byte_by_byte_matches_whole_chunk() {
        let payload = sse_lines(&[
            "data: {\"type\":\"thinking\",\"content\":\"思考\"}\n",
            "\n",
            "data: {\"type\":\"done\",\"message_id\":7}\n",
            "\n",
        ]);
        let mut whole = SseDecoder::new();
        let frames_whole = {
            let mut frames = whole.push(&payload);
            frames.extend(whole.finish());
            frames
        };
        let mut bytewise = SseDecoder::new();
        let mut frames_bytewise = Vec::new();
        for byte in &payload {
            frames_bytewise.extend(bytewise.push(&[*byte]));
        }
        frames_bytewise.extend(bytewise.finish());
        assert_eq!(frames_whole, frames_bytewise);
        assert_eq!(frames_whole.len(), 2);
        assert_eq!(frames_whole[0].event.event_type, "thinking");
        assert_eq!(frames_whole[1].event.message_id, Some(7));
    }

    #[test]
    fn decoder_joins_multiple_data_lines_with_newline() {
        // Split the JSON object across two data lines.
        let payload = sse_lines(&[
            "data: {\"type\":\"delta\",\n",
            "data: \"content\":\"多行\"}\n",
            "\n",
        ]);
        let mut decoder = SseDecoder::new();
        let mut frames = decoder.push(&payload);
        frames.extend(decoder.finish());
        assert_eq!(frames.len(), 1);
        assert_eq!(frames[0].event.event_type, "delta");
        assert_eq!(frames[0].event.content.as_deref(), Some("多行"));
    }

    #[test]
    fn decoder_strips_bom_crlf_and_ignores_comments_and_event_lines() {
        let payload = sse_lines(&[
            "\u{feff}: keep-alive comment\r\n",
            "event: message\r\n",
            "id: 9\r\n",
            "data:{\"type\":\"citations\",\"citations\":[]}\r\n",
            "\r\n",
        ]);
        let mut decoder = SseDecoder::new();
        let mut frames = decoder.push(&payload);
        frames.extend(decoder.finish());
        assert_eq!(frames.len(), 1);
        assert_eq!(frames[0].id, Some(9));
        assert_eq!(frames[0].event.event_type, "citations");
    }

    #[test]
    fn decoder_flushes_residual_frame_at_eof() {
        let payload = b"data: {\"type\":\"done\",\"finish_reason\":\"ok\"}".to_vec();
        let mut decoder = SseDecoder::new();
        let mut frames = decoder.push(&payload);
        assert!(frames.is_empty());
        frames.extend(decoder.finish());
        assert_eq!(frames.len(), 1);
        assert_eq!(frames[0].event.event_type, "done");
        assert_eq!(frames[0].event.finish_reason.as_deref(), Some("ok"));
    }

    #[test]
    fn decoder_skips_malformed_frames_and_keeps_stream() {
        let payload = sse_lines(&[
            "data: not-json\n",
            "\n",
            "data: {\"type\":\"delta\",\"content\":\"ok\"}\n",
            "\n",
        ]);
        let mut decoder = SseDecoder::new();
        let mut frames = decoder.push(&payload);
        frames.extend(decoder.finish());
        assert_eq!(frames.len(), 1);
        assert_eq!(frames[0].event.content.as_deref(), Some("ok"));
    }

    #[test]
    fn decoder_resets_frame_id_on_empty_event_boundary() {
        let payload = sse_lines(&[
            "id: 3\n",
            "\n",
            "data: {\"type\":\"meta\"}\n",
            "\n",
        ]);
        let mut decoder = SseDecoder::new();
        let mut frames = decoder.push(&payload);
        frames.extend(decoder.finish());
        assert_eq!(frames.len(), 1);
        assert_eq!(frames[0].id, None);
        assert_eq!(frames[0].event.event_type, "meta");
    }

    #[test]
    fn decoder_parses_multiple_frames_in_single_chunk() {
        let payload = sse_lines(&[
            "id: 1\ndata: {\"type\":\"delta\",\"content\":\"a\"}\n\n",
            "id: 2\ndata: {\"type\":\"delta\",\"content\":\"b\"}\n\n",
        ]);
        let mut decoder = SseDecoder::new();
        let mut frames = decoder.push(&payload);
        frames.extend(decoder.finish());
        assert_eq!(frames.len(), 2);
        assert_eq!(frames[0].id, Some(1));
        assert_eq!(frames[1].id, Some(2));
        assert_eq!(frames[1].event.content.as_deref(), Some("b"));
    }
}
