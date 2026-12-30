//! The form of `server/tests/test_computer_trial.py`: an expense that is filled in, saved under a name, and sent. It opens
//! behind all other windows and never comes to the front. One JSON object per line says what was done to it, `state` on its
//! input asks what it knows, and it goes when its input ends.

#[cfg(windows)]
mod window {
    use serde_json::{json, Value};
    use std::cell::RefCell;
    use std::collections::BTreeMap;
    use std::io::{BufRead, Write};
    use windows::core::{w, HSTRING, PCWSTR};
    use windows::Win32::Foundation::{HINSTANCE, HWND, LPARAM, LRESULT, WPARAM};
    use windows::Win32::Graphics::Gdi::{GetStockObject, COLOR_WINDOW, DEFAULT_GUI_FONT, HBRUSH};
    use windows::Win32::Storage::EnhancedStorage::PKEY_AppUserModel_ID;
    use windows::Win32::System::Com::StructuredStorage::PROPVARIANT;
    use windows::Win32::System::Com::{CoInitializeEx, COINIT_APARTMENTTHREADED};
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::UI::Controls::BST_CHECKED;
    use windows::Win32::UI::HiDpi::{GetDpiForWindow, SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};
    use windows::Win32::UI::Input::KeyboardAndMouse::EnableWindow;
    use windows::Win32::UI::Shell::PropertiesSystem::{IPropertyStore, SHGetPropertyStoreForWindow};
    use windows::Win32::UI::WindowsAndMessaging::*;

    const NAMES: [&str; 3] = ["Name", "Email", "Amount"];
    const FIRST_FIELD: u16 = 100;
    const CATEGORY: u16 = 110;
    const PAID: u16 = 111;
    const SAVE: u16 = 112;
    const SEND: u16 = 113;
    const SAVE_AS: u16 = 114;
    const TELL_STATE: u32 = WM_APP + 1;

    // What the app itself believes. It learns of a text only when somebody has left the field, as many apps do.
    thread_local!(static KNOWN: RefCell<BTreeMap<&'static str, String>> = RefCell::default());

    fn say(what: &Value) {
        let mut out = std::io::stdout().lock();
        let _ = writeln!(out, "{what}");
        let _ = out.flush();
    }

    fn known(name: &str) -> String {
        KNOWN.with_borrow(|known| known.get(name).cloned().unwrap_or_default())
    }

    fn text_of(window: HWND) -> String {
        let mut text = vec![0u16; 4_096];
        let length = unsafe { GetWindowTextW(window, &mut text) };
        String::from_utf16_lossy(&text[..length as usize])
    }

    fn part(window: HWND, id: u16) -> HWND {
        unsafe { GetDlgItem(Some(window), i32::from(id)) }.unwrap_or_default()
    }

    fn scale(window: HWND) -> f64 {
        f64::from(unsafe { GetDpiForWindow(window) }) / 96.0
    }

    fn add(parent: HWND, class: PCWSTR, text: &str, style: u32, place: [i32; 4], id: u16) -> HWND {
        let [x, y, width, height] = place.map(|side| (f64::from(side) * scale(parent)) as i32);
        unsafe {
            let (style, menu) = (WINDOW_STYLE(style) | WS_CHILD | WS_VISIBLE, HMENU(usize::from(id) as *mut _));
            let made = CreateWindowExW(WINDOW_EX_STYLE(0), class, &HSTRING::from(text), style, x, y, width, height, Some(parent), Some(menu), None, None);
            let made = made.expect("a part of the window");
            SendMessageW(made, WM_SETFONT, Some(WPARAM(GetStockObject(DEFAULT_GUI_FONT).0 as usize)), Some(LPARAM(1)));
            made
        }
    }

    const TAB: u32 = WS_TABSTOP.0;
    const FIELD: u32 = WS_BORDER.0 | WS_TABSTOP.0 | ES_AUTOHSCROLL as u32;

    fn fill(window: HWND) {
        for (index, name) in NAMES.iter().enumerate() {
            let y = 16 + index as i32 * 32;
            add(window, w!("STATIC"), &format!("{name}:"), 0, [16, y + 2, 80, 20], 0);
            add(window, w!("EDIT"), "", FIELD, [104, y, 240, 22], FIRST_FIELD + index as u16);
        }
        add(window, w!("STATIC"), "Category:", 0, [16, 114, 80, 20], 0);
        let category = add(window, w!("COMBOBOX"), "", TAB | CBS_DROPDOWNLIST as u32, [104, 112, 240, 200], CATEGORY);
        for name in ["Travel", "Food", "Office"] {
            unsafe { SendMessageW(category, CB_ADDSTRING, None, Some(LPARAM(HSTRING::from(name).as_ptr() as isize))) };
        }
        unsafe { SendMessageW(category, CB_SETCURSEL, Some(WPARAM(0)), None) };
        add(window, w!("BUTTON"), "Paid", TAB | BS_AUTOCHECKBOX as u32, [104, 146, 100, 20], PAID);
        add(window, w!("BUTTON"), "Save\u{2026}", TAB, [104, 180, 90, 26], SAVE);
        add(window, w!("BUTTON"), "Send", TAB, [204, 180, 90, 26], SEND);
    }

    fn state(window: HWND) -> Value {
        let is_paid = unsafe { SendMessageW(part(window, PAID), BM_GETCHECK, None, None) }.0 == BST_CHECKED.0 as isize;
        let form = json!({ "known": KNOWN.with_borrow(BTreeMap::clone), "category": text_of(part(window, CATEGORY)), "paid": is_paid });
        json!({ "state": { "form": form, "active": unsafe { GetForegroundWindow() } == window } })
    }

    /// Asks for a name, in a window that lies over the form until it is answered.
    fn ask_for_name(owner: HWND) {
        unsafe {
            let size = |side: f64| (side * scale(owner)) as i32;
            let mut place = Default::default();
            let _ = GetWindowRect(owner, &mut place);
            let window = CreateWindowExW(
                WS_EX_DLGMODALFRAME | WS_EX_NOACTIVATE, w!("ExpenseName"), w!("Save the expense"), WS_POPUP | WS_CAPTION,
                place.left + size(30.0), place.top + size(60.0), size(330.0), size(140.0), Some(owner), None, None, None,
            )
            .expect("the question");
            add(window, w!("STATIC"), "Save as:", 0, [16, 18, 70, 20], 0);
            add(window, w!("EDIT"), "Expense", FIELD, [92, 16, 200, 22], SAVE_AS);
            add(window, w!("BUTTON"), "Save", TAB | BS_DEFPUSHBUTTON as u32, [104, 60, 90, 26], IDOK.0 as u16);
            add(window, w!("BUTTON"), "Cancel", TAB, [202, 60, 90, 26], IDCANCEL.0 as u16);
            let _ = EnableWindow(owner, false);
            let _ = SetWindowPos(window, Some(owner), 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
        }
    }

    unsafe extern "system" fn on_name(window: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
        let id = i32::from(w.0 as u16);
        if message != WM_COMMAND || ![IDOK.0, IDCANCEL.0].contains(&id) {
            return unsafe { DefWindowProcW(window, message, w, l) };
        }
        if id == IDOK.0 {
            say(&json!({ "did": "saved", "as": text_of(part(window, SAVE_AS)) }));
        }
        unsafe {
            if let Ok(owner) = GetWindow(window, GW_OWNER) {
                let _ = EnableWindow(owner, true);
            }
            let _ = DestroyWindow(window);
        }
        LRESULT(0)
    }

    unsafe extern "system" fn on_form(window: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
        match message {
            WM_COMMAND => {
                let (id, note) = (w.0 as u16, (w.0 >> 16) as u32);
                match id {
                    SAVE => ask_for_name(window),
                    SEND => say(&json!({ "did": "sent", "to": known("Email"), "name": known("Name"), "amount": known("Amount") })),
                    _ if note == EN_KILLFOCUS => {
                        if let Some(name) = NAMES.get(usize::from(id.wrapping_sub(FIRST_FIELD))) {
                            KNOWN.with_borrow_mut(|known| known.insert(name, text_of(part(window, id))));
                        }
                    }
                    _ => {}
                }
            }
            TELL_STATE => say(&state(window)),
            WM_DESTROY => unsafe { PostQuitMessage(0) },
            _ => return unsafe { DefWindowProcW(window, message, w, l) },
        }
        LRESULT(0)
    }

    fn listen(window: isize) {
        let tell = |message: u32| unsafe {
            let _ = PostMessageW(Some(HWND(window as *mut _)), message, WPARAM(0), LPARAM(0));
        };
        for line in std::io::stdin().lock().lines().map_while(Result::ok) {
            if line.contains("state") {
                tell(TELL_STATE);
            }
        }
        tell(WM_CLOSE);
        std::thread::sleep(std::time::Duration::from_secs(1));
        std::process::exit(0);
    }

    pub fn run() {
        unsafe {
            let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
            let instance: HINSTANCE = GetModuleHandleW(None).unwrap_or_default().into();
            let classes: [(PCWSTR, WNDPROC); 2] = [(w!("ExpenseForm"), Some(on_form)), (w!("ExpenseName"), Some(on_name))];
            for (name, work) in classes {
                let paper = HBRUSH((COLOR_WINDOW.0 + 1) as usize as *mut _);
                RegisterClassW(&WNDCLASSW { lpfnWndProc: work, hInstance: instance, lpszClassName: name, hbrBackground: paper, ..Default::default() });
            }
            let traits = WS_EX_NOACTIVATE | WS_EX_APPWINDOW;
            let window = CreateWindowExW(traits, w!("ExpenseForm"), w!("Expense"), WS_OVERLAPPEDWINDOW, 100, 100, 100, 100, None, None, Some(instance), None)
                .expect("the window");
            let store: IPropertyStore = SHGetPropertyStoreForWindow(window).expect("a place for its name");
            let _ = store.SetValue(&PKEY_AppUserModel_ID, &PROPVARIANT::from("net.oovra.hypergravity.hands.testapp"));
            fill(window);
            let (width, height) = ((390.0 * scale(window)) as i32, (260.0 * scale(window)) as i32);
            let _ = SetWindowPos(window, Some(HWND_BOTTOM), 100, 100, width, height, SWP_NOACTIVATE | SWP_SHOWWINDOW);
            let handle = window.0 as isize;
            std::thread::spawn(move || listen(handle));
            say(&json!({ "did": "ready", "window": handle }));
            let mut message = MSG::default();
            while GetMessageW(&mut message, None, 0, 0).as_bool() {
                let _ = TranslateMessage(&message);
                DispatchMessageW(&message);
            }
        }
    }
}

fn main() {
    #[cfg(windows)]
    window::run();
}
