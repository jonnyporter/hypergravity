//! The page that walks through everything a session changed. The helper writes it as one file that loads
//! nothing from outside and holds no key. It has an address of its own, so it cannot reach the app.

use crate::desk::Kind;
use crate::supervisor::ApiCall;
use crate::AppState;
use tauri::http::{header, Request, Response, StatusCode};
use tauri::{Manager, UriSchemeContext, UriSchemeResponder, Wry};

pub const SCHEME: &str = "hg-page";
/// The page brings its own rules along. These hold even if it had none.
const RULES: &str = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'";

pub fn answer(context: UriSchemeContext<'_, Wry>, request: Request<Vec<u8>>, responder: UriSchemeResponder) {
    let id = request.uri().path().trim_matches('/').to_string();
    if Kind::of_label(context.webview_label()) != Some(Kind::Request) || id.is_empty() {
        return responder.respond(reply(StatusCode::NOT_FOUND, String::new()));
    }
    let app = context.app_handle().clone();
    tauri::async_runtime::spawn(async move {
        let supervisor = app.state::<AppState>().supervisor.clone();
        responder.respond(match supervisor.execute_api(ApiCall::GetSessionPage { id }, None).await {
            Ok(serde_json::Value::String(page)) => reply(StatusCode::OK, page),
            _ => reply(StatusCode::NOT_FOUND, String::new()),
        });
    });
}

fn reply(status: StatusCode, page: String) -> Response<Vec<u8>> {
    let mut response = Response::new(page.into_bytes());
    *response.status_mut() = status;
    let headers = response.headers_mut();
    for (name, value) in [
        (header::CONTENT_TYPE, "text/html; charset=utf-8"),
        (header::CONTENT_SECURITY_POLICY, RULES),
        (header::CACHE_CONTROL, "no-store"),
        (header::X_CONTENT_TYPE_OPTIONS, "nosniff"),
        (header::REFERRER_POLICY, "no-referrer"),
    ] {
        headers.insert(name, header::HeaderValue::from_static(value));
    }
    response
}
