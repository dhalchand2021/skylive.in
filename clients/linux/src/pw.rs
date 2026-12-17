//! Frames of a portal ScreenCast stream from PipeWire (Linux, `pipewire`
//! feature). The PipeWire loop runs on its own thread and keeps the newest
//! frame; capture takes a copy when it needs one.
//!
//! Two formats are offered, both 32-bit RGB: first the plain one, which
//! compositors answer with shared-memory buffers, then the same with the
//! linear DMA-BUF modifier, for compositors such as niri that only share
//! DMA-BUFs and require a modifier (public #1495). A linear DMA-BUF is mapped
//! read-only and copied; tiled layouts are never offered, since the CPU
//! cannot read them as rows of pixels. If no format matches, the stream's
//! error stops capture at once.
//!
//! Building this feature requires libpipewire-0.3 and clang.

use std::cell::RefCell;
use std::rc::Rc;
use std::sync::{Arc, Mutex, mpsc};

use pipewire as pw;
use pw::properties::properties;
use pw::spa;
use pw::spa::param::video::VideoFormat;
use pw::spa::pod::Pod;

use crate::pixels::PixelFormat;
use crate::portal::{
    FIRST_FRAME_TIMEOUT, Link, RemoteNode, Stream, link_target, publish_frame, stream_failed, wait_for_first_frame,
};
use crate::portal_dbus::{FrameSource, RawFrame};

type Latest = Arc<Mutex<Option<RawFrame>>>;

// Spelled out: the `pw::keys` constants for these sit behind newer
// pipewire-rs version features than this crate enables.
const OBJECT_SERIAL: &str = "object.serial";
const TARGET_OBJECT: &str = "target.object";
/// WirePlumber links a stream whose target is missing to the default
/// source (a camera, for video) unless told not to.
const DONT_FALLBACK: &str = "node.dont-fallback";
const DONT_RECONNECT: &str = "node.dont-reconnect";
/// `DRM_FORMAT_MOD_LINEAR`: rows of pixels, the only DMA-BUF layout read here.
const MOD_LINEAR: i64 = 0;
/// `SPA_VIDEO_FLAG_MODIFIER`: the negotiated format carries a modifier.
/// Spelled out: libspa's constant sits behind a version feature.
const VIDEO_FLAG_MODIFIER: u32 = 1 << 2;
/// Compositors such as COSMIC offer one fixed frame rate (60/1) instead of
/// a range; 360/1 covers fixed-rate and high-refresh monitors while 5/1
/// stays the preferred rate when a range is offered (public #1003, #1977).
const MAX_FRAMERATE: u32 = 360;
/// `SPA_CHUNK_FLAG_CORRUPTED` and `SPA_CHUNK_FLAG_EMPTY` from `spa/buffer/buffer.h`.
const CHUNK_FLAG_CORRUPTED: i32 = 1 << 0;
const CHUNK_FLAG_EMPTY: i32 = 1 << 1;

pub struct PipeWireFrames {
    latest: Latest,
    stop: pw::channel::Sender<()>,
}

impl FrameSource for PipeWireFrames {
    fn latest(&self) -> Option<RawFrame> {
        self.latest.lock().ok()?.clone()
    }
}

impl Drop for PipeWireFrames {
    fn drop(&mut self) {
        let _ = self.stop.send(());
    }
}

fn layout(f: VideoFormat) -> Option<PixelFormat> {
    // Little-endian 32-bit words: BGRx bytes are B, G, R, x.
    match f {
        VideoFormat::BGRx | VideoFormat::BGRA => Some(PixelFormat::BGRX),
        VideoFormat::RGBx | VideoFormat::RGBA => Some(PixelFormat::RGBX),
        _ => None,
    }
}

/// Copies `len` bytes at `offset` out of a DMA-BUF, mapped read-only and
/// bracketed by `DMA_BUF_IOCTL_SYNC` so the GPU's writes are visible.
/// `PW_STREAM_FLAG_MAP_BUFFERS` maps no DMA-BUF, so `Data::data` is `None`
/// for them. `max` is the buffer's size as PipeWire gives it (0: unknown).
/// From public #1496 by pdl-clay.
fn read_dmabuf(fd: i32, offset: usize, len: usize, max: usize) -> Option<Vec<u8>> {
    const PROT_READ: i32 = 1;
    const MAP_SHARED: i32 = 1;
    const MAP_FAILED: *mut std::ffi::c_void = !0usize as *mut std::ffi::c_void;
    const DMA_BUF_IOCTL_SYNC: std::ffi::c_ulong = 0x4008_6200;
    const DMA_BUF_SYNC_READ: u64 = 1 << 0;
    const DMA_BUF_SYNC_END: u64 = 1 << 2;

    #[repr(C)]
    struct DmaBufSync {
        flags: u64,
    }

    unsafe extern "C" {
        fn mmap(
            addr: *mut std::ffi::c_void,
            length: usize,
            prot: i32,
            flags: i32,
            fd: i32,
            offset: i64,
        ) -> *mut std::ffi::c_void;
        fn munmap(addr: *mut std::ffi::c_void, length: usize) -> i32;
        fn ioctl(fd: i32, request: std::ffi::c_ulong, ...) -> i32;
    }

    let map_len = offset.checked_add(len)?;
    if fd < 0 || len == 0 || (max > 0 && map_len > max) {
        return None;
    }
    // SAFETY: fd is the buffer's descriptor, valid while process() runs.
    // The mapping is read-only, at most the buffer's size (the kernel
    // refuses a longer DMA-BUF mapping), and unmapped before returning.
    unsafe {
        let ptr = mmap(std::ptr::null_mut(), map_len, PROT_READ, MAP_SHARED, fd, 0);
        if ptr == MAP_FAILED {
            return None;
        }
        let mut sync = DmaBufSync {
            flags: DMA_BUF_SYNC_READ,
        };
        let _ = ioctl(fd, DMA_BUF_IOCTL_SYNC, &mut sync);
        let bytes = std::slice::from_raw_parts((ptr as *const u8).add(offset), len).to_vec();
        sync.flags = DMA_BUF_SYNC_READ | DMA_BUF_SYNC_END;
        let _ = ioctl(fd, DMA_BUF_IOCTL_SYNC, &mut sync);
        munmap(ptr, map_len);
        Some(bytes)
    }
}

/// One `EnumFormat` pod: 32-bit RGB at any size, and with `linear` the
/// linear DMA-BUF modifier, marked mandatory so only a compositor that
/// shares DMA-BUFs matches it.
fn format_pod(linear: bool) -> Result<Vec<u8>, String> {
    use spa::param::format::{FormatProperties, MediaSubtype, MediaType};
    let mut properties = vec![
        spa::pod::property!(FormatProperties::MediaType, Id, MediaType::Video),
        spa::pod::property!(FormatProperties::MediaSubtype, Id, MediaSubtype::Raw),
        spa::pod::property!(
            FormatProperties::VideoFormat,
            Choice,
            Enum,
            Id,
            VideoFormat::BGRx,
            VideoFormat::BGRx,
            VideoFormat::BGRA,
            VideoFormat::RGBx,
            VideoFormat::RGBA
        ),
        spa::pod::property!(
            FormatProperties::VideoSize,
            Choice,
            Range,
            Rectangle,
            spa::utils::Rectangle {
                width: 1920,
                height: 1080
            },
            spa::utils::Rectangle { width: 1, height: 1 },
            spa::utils::Rectangle {
                width: 8192,
                height: 8192
            }
        ),
        spa::pod::property!(
            FormatProperties::VideoFramerate,
            Choice,
            Range,
            Fraction,
            spa::utils::Fraction { num: 5, denom: 1 },
            spa::utils::Fraction { num: 0, denom: 1 },
            spa::utils::Fraction {
                num: MAX_FRAMERATE,
                denom: 1
            }
        ),
    ];
    if linear {
        properties.push(spa::pod::Property {
            key: FormatProperties::VideoModifier.as_raw(),
            flags: spa::pod::PropertyFlags::MANDATORY,
            value: spa::pod::Value::Long(MOD_LINEAR),
        });
    }
    let obj = spa::pod::Object {
        type_: spa::utils::SpaTypes::ObjectParamFormat.as_raw(),
        id: spa::param::ParamType::EnumFormat.as_raw(),
        properties,
    };
    spa::pod::serialize::PodSerializer::serialize(std::io::Cursor::new(Vec::new()), &spa::pod::Value::Object(obj))
        .map(|v| v.0.into_inner())
        .map_err(|_| "pipewire: format pod".to_string())
}

/// The formats offered, in order of preference: shared memory first, as
/// before #1495, so compositors that offer both keep giving it; then linear
/// DMA-BUF for those that require a modifier.
fn format_pods() -> Result<[Vec<u8>; 2], String> {
    Ok([format_pod(false)?, format_pod(true)?])
}

/// Whether a negotiated format names the linear modifier. A format with no
/// modifier reads as modifier 0 too, so the flag is checked first.
fn is_linear(info: spa::param::video::VideoInfoRaw) -> bool {
    info.flags().bits() & VIDEO_FLAG_MODIFIER != 0 && info.modifier() == MOD_LINEAR as u64
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum FrameDropReason {
    NoFormat,
    InvalidDimensions {
        width: u32,
        height: u32,
    },
    InvalidStride {
        stride: i32,
        min_row: usize,
    },
    CorruptedChunk(i32),
    SizeOverflow,
    ShmOutOfBounds {
        offset: usize,
        size: usize,
        buf_len: usize,
        needed: usize,
    },
    UnsupportedBufferType {
        data_type: u32,
        linear: bool,
    },
    DmaBufReadFailed {
        fd: i32,
        offset: usize,
        needed: usize,
        max: usize,
    },
    MissingDataBlock,
}

impl std::fmt::Display for FrameDropReason {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::NoFormat => write!(f, "no supported video format negotiated yet"),
            Self::InvalidDimensions { width, height } => write!(f, "invalid frame dimensions {width}x{height}"),
            Self::InvalidStride { stride, min_row } => {
                write!(f, "invalid stride {stride} (minimum row bytes {min_row})")
            }
            Self::CorruptedChunk(flags) => write!(f, "corrupted chunk flags ({flags:#x})"),
            Self::SizeOverflow => write!(f, "frame buffer byte size overflow"),
            Self::ShmOutOfBounds {
                offset,
                size,
                buf_len,
                needed,
            } => write!(
                f,
                "SHM chunk out of bounds (offset={offset}, size={size}, mapped={buf_len}, needed={needed})"
            ),
            Self::UnsupportedBufferType { data_type, linear } => write!(
                f,
                "unsupported PipeWire buffer data type {data_type} (linear_dmabuf={linear})"
            ),
            Self::DmaBufReadFailed {
                fd,
                offset,
                needed,
                max,
            } => {
                write!(
                    f,
                    "DMA-BUF read failed (fd={fd}, offset={offset}, needed={needed}, max={max})"
                )
            }
            Self::MissingDataBlock => write!(f, "PipeWire buffer carried no data blocks"),
        }
    }
}

struct Negotiated {
    format: Option<PixelFormat>,
    size: [u32; 2],
    /// The format carries the linear modifier, so a DMA-BUF buffer is rows
    /// of pixels. A DMA-BUF under any other format is not read.
    linear: bool,
    last_drop: Option<FrameDropReason>,
}

impl Negotiated {
    fn new() -> Self {
        Self {
            format: None,
            size: [0, 0],
            linear: false,
            last_drop: None,
        }
    }

    fn validated_layout(
        &self,
        stride: i32,
        chunk_flags: i32,
    ) -> Result<(PixelFormat, u32, u32, usize, usize), FrameDropReason> {
        let format = self.format.ok_or(FrameDropReason::NoFormat)?;
        let [w, h] = self.size;
        if w == 0 || h == 0 {
            return Err(FrameDropReason::InvalidDimensions { width: w, height: h });
        }
        if chunk_flags & (CHUNK_FLAG_CORRUPTED | CHUNK_FLAG_EMPTY) != 0 {
            return Err(FrameDropReason::CorruptedChunk(chunk_flags));
        }
        let row = (w as usize).checked_mul(4).ok_or(FrameDropReason::SizeOverflow)?;
        let stride = if stride == 0 {
            row
        } else if stride < 0 || (stride as usize) < row {
            return Err(FrameDropReason::InvalidStride { stride, min_row: row });
        } else {
            stride as usize
        };
        let needed = stride
            .checked_mul(h as usize - 1)
            .and_then(|n| n.checked_add(row))
            .ok_or(FrameDropReason::SizeOverflow)?;
        Ok((format, w, h, stride, needed))
    }

    fn extract_shm(
        &self,
        bytes: &[u8],
        offset: usize,
        size: usize,
        stride: i32,
        chunk_flags: i32,
    ) -> Result<RawFrame, FrameDropReason> {
        let (format, w, h, stride, needed) = self.validated_layout(stride, chunk_flags)?;
        let end = offset
            .checked_add(needed)
            .filter(|&end| size >= needed && end <= bytes.len())
            .ok_or(FrameDropReason::ShmOutOfBounds {
                offset,
                size,
                buf_len: bytes.len(),
                needed,
            })?;
        Ok(RawFrame {
            width: w,
            height: h,
            stride,
            format,
            data: bytes[offset..end].to_vec(),
        })
    }

    fn extract_dmabuf(
        &self,
        fd: i32,
        offset: usize,
        stride: i32,
        max: usize,
        chunk_flags: i32,
    ) -> Result<RawFrame, FrameDropReason> {
        let (format, w, h, stride, needed) = self.validated_layout(stride, chunk_flags)?;
        if !self.linear {
            return Err(FrameDropReason::UnsupportedBufferType {
                data_type: spa::buffer::DataType::DmaBuf.as_raw(),
                linear: false,
            });
        }
        let data = read_dmabuf(fd, offset, needed, max).ok_or(FrameDropReason::DmaBufReadFailed {
            fd,
            offset,
            needed,
            max,
        })?;
        Ok(RawFrame {
            width: w,
            height: h,
            stride,
            format,
            data,
        })
    }

    fn report_drop(&mut self, reason: FrameDropReason) {
        if self.last_drop != Some(reason) {
            eprintln!("pipewire: dropped frame: {reason}");
            self.last_drop = Some(reason);
        }
    }
}

impl PipeWireFrames {
    pub fn start(fd: zbus::zvariant::OwnedFd, portal_stream: &Stream) -> Result<PipeWireFrames, String> {
        let portal_stream = portal_stream.clone();
        let fd: std::os::fd::OwnedFd = fd.into();
        let latest: Latest = Arc::new(Mutex::new(None));
        let (stop, stop_rx) = pw::channel::channel::<()>();
        let (ready_tx, ready_rx) = mpsc::channel();
        let shared = latest.clone();
        std::thread::Builder::new()
            .name("freefall-pipewire".into())
            .spawn(move || {
                let fail = |tx: &mpsc::Sender<Result<(), String>>, e: pw::Error| {
                    let _ = tx.send(Err(format!("pipewire: {e}")));
                };
                pw::init();
                let mainloop = match pw::main_loop::MainLoopRc::new(None) {
                    Ok(m) => m,
                    Err(e) => return fail(&ready_tx, e),
                };
                let context = match pw::context::ContextRc::new(&mainloop, None) {
                    Ok(c) => c,
                    Err(e) => return fail(&ready_tx, e),
                };
                let core = match context.connect_fd_rc(fd, None) {
                    Ok(c) => c,
                    Err(e) => return fail(&ready_tx, e),
                };
                // Stop works from here on, the registry roundtrip included.
                let quit = mainloop.clone();
                let _stop = stop_rx.attach(mainloop.loop_(), move |_| quit.quit());
                let link = match remote_nodes(&mainloop, &core) {
                    Ok(Some(remote)) => link_target(&portal_stream, &remote),
                    Ok(None) => return,
                    Err(e) => Err(format!("pipewire: {e}")),
                };
                let link = match link {
                    Ok(l) => l,
                    Err(e) => {
                        let _ = ready_tx.send(Err(e));
                        return;
                    }
                };
                let mut props = properties! {
                    *pw::keys::MEDIA_TYPE => "Video",
                    *pw::keys::MEDIA_CATEGORY => "Capture",
                    *pw::keys::MEDIA_ROLE => "Screen",
                    DONT_FALLBACK => "true",
                    DONT_RECONNECT => "true",
                };
                let target = match link {
                    Link::Serial(serial) => {
                        props.insert(TARGET_OBJECT, serial.to_string());
                        None
                    }
                    Link::Node(node) => Some(node),
                };
                let stream = match pw::stream::StreamBox::new(&core, "freefall-capture", props) {
                    Ok(s) => s,
                    Err(e) => return fail(&ready_tx, e),
                };
                let first_frame = ready_tx.clone();
                let failed = ready_tx.clone();
                let listener = stream
                    .add_local_listener_with_user_data(Negotiated::new())
                    .state_changed(move |_, _, _, new| {
                        // Format negotiation failing ("no more input formats" /
                        // "no more output formats", public #1495, #1977) ends
                        // here; no frame would ever come.
                        if let pw::stream::StreamState::Error(e) = new {
                            let _ = failed.send(Err(stream_failed(&e)));
                        }
                    })
                    .param_changed(|_, n, id, param| {
                        if id != spa::param::ParamType::Format.as_raw() {
                            return;
                        }
                        n.format = None;
                        n.size = [0, 0];
                        n.linear = false;
                        n.last_drop = None;
                        let Some(param) = param else { return };
                        let mut info = spa::param::video::VideoInfoRaw::default();
                        if info.parse(param).is_ok() {
                            let raw_fmt = info.format();
                            n.format = layout(raw_fmt);
                            n.size = [info.size().width, info.size().height];
                            n.linear = is_linear(info);
                            let has_modifier = info.flags().bits() & VIDEO_FLAG_MODIFIER != 0;
                            if n.format.is_none() {
                                eprintln!("pipewire: unsupported negotiated video format: {raw_fmt:?}");
                            }
                            if has_modifier && !n.linear {
                                eprintln!(
                                    "pipewire: unsupported DMA-BUF modifier {:#x} (only linear 0 is supported)",
                                    info.modifier()
                                );
                            }
                        }
                    })
                    .process(move |stream, n| {
                        // Dequeue before checking negotiated format so buffers do not stall before param_changed.
                        let Some(mut buffer) = stream.dequeue_buffer() else {
                            return;
                        };
                        let datas = buffer.datas_mut();
                        let Some(d) = datas.first_mut() else {
                            n.report_drop(FrameDropReason::MissingDataBlock);
                            return;
                        };
                        let data_type = d.type_();
                        let fd = d.fd();
                        let max = d.as_raw().maxsize as usize;
                        let (offset, size, stride, chunk_flags) = {
                            let c = d.chunk();
                            (c.offset() as usize, c.size() as usize, c.stride(), c.flags().bits())
                        };
                        let result = if let Some(bytes) = d.data() {
                            n.extract_shm(bytes, offset, size, stride, chunk_flags)
                        } else if data_type == spa::buffer::DataType::DmaBuf {
                            n.extract_dmabuf(fd, offset, stride, max, chunk_flags)
                        } else {
                            Err(FrameDropReason::UnsupportedBufferType {
                                data_type: data_type.as_raw(),
                                linear: n.linear,
                            })
                        };
                        match result {
                            Ok(frame) => {
                                n.last_drop = None;
                                publish_frame(&shared, frame, &first_frame);
                            }
                            Err(reason) => n.report_drop(reason),
                        }
                    })
                    .register();
                let _listener = match listener {
                    Ok(l) => l,
                    Err(e) => return fail(&ready_tx, e),
                };
                let pods = match format_pods() {
                    Ok(p) => p,
                    Err(e) => {
                        let _ = ready_tx.send(Err(e));
                        return;
                    }
                };
                let (Some(plain), Some(linear)) = (Pod::from_bytes(&pods[0]), Pod::from_bytes(&pods[1])) else {
                    let _ = ready_tx.send(Err("pipewire: format pod".into()));
                    return;
                };
                let mut params = [plain, linear];
                if let Err(e) = stream.connect(
                    spa::utils::Direction::Input,
                    target,
                    pw::stream::StreamFlags::AUTOCONNECT | pw::stream::StreamFlags::MAP_BUFFERS,
                    &mut params,
                ) {
                    return fail(&ready_tx, e);
                }
                mainloop.run();
            })
            .map_err(|e| format!("pipewire thread: {e}"))?;
        // Construct before waiting so Drop also stops the loop on timeout.
        let frames = PipeWireFrames { latest, stop };
        wait_for_first_frame(&ready_rx, FIRST_FRAME_TIMEOUT)?;
        Ok(frames)
    }
}

/// The nodes the portal's PipeWire remote lists, after one core roundtrip.
/// `None` when the loop was stopped first.
fn remote_nodes(
    mainloop: &pw::main_loop::MainLoopRc,
    core: &pw::core::CoreRc,
) -> Result<Option<Vec<RemoteNode>>, pw::Error> {
    let registry = core.get_registry_rc()?;
    let nodes = Rc::new(RefCell::new(Vec::new()));
    let seen = nodes.clone();
    let _registry_listener = registry
        .add_listener_local()
        .global(move |g| {
            if g.type_ == pw::types::ObjectType::Node {
                let serial = g.props.and_then(|p| p.get(OBJECT_SERIAL)).and_then(|s| s.parse().ok());
                seen.borrow_mut().push(RemoteNode { id: g.id, serial });
            }
        })
        .register();
    let done = Rc::new(RefCell::new(false));
    let pending = core.sync(0)?;
    let (flag, quit) = (done.clone(), mainloop.clone());
    let _core_listener = core
        .add_listener_local()
        .done(move |id, seq| {
            if id == pw::core::PW_ID_CORE && seq == pending {
                *flag.borrow_mut() = true;
                quit.quit();
            }
        })
        .register();
    mainloop.run();
    if !*done.borrow() {
        return Ok(None);
    }
    Ok(Some(nodes.take()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use spa::param::format::FormatProperties;
    use spa::pod::deserialize::PodDeserializer;
    use spa::pod::{Property, PropertyFlags, Value};

    fn properties(bytes: &[u8]) -> (u32, Vec<Property>) {
        let (_, value) = PodDeserializer::deserialize_from::<Value>(bytes).expect("pod parses");
        let Value::Object(obj) = value else {
            panic!("not an object: {value:?}")
        };
        assert_eq!(obj.type_, spa::utils::SpaTypes::ObjectParamFormat.as_raw());
        (obj.id, obj.properties)
    }

    fn find(props: &[Property], key: FormatProperties) -> Option<&Property> {
        props.iter().find(|p| p.key == key.as_raw())
    }

    #[test]
    fn the_plain_format_is_offered_first_and_linear_dma_buf_second() {
        // public #1495: niri marks Video:modifier mandatory, so an offer
        // without one never links. Both offers keep the same RGB layouts.
        let [plain, linear] = format_pods().unwrap();
        for bytes in [&plain, &linear] {
            let (id, props) = properties(bytes);
            assert_eq!(id, spa::param::ParamType::EnumFormat.as_raw());
            let Some(Property {
                value: Value::Choice(spa::pod::ChoiceValue::Id(choice)),
                ..
            }) = find(&props, FormatProperties::VideoFormat)
            else {
                panic!("no VideoFormat choice: {props:?}")
            };
            let spa::utils::ChoiceEnum::Enum { alternatives, .. } = &choice.1 else {
                panic!("VideoFormat is not an enum: {choice:?}")
            };
            let formats: Vec<_> = alternatives.iter().map(|id| VideoFormat::from_raw(id.0)).collect();
            assert_eq!(
                formats,
                [
                    VideoFormat::BGRx,
                    VideoFormat::BGRA,
                    VideoFormat::RGBx,
                    VideoFormat::RGBA
                ]
            );
            for f in formats {
                assert!(layout(f).is_some(), "{f:?} offered but not readable");
            }
        }
        let (_, plain) = properties(&plain);
        assert!(find(&plain, FormatProperties::VideoModifier).is_none());

        let (_, linear) = properties(&linear);
        let modifier = find(&linear, FormatProperties::VideoModifier).expect("modifier offered");
        // Linear only: a tiled or implicit layout would be read as garbage.
        assert_eq!(modifier.value, Value::Long(MOD_LINEAR));
        assert!(modifier.flags.contains(PropertyFlags::MANDATORY));

        // COSMIC offers a fixed 60/1 framerate; both pods must cover 60/1 while keeping 5/1 preferred.
        for bytes in [&plain, &linear] {
            let Property {
                value: Value::Choice(spa::pod::ChoiceValue::Fraction(choice)),
                ..
            } = find(bytes, FormatProperties::VideoFramerate).expect("VideoFramerate offered")
            else {
                panic!("VideoFramerate is not a Fraction choice");
            };
            let spa::utils::ChoiceEnum::Range { default, min, max } = choice.1 else {
                panic!("VideoFramerate is not a Range: {:?}", choice.1);
            };
            assert_eq!(default, spa::utils::Fraction { num: 5, denom: 1 });
            assert_eq!(min, spa::utils::Fraction { num: 0, denom: 1 });
            assert_eq!(
                max,
                spa::utils::Fraction {
                    num: MAX_FRAMERATE,
                    denom: 1
                }
            );
            assert!(max.num >= 60);
        }
    }

    fn negotiated(modifier: Option<i64>) -> spa::param::video::VideoInfoRaw {
        use spa::param::format::{MediaSubtype, MediaType};
        let mut properties = vec![
            spa::pod::property!(FormatProperties::MediaType, Id, MediaType::Video),
            spa::pod::property!(FormatProperties::MediaSubtype, Id, MediaSubtype::Raw),
            spa::pod::property!(FormatProperties::VideoFormat, Id, VideoFormat::BGRx),
            spa::pod::property!(
                FormatProperties::VideoSize,
                Rectangle,
                spa::utils::Rectangle {
                    width: 640,
                    height: 480
                }
            ),
        ];
        if let Some(m) = modifier {
            properties.push(Property::new(FormatProperties::VideoModifier.as_raw(), Value::Long(m)));
        }
        let obj = spa::pod::Object {
            type_: spa::utils::SpaTypes::ObjectParamFormat.as_raw(),
            id: spa::param::ParamType::Format.as_raw(),
            properties,
        };
        let bytes =
            spa::pod::serialize::PodSerializer::serialize(std::io::Cursor::new(Vec::new()), &Value::Object(obj))
                .unwrap()
                .0
                .into_inner();
        let mut info = spa::param::video::VideoInfoRaw::default();
        info.parse(Pod::from_bytes(&bytes).unwrap()).unwrap();
        assert_eq!(info.size().width, 640);
        info
    }

    #[test]
    fn only_a_linear_modifier_lets_a_dma_buf_be_read() {
        assert!(is_linear(negotiated(Some(MOD_LINEAR))));
        // No modifier (shared memory, or an implicit DMA-BUF layout).
        assert!(!is_linear(negotiated(None)));
        // DRM_FORMAT_MOD_INVALID and a tiled modifier (I915_FORMAT_MOD_X_TILED).
        assert!(!is_linear(negotiated(Some(0x00ff_ffff_ffff_ffff))));
        assert!(!is_linear(negotiated(Some(0x0100_0000_0000_0001))));
    }

    #[test]
    fn a_mapped_buffer_copies_only_the_asked_bytes() {
        // A plain file maps like a DMA-BUF; the sync ioctl fails on it and
        // is ignored, as on a buffer that needs no sync.
        use std::io::Write;
        use std::os::fd::AsRawFd;
        let path = std::env::temp_dir().join(format!("freefall-dmabuf-{}", std::process::id()));
        let mut file = std::fs::File::create(&path).unwrap();
        let bytes: Vec<u8> = (0..=255).cycle().take(8192).collect();
        file.write_all(&bytes).unwrap();
        let file = std::fs::File::open(&path).unwrap();
        let fd = file.as_raw_fd();
        assert_eq!(read_dmabuf(fd, 10, 20, 8192).unwrap(), bytes[10..30]);
        assert_eq!(read_dmabuf(fd, 4096, 4096, 0).unwrap(), bytes[4096..]);
        // Past the buffer's size, empty, or no descriptor: nothing is mapped.
        assert_eq!(read_dmabuf(fd, 4096, 4097, 8192), None);
        assert_eq!(read_dmabuf(fd, 0, 0, 8192), None);
        assert_eq!(read_dmabuf(-1, 0, 4, 8192), None);
        assert_eq!(read_dmabuf(fd, usize::MAX, 2, 0), None);
        // Non-mappable fd (char device /dev/null) triggers MAP_FAILED -> None.
        let dev_null = std::fs::File::open("/dev/null").unwrap();
        assert_eq!(read_dmabuf(dev_null.as_raw_fd(), 0, 4096, 0), None);
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn supported_shm_formats_decode_with_and_without_padding() {
        let state = Negotiated {
            format: Some(PixelFormat::BGRX),
            size: [2, 2],
            linear: false,
            last_drop: None,
        };
        // 2x2 BGRx with stride 12 (8 pixel bytes + 4 padding bytes per row).
        let buf = [
            10, 20, 30, 255, 40, 50, 60, 255, 99, 99, 99, 99, // row 0
            70, 80, 90, 255, 100, 110, 120, 255, // row 1 (last row needs no trailing padding)
        ];
        let frame = state.extract_shm(&buf, 0, buf.len(), 12, 0).unwrap();
        assert_eq!(frame.width, 2);
        assert_eq!(frame.height, 2);
        assert_eq!(frame.stride, 12);
        assert_eq!(
            crate::pixels::to_rgb(&frame.data, frame.width, frame.height, frame.stride, frame.format).unwrap(),
            [30, 20, 10, 60, 50, 40, 90, 80, 70, 120, 110, 100]
        );

        // stride=0 uses packed width * 4.
        let rgbx = Negotiated {
            format: Some(PixelFormat::RGBX),
            size: [1, 2],
            ..Negotiated::new()
        };
        let packed = [1, 2, 3, 255, 4, 5, 6, 255];
        let f2 = rgbx.extract_shm(&packed, 0, packed.len(), 0, 0).unwrap();
        assert_eq!(f2.stride, 4);
        assert_eq!(
            crate::pixels::to_rgb(&f2.data, f2.width, f2.height, f2.stride, f2.format).unwrap(),
            [1, 2, 3, 4, 5, 6]
        );
    }

    #[test]
    fn linear_dmabuf_reads_and_non_linear_is_rejected() {
        use std::io::Write;
        use std::os::fd::AsRawFd;
        let path = std::env::temp_dir().join(format!("freefall-dmabuf-frame-{}", std::process::id()));
        let mut file = std::fs::File::create(&path).unwrap();
        let bytes: Vec<u8> = (0..32u8).collect();
        file.write_all(&bytes).unwrap();
        let file = std::fs::File::open(&path).unwrap();
        let fd = file.as_raw_fd();

        // Linear DMA-BUF is mapped and copied cleanly.
        let linear = Negotiated {
            format: Some(PixelFormat::BGRX),
            size: [2, 2],
            linear: true,
            last_drop: None,
        };
        let frame = linear.extract_dmabuf(fd, 4, 8, bytes.len(), 0).unwrap();
        assert_eq!(frame.data, bytes[4..20]);

        // Non-linear DMA-BUF is refused so tiled memory is never misinterpreted.
        let non_linear = Negotiated {
            linear: false,
            ..linear
        };
        assert!(matches!(
            non_linear.extract_dmabuf(fd, 0, 8, bytes.len(), 0),
            Err(FrameDropReason::UnsupportedBufferType { linear: false, .. })
        ));
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn invalid_frames_report_explicit_drop_reasons() {
        use std::os::fd::AsRawFd;
        let ok = Negotiated {
            format: Some(PixelFormat::BGRX),
            size: [2, 2],
            linear: true,
            last_drop: None,
        };
        let buf = [0u8; 16];

        // Unknown format / no format negotiated yet.
        assert_eq!(layout(VideoFormat::NV12), None);
        let no_fmt = Negotiated::new();
        assert_eq!(
            no_fmt.extract_shm(&buf, 0, 16, 8, 0).unwrap_err(),
            FrameDropReason::NoFormat
        );

        // Invalid dimensions.
        for size in [[0, 10], [10, 0], [0, 0]] {
            let bad = Negotiated { size, ..ok };
            assert!(matches!(
                bad.extract_shm(&buf, 0, 16, 8, 0),
                Err(FrameDropReason::InvalidDimensions { .. })
            ));
        }

        // Corrupted or empty chunk flags.
        assert_eq!(
            ok.extract_shm(&buf, 0, 16, 8, CHUNK_FLAG_CORRUPTED).unwrap_err(),
            FrameDropReason::CorruptedChunk(CHUNK_FLAG_CORRUPTED)
        );
        assert_eq!(
            ok.extract_shm(&buf, 0, 16, 8, CHUNK_FLAG_EMPTY).unwrap_err(),
            FrameDropReason::CorruptedChunk(CHUNK_FLAG_EMPTY)
        );

        // Invalid stride (too small or negative).
        assert_eq!(
            ok.extract_shm(&buf, 0, 16, 4, 0).unwrap_err(),
            FrameDropReason::InvalidStride { stride: 4, min_row: 8 }
        );
        assert_eq!(
            ok.extract_shm(&buf, 0, 16, -8, 0).unwrap_err(),
            FrameDropReason::InvalidStride { stride: -8, min_row: 8 }
        );

        // Offset / chunk size out of bounds or overflowing.
        for (offset, size) in [(16, 16), (1, 16), (0, 15), (usize::MAX, 16)] {
            assert!(matches!(
                ok.extract_shm(&buf, offset, size, 8, 0),
                Err(FrameDropReason::ShmOutOfBounds { .. })
            ));
        }

        // Mapping failure on DMA-BUF.
        let dev_null = std::fs::File::open("/dev/null").unwrap();
        assert!(matches!(
            ok.extract_dmabuf(dev_null.as_raw_fd(), 0, 8, 0, 0),
            Err(FrameDropReason::DmaBufReadFailed { .. })
        ));
    }
}
