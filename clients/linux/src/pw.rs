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

type Latest = Arc<Mutex<Option<Arc<RawFrame>>>>;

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

pub struct PipeWireFrames {
    latest: Latest,
    current: Option<Arc<RawFrame>>,
    stop: pw::channel::Sender<()>,
}

impl FrameSource for PipeWireFrames {
    fn refresh(&mut self) {
        self.current = self.latest.lock().ok().and_then(|slot| slot.clone());
    }

    fn current(&self) -> Option<&RawFrame> {
        self.current.as_deref()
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
/// for them. Some compositors report maxsize=1 for a whole frame, so
/// prefer the descriptor's byte length and reject unknown bounds.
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
    if fd < 0 || len == 0 || map_len > isize::MAX as usize {
        return None;
    }
    // DMA-BUF supports SEEK_END. Use the standard library's off_t ABI
    // and leave the borrowed descriptor owned by PipeWire.
    use std::io::{Seek, SeekFrom};
    use std::os::fd::BorrowedFd;
    // SAFETY: PipeWire keeps the buffer alive until process() returns.
    let borrowed = unsafe { BorrowedFd::borrow_raw(fd) };
    let mut file = std::fs::File::from(borrowed.try_clone_to_owned().ok()?);
    let bound = file.seek(SeekFrom::End(0)).unwrap_or(max as u64);
    if map_len as u64 > bound {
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
            spa::utils::Fraction { num: 120, denom: 1 }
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

fn allowed_data_types(linear: bool) -> i32 {
    let shm = (1 << spa::buffer::DataType::MemFd.as_raw()) | (1 << spa::buffer::DataType::MemPtr.as_raw());
    if linear {
        shm | (1 << spa::buffer::DataType::DmaBuf.as_raw())
    } else {
        shm
    }
}

/// Serialize `SPA_PARAM_Buffers` constraints so shared-memory formats require
/// CPU-mappable `MemFd`/`MemPtr` buffers rather than unmapped GPU buffers.
fn buffer_params(linear: bool) -> Option<Vec<u8>> {
    let data_types = allowed_data_types(linear);
    let obj = spa::pod::Object {
        type_: spa::utils::SpaTypes::ObjectParamBuffers.as_raw(),
        id: spa::param::ParamType::Buffers.as_raw(),
        properties: vec![
            spa::pod::Property {
                key: spa::sys::SPA_PARAM_BUFFERS_buffers,
                flags: spa::pod::PropertyFlags::empty(),
                value: spa::pod::Value::Choice(spa::pod::ChoiceValue::Int(spa::utils::Choice(
                    spa::utils::ChoiceFlags::empty(),
                    spa::utils::ChoiceEnum::Range {
                        default: 2,
                        min: 1,
                        max: 16,
                    },
                ))),
            },
            spa::pod::Property {
                key: spa::sys::SPA_PARAM_BUFFERS_blocks,
                flags: spa::pod::PropertyFlags::empty(),
                value: spa::pod::Value::Int(1),
            },
            spa::pod::Property {
                key: spa::sys::SPA_PARAM_BUFFERS_dataType,
                flags: spa::pod::PropertyFlags::empty(),
                value: spa::pod::Value::Choice(spa::pod::ChoiceValue::Int(spa::utils::Choice(
                    spa::utils::ChoiceFlags::empty(),
                    spa::utils::ChoiceEnum::Flags {
                        default: data_types,
                        flags: vec![data_types],
                    },
                ))),
            },
        ],
    };
    spa::pod::serialize::PodSerializer::serialize(std::io::Cursor::new(Vec::new()), &spa::pod::Value::Object(obj))
        .ok()
        .map(|(cursor, _)| cursor.into_inner())
}

struct Negotiated {
    format: Option<PixelFormat>,
    size: [u32; 2],
    /// The format carries the linear modifier, so a DMA-BUF buffer is rows
    /// of pixels. A DMA-BUF under any other format is not read.
    linear: bool,
}

impl Negotiated {
    /// Validate row geometry and extract pixels from mapped SHM bytes.
    fn shm_frame(&self, bytes: &[u8], offset: usize, size: usize, stride: i32, flags: i32) -> Option<RawFrame> {
        let (format, w, h, stride, needed) = self.layout_dims(stride, flags)?;
        if needed > size {
            return None;
        }
        // SPA chunk offsets are relative to the mapped buffer modulo maxsize.
        let start = offset.checked_rem(bytes.len())?;
        let data = bytes.get(start..)?.get(..needed)?;
        Some(RawFrame {
            width: w,
            height: h,
            stride,
            format,
            data: data.to_vec(),
        })
    }

    fn layout_dims(&self, stride: i32, flags: i32) -> Option<(PixelFormat, u32, u32, usize, usize)> {
        let format = self.format?;
        let [w, h] = self.size;
        if flags != 0 || w == 0 || h == 0 {
            return None;
        }
        let row = (w as usize).checked_mul(4)?;
        let stride = if stride == 0 {
            row
        } else {
            usize::try_from(stride).ok()?
        };
        let needed = stride.checked_mul(h as usize - 1)?.checked_add(row)?;
        (stride >= row).then_some((format, w, h, stride, needed))
    }

    fn frame(&self, d: &mut spa::buffer::Data) -> Option<RawFrame> {
        let (offset, size, stride, flags) = {
            let c = d.chunk();
            (c.offset() as usize, c.size() as usize, c.stride(), c.flags().bits())
        };
        if let Some(bytes) = d.data() {
            return self.shm_frame(bytes, offset, size, stride, flags);
        }
        let (format, w, h, stride, needed) = self.layout_dims(stride, flags)?;
        if self.linear && d.type_() == spa::buffer::DataType::DmaBuf {
            let max = d.as_raw().maxsize as usize;
            let data = read_dmabuf(d.fd(), offset, needed, max)?;
            return Some(RawFrame {
                width: w,
                height: h,
                stride,
                format,
                data,
            });
        }
        None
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
                let state_slot = shared.clone();
                let format_slot = shared.clone();
                let listener = stream
                    .add_local_listener_with_user_data(Negotiated {
                        format: None,
                        size: [0, 0],
                        linear: false,
                    })
                    .state_changed(move |_, _, _, new| {
                        use pw::stream::StreamState;
                        // Format negotiation failing ("no more input formats",
                        // public #1495) or disconnecting ends startup at once;
                        // pausing or closing a source clears stale frames.
                        let reason = match new {
                            StreamState::Paused => None,
                            StreamState::Unconnected => Some("pipewire: stream disconnected".into()),
                            StreamState::Error(e) => Some(stream_failed(&e)),
                            _ => return,
                        };
                        if let Ok(mut slot) = state_slot.lock() {
                            *slot = None;
                        }
                        if let Some(msg) = reason {
                            let _ = failed.send(Err(msg));
                        }
                    })
                    .param_changed(move |stream, n, id, param| {
                        if id != spa::param::ParamType::Format.as_raw() {
                            return;
                        }
                        if let Ok(mut slot) = format_slot.lock() {
                            *slot = None;
                        }
                        n.format = None;
                        n.linear = false;
                        let Some(param) = param else { return };
                        let mut info = spa::param::video::VideoInfoRaw::default();
                        if info.parse(param).is_ok() {
                            n.format = layout(info.format());
                            n.size = [info.size().width, info.size().height];
                            n.linear = is_linear(info);
                            if n.format.is_some()
                                && let Some(bytes) = buffer_params(n.linear)
                                && let Some(pod) = Pod::from_bytes(&bytes)
                            {
                                let _ = stream.update_params(&mut [pod]);
                            }
                        }
                    })
                    .process(move |stream, n| {
                        // Always dequeue so PipeWire buffers do not stall before format negotiation.
                        let Some(mut buffer) = stream.dequeue_buffer() else {
                            return;
                        };
                        if n.format.is_none() {
                            return;
                        }
                        let datas = buffer.datas_mut();
                        let Some(d) = datas.first_mut() else { return };
                        let Some(frame) = n.frame(d) else { return };
                        publish_frame(&shared, Arc::new(frame), &first_frame);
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
        let mut frames = PipeWireFrames {
            latest,
            current: None,
            stop,
        };
        wait_for_first_frame(&ready_rx, FIRST_FRAME_TIMEOUT)?;
        frames.refresh();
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
        assert_eq!(read_dmabuf(fd, 10, 20, 1).unwrap(), bytes[10..30]);
        assert_eq!(read_dmabuf(fd, 4096, 4096, 0).unwrap(), bytes[4096..]);
        // Past the buffer's size, empty, or no descriptor: nothing is mapped.
        assert_eq!(read_dmabuf(fd, 4096, 4097, 8192), None);
        assert_eq!(read_dmabuf(fd, 0, 0, 8192), None);
        assert_eq!(read_dmabuf(-1, 0, 4, 8192), None);
        assert_eq!(read_dmabuf(fd, usize::MAX, 2, 0), None);
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn resize_does_not_mix_two_frames_in_one_capture() {
        let frame = |width: u32| RawFrame {
            width,
            height: 1,
            stride: width as usize * 4,
            format: PixelFormat::BGRX,
            data: vec![0; width as usize * 4],
        };
        let initial = Arc::new(frame(4));
        let latest: Latest = Arc::new(Mutex::new(Some(initial.clone())));
        let (stop, _rx) = pw::channel::channel();
        let mut frames = PipeWireFrames {
            latest: latest.clone(),
            current: None,
            stop,
        };
        frames.refresh();
        let bounds = frames.current().unwrap().width;
        *latest.lock().unwrap() = Some(Arc::new(frame(2)));
        let grab = frames.current().unwrap();
        assert_eq!(grab.width, bounds);
        assert!(std::ptr::eq(grab, initial.as_ref()));

        frames.refresh();
        assert_eq!(frames.current().unwrap().width, 2);
        *latest.lock().unwrap() = None;
        frames.refresh();
        assert!(frames.current().is_none());
    }

    #[test]
    fn overlapping_or_corrupted_shm_rows_are_rejected() {
        let n = Negotiated {
            format: Some(PixelFormat::BGRX),
            size: [2, 2],
            linear: false,
        };
        let bytes = [0u8; 16];
        assert!(n.shm_frame(&bytes, 0, 16, 4, 0).is_none());
        assert!(n.shm_frame(&bytes, 0, 16, -8, 0).is_none());
        assert!(n.shm_frame(&bytes, 0, 16, 8, 1).is_none());
        assert!(n.shm_frame(&bytes, 0, 16, 8, 2).is_none());
    }

    #[test]
    fn shm_rows_handle_offset_modulo_and_stride_padding() {
        let n = Negotiated {
            format: Some(PixelFormat::RGBX),
            size: [1, 2],
            linear: false,
        };
        let bytes = [99, 1, 2, 3, 0, 55, 56, 57, 58, 4, 5, 6, 0, 63];
        let f = n.shm_frame(&bytes, 1, 13, 8, 0).unwrap();
        assert_eq!(f.data.len(), 12);
        assert_eq!(n.shm_frame(&bytes, bytes.len() + 1, 12, 8, 0).unwrap().data, f.data);
        assert_eq!(
            crate::pixels::to_rgb(&f.data, f.width, f.height, f.stride, f.format).unwrap(),
            [1, 2, 3, 4, 5, 6]
        );
        assert!(n.shm_frame(&bytes, 1, 11, 8, 0).is_none());
        assert!(n.shm_frame(&bytes[..12], 1, 12, 8, 0).is_none());
        assert!(n.shm_frame(&[], 0, 12, 8, 0).is_none());
        assert_eq!(n.shm_frame(&bytes, 1, 8, 0, 0).unwrap().stride, 4);
    }

    #[test]
    fn buffer_params_request_mappable_single_block_buffers() {
        for linear in [false, true] {
            let bytes = buffer_params(linear).expect("buffer params serialize cleanly");
            let (_, value) = PodDeserializer::deserialize_any_from(&bytes).expect("deserializes");
            let Value::Object(obj) = value else {
                panic!("expected SPA object");
            };
            assert_eq!(obj.type_, spa::utils::SpaTypes::ObjectParamBuffers.as_raw());
            assert_eq!(obj.id, spa::param::ParamType::Buffers.as_raw());
            let expected_types = allowed_data_types(linear);
            assert!(obj.properties.iter().any(|p| {
                p.key == spa::sys::SPA_PARAM_BUFFERS_dataType
                    && matches!(
                        &p.value,
                        Value::Choice(spa::pod::ChoiceValue::Int(spa::utils::Choice(
                            _,
                            spa::utils::ChoiceEnum::Flags { default, .. }
                        ))) if *default == expected_types
                    )
            }));
        }
    }
}
