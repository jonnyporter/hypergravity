//! Pictures of the screen as a film for the phone: H.264, one packet for each picture. A picture is encoded only once the
//! phone has drawn the one before it, so nothing that a later one builds on is ever left out.

use super::uia::share_apartment;
use crate::screen::{Failure, Quality};
use std::mem::ManuallyDrop;
use std::sync::OnceLock;
use std::time::Duration;
use windows::core::{Interface, GUID};
use windows::Win32::Foundation::E_FAIL;
use windows::Win32::Media::MediaFoundation::*;
use windows::Win32::System::Com::{CoCreateInstance, CLSCTX_INPROC_SERVER};
use windows::Win32::System::Variant::VARIANT;

/// A picture as films have it: how bright each point is, and then one color for every four of them.
#[derive(Clone)]
pub struct Film {
    pub width: u32,
    pub height: u32,
    pub points: Vec<u8>,
}

impl Film {
    pub fn length(width: u32, height: u32) -> usize {
        width as usize * height as usize * 3 / 2
    }
}

pub struct Encoder {
    work: IMFTransform,
    width: u32,
    height: u32,
    per_second: u32,
    /// What a decoder has to know before the first picture.
    sets: Option<Sets>,
    last: i64,
}

/// Windows counts time in tenths of a microsecond.
const SECOND: u64 = 10_000_000;

fn pair(high: u32, low: u32) -> u64 {
    u64::from(high) << 32 | u64::from(low)
}

fn begin_media() -> bool {
    static BEGAN: OnceLock<bool> = OnceLock::new();
    *BEGAN.get_or_init(|| {
        share_apartment();
        unsafe { MFStartup(MF_VERSION, MFSTARTUP_LITE) }.is_ok()
    })
}

/// What both ends of the encoder have to agree on.
fn kind_of_film(format: &GUID, width: u32, height: u32, per_second: u32) -> windows::core::Result<IMFMediaType> {
    unsafe {
        let kind = MFCreateMediaType()?;
        kind.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Video)?;
        kind.SetGUID(&MF_MT_SUBTYPE, format)?;
        kind.SetUINT64(&MF_MT_FRAME_SIZE, pair(width, height))?;
        kind.SetUINT64(&MF_MT_FRAME_RATE, pair(per_second, 1))?;
        kind.SetUINT64(&MF_MT_PIXEL_ASPECT_RATIO, pair(1, 1))?;
        kind.SetUINT32(&MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive.0 as u32)?;
        // The colors as television has them. Every decoder takes these for granted when nobody says otherwise.
        kind.SetUINT32(&MF_MT_VIDEO_PRIMARIES, MFVideoPrimaries_BT709.0 as u32)?;
        kind.SetUINT32(&MF_MT_TRANSFER_FUNCTION, MFVideoTransFunc_709.0 as u32)?;
        kind.SetUINT32(&MF_MT_YUV_MATRIX, MFVideoTransferMatrix_BT709.0 as u32)?;
        kind.SetUINT32(&MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235.0 as u32)?;
        Ok(kind)
    }
}

impl Encoder {
    pub fn new(width: u32, height: u32, quality: Quality) -> Result<Encoder, Failure> {
        if !begin_media() {
            return Err(Failure::Unavailable);
        }
        let make = || -> windows::core::Result<IMFTransform> {
            unsafe {
                let work: IMFTransform = CoCreateInstance(&CLSID_MSH264EncoderMFT, None, CLSCTX_INPROC_SERVER)?;
                let settings: ICodecAPI = work.cast()?;
                let set = |what: &GUID, value: VARIANT| settings.SetValue(what, &value);
                set(&CODECAPI_AVLowLatencyMode, VARIANT::from(true))?;
                set(&CODECAPI_AVEncCommonRateControlMode, VARIANT::from(eAVEncCommonRateControlMode_UnconstrainedVBR.0 as u32))?;
                set(&CODECAPI_AVEncCommonMeanBitRate, VARIANT::from(quality.rate))?;
                set(&CODECAPI_AVEncMPVGOPSize, VARIANT::from(quality.per_second * 4))?;
                set(&CODECAPI_AVEncMPVDefaultBPictureCount, VARIANT::from(0u32))?;
                let out = kind_of_film(&MFVideoFormat_H264, width, height, quality.per_second)?;
                out.SetUINT32(&MF_MT_AVG_BITRATE, quality.rate)?;
                out.SetUINT32(&MF_MT_MPEG2_PROFILE, eAVEncH264VProfile_High.0 as u32)?;
                work.SetOutputType(0, &out, 0)?;
                work.SetInputType(0, &kind_of_film(&MFVideoFormat_NV12, width, height, quality.per_second)?, 0)?;
                work.ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0)?;
                work.ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0)?;
                Ok(work)
            }
        };
        let work = make().map_err(|_| Failure::Unavailable)?;
        Ok(Encoder { work, width, height, per_second: quality.per_second, sets: None, last: -1 })
    }

    pub fn is_for(&self, width: u32, height: u32) -> bool {
        (self.width, self.height) == (width, height)
    }

    /// `at`: since the viewing began. None when the encoder keeps the picture for later.
    pub fn encode(&mut self, film: &Film, at: Duration) -> Result<Option<Vec<u8>>, Failure> {
        self.last = ((at.as_nanos() / 100) as i64).max(self.last + 1);
        let stream = self.work_on(film).map_err(|_| Failure::Unavailable)?;
        if stream.is_empty() {
            return Ok(None);
        }
        packet(&stream, &mut self.sets).map(Some).ok_or(Failure::Unavailable)
    }

    fn work_on(&self, film: &Film) -> windows::core::Result<Vec<u8>> {
        if !self.is_for(film.width, film.height) || film.points.len() != Film::length(film.width, film.height) {
            return Err(E_FAIL.into());
        }
        unsafe {
            let sample = sample_of(&film.points)?;
            sample.SetSampleTime(self.last)?;
            sample.SetSampleDuration((SECOND / u64::from(self.per_second)) as i64)?;
            self.work.ProcessInput(0, &sample, 0)?;
        }
        let mut stream = Vec::new();
        while let Some(part) = take_from(&self.work)? {
            stream.extend(part);
        }
        Ok(stream)
    }
}

fn sample_of(data: &[u8]) -> windows::core::Result<IMFSample> {
    unsafe {
        let buffer = MFCreateMemoryBuffer(data.len() as u32)?;
        let mut place = std::ptr::null_mut();
        buffer.Lock(&mut place, None, None)?;
        std::ptr::copy_nonoverlapping(data.as_ptr(), place, data.len());
        buffer.Unlock()?;
        buffer.SetCurrentLength(data.len() as u32)?;
        let sample = MFCreateSample()?;
        sample.AddBuffer(&buffer)?;
        Ok(sample)
    }
}

/// What a transform has ready. None when it wants more first.
fn take_from(work: &IMFTransform) -> windows::core::Result<Option<Vec<u8>>> {
    unsafe {
        let about = work.GetOutputStreamInfo(0)?;
        let gives_own = about.dwFlags & (MFT_OUTPUT_STREAM_PROVIDES_SAMPLES.0 | MFT_OUTPUT_STREAM_CAN_PROVIDE_SAMPLES.0) as u32 != 0;
        let room = if gives_own {
            None
        } else {
            let sample = MFCreateSample()?;
            sample.AddBuffer(&MFCreateMemoryBuffer(about.cbSize.max(1))?)?;
            Some(sample)
        };
        let mut out = [MFT_OUTPUT_DATA_BUFFER { pSample: ManuallyDrop::new(room), ..Default::default() }];
        let mut status = 0;
        let result = work.ProcessOutput(0, &mut out, &mut status);
        let [MFT_OUTPUT_DATA_BUFFER { pSample, pEvents, .. }] = out;
        let sample = ManuallyDrop::into_inner(pSample);
        drop(ManuallyDrop::into_inner(pEvents));
        match result {
            Err(error) if error.code() == MF_E_TRANSFORM_NEED_MORE_INPUT => return Ok(None),
            other => other?,
        }
        let buffer = sample.ok_or(E_FAIL)?.ConvertToContiguousBuffer()?;
        let (mut place, mut length) = (std::ptr::null_mut(), 0);
        buffer.Lock(&mut place, None, Some(&mut length))?;
        let data = std::slice::from_raw_parts(place, length as usize).to_vec();
        buffer.Unlock()?;
        Ok(Some(data))
    }
}

type Sets = (Vec<u8>, Vec<u8>);

/// The units of a stream in which each begins with a code of three or four bytes.
fn units(stream: &[u8]) -> Vec<&[u8]> {
    let begins: Vec<usize> = stream.windows(3).enumerate().filter(|(_, code)| *code == [0, 0, 1]).map(|(place, _)| place).collect();
    let end = |index: usize| begins.get(index + 1).copied().unwrap_or(stream.len());
    let trimmed = |unit: &'_ [u8]| unit.len() - unit.iter().rev().take_while(|byte| **byte == 0).count();
    let mut units: Vec<&[u8]> = begins.iter().enumerate().map(|(index, place)| &stream[place + 3..end(index)]).collect();
    for unit in &mut units {
        *unit = &unit[..trimmed(unit)];
    }
    units.retain(|unit| !unit.is_empty());
    units
}

/// How the phone wants it: a 1 for this kind of film, what a decoder needs to know, and the picture. Before each part
/// stands its length.
fn packet(stream: &[u8], sets: &mut Option<Sets>) -> Option<Vec<u8>> {
    const PICTURES: std::ops::RangeInclusive<u8> = 1..=5;
    const SEQUENCE: u8 = 7;
    const PICTURE: u8 = 8;
    let units = units(stream);
    let kind = |unit: &&&[u8]| unit[0] & 0x1f;
    let find = |wanted: u8| units.iter().find(|unit| kind(unit) == wanted).map(|unit| unit.to_vec());
    if let (Some(sequence), Some(picture)) = (find(SEQUENCE), find(PICTURE)) {
        *sets = Some((sequence, picture));
    }
    let (sequence, picture) = sets.as_ref()?;
    let mut packet = vec![1];
    let mut add = |part: &[u8]| {
        packet.extend((part.len() as u32).to_be_bytes());
        packet.extend(part);
    };
    add(sequence);
    add(picture);
    let mut is_there = false;
    for unit in units.iter().filter(|unit| PICTURES.contains(&kind(unit))) {
        add(unit);
        is_there = true;
    }
    is_there.then_some(packet)
}

#[cfg(test)]
pub mod tests {
    use super::*;

    #[test]
    fn writes_a_packet_as_the_phone_wants_it() {
        let mut sets = None;
        let first = [&[0, 0, 0, 1, 0x09, 0x10][..], &[0, 0, 0, 1, 0x67, 1, 2], &[0, 0, 0, 1, 0x68, 3], &[0, 0, 1, 0x06, 9], &[0, 0, 1, 0x65, 4, 0, 0, 3, 5]].concat();
        let expected = [&[1, 0, 0, 0, 3, 0x67, 1, 2, 0, 0, 0, 2, 0x68, 3][..], &[0, 0, 0, 6, 0x65, 4, 0, 0, 3, 5]].concat();
        assert_eq!(packet(&first, &mut sets), Some(expected));
        // A picture that builds on others says again what a decoder has to know.
        let next = [0, 0, 0, 1, 0x41, 7, 0];
        assert_eq!(packet(&next, &mut sets), Some(vec![1, 0, 0, 0, 3, 0x67, 1, 2, 0, 0, 0, 2, 0x68, 3, 0, 0, 0, 2, 0x41, 7]));
        assert_eq!(packet(&next, &mut None), None);
        assert_eq!(packet(&[0, 0, 1, 0x67, 1, 0, 0, 1, 0x68, 2], &mut None), None);
    }

    /// Reads packets as the phone does.
    pub struct Decoder {
        work: IMFTransform,
        time: i64,
    }

    impl Decoder {
        pub fn new(width: u32, height: u32) -> Decoder {
            assert!(begin_media());
            unsafe {
                let work: IMFTransform = CoCreateInstance(&CLSID_MSH264DecoderMFT, None, CLSCTX_INPROC_SERVER).unwrap();
                let settings: ICodecAPI = work.cast().unwrap();
                settings.SetValue(&CODECAPI_AVLowLatencyMode, &VARIANT::from(1u32)).unwrap();
                work.SetInputType(0, &kind_of_film(&MFVideoFormat_H264, width, height, 30).unwrap(), 0).unwrap();
                let decoder = Decoder { work, time: 0 };
                decoder.agree();
                decoder
            }
        }

        fn agree(&self) {
            let kinds = (0..).map_while(|index| unsafe { self.work.GetOutputAvailableType(0, index) }.ok());
            let kind = kinds.into_iter().find(|kind| unsafe { kind.GetGUID(&MF_MT_SUBTYPE) }.is_ok_and(|format| format == MFVideoFormat_NV12)).unwrap();
            unsafe { self.work.SetOutputType(0, &kind, 0) }.unwrap();
        }

        /// The brightness of each point, and how wide a row of them is.
        pub fn read(&mut self, packet: &[u8]) -> (Vec<u8>, usize) {
            assert_eq!(packet[0], 1);
            let (mut rest, mut stream) = (&packet[1..], Vec::new());
            while !rest.is_empty() {
                let length = u32::from_be_bytes(rest[..4].try_into().unwrap()) as usize;
                stream.extend([0, 0, 0, 1]);
                stream.extend(&rest[4..4 + length]);
                rest = &rest[4 + length..];
            }
            unsafe {
                let sample = sample_of(&stream).unwrap();
                sample.SetSampleTime(self.time).unwrap();
                self.time += 1;
                self.work.ProcessInput(0, &sample, 0).unwrap();
            }
            for _ in 0..200 {
                match take_from(&self.work) {
                    Ok(Some(data)) => return (data, self.width()),
                    // It works on several threads, and may need another moment.
                    Ok(None) => std::thread::sleep(Duration::from_millis(5)),
                    Err(error) if error.code() == MF_E_TRANSFORM_STREAM_CHANGE => self.agree(),
                    Err(error) => panic!("{error}"),
                }
            }
            panic!("The decoder gave no picture.")
        }

        fn width(&self) -> usize {
            let kind = unsafe { self.work.GetOutputCurrentType(0) }.unwrap();
            (unsafe { kind.GetUINT64(&MF_MT_FRAME_SIZE) }.unwrap() >> 32) as usize
        }
    }

    /// Something like a page of text: fine dark signs on a light ground, and a bar in color that moves.
    fn page(width: u32, height: u32, step: u32) -> Film {
        page_at(width, height, step, 0)
    }

    fn page_at(width: u32, height: u32, step: u32, scrolled: u32) -> Film {
        let mut points = vec![235u8; Film::length(width, height)];
        let (light, colors) = points.split_at_mut((width * height) as usize);
        colors.fill(128);
        for y in 0..height {
            for x in 0..width {
                let line = y + scrolled;
                let is_sign = line % 20 < 12 && x % 8 < 5 && !(x / 8 * 7 + line / 20 * 13).is_multiple_of(5) && !(x * 31 + line * 17).is_multiple_of(3);
                let is_bar = (y / 40) == step % (height / 40) && x < width / 2;
                if is_sign || is_bar {
                    light[(y * width + x) as usize] = if is_bar { 90 } else { 30 };
                }
            }
        }
        Film { width, height, points }
    }

    fn difference(film: &Film, (light, across): &(Vec<u8>, usize)) -> f64 {
        let width = film.width as usize;
        let sum: f64 = (0..film.height as usize)
            .flat_map(|y| (0..width).map(move |x| (y, x)))
            .map(|(y, x)| (f64::from(film.points[y * width + x]) - f64::from(light[y * across + x])).powi(2))
            .sum();
        (sum / (width * film.height as usize) as f64).sqrt()
    }

    #[test]
    fn a_decoder_sees_what_was_there() {
        for quality in Quality::LEVELS {
            let (width, height) = quality.size(1_920, 1_080);
            let mut encoder = Encoder::new(width, height, quality).unwrap();
            let mut decoder = Decoder::new(width, height);
            let mut sizes = Vec::new();
            for step in 0..6 {
                let film = page(width, height, step);
                let packet = encoder.encode(&film, Duration::from_millis(u64::from(step) * 40)).unwrap().expect("a packet for each picture");
                assert!(packet.len() < 4 * 1024 * 1024);
                sizes.push(packet.len());
                let seen = decoder.read(&packet);
                assert!(difference(&film, &seen) < 6.0);
            }
            assert!(sizes[1..].iter().all(|size| *size < sizes[0]), "{sizes:?}");
        }
    }

    #[test]
    fn a_page_that_moves_all_the_time_stays_near_its_rate() {
        let quality = Quality::LEVELS[2];
        let (width, height) = quality.size(1_920, 1_080);
        let mut encoder = Encoder::new(width, height, quality).unwrap();
        let mut second = |number: u32| -> usize {
            (0..quality.per_second)
                .map(|picture| number * quality.per_second + picture)
                .map(|step| {
                    let at = Duration::from_millis(u64::from(step) * 1_000 / u64::from(quality.per_second));
                    encoder.encode(&page_at(width, height, step, step * 7), at).unwrap().map_or(0, |packet| packet.len())
                })
                .sum()
        };
        let sizes: Vec<usize> = (0..6).map(&mut second).collect();
        // At first a picture has to be good, and later the line must not be full.
        assert!(sizes[3..].iter().sum::<usize>() * 8 / 3 < quality.rate as usize * 5 / 4, "{sizes:?}");
    }
}
