//! Copy WebView2Loader.dll next to the built executable.
//!
//! wry links WebView2 dynamically (`WebView2Loader.dll`, shipped inside the
//! `webview2-com-sys` crate). Cargo does not put it beside the binary.
//! Without it the app fails to start with a missing-DLL error. The MSI and
//! portable packaging scripts stage the same file next to `freefall.exe`.
//!
//! Where to find it: the crate in Cargo's registry cache (`x64/`), or the
//! `webview2-com-sys-*/out/x64` build output. The registry copy is preferred
//! because it is there before this build script runs, whatever order Cargo
//! runs dependency build scripts in.

use std::env;
use std::fs;
use std::path::{Path, PathBuf};

fn find_dll(profile_dir: &Path, build_dir: &Path) -> Option<PathBuf> {
    // 1. Cargo registry source cache: $CARGO_HOME/registry/src/*/webview2-com-sys-*/x64/WebView2Loader.dll
    let cargo_home = env::var_os("CARGO_HOME")
        .map(PathBuf::from)
        .or_else(|| env::var_os("USERPROFILE").map(|h| PathBuf::from(h).join(".cargo")))?;
    let registry_src = cargo_home.join("registry").join("src");
    if let Ok(registries) = fs::read_dir(&registry_src) {
        for registry in registries.flatten() {
            if let Ok(crates) = fs::read_dir(registry.path()) {
                for krate in crates.flatten() {
                    if krate.file_name().to_string_lossy().starts_with("webview2-com-sys-") {
                        let dll = krate.path().join("x64").join("WebView2Loader.dll");
                        if dll.is_file() {
                            return Some(dll);
                        }
                    }
                }
            }
        }
    }
    // 2. The dependency's build output under target/<profile>/build.
    let entries = fs::read_dir(build_dir).ok()?;
    for entry in entries.flatten() {
        if entry.file_name().to_string_lossy().starts_with("webview2-com-sys-") {
            let dll = entry.path().join("out").join("x64").join("WebView2Loader.dll");
            if dll.is_file() {
                return Some(dll);
            }
        }
    }
    // 3. Beside the binary already (a previous build).
    let beside = profile_dir.join("WebView2Loader.dll");
    beside.is_file().then_some(beside)
}

fn main() {
    println!("cargo:rerun-if-changed=ui/index.html");
    println!("cargo:rerun-if-changed=ui/confirm.html");
    println!("cargo:rerun-if-changed=ui/overlay.html");
    println!("cargo:rerun-if-changed=assets/icon-48.rgba");
    println!("cargo:rerun-if-changed=assets/icon-64.png");

    let Ok(out) = env::var("OUT_DIR") else { return };
    let out = PathBuf::from(out);
    // target/<profile>/build/<crate>-<hash>/out
    let Some(build_dir) = out.parent().and_then(|p| p.parent()) else {
        return;
    };
    let Some(profile_dir) = build_dir.parent() else {
        return;
    };
    if let Some(dll) = find_dll(profile_dir, build_dir) {
        let dest = profile_dir.join("WebView2Loader.dll");
        if dll != dest {
            let _ = fs::copy(&dll, &dest);
        }
    }
}
