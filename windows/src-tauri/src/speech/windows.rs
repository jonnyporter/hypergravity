//! The recognizer of Windows for its desktop (SAPI 5), which works without a network. The newer
//! one in Windows only knows fixed commands offline and sends free speech to Microsoft.

use super::{Hearing, SpeechEvent, SpeechSupport, Trouble};
use std::collections::VecDeque;
use std::ffi::c_void;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};
use windows::core::{implement, w, Error, Interface, Ref, Result, HRESULT, HSTRING, PCWSTR, PWSTR};
use windows::Win32::Foundation::{
    CloseHandle, E_ACCESSDENIED, E_INVALIDARG, E_NOTIMPL, ERROR_NOT_FOUND, HANDLE, LPARAM, STG_E_INVALIDFUNCTION, S_FALSE, S_OK,
};
use windows::Win32::Globalization::{LCIDToLocaleName, LocaleNameToLCID, LOCALE_ALLOW_NEUTRAL_NAMES};
use windows::Win32::Media::Audio::{
    eCapture, eCommunications, AudioCategory_Communications, AudioClientProperties, IAudioCaptureClient, IAudioClient2,
    IAudioClientDuckingControl, IMMDevice, IMMDeviceEnumerator, MMDeviceEnumerator, AUDCLNT_BUFFERFLAGS_SILENT,
    AUDCLNT_E_DEVICE_INVALIDATED, AUDCLNT_E_SERVICE_NOT_RUNNING, AUDCLNT_SHAREMODE_SHARED,
    AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
    AUDIO_DUCKING_OPTIONS_DO_NOT_DUCK_OTHER_STREAMS, WAVEFORMATEX, WAVE_FORMAT_PCM,
};
use windows::Win32::Media::Speech::{
    ISpGrammarBuilder, ISpObjectToken, ISpObjectTokenCategory, ISpProperties, ISpRecoContext, ISpRecoGrammar,
    ISpRecoResult, ISpRecognizer, ISpStream, SpInprocRecognizer, SpObjectTokenCategory, SpStream, SPCAT_RECOGNIZERS,
    SPEI_END_SR_STREAM, SPEI_FALSE_RECOGNITION, SPEI_HYPOTHESIS, SPEI_RECOGNITION, SPEVENT, SPLO_STATIC, SPRAF_Active,
    SPRAF_TopLevel, SPRST_ACTIVE_ALWAYS, SPRST_INACTIVE, SPRS_ACTIVE, SPSTATEHANDLE, SPWT_LEXICAL,
};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoTaskMemFree, CoUninitialize, IStream, IStream_Impl, ISequentialStream_Impl, CLSCTX_ALL,
    COINIT_MULTITHREADED, LOCKTYPE, STATFLAG, STATSTG, STGC, STREAM_SEEK, STREAM_SEEK_CUR, STREAM_SEEK_SET,
};
use windows::Win32::System::Threading::{CreateEventW, SetEvent, WaitForMultipleObjects};

const RATE: u32 = 16_000;
/// A twentieth of a second.
const METERED: usize = 800;
/// Longer than the recognizer waits in silence before a phrase is over.
const HUSH: Duration = Duration::from_millis(700);
/// How long the last words may take after the microphone is closed.
const LAST_WORDS: Duration = Duration::from_secs(3);
/// How long another microphone may take to be there after one was unplugged.
const CHANGE: Duration = Duration::from_secs(2);
/// Any number of dictated words inside a grammar.
const DICTATION: PCWSTR = w!("*+");
/// `SPDF_WAVEFORMATEX` in the headers of Windows.
const WAVE: windows::core::GUID = windows::core::GUID::from_u128(0xc31adbae_527f_4ff5_a230_f62bb61ff70c);

pub struct Com;

impl Com {
    pub fn enter() -> Self {
        let _ = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
        Self
    }
}

impl Drop for Com {
    fn drop(&mut self) {
        unsafe { CoUninitialize() };
    }
}

fn take_text(text: PWSTR) -> String {
    if text.is_null() {
        return String::new();
    }
    unsafe {
        let words = text.to_string().unwrap_or_default();
        CoTaskMemFree(Some(text.0.cast()));
        words
    }
}

/// An event of Windows that resets itself once somebody woke up.
pub struct Signal(pub HANDLE);

unsafe impl Send for Signal {}
unsafe impl Sync for Signal {}

impl Signal {
    fn new() -> Result<Self> {
        unsafe { CreateEventW(None, false, false, None) }.map(Self)
    }

    fn give(&self) {
        let _ = unsafe { SetEvent(self.0) };
    }
}

impl Drop for Signal {
    fn drop(&mut self) {
        let _ = unsafe { CloseHandle(self.0) };
    }
}

// The sound on its way from the microphone to the recognizer

#[derive(Default)]
struct Sound {
    waiting: Mutex<Waiting>,
    more: Condvar,
}

#[derive(Default)]
struct Waiting {
    bytes: VecDeque<u8>,
    read: u64,
    is_over: bool,
}

impl Sound {
    fn add(&self, samples: &[i16]) {
        self.waiting.lock().unwrap().bytes.extend(samples.iter().flat_map(|sample| sample.to_le_bytes()));
        self.more.notify_all();
    }

    fn hush(&self) {
        self.add(&vec![0; (HUSH.as_secs_f32() * RATE as f32) as usize]);
    }

    /// The recognizer then hears the rest and settles its last words.
    fn end(&self) {
        self.waiting.lock().unwrap().is_over = true;
        self.more.notify_all();
    }
}

/// The recognizer reads this like a file that is still being written.
#[implement(IStream)]
struct SoundStream(Arc<Sound>);

impl ISequentialStream_Impl for SoundStream_Impl {
    fn Read(&self, into: *mut c_void, size: u32, read: *mut u32) -> HRESULT {
        let size = size as usize;
        let mut waiting = self.0.waiting.lock().unwrap();
        while waiting.bytes.len() < size && !waiting.is_over {
            waiting = self.0.more.wait(waiting).unwrap();
        }
        let count = size.min(waiting.bytes.len());
        for (index, byte) in waiting.bytes.drain(..count).enumerate() {
            unsafe { into.cast::<u8>().add(index).write(byte) };
        }
        waiting.read += count as u64;
        if !read.is_null() {
            unsafe { read.write(count as u32) };
        }
        if count < size { S_FALSE } else { S_OK }
    }

    fn Write(&self, _from: *const c_void, _size: u32, _written: *mut u32) -> HRESULT {
        E_NOTIMPL
    }
}

impl IStream_Impl for SoundStream_Impl {
    /// Only tells where it is. Sound does not come back.
    fn Seek(&self, by: i64, from: STREAM_SEEK, place: *mut u64) -> Result<()> {
        let read = self.0.waiting.lock().unwrap().read;
        let is_here = (from == STREAM_SEEK_CUR && by == 0) || (from == STREAM_SEEK_SET && by as u64 == read);
        if !is_here {
            return Err(STG_E_INVALIDFUNCTION.into());
        }
        if !place.is_null() {
            unsafe { place.write(read) };
        }
        Ok(())
    }

    fn SetSize(&self, _size: u64) -> Result<()> {
        Err(E_NOTIMPL.into())
    }

    fn CopyTo(&self, _to: Ref<IStream>, _size: u64, _read: *mut u64, _written: *mut u64) -> Result<()> {
        Err(E_NOTIMPL.into())
    }

    fn Commit(&self, _flags: &STGC) -> Result<()> {
        Ok(())
    }

    fn Revert(&self) -> Result<()> {
        Err(E_NOTIMPL.into())
    }

    fn LockRegion(&self, _start: u64, _size: u64, _kind: &LOCKTYPE) -> Result<()> {
        Err(E_NOTIMPL.into())
    }

    fn UnlockRegion(&self, _start: u64, _size: u64, _kind: u32) -> Result<()> {
        Err(E_NOTIMPL.into())
    }

    fn Stat(&self, about: *mut STATSTG, _flags: &STATFLAG) -> Result<()> {
        if about.is_null() {
            return Err(E_INVALIDARG.into());
        }
        unsafe { about.write(STATSTG::default()) };
        Ok(())
    }

    fn Clone(&self) -> Result<IStream> {
        Err(E_NOTIMPL.into())
    }
}

fn wave_format(rate: u32) -> WAVEFORMATEX {
    WAVEFORMATEX {
        wFormatTag: WAVE_FORMAT_PCM as u16,
        nChannels: 1,
        nSamplesPerSec: rate,
        nAvgBytesPerSec: rate * 2,
        nBlockAlign: 2,
        wBitsPerSample: 16,
        cbSize: 0,
    }
}

// The recognizer

/// `409` for `en-US` and `9` for `en`.
fn language_number(language: &str) -> u32 {
    unsafe { LocaleNameToLCID(&HSTRING::from(language), LOCALE_ALLOW_NEUTRAL_NAMES) }
}

/// Those that take free speech, the best for the language first.
fn recognizers(language: Option<u32>) -> Result<Vec<ISpObjectToken>> {
    let (required, better) = match language {
        Some(number) => (format!("Dictation;Language={:x}", number & 0x3FF), format!("Language={number:x}")),
        None => ("Dictation".to_string(), String::new()),
    };
    unsafe {
        let category: ISpObjectTokenCategory = CoCreateInstance(&SpObjectTokenCategory, None, CLSCTX_ALL)?;
        category.SetId(SPCAT_RECOGNIZERS, false)?;
        let list = category.EnumTokens(&HSTRING::from(required), &HSTRING::from(better))?;
        let mut count = 0;
        list.GetCount(&mut count)?;
        (0..count).map(|index| list.Item(index)).collect()
    }
}

fn language_of(token: &ISpObjectToken) -> Option<String> {
    let numbers = unsafe { token.OpenKey(w!("Attributes")).ok()?.GetStringValue(w!("Language")).ok() }.map(take_text)?;
    let number = u32::from_str_radix(numbers.split(';').next()?, 16).ok()?;
    let mut name = [0u16; 85];
    let length = unsafe { LCIDToLocaleName(number, Some(&mut name), 0) };
    (length > 1).then(|| String::from_utf16_lossy(&name[..length as usize - 1]))
}

pub fn support() -> SpeechSupport {
    let _com = Com::enter();
    let mut languages: Vec<String> = recognizers(None).unwrap_or_default().iter().filter_map(language_of).collect();
    languages.sort();
    languages.dedup();
    let is_there = !languages.is_empty();
    let note = (!is_there).then(|| "Windows has no speech recognition on this computer that works without a network.".to_string());
    SpeechSupport { is_there, languages, note }
}

enum Heard {
    Guess(String),
    Settled(String),
    End,
}

struct Recognizer {
    engine: ISpRecognizer,
    context: ISpRecoContext,
    changed: HANDLE,
    sound: Arc<Sound>,
    _grammars: Vec<ISpRecoGrammar>,
}

impl Recognizer {
    fn open(language: &str, names: &[String], sound: Arc<Sound>) -> std::result::Result<Self, Trouble> {
        let number = language_number(language);
        let token = recognizers(Some(number)).ok().and_then(|found| found.into_iter().next());
        let Some(token) = token.filter(|_| number != 0) else {
            let is_any = recognizers(None).is_ok_and(|found| !found.is_empty());
            return Err(if is_any { Trouble::MissingLanguage } else { Trouble::Unavailable });
        };
        Self::with(&token, names, sound).map_err(|_| Trouble::Unavailable)
    }

    fn with(token: &ISpObjectToken, names: &[String], sound: Arc<Sound>) -> Result<Self> {
        unsafe {
            let engine: ISpRecognizer = CoCreateInstance(&SpInprocRecognizer, None, CLSCTX_ALL)?;
            engine.SetRecognizer(token)?;
            // What the person taught Windows about their voice is used and never changed.
            engine.cast::<ISpProperties>()?.SetPropertyNum(w!("PersistedBackgroundAdaptation"), 0)?;

            let context = engine.CreateRecoContext()?;
            let events = [SPEI_HYPOTHESIS, SPEI_RECOGNITION, SPEI_FALSE_RECOGNITION, SPEI_END_SR_STREAM];
            // SAPI wants these two bits in every set of events.
            let wanted = events.iter().fold(1u64 << 30 | 1 << 33, |all, event| all | 1 << event.0);
            context.SetInterest(wanted, wanted)?;
            context.SetNotifyWin32Event()?;
            let changed = context.GetNotifyEventHandle();

            let dictation = context.CreateGrammar(1)?;
            dictation.LoadDictation(PCWSTR::null(), SPLO_STATIC)?;
            dictation.SetDictationState(SPRS_ACTIVE)?;
            let mut grammars = vec![dictation];
            if !names.is_empty() {
                let grammar = context.CreateGrammar(2)?;
                if add_names(&grammar, names).is_ok() {
                    grammars.push(grammar);
                }
            }

            let stream: ISpStream = CoCreateInstance(&SpStream, None, CLSCTX_ALL)?;
            let bytes: IStream = SoundStream(sound.clone()).into();
            stream.SetBaseStream(&bytes, &WAVE, &wave_format(RATE))?;
            engine.SetInput(&stream, true)?;
            // It does not go on here before it has read something.
            sound.hush();
            engine.SetRecoState(SPRST_ACTIVE_ALWAYS)?;
            Ok(Self { engine, context, changed, sound, _grammars: grammars })
        }
    }

    fn news(&self) -> Vec<Heard> {
        let mut news = Vec::new();
        loop {
            let mut events = [SPEVENT::default(); 8];
            let mut count = 0;
            let _ = unsafe { self.context.GetEvents(events.len() as u32, events.as_mut_ptr(), &mut count) };
            if count == 0 {
                return news;
            }
            for event in &events[..count as usize] {
                // The lower half says what happened, the upper one what `lParam` holds.
                let kind = event._bitfield & 0xFFFF;
                if kind == SPEI_END_SR_STREAM.0 {
                    news.push(Heard::End);
                } else if kind == SPEI_HYPOTHESIS.0 {
                    news.push(Heard::Guess(words_of(event.lParam)));
                } else if kind == SPEI_RECOGNITION.0 || kind == SPEI_FALSE_RECOGNITION.0 {
                    // It doubts many a sentence with a name in it that it got right. Noise alone
                    // comes as neither.
                    news.push(Heard::Settled(words_of(event.lParam)));
                }
            }
        }
    }
}

impl Drop for Recognizer {
    fn drop(&mut self) {
        // It would wait for more sound otherwise.
        self.sound.end();
        let _ = unsafe { self.engine.SetRecoState(SPRST_INACTIVE) };
    }
}

/// Takes over the result that an event brings along.
fn words_of(result: LPARAM) -> String {
    let mut words = PWSTR::null();
    unsafe {
        let result = ISpRecoResult::from_raw(result.0 as *mut c_void);
        let _ = result.GetText(u32::MAX, u32::MAX, true, &mut words, None);
    }
    take_text(words).trim().to_string()
}

/// One of the names, with any words before and after it.
fn add_names(grammar: &ISpRecoGrammar, names: &[String]) -> Result<()> {
    let none = std::ptr::null();
    let end = SPSTATEHANDLE::default();
    unsafe {
        let builder: ISpGrammarBuilder = grammar.cast()?;
        let (mut start, mut before, mut after) = (end, end, end);
        builder.GetRule(w!("names"), 1, (SPRAF_TopLevel.0 | SPRAF_Active.0) as u32, true, &mut start)?;
        builder.CreateNewState(start, &mut before)?;
        builder.CreateNewState(start, &mut after)?;
        for (from, to) in [(start, before), (after, end)] {
            builder.AddWordTransition(from, to, PCWSTR::null(), PCWSTR::null(), SPWT_LEXICAL, 1.0, none)?;
            builder.AddWordTransition(from, to, DICTATION, w!(" "), SPWT_LEXICAL, 1.0, none)?;
        }
        for name in names {
            builder.AddWordTransition(before, after, &HSTRING::from(name), w!(" "), SPWT_LEXICAL, 1.0, none)?;
        }
        builder.Commit(0)?;
        grammar.SetRuleState(PCWSTR::null(), std::ptr::null_mut(), SPRS_ACTIVE)
    }
}

// The microphone

pub struct Microphone {
    id: String,
    devices: IMMDeviceEnumerator,
    client: IAudioClient2,
    capture: IAudioCaptureClient,
    pub filled: Signal,
}

/// The one that Windows uses for calls, which is also the usual one unless somebody chose two.
fn usual_microphone(devices: &IMMDeviceEnumerator) -> Result<(IMMDevice, String)> {
    unsafe {
        let device = devices.GetDefaultAudioEndpoint(eCapture, eCommunications)?;
        let id = take_text(device.GetId()?);
        Ok((device, id))
    }
}

impl Microphone {
    pub fn open(rate: u32) -> Result<Self> {
        unsafe {
            let devices: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
            let (device, id) = usual_microphone(&devices)?;
            let client: IAudioClient2 = device.Activate(CLSCTX_ALL, None)?;
            // As in a call, so that Windows takes out noise and what the speakers play.
            let _ = client.SetClientProperties(&AudioClientProperties {
                cbSize: size_of::<AudioClientProperties>() as u32,
                eCategory: AudioCategory_Communications,
                ..Default::default()
            });
            let flags = AUDCLNT_STREAMFLAGS_EVENTCALLBACK
                | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM
                | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
            // In units of 100 nanoseconds.
            client.Initialize(AUDCLNT_SHAREMODE_SHARED, flags, 2_000_000, 0, &wave_format(rate), None)?;
            // Music and the reading keep their loudness.
            if let Ok(ducking) = client.GetService::<IAudioClientDuckingControl>() {
                let _ = ducking.SetDuckingOptionsForCurrentStream(AUDIO_DUCKING_OPTIONS_DO_NOT_DUCK_OTHER_STREAMS);
            }
            let filled = Signal::new()?;
            client.SetEventHandle(filled.0)?;
            let capture = client.GetService()?;
            client.Start()?;
            Ok(Self { id, devices, client, capture, filled })
        }
    }

    pub fn read(&self, mut take: impl FnMut(&[i16])) -> Result<()> {
        unsafe {
            while self.capture.GetNextPacketSize()? > 0 {
                let (mut data, mut count, mut flags) = (std::ptr::null_mut(), 0, 0);
                self.capture.GetBuffer(&mut data, &mut count, &mut flags, None, None)?;
                if flags & AUDCLNT_BUFFERFLAGS_SILENT.0 as u32 != 0 {
                    take(&vec![0; count as usize]);
                } else if count > 0 {
                    take(std::slice::from_raw_parts(data.cast(), count as usize));
                }
                self.capture.ReleaseBuffer(count)?;
            }
        }
        Ok(())
    }

    fn is_usual(&self) -> bool {
        usual_microphone(&self.devices).is_ok_and(|(_, id)| id == self.id)
    }
}

impl Drop for Microphone {
    fn drop(&mut self) {
        let _ = unsafe { self.client.Stop() };
    }
}

pub fn trouble(error: &Error) -> Trouble {
    let code = error.code();
    if code == E_ACCESSDENIED {
        Trouble::NotAllowed
    } else if [ERROR_NOT_FOUND.to_hresult(), AUDCLNT_E_DEVICE_INVALIDATED, AUDCLNT_E_SERVICE_NOT_RUNNING].contains(&code) {
        Trouble::NoMicrophone
    } else {
        Trouble::Unavailable
    }
}

/// The loudness of each twentieth of a second.
#[derive(Default)]
struct Meter {
    sum: f64,
    count: usize,
}

impl Meter {
    fn hear(&mut self, samples: &[i16], mut tell: impl FnMut(f32)) {
        for sample in samples {
            self.sum += (f64::from(*sample) / 32_768.0).powi(2);
            self.count += 1;
            if self.count == METERED {
                tell((self.sum / METERED as f64).sqrt() as f32);
                *self = Self::default();
            }
        }
    }
}

// Listening

pub struct Orders {
    pub given: Signal,
    finish: AtomicBool,
    pub stop: AtomicBool,
}

impl Orders {
    pub fn new() -> Result<Self> {
        Ok(Self { given: Signal::new()?, finish: AtomicBool::new(false), stop: AtomicBool::new(false) })
    }

    pub fn end(&self) {
        self.stop.store(true, Ordering::Relaxed);
        self.given.give();
    }
}

/// Listens until it is dropped. The microphone closes then, and the last words still come.
pub struct Listener(Arc<Orders>);

impl Listener {
    pub fn start(
        language: String,
        names: Vec<String>,
        tell: impl Fn(SpeechEvent) -> bool + Send + 'static,
    ) -> std::result::Result<Self, String> {
        let failed = |_| "Listening could not start.".to_string();
        let orders = Arc::new(Orders::new().map_err(|_| failed(()))?);
        let theirs = orders.clone();
        std::thread::Builder::new()
            .name("speech".to_string())
            .spawn(move || {
                let last = match listen(&language, &names, &theirs, &tell) {
                    Ok(()) => SpeechEvent::Ended,
                    Err(reason) => SpeechEvent::Error { reason },
                };
                tell(last);
            })
            .map_err(|_| failed(()))?;
        Ok(Self(orders))
    }
}

impl Hearing for Listener {
    fn finish_segment(&self) {
        self.0.finish.store(true, Ordering::Relaxed);
        self.0.given.give();
    }
}

impl Drop for Listener {
    fn drop(&mut self) {
        self.0.end();
    }
}

/// `tell` says no once the page is gone.
fn listen(
    language: &str,
    names: &[String],
    orders: &Orders,
    tell: &impl Fn(SpeechEvent) -> bool,
) -> std::result::Result<(), Trouble> {
    let _com = Com::enter();
    let sound = Arc::new(Sound::default());
    let recognizer = Recognizer::open(language, names, sound.clone())?;
    let mut microphone = Some(Microphone::open(RATE).map_err(|error| trouble(&error))?);
    if !tell(SpeechEvent::Ready) {
        return Ok(());
    }

    let mut meter = Meter::default();
    let mut is_speaking = false;
    let mut checked = Instant::now();
    let mut lost = Instant::now();
    let mut stopped: Option<Instant> = None;
    loop {
        let mut signals = vec![orders.given.0, recognizer.changed];
        signals.extend(microphone.as_ref().map(|microphone| microphone.filled.0));
        unsafe { WaitForMultipleObjects(&signals, false, 200) };

        if stopped.is_none() && orders.stop.load(Ordering::Relaxed) {
            stopped = Some(Instant::now());
            microphone = None;
            sound.end();
        }
        if orders.finish.swap(false, Ordering::Relaxed) && is_speaking {
            sound.hush();
        }

        if let Some(open) = &microphone {
            let mut is_page_there = true;
            let read = open.read(|samples| {
                sound.add(samples);
                meter.hear(samples, |rms| is_page_there &= tell(SpeechEvent::Level { rms }));
            });
            if !is_page_there {
                return Ok(());
            }
            let is_time = checked.elapsed() > Duration::from_secs(1);
            if is_time {
                checked = Instant::now();
            }
            if read.is_err() || (is_time && !open.is_usual()) {
                microphone = None;
                lost = Instant::now();
            }
        } else if stopped.is_none() {
            match Microphone::open(RATE) {
                Ok(found) => microphone = Some(found),
                Err(error) => {
                    let reason = trouble(&error);
                    if reason == Trouble::NotAllowed || lost.elapsed() > CHANGE {
                        return Err(reason);
                    }
                }
            }
        }

        for heard in recognizer.news() {
            let (words, is_final) = match heard {
                Heard::Guess(words) => (words, false),
                Heard::Settled(words) => (words, true),
                Heard::End => return Ok(()),
            };
            is_speaking = !is_final;
            tell(SpeechEvent::Segment { words, is_final });
        }
        if stopped.is_some_and(|since| since.elapsed() > LAST_WORDS) {
            return Ok(());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::Win32::Media::Speech::{ISpVoice, SpVoice, SPF_IS_NOT_XML};
    use windows::Win32::System::Com::StructuredStorage::CreateStreamOnHGlobal;

    /// What the usual voice of this PC makes of a text, without a sound.
    fn say(text: &str) -> Result<Vec<i16>> {
        unsafe {
            let bytes = CreateStreamOnHGlobal(Default::default(), true)?;
            let stream: ISpStream = CoCreateInstance(&SpStream, None, CLSCTX_ALL)?;
            stream.SetBaseStream(&bytes, &WAVE, &wave_format(RATE))?;
            let voice: ISpVoice = CoCreateInstance(&SpVoice, None, CLSCTX_ALL)?;
            voice.SetOutput(&stream, false)?;
            voice.Speak(&HSTRING::from(text), SPF_IS_NOT_XML.0 as u32, None)?;
            let mut size = 0;
            bytes.Seek(0, STREAM_SEEK_CUR, Some(&mut size))?;
            bytes.Seek(0, STREAM_SEEK_SET, None)?;
            let mut samples = vec![0i16; size as usize / 2];
            bytes.Read(samples.as_mut_ptr().cast(), size as u32, None).ok()?;
            Ok(samples)
        }
    }

    fn hear(recognizer: &Recognizer, mut until: impl FnMut(&Heard) -> bool) -> Vec<String> {
        let mut settled = Vec::new();
        let began = Instant::now();
        while began.elapsed() < Duration::from_secs(20) {
            unsafe { WaitForMultipleObjects(&[recognizer.changed], false, 100) };
            for heard in recognizer.news() {
                let is_last = until(&heard);
                if let Heard::Settled(words) = heard {
                    settled.push(words);
                }
                if is_last {
                    return settled;
                }
            }
        }
        panic!("Nothing came: {settled:?}");
    }

    /// Only where Windows has both a voice and a recognizer for English.
    #[test]
    fn hears_a_spoken_sentence_and_a_name() {
        let _com = Com::enter();
        let sound = Arc::new(Sound::default());
        let names = ["Hypergravity".to_string()];
        let Ok(recognizer) = Recognizer::open("en-US", &names, sound.clone()) else { return };
        let (Ok(first), Ok(second)) = (say("Go back to the start page."), say("Add a page to Hypergravity.")) else { return };

        // A segment that the caller finished settles without the usual pause.
        sound.add(&first);
        hear(&recognizer, |heard| matches!(heard, Heard::Guess(words) if words.contains("start")));
        sound.hush();
        let settled = hear(&recognizer, |heard| matches!(heard, Heard::Settled(_)));
        assert!(settled[0].contains("start page"), "{settled:?}");

        // The last words come after the microphone closed.
        sound.add(&second);
        sound.end();
        let settled = hear(&recognizer, |heard| matches!(heard, Heard::End));
        assert!(settled.join(" ").contains("Hypergravity"), "{settled:?}");
    }

    #[test]
    fn a_recognizer_that_never_heard_anything_closes() {
        let _com = Com::enter();
        let _ = Recognizer::open("en-US", &[], Arc::new(Sound::default()));
    }

    #[test]
    fn sound_is_read_in_order_until_it_is_over() {
        let sound = Arc::new(Sound::default());
        let stream: IStream = SoundStream(sound.clone()).into();
        let mut into = [0i16; 4];
        let mut read = 0;
        sound.add(&[1, 2]);
        let writer = {
            let sound = sound.clone();
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_millis(20));
                sound.add(&[3, 4, 5]);
                sound.end();
            })
        };
        assert_eq!(unsafe { stream.Read(into.as_mut_ptr().cast(), 8, Some(&mut read)) }, S_OK);
        assert_eq!((into, read), ([1, 2, 3, 4], 8));
        writer.join().unwrap();
        assert_eq!(unsafe { stream.Read(into.as_mut_ptr().cast(), 8, Some(&mut read)) }, S_FALSE);
        assert_eq!((into[0], read), (5, 2));
        let mut place = 0;
        unsafe { stream.Seek(0, STREAM_SEEK_CUR, Some(&mut place)) }.unwrap();
        assert_eq!(place, 10);
        assert!(unsafe { stream.Seek(0, STREAM_SEEK_SET, None) }.is_err());
    }

    #[test]
    fn the_meter_tells_the_loudness_twenty_times_a_second() {
        let mut levels = Vec::new();
        let mut meter = Meter::default();
        for _ in 0..100 {
            meter.hear(&[16_384, -16_384].repeat(80), |rms| levels.push(rms));
        }
        assert_eq!(levels, vec![0.5; 20]);
    }

    #[test]
    fn problems_have_the_reason_the_person_can_act_on() {
        assert_eq!(trouble(&E_ACCESSDENIED.into()), Trouble::NotAllowed);
        assert_eq!(trouble(&ERROR_NOT_FOUND.to_hresult().into()), Trouble::NoMicrophone);
        assert_eq!(trouble(&AUDCLNT_E_DEVICE_INVALIDATED.into()), Trouble::NoMicrophone);
        assert_eq!(trouble(&E_INVALIDARG.into()), Trouble::Unavailable);
    }

    #[test]
    fn languages_have_the_numbers_of_windows() {
        assert_eq!(language_number("en-US"), 0x409);
        assert_eq!(language_number("en"), 9);
        assert_eq!(language_number("pt-BR"), 0x416);
    }
}
