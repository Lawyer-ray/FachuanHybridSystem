//! Pure-logic core for the Linux native shell: models, auth, HTTP/SSE clients,
//! transcript mapping, event accumulation and the shared copilot store.

pub mod api;
pub mod auth;
pub mod error;
pub mod live_api;
pub mod models;
pub mod sse;
pub mod store;
pub mod stream_accumulator;
pub mod transcript;

#[cfg(test)]
pub(crate) mod test_util;

pub use api::APIClient;
pub use auth::{AuthManager, TokenStore};
pub use error::FachuanError;
pub use live_api::{CopilotAPI, LiveCopilotAPI};
pub use models::*;
pub use store::{CopilotStore, StoreEvent};
pub use stream_accumulator::StreamAccumulator;
pub use transcript::Transcript;
