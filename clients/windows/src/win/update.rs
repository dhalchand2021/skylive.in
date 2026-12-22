//! The Windows side of the built-in updater: the brain's updater command in
//! the background (`freefall update check|download --json`), the
//! Authenticode signature of an MSI and of the running app, the installed
//! product's cached MSI (Windows Installer's registry) and the install
//! helper: a PowerShell script that waits for this app to quit, runs
//! msiexec (elevated through UAC when the app is not an administrator),
//! removes what the update left behind and starts the installed app again.

use std::cell::RefCell;
use std::io::Read;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use windows::Win32::Foundation::WIN32_ERROR;
use windows::Win32::System::Registry::{
    HKEY, HKEY_LOCAL_MACHINE, KEY_READ, REG_SZ, REG_VALUE_TYPE, RegCloseKey, RegEnumKeyExW, RegOpenKeyExW,
    RegQueryValueExW,
};
use windows::core::PCWSTR;

use crate::update::Signature;

const CREATE_NO_WINDOW_FLAG: u32 = 0x0800_0000;
const CHECK_TIMEOUT: Duration = Duration::from_secs(60);
const DOWNLOAD_TIMEOUT: Duration = Duration::from_secs(30 * 60);
/// A signature check that takes longer is treated as one that does not verify.
const TRUST_TIMEOUT: Duration = Duration::from_secs(60);

// ------------------------------------------------------------ brain command

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Job {
    Check,
    Download,
}

/// A finished updater command: its stdout (the one JSON line), the last
/// progress line it printed on stderr and whether it ran past its time limit.
pub struct Finished {
    pub job: Job,
    pub output: String,
    pub progress: Option<(u64, u64)>,
    pub timed_out: bool,
}

struct Running {
    job: Job,
    stdout: Arc<Mutex<Vec<u8>>>,
    child: Arc<Mutex<Option<Child>>>,
    cancelled: Arc<AtomicBool>,
    /// Set by the reader thread after the pipes end: only then is the whole
    /// answer in `stdout` (the child may exit before a pipe is drained).
    done: Arc<AtomicBool>,
    progress: Arc<Mutex<Option<(u64, u64)>>>,
    started: Instant,
}

thread_local! {
    static RUNNING: RefCell<Option<Running>> = const { RefCell::new(None) };
}

/// True while an updater command is running.
pub fn running() -> bool {
    RUNNING.with(|r| r.borrow().is_some())
}

/// Start one updater command in the background. False when another command
/// is still running. A program that cannot start reports empty output on
/// the next poll (the check fails with the unreadable answer).
pub fn start(job: Job, program: &Path, args: &[String]) -> bool {
    if running() {
        return false;
    }
    let stdout = Arc::new(Mutex::new(Vec::new()));
    let child_slot: Arc<Mutex<Option<Child>>> = Arc::new(Mutex::new(None));
    let cancelled = Arc::new(AtomicBool::new(false));
    let done = Arc::new(AtomicBool::new(false));
    let progress: Arc<Mutex<Option<(u64, u64)>>> = Arc::new(Mutex::new(None));
    let mut command = Command::new(program);
    command
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .creation_flags(CREATE_NO_WINDOW_FLAG);
    match command.spawn() {
        Ok(mut child) => {
            let out_pipe = child.stdout.take();
            let err_pipe = child.stderr.take();
            if let Ok(mut slot) = child_slot.lock() {
                *slot = Some(child);
            }
            let out_t = Arc::clone(&stdout);
            let child_t = Arc::clone(&child_slot);
            let cancelled_t = Arc::clone(&cancelled);
            let done_t = Arc::clone(&done);
            let progress_t = Arc::clone(&progress);
            let spawned = thread::Builder::new().name("freefall-update".into()).spawn(move || {
                // Drain stdout on its own thread so the progress pipe is
                // never blocked by a full stdout pipe.
                let reader = out_pipe.map(|mut pipe| {
                    thread::spawn(move || {
                        let mut buf = vec![0u8; 8192];
                        loop {
                            match pipe.read(&mut buf) {
                                Ok(0) | Err(_) => break,
                                Ok(n) => {
                                    if let Ok(mut out) = out_t.lock() {
                                        out.extend_from_slice(&buf[..n]);
                                    }
                                }
                            }
                        }
                    })
                });
                if let Some(mut pipe) = err_pipe {
                    let mut pending = String::new();
                    let mut buf = vec![0u8; 8192];
                    loop {
                        match pipe.read(&mut buf) {
                            Ok(0) | Err(_) => break,
                            Ok(n) => {
                                pending.push_str(&String::from_utf8_lossy(&buf[..n]));
                                while let Some(i) = pending.find('\n') {
                                    let line: String = pending.drain(..=i).collect();
                                    if let Some(p) = crate::update::progress(&line)
                                        && let Ok(mut slot) = progress_t.lock()
                                    {
                                        *slot = Some(p);
                                    }
                                }
                            }
                        }
                    }
                }
                if let Some(r) = reader {
                    let _ = r.join();
                }
                if !cancelled_t.load(Ordering::SeqCst)
                    && let Ok(mut slot) = child_t.lock()
                    && let Some(child) = slot.as_mut()
                {
                    let _ = child.wait();
                }
                done_t.store(true, Ordering::SeqCst);
            });
            if spawned.is_err() {
                done.store(true, Ordering::SeqCst);
                if let Ok(mut slot) = child_slot.lock()
                    && let Some(child) = slot.as_mut()
                {
                    let _ = child.kill();
                }
            }
        }
        Err(_) => done.store(true, Ordering::SeqCst),
    }
    RUNNING.with(|r| {
        *r.borrow_mut() = Some(Running {
            job,
            stdout,
            child: child_slot,
            cancelled,
            done,
            progress,
            started: Instant::now(),
        });
    });
    true
}

/// The last download progress line so far (for the menu's percent).
pub fn peek_progress() -> Option<(u64, u64)> {
    RUNNING.with(|r| {
        r.borrow()
            .as_ref()
            .and_then(|running| running.progress.lock().ok().and_then(|p| *p))
    })
}

/// The command's answer once it finished, or None while it still runs. A
/// command past its time limit is stopped and its partial output returned.
pub fn poll() -> Option<Finished> {
    RUNNING.with(|r| {
        let mut slot = r.borrow_mut();
        let running = slot.as_ref()?;
        let done = running.done.load(Ordering::SeqCst);
        let limit = if running.job == Job::Download {
            DOWNLOAD_TIMEOUT
        } else {
            CHECK_TIMEOUT
        };
        let timed_out = running.started.elapsed() > limit;
        if !done && !timed_out {
            return None;
        }
        if timed_out {
            running.cancelled.store(true, Ordering::SeqCst);
            if let Ok(mut c) = running.child.lock()
                && let Some(child) = c.as_mut()
            {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
        let output = running
            .stdout
            .lock()
            .map(|b| String::from_utf8_lossy(&b).into_owned())
            .unwrap_or_default();
        let progress = running.progress.lock().ok().and_then(|p| *p);
        let job = running.job;
        *slot = None;
        Some(Finished {
            job,
            output,
            progress,
            timed_out,
        })
    })
}

/// Stop a running updater command (the app is quitting or installing).
pub fn cancel() {
    RUNNING.with(|r| {
        if let Some(running) = r.borrow_mut().take() {
            running.cancelled.store(true, Ordering::SeqCst);
            if let Ok(mut c) = running.child.lock()
                && let Some(child) = c.as_mut()
            {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    });
}

// ------------------------------------------------------------- Authenticode

/// Windows PowerShell 5.1 with a module path of its own. A PowerShell 7
/// window puts its own modules first in PSModulePath; 5.1 then tries to
/// load PowerShell 7's Microsoft.PowerShell.Security (which holds the
/// Get-AuthenticodeSignature the updater needs), cannot, and the cmdlet is
/// not found. Without the variable, 5.1 builds its own default path.
fn windows_powershell(program: &str) -> Command {
    let mut cmd = Command::new(program);
    cmd.env_remove("PSModulePath");
    cmd
}

fn run_powershell(command: &str) -> Option<String> {
    let mut child = windows_powershell("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            command,
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW_FLAG)
        .spawn()
        .ok()?;
    let deadline = Instant::now() + TRUST_TIMEOUT;
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(50)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    }
    let mut out = String::new();
    child.stdout.take()?.read_to_string(&mut out).ok()?;
    Some(out)
}

/// Authenticode: PowerShell's Get-AuthenticodeSignature (the same
/// WinVerifyTrust check Windows runs before it opens an installer). "Valid"
/// is a signature that verifies against a trusted chain; "NotSigned" is no
/// signature at all; anything else (a hash mismatch, an untrusted chain) is
/// a signature that does not verify. The signer certificate's simple name
/// (its CN) is the publisher.
pub fn signature_of(path: &Path) -> Signature {
    let p = path.display().to_string().replace('\'', "''");
    let script = format!(
        "$s = Get-AuthenticodeSignature -LiteralPath '{p}'; \
         [Console]::Out.WriteLine([string]$s.Status); \
         if ($s.SignerCertificate) {{ [Console]::Out.WriteLine($s.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false)) }}"
    );
    let Some(out) = run_powershell(&script) else {
        // No answer from the checker: nothing was proved, so it does not verify.
        return Signature::Signed {
            valid: false,
            publisher: None,
        };
    };
    let mut lines = out.lines().map(str::trim).filter(|l| !l.is_empty());
    let status = lines.next().unwrap_or("");
    let publisher = lines.next().filter(|p| !p.is_empty()).map(str::to_string);
    match status {
        "Valid" => Signature::Signed { valid: true, publisher },
        "NotSigned" => Signature::Unsigned,
        _ => Signature::Signed {
            valid: false,
            publisher,
        },
    }
}

// ------------------------------------------------- installed product (MSI)

/// The installed Freefall product as Windows Installer keeps it: its
/// version and the cached MSI of the installed package (the rollback goes
/// back to that package and the uninstall removes that product).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Installed {
    pub local_package: PathBuf,
    pub version: String,
}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

fn reg_string(key: HKEY, name: &str) -> Option<String> {
    let name_w = wide(name);
    let mut kind = REG_VALUE_TYPE::default();
    let mut size = 0u32;
    let rc = unsafe {
        RegQueryValueExW(
            key,
            PCWSTR(name_w.as_ptr()),
            None,
            Some(&mut kind),
            None,
            Some(&mut size),
        )
    };
    if rc != WIN32_ERROR(0) || size == 0 || kind != REG_SZ {
        return None;
    }
    let mut buf = vec![0u16; (size as usize) / 2 + 2];
    let mut len = (buf.len() * 2) as u32;
    let rc = unsafe {
        RegQueryValueExW(
            key,
            PCWSTR(name_w.as_ptr()),
            None,
            Some(&mut kind),
            Some(buf.as_mut_ptr() as *mut u8),
            Some(&mut len),
        )
    };
    if rc != WIN32_ERROR(0) {
        return None;
    }
    let count = (len as usize / 2).min(buf.len());
    let end = buf[..count].iter().position(|&c| c == 0).unwrap_or(count);
    Some(String::from_utf16_lossy(&buf[..end]))
}

/// The Freefall product Windows Installer has installed (per machine), read
/// from its own registry: `InstallProperties` under `Installer\UserData`
/// names DisplayName, DisplayVersion and the cached LocalPackage.
pub fn installed_product() -> Option<Installed> {
    let path = wide(r"SOFTWARE\Microsoft\Windows\CurrentVersion\Installer\UserData\S-1-5-18\Products");
    let mut products = HKEY::default();
    let rc = unsafe { RegOpenKeyExW(HKEY_LOCAL_MACHINE, PCWSTR(path.as_ptr()), None, KEY_READ, &mut products) };
    if rc != WIN32_ERROR(0) {
        return None;
    }
    let mut found = None;
    let mut index = 0u32;
    loop {
        let mut name = [0u16; 256];
        let mut len = name.len() as u32;
        let rc = unsafe {
            RegEnumKeyExW(
                products,
                index,
                Some(windows::core::PWSTR(name.as_mut_ptr())),
                &mut len,
                None,
                None,
                None,
                None,
            )
        };
        index += 1;
        if rc != WIN32_ERROR(0) {
            break;
        }
        let sub = format!("{}\\InstallProperties", String::from_utf16_lossy(&name[..len as usize]));
        let sub_w = wide(&sub);
        let mut props = HKEY::default();
        let rc = unsafe { RegOpenKeyExW(products, PCWSTR(sub_w.as_ptr()), None, KEY_READ, &mut props) };
        if rc != WIN32_ERROR(0) {
            continue;
        }
        let display = reg_string(props, "DisplayName");
        if display.as_deref() == Some("Freefall") {
            let package = reg_string(props, "LocalPackage");
            let version = reg_string(props, "DisplayVersion");
            unsafe {
                let _ = RegCloseKey(props);
            }
            if let (Some(package), Some(version)) = (package, version) {
                found = Some(Installed {
                    local_package: PathBuf::from(package),
                    version,
                });
                break;
            }
        } else {
            unsafe {
                let _ = RegCloseKey(props);
            }
        }
    }
    unsafe {
        let _ = RegCloseKey(products);
    }
    found
}

/// The installed Freefall product's code (the Uninstall key's name, e.g.
/// "{8CE23E8A-...}"): what `msiexec /x` takes to remove the newer product.
pub fn installed_product_code() -> Option<String> {
    let path = wide(r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall");
    let mut root = HKEY::default();
    let rc = unsafe { RegOpenKeyExW(HKEY_LOCAL_MACHINE, PCWSTR(path.as_ptr()), None, KEY_READ, &mut root) };
    if rc != WIN32_ERROR(0) {
        return None;
    }
    let mut found = None;
    let mut index = 0u32;
    loop {
        let mut name = [0u16; 256];
        let mut len = name.len() as u32;
        let rc = unsafe {
            RegEnumKeyExW(
                root,
                index,
                Some(windows::core::PWSTR(name.as_mut_ptr())),
                &mut len,
                None,
                None,
                None,
                None,
            )
        };
        index += 1;
        if rc != WIN32_ERROR(0) {
            break;
        }
        let sub = String::from_utf16_lossy(&name[..len as usize]);
        let sub_w = wide(&sub);
        let mut key = HKEY::default();
        let rc = unsafe { RegOpenKeyExW(root, PCWSTR(sub_w.as_ptr()), None, KEY_READ, &mut key) };
        if rc != WIN32_ERROR(0) {
            continue;
        }
        let display = reg_string(key, "DisplayName");
        unsafe {
            let _ = RegCloseKey(key);
        }
        if display.as_deref() == Some("Freefall") {
            found = Some(sub);
            break;
        }
    }
    unsafe {
        let _ = RegCloseKey(root);
    }
    found
}

// ------------------------------------------------------------ install helper

/// The helper that does what this app cannot do while it runs: wait for it
/// to quit, run msiexec (an uninstall of the newer product first for a
/// rollback, then the MSI to install; through UAC when not already an
/// administrator), remove the files to clean up and start the app again.
pub const INSTALL_SCRIPT: &str = r#"param(
  [int] $WaitPid = 0,
  [string] $Msi = '',
  [string] $Uninstall = '',
  [string] $App = '',
  [string] $Cleanup = ''
)
$deadline = (Get-Date).AddSeconds(30)
while ($WaitPid -gt 0 -and (Get-Process -Id $WaitPid -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {
  Start-Sleep -Milliseconds 200
}
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
function Invoke-Msi([string] $Arguments) {
  if ($admin) { $p = Start-Process msiexec.exe -ArgumentList $Arguments -Wait -PassThru }
  else { $p = Start-Process msiexec.exe -Verb RunAs -ArgumentList $Arguments -Wait -PassThru }
  if (-not $p) { return 1 }
  if ($p.ExitCode -eq 3010) { return 0 }
  return $p.ExitCode
}
$code = 0
if ($Uninstall -ne '') { $code = Invoke-Msi ('/x "' + $Uninstall + '" /qn /norestart') }
if ($code -eq 0 -and $Msi -ne '') { $code = Invoke-Msi ('/i "' + $Msi + '" /qn /norestart') }
if ($code -eq 0 -and $Cleanup -ne '') {
  foreach ($item in $Cleanup.Split(';')) {
    if ($item -ne '' -and (Test-Path -LiteralPath $item)) {
      Remove-Item -LiteralPath $item -Force -ErrorAction SilentlyContinue
    }
  }
}
if ($App -ne '' -and (Test-Path -LiteralPath $App)) { Start-Process -FilePath $App }
"#;

/// Write the helper script into the profile and start it detached from the
/// tray app: it waits for this process to exit before msiexec runs.
pub fn spawn_helper(
    profile: &Path,
    wait_pid: u32,
    msi: Option<&Path>,
    uninstall: Option<&Path>,
    app: &Path,
    cleanup: &[PathBuf],
) -> Result<(), String> {
    let script = crate::update::helper_path(profile);
    if let Some(dir) = script.parent() {
        std::fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    }
    std::fs::write(&script, INSTALL_SCRIPT).map_err(|e| format!("cannot write {}: {e}", script.display()))?;
    let clean = cleanup
        .iter()
        .map(|p| p.display().to_string())
        .collect::<Vec<_>>()
        .join(";");
    let mut cmd = windows_powershell("powershell.exe");
    cmd.args([
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
    ])
    .arg(&script)
    .arg("-WaitPid")
    .arg(wait_pid.to_string())
    .arg("-Msi")
    .arg(msi.map(|p| p.display().to_string()).unwrap_or_default())
    .arg("-Uninstall")
    .arg(uninstall.map(|p| p.display().to_string()).unwrap_or_default())
    .arg("-App")
    .arg(app.display().to_string())
    .arg("-Cleanup")
    .arg(clean)
    .creation_flags(CREATE_NO_WINDOW_FLAG);
    cmd.spawn()
        .map(|_| ())
        .map_err(|e| format!("cannot start the install helper: {e}"))
}

/// Open a release page (or the releases list) in the default browser.
pub fn open_url(url: &str) {
    let _ = Command::new("explorer.exe").arg(url).spawn();
}
