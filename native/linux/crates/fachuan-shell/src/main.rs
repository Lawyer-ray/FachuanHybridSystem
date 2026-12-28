mod a11y;
mod actions;
mod app;
mod bot_tab;
mod command_palette;
mod composer;
mod dialogs;
mod export_dialog;
mod folder_sheet;
mod log_view;
mod logging;
mod login_view;
mod message_view;
mod parity;
mod session_local;
mod session_sidebar;
mod settings;
mod skill_drawer;
mod task_center;
mod theme;
mod web_bridge;
mod web_tab;

use std::sync::Arc;

use fachuan_core::{AuthManager, CopilotStore, LiveCopilotAPI, StoreEvent};
use gtk4::glib;
use gtk4::prelude::*;

fn main() -> glib::ExitCode {
    logging::init();
    tracing::info!(version = env!("CARGO_PKG_VERSION"), "starting Fachuan Linux client");

    let settings = settings::Settings::load();
    let api_base = settings.api_base_url.clone();
    let web_url = settings.web_url.clone();

    #[cfg(debug_assertions)]
    let dev_login = std::env::var("FACHUAN_DEV_LOGIN").ok().and_then(|raw| {
        let (username, password) = raw.split_once(':')?;
        if username.is_empty() || password.is_empty() {
            None
        } else {
            Some((username.to_string(), password.to_string()))
        }
    });
    #[cfg(not(debug_assertions))]
    let dev_login: Option<(String, String)> = None;

    let runtime = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()
        .expect("failed to start tokio runtime");

    let auth = AuthManager::new(&api_base);
    let api = LiveCopilotAPI::new(&api_base, auth.clone());
    let (store_tx, store_rx) = async_channel::unbounded::<StoreEvent>();
    let store = CopilotStore::new(api.clone(), store_tx);
    store.set_runtime_handle(runtime.handle().clone());

    let ctx = Arc::new(app::AppContext::new(
        runtime,
        auth,
        store,
        api,
        store_rx,
        api_base,
        web_url,
        dev_login,
        settings,
    ));
    let application = app::build_application(ctx);
    application.run()
}
