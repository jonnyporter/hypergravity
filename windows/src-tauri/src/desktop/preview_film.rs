//! Records the preview as a short film without sound, as `PreviewViewportRecorder` does it on the Mac.

use super::picture;
use std::path::PathBuf;
use std::time::Duration;
use windows::core::{Error, Result, HSTRING};
use windows::Win32::Foundation::E_FAIL;
use windows::Win32::Media::MediaFoundation::{
    IMFMediaType, IMFSinkWriter, MFCreateMediaType, MFCreateMemoryBuffer, MFCreateSample, MFCreateSinkWriterFromURL, MFMediaType_Video,
    MFShutdown, MFStartup, MFVideoFormat_H264, MFVideoFormat_RGB32, MFVideoInterlace_Progressive, MFSTARTUP_LITE, MF_MT_AVG_BITRATE,
    MF_MT_DEFAULT_STRIDE, MF_MT_FRAME_RATE, MF_MT_FRAME_SIZE, MF_MT_INTERLACE_MODE, MF_MT_MAJOR_TYPE, MF_MT_MAX_KEYFRAME_SPACING,
    MF_MT_PIXEL_ASPECT_RATIO, MF_MT_SUBTYPE, MF_SINK_WRITER_STATISTICS, MF_VERSION,
};
use windows::Win32::System::Com::{CoInitializeEx, CoUninitialize, COINIT_MULTITHREADED};

pub const FRAMES: u32 = 8;
pub const LONGEST: Duration = Duration::from_secs(60);
pub const MOST_BYTES: u64 = 20 * 1024 * 1024;
const LONGEST_SIDE: u32 = 1280;
const BITS: u32 = 1_500_000;

#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Limit {
    Time,
    Size,
}

pub fn limit(elapsed: Duration, bytes: u64) -> Option<Limit> {
    if bytes >= MOST_BYTES {
        Some(Limit::Size)
    } else if elapsed >= LONGEST {
        Some(Limit::Time)
    } else {
        None
    }
}

/// The size of the film. H.264 wants even numbers.
fn film_size(width: u32, height: u32) -> (u32, u32) {
    let (width, height) = picture::within(width, height, LONGEST_SIDE);
    let even = |side: u32| (side - side % 2).max(2);
    (even(width), even(height))
}

/// COM for as long as a thread works with pictures.
pub struct Com(bool);

impl Com {
    pub fn start() -> Com {
        Com(unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) }.is_ok())
    }
}

impl Drop for Com {
    fn drop(&mut self) {
        if self.0 {
            unsafe { CoUninitialize() };
        }
    }
}

/// Media Foundation between its start and its end.
struct Media;

impl Media {
    fn start() -> Result<Media> {
        unsafe { MFStartup(MF_VERSION, MFSTARTUP_LITE) }.map(|()| Media)
    }
}

impl Drop for Media {
    fn drop(&mut self) {
        let _ = unsafe { MFShutdown() };
    }
}

/// The folder of a film. It goes away with it, also when nothing comes of the film.
struct Folder(PathBuf);

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// Stays on the thread that began it. The parts end in the order in which they stand here.
pub struct Film {
    writer: IMFSinkWriter,
    stream: u32,
    width: u32,
    height: u32,
    frames: u32,
    folder: Folder,
    _media: Media,
    _com: Com,
}

fn pair(high: u32, low: u32) -> u64 {
    (u64::from(high) << 32) | u64::from(low)
}

fn kind_of(format: &windows::core::GUID, width: u32, height: u32) -> Result<IMFMediaType> {
    unsafe {
        let kind = MFCreateMediaType()?;
        kind.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video)?;
        kind.SetGUID(&MF_MT_SUBTYPE, format)?;
        kind.SetUINT32(&MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive.0 as u32)?;
        kind.SetUINT64(&MF_MT_FRAME_SIZE, pair(width, height))?;
        kind.SetUINT64(&MF_MT_FRAME_RATE, pair(FRAMES, 1))?;
        kind.SetUINT64(&MF_MT_PIXEL_ASPECT_RATIO, pair(1, 1))?;
        Ok(kind)
    }
}

impl Film {
    /// Begins a film for pictures of this size.
    pub fn start(width: u32, height: u32) -> Result<Film> {
        let com = Com::start();
        let media = Media::start()?;
        let (width, height) = film_size(width, height);
        let place = std::env::temp_dir().join(format!("hg-rec-{:032x}", rand::random::<u128>()));
        std::fs::create_dir(&place).map_err(|_| Error::from(E_FAIL))?;
        let folder = Folder(place);
        let (writer, stream) = unsafe {
            let writer = MFCreateSinkWriterFromURL(&HSTRING::from(folder.0.join("preview.mp4").as_path()), None, None)?;
            let film = kind_of(&MFVideoFormat_H264, width, height)?;
            film.SetUINT32(&MF_MT_AVG_BITRATE, BITS)?;
            film.SetUINT32(&MF_MT_MAX_KEYFRAME_SPACING, FRAMES * 2)?;
            let stream = writer.AddStream(&film)?;
            let frames = kind_of(&MFVideoFormat_RGB32, width, height)?;
            frames.SetUINT32(&MF_MT_DEFAULT_STRIDE, width * 4)?;
            writer.SetInputMediaType(stream, &frames, None)?;
            writer.BeginWriting()?;
            (writer, stream)
        };
        Ok(Film { writer, stream, width, height, frames: 0, folder, _media: media, _com: com })
    }

    /// Adds a picture that was taken so long after the start, and says how many bytes there are now.
    pub fn add(&mut self, picture: &[u8], at: Duration) -> Result<u64> {
        let pixels = picture::framed(picture, self.width, self.height)?;
        let at = if self.frames == 0 { Duration::ZERO } else { at };
        unsafe {
            let buffer = MFCreateMemoryBuffer(pixels.len() as u32)?;
            let mut place = std::ptr::null_mut();
            buffer.Lock(&mut place, None, None)?;
            std::ptr::copy_nonoverlapping(pixels.as_ptr(), place, pixels.len());
            buffer.Unlock()?;
            buffer.SetCurrentLength(pixels.len() as u32)?;
            let sample = MFCreateSample()?;
            sample.AddBuffer(&buffer)?;
            sample.SetSampleTime((at.as_nanos() / 100) as i64)?;
            sample.SetSampleDuration(i64::from(10_000_000 / FRAMES))?;
            self.writer.WriteSample(self.stream, &sample)?;
            self.frames += 1;
            let mut so_far = MF_SINK_WRITER_STATISTICS { cb: size_of::<MF_SINK_WRITER_STATISTICS>() as u32, ..Default::default() };
            self.writer.GetStatistics(self.stream, &mut so_far)?;
            Ok(so_far.qwByteCountProcessed)
        }
    }

    pub fn finish(self) -> Result<Vec<u8>> {
        let failed = || Error::from(E_FAIL);
        if self.frames == 0 {
            return Err(failed());
        }
        unsafe { self.writer.Finalize()? };
        let film = std::fs::read(self.folder.0.join("preview.mp4")).map_err(|_| failed())?;
        let is_film = film.len() >= 12 && &film[4..8] == b"ftyp" && film.len() as u64 <= MOST_BYTES;
        is_film.then_some(film).ok_or_else(failed)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ends_at_a_minute_or_at_twenty_megabytes() {
        assert_eq!(limit(Duration::from_secs(59), 1000), None);
        assert_eq!(limit(Duration::from_secs(60), 1000), Some(Limit::Time));
        assert_eq!(limit(Duration::from_secs(1), MOST_BYTES), Some(Limit::Size));
    }

    #[test]
    fn a_film_has_even_sides() {
        assert_eq!(film_size(391, 844), (390, 844));
        assert_eq!(film_size(2560, 1440), (1280, 720));
        assert_eq!(film_size(1, 1), (2, 2));
    }

    #[test]
    fn makes_a_film_of_pictures() {
        // One gray point.
        let png = [
            0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 0x0D, 0x49, 0x48, 0x44, 0x52, 0, 0, 0, 1, 0, 0, 0, 1, 8, 0, 0, 0, 0, 0x3A,
            0x7E, 0x9B, 0x55, 0, 0, 0, 0x0A, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9C, 0x63, 0x68, 0, 0, 0, 0x82, 0, 0x81, 0x77, 0xCD, 0x72, 0xB6, 0, 0,
            0, 0, 0x49, 0x45, 0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
        ];
        let small = picture::shaped(&png, None, 256, 0.72).unwrap();
        assert!(small.jpeg.starts_with(&[0xFF, 0xD8, 0xFF]));
        assert_eq!((small.width, small.height), (1, 1));

        let mut film = Film::start(320, 200).unwrap();
        for frame in 0..16 {
            film.add(&small.jpeg, Duration::from_millis(125 * frame)).unwrap();
        }
        let folder = film.folder.0.clone();
        let bytes = film.finish().unwrap();
        assert_eq!(&bytes[4..8], b"ftyp");
        assert!(!folder.exists());
    }
}
