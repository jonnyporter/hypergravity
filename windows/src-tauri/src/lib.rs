mod desk;
mod desktop;
mod mark;
mod page;
mod sandbox;
mod speech;
mod supervisor;
mod ws_bridge;

use desk::DeskState;
use desktop::capture::CaptureState;
use desktop::DesktopState;
use sandbox::SandboxState;
use speech::SpeechState;
use supervisor::{ApiCall, PublicServerStatus, ServerSupervisor};
use tauri::ipc::Channel;
use tauri::{DragDropEvent, Emitter, Manager, RunEvent, State, WebviewWindow, WindowEvent};
use ws_bridge::{StreamEvent, StreamKind, WsBridge};

struct AppState {
    supervisor: ServerSupervisor,
    ws: WsBridge,
}

fn trusted_url(url: &tauri::Url) -> bool {
    if !url.username().is_empty() || url.password().is_some() {
        return false;
    }

    // What the app brings along: http://tauri.localhost on Windows, tauri://localhost elsewhere.
    #[cfg(windows)]
    let own = ("http", "tauri.localhost");
    #[cfg(not(windows))]
    let own = ("tauri", "localhost");
    if (url.scheme(), url.host_str()) == (own.0, Some(own.1)) && url.port().is_none() {
        return true;
    }

    // Allow the Vite dev server strictly in debug builds.
    #[cfg(debug_assertions)]
    if url.scheme() == "http"
        && url.host_str() == Some("127.0.0.1")
        && url.port() == Some(1420)
    {
        return true;
    }

    false
}

/// Every window of the app shows the same bundled page. Nothing else may ask anything.
fn require_trusted(window: &WebviewWindow) -> Result<(), String> {
    if !desk::is_own_label(window.label()) {
        return Err("Unauthorized window.".to_string());
    }
    let url = window
        .url()
        .map_err(|_| "Origin unavailable.".to_string())?;
    if !trusted_url(&url) {
        return Err("Unauthorized origin.".to_string());
    }
    Ok(())
}

#[tauri::command]
async fn server_status(
    window: WebviewWindow,
    state: State<'_, AppState>,
) -> Result<PublicServerStatus, String> {
    require_trusted(&window)?;
    Ok(state.supervisor.public_status().await)
}

#[tauri::command]
async fn ensure_server_started(
    window: WebviewWindow,
    state: State<'_, AppState>,
) -> Result<PublicServerStatus, String> {
    require_trusted(&window)?;
    Ok(state.supervisor.ensure_started().await)
}

#[tauri::command]
async fn api_call(
    window: WebviewWindow,
    request: ApiCall,
    sure_code: Option<String>,
    state: State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    require_trusted(&window)?;
    state.supervisor.execute_api(request, sure_code).await
}

#[tauri::command]
async fn stream_open(
    window: WebviewWindow,
    kind: StreamKind,
    on_event: Channel<StreamEvent>,
    state: State<'_, AppState>,
) -> Result<String, String> {
    require_trusted(&window)?;
    state
        .ws
        .open(
            window.label().to_string(),
            kind,
            state.supervisor.clone(),
            on_event,
        )
        .await
}

#[tauri::command]
async fn stream_send(
    window: WebviewWindow,
    stream_id: String,
    data: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    require_trusted(&window)?;
    state
        .ws
        .send(window.label(), &stream_id, data, &state.supervisor)
        .await
}

#[tauri::command]
fn stream_close(
    window: WebviewWindow,
    stream_id: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    require_trusted(&window)?;
    state.ws.close(window.label(), &stream_id)
}

const ICON_ORIGINAL_PNG: &[u8] = include_bytes!("../icons/icon.png");
const ICON_LENS_PNG: &[u8] = include_bytes!("../icons/AppIconLens.png");
const ICON_WAVES_PNG: &[u8] = include_bytes!("../icons/AppIconWaves.png");

/// The icon of every window, once another one than the usual was chosen.
static CHOSEN_ICON: std::sync::Mutex<Option<&'static [u8]>> = std::sync::Mutex::new(None);

pub(crate) fn chosen_icon() -> Option<tauri::image::Image<'static>> {
    let bytes = (*CHOSEN_ICON.lock().unwrap())?;
    tauri::image::Image::from_bytes(bytes).ok()
}

#[tauri::command]
fn set_app_icon(window: WebviewWindow, choice: String) -> Result<(), String> {
    require_trusted(&window)?;
    let bytes: &'static [u8] = match choice.as_str() {
        "original" => ICON_ORIGINAL_PNG,
        "lens" => ICON_LENS_PNG,
        "waves" => ICON_WAVES_PNG,
        _ => return Err("Invalid app icon choice.".to_string()),
    };
    let icon = tauri::image::Image::from_bytes(bytes)
        .map_err(|err| format!("Failed to decode embedded app icon: {err}"))?;
    *CHOSEN_ICON.lock().unwrap() = Some(bytes);
    // The mark in the tray stays the same.
    for window in window.app_handle().webview_windows().values() {
        window
            .set_icon(icon.clone())
            .map_err(|err| format!("Failed to update window icon: {err}"))?;
    }
    Ok(())
}

pub fn run() {
    let supervisor = ServerSupervisor::new();
    let ws = WsBridge::default();
    let supervisor_for_setup = supervisor.clone();
    let supervisor_for_exit = supervisor.clone();
    let ws_for_exit = ws.clone();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, arguments, folder| {
            desk::opened(app, &arguments, std::path::Path::new(&folder));
            if !arguments.iter().any(|argument| argument == desktop::LOGIN_FLAG) {
                desk::show_main(app);
            }
        }))
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .register_asynchronous_uri_scheme_protocol(page::SCHEME, page::answer)
        .register_asynchronous_uri_scheme_protocol(sandbox::SCHEME, sandbox::answer)
        .manage(AppState { supervisor, ws })
        .manage(DeskState::default())
        .manage(DesktopState::default())
        .manage(desktop::given::Given::default())
        .manage(SpeechState::default())
        .manage(SandboxState::default())
        .manage(CaptureState::default())
        .invoke_handler(tauri::generate_handler![
            server_status,
            ensure_server_started,
            api_call,
            stream_open,
            stream_send,
            stream_close,
            set_app_icon,
            desk::open_window,
            desk::take_opened,
            desk::close_this_window,
            desk::fit_this_window,
            desk::set_stay_in_tray,
            desk::set_global_keys,
            desk::show_waiting,
            desk::quit_app,
            desktop::get_open_at_login,
            desktop::terminal_tool::get_terminal_tool,
            desktop::terminal_tool::change_terminal_tool,
            desktop::set_open_at_login,
            desktop::keep_awake,
            desktop::watch_emergency_stop,
            desktop::get_idle_state,
            desktop::reveal_path,
            desktop::open_path,
            desktop::open_terminal_at,
            desktop::open_system_settings,
            desktop::open_external_url,
            desktop::pick_folder,
            desktop::given::pick_files,
            desktop::given::take_dropped,
            desktop::given::read_given,
            desktop::copy_secret,
            desktop::show_notice,
            desktop::remove_notice,
            desktop::notices_allowed,
            speech::speech_support,
            speech::speech_start,
            speech::clip_start,
            speech::speech_finish_segment,
            speech::speech_stop,
            desktop::preview::preview_open,
            desktop::preview::preview_ask,
            desktop::preview::preview_close,
            sandbox::sandbox_put,
            sandbox::sandbox_drop,
            desktop::capture::capture_arm,
            desktop::capture::capture_disarm,
        ])
        .setup(move |app| {
            desktop::prepare(app.handle());
            desk::prepare(app.handle());
            desk::opened(app.handle(), &std::env::args().collect::<Vec<_>>(), &std::env::current_dir().unwrap_or_default());
            desk::open_first(app)?;

            // Launch the supervised local helper asynchronously and emit credential-free status.
            let sup = supervisor_for_setup.clone();
            let emit_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let status = sup.ensure_started().await;
                let _ = emit_handle.emit("hg-server-ready", status);
            });

            // Without a tray, as on some Linux desktops, the app is still all there.
            if desk::set_up_tray(app).is_err() {
                app.state::<DeskState>().has_no_tray();
            }
            Ok(())
        })
        // A page that is loaded anew forgets that it listened.
        .on_page_load(|webview, load| {
            if load.event() == tauri::webview::PageLoadEvent::Started {
                webview.state::<SpeechState>().close_owner(webview.label());
                desktop::preview::forget(webview.app_handle(), webview.label());
                webview.state::<SandboxState>().forget(webview.label());
                webview.state::<CaptureState>().close_owner(webview.label());
            }
        })
        .on_window_event(|window, event| match event {
            WindowEvent::CloseRequested { api, .. } if desk::on_close(window) => api.prevent_close(),
            WindowEvent::Destroyed => {
                window.state::<SpeechState>().close_owner(window.label());
                window.state::<SandboxState>().forget(window.label());
                window.state::<CaptureState>().close_owner(window.label());
                desk::on_destroyed(window);
            }
            WindowEvent::DragDrop(DragDropEvent::Drop { paths, .. }) => desktop::given::dropped(window, paths),
            WindowEvent::Focused(is_focused) => desk::on_focus(window, *is_focused),
            WindowEvent::ThemeChanged(_) => desk::on_theme(window.app_handle()),
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("error while building Hypergravity Windows application");

    app.run(move |app, event| match event {
        RunEvent::ExitRequested { .. } => desk::on_exit(app),
        RunEvent::Exit => {
            app.state::<DesktopState>().release();
            app.state::<SpeechState>().release();
            app.state::<CaptureState>().release();
            ws_for_exit.close_all();
            supervisor_for_exit.shutdown_blocking();
        }
        _ => {}
    });
}
