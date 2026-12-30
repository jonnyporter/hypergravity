//! What the screen shows, for the phone of the person. Windows gives a picture only when something changed, with the
//! pointer in it, and without the windows that want to be in no picture.

use super::encoder::Encoder;
use super::scaler::{Card, Scaler};
use super::uia::share_apartment;
use crate::screen::{Failure, Latest, Quality, Source};
use std::sync::atomic::{AtomicBool, Ordering::Relaxed};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};
use windows::core::Interface;
use windows::Foundation::TypedEventHandler;
use windows::Graphics::Capture::{Direct3D11CaptureFrame, Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession};
use windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
use windows::Graphics::DirectX::DirectXPixelFormat;
use windows::Win32::Foundation::{E_ACCESSDENIED, POINT};
use windows::Win32::Graphics::Direct3D11::{ID3D11Texture2D, D3D11_TEXTURE2D_DESC};
use windows::Win32::Graphics::Dxgi::IDXGIDevice;
use windows::Win32::Graphics::Gdi::{MonitorFromPoint, MONITOR_DEFAULTTOPRIMARY};
use windows::Win32::System::WinRT::Direct3D11::{CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess};
use windows::Win32::System::WinRT::Graphics::Capture::IGraphicsCaptureItemInterop;

/// One that waits for the phone, one that is drawn into, and one to spare.
const FRAMES: i32 = 3;
const PATIENCE: Duration = Duration::from_secs(2);

type Pictures = Arc<Mutex<Latest<Direct3D11CaptureFrame>>>;

fn lock<T>(what: &Mutex<T>) -> MutexGuard<'_, T> {
    what.lock().unwrap_or_else(|broken| broken.into_inner())
}

fn unavailable(error: windows::core::Error) -> Failure {
    // The person can switch off in the settings of Windows that programs take pictures of the screen.
    if error.code() == E_ACCESSDENIED { Failure::Permission } else { Failure::Unavailable }
}

/// Windows stops when these are closed, not when they are forgotten.
struct Running {
    card: Card,
    pool: Direct3D11CaptureFramePool,
    session: GraphicsCaptureSession,
    /// Says when the screen is gone, for as long as somebody holds it.
    _item: GraphicsCaptureItem,
}

impl Drop for Running {
    fn drop(&mut self) {
        let _ = self.session.Close();
        let _ = self.pool.Close();
    }
}

/// What turns pictures into packets, for one level and one size of the screen.
struct Work {
    level: usize,
    source: (u32, u32),
    scaler: Scaler,
    encoder: Encoder,
}

// Made in the apartment that all threads share, and used by one of them at a time.
unsafe impl Send for Work {}
unsafe impl Send for Running {}

type FindItem = Box<dyn Fn(&IGraphicsCaptureItemInterop) -> windows::core::Result<GraphicsCaptureItem> + Send + Sync>;

pub struct Capture {
    find: FindItem,
    pictures: Pictures,
    running: Mutex<Option<Running>>,
    work: Mutex<Option<Work>>,
    drawn: Mutex<Option<Instant>>,
    began: Instant,
    is_stopped: AtomicBool,
}

impl Capture {
    /// The main screen.
    pub fn of_screen() -> Capture {
        Capture::of(Box::new(|maker| unsafe { maker.CreateForMonitor(MonitorFromPoint(POINT::default(), MONITOR_DEFAULTTOPRIMARY)) }))
    }

    fn of(find: FindItem) -> Capture {
        Capture {
            find,
            pictures: Pictures::default(),
            running: Mutex::default(),
            work: Mutex::default(),
            drawn: Mutex::default(),
            began: Instant::now(),
            is_stopped: AtomicBool::new(false),
        }
    }

    fn run(&self) -> windows::core::Result<Running> {
        share_apartment();
        let card = Card::new()?;
        let device: IDirect3DDevice = unsafe { CreateDirect3D11DeviceFromDXGIDevice(&card.device.cast::<IDXGIDevice>()?) }?.cast()?;
        let item = (self.find)(&windows::core::factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>()?)?;
        let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(&device, DirectXPixelFormat::B8G8R8A8UIntNormalized, FRAMES, item.Size()?)?;
        let pictures = self.pictures.clone();
        pool.FrameArrived(&TypedEventHandler::new(move |pool: windows::core::Ref<'_, Direct3D11CaptureFramePool>, _| {
            // An older one that nobody took goes back to Windows, so there is always room for the newest.
            while let Some(picture) = pool.as_ref().and_then(|pool| pool.TryGetNextFrame().ok()) {
                lock(&pictures).put(picture);
            }
            Ok(())
        }))?;
        let pictures = self.pictures.clone();
        item.Closed(&TypedEventHandler::new(move |_, _| {
            lock(&pictures).fail(Failure::Locked);
            Ok(())
        }))?;
        let session = pool.CreateCaptureSession(&item)?;
        let _ = session.SetIsCursorCaptureEnabled(true);
        session.StartCapture()?;
        Ok(Running { card, pool, session, _item: item })
    }

    /// Takes the newest picture over, or shows the last one again when the phone wants another size.
    fn film(&self, picture: Option<&ID3D11Texture2D>, level: usize) -> Result<Option<Vec<u8>>, Failure> {
        let running = lock(&self.running);
        let card = &running.as_ref().ok_or(Failure::Stopped)?.card;
        let mut work = lock(&self.work);
        let size_of = |picture: &ID3D11Texture2D| {
            let mut about = D3D11_TEXTURE2D_DESC::default();
            unsafe { picture.GetDesc(&mut about) };
            (about.Width, about.Height)
        };
        let Some(source) = picture.map(size_of).or(work.as_ref().map(|work| work.source)) else { return Ok(None) };
        if work.as_ref().is_none_or(|work| work.level != level || work.source != source) {
            let quality = Quality::LEVELS[level];
            let (width, height) = quality.size(source.0, source.1);
            let scaler = Scaler::new(card, source, (width, height)).map_err(unavailable)?;
            if let Some(before) = work.as_ref().filter(|before| before.source == source) {
                scaler.take(before.scaler.source());
            }
            *work = Some(Work { level, source, scaler, encoder: Encoder::new(width, height, quality)? });
        }
        let work = work.as_mut().ok_or(Failure::Unavailable)?;
        if let Some(picture) = picture {
            work.scaler.take(picture);
        }
        let film = work.scaler.film().map_err(unavailable)?;
        work.encoder.encode(&film, self.began.elapsed())
    }
}

impl Source for Capture {
    fn failure(&self) -> Option<Failure> {
        lock(&self.pictures).failure()
    }

    fn start(&self) -> Result<(), Failure> {
        if !GraphicsCaptureSession::IsSupported().unwrap_or(false) {
            return Err(Failure::Unavailable);
        }
        let running = self.run().map_err(unavailable)?;
        *lock(&self.running) = Some(running);
        Ok(())
    }

    fn next(&self, level: usize) -> Result<Option<Vec<u8>>, Failure> {
        let quality = Quality::LEVELS.get(level).ok_or(Failure::Invalid)?;
        let is_other = lock(&self.work).as_ref().is_some_and(|work| work.level != level);
        let until = Instant::now() + PATIENCE;
        let pause = Duration::from_secs(1) / quality.per_second;
        // Not more often than the phone can use it.
        if let Some(drawn) = *lock(&self.drawn) {
            std::thread::sleep(pause.saturating_sub(drawn.elapsed()));
        }
        while !self.is_stopped.load(Relaxed) {
            let picture = lock(&self.pictures).take()?;
            if picture.is_some() || is_other {
                *lock(&self.drawn) = Some(Instant::now());
                let surface = picture.as_ref().map(|picture| picture.Surface().and_then(|surface| surface.cast::<IDirect3DDxgiInterfaceAccess>()));
                let texture = surface.transpose().and_then(|access| access.map(|access| unsafe { access.GetInterface() }).transpose()).map_err(unavailable)?;
                let film = self.film(texture.as_ref(), level)?;
                if let Some(picture) = picture {
                    let _ = picture.Close();
                }
                if film.is_some() {
                    return Ok(film);
                }
            }
            if Instant::now() >= until {
                return Ok(None);
            }
            std::thread::sleep(Duration::from_millis(4));
        }
        Err(Failure::Stopped)
    }

    fn stop(&self) {
        self.is_stopped.store(true, Relaxed);
        lock(&self.pictures).fail(Failure::Stopped);
        *lock(&self.running) = None;
    }
}

#[cfg(test)]
mod tests {
    use super::super::encoder::tests::Decoder;
    use super::*;
    use std::io::{BufRead, BufReader};
    use std::process::Stdio;
    use windows::Win32::Foundation::{HWND, WPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{GetDlgItem, SendMessageW, BM_SETCHECK};

    fn of_window(window: isize) -> Capture {
        Capture::of(Box::new(move |maker| unsafe { maker.CreateForWindow(HWND(window as *mut _)) }))
    }

    /// Only of a small window of our own, never of what the person has on the screen.
    #[test]
    fn films_what_changes_and_only_that() {
        let mut app = std::process::Command::new(example("expense_form")).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
        let mut said = String::new();
        BufReader::new(app.stdout.take().unwrap()).read_line(&mut said).unwrap();
        let window = serde_json::from_str::<serde_json::Value>(&said).unwrap()["window"].as_i64().unwrap() as isize;
        let capture = of_window(window);
        capture.start().unwrap();
        let first = capture.next(0).unwrap().expect("a first picture");
        // Most of the form is white.
        let (light, _) = Decoder::new(640, 480).read(&first);
        assert!(light.iter().filter(|point| **point > 200).count() * 2 > light.len());
        assert_eq!(capture.next(0), Ok(None));
        assert!(capture.next(1).unwrap().is_some(), "The same again when the phone wants another size.");
        unsafe {
            let paid = GetDlgItem(Some(HWND(window as *mut _)), 111).unwrap();
            SendMessageW(paid, BM_SETCHECK, Some(WPARAM(1)), None);
        }
        assert!(capture.next(1).unwrap().is_some(), "Something changed.");
        capture.stop();
        assert_eq!(capture.next(0), Err(Failure::Stopped));
        assert_eq!(capture.failure(), Some(Failure::Stopped));
        drop(app.stdin.take());
        app.wait().unwrap();
    }

    fn example(name: &str) -> std::path::PathBuf {
        let own = std::env::current_exe().unwrap();
        own.ancestors().nth(2).unwrap().join("examples").join(name).with_extension("exe")
    }
}
