//! Makes a picture of the screen as small as the phone wants it, in the colors of films. The graphics card does both.

use super::encoder::Film;
use windows::core::Interface;
use windows::Win32::Foundation::{E_FAIL, HMODULE, RECT};
use windows::Win32::Graphics::Direct3D::{D3D_DRIVER_TYPE_HARDWARE, D3D_DRIVER_TYPE_WARP};
use windows::Win32::Graphics::Direct3D11::*;
use windows::Win32::Graphics::Dxgi::Common::*;

type Done<T> = windows::core::Result<T>;

#[derive(Clone)]
pub struct Card {
    pub device: ID3D11Device,
    pub context: ID3D11DeviceContext,
}

impl Card {
    pub fn new() -> Done<Card> {
        // Without a graphics card Windows can play one.
        let made = [D3D_DRIVER_TYPE_HARDWARE, D3D_DRIVER_TYPE_WARP].into_iter().find_map(|kind| {
            let (mut device, mut context) = (None, None);
            let flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT | D3D11_CREATE_DEVICE_VIDEO_SUPPORT;
            let done = unsafe { D3D11CreateDevice(None, kind, HMODULE::default(), flags, None, D3D11_SDK_VERSION, Some(&mut device), None, Some(&mut context)) };
            done.ok()?;
            Some(Card { device: device?, context: context? })
        });
        let card = made.ok_or(E_FAIL)?;
        // Windows itself draws into the pictures from another thread.
        unsafe { _ = card.context.cast::<ID3D11Multithread>()?.SetMultithreadProtected(true) };
        Ok(card)
    }

    fn sheet(&self, format: DXGI_FORMAT, (width, height): (u32, u32), usage: D3D11_USAGE, bind: D3D11_BIND_FLAG, access: D3D11_CPU_ACCESS_FLAG) -> Done<ID3D11Texture2D> {
        let about = D3D11_TEXTURE2D_DESC {
            Width: width,
            Height: height,
            MipLevels: 1,
            ArraySize: 1,
            Format: format,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            Usage: usage,
            BindFlags: bind.0 as u32,
            CPUAccessFlags: access.0 as u32,
            MiscFlags: 0,
        };
        let mut sheet = None;
        unsafe { self.device.CreateTexture2D(&about, None, Some(&mut sheet)) }?;
        sheet.ok_or_else(|| E_FAIL.into())
    }
}

/// For pictures of one size.
pub struct Scaler {
    card: Card,
    video: ID3D11VideoContext,
    processor: ID3D11VideoProcessor,
    /// The newest picture of the screen, kept so that it can be shown again in another size.
    source: ID3D11Texture2D,
    from: ID3D11VideoProcessorInputView,
    small: ID3D11Texture2D,
    to: ID3D11VideoProcessorOutputView,
    /// Where this program can read what the card made.
    readable: ID3D11Texture2D,
    size: (u32, u32),
}

impl Scaler {
    pub fn new(card: &Card, source: (u32, u32), size: (u32, u32)) -> Done<Scaler> {
        let (none, half) = (D3D11_CPU_ACCESS_FLAG(0), DXGI_FORMAT_NV12);
        let large = card.sheet(DXGI_FORMAT_B8G8R8A8_UNORM, source, D3D11_USAGE_DEFAULT, D3D11_BIND_RENDER_TARGET, none)?;
        let small = card.sheet(half, size, D3D11_USAGE_DEFAULT, D3D11_BIND_RENDER_TARGET, none)?;
        let readable = card.sheet(half, size, D3D11_USAGE_STAGING, D3D11_BIND_FLAG(0), D3D11_CPU_ACCESS_READ)?;
        let once = DXGI_RATIONAL { Numerator: 1, Denominator: 1 };
        let about = D3D11_VIDEO_PROCESSOR_CONTENT_DESC {
            InputFrameFormat: D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
            InputFrameRate: once,
            InputWidth: source.0,
            InputHeight: source.1,
            OutputFrameRate: once,
            OutputWidth: size.0,
            OutputHeight: size.1,
            Usage: D3D11_VIDEO_USAGE_PLAYBACK_NORMAL,
        };
        unsafe {
            let maker: ID3D11VideoDevice = card.device.cast()?;
            let video: ID3D11VideoContext = card.context.cast()?;
            let kinds = maker.CreateVideoProcessorEnumerator(&about)?;
            let processor = maker.CreateVideoProcessor(&kinds, 0)?;
            let (mut from, mut to) = (None, None);
            let input = D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC { ViewDimension: D3D11_VPIV_DIMENSION_TEXTURE2D, ..Default::default() };
            maker.CreateVideoProcessorInputView(&large, &kinds, &input, Some(&mut from))?;
            let output = D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC { ViewDimension: D3D11_VPOV_DIMENSION_TEXTURE2D, ..Default::default() };
            maker.CreateVideoProcessorOutputView(&small, &kinds, &output, Some(&mut to))?;
            // Nothing is made prettier than it is.
            video.VideoProcessorSetStreamAutoProcessingMode(&processor, 0, false);
            let colors: ID3D11VideoContext1 = video.cast()?;
            colors.VideoProcessorSetStreamColorSpace1(&processor, 0, DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709);
            colors.VideoProcessorSetOutputColorSpace1(&processor, DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709);
            let (from, to) = (from.ok_or(E_FAIL)?, to.ok_or(E_FAIL)?);
            Ok(Scaler { card: card.clone(), video, processor, source: large, from, small, to, readable, size })
        }
    }

    /// Takes over what a picture shows. The picture itself belongs to Windows again afterwards.
    pub fn take(&self, picture: &ID3D11Texture2D) {
        unsafe { self.card.context.CopyResource(&self.source, picture) };
    }

    pub fn source(&self) -> &ID3D11Texture2D {
        &self.source
    }

    pub fn film(&self) -> Done<Film> {
        let (width, height) = self.size;
        unsafe {
            let all = RECT { left: 0, top: 0, right: width as i32, bottom: height as i32 };
            self.video.VideoProcessorSetStreamDestRect(&self.processor, 0, true, Some(&all));
            let stream = D3D11_VIDEO_PROCESSOR_STREAM { Enable: true.into(), pInputSurface: std::mem::ManuallyDrop::new(Some(self.from.clone())), ..Default::default() };
            let mut streams = [stream];
            let drawn = self.video.VideoProcessorBlt(&self.processor, &self.to, 0, &streams);
            std::mem::ManuallyDrop::drop(&mut streams[0].pInputSurface);
            drawn?;
            self.card.context.CopyResource(&self.readable, &self.small);
            let mut place = D3D11_MAPPED_SUBRESOURCE::default();
            self.card.context.Map(&self.readable, 0, D3D11_MAP_READ, 0, Some(&mut place))?;
            let mut points = Vec::with_capacity(Film::length(width, height));
            // The rows of the colors follow those of the brightness, half as many.
            for row in 0..(height + height / 2) as usize {
                let start = place.pData.cast::<u8>().add(row * place.RowPitch as usize);
                points.extend_from_slice(std::slice::from_raw_parts(start, width as usize));
            }
            self.card.context.Unmap(&self.readable, 0);
            Ok(Film { width, height, points })
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Two halves in two colors, given as blue, green and red.
    fn picture(card: &Card, (width, height): (u32, u32), left: [u8; 3], right: [u8; 3]) -> ID3D11Texture2D {
        let row: Vec<u8> = (0..width).flat_map(|x| if x < width / 2 { left } else { right }.into_iter().chain([255])).collect();
        let points = row.repeat(height as usize);
        let sheet = card.sheet(DXGI_FORMAT_B8G8R8A8_UNORM, (width, height), D3D11_USAGE_DEFAULT, D3D11_BIND_RENDER_TARGET, D3D11_CPU_ACCESS_FLAG(0)).unwrap();
        unsafe { card.context.UpdateSubresource(&sheet, 0, None, points.as_ptr().cast(), width * 4, 0) };
        sheet
    }

    #[test]
    fn keeps_the_colors_and_the_places() {
        let card = Card::new().unwrap();
        let scaler = Scaler::new(&card, (2_560, 1_440), (1_280, 720)).unwrap();
        scaler.take(&picture(&card, (2_560, 1_440), [255, 255, 255], [0, 0, 255]));
        let film = scaler.film().unwrap();
        assert_eq!((film.width, film.height, film.points.len()), (1_280, 720, 1_280 * 720 * 3 / 2));
        let light = |x: usize, y: usize| i32::from(film.points[y * 1_280 + x]);
        let color = |x: usize, y: usize| [0, 1].map(|part| i32::from(film.points[(720 + y / 2) * 1_280 + (x & !1) + part]));
        let is_near = |one: i32, other: i32| (one - other).abs() <= 3;
        // White and red, as television in high definition writes them.
        for y in [2, 360, 717] {
            assert!(is_near(light(300, y), 235) && color(300, y).iter().all(|part| is_near(*part, 128)), "{} {:?}", light(300, y), color(300, y));
            assert!(is_near(light(900, y), 63) && is_near(color(900, y)[0], 102) && is_near(color(900, y)[1], 240), "{} {:?}", light(900, y), color(900, y));
        }
        // The same picture again in another size.
        let other = Scaler::new(&card, (2_560, 1_440), (800, 450)).unwrap();
        other.take(&scaler.source);
        assert!(is_near(i32::from(other.film().unwrap().points[100]), 235));
    }
}
