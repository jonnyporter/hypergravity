//! Records what the person says as sound, for a model that can hear. The clip is made in memory and goes only to the
//! page that asked for it.

use super::windows::{trouble, Com, Microphone, Orders};
use super::{ClipEvent, Hearing, Trouble};
use base64::Engine;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use windows::core::{Error, Result};
use windows::Win32::Media::MediaFoundation::{
    IMFMediaType, IMFSinkWriter, MFAudioFormat_AAC, MFAudioFormat_PCM, MFCreateAttributes, MFCreateMFByteStreamOnStream, MFCreateMediaType,
    MFCreateMemoryBuffer, MFCreateSample, MFCreateSinkWriterFromURL, MFMediaType_Audio, MFShutdown, MFStartup, MFTranscodeContainerType_MPEG4,
    MFSTARTUP_LITE, MF_MT_AUDIO_AVG_BYTES_PER_SECOND, MF_MT_AUDIO_BITS_PER_SAMPLE, MF_MT_AUDIO_BLOCK_ALIGNMENT, MF_MT_AUDIO_NUM_CHANNELS,
    MF_MT_AUDIO_SAMPLES_PER_SECOND, MF_MT_MAJOR_TYPE, MF_MT_SUBTYPE, MF_TRANSCODE_CONTAINERTYPE, MF_VERSION,
};
use windows::Win32::System::Com::{IStream, STATFLAG_NONAME, STATSTG, STREAM_SEEK_SET};
use windows::Win32::System::Threading::WaitForMultipleObjects;
use windows::Win32::UI::Shell::SHCreateMemStream;

/// The encoder of Windows takes no fewer.
const RATE: u32 = 48_000;
/// The least that the encoder of Windows makes. Five minutes come to 3.6 MB of the 4 that a message takes.
const BYTES_A_SECOND: u32 = 12_000;
const LONGEST: u64 = 300 * RATE as u64;
/// A tenth of a second.
const PIECE: usize = RATE as usize / 10;

/// Media Foundation for as long as something is encoded.
struct Media;

impl Media {
    fn enter() -> Result<Self> {
        unsafe { MFStartup(MF_VERSION, MFSTARTUP_LITE) }.map(|()| Self)
    }
}

impl Drop for Media {
    fn drop(&mut self) {
        let _ = unsafe { MFShutdown() };
    }
}

fn kind_of_sound(subtype: &windows::core::GUID, bytes_a_second: u32) -> Result<IMFMediaType> {
    unsafe {
        let kind = MFCreateMediaType()?;
        kind.SetGUID(&MF_MT_MAJOR_TYPE, &MFMediaType_Audio)?;
        kind.SetGUID(&MF_MT_SUBTYPE, subtype)?;
        kind.SetUINT32(&MF_MT_AUDIO_BITS_PER_SAMPLE, 16)?;
        kind.SetUINT32(&MF_MT_AUDIO_SAMPLES_PER_SECOND, RATE)?;
        kind.SetUINT32(&MF_MT_AUDIO_NUM_CHANNELS, 1)?;
        kind.SetUINT32(&MF_MT_AUDIO_AVG_BYTES_PER_SECOND, bytes_a_second)?;
        Ok(kind)
    }
}

/// Makes an `.m4a` of samples.
struct Encoder {
    writer: IMFSinkWriter,
    bytes: IStream,
    stream: u32,
    waiting: Vec<i16>,
    count: u64,
    _media: Media,
}

impl Encoder {
    fn new() -> Result<Self> {
        let media = Media::enter()?;
        unsafe {
            let bytes = SHCreateMemStream(None).ok_or_else(Error::empty)?;
            let mut about = None;
            MFCreateAttributes(&mut about, 1)?;
            let about = about.ok_or_else(Error::empty)?;
            about.SetGUID(&MF_TRANSCODE_CONTAINERTYPE, &MFTranscodeContainerType_MPEG4)?;
            let writer = MFCreateSinkWriterFromURL(None, &MFCreateMFByteStreamOnStream(&bytes)?, &about)?;
            let stream = writer.AddStream(&kind_of_sound(&MFAudioFormat_AAC, BYTES_A_SECOND)?)?;
            let samples = kind_of_sound(&MFAudioFormat_PCM, RATE * 2)?;
            samples.SetUINT32(&MF_MT_AUDIO_BLOCK_ALIGNMENT, 2)?;
            writer.SetInputMediaType(stream, &samples, None)?;
            writer.BeginWriting()?;
            Ok(Self { writer, bytes, stream, waiting: Vec::with_capacity(PIECE * 2), count: 0, _media: media })
        }
    }

    fn seconds(&self) -> f64 {
        (self.count + self.waiting.len() as u64) as f64 / f64::from(RATE)
    }

    /// Whether there is room for more.
    fn hear(&mut self, samples: &[i16]) -> Result<bool> {
        let room = LONGEST - self.count - self.waiting.len() as u64;
        self.waiting.extend_from_slice(&samples[..samples.len().min(room as usize)]);
        if self.waiting.len() >= PIECE {
            self.write()?;
        }
        Ok((samples.len() as u64) < room)
    }

    fn write(&mut self) -> Result<()> {
        // In units of 100 nanoseconds.
        let at = |samples: u64| (samples * 10_000_000 / u64::from(RATE)) as i64;
        let size = self.waiting.len() as u32 * 2;
        unsafe {
            let buffer = MFCreateMemoryBuffer(size)?;
            let mut room = std::ptr::null_mut();
            buffer.Lock(&mut room, None, None)?;
            room.cast::<i16>().copy_from_nonoverlapping(self.waiting.as_ptr(), self.waiting.len());
            buffer.Unlock()?;
            buffer.SetCurrentLength(size)?;
            let sample = MFCreateSample()?;
            sample.AddBuffer(&buffer)?;
            sample.SetSampleTime(at(self.count))?;
            sample.SetSampleDuration(at(self.waiting.len() as u64))?;
            self.count += self.waiting.len() as u64;
            self.waiting.clear();
            self.writer.WriteSample(self.stream, &sample)
        }
    }

    fn finish(mut self) -> Result<Vec<u8>> {
        if !self.waiting.is_empty() {
            self.write()?;
        }
        unsafe {
            self.writer.Finalize()?;
            let mut about = STATSTG::default();
            self.bytes.Stat(&mut about, STATFLAG_NONAME)?;
            let mut data = vec![0u8; about.cbSize as usize];
            self.bytes.Seek(0, STREAM_SEEK_SET, None)?;
            self.bytes.Read(data.as_mut_ptr().cast(), data.len() as u32, None).ok()?;
            Ok(data)
        }
    }
}

/// Records until it is dropped, for five minutes at most. The clip still comes.
pub struct Recorder(Arc<Orders>);

impl Hearing for Recorder {}

impl Recorder {
    pub fn start(tell: impl Fn(ClipEvent) -> bool + Send + 'static) -> std::result::Result<Self, String> {
        let failed = "Recording could not start.";
        let orders = Arc::new(Orders::new().map_err(|_| failed.to_string())?);
        let theirs = orders.clone();
        std::thread::Builder::new()
            .name("clip".to_string())
            .spawn(move || {
                let _com = Com::enter();
                tell(record(&theirs, &tell).unwrap_or_else(|reason| ClipEvent::Error { reason }));
            })
            .map_err(|_| failed.to_string())?;
        Ok(Self(orders))
    }
}

impl Drop for Recorder {
    fn drop(&mut self) {
        self.0.end();
    }
}

fn record(orders: &Orders, tell: &impl Fn(ClipEvent) -> bool) -> std::result::Result<ClipEvent, Trouble> {
    let mut encoder = Encoder::new().map_err(|_| Trouble::Unavailable)?;
    let microphone = Microphone::open(RATE).map_err(|error| trouble(&error))?;
    let mut goes_on = tell(ClipEvent::Ready);
    while goes_on && !orders.stop.load(Ordering::Relaxed) {
        unsafe { WaitForMultipleObjects(&[orders.given.0, microphone.filled.0], false, 200) };
        let mut problem = None;
        let read = microphone.read(|samples| match encoder.hear(samples) {
            Ok(has_room) => goes_on &= has_room,
            Err(error) => problem = Some(error),
        });
        if problem.is_some() {
            return Err(Trouble::Unavailable);
        }
        // What was said before the microphone went away is still a clip.
        goes_on &= read.is_ok();
    }
    drop(microphone);
    let seconds = encoder.seconds();
    let data = encoder.finish().map_err(|_| Trouble::Unavailable)?;
    Ok(ClipEvent::Clip { size: data.len(), seconds, data: base64::engine::general_purpose::STANDARD.encode(data) })
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::Win32::Media::MediaFoundation::{MFCreateSourceReaderFromByteStream, MF_SOURCE_READER_FIRST_AUDIO_STREAM};

    /// A tone, made here. No test opens a microphone.
    fn tone(seconds: usize) -> Vec<i16> {
        (0..seconds * RATE as usize).map(|at| ((at as f64 * 440.0 * std::f64::consts::TAU / f64::from(RATE)).sin() * 12_000.0) as i16).collect()
    }

    /// The samples of a clip, as an app that plays it gets them.
    fn heard_again(clip: &[u8]) -> Result<Vec<i16>> {
        let _media = Media::enter()?;
        let stream = MF_SOURCE_READER_FIRST_AUDIO_STREAM.0 as u32;
        unsafe {
            let bytes = SHCreateMemStream(Some(clip)).unwrap();
            let reader = MFCreateSourceReaderFromByteStream(&MFCreateMFByteStreamOnStream(&bytes)?, None)?;
            reader.SetCurrentMediaType(stream, None, &kind_of_sound(&MFAudioFormat_PCM, RATE * 2)?)?;
            let mut samples = Vec::new();
            loop {
                let (mut flags, mut sample) = (0, None);
                reader.ReadSample(stream, 0, None, Some(&mut flags), None, Some(&mut sample))?;
                let Some(sample) = sample else { return Ok(samples) };
                let buffer = sample.ConvertToContiguousBuffer()?;
                let (mut data, mut size) = (std::ptr::null_mut(), 0);
                buffer.Lock(&mut data, None, Some(&mut size))?;
                samples.extend_from_slice(std::slice::from_raw_parts(data.cast::<i16>(), size as usize / 2));
                buffer.Unlock()?;
            }
        }
    }

    #[test]
    fn a_clip_is_an_m4a_that_can_be_heard_again() {
        let _com = Com::enter();
        let mut encoder = Encoder::new().unwrap();
        for piece in tone(3).chunks(480) {
            assert!(encoder.hear(piece).unwrap());
        }
        assert_eq!(encoder.seconds(), 3.0);
        let clip = encoder.finish().unwrap();
        assert_eq!(&clip[4..8], b"ftyp");
        let samples = heard_again(&clip).unwrap();
        let seconds = samples.len() as f64 / f64::from(RATE);
        assert!((2.9..3.2).contains(&seconds), "{seconds}");
        let middle = &samples[RATE as usize..RATE as usize * 2];
        let turns = middle.windows(2).filter(|pair| pair[0] < 0 && pair[1] >= 0).count();
        assert!((438..=442).contains(&turns), "{turns}");
    }

    #[test]
    fn five_minutes_fit_into_a_message_and_more_is_not_taken() {
        let _com = Com::enter();
        let mut encoder = Encoder::new().unwrap();
        let second = tone(1);
        let taken = (0..400).take_while(|_| encoder.hear(&second).unwrap()).count();
        assert_eq!((taken, encoder.seconds()), (299, 300.0));
        assert!(encoder.finish().unwrap().len() < 4 << 20);
    }
}
