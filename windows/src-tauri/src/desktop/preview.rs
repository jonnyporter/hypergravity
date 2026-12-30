//! The live preview of a session: a real browser beside the conversation, for the running app of its
//! project only. `preview_host.rs` keeps the browser, `preview_gate.rs` its way out. The page of the
//! app says what it wants with `preview_ask` and hears what happened as `hg-preview`.

#[path = "preview_film.rs"]
mod film;
#[path = "preview_gate.rs"]
mod gate;
#[path = "preview_host.rs"]
mod host;
#[path = "preview_picture.rs"]
mod picture;
#[path = "preview_rules.rs"]
mod rules;
#[path = "preview_scripts.rs"]
mod scripts;

use super::{away, system};
use crate::{require_trusted, AppState};
use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use film::Film;
use gate::Gate;
use host::Which;
use rules::{Asked, Rules};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, LazyLock, Mutex};
use std::time::{Duration, Instant};
use tauri::async_runtime::JoinHandle;
use tauri::{AppHandle, Manager, State as Kept, WebviewWindow, WindowEvent};
use tokio::sync::oneshot;
use windows::Win32::Security::Cryptography::{BCryptHash, BCRYPT_SHA256_ALG_HANDLE};

const FAILED: &str = "failed";
/// The longest side of a picture that leaves here. The still ones are as large as the preview.
const LARGEST: u32 = 4096;

/// Where the preview stands in its window, in the pixels of the screen.
#[derive(Clone, Copy, Debug, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Place {
    x: i32,
    y: i32,
    width: i32,
    height: i32,
    zoom: f64,
    /// Otherwise it goes on out of sight.
    is_shown: bool,
}

/// A press that the app takes for itself while the preview has the keys.
#[derive(Clone, Debug, Deserialize)]
pub struct Key {
    name: String,
    code: u16,
    ctrl: bool,
    alt: bool,
    shift: bool,
    win: bool,
}

#[derive(Debug, Deserialize)]
#[serde(tag = "what", rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Ask {
    Rules { rules: Asked },
    Place { place: Place },
    Go { url: String },
    Back,
    Forward,
    Reload,
    Stop,
    Point { on: bool },
    /// Alt is held down elsewhere in the window.
    Hold { on: bool },
    Keys { keys: Vec<Key> },
    Focus { back: bool },
    Leave,
    Find { text: String, back: bool, is_new: bool },
    Run { tool: String, args: Value, origin: String },
    Picture { crop: Option<[f64; 4]>, view: Option<[f64; 2]>, edge: u32, quality: f32 },
    Sites,
    Forget { origin: String },
    Browse,
    Film,
    /// Gives the film, or only ends it.
    EndFilm { keeps: bool },
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
struct State {
    url: Option<String>,
    is_loading: bool,
    can_go_back: bool,
    can_go_forward: bool,
    /// Another number for every page that begins to load.
    page: u64,
}

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(rename_all = "lowercase")]
enum Outcome {
    Finished,
    Refused,
    Unreachable,
    /// The browser itself ended, and a new one must be opened.
    Gone,
}

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize)]
struct Site {
    domain: String,
    secure: bool,
}

#[derive(Clone, Debug, Serialize)]
#[serde(tag = "news", rename_all = "camelCase")]
enum News {
    State { state: State, outcome: Option<Outcome> },
    Entries { console: Vec<Value>, network: Vec<Value> },
    /// A development server put a change into the page itself.
    Hot,
    Pin { pin: Value },
    Key { name: String },
    Leave { back: bool },
    Focus { on: bool },
    /// The film ended because it was long or large enough.
    Film { limit: film::Limit },
}

#[derive(Clone, Debug, Serialize)]
struct Told {
    view: String,
    #[serde(flatten)]
    news: News,
}

struct Filming {
    view: String,
    stop: oneshot::Sender<()>,
    film: JoinHandle<Result<Vec<u8>, String>>,
}

/// The gate of each project. It stays, because the browser of a folder keeps the first one it was given.
static GATES: LazyLock<tokio::sync::Mutex<HashMap<String, Arc<Gate>>>> = LazyLock::new(Default::default);
static FILMS: LazyLock<Mutex<HashMap<String, Filming>>> = LazyLock::new(Default::default);
/// The windows whose moves are followed already.
static FOLLOWED: LazyLock<Mutex<HashSet<String>>> = LazyLock::new(Default::default);

fn store_of(project: &str) -> Option<String> {
    let words = rules::store_words(project)?;
    let mut digest = [0u8; 32];
    unsafe { BCryptHash(BCRYPT_SHA256_ALG_HANDLE, None, words.as_bytes(), &mut digest) }.ok().ok()?;
    Some(rules::store_name(&digest))
}

async fn rules_for(asked: &Asked, state: &AppState) -> Rules {
    Rules::new(asked, state.supervisor.internal_auth_target().await.ok().map(|target| target.port))
}

fn named(window: &WebviewWindow, view: String) -> Result<Which, String> {
    let is_plain = !view.is_empty() && view.len() <= 64 && view.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-');
    is_plain.then(|| Which { window: window.label().to_string(), id: view }).ok_or_else(|| FAILED.to_string())
}

fn follow(window: &WebviewWindow) {
    let label = window.label().to_string();
    if !FOLLOWED.lock().unwrap().insert(label.clone()) {
        return;
    }
    let app = window.app_handle().clone();
    window.on_window_event(move |event| match event {
        WindowEvent::Moved(_) | WindowEvent::Resized(_) | WindowEvent::ScaleFactorChanged { .. } => host::follow(&app, &label),
        WindowEvent::Destroyed => {
            forget(&app, &label);
            FOLLOWED.lock().unwrap().remove(&label);
        }
        _ => {}
    });
}

/// Closes the preview of a window whose page does not know of it any more.
pub fn forget(app: &AppHandle, window: &str) {
    FILMS.lock().unwrap().remove(window);
    host::close(app, window, None);
}

/// Opens the browser of a project in this window. There is one in a window at most.
#[tauri::command]
pub async fn preview_open(
    window: WebviewWindow,
    view: String,
    project: String,
    rules: Asked,
    accent: String,
    state: Kept<'_, AppState>,
) -> Result<Value, String> {
    require_trusted(&window)?;
    let which = named(&window, view)?;
    let store = store_of(&project).ok_or(FAILED)?;
    let folder = window.path().app_local_data_dir().map_err(|_| FAILED)?.join("preview").join(&store);
    let gate = {
        let mut gates = GATES.lock().await;
        match gates.get(&store) {
            Some(gate) => gate.clone(),
            None => {
                let gate = Arc::new(Gate::open().await.map_err(|_| FAILED)?);
                gates.insert(store.clone(), gate.clone());
                gate
            }
        }
    };
    follow(&window);
    let rules = rules_for(&rules, &state).await;
    let opened = host::open(&window, &which.id, &store, folder, gate, rules, &accent).await;
    if opened.is_err() {
        host::close(window.app_handle(), &which.window, Some(&which.id));
    }
    Ok(json!(opened?))
}

#[tauri::command]
pub fn preview_close(window: WebviewWindow, view: String) -> Result<(), String> {
    require_trusted(&window)?;
    let which = named(&window, view)?;
    FILMS.lock().unwrap().retain(|window, film| *window != which.window || film.view != which.id);
    host::close(window.app_handle(), &which.window, Some(&which.id));
    Ok(())
}

#[tauri::command]
pub async fn preview_ask(window: WebviewWindow, view: String, ask: Ask, state: Kept<'_, AppState>) -> Result<Value, String> {
    require_trusted(&window)?;
    let which = named(&window, view)?;
    let app = window.app_handle();
    let done = |()| Value::Null;
    match ask {
        Ask::Rules { rules } => {
            let rules = rules_for(&rules, &state).await;
            host::with(app, &which, move |view| Ok(view.follow_rules(rules))).await.map(Value::from)
        }
        Ask::Place { place } => host::with(app, &which, move |view| Ok(view.put(place))).await.map(done),
        Ask::Go { url } => host::with(app, &which, move |view| view.go(&url)).await.map(|state| json!(state)),
        Ask::Back => host::with(app, &which, |view| Ok(view.back())).await.map(done),
        Ask::Forward => host::with(app, &which, |view| Ok(view.forward())).await.map(done),
        Ask::Reload => host::with(app, &which, |view| Ok(view.reload())).await.map(done),
        Ask::Stop => host::with(app, &which, |view| Ok(view.stop())).await.map(done),
        Ask::Point { on } => host::with(app, &which, move |view| Ok(view.point(on))).await.map(done),
        Ask::Hold { on } => host::with(app, &which, move |view| Ok(view.hold(on))).await.map(done),
        Ask::Keys { keys } => {
            let keys = keys.into_iter().filter(|key| key.name.len() <= 40).take(200).collect();
            host::with(app, &which, move |view| Ok(view.listen_for(keys))).await.map(done)
        }
        Ask::Focus { back } => host::with(app, &which, move |view| Ok(view.focus(back))).await.map(done),
        Ask::Leave => host::with(app, &which, |view| Ok(view.leave())).await.map(done),
        Ask::Find { text, back, is_new } => {
            let text = Value::from(text.chars().take(1000).collect::<String>());
            host::evaluate(app, &which, format!("window.__hgPreview ? window.__hgPreview.find({text}, {back}, {is_new}) : false")).await
        }
        Ask::Run { tool, args, origin } => {
            if !matches!(tool.as_str(), "browser_look" | "browser_click" | "browser_type") || !args.is_object() {
                return Err(FAILED.to_string());
            }
            host::evaluate(app, &which, scripts::execute(&origin, &tool, &args)).await
        }
        Ask::Picture { crop, view, edge, quality } => {
            let whole = host::capture(app, &which).await?;
            away(move || {
                let shaped = picture::shaped(&whole, crop.zip(view), edge.clamp(16, LARGEST), quality.clamp(0.1, 1.0)).map_err(|_| FAILED)?;
                Ok(json!({ "dataUrl": format!("data:image/jpeg;base64,{}", STANDARD.encode(shaped.jpeg)), "width": shaped.width, "height": shaped.height }))
            })
            .await
        }
        Ask::Sites => host::sites(app, &which).await.map(|sites| json!(sites)),
        Ask::Forget { origin } => {
            let origin = rules::normal_origin(&origin).ok_or(FAILED)?;
            host::call(app, &which, "Storage.clearDataForOrigin", json!({ "origin": origin, "storageTypes": "all" })).await?;
            host::forget_cookies(app, &which, origin).await.map(Value::from)
        }
        Ask::Browse => {
            let address = host::with(app, &which, |view| view.address().ok_or_else(|| host::REFUSED.to_string())).await?;
            away(move || system::open_url(&address)).await.map(done)
        }
        Ask::Film => {
            let first = host::capture(app, &which).await?;
            let (stop, stopped) = oneshot::channel();
            let film = tauri::async_runtime::spawn(record(app.clone(), which.clone(), first, stopped));
            FILMS.lock().unwrap().insert(which.window, Filming { view: which.id, stop, film });
            Ok(Value::Null)
        }
        Ask::EndFilm { keeps } => {
            let filming = {
                let mut films = FILMS.lock().unwrap();
                let is_mine = films.get(&which.window).is_some_and(|film| film.view == which.id);
                is_mine.then(|| films.remove(&which.window)).flatten()
            };
            let Filming { stop, film, .. } = filming.ok_or(FAILED)?;
            drop(stop);
            if !keeps {
                return Ok(Value::Null);
            }
            let film = film.await.map_err(|_| FAILED)??;
            Ok(format!("data:video/mp4;base64,{}", STANDARD.encode(film)).into())
        }
    }
}

/// Takes eight pictures a second until someone ends it or it is long enough.
async fn record(app: AppHandle, which: Which, first: Vec<u8>, mut stopped: oneshot::Receiver<()>) -> Result<Vec<u8>, String> {
    let (pictures, coming) = std::sync::mpsc::channel::<(Vec<u8>, Duration)>();
    let size = Arc::new(AtomicU64::new(0));
    let grown = size.clone();
    let made = away(move || {
        let make = || {
            let (first, at) = coming.recv().map_err(|_| windows::core::Error::from(windows::Win32::Foundation::E_FAIL))?;
            let (width, height) = picture::size(&first)?;
            let mut film = Film::start(width, height)?;
            film.add(&first, at)?;
            for (picture, at) in coming {
                grown.store(film.add(&picture, at)?, Ordering::Relaxed);
            }
            film.finish()
        };
        make().map_err(|_: windows::core::Error| FAILED.to_string())
    });
    let taken = async move {
        let began = Instant::now();
        let _ = pictures.send((first, Duration::ZERO));
        let mut beat = tokio::time::interval(Duration::from_millis(1000 / u64::from(film::FRAMES)));
        beat.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        beat.tick().await;
        loop {
            tokio::select! {
                _ = &mut stopped => return,
                _ = beat.tick() => {}
            }
            if let Some(limit) = film::limit(began.elapsed(), size.load(Ordering::Relaxed)) {
                return host::tell(&app, &which, News::Film { limit });
            }
            match host::capture(&app, &which).await {
                Ok(picture) => {
                    if pictures.send((picture, began.elapsed())).is_err() {
                        return;
                    }
                }
                Err(problem) if problem == host::GONE => return,
                Err(_) => {}
            }
        }
    };
    tokio::join!(made, taken).0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_project_has_its_own_folder() {
        let one = store_of(r"C:\Work\App-a").unwrap();
        assert_eq!(one, store_of("c:/work/app-a/").unwrap());
        assert_ne!(one, store_of(r"C:\Work\App-b").unwrap());
        assert_eq!(one.len(), 36);
        assert_eq!(&one[14..15], "5");
    }

    #[test]
    fn understands_what_the_page_asks() {
        let ask = |text: &str| serde_json::from_str::<Ask>(text);
        assert!(matches!(ask(r#"{"what":"endFilm","keeps":true}"#), Ok(Ask::EndFilm { keeps: true })));
        assert!(matches!(ask(r#"{"what":"find","text":"a","back":false,"isNew":true}"#), Ok(Ask::Find { is_new: true, .. })));
        assert!(matches!(ask(r#"{"what":"back"}"#), Ok(Ask::Back)));
        assert!(ask(r#"{"what":"script","text":"1"}"#).is_err());
    }
}
