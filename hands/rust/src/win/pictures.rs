//! Takes pictures of single windows, also when others lie over them. Never of the whole screen.

use super::window::{is_hung, is_minimised, frame, outer_frame};
use crate::geometry::Rect;
use crate::picture::Picture;
use crate::trouble::{Outcome, Trouble, Why};
use windows::core::w;
use windows::Win32::Foundation::HWND;
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, GdiFlush, SelectObject, BITMAPINFO, BITMAPINFOHEADER, DIB_RGB_COLORS,
};
use windows::Win32::Graphics::Imaging::*;
use windows::Win32::Storage::Xps::{PrintWindow, PRINT_WINDOW_FLAGS};
use windows::Win32::System::Com::StructuredStorage::PROPBAG2;
use windows::Win32::System::Com::{CoCreateInstance, IStream, CLSCTX_INPROC_SERVER, STATFLAG_NONAME, STATSTG, STREAM_SEEK_SET};
use windows::Win32::System::Variant::VARIANT;
use windows::Win32::UI::Shell::SHCreateMemStream;
use windows::Win32::UI::WindowsAndMessaging::{GetWindowDisplayAffinity, WDA_NONE};

/// Also what was drawn by the graphics card, as in browsers.
const EVERYTHING: PRINT_WINDOW_FLAGS = PRINT_WINDOW_FLAGS(2);

/// The whole window with nothing left out, one point of the picture for each of the screen.
pub fn whole(window: HWND) -> Outcome<Picture> {
    if is_minimised(window) {
        return Err(Trouble::impossible("The window is minimised, so there is no picture of it."));
    }
    let mut protection = 0;
    if unsafe { GetWindowDisplayAffinity(window, &mut protection) }.is_ok() && protection != WDA_NONE.0 {
        return Err(Trouble::impossible("This app allows no pictures of its window."));
    }
    if is_hung(window) {
        return Err(Trouble::new(Why::Busy, "The app gave no picture in time."));
    }
    let (outer, inner) = (outer_frame(window), frame(window));
    let whole = draw(window, outer.width as i32, outer.height as i32).ok_or_else(|| Trouble::impossible("Windows gave no picture of this window."))?;
    Ok(whole.part(Rect::new(inner.x - outer.x, inner.y - outer.y, inner.width, inner.height)))
}

fn draw(window: HWND, width: i32, height: i32) -> Option<Picture> {
    if width <= 0 || height <= 0 || i64::from(width) * i64::from(height) > 100_000_000 {
        return None;
    }
    unsafe {
        let canvas = CreateCompatibleDC(None);
        let about = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER { biSize: size_of::<BITMAPINFOHEADER>() as u32, biWidth: width, biHeight: -height, biPlanes: 1, biBitCount: 32, ..Default::default() },
            ..Default::default()
        };
        let mut points = std::ptr::null_mut();
        let picture = CreateDIBSection(Some(canvas), &about, DIB_RGB_COLORS, &mut points, None, 0).ok().and_then(|bitmap| {
            let before = SelectObject(canvas, bitmap.into());
            let is_drawn = PrintWindow(window, canvas, EVERYTHING).as_bool();
            let _ = GdiFlush();
            let size = (width as usize, height as usize);
            let bytes = std::slice::from_raw_parts(points.cast::<u8>(), size.0 * size.1 * 4);
            // Nothing at all means that Windows could not reach what is drawn there.
            let picture = (is_drawn && bytes.iter().any(|byte| *byte != 0)).then(|| Picture { width: size.0, height: size.1, points: bytes.to_vec() });
            SelectObject(canvas, before);
            let _ = DeleteObject(bitmap.into());
            picture
        });
        let _ = DeleteDC(canvas);
        picture
    }
}

pub fn jpeg(picture: &Picture) -> Outcome<Vec<u8>> {
    write(picture).map_err(|_| Trouble::impossible("The picture could not be written."))
}

fn write(picture: &Picture) -> windows::core::Result<Vec<u8>> {
    super::uia::share_apartment();
    unsafe {
        let factory: IWICImagingFactory = CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER)?;
        let stream: IStream = SHCreateMemStream(None).ok_or_else(windows::core::Error::empty)?;
        let encoder = factory.CreateEncoder(&GUID_ContainerFormatJpeg, std::ptr::null())?;
        encoder.Initialize(&stream, WICBitmapEncoderNoCache)?;
        let (mut frame, mut options) = (None, None);
        encoder.CreateNewFrame(&mut frame, &mut options)?;
        let frame = frame.ok_or_else(windows::core::Error::empty)?;
        if let Some(options) = &options {
            let quality = PROPBAG2 { pstrName: windows::core::PWSTR(w!("ImageQuality").0.cast_mut()), ..Default::default() };
            options.Write(1, &quality, &VARIANT::from(0.7f32))?;
        }
        frame.Initialize(options.as_ref())?;
        frame.SetSize(picture.width as u32, picture.height as u32)?;
        let mut format = GUID_WICPixelFormat24bppBGR;
        frame.SetPixelFormat(&mut format)?;
        let row = (picture.width * 3).next_multiple_of(4);
        let mut points = vec![0u8; row * picture.height];
        for (from, to) in picture.points.chunks_exact(picture.width * 4).zip(points.chunks_exact_mut(row)) {
            for (point, place) in from.chunks_exact(4).zip(to.chunks_exact_mut(3)) {
                place.copy_from_slice(&point[..3]);
            }
        }
        frame.WritePixels(picture.height as u32, row as u32, &points)?;
        frame.Commit()?;
        encoder.Commit()?;
        let mut about = STATSTG::default();
        stream.Stat(&mut about, STATFLAG_NONAME)?;
        let mut data = vec![0u8; about.cbSize as usize];
        stream.Seek(0, STREAM_SEEK_SET, None)?;
        stream.Read(data.as_mut_ptr().cast(), data.len() as u32, None).ok()?;
        Ok(data)
    }
}
