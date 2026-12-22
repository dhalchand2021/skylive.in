//! Opt-in kernel test. The regular file fixture cannot exercise a DMA-BUF's
//! mapping bounds or sync ioctl. No display, portal or GPU is involved.
use std::fs::File;
use std::io::{self, Write};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};

use super::read_dmabuf;

// Linux UAPI: <linux/udmabuf.h>.
#[repr(C)]
struct Create {
    memfd: u32,
    flags: u32,
    offset: u64,
    size: u64,
}

fn export(bytes: &[u8]) -> io::Result<OwnedFd> {
    let device = File::open("/dev/udmabuf")?;
    // SAFETY: the name is NUL-terminated. Both successful calls return a
    // fresh descriptor, transferred to its owner exactly once.
    let fd = unsafe { libc::memfd_create(c"freefall-test".as_ptr(), libc::MFD_CLOEXEC | libc::MFD_ALLOW_SEALING) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    let mut backing = unsafe { File::from_raw_fd(fd) };
    backing.write_all(bytes)?;
    // SAFETY: backing is still open; udmabuf requires this seal.
    if unsafe { libc::fcntl(backing.as_raw_fd(), libc::F_ADD_SEALS, libc::F_SEAL_SHRINK) } < 0 {
        return Err(io::Error::last_os_error());
    }
    let create = Create {
        memfd: backing.as_raw_fd() as u32,
        flags: 1, // UDMABUF_FLAGS_CLOEXEC
        offset: 0,
        size: bytes.len() as u64,
    };
    // SAFETY: both descriptors and the repr(C) argument live through ioctl.
    let dma = unsafe { libc::ioctl(device.as_raw_fd(), libc::_IOW::<Create>(b'u' as u32, 0x42), &create) };
    if dma < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(unsafe { OwnedFd::from_raw_fd(dma) })
}

#[test]
#[ignore = "requires /dev/udmabuf access"]
fn reads_only_the_requested_range_of_a_kernel_dma_buf() {
    // SAFETY: sysconf takes a constant and no pointers.
    let page = usize::try_from(unsafe { libc::sysconf(libc::_SC_PAGESIZE) }).unwrap();
    let size = 2 * page;
    let bytes: Vec<u8> = (0..=250).cycle().take(size).collect();
    let buffer = export(&bytes).expect("export a sealed memfd with /dev/udmabuf");
    let fd = buffer.as_raw_fd();
    assert_eq!(read_dmabuf(fd, page - 3, 7, size).unwrap(), bytes[page - 3..page + 4]);
    assert_eq!(read_dmabuf(fd, page, page, 0).unwrap(), bytes[page..]);
    // An absent or overstated maxsize must not allow a read past the end.
    for max in [0, size + page] {
        assert_eq!(read_dmabuf(fd, page, page + 1, max), None);
    }
    assert_eq!(read_dmabuf(fd, usize::MAX, 2, 0), None);
    assert_eq!(read_dmabuf(fd, size, 0, 0), None);
}
