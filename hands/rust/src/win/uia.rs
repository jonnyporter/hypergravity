//! UI Automation: what Windows tells programs that assist people about the windows of other apps.

use crate::element::Element;
use crate::geometry::{Point, Rect};
use std::sync::atomic::{AtomicU32, Ordering::Relaxed};
use std::sync::{Arc, OnceLock};
use windows::core::{Interface, BSTR};
use windows::Win32::Foundation::{HWND, POINT};
use windows::Win32::System::Com::{CoCreateInstance, CoIncrementMTAUsage, CLSCTX_INPROC_SERVER, SAFEARRAY};
use windows::Win32::System::Ole::{SafeArrayAccessData, SafeArrayGetLBound, SafeArrayGetUBound, SafeArrayUnaccessData};
use windows::Win32::System::Variant::{VARIANT, VT_ARRAY, VT_I4};
use windows::Win32::UI::Accessibility::*;

/// Everything here lives in the apartment that all threads of this program share, so any of them may use it.
#[derive(Clone)]
pub struct Handle(IUIAutomationElement);

unsafe impl Send for Handle {}
unsafe impl Sync for Handle {}

impl std::fmt::Debug for Handle {
    fn fmt(&self, to: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        to.write_str("Handle")
    }
}

/// How long an app has for one answer.
static PATIENCE: AtomicU32 = AtomicU32::new(1_000);

/// How many milliseconds an app has for an answer. Said before the first question.
pub fn be_patient(milliseconds: u32) {
    PATIENCE.store(milliseconds, Relaxed);
}

/// Why nothing was said about a thing.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Silence {
    /// It is not there any more.
    Gone,
    /// The app did not answer in time, or not at all.
    Slow,
}

impl From<windows::core::Error> for Silence {
    fn from(error: windows::core::Error) -> Silence {
        const NO_WINDOW: i32 = 0x8007_0578_u32 as i32;
        if error.code().0 == UIA_E_ELEMENTNOTAVAILABLE as i32 || error.code().0 == NO_WINDOW {
            Silence::Gone
        } else {
            Silence::Slow
        }
    }
}

const PROPERTIES: [UIA_PROPERTY_ID; 45] = [
    UIA_RuntimeIdPropertyId, UIA_ControlTypePropertyId, UIA_NamePropertyId, UIA_AutomationIdPropertyId, UIA_ClassNamePropertyId,
    UIA_FrameworkIdPropertyId, UIA_BoundingRectanglePropertyId, UIA_IsOffscreenPropertyId, UIA_IsEnabledPropertyId, UIA_IsPasswordPropertyId,
    UIA_HasKeyboardFocusPropertyId, UIA_IsKeyboardFocusablePropertyId, UIA_HelpTextPropertyId, UIA_LocalizedControlTypePropertyId,
    UIA_AriaRolePropertyId, UIA_AriaPropertiesPropertyId, UIA_NativeWindowHandlePropertyId, UIA_HeadingLevelPropertyId, UIA_ProcessIdPropertyId,
    UIA_IsTogglePatternAvailablePropertyId, UIA_ToggleToggleStatePropertyId, UIA_IsExpandCollapsePatternAvailablePropertyId,
    UIA_ExpandCollapseExpandCollapseStatePropertyId, UIA_IsSelectionItemPatternAvailablePropertyId, UIA_SelectionItemIsSelectedPropertyId,
    UIA_IsValuePatternAvailablePropertyId, UIA_ValueIsReadOnlyPropertyId, UIA_IsRangeValuePatternAvailablePropertyId, UIA_RangeValueValuePropertyId,
    UIA_IsInvokePatternAvailablePropertyId, UIA_IsTextPatternAvailablePropertyId, UIA_IsScrollItemPatternAvailablePropertyId,
    UIA_IsScrollPatternAvailablePropertyId, UIA_ScrollVerticallyScrollablePropertyId, UIA_ScrollVerticalScrollPercentPropertyId,
    UIA_ScrollVerticalViewSizePropertyId, UIA_ScrollHorizontallyScrollablePropertyId, UIA_IsGridPatternAvailablePropertyId, UIA_GridRowCountPropertyId,
    UIA_GridColumnCountPropertyId, UIA_IsDialogPropertyId, UIA_IsControlElementPropertyId, UIA_LegacyIAccessibleStatePropertyId,
    UIA_FullDescriptionPropertyId, UIA_AcceleratorKeyPropertyId,
];

/// What matters of the rows of a list that Windows draws, and of their cells. For those every single answer is a question
/// to the app of its own, so nothing is asked that they never have.
const OF_ROWS: [UIA_PROPERTY_ID; 13] = [
    UIA_RuntimeIdPropertyId, UIA_ControlTypePropertyId, UIA_NamePropertyId, UIA_AutomationIdPropertyId, UIA_FrameworkIdPropertyId,
    UIA_BoundingRectanglePropertyId, UIA_IsOffscreenPropertyId, UIA_IsEnabledPropertyId, UIA_IsTogglePatternAvailablePropertyId,
    UIA_ToggleToggleStatePropertyId, UIA_IsSelectionItemPatternAvailablePropertyId, UIA_SelectionItemIsSelectedPropertyId,
    UIA_IsPasswordPropertyId,
];

/// What a thing says about itself, asked for all at once.
#[derive(Clone, Debug)]
pub struct Facts {
    pub element: Element,
    pub kind: UIA_CONTROLTYPE_ID,
    pub name: String,
    pub identifier: String,
    pub class: String,
    pub framework: String,
    pub help: String,
    pub description: String,
    pub kind_name: String,
    /// The key that does the same.
    pub accelerator: String,
    pub aria_role: String,
    pub aria: String,
    pub frame: Rect,
    pub is_offscreen: bool,
    pub is_enabled: bool,
    pub is_password: bool,
    pub has_focus: bool,
    pub is_focusable: bool,
    pub is_dialog: bool,
    pub window: isize,
    pub pid: u32,
    pub heading: bool,
    /// 0 off, 1 on, 2 something between.
    pub toggle: Option<i32>,
    /// 0 closed, 1 open, 2 a part of it is open, 3 has nothing inside.
    pub expand: Option<i32>,
    pub selected: Option<bool>,
    /// Whether what is in it can only be read. `None`: it holds no text.
    pub is_read_only: Option<bool>,
    pub number: Option<f64>,
    pub can_invoke: bool,
    pub has_text: bool,
    pub can_come_into_sight: bool,
    pub scroll: Option<Scroll>,
    pub grid: Option<(i32, i32)>,
    /// As programs from before UI Automation see it.
    pub old_state: i32,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Scroll {
    pub is_down: bool,
    pub is_across: bool,
    /// How far down it is, in percent, and how much of the whole can be seen at once.
    pub percent: f64,
    pub view: f64,
}

impl Facts {
    pub fn has_aria(&self, what: &str) -> bool {
        self.aria.split(';').any(|part| part.trim().eq_ignore_ascii_case(what))
    }

    pub fn is_web(&self) -> bool {
        ["Chrome", "Gecko", "InternetExplorer", "WebKit"].contains(&self.framework.as_str())
    }

    /// All words that may say that it holds a secret.
    pub fn words(&self) -> [&str; 4] {
        [&self.name, &self.identifier, &self.help, &self.description]
    }
}

pub struct Uia {
    automation: IUIAutomation,
    alone: IUIAutomationCacheRequest,
    family: IUIAutomationCacheRequest,
    row: IUIAutomationCacheRequest,
    cells: IUIAutomationCacheRequest,
    seen: IUIAutomationCondition,
    walker: IUIAutomationTreeWalker,
}

unsafe impl Send for Uia {}
unsafe impl Sync for Uia {}

/// The one that everybody here uses.
pub fn uia() -> &'static Uia {
    static UIA: OnceLock<Uia> = OnceLock::new();
    UIA.get_or_init(|| Uia::new().expect("Windows has UI Automation."))
}

/// Threads that never say otherwise share one apartment, for as long as this program runs.
pub fn share_apartment() {
    static ONCE: OnceLock<()> = OnceLock::new();
    ONCE.get_or_init(|| {
        let _ = unsafe { CoIncrementMTAUsage() };
    });
}

impl Uia {
    fn new() -> windows::core::Result<Uia> {
        share_apartment();
        unsafe {
            let automation: IUIAutomation = CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)?;
            if let Ok(newer) = automation.cast::<IUIAutomation2>() {
                // Otherwise using a thing would bring its window to the front.
                let _ = newer.SetAutoSetFocus(false);
                let _ = newer.SetConnectionTimeout(PATIENCE.load(Relaxed));
                let _ = newer.SetTransactionTimeout(PATIENCE.load(Relaxed));
            }
            let request = |scope: TreeScope, properties: &[UIA_PROPERTY_ID]| -> windows::core::Result<IUIAutomationCacheRequest> {
                let request = automation.CreateCacheRequest()?;
                for property in properties {
                    request.AddProperty(*property)?;
                }
                request.SetTreeScope(scope)?;
                request.SetTreeFilter(&automation.ControlViewCondition()?)?;
                Ok(request)
            };
            let with_children = TreeScope(TreeScope_Element.0 | TreeScope_Children.0);
            let (alone, family) = (request(TreeScope_Element, &PROPERTIES)?, request(with_children, &PROPERTIES)?);
            let (row, cells) = (request(TreeScope_Element, &OF_ROWS)?, request(with_children, &OF_ROWS)?);
            let walker = automation.ControlViewWalker()?;
            let is_seen = automation.CreatePropertyCondition(UIA_IsOffscreenPropertyId, &VARIANT::from(false))?;
            let seen = automation.CreateAndCondition(&is_seen, &automation.ControlViewCondition()?)?;
            Ok(Uia { automation, alone, family, row, cells, seen, walker })
        }
    }

    pub fn window(&self, window: HWND) -> Result<(Facts, Vec<Facts>), Silence> {
        let element = unsafe { self.automation.ElementFromHandleBuildCache(window, &self.family) }?;
        Ok((facts(&element), children(&element)))
    }

    pub fn of_window(&self, window: HWND) -> Result<Facts, Silence> {
        Ok(facts(&unsafe { self.automation.ElementFromHandleBuildCache(window, &self.alone) }?))
    }

    /// A thing as it is now.
    pub fn read(&self, element: &Element) -> Result<Facts, Silence> {
        let handle = element.handle.as_ref().ok_or(Silence::Gone)?;
        Ok(facts(&unsafe { handle.0.BuildUpdatedCache(&self.alone) }?))
    }

    /// What is directly inside a thing.
    pub fn inside(&self, element: &Element) -> Result<Vec<Facts>, Silence> {
        let handle = element.handle.as_ref().ok_or(Silence::Gone)?;
        Ok(children(&unsafe { handle.0.BuildUpdatedCache(&self.family) }?))
    }

    /// The cells of a row in a list that Windows draws.
    pub fn cells(&self, row: &Element) -> Result<Vec<Facts>, Silence> {
        let handle = row.handle.as_ref().ok_or(Silence::Gone)?;
        Ok(children(&unsafe { handle.0.BuildUpdatedCache(&self.cells) }?))
    }

    /// What is directly inside a list and can be seen. The app looks through its rows itself, which is much quicker.
    /// `is_drawn`: Windows draws the list.
    pub fn seen_inside(&self, element: &Element, is_drawn: bool) -> Vec<Facts> {
        let Some(handle) = element.handle.as_ref() else { return Vec::new() };
        let request = if is_drawn { &self.row } else { &self.alone };
        unsafe { handle.0.FindAllBuildCache(TreeScope_Children, &self.seen, request) }.map(|array| list(&array)).unwrap_or_default()
    }

    pub fn parent(&self, element: &Element) -> Option<Facts> {
        let handle = element.handle.as_ref()?;
        unsafe { self.walker.GetParentElementBuildCache(&handle.0, &self.alone) }.ok().map(|parent| facts(&parent))
    }

    pub fn first_inside(&self, element: &Element) -> Option<Facts> {
        let handle = element.handle.as_ref()?;
        unsafe { self.walker.GetFirstChildElementBuildCache(&handle.0, &self.alone) }.ok().map(|child| facts(&child))
    }

    pub fn next(&self, element: &Element) -> Option<Facts> {
        let handle = element.handle.as_ref()?;
        unsafe { self.walker.GetNextSiblingElementBuildCache(&handle.0, &self.alone) }.ok().map(|next| facts(&next))
    }

    /// All things inside of one kind, however deep.
    pub fn all_inside(&self, element: &Element, kinds: &[UIA_CONTROLTYPE_ID]) -> Vec<Facts> {
        let Some(handle) = element.handle.as_ref() else { return Vec::new() };
        let found = || -> windows::core::Result<IUIAutomationElementArray> {
            unsafe {
                let mut condition: Option<IUIAutomationCondition> = None;
                for kind in kinds {
                    let one = self.automation.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(kind.0))?;
                    condition = Some(match condition {
                        Some(others) => self.automation.CreateOrCondition(&others, &one)?,
                        None => one,
                    });
                }
                let condition = condition.ok_or_else(windows::core::Error::empty)?;
                handle.0.FindAllBuildCache(TreeScope_Descendants, &condition, &self.alone)
            }
        };
        found().map(|array| list(&array)).unwrap_or_default()
    }

    pub fn focused(&self) -> Option<Facts> {
        unsafe { self.automation.GetFocusedElementBuildCache(&self.alone) }.ok().map(|element| facts(&element))
    }

    /// The part of an app that has its keyboard, also while the app is not in front.
    pub fn focus_inside(&self, element: &Element) -> Option<Facts> {
        let handle = element.handle.as_ref()?;
        unsafe {
            let condition = self.automation.CreatePropertyCondition(UIA_HasKeyboardFocusPropertyId, &VARIANT::from(true)).ok()?;
            handle.0.FindFirstBuildCache(TreeScope_Descendants, &condition, &self.alone).ok().map(|found| facts(&found))
        }
    }

    pub fn at(&self, point: Point) -> Option<Facts> {
        let place = POINT { x: point.x as i32, y: point.y as i32 };
        unsafe { self.automation.ElementFromPointBuildCache(place, &self.alone) }.ok().map(|element| facts(&element))
    }
}

fn list(array: &IUIAutomationElementArray) -> Vec<Facts> {
    let count = unsafe { array.Length() }.unwrap_or(0);
    (0..count).filter_map(|index| unsafe { array.GetElement(index) }.ok()).map(|element| facts(&element)).collect()
}

fn children(element: &IUIAutomationElement) -> Vec<Facts> {
    unsafe { element.GetCachedChildren() }.map(|array| list(&array)).unwrap_or_default()
}

fn facts(element: &IUIAutomationElement) -> Facts {
    let value = |id: UIA_PROPERTY_ID| unsafe { element.GetCachedPropertyValue(id) }.unwrap_or_default();
    let text = |id: UIA_PROPERTY_ID| BSTR::try_from(&value(id)).map(|text| text.to_string()).unwrap_or_default();
    let flag = |id: UIA_PROPERTY_ID| bool::try_from(&value(id)).unwrap_or(false);
    let whole = |id: UIA_PROPERTY_ID| i32::try_from(&value(id)).unwrap_or(0);
    let number = |id: UIA_PROPERTY_ID| f64::try_from(&value(id)).unwrap_or(0.0);
    let frame = unsafe { element.CachedBoundingRectangle() }.unwrap_or_default();
    Facts {
        element: Element { id: numbers(&value(UIA_RuntimeIdPropertyId)).into(), handle: Some(Handle(element.clone())) },
        kind: UIA_CONTROLTYPE_ID(whole(UIA_ControlTypePropertyId)),
        name: text(UIA_NamePropertyId),
        identifier: text(UIA_AutomationIdPropertyId),
        class: text(UIA_ClassNamePropertyId),
        framework: text(UIA_FrameworkIdPropertyId),
        help: text(UIA_HelpTextPropertyId),
        description: text(UIA_FullDescriptionPropertyId),
        kind_name: text(UIA_LocalizedControlTypePropertyId),
        accelerator: text(UIA_AcceleratorKeyPropertyId),
        aria_role: text(UIA_AriaRolePropertyId),
        aria: text(UIA_AriaPropertiesPropertyId),
        frame: Rect::from_edges(f64::from(frame.left), f64::from(frame.top), f64::from(frame.right), f64::from(frame.bottom)),
        is_offscreen: flag(UIA_IsOffscreenPropertyId),
        is_enabled: flag(UIA_IsEnabledPropertyId),
        is_password: flag(UIA_IsPasswordPropertyId),
        has_focus: flag(UIA_HasKeyboardFocusPropertyId),
        is_focusable: flag(UIA_IsKeyboardFocusablePropertyId),
        is_dialog: flag(UIA_IsDialogPropertyId),
        window: whole(UIA_NativeWindowHandlePropertyId) as isize,
        pid: whole(UIA_ProcessIdPropertyId) as u32,
        heading: whole(UIA_HeadingLevelPropertyId) > HeadingLevel_None.0,
        toggle: flag(UIA_IsTogglePatternAvailablePropertyId).then(|| whole(UIA_ToggleToggleStatePropertyId)),
        expand: flag(UIA_IsExpandCollapsePatternAvailablePropertyId).then(|| whole(UIA_ExpandCollapseExpandCollapseStatePropertyId)),
        selected: flag(UIA_IsSelectionItemPatternAvailablePropertyId).then(|| flag(UIA_SelectionItemIsSelectedPropertyId)),
        is_read_only: flag(UIA_IsValuePatternAvailablePropertyId).then(|| flag(UIA_ValueIsReadOnlyPropertyId)),
        number: flag(UIA_IsRangeValuePatternAvailablePropertyId).then(|| number(UIA_RangeValueValuePropertyId)),
        can_invoke: flag(UIA_IsInvokePatternAvailablePropertyId),
        has_text: flag(UIA_IsTextPatternAvailablePropertyId),
        can_come_into_sight: flag(UIA_IsScrollItemPatternAvailablePropertyId),
        scroll: flag(UIA_IsScrollPatternAvailablePropertyId).then(|| Scroll {
            is_down: flag(UIA_ScrollVerticallyScrollablePropertyId),
            is_across: flag(UIA_ScrollHorizontallyScrollablePropertyId),
            percent: number(UIA_ScrollVerticalScrollPercentPropertyId),
            view: number(UIA_ScrollVerticalViewSizePropertyId),
        }),
        grid: flag(UIA_IsGridPatternAvailablePropertyId).then(|| (whole(UIA_GridRowCountPropertyId), whole(UIA_GridColumnCountPropertyId))),
        old_state: whole(UIA_LegacyIAccessibleStatePropertyId),
    }
}

/// The numbers in a value that holds a list of them.
fn numbers(value: &VARIANT) -> Vec<i32> {
    unsafe {
        let inner = &value.Anonymous.Anonymous;
        if inner.vt.0 != VT_ARRAY.0 | VT_I4.0 {
            return Vec::new();
        }
        let array: *mut SAFEARRAY = inner.Anonymous.parray;
        let (Ok(from), Ok(to)) = (SafeArrayGetLBound(array, 1), SafeArrayGetUBound(array, 1)) else { return Vec::new() };
        let mut data = std::ptr::null_mut();
        if to < from || SafeArrayAccessData(array, &mut data).is_err() {
            return Vec::new();
        }
        let list = std::slice::from_raw_parts(data.cast::<i32>(), (to - from + 1) as usize).to_vec();
        let _ = SafeArrayUnaccessData(array);
        list
    }
}

/// What can be done to a thing. Each of them works behind other windows, and says whether the app took it.
impl Element {
    fn pattern<T: Interface>(&self, id: UIA_PATTERN_ID) -> Option<T> {
        unsafe { self.handle.as_ref()?.0.GetCurrentPatternAs(id) }.ok()
    }

    pub fn invoke(&self) -> bool {
        self.pattern::<IUIAutomationInvokePattern>(UIA_InvokePatternId).is_some_and(|pattern| unsafe { pattern.Invoke() }.is_ok())
    }

    pub fn toggle(&self) -> bool {
        self.pattern::<IUIAutomationTogglePattern>(UIA_TogglePatternId).is_some_and(|pattern| unsafe { pattern.Toggle() }.is_ok())
    }

    pub fn select(&self) -> bool {
        self.pattern::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId).is_some_and(|pattern| unsafe { pattern.Select() }.is_ok())
    }

    pub fn is_selected(&self) -> bool {
        self.pattern::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId)
            .is_some_and(|pattern| unsafe { pattern.CurrentIsSelected() }.is_ok_and(|is_selected| is_selected.as_bool()))
    }

    pub fn expand(&self) -> bool {
        self.pattern::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId).is_some_and(|pattern| unsafe { pattern.Expand() }.is_ok())
    }

    pub fn collapse(&self) -> bool {
        self.pattern::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId).is_some_and(|pattern| unsafe { pattern.Collapse() }.is_ok())
    }

    pub fn set_value(&self, text: &str) -> bool {
        self.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId).is_some_and(|pattern| unsafe { pattern.SetValue(&BSTR::from(text)) }.is_ok())
    }

    pub fn value(&self) -> Option<String> {
        let pattern = self.pattern::<IUIAutomationValuePattern>(UIA_ValuePatternId)?;
        unsafe { pattern.CurrentValue() }.ok().map(|text| text.to_string())
    }

    /// Gives the keyboard to it inside its app. The usual way would bring its window to the front as well.
    pub fn focus_quietly(&self) -> bool {
        const TAKES_FOCUS: i32 = 1;
        self.pattern::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId).is_some_and(|pattern| unsafe { pattern.Select(TAKES_FOCUS) }.is_ok())
    }

    pub fn number(&self) -> Option<f64> {
        let pattern = self.pattern::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId)?;
        unsafe { pattern.CurrentValue() }.ok()
    }

    /// How much one step of a slider is, and between which numbers it moves.
    pub fn number_steps(&self) -> Option<(f64, f64, f64)> {
        let pattern = self.pattern::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId)?;
        unsafe { Some((pattern.CurrentSmallChange().ok()?, pattern.CurrentMinimum().ok()?, pattern.CurrentMaximum().ok()?)) }
    }

    pub fn set_number(&self, number: f64) -> bool {
        self.pattern::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId).is_some_and(|pattern| unsafe { pattern.SetValue(number) }.is_ok())
    }

    /// The text in it, and none when it has none. `limit` counts letters.
    pub fn text(&self, limit: i32) -> Option<String> {
        let pattern = self.pattern::<IUIAutomationTextPattern>(UIA_TextPatternId)?;
        unsafe { pattern.DocumentRange().ok()?.GetText(limit) }.ok().map(|text| text.to_string())
    }

    /// The part of a long text that can be seen.
    pub fn visible_text(&self, limit: i32) -> Option<String> {
        let pattern = self.pattern::<IUIAutomationTextPattern>(UIA_TextPatternId)?;
        unsafe {
            let ranges = pattern.GetVisibleRanges().ok()?;
            let mut text = String::new();
            for index in 0..ranges.Length().ok()?.min(200) {
                text.push_str(&ranges.GetElement(index).ok()?.GetText(limit).ok()?.to_string());
            }
            Some(text)
        }
    }

    /// Puts the cursor behind the text, where it is after somebody typed it.
    pub fn go_to_end(&self) -> bool {
        let Some(pattern) = self.pattern::<IUIAutomationTextPattern>(UIA_TextPatternId) else { return false };
        let go = || unsafe {
            let whole = pattern.DocumentRange()?;
            whole.MoveEndpointByRange(TextPatternRangeEndpoint_Start, &whole, TextPatternRangeEndpoint_End)?;
            whole.Select()
        };
        go().is_ok()
    }

    /// The name of what is chosen in a list.
    pub fn chosen(&self) -> Option<String> {
        let pattern = self.pattern::<IUIAutomationSelectionPattern>(UIA_SelectionPatternId)?;
        unsafe { pattern.GetCurrentSelection().ok()?.GetElement(0).ok()?.CurrentName() }.ok().map(|name| name.to_string())
    }

    /// Some rows of a long table, without asking for the others.
    pub fn grid_rows(&self, rows: std::ops::Range<usize>) -> Vec<Facts> {
        let Some(pattern) = self.pattern::<IUIAutomationGridPattern>(UIA_GridPatternId) else { return Vec::new() };
        let row = |index: usize| {
            let cell = unsafe { pattern.GetItem(index as i32, 0) }.ok()?;
            unsafe { uia().walker.GetParentElementBuildCache(&cell, &uia().row) }.ok().map(|row| facts(&row))
        };
        rows.map_while(row).collect()
    }

    pub fn show(&self) -> bool {
        self.pattern::<IUIAutomationScrollItemPattern>(UIA_ScrollItemPatternId).is_some_and(|pattern| unsafe { pattern.ScrollIntoView() }.is_ok())
    }

    /// How far it is scrolled across and down, in percent. Below zero it can't be scrolled that way.
    pub fn scrolled(&self) -> Option<(f64, f64)> {
        let pattern = self.pattern::<IUIAutomationScrollPattern>(UIA_ScrollPatternId)?;
        unsafe { Some((pattern.CurrentHorizontalScrollPercent().ok()?, pattern.CurrentVerticalScrollPercent().ok()?)) }
    }

    /// How much of the whole can be seen at once, across and down, in percent.
    pub fn scroll_view(&self) -> Option<(f64, f64)> {
        let pattern = self.pattern::<IUIAutomationScrollPattern>(UIA_ScrollPatternId)?;
        unsafe { Some((pattern.CurrentHorizontalViewSize().ok()?, pattern.CurrentVerticalViewSize().ok()?)) }
    }

    /// Percent across and down. `None` leaves a direction as it is.
    pub fn scroll_to(&self, across: Option<f64>, down: Option<f64>) -> bool {
        let Some(pattern) = self.pattern::<IUIAutomationScrollPattern>(UIA_ScrollPatternId) else { return false };
        let percent = |given: Option<f64>| given.map_or(UIA_ScrollPatternNoScroll, |percent| percent.clamp(0.0, 100.0));
        unsafe { pattern.SetScrollPercent(percent(across), percent(down)) }.is_ok()
    }

    /// Opens the menu that belongs to it, where the app knows of one.
    pub fn show_menu(&self) -> bool {
        let newer = self.handle.as_ref().and_then(|handle| handle.0.cast::<IUIAutomationElement3>().ok());
        newer.is_some_and(|element| unsafe { element.ShowContextMenu() }.is_ok())
    }

    /// Gives it the keyboard. The app may come to the front with that, so it is only for one that is there already.
    /// It brings the window to the front too, by force. So this is only for one that is there already.
    pub fn focus(&self) -> bool {
        self.handle.as_ref().is_some_and(|handle| unsafe { handle.0.SetFocus() }.is_ok())
    }
}

impl Facts {
    pub fn id(&self) -> Arc<[i32]> {
        self.element.id.clone()
    }
}
