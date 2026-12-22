fn main() {
    // Native Windows builds include the manifest, app icon and Tauri ACLs.
    #[cfg(target_os = "windows")]
    tauri_build::build();
}
