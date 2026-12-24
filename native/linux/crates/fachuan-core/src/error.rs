//! Error type shared by every `fachuan-core` module.

/// Errors surfaced by auth / API / SSE layers.
///
/// `Http::body` is retained only for debugging (bounded to 2000 bytes). Its
/// `Display` intentionally omits the body so UI code can show the error without
/// echoing server payloads.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum FachuanError {
    #[error("登录已过期，请重新登录")]
    Unauthorized,
    #[error("请求失败（HTTP {status}）")]
    Http { status: u16, body: String },
    #[error("服务器返回了无法识别的响应")]
    InvalidResponse,
    // The payload is kept for debugging only; `Display` never echoes it so a
    // malformed server body cannot leak into UI text or logs.
    #[error("服务器返回了无法识别的响应")]
    Decoding(String),
    #[error("网络错误：{0}")]
    Network(String),
    #[error("已取消")]
    Cancelled,
}

impl FachuanError {
    /// 是否值得让用户点「重试」：仅网络类与 408/429/500/502/503/504（限可重试的网关与限流码）视为可重试。
    pub fn is_retryable(&self) -> bool {
        match self {
            FachuanError::Network(_) => true,
            FachuanError::Http { status, .. } => {
                matches!(*status, 408 | 429 | 500 | 502 | 503 | 504)
            }
            _ => false,
        }
    }
}

/// Decode at most `max` bytes of a body as UTF-8 without splitting a character.
pub(crate) fn truncate_utf8_bytes(bytes: &[u8], max: usize) -> String {
    let mut end = bytes.len().min(max);
    while end > 0 && std::str::from_utf8(&bytes[..end]).is_err() {
        end -= 1;
    }
    String::from_utf8_lossy(&bytes[..end]).into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 408/429/500/502/503/504 与网络错误可重试，其余（包括 501）与鉴权/解码/取消类不可重试。
    #[test]
    fn is_retryable_classifies_transient_errors_only() {
        let http = |status: u16| FachuanError::Http {
            status,
            body: String::new(),
        };
        assert!(http(500).is_retryable());
        assert!(http(502).is_retryable());
        assert!(http(503).is_retryable());
        assert!(http(504).is_retryable());
        assert!(http(408).is_retryable());
        assert!(http(429).is_retryable());
        assert!(!http(400).is_retryable());
        // 501 Not Implemented 不会因为重试就变好，不能归入可重试集。
        assert!(!http(501).is_retryable());
        assert!(!http(401).is_retryable());
        assert!(!http(404).is_retryable());
        assert!(!FachuanError::Unauthorized.is_retryable());
        assert!(!FachuanError::InvalidResponse.is_retryable());
        assert!(!FachuanError::Decoding("x".to_string()).is_retryable());
        assert!(FachuanError::Network("x".to_string()).is_retryable());
        assert!(!FachuanError::Cancelled.is_retryable());
    }
}
