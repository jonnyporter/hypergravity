//! A window with a bit of everything, for the tests. It never comes to the front by itself, and says on its output what
//! was done to it. It goes when its input ends.

#[cfg(windows)]
mod window {
    use std::cell::RefCell;
    use std::io::{Read, Write};
    use windows::core::{w, PCWSTR, HSTRING, PWSTR};
    use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, RECT, WPARAM};
    use windows::Win32::Graphics::Gdi::{
        BeginPaint, CreateSolidBrush, DeleteObject, EndPaint, FillRect, GetStockObject, DEFAULT_GUI_FONT, HBRUSH, PAINTSTRUCT, COLOR_WINDOW,
    };
    use windows::Win32::System::Com::{CoInitializeEx, COINIT_APARTMENTTHREADED};
    use windows::Win32::System::Com::StructuredStorage::PROPVARIANT;
    use windows::Win32::System::LibraryLoader::GetModuleHandleW;
    use windows::Win32::Storage::EnhancedStorage::PKEY_AppUserModel_ID;
    use windows::Win32::UI::Controls::{
        InitCommonControlsEx, ICC_BAR_CLASSES, ICC_LISTVIEW_CLASSES, INITCOMMONCONTROLSEX, LVCF_TEXT, LVCF_WIDTH, LVCOLUMNW, LVIF_TEXT, LVITEMW,
        LVM_INSERTCOLUMNW, LVM_INSERTITEMW, LVM_SETITEMTEXTW, LVS_REPORT, LVS_SHOWSELALWAYS, LVS_SINGLESEL, TRACKBAR_CLASSW, WC_LISTVIEWW, BST_CHECKED, EM_SETCUEBANNER,
    };
    use windows::Win32::UI::HiDpi::{GetDpiForWindow, SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};
    use windows::Win32::UI::Input::KeyboardAndMouse::{EnableWindow, GetKeyState, VK_CONTROL, VK_SHIFT};
    use windows::Win32::UI::Shell::PropertiesSystem::{IPropertyStore, SHGetPropertyStoreForWindow};
    use windows::Win32::UI::Shell::SetWindowSubclass;
    use windows::Win32::UI::WindowsAndMessaging::*;

    const COUNT: u16 = 101;
    const ASK: u16 = 102;
    const CLOCK: u16 = 103;
    const SAVE: u16 = 201;
    const PDF: u16 = 202;
    const COPY: u16 = 203;
    const PRINT: u16 = 204;
    const OPEN_ROW: u16 = 205;
    const LIST: u16 = 301;
    const CHOICE: u16 = 302;
    const NAME: u16 = 303;

    #[derive(Default)]
    struct Parts {
        count: usize,
        total: HWND,
        list: HWND,
    }

    thread_local!(static PARTS: RefCell<Parts> = RefCell::default());

    fn say(what: &str) {
        let mut out = std::io::stdout().lock();
        let _ = writeln!(out, "{what}");
        let _ = out.flush();
    }

    fn text_of(window: HWND) -> String {
        let mut text = vec![0u16; 4_096];
        let length = unsafe { GetWindowTextW(window, &mut text) };
        String::from_utf16_lossy(&text[..length as usize])
    }

    struct Maker {
        parent: HWND,
        instance: HINSTANCE,
        scale: f64,
    }

    impl Maker {
        fn add(&self, class: PCWSTR, text: &str, style: u32, place: [i32; 4], id: u16) -> HWND {
            let [x, y, width, height] = place.map(|side| (f64::from(side) * self.scale) as i32);
            let style = WINDOW_STYLE(style) | WS_CHILD | WS_VISIBLE;
            unsafe {
                let made = CreateWindowExW(
                    WINDOW_EX_STYLE(0), class, &HSTRING::from(text), style, x, y, width, height, Some(self.parent), Some(HMENU(id as usize as *mut _)),
                    Some(self.instance), None,
                )
                .expect("a part of the window");
                SendMessageW(made, WM_SETFONT, Some(WPARAM(GetStockObject(DEFAULT_GUI_FONT).0 as usize)), Some(LPARAM(1)));
                made
            }
        }
    }

    const TAB: u32 = WS_TABSTOP.0;
    const EDGE: u32 = WS_BORDER.0 | WS_TABSTOP.0;

    fn fill(parent: HWND, instance: HINSTANCE) {
        let make = Maker { parent, instance, scale: f64::from(unsafe { GetDpiForWindow(parent) }) / 96.0 };
        make.add(w!("STATIC"), "Name:", 0, [16, 16, 80, 20], 0);
        make.add(w!("EDIT"), "Jane", EDGE | ES_AUTOHSCROLL as u32, [104, 14, 200, 22], NAME);
        make.add(w!("STATIC"), "Password:", 0, [16, 46, 80, 20], 0);
        make.add(w!("EDIT"), "hunter-secret-1", EDGE | ES_PASSWORD as u32, [104, 44, 200, 22], 0);
        make.add(w!("STATIC"), "API key:", 0, [16, 76, 80, 20], 0);
        make.add(w!("EDIT"), "sk-visible-secret-2", EDGE, [104, 74, 200, 22], 0);
        make.add(w!("STATIC"), "City:", 0, [16, 106, 80, 20], 0);
        let hint = make.add(w!("EDIT"), "", EDGE, [104, 104, 200, 22], 0);
        unsafe { SendMessageW(hint, EM_SETCUEBANNER, Some(WPARAM(1)), Some(LPARAM(w!("Where you live").0 as isize))) };
        make.add(w!("STATIC"), "Note:", 0, [16, 136, 80, 20], 0);
        let lines: Vec<String> = (1..=60).map(|line| format!("Line {line}")).collect();
        let many = EDGE | WS_VSCROLL.0 | (ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN) as u32;
        make.add(w!("EDIT"), &lines.join("\r\n"), many, [104, 134, 200, 80], 0);
        let check = make.add(w!("BUTTON"), "Send news", TAB | BS_AUTOCHECKBOX as u32, [16, 224, 140, 20], 0);
        unsafe { SendMessageW(check, BM_SETCHECK, Some(WPARAM(BST_CHECKED.0 as usize)), None) };
        make.add(w!("BUTTON"), "Small", WS_GROUP.0 | TAB | BS_AUTORADIOBUTTON as u32, [16, 248, 80, 20], 0);
        make.add(w!("BUTTON"), "Large", BS_AUTORADIOBUTTON as u32, [104, 248, 80, 20], 0);
        make.add(w!("STATIC"), "Color:", WS_GROUP.0, [16, 280, 80, 20], 0);
        let choice = make.add(w!("COMBOBOX"), "", TAB | CBS_DROPDOWNLIST as u32, [104, 276, 200, 200], CHOICE);
        for name in ["Red", "Green", "Blue", "Green tea"] {
            unsafe { SendMessageW(choice, CB_ADDSTRING, None, Some(LPARAM(HSTRING::from(name).as_ptr() as isize))) };
        }
        unsafe { SendMessageW(choice, CB_SETCURSEL, Some(WPARAM(0)), None) };
        make.add(w!("BUTTON"), "Count", TAB | BS_DEFPUSHBUTTON as u32, [16, 310, 90, 26], COUNT);
        make.add(w!("BUTTON"), "Ask", TAB, [112, 310, 90, 26], ASK);
        let off = make.add(w!("BUTTON"), "Never", TAB, [208, 310, 90, 26], 0);
        let _ = unsafe { EnableWindow(off, false) };
        let total = make.add(w!("STATIC"), "Total 0", 0, [16, 344, 200, 20], 0);
        make.add(w!("STATIC"), "Volume:", 0, [16, 372, 80, 20], 0);
        make.add(TRACKBAR_CLASSW, "", TAB, [104, 368, 200, 28], 0);

        let list = make.add(WC_LISTVIEWW, "", EDGE | LVS_REPORT | LVS_SHOWSELALWAYS | LVS_SINGLESEL, [330, 16, 360, 220], LIST);
        for (index, (title, width)) in [("Number", 90), ("Name", 140), ("Amount", 90)].into_iter().enumerate() {
            let mut title = HSTRING::from(title).to_vec();
            title.push(0);
            let width = (f64::from(width) * make.scale) as i32;
            let column = LVCOLUMNW { mask: LVCF_TEXT | LVCF_WIDTH, cx: width, pszText: PWSTR(title.as_mut_ptr()), ..Default::default() };
            unsafe { SendMessageW(list, LVM_INSERTCOLUMNW, Some(WPARAM(index)), Some(LPARAM(&column as *const _ as isize))) };
        }
        for row in 0..500 {
            let texts = [format!("R-{}", 1_000 + row), ["Ashdown", "Birch", "Cole"][row % 3].to_owned(), format!("{}.50", 70 + row)];
            for (cell, text) in texts.iter().enumerate() {
                let mut text: Vec<u16> = text.encode_utf16().chain([0]).collect();
                let item = LVITEMW { mask: LVIF_TEXT, iItem: row as i32, iSubItem: cell as i32, pszText: PWSTR(text.as_mut_ptr()), ..Default::default() };
                let message = if cell == 0 { LVM_INSERTITEMW } else { LVM_SETITEMTEXTW };
                unsafe { SendMessageW(list, message, Some(WPARAM(if cell == 0 { 0 } else { row })), Some(LPARAM(&item as *const _ as isize))) };
            }
        }
        make.add(w!("HypergravityDrawing"), "", 0, [330, 250, 360, 200], 0);
        make.add(w!("STATIC"), "0", 0, [16, 410, 200, 20], CLOCK);
        PARTS.with_borrow_mut(|parts| (parts.total, parts.list) = (total, list));
        for (part, name) in [(list, 0), (choice, 1), (unsafe { GetDlgItem(Some(parent), i32::from(NAME)) }.unwrap(), 2)] {
            let _ = unsafe { SetWindowSubclass(part, Some(on_part), name, 0) };
        }
    }

    /// Says which keys and clicks arrive in the parts.
    unsafe extern "system" fn on_part(window: HWND, message: u32, w: WPARAM, l: LPARAM, name: usize, _: usize) -> LRESULT {
        let part = ["list", "choice", "name"][name];
        match message {
            WM_KEYDOWN => {
                let held = |key: u16| unsafe { GetKeyState(i32::from(key)) } < 0;
                say(&format!("key {} ctrl={} shift={} in {part}", w.0, held(VK_CONTROL.0), held(VK_SHIFT.0)));
            }
            WM_CONTEXTMENU if name == 0 => {
                show_row_menu(window);
                return LRESULT(0);
            }
            _ => {}
        }
        unsafe { windows::Win32::UI::Shell::DefSubclassProc(window, message, w, l) }
    }

    fn show_row_menu(window: HWND) {
        unsafe {
            let menu = CreatePopupMenu().expect("a menu");
            let _ = AppendMenuW(menu, MF_STRING, usize::from(OPEN_ROW), w!("&Open row"));
            let _ = AppendMenuW(menu, MF_STRING, usize::from(COPY), w!("&Copy\tCtrl+C"));
            let mut place = RECT::default();
            let _ = GetWindowRect(window, &mut place);
            let parent = GetParent(window).unwrap_or(window);
            let _ = TrackPopupMenu(menu, TPM_LEFTALIGN, place.left + 20, place.top + 40, None, parent, None);
            let _ = DestroyMenu(menu);
        }
    }

    fn menus() -> HMENU {
        unsafe {
            let (bar, file, more, edit) = (CreateMenu().unwrap(), CreatePopupMenu().unwrap(), CreatePopupMenu().unwrap(), CreatePopupMenu().unwrap());
            let _ = AppendMenuW(more, MF_STRING, usize::from(PDF), w!("&PDF..."));
            let _ = AppendMenuW(file, MF_STRING, usize::from(SAVE), w!("&Save\tCtrl+S"));
            let _ = AppendMenuW(file, MF_POPUP, more.0 as usize, w!("&Export"));
            let _ = AppendMenuW(file, MF_SEPARATOR, 0, None);
            let _ = AppendMenuW(file, MF_STRING, usize::from(PRINT), w!("P&rint\tCtrl+P"));
            let _ = AppendMenuW(edit, MF_STRING, usize::from(COPY), w!("&Copy\tCtrl+C"));
            let _ = AppendMenuW(bar, MF_POPUP, file.0 as usize, w!("&File"));
            let _ = AppendMenuW(bar, MF_POPUP, edit.0 as usize, w!("&Edit"));
            bar
        }
    }

    unsafe extern "system" fn on_drawing(window: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
        let place = || (l.0 as i16, (l.0 >> 16) as i16);
        match message {
            WM_PAINT => unsafe {
                let mut paint = PAINTSTRUCT::default();
                let canvas = BeginPaint(window, &mut paint);
                let mut all = RECT::default();
                let _ = GetClientRect(window, &mut all);
                for step in 0..6 {
                    let side = all.right / 14;
                    let left = side + step * 2 * side;
                    let square = RECT { left, top: side + step * side / 2, right: left + side, bottom: 2 * side + step * side / 2 };
                    let brush = CreateSolidBrush(COLORREF(0x0040_20c0 + step as u32 * 0x1000));
                    FillRect(canvas, &square, brush);
                    let _ = DeleteObject(brush.into());
                }
                let _ = EndPaint(window, &paint);
                LRESULT(0)
            },
            WM_LBUTTONDOWN | WM_LBUTTONUP | WM_RBUTTONDOWN | WM_MOUSEWHEEL => {
                let name = match message {
                    WM_LBUTTONDOWN => "down",
                    WM_LBUTTONUP => "up",
                    WM_RBUTTONDOWN => "right",
                    _ => "wheel",
                };
                say(&format!("{name} {:?}", place()));
                LRESULT(0)
            }
            _ => unsafe { DefWindowProcW(window, message, w, l) },
        }
    }

    unsafe extern "system" fn on_window(window: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
        match message {
            // A slider that was let go says where it is.
            WM_HSCROLL if w.0 & 0xffff == SB_THUMBPOSITION.0 as usize => {
                say(&format!("volume {}", w.0 >> 16));
                LRESULT(0)
            }
            WM_COMMAND => {
                let (id, note) = (w.0 as u16, (w.0 >> 16) as u32);
                match id {
                    COUNT => PARTS.with_borrow_mut(|parts| {
                        parts.count += 1;
                        let _ = unsafe { SetWindowTextW(parts.total, &HSTRING::from(format!("Total {}", parts.count))) };
                        say("count");
                    }),
                    ASK => ask(window),
                    SAVE => say("save"),
                    PDF => say("pdf"),
                    COPY => say("copy"),
                    PRINT => say("print"),
                    OPEN_ROW => say("open row"),
                    NAME if note == EN_CHANGE => say(&format!("name {}", text_of(HWND(l.0 as *mut _)))),
                    CHOICE if note == CBN_SELCHANGE => say("choice"),
                    _ => {}
                }
                LRESULT(0)
            }
            WM_INITMENUPOPUP => {
                // Printing is switched off as long as nothing was counted.
                let state = if PARTS.with_borrow(|parts| parts.count) == 0 { MF_GRAYED } else { MF_ENABLED };
                let _ = unsafe { EnableMenuItem(HMENU(w.0 as *mut _), u32::from(PRINT), state) };
                LRESULT(0)
            }
            WM_ACTIVATE => {
                say(&format!("active {}", w.0 & 0xffff));
                unsafe { DefWindowProcW(window, message, w, l) }
            }
            WM_TIMER => {
                let clock = unsafe { GetDlgItem(Some(window), i32::from(CLOCK)) };
                if let Ok(clock) = clock {
                    let now = text_of(clock).parse::<u32>().unwrap_or(0) + 1;
                    let _ = unsafe { SetWindowTextW(clock, &HSTRING::from(now.to_string())) };
                }
                LRESULT(0)
            }
            WM_DESTROY => {
                unsafe { PostQuitMessage(0) };
                LRESULT(0)
            }
            _ => unsafe { DefWindowProcW(window, message, w, l) },
        }
    }

    unsafe extern "system" fn on_question(window: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
        if message == WM_COMMAND && [IDOK.0, IDCANCEL.0].contains(&((w.0 & 0xffff) as i32)) || message == WM_CLOSE {
            say(if w.0 & 0xffff == IDOK.0 as usize { "yes" } else { "no" });
            unsafe {
                if let Ok(owner) = GetWindow(window, GW_OWNER) {
                    let _ = EnableWindow(owner, true);
                }
                let _ = DestroyWindow(window);
            }
            return LRESULT(0);
        }
        unsafe { DefWindowProcW(window, message, w, l) }
    }

    /// A question that has to be answered before anything else in the window. It does not take the front.
    fn ask(owner: HWND) {
        unsafe {
            let instance: HINSTANCE = GetModuleHandleW(None).unwrap().into();
            let scale = f64::from(GetDpiForWindow(owner)) / 96.0;
            let mut place = RECT::default();
            let _ = GetWindowRect(owner, &mut place);
            let window = CreateWindowExW(
                WS_EX_DLGMODALFRAME | WS_EX_NOACTIVATE, w!("HypergravityQuestion"), w!("Delete everything?"), WS_POPUP | WS_CAPTION | WS_SYSMENU,
                place.left + 60, place.top + 80, (360.0 * scale) as i32, (160.0 * scale) as i32, Some(owner), None, Some(instance), None,
            )
            .expect("the question");
            let make = Maker { parent: window, instance, scale };
            make.add(w!("STATIC"), "This deletes 42 files.", 0, [16, 16, 300, 20], 0);
            make.add(w!("BUTTON"), "Delete", TAB | BS_DEFPUSHBUTTON as u32, [140, 70, 90, 26], IDOK.0 as u16);
            make.add(w!("BUTTON"), "Cancel", TAB, [236, 70, 90, 26], IDCANCEL.0 as u16);
            let _ = EnableWindow(owner, false);
            let _ = SetWindowPos(window, Some(owner), 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
        }
    }

    pub fn run() {
        // `--clock`: a number that never rests.
        let has_clock = std::env::args().any(|argument| argument == "--clock");
        unsafe {
            let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
            let _ = InitCommonControlsEx(&INITCOMMONCONTROLSEX { dwSize: size_of::<INITCOMMONCONTROLSEX>() as u32, dwICC: ICC_LISTVIEW_CLASSES | ICC_BAR_CLASSES });
            let instance: HINSTANCE = GetModuleHandleW(None).unwrap().into();
            let classes: [(PCWSTR, WNDPROC); 3] =
                [(w!("HypergravityTest"), Some(on_window)), (w!("HypergravityDrawing"), Some(on_drawing)), (w!("HypergravityQuestion"), Some(on_question))];
            for (name, work) in classes {
                let class = WNDCLASSW {
                    lpfnWndProc: work,
                    hInstance: instance,
                    lpszClassName: name,
                    hbrBackground: HBRUSH((COLOR_WINDOW.0 + 1) as usize as *mut _),
                    hCursor: LoadCursorW(None, IDC_ARROW).unwrap_or_default(),
                    ..Default::default()
                };
                RegisterClassW(&class);
            }
            let window = CreateWindowExW(
                WS_EX_NOACTIVATE | WS_EX_APPWINDOW, w!("HypergravityTest"), w!("Hands test"), WS_OVERLAPPEDWINDOW, 80, 80, 100, 100, None, Some(menus()), Some(instance), None,
            )
            .expect("the window");
            let store: IPropertyStore = SHGetPropertyStoreForWindow(window).expect("a place for its name");
            let _ = store.SetValue(&PKEY_AppUserModel_ID, &PROPVARIANT::from("net.oovra.hypergravity.hands.testapp"));
            let scale = f64::from(GetDpiForWindow(window)) / 96.0;
            fill(window, instance);
            let size = [730.0, 540.0].map(|side| (side * scale) as i32);
            // Behind everything, so that nobody sees much of it.
            let _ = SetWindowPos(window, Some(HWND_BOTTOM), 80, 80, size[0], size[1], SWP_NOACTIVATE | SWP_SHOWWINDOW);
            if has_clock {
                SetTimer(Some(window), 1, 40, None);
            }
            let handle = window.0 as isize;
            std::thread::spawn(move || {
                let _ = std::io::stdin().read_to_end(&mut Vec::new());
                let _ = PostMessageW(Some(HWND(handle as *mut _)), WM_CLOSE, WPARAM(0), LPARAM(0));
                std::thread::sleep(std::time::Duration::from_secs(1));
                std::process::exit(0);
            });
            say(&format!("ready {handle} {}", std::process::id()));
            let mut message = MSG::default();
            while GetMessageW(&mut message, None, 0, 0).as_bool() {
                if !IsDialogMessageW(window, &message).as_bool() {
                    let _ = TranslateMessage(&message);
                    DispatchMessageW(&message);
                }
            }
        }
    }
}

fn main() {
    #[cfg(windows)]
    window::run();
}
