//! The browser of Preview itself: a WebView2 of its own above the page of a window, without any way
//! into the app. It has its own folder for each project and reaches the web through the gate only.
//! Everything here lives on the main thread.

use super::gate::Gate;
use super::rules::{cookie_reaches, Rules};
use super::scripts;
use super::{Key, News, Outcome, Place, Site, State, Told};
use base64::Engine;
use serde_json::{json, Value};
use std::cell::{Cell, RefCell};
use std::collections::HashMap;
use std::path::PathBuf;
use std::rc::{Rc, Weak};
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, WebviewWindow};
use tokio::sync::oneshot;
use webview2_com::Microsoft::Web::WebView2::Win32::*;
use webview2_com::{AcceleratorKeyPressedEventHandler, AddScriptToExecuteOnDocumentCreatedCompletedHandler, BasicAuthenticationRequestedEventHandler, CallDevToolsProtocolMethodCompletedHandler, ClientCertificateRequestedEventHandler, CoreWebView2EnvironmentOptions, CreateCoreWebView2ControllerCompletedHandler, CreateCoreWebView2EnvironmentCompletedHandler, DevToolsProtocolEventReceivedEventHandler, DownloadStartingEventHandler, FocusChangedEventHandler, GetCookiesCompletedHandler, HistoryChangedEventHandler, LaunchingExternalUriSchemeEventHandler, MoveFocusRequestedEventHandler, NavigationCompletedEventHandler, NavigationStartingEventHandler, NewWindowRequestedEventHandler, PermissionRequestedEventHandler, ProcessFailedEventHandler, ScreenCaptureStartingEventHandler, ScriptDialogOpeningEventHandler, SourceChangedEventHandler, take_pwstr};
use windows::core::{w, Interface, BOOL, HSTRING, PCWSTR, PWSTR};
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, RECT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::Input::KeyboardAndMouse::{GetKeyState, VK_CONTROL, VK_LWIN, VK_MENU, VK_RWIN, VK_SHIFT};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, FindWindowExW, IsIconic, RegisterClassW, SetWindowPos, HWND_TOP, SWP_NOACTIVATE,
    WINDOW_EX_STYLE, WNDCLASSW, WS_CHILD, WS_CLIPCHILDREN, WS_CLIPSIBLINGS, WS_VISIBLE,
};

/// What the page hears about its preview.
const EVENT: &str = "hg-preview";
const PATIENCE: Duration = Duration::from_secs(20);
const CAPTURE: Duration = Duration::from_secs(6);
/// Entries wait this long for more, so that a chatty page does not flood the app.
const GATHER: Duration = Duration::from_millis(120);
const MOST_WAITING: usize = 1000;
const MOST_REQUESTS: usize = 2000;
const LONGEST_TEXT: usize = 2000;
const LONGEST_URL: usize = 2048;
/// So far to the left that no screen shows it. It goes on drawing there, for pictures and for films.
const AWAY: i32 = -30_000;

pub const GONE: &str = "gone";
pub const REFUSED: &str = "refused";
const FAILED: &str = "failed";

pub type Answer<T> = oneshot::Sender<Result<T, String>>;

struct Slot {
    id: String,
    holder: HWND,
    view: Option<Rc<View>>,
}

impl Drop for Slot {
    fn drop(&mut self) {
        unsafe {
            if let Some(view) = &self.view {
                let _ = view.controller.Close();
            }
            let _ = DestroyWindow(self.holder);
        }
    }
}

thread_local! {
    /// One preview in a window at most, by the label of the window.
    static SLOTS: RefCell<HashMap<String, Slot>> = RefCell::new(HashMap::new());
}

struct Request {
    method: String,
    url: String,
    /// Asked for by a script, and not a part of the page.
    is_call: bool,
    began: f64,
}

#[derive(Default)]
struct Live {
    rules: Rules,
    is_loading: bool,
    page: u64,
    /// The navigation that counts. None after a wish until the browser begins with it.
    navigation: Option<u64>,
    main_frame: String,
    /// Where scripts of the page run, and where the controls do.
    page_world: Option<i64>,
    own_world: Option<i64>,
    is_pointing: bool,
    requests: HashMap<String, Request>,
    hot_sockets: HashMap<String, bool>,
    console: Vec<Value>,
    network: Vec<Value>,
    lines: u64,
    is_gathering: bool,
    keys: Vec<Key>,
}

/// A preview on the main thread.
pub struct View {
    app: AppHandle,
    window: String,
    id: String,
    store: String,
    gate: Arc<Gate>,
    owner: HWND,
    holder: HWND,
    controller: ICoreWebView2Controller,
    web: ICoreWebView2,
    place: Cell<Place>,
    live: RefCell<Live>,
}

/// Runs something on the main thread and waits for its answer.
pub async fn on_main<T: Send + 'static>(app: &AppHandle, work: impl FnOnce(Answer<T>) + Send + 'static) -> Result<T, String> {
    let (answer, answered) = oneshot::channel();
    app.run_on_main_thread(move || work(answer)).map_err(|_| GONE.to_string())?;
    match tokio::time::timeout(PATIENCE, answered).await {
        Ok(Ok(result)) => result,
        _ => Err(FAILED.to_string()),
    }
}

/// Which view is meant: the label of its window and the name that the page gave it.
#[derive(Clone)]
pub struct Which {
    pub window: String,
    pub id: String,
}

fn find(which: &Which) -> Result<Rc<View>, String> {
    SLOTS.with_borrow(|slots| {
        let slot = slots.get(&which.window).filter(|slot| slot.id == which.id);
        slot.and_then(|slot| slot.view.clone()).ok_or_else(|| GONE.to_string())
    })
}

/// Does something with a view at once.
pub async fn with<T: Send + 'static>(
    app: &AppHandle,
    which: &Which,
    work: impl FnOnce(&Rc<View>) -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    let which = which.clone();
    on_main(app, move |answer| {
        let _ = answer.send(find(&which).and_then(|view| work(&view)));
    })
    .await
}

fn failed(_: windows::core::Error) -> String {
    FAILED.to_string()
}

fn text(read: impl FnOnce(*mut PWSTR) -> windows::core::Result<()>) -> String {
    let mut found = PWSTR::null();
    match read(&mut found) {
        Ok(()) => take_pwstr(found),
        Err(_) => String::new(),
    }
}

fn flag(read: impl FnOnce(*mut BOOL) -> windows::core::Result<()>) -> bool {
    let mut found = BOOL::default();
    read(&mut found).is_ok() && found.as_bool()
}

fn cut(text: &str, most: usize) -> String {
    text.chars().take(most).collect()
}

unsafe extern "system" fn on_message(window: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    unsafe { DefWindowProcW(window, message, w, l) }
}

/// The window that holds a browser inside the window of the app, above its page.
fn make_holder(owner: HWND) -> windows::core::Result<HWND> {
    const CLASS: PCWSTR = w!("HypergravityPreview");
    unsafe {
        let module = GetModuleHandleW(None)?.into();
        // A second time it fails, because the class is there already.
        RegisterClassW(&WNDCLASSW { lpfnWndProc: Some(on_message), hInstance: module, lpszClassName: CLASS, ..Default::default() });
        let style = WS_CHILD | WS_CLIPCHILDREN | WS_CLIPSIBLINGS | WS_VISIBLE;
        CreateWindowExW(WINDOW_EX_STYLE::default(), CLASS, w!(""), style, AWAY, 0, 800, 600, Some(owner), None, Some(module), None)
    }
}

/// Makes a browser for a project in a window, in the place of the one that was there.
pub async fn open(window: &WebviewWindow, id: &str, store: &str, folder: PathBuf, gate: Arc<Gate>, rules: Rules, accent: &str) -> Result<State, String> {
    let app = window.app_handle().clone();
    let which = Which { window: window.label().to_string(), id: id.to_string() };
    let owner = window.hwnd().map_err(|_| GONE.to_string())?.0 as isize;

    let (to, store) = (which.clone(), store.to_string());
    let host = app.clone();
    on_main(&app, move |answer| {
        let owner = HWND(owner as *mut _);
        let made = (|| {
            let holder = make_holder(owner).map_err(failed)?;
            SLOTS.with_borrow_mut(|slots| slots.insert(to.window.clone(), Slot { id: to.id.clone(), holder, view: None }));
            Ok::<_, String>(holder)
        })();
        match made {
            Ok(holder) => make(host, to, store, owner, holder, folder, gate, rules, answer),
            Err(problem) => drop(answer.send(Err(problem))),
        }
    })
    .await?;

    call(&app, &which, "Page.enable", json!({})).await?;
    call(&app, &which, "Runtime.addBinding", json!({ "name": scripts::POST, "executionContextName": scripts::WORLD })).await?;
    call(&app, &which, "Page.addScriptToEvaluateOnNewDocument", json!({ "source": scripts::controls(accent), "worldName": scripts::WORLD })).await?;
    call(&app, &which, "Page.setInterceptFileChooserDialog", json!({ "enabled": true, "cancel": true })).await?;
    // Nothing of what a page loads is kept for the network list.
    call(&app, &which, "Network.enable", json!({ "maxTotalBufferSize": 0, "maxResourceBufferSize": 0 })).await?;
    // The files behind the page are being edited.
    call(&app, &which, "Network.setCacheDisabled", json!({ "cacheDisabled": true })).await?;
    let tree = call(&app, &which, "Page.getFrameTree", json!({})).await?;
    let frame = tree["frameTree"]["frame"]["id"].as_str().unwrap_or_default().to_string();
    with(&app, &which, move |view| {
        view.live.borrow_mut().main_frame = frame;
        Ok(())
    })
    .await?;
    call(&app, &which, "Runtime.enable", json!({})).await?;
    let to = which.clone();
    on_main(&app, move |answer| {
        let result = find(&to).and_then(|view| {
            let (answer, waiting) = share(answer);
            let done = AddScriptToExecuteOnDocumentCreatedCompletedHandler::create(Box::new(move |result, _| {
                reply(&waiting, result.map_err(failed));
                Ok(())
            }));
            let asked = unsafe { view.web.AddScriptToExecuteOnDocumentCreated(&HSTRING::from(scripts::RESTRICT), &done) };
            if let Err(problem) = asked {
                reply(&answer, Err(failed(problem)));
            }
            Ok(())
        });
        // Without the view the answer is dropped, which says the same.
        let _ = result;
    })
    .await?;
    with(&app, &which, |view| Ok(view.state())).await
}

/// An answer that a callback or the call before it gives, whichever comes first.
type Shared<T> = Rc<RefCell<Option<Answer<T>>>>;

fn share<T>(answer: Answer<T>) -> (Shared<T>, Shared<T>) {
    let shared = Rc::new(RefCell::new(Some(answer)));
    (shared.clone(), shared)
}

fn reply<T>(answer: &Shared<T>, result: Result<T, String>) {
    if let Some(answer) = answer.borrow_mut().take() {
        let _ = answer.send(result);
    }
}

#[allow(clippy::too_many_arguments)]
fn make(app: AppHandle, which: Which, store: String, owner: HWND, holder: HWND, folder: PathBuf, gate: Arc<Gate>, rules: Rules, answer: Answer<()>) {
    let options = CoreWebView2EnvironmentOptions::default();
    // The browser asks the gate for names too, looks for no other way out, and draws when another window covers it.
    let arguments = format!(
        "--proxy-server=socks5://127.0.0.1:{} --proxy-bypass-list=<-loopback> --force-webrtc-ip-handling-policy=disable_non_proxied_udp --disable-features=CalculateNativeWinOcclusion",
        gate.port
    );
    unsafe {
        options.set_additional_browser_arguments(arguments);
        options.set_are_browser_extensions_enabled(false);
        options.set_allow_single_sign_on_using_os_primary_account(false);
    }
    let options: ICoreWebView2EnvironmentOptions = options.into();
    let (answer, waiting) = share(answer);
    let made = CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(move |result, environment| {
        let Some(environment) = result.ok().and(environment) else {
            reply(&waiting, Err(FAILED.to_string()));
            return Ok(());
        };
        let (failing, waiting) = (waiting.clone(), waiting);
        let made = CreateCoreWebView2ControllerCompletedHandler::create(Box::new(move |result, controller| {
            let Some(controller) = result.ok().and(controller) else {
                reply(&waiting, Err(FAILED.to_string()));
                return Ok(());
            };
            // Someone may have gone on to something else in the meantime.
            let is_wanted = SLOTS.with_borrow(|slots| slots.get(&which.window).is_some_and(|slot| slot.id == which.id && slot.holder == holder));
            if !is_wanted {
                unsafe { controller.Close()? };
                reply(&waiting, Err(GONE.to_string()));
                return Ok(());
            }
            let built = unsafe { controller.CoreWebView2() }.and_then(|web| {
                let view = Rc::new(View {
                    app,
                    window: which.window.clone(),
                    id: which.id,
                    store,
                    gate,
                    owner,
                    holder,
                    controller,
                    web,
                    place: Cell::new(Place::default()),
                    live: RefCell::new(Live { rules, ..Default::default() }),
                });
                unsafe { settle(&view)? };
                Ok(view)
            });
            match built {
                Ok(view) => {
                    SLOTS.with_borrow_mut(|slots| {
                        if let Some(slot) = slots.get_mut(&which.window) {
                            slot.view = Some(view.clone());
                        }
                    });
                    open_gate(&view.store, &view.gate);
                    view.lay();
                    reply(&waiting, Ok(()));
                }
                Err(problem) => reply(&waiting, Err(failed(problem))),
            }
            Ok(())
        }));
        if let Err(problem) = unsafe { environment.CreateCoreWebView2Controller(holder, &made) } {
            reply(&failing, Err(failed(problem)));
        }
        Ok(())
    }));
    let asked = unsafe { CreateCoreWebView2EnvironmentWithOptions(PCWSTR::null(), &HSTRING::from(folder.as_path()), &options, &made) };
    if let Err(problem) = asked {
        reply(&answer, Err(failed(problem)));
    }
}

/// Lets a project reach what all its views together may.
fn open_gate(store: &str, gate: &Gate) {
    let rules = SLOTS.with_borrow(|slots| {
        let views = slots.values().filter_map(|slot| slot.view.as_ref()).filter(|view| view.store == store);
        let all: Vec<Rules> = views.map(|view| view.live.borrow().rules.clone()).collect();
        Rules::joined(all.iter())
    });
    gate.set(rules);
}

/// Closes the preview of a window, or only the one that is meant.
pub fn close(app: &AppHandle, window: &str, id: Option<&str>) {
    let (window, id) = (window.to_string(), id.map(str::to_string));
    let _ = app.run_on_main_thread(move || {
        let slot = SLOTS.with_borrow_mut(|slots| {
            let is_meant = slots.get(&window).is_some_and(|slot| id.is_none_or(|id| id == slot.id));
            is_meant.then(|| slots.remove(&window)).flatten()
        });
        let of = slot.as_ref().and_then(|slot| slot.view.as_ref()).map(|view| (view.store.clone(), view.gate.clone()));
        drop(slot);
        if let Some((store, gate)) = of {
            open_gate(&store, &gate);
        }
    });
}

/// The window moved, or was put away or brought back.
pub fn follow(app: &AppHandle, window: &str) {
    let window = window.to_string();
    let _ = app.run_on_main_thread(move || {
        let view = SLOTS.with_borrow(|slots| slots.get(&window).and_then(|slot| slot.view.clone()));
        if let Some(view) = view {
            view.lay();
            let _ = unsafe { view.controller.NotifyParentWindowPositionChanged() };
        }
    });
}

/// Calls a method of the DevTools protocol.
pub async fn call(app: &AppHandle, which: &Which, method: &'static str, parameters: Value) -> Result<Value, String> {
    let which = which.clone();
    on_main(app, move |answer| match find(&which) {
        Ok(view) => view.call(method, &parameters, move |result| drop(answer.send(result))),
        Err(problem) => drop(answer.send(Err(problem))),
    })
    .await
}

/// Runs a script beside the controls, and gives back what comes of it.
pub async fn evaluate(app: &AppHandle, which: &Which, script: String) -> Result<Value, String> {
    let world = with(app, which, |view| view.live.borrow().own_world.ok_or_else(|| FAILED.to_string())).await?;
    let mut answer = call(app, which, "Runtime.evaluate", json!({ "expression": script, "contextId": world, "returnByValue": true, "awaitPromise": true })).await?;
    if answer.get("exceptionDetails").is_some() {
        return Err(FAILED.to_string());
    }
    Ok(answer["result"]["value"].take())
}

/// The domains that keep something here, without the names and the contents of what they keep.
pub async fn sites(app: &AppHandle, which: &Which) -> Result<Vec<Site>, String> {
    let which = which.clone();
    on_main(app, move |answer| match find(&which) {
        Ok(view) => view.cookies(move |cookies| {
            drop(answer.send(cookies.map(|cookies| {
                let mut sites: Vec<Site> = cookies.iter().map(site_of).collect();
                sites.sort();
                sites.dedup();
                sites
            })));
        }),
        Err(problem) => drop(answer.send(Err(problem))),
    })
    .await
}

/// Takes away the cookies that go to an origin, and says whether they are gone.
pub async fn forget_cookies(app: &AppHandle, which: &Which, origin: String) -> Result<bool, String> {
    let (to, wanted) = (which.clone(), origin.clone());
    on_main(app, move |answer| match find(&to) {
        Ok(view) => {
            let manager = view.cookie_manager();
            view.cookies(move |cookies| {
                drop(answer.send(cookies.map(|cookies| {
                    for cookie in cookies.iter().filter(|cookie| cookie_reaches(&site_of(cookie).domain, &wanted)) {
                        let _ = manager.as_ref().map(|manager| unsafe { manager.DeleteCookie(cookie) });
                    }
                })));
            });
        }
        Err(problem) => drop(answer.send(Err(problem))),
    })
    .await?;
    let left = sites(app, which).await?;
    Ok(!left.iter().any(|site| cookie_reaches(&site.domain, &origin)))
}

fn site_of(cookie: &ICoreWebView2Cookie) -> Site {
    unsafe { Site { domain: text(|to| cookie.Domain(to)), secure: flag(|to| cookie.IsSecure(to)) } }
}

/// The whole view as a JPEG in the pixels of the screen.
pub async fn capture(app: &AppHandle, which: &Which) -> Result<Vec<u8>, String> {
    let asked = async {
        // A page that has not loaded yet has no world for this, and only takes longer.
        let _ = evaluate(app, which, scripts::DRAW.to_string()).await;
        call(app, which, "Page.captureScreenshot", json!({ "format": "jpeg", "quality": 90, "optimizeForSpeed": true })).await
    };
    let answer = tokio::time::timeout(CAPTURE, asked).await.map_err(|_| FAILED.to_string())??;
    base64::engine::general_purpose::STANDARD.decode(answer["data"].as_str().unwrap_or_default()).map_err(|_| FAILED.to_string())
}

pub fn tell(app: &AppHandle, which: &Which, news: News) {
    let _ = app.emit_to(&which.window, EVENT, Told { view: which.id.clone(), news });
}

impl View {
    fn tell(&self, news: News) {
        let _ = self.app.emit_to(&self.window, EVENT, Told { view: self.id.clone(), news });
    }

    pub fn state(&self) -> State {
        let live = self.live.borrow();
        let url = text(|to| unsafe { self.web.Source(to) });
        State {
            // A page that may not be there any more is still named until the empty one is there.
            url: (url != "about:blank" && live.rules.allows(&url)).then(|| cut(&url, 8192)),
            is_loading: live.is_loading,
            can_go_back: flag(|to| unsafe { self.web.CanGoBack(to) }),
            can_go_forward: flag(|to| unsafe { self.web.CanGoForward(to) }),
            page: live.page,
        }
    }

    fn tell_state(&self, outcome: Option<Outcome>) {
        self.tell(News::State { state: self.state(), outcome });
    }

    pub fn call(&self, method: &str, parameters: &Value, done: impl FnOnce(Result<Value, String>) + 'static) {
        let done = Rc::new(Cell::new(Some(done)));
        let waiting = done.clone();
        let handler = CallDevToolsProtocolMethodCompletedHandler::create(Box::new(move |result, answer| {
            if let Some(done) = waiting.take() {
                done(result.map_err(failed).and_then(|()| serde_json::from_str(&answer).map_err(|_| FAILED.to_string())));
            }
            Ok(())
        }));
        let asked = unsafe { self.web.CallDevToolsProtocolMethod(&HSTRING::from(method), &HSTRING::from(parameters.to_string()), &handler) };
        if let Err(problem) = asked {
            if let Some(done) = done.take() {
                done(Err(failed(problem)));
            }
        }
    }

    /// Runs something in the world of the controls that nobody waits for.
    fn control(&self, script: String) {
        let world = self.live.borrow().own_world;
        if let Some(world) = world {
            self.call("Runtime.evaluate", &json!({ "expression": script, "contextId": world }), |_| {});
        }
    }

    // What the page of the app asks for

    /// Where it stands. Out of sight it still draws, so that a menu can lie over a still picture of it.
    pub fn put(&self, place: Place) {
        self.place.set(place);
        self.lay();
    }

    fn lay(&self) {
        let Place { x, y, width, height, zoom, is_shown } = self.place.get();
        let (width, height) = (width.clamp(1, 16_384), height.clamp(1, 16_384));
        unsafe {
            // Windows gives a window that was put away no size, and the page in it would forget its own.
            if IsIconic(self.owner).as_bool() {
                return;
            }
            // The edges that change the size of the window stay above.
            let edges = FindWindowExW(Some(self.owner), None, w!("TAURI_DRAG_RESIZE_BORDERS"), None).ok();
            let left = if is_shown { x } else { AWAY };
            let _ = SetWindowPos(self.holder, Some(edges.unwrap_or(HWND_TOP)), left, y, width, height, SWP_NOACTIVATE);
            let _ = self.controller.SetBoundsAndZoomFactor(RECT { left: 0, top: 0, right: width, bottom: height }, zoom.clamp(0.1, 4.0));
        }
    }

    pub fn follow_rules(&self, rules: Rules) -> bool {
        let state = self.state();
        let is_allowed = state.url.as_deref().is_none_or(|url| rules.allows(url));
        self.live.borrow_mut().rules = rules;
        open_gate(&self.store, &self.gate);
        if !is_allowed {
            self.expect();
            let _ = unsafe { self.web.Navigate(w!("about:blank")) };
        }
        is_allowed
    }

    /// From now on only the navigation that comes next counts.
    fn expect(&self) {
        let mut live = self.live.borrow_mut();
        live.navigation = None;
        live.is_loading = true;
    }

    pub fn go(&self, url: &str) -> Result<State, String> {
        if !self.live.borrow().rules.allows(url) {
            return Err(REFUSED.to_string());
        }
        self.expect();
        unsafe { self.web.Navigate(&HSTRING::from(url)) }.map_err(failed)?;
        Ok(self.state())
    }

    pub fn back(&self) {
        let _ = unsafe { self.web.GoBack() };
    }

    pub fn forward(&self) {
        let _ = unsafe { self.web.GoForward() };
    }

    pub fn reload(&self) {
        self.expect();
        let _ = unsafe { self.web.Reload() };
    }

    pub fn stop(&self) {
        let _ = unsafe { self.web.Stop() };
    }

    pub fn point(&self, on: bool) {
        self.live.borrow_mut().is_pointing = on;
        self.control(format!("window.__hgPreview && window.__hgPreview.setPointing({on})"));
    }

    pub fn hold(&self, on: bool) {
        self.control(format!("window.__hgPreview && window.__hgPreview.setHeld({on})"));
    }

    pub fn listen_for(&self, keys: Vec<Key>) {
        self.live.borrow_mut().keys = keys;
    }

    pub fn focus(&self, back: bool) {
        let reason = if back { COREWEBVIEW2_MOVE_FOCUS_REASON_PREVIOUS } else { COREWEBVIEW2_MOVE_FOCUS_REASON_NEXT };
        let _ = unsafe { self.controller.MoveFocus(reason) };
    }

    /// Gives the keys back to the page of the app.
    pub fn leave(&self) {
        if let Some(window) = self.app.get_webview_window(&self.window) {
            let _ = window.as_ref().set_focus();
        }
    }

    /// The address, if it may be opened outside as well.
    pub fn address(&self) -> Option<String> {
        self.state().url
    }

    fn cookie_manager(&self) -> Option<ICoreWebView2CookieManager> {
        let web: ICoreWebView2_2 = self.web.cast().ok()?;
        unsafe { web.CookieManager() }.ok()
    }

    fn cookies(&self, done: impl FnOnce(Result<Vec<ICoreWebView2Cookie>, String>) + 'static) {
        let done = Rc::new(Cell::new(Some(done)));
        let waiting = done.clone();
        let handler = GetCookiesCompletedHandler::create(Box::new(move |result, list| {
            let found = result.map_err(failed).and_then(|()| {
                let list = list.ok_or_else(|| FAILED.to_string())?;
                let mut count = 0;
                unsafe { list.Count(&mut count) }.map_err(failed)?;
                Ok((0..count).filter_map(|index| unsafe { list.GetValueAtIndex(index) }.ok()).collect())
            });
            if let Some(done) = waiting.take() {
                done(found);
            }
            Ok(())
        }));
        let asked = self.cookie_manager().map(|manager| unsafe { manager.GetCookies(PCWSTR::null(), &handler) });
        if !matches!(asked, Some(Ok(()))) {
            if let Some(done) = done.take() {
                done(Err(FAILED.to_string()));
            }
        }
    }

    // What the browser says

    fn on_starting(&self, url: &str, navigation: u64, is_redirect: bool) -> bool {
        let is_allowed = self.live.borrow().rules.allows(url);
        {
            let mut live = self.live.borrow_mut();
            if !is_allowed {
                live.navigation = None;
                live.is_loading = false;
            } else if !is_redirect || live.navigation != Some(navigation) {
                live.navigation = Some(navigation);
                live.is_loading = true;
                live.page += 1;
                live.requests.clear();
                live.hot_sockets.clear();
            }
        }
        self.tell_state((!is_allowed).then_some(Outcome::Refused));
        is_allowed
    }

    fn on_completed(&self, navigation: u64, is_reached: bool, is_stopped: bool) {
        {
            let mut live = self.live.borrow_mut();
            if live.navigation != Some(navigation) {
                return;
            }
            live.is_loading = false;
        }
        self.tell_state(match (is_reached, is_stopped) {
            (true, _) => Some(Outcome::Finished),
            (_, true) => None,
            _ => Some(Outcome::Unreachable),
        });
    }

    /// The address changed. Without a new page the wish for it is fulfilled with that.
    fn on_source(&self, is_new_page: bool) {
        let mut outcome = None;
        {
            let mut live = self.live.borrow_mut();
            if !is_new_page && live.is_loading && live.navigation.is_none() {
                live.is_loading = false;
                outcome = Some(Outcome::Finished);
            }
        }
        self.tell_state(outcome);
    }

    fn on_gone(&self, is_whole_browser: bool) {
        self.live.borrow_mut().is_loading = false;
        self.tell_state(Some(if is_whole_browser { Outcome::Gone } else { Outcome::Unreachable }));
    }

    /// Whether the app takes this press for itself.
    fn on_key(&self, code: u32, is_down: bool) -> bool {
        if code == u32::from(VK_MENU.0) {
            self.hold(is_down);
            return false;
        }
        if !is_down {
            return false;
        }
        let is_held = |key: u16| unsafe { GetKeyState(i32::from(key)) } < 0;
        let pressed = |key: &&Key| {
            u32::from(key.code) == code
                && key.ctrl == is_held(VK_CONTROL.0)
                && key.alt == is_held(VK_MENU.0)
                && key.shift == is_held(VK_SHIFT.0)
                && key.win == (is_held(VK_LWIN.0) || is_held(VK_RWIN.0))
        };
        let found = self.live.borrow().keys.iter().find(pressed).map(|key| key.name.clone());
        match found {
            Some(name) => {
                self.tell(News::Key { name });
                true
            }
            None => false,
        }
    }

    // What the DevTools protocol says

    fn on_event(self: &Rc<Self>, name: &str, event: &Value) {
        match name {
            "Runtime.executionContextCreated" => self.on_world(&event["context"]),
            "Runtime.executionContextsCleared" => {
                let mut live = self.live.borrow_mut();
                live.page_world = None;
                live.own_world = None;
            }
            "Runtime.bindingCalled" => self.on_post(event),
            "Runtime.consoleAPICalled" => self.on_console(event),
            "Runtime.exceptionThrown" => {
                let details = &event["exceptionDetails"];
                if self.is_page_world(&details["executionContextId"]) {
                    let what = details["exception"]["description"].as_str().or(details["exception"]["value"].as_str());
                    let what = what.or(details["text"].as_str()).unwrap_or("Script error");
                    self.gather_console("error", what.lines().next().unwrap_or(what));
                }
            }
            "Network.requestWillBeSent" => {
                let mut live = self.live.borrow_mut();
                if live.requests.len() < MOST_REQUESTS {
                    let asked = &event["request"];
                    let request = Request {
                        method: asked["method"].as_str().unwrap_or("GET").to_string(),
                        url: cut(asked["url"].as_str().unwrap_or_default(), LONGEST_URL),
                        is_call: matches!(event["type"].as_str(), Some("Fetch" | "XHR")),
                        began: event["timestamp"].as_f64().unwrap_or_default(),
                    };
                    live.requests.insert(event["requestId"].as_str().unwrap_or_default().to_string(), request);
                }
            }
            "Network.responseReceived" => self.on_answered(event, event["response"]["status"].as_i64(), None),
            "Network.loadingFailed" => {
                let is_stopped = event["canceled"].as_bool() == Some(true);
                // Nobody outside of this knows of the gate.
                let why = event["errorText"].as_str().unwrap_or("Network error").replace("ERR_SOCKS_", "ERR_");
                self.on_answered(event, None, Some(if is_stopped { "Aborted" } else { &why }));
            }
            "Network.webSocketCreated" => self.on_socket(event, event["url"].as_str().unwrap_or_default()),
            "Network.webSocketWillSendHandshakeRequest" => {
                let headers = event["request"]["headers"].as_object();
                let protocol = headers.and_then(|all| all.iter().find(|(name, _)| name.eq_ignore_ascii_case("Sec-WebSocket-Protocol")));
                self.on_socket(event, protocol.and_then(|(_, value)| value.as_str()).unwrap_or_default());
            }
            "Network.webSocketFrameReceived" => {
                let is_hot = event["requestId"].as_str().is_some_and(|id| self.live.borrow().hot_sockets.get(id) == Some(&true));
                if is_hot && is_hot_update(event["response"]["payloadData"].as_str().unwrap_or_default()) {
                    self.tell(News::Hot);
                }
            }
            _ => {}
        }
    }

    fn on_world(&self, world: &Value) {
        let about = &world["auxData"];
        let Some(id) = world["id"].as_i64() else { return };
        let is_pointing = {
            let mut live = self.live.borrow_mut();
            if about["frameId"].as_str() != Some(live.main_frame.as_str()) {
                return;
            }
            if about["isDefault"].as_bool() == Some(true) {
                live.page_world = Some(id);
                return;
            }
            if world["name"].as_str() != Some(scripts::WORLD) {
                return;
            }
            live.own_world = Some(id);
            live.is_pointing
        };
        if is_pointing {
            self.point(true);
        }
    }

    fn is_page_world(&self, id: &Value) -> bool {
        let world = self.live.borrow().page_world;
        world.is_some() && id.as_i64() == world
    }

    /// The controls speak. Only they can, and only about an element that someone pointed at.
    fn on_post(&self, event: &Value) {
        let is_own = {
            let live = self.live.borrow();
            event["name"].as_str() == Some(scripts::POST) && live.own_world.is_some() && event["executionContextId"].as_i64() == live.own_world
        };
        let said = event["payload"].as_str().filter(|said| is_own && said.len() <= 16_384);
        let Some(said) = said.and_then(|said| serde_json::from_str::<Value>(said).ok()) else { return };
        if said["kind"].as_str() == Some("pin") && self.address().is_some() {
            self.tell(News::Pin { pin: said });
        }
    }

    fn on_console(self: &Rc<Self>, event: &Value) {
        if !self.is_page_world(&event["executionContextId"]) {
            return;
        }
        let level = match event["type"].as_str().unwrap_or("log") {
            "error" | "assert" => "error",
            "warning" => "warn",
            level @ ("info" | "debug") => level,
            _ => "log",
        };
        let parts = event["args"].as_array().cloned().unwrap_or_default();
        // Whole objects are read as the page itself would write them. The preview of the protocol leaves things out.
        let whole = parts.iter().position(|part| part["objectId"].is_string() && part["type"] == "object" && part["subtype"] != "error");
        let mark = {
            let mut live = self.live.borrow_mut();
            live.lines += 1;
            live.lines
        };
        self.gather(json!({ "level": level, "text": cut(&spoken(&parts), LONGEST_TEXT), "mark": mark }), |live| &mut live.console);
        let Some(first) = whole else { return };
        let objects: Vec<Value> = parts.iter().map(|part| match part["objectId"].as_str() {
            Some(id) if part["subtype"] != "error" => json!({ "objectId": id }),
            _ => json!({ "value": spoken(std::slice::from_ref(part)) }),
        }).collect();
        let write = "function(...all) { return all.map(one => { if (typeof one === 'string') return one; try { return JSON.stringify(one) ?? String(one); } catch (_) { return String(one); } }).join(' ').slice(0, 2000); }";
        let view = Rc::downgrade(self);
        let on = parts[first]["objectId"].clone();
        self.call("Runtime.callFunctionOn", &json!({ "functionDeclaration": write, "objectId": on, "arguments": objects, "returnByValue": true, "silent": true }), move |answer| {
            let said = answer.ok().and_then(|answer| answer["result"]["value"].as_str().map(str::to_string));
            let (Some(view), Some(said)) = (view.upgrade(), said) else { return };
            let mut live = view.live.borrow_mut();
            if let Some(line) = live.console.iter_mut().find(|line| line["mark"] == mark) {
                line["text"] = said.into();
            }
        });
    }

    fn gather_console(&self, level: &str, said: &str) {
        self.gather(json!({ "level": level, "text": cut(said, LONGEST_TEXT) }), |live| &mut live.console);
    }

    fn on_answered(&self, event: &Value, status: Option<i64>, error: Option<&str>) {
        let id = event["requestId"].as_str().unwrap_or_default();
        let Some(request) = self.live.borrow_mut().requests.remove(id) else { return };
        let is_fine = error.is_none() && status.is_some_and(|status| status < 400);
        // Of the parts of a page only those count that are missing.
        if !request.is_call && (is_fine || error == Some("Aborted")) {
            return;
        }
        let took = event["timestamp"].as_f64().map(|now| ((now - request.began) * 1000.0).max(0.0));
        let entry = json!({
            "method": request.method, "url": request.url, "status": status, "ok": is_fine, "durationMs": took,
            "error": error.map(|error| cut(error, 500)),
        });
        self.gather(entry, |live| &mut live.network);
    }

    fn on_socket(&self, event: &Value, about: &str) {
        let about = about.to_lowercase();
        let is_hot = ["vite-hmr", "webpack-hmr", "__next", "@vite", "astro"].iter().any(|word| about.contains(word));
        let Some(id) = event["requestId"].as_str() else { return };
        let mut live = self.live.borrow_mut();
        if live.hot_sockets.len() < MOST_REQUESTS {
            *live.hot_sockets.entry(id.to_string()).or_default() |= is_hot;
        }
    }

    fn gather(&self, entry: Value, list: impl Fn(&mut Live) -> &mut Vec<Value>) {
        let mut live = self.live.borrow_mut();
        let waiting = list(&mut live);
        if waiting.len() >= MOST_WAITING {
            waiting.remove(0);
        }
        waiting.push(entry);
        if std::mem::replace(&mut live.is_gathering, true) {
            return;
        }
        let (app, which) = (self.app.clone(), Which { window: self.window.clone(), id: self.id.clone() });
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(GATHER).await;
            let told = with(&app, &which, |view| {
                let (console, network) = {
                    let mut live = view.live.borrow_mut();
                    live.is_gathering = false;
                    (std::mem::take(&mut live.console), std::mem::take(&mut live.network))
                };
                view.tell(News::Entries { console, network });
                Ok(())
            });
            let _ = told.await;
        });
    }
}

/// What a console line says without asking the page about it again.
fn spoken(parts: &[Value]) -> String {
    let one = |part: &Value| match &part["value"] {
        Value::String(said) => said.clone(),
        Value::Null => {
            let said = part["description"].as_str().or(part["unserializableValue"].as_str()).or(part["subtype"].as_str());
            said.or(part["type"].as_str()).unwrap_or_default().lines().next().unwrap_or_default().to_string()
        }
        value => value.to_string(),
    };
    parts.iter().map(one).collect::<Vec<_>>().join(" ")
}

/// Whether a development server says that it changed the page itself (Vite, Next.js and Astro).
fn is_hot_update(said: &str) -> bool {
    let plain: String = said.chars().filter(|letter| !letter.is_whitespace()).take(20_000).collect::<String>().to_lowercase();
    [r#""type":"update""#, r#""type":"full-reload""#, r#""type":"css-update""#, r#""action":"built""#, r#""action":"sync""#]
        .iter()
        .any(|words| plain.contains(words))
}

const EVENTS: [&str; 11] = [
    "Runtime.executionContextCreated",
    "Runtime.executionContextsCleared",
    "Runtime.bindingCalled",
    "Runtime.consoleAPICalled",
    "Runtime.exceptionThrown",
    "Network.requestWillBeSent",
    "Network.responseReceived",
    "Network.loadingFailed",
    "Network.webSocketCreated",
    "Network.webSocketWillSendHandshakeRequest",
    "Network.webSocketFrameReceived",
];

/// Takes everything away from the browser that a preview does not need, and listens to the rest.
unsafe fn settle(view: &Rc<View>) -> windows::core::Result<()> {
    let View { web, controller, .. } = &**view;
    let me = || Rc::downgrade(view);
    let mut token = 0i64;
    unsafe {
        let settings = web.Settings()?;
        settings.SetIsWebMessageEnabled(false)?;
        settings.SetAreHostObjectsAllowed(false)?;
        settings.SetAreDefaultScriptDialogsEnabled(false)?;
        settings.SetAreDefaultContextMenusEnabled(false)?;
        settings.SetAreDevToolsEnabled(false)?;
        settings.SetIsStatusBarEnabled(false)?;
        settings.SetIsZoomControlEnabled(false)?;
        settings.SetIsBuiltInErrorPageEnabled(false)?;
        settings.cast::<ICoreWebView2Settings3>()?.SetAreBrowserAcceleratorKeysEnabled(false)?;
        let forms: ICoreWebView2Settings4 = settings.cast()?;
        forms.SetIsPasswordAutosaveEnabled(false)?;
        forms.SetIsGeneralAutofillEnabled(false)?;
        settings.cast::<ICoreWebView2Settings5>()?.SetIsPinchZoomEnabled(false)?;
        controller.cast::<ICoreWebView2Controller4>()?.SetAllowExternalDrop(false)?;

        web.add_NavigationStarting(
            &NavigationStartingEventHandler::create(Box::new({
                let view = me();
                move |_, event| {
                    let (Some(view), Some(event)) = (view.upgrade(), event) else { return Ok(()) };
                    let mut navigation = 0;
                    event.NavigationId(&mut navigation)?;
                    let is_redirect = flag(|to| event.IsRedirected(to));
                    if !view.on_starting(&text(|to| event.Uri(to)), navigation, is_redirect) {
                        event.SetCancel(true)?;
                    }
                    Ok(())
                }
            })),
            &mut token,
        )?;
        web.add_FrameNavigationStarting(
            &NavigationStartingEventHandler::create(Box::new({
                let view = me();
                move |_, event| {
                    let Some(event) = event else { return Ok(()) };
                    let is_allowed = view.upgrade().is_some_and(|view| view.live.borrow().rules.allows(&text(|to| event.Uri(to))));
                    if !is_allowed {
                        event.SetCancel(true)?;
                    }
                    Ok(())
                }
            })),
            &mut token,
        )?;
        web.add_NavigationCompleted(
            &NavigationCompletedEventHandler::create(Box::new({
                let view = me();
                move |_, event| {
                    let (Some(view), Some(event)) = (view.upgrade(), event) else { return Ok(()) };
                    let (mut navigation, mut why, mut answer) = (0, COREWEBVIEW2_WEB_ERROR_STATUS::default(), 0);
                    event.NavigationId(&mut navigation)?;
                    event.WebErrorStatus(&mut why)?;
                    // A page that says "not found" was reached all the same.
                    let _ = event.cast::<ICoreWebView2NavigationCompletedEventArgs2>().and_then(|event| event.HttpStatusCode(&mut answer));
                    let is_reached = flag(|to| event.IsSuccess(to)) || answer >= 400;
                    let is_stopped = why == COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED || why == COREWEBVIEW2_WEB_ERROR_STATUS_CONNECTION_ABORTED;
                    view.on_completed(navigation, is_reached, is_stopped);
                    Ok(())
                }
            })),
            &mut token,
        )?;
        web.add_SourceChanged(
            &SourceChangedEventHandler::create(Box::new({
                let view = me();
                move |_, event| {
                    if let (Some(view), Some(event)) = (view.upgrade(), event) {
                        view.on_source(flag(|to| event.IsNewDocument(to)));
                    }
                    Ok(())
                }
            })),
            &mut token,
        )?;
        web.add_HistoryChanged(
            &HistoryChangedEventHandler::create(Box::new({
                let view = me();
                move |_, _| {
                    if let Some(view) = view.upgrade() {
                        view.tell_state(None);
                    }
                    Ok(())
                }
            })),
            &mut token,
        )?;
        web.add_ProcessFailed(
            &ProcessFailedEventHandler::create(Box::new({
                let view = me();
                move |_, event| {
                    let (Some(view), Some(event)) = (view.upgrade(), event) else { return Ok(()) };
                    let mut kind = COREWEBVIEW2_PROCESS_FAILED_KIND::default();
                    event.ProcessFailedKind(&mut kind)?;
                    if kind == COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED {
                        view.on_gone(true);
                    } else if kind == COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED {
                        view.on_gone(false);
                    }
                    Ok(())
                }
            })),
            &mut token,
        )?;

        // What a page may not do here.
        web.add_NewWindowRequested(
            &NewWindowRequestedEventHandler::create(Box::new(|_, event| event.map_or(Ok(()), |event| event.SetHandled(true)))),
            &mut token,
        )?;
        web.add_PermissionRequested(
            &PermissionRequestedEventHandler::create(Box::new(|_, event| {
                event.map_or(Ok(()), |event| event.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY))
            })),
            &mut token,
        )?;
        // Without a yes a question counts as no. A page that wants to keep someone does not get to ask.
        web.add_ScriptDialogOpening(
            &ScriptDialogOpeningEventHandler::create(Box::new(|_, event| {
                let Some(event) = event else { return Ok(()) };
                let mut kind = COREWEBVIEW2_SCRIPT_DIALOG_KIND::default();
                event.Kind(&mut kind)?;
                if kind == COREWEBVIEW2_SCRIPT_DIALOG_KIND_BEFOREUNLOAD { event.Accept() } else { Ok(()) }
            })),
            &mut token,
        )?;
        web.cast::<ICoreWebView2_4>()?.add_DownloadStarting(
            &DownloadStartingEventHandler::create(Box::new(|_, event| {
                let Some(event) = event else { return Ok(()) };
                event.SetCancel(true)?;
                event.SetHandled(true)
            })),
            &mut token,
        )?;
        web.cast::<ICoreWebView2_5>()?.add_ClientCertificateRequested(
            &ClientCertificateRequestedEventHandler::create(Box::new(|_, event| {
                let Some(event) = event else { return Ok(()) };
                event.SetCancel(true)?;
                event.SetHandled(true)
            })),
            &mut token,
        )?;
        web.cast::<ICoreWebView2_10>()?.add_BasicAuthenticationRequested(
            &BasicAuthenticationRequestedEventHandler::create(Box::new(|_, event| event.map_or(Ok(()), |event| event.SetCancel(true)))),
            &mut token,
        )?;
        web.cast::<ICoreWebView2_18>()?.add_LaunchingExternalUriScheme(
            &LaunchingExternalUriSchemeEventHandler::create(Box::new(|_, event| event.map_or(Ok(()), |event| event.SetCancel(true)))),
            &mut token,
        )?;
        if let Ok(web) = web.cast::<ICoreWebView2_27>() {
            web.add_ScreenCaptureStarting(
                &ScreenCaptureStartingEventHandler::create(Box::new(|_, event| event.map_or(Ok(()), |event| event.SetCancel(true)))),
                &mut token,
            )?;
        }

        // Keys and the focus.
        controller.add_AcceleratorKeyPressed(
            &AcceleratorKeyPressedEventHandler::create(Box::new({
                let view = me();
                move |_, event| {
                    let (Some(view), Some(event)) = (view.upgrade(), event) else { return Ok(()) };
                    let (mut kind, mut code) = (COREWEBVIEW2_KEY_EVENT_KIND::default(), 0);
                    event.KeyEventKind(&mut kind)?;
                    event.VirtualKey(&mut code)?;
                    let is_down = kind == COREWEBVIEW2_KEY_EVENT_KIND_KEY_DOWN || kind == COREWEBVIEW2_KEY_EVENT_KIND_SYSTEM_KEY_DOWN;
                    if view.on_key(code, is_down) {
                        event.SetHandled(true)?;
                    }
                    Ok(())
                }
            })),
            &mut token,
        )?;
        controller.add_MoveFocusRequested(
            &MoveFocusRequestedEventHandler::create(Box::new({
                let view = me();
                move |_, event| {
                    let (Some(view), Some(event)) = (view.upgrade(), event) else { return Ok(()) };
                    let mut reason = COREWEBVIEW2_MOVE_FOCUS_REASON::default();
                    event.Reason(&mut reason)?;
                    event.SetHandled(true)?;
                    view.leave();
                    view.tell(News::Leave { back: reason == COREWEBVIEW2_MOVE_FOCUS_REASON_PREVIOUS });
                    Ok(())
                }
            })),
            &mut token,
        )?;
        let focused = |on: bool, view: Weak<View>| {
            FocusChangedEventHandler::create(Box::new(move |_, _| {
                if let Some(view) = view.upgrade() {
                    view.tell(News::Focus { on });
                }
                Ok(())
            }))
        };
        controller.add_GotFocus(&focused(true, me()), &mut token)?;
        controller.add_LostFocus(&focused(false, me()), &mut token)?;

        for name in EVENTS {
            let view = me();
            web.GetDevToolsProtocolEventReceiver(&HSTRING::from(name))?.add_DevToolsProtocolEventReceived(
                &DevToolsProtocolEventReceivedEventHandler::create(Box::new(move |_, event| {
                    let (Some(view), Some(event)) = (view.upgrade(), event) else { return Ok(()) };
                    if let Ok(said) = serde_json::from_str(&text(|to| event.ParameterObjectAsJson(to))) {
                        view.on_event(name, &said);
                    }
                    Ok(())
                })),
                &mut token,
            )?;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn knows_when_a_server_changed_the_page_itself() {
        assert!(is_hot_update(r#"{"type": "update", "updates": []}"#));
        assert!(is_hot_update(r#"{"action":"built","hash":"x"}"#));
        assert!(!is_hot_update(r#"{"type":"connected"}"#));
        assert!(!is_hot_update(r#"{"type":"ping"}"#));
    }

    #[test]
    fn console_lines_read_like_the_page_wrote_them() {
        let parts = [
            json!({ "type": "string", "value": "Loaded" }),
            json!({ "type": "number", "value": 3 }),
            json!({ "type": "undefined" }),
            json!({ "type": "object", "subtype": "null", "value": null }),
            json!({ "type": "number", "unserializableValue": "NaN", "description": "NaN" }),
            json!({ "type": "object", "subtype": "error", "description": "TypeError: no\n    at x.js:1" }),
        ];
        assert_eq!(spoken(&parts), "Loaded 3 undefined null NaN TypeError: no");
    }
}
