//! Cuts and shrinks pictures of the preview with what Windows brings along.

use super::film::Com;
use windows::core::Result;
use windows::Win32::Foundation::E_INVALIDARG;
use windows::Win32::Graphics::Imaging::{
    CLSID_WICImagingFactory, GUID_ContainerFormatJpeg, GUID_WICPixelFormat24bppBGR, GUID_WICPixelFormat32bppBGR, IWICBitmapFrameEncode,
    IWICBitmapSource, IWICImagingFactory, WICBitmapDitherTypeNone, WICBitmapEncoderNoCache, WICBitmapInterpolationModeFant,
    WICBitmapPaletteTypeCustom, WICDecodeMetadataCacheOnDemand, WICRect,
};
use windows::Win32::System::Com::StructuredStorage::{CreateStreamOnHGlobal, IPropertyBag2, PROPBAG2};
use windows::Win32::System::Com::{CoCreateInstance, IStream, CLSCTX_INPROC_SERVER, STATFLAG_NONAME, STATSTG, STREAM_SEEK_SET};
use windows::Win32::System::Variant::VARIANT;

pub struct Picture {
    pub jpeg: Vec<u8>,
    pub width: u32,
    pub height: u32,
}

/// The size with its longer side at most `edge`.
pub fn within(width: u32, height: u32, edge: u32) -> (u32, u32) {
    let longest = width.max(height);
    if longest <= edge {
        return (width.max(1), height.max(1));
    }
    let shrink = |side: u32| ((f64::from(side) * f64::from(edge) / f64::from(longest)).round() as u32).max(1);
    (shrink(width), shrink(height))
}

/// The part of a picture that `crop` names on a view of the size `view`, both in the pixels of the page.
pub fn part(width: u32, height: u32, crop: [f64; 4], view: [f64; 2]) -> Option<WICRect> {
    if crop.iter().chain(&view).any(|value| !value.is_finite()) || view[0] < 1.0 || view[1] < 1.0 {
        return None;
    }
    let (across, down) = (f64::from(width) / view[0], f64::from(height) / view[1]);
    let left = (crop[0] * across).floor().clamp(0.0, f64::from(width));
    let top = (crop[1] * down).floor().clamp(0.0, f64::from(height));
    let right = ((crop[0] + crop[2]) * across).ceil().clamp(0.0, f64::from(width));
    let bottom = ((crop[1] + crop[3]) * down).ceil().clamp(0.0, f64::from(height));
    (right - left >= 2.0 && bottom - top >= 2.0).then_some(WICRect {
        X: left as i32,
        Y: top as i32,
        Width: (right - left) as i32,
        Height: (bottom - top) as i32,
    })
}

struct Studio(IWICImagingFactory);

impl Studio {
    fn open() -> Result<Studio> {
        unsafe { CoCreateInstance(&CLSID_WICImagingFactory, None, CLSCTX_INPROC_SERVER).map(Studio) }
    }

    fn read(&self, picture: &[u8]) -> Result<IWICBitmapSource> {
        unsafe {
            let stream = self.0.CreateStream()?;
            stream.InitializeFromMemory(picture)?;
            let decoder = self.0.CreateDecoderFromStream(&stream, std::ptr::null(), WICDecodeMetadataCacheOnDemand)?;
            let frame: IWICBitmapSource = decoder.GetFrame(0)?.into();
            // The stream only borrows the bytes, so everything is read while they are there.
            let kept = self.0.CreateBitmapFromSource(&frame, windows::Win32::Graphics::Imaging::WICBitmapCacheOnLoad)?;
            Ok(kept.into())
        }
    }

    fn scaled(&self, source: &IWICBitmapSource, width: u32, height: u32) -> Result<IWICBitmapSource> {
        unsafe {
            let scaler = self.0.CreateBitmapScaler()?;
            scaler.Initialize(source, width, height, WICBitmapInterpolationModeFant)?;
            Ok(scaler.into())
        }
    }
}

fn size_of(source: &IWICBitmapSource) -> Result<(u32, u32)> {
    let (mut width, mut height) = (0, 0);
    unsafe { source.GetSize(&mut width, &mut height)? };
    Ok((width, height))
}

fn all_of(stream: &IStream) -> Result<Vec<u8>> {
    unsafe {
        let mut about = STATSTG::default();
        stream.Stat(&mut about, STATFLAG_NONAME)?;
        stream.Seek(0, STREAM_SEEK_SET, None)?;
        let mut bytes = vec![0u8; about.cbSize as usize];
        let mut read = 0;
        stream.Read(bytes.as_mut_ptr().cast(), bytes.len() as u32, Some(&mut read)).ok()?;
        bytes.truncate(read as usize);
        Ok(bytes)
    }
}

/// A JPEG of the picture, or of a part of it, that is no larger than `edge`.
pub fn shaped(picture: &[u8], crop: Option<([f64; 4], [f64; 2])>, edge: u32, quality: f32) -> Result<Picture> {
    let _com = Com::start();
    let studio = Studio::open()?;
    let mut source = studio.read(picture)?;
    let (width, height) = size_of(&source)?;
    if let Some((crop, view)) = crop {
        let part = part(width, height, crop, view).ok_or(E_INVALIDARG)?;
        source = unsafe {
            let clipper = studio.0.CreateBitmapClipper()?;
            clipper.Initialize(&source, &part)?;
            clipper.into()
        };
    }
    let (width, height) = size_of(&source)?;
    let (width, height) = within(width, height, edge);
    let source = studio.scaled(&source, width, height)?;
    unsafe {
        let converted = studio.0.CreateFormatConverter()?;
        converted.Initialize(&source, &GUID_WICPixelFormat24bppBGR, WICBitmapDitherTypeNone, None, 0.0, WICBitmapPaletteTypeCustom)?;
        let stream = CreateStreamOnHGlobal(Default::default(), true)?;
        let encoder = studio.0.CreateEncoder(&GUID_ContainerFormatJpeg, std::ptr::null())?;
        encoder.Initialize(&stream, WICBitmapEncoderNoCache)?;
        let (mut frame, mut options): (Option<IWICBitmapFrameEncode>, Option<IPropertyBag2>) = (None, None);
        encoder.CreateNewFrame(&mut frame, &mut options)?;
        let (frame, options) = (frame.ok_or(E_INVALIDARG)?, options.ok_or(E_INVALIDARG)?);
        let mut name: Vec<u16> = "ImageQuality\0".encode_utf16().collect();
        let option = PROPBAG2 { pstrName: windows::core::PWSTR(name.as_mut_ptr()), ..Default::default() };
        options.Write(1, &option, &VARIANT::from(quality))?;
        frame.Initialize(&options)?;
        frame.SetSize(width, height)?;
        let mut format = GUID_WICPixelFormat24bppBGR;
        frame.SetPixelFormat(&mut format)?;
        frame.WriteSource(&converted, std::ptr::null())?;
        frame.Commit()?;
        encoder.Commit()?;
        Ok(Picture { jpeg: all_of(&stream)?, width, height })
    }
}

pub fn size(picture: &[u8]) -> Result<(u32, u32)> {
    let _com = Com::start();
    size_of(&Studio::open()?.read(picture)?)
}

/// The picture in the middle of a black frame of this size, four bytes for a point, from top to bottom.
pub fn framed(picture: &[u8], width: u32, height: u32) -> Result<Vec<u8>> {
    let studio = Studio::open()?;
    let source = studio.read(picture)?;
    let (w, h) = size_of(&source)?;
    let scale = (f64::from(width) / f64::from(w)).min(f64::from(height) / f64::from(h));
    let fit = |side: u32, most: u32| ((f64::from(side) * scale).round() as u32).clamp(1, most);
    let (w, h) = (fit(w, width), fit(h, height));
    let source = studio.scaled(&source, w, h)?;
    let mut inner = vec![0u8; (w * h * 4) as usize];
    unsafe {
        let converted = studio.0.CreateFormatConverter()?;
        converted.Initialize(&source, &GUID_WICPixelFormat32bppBGR, WICBitmapDitherTypeNone, None, 0.0, WICBitmapPaletteTypeCustom)?;
        converted.CopyPixels(std::ptr::null(), w * 4, &mut inner)?;
    }
    if (w, h) == (width, height) {
        return Ok(inner);
    }
    let mut frame = vec![0u8; (width * height * 4) as usize];
    let (left, top) = (((width - w) / 2) as usize, ((height - h) / 2) as usize);
    let row = w as usize * 4;
    for (index, line) in inner.chunks_exact(row).enumerate() {
        let at = ((top + index) * width as usize + left) * 4;
        frame[at..at + row].copy_from_slice(line);
    }
    Ok(frame)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shrinks_but_never_grows() {
        assert_eq!(within(1920, 1080, 1280), (1280, 720));
        assert_eq!(within(300, 200, 1280), (300, 200));
        assert_eq!(within(4000, 1, 256), (256, 1));
    }

    #[test]
    fn a_part_stays_inside() {
        let found = part(800, 600, [-10.0, 20.0, 50.0, 1000.0], [400.0, 300.0]).unwrap();
        assert_eq!((found.X, found.Y, found.Width, found.Height), (0, 40, 80, 560));
        assert!(part(800, 600, [500.0, 0.0, 10.0, 10.0], [400.0, 300.0]).is_none());
        assert!(part(800, 600, [f64::NAN, 0.0, 10.0, 10.0], [400.0, 300.0]).is_none());
    }
}
