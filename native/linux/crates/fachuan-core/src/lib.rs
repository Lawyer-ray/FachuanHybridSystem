//! Pure-logic core for the Linux native shell: models, auth, HTTP/SSE clients,
//! transcript mapping, event accumulation, domain helpers and the shared copilot store.

pub mod api;
pub mod auth;
pub mod background_model;
pub mod case_deadline;
pub mod chat_layout;
pub mod chat_scroll;
pub mod conflict_check;
pub mod cross_device;
pub mod docx_export;
pub mod command_palette;
pub mod context_menu;
pub mod device_tool;
pub mod legal_citation;
pub mod mcp;
pub mod multi_lane;
pub mod nudge;
pub mod turn_outline;
pub mod citation_view;
pub mod diff_model;
pub mod draft;
pub mod draft_book;
pub mod deployment;
pub mod draft_storage;
pub mod error;
pub mod live_api;
pub mod log_redaction;
pub mod markdown;
pub mod message_actions;
pub mod mention;
pub mod models;
pub mod outgoing_builder;
pub mod pinyin;
pub mod plain_text;
pub mod pseudonym;
pub mod run_registry;
pub mod session_export;
pub mod session_filter;
pub mod session_find;
pub mod session_tree;
pub mod slash_command;
pub mod smooth_stream;
pub mod snapshot_timeline;
pub mod sse;
pub mod store;
pub mod stream_accumulator;
pub mod task_monitor;
pub mod tool_content;
pub mod tool_redaction;
pub mod tool_view;
pub mod transcript;
pub mod transcript_reconciler;
pub mod xlsx;

#[cfg(test)]
pub(crate) mod test_util;

pub use api::APIClient;
pub use auth::{AuthManager, TokenStore};
pub use deployment::{
    debug_local_enabled, resolve_api_base_url, resolve_web_url, validate_deployment_url,
    DeploymentUrlIssue, ResolvedApiBaseUrl, ResolvedWebUrl, LOCAL_API_BASE_URL, LOCAL_WEB_URL,
    PRODUCTION_API_BASE_URL, PRODUCTION_WEB_URL,
};
pub use draft_storage::{
    probe_keyring_status, AccountNamespace, DraftStorage, DraftStorageError, EncryptedDraftStorage,
    FileDraftStorage, KeyringStatus,
};
pub use error::FachuanError;
pub use live_api::{CopilotAPI, LiveCopilotAPI};
pub use models::*;
pub use session_filter::SessionQuickFilter;
pub use session_tree::{SessionGroupKind, SessionGroupNode, SessionTreeBuilder};
pub use store::{CopilotStore, StoreEvent};
pub use stream_accumulator::StreamAccumulator;
pub use transcript::Transcript;
