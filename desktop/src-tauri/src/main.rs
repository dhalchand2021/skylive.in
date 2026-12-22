#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
use std::{
    io::{BufRead, BufReader, Write},
    os::windows::process::CommandExt,
    process::{Child, Command, Stdio},
    sync::Mutex,
    time::{Duration, Instant},
};
use tauri::{Emitter, Manager};
type Job = Mutex<Option<Child>>;
fn history_db(app: &tauri::AppHandle) -> Result<rusqlite::Connection, String> {
    let d = app
        .path()
        .app_local_data_dir()
        .map_err(|_| "Missing local folder")?;
    std::fs::create_dir_all(&d).map_err(|_| "Storage unavailable")?;
    let db =
        rusqlite::Connection::open(d.join("activity.sqlite")).map_err(|_| "Storage unavailable")?;
    db.execute_batch("CREATE TABLE IF NOT EXISTS runs(mode TEXT, outcome TEXT, stamp TEXT DEFAULT CURRENT_TIMESTAMP)").map_err(|_|"Database unavailable")?;
    Ok(db)
}
#[tauri::command]
fn history(app: tauri::AppHandle) -> Result<Vec<String>, String> {
    let db = history_db(&app)?;
    let mut stmt=db.prepare("SELECT mode || ' · ' || outcome || ' · ' || datetime(stamp,'localtime') FROM runs ORDER BY rowid DESC LIMIT 8").map_err(|_|"History unavailable")?;
    let rows = stmt
        .query_map([], |r| r.get(0))
        .map_err(|_| "History unavailable")?;
    rows.collect::<Result<Vec<String>, _>>()
        .map_err(|_| "History unavailable".into())
}
fn cancel(job: &Job) {
    if let Ok(mut guard) = job.lock()
        && let Some(child) = guard.as_mut()
    {
        let _ = child.kill();
    }
}
#[tauri::command]
fn stop(job: tauri::State<Job>) {
    cancel(&job)
}
#[tauri::command]
async fn run(
    app: tauri::AppHandle,
    mode: String,
    target: String,
    task: String,
) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || execute(app, mode, target, task))
        .await
        .map_err(|_| "Worker stopped")?
}
fn execute(
    app: tauri::AppHandle,
    mode: String,
    target: String,
    task: String,
) -> Result<String, String> {
    let job = app.state::<Job>();
    let mut guard = job.lock().map_err(|_| "Session unavailable")?;
    if guard.is_some() {
        return Err("Already running".into());
    }
    let path = std::env::current_exe()
        .map_err(|_| "Missing panel path")?
        .with_file_name("freefall-windows.exe");
    let mut cmd = Command::new(path);
    if mode == "demo" {
        cmd.arg("--notepad-demo");
    } else {
        if !matches!(mode.as_str(), "dry-run" | "guide")
            || !matches!(target.as_str(), "notepad" | "calculatorapp")
            || task.trim().is_empty()
            || task.len() > 4000
            || task.chars().any(char::is_control)
        {
            return Err("Use one line of text and a permitted app".into());
        }
        cmd.args([
            "--task-stdin",
            "--private",
            &target,
            "--mode",
            &mode,
            "--seconds",
            "90",
        ]);
    }
    let mut child = cmd
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| "Install freefall-windows.exe alongside the panel")?;
    if let Some(mut input) = child.stdin.take()
        && mode != "demo"
        && writeln!(input, "{task}").is_err()
    {
        let _ = child.kill();
        let _ = child.wait();
        return Err("Client input failed".into());
    }
    let output = child.stdout.take().ok_or("Client output unavailable")?;
    *guard = Some(child);
    drop(guard);
    let emitter = app.clone();
    let reader = std::thread::spawn(move || {
        for line in BufReader::new(output).lines().map_while(Result::ok) {
            let detail = if let Some(text) = line.strip_prefix("say: ") {
                text.chars().take(800).collect::<String>()
            } else if line.starts_with("session ") {
                "Connected to AI brain".into()
            } else if line.starts_with("consent:") {
                "Screen sharing approved".into()
            } else if line.contains(" ok=") {
                "Step processed".into()
            } else {
                continue;
            };
            let _ = emitter.emit("progress", detail);
        }
    });
    let start = Instant::now();
    let ok = loop {
        {
            let mut g = job.lock().map_err(|_| "Worker unavailable")?;
            let c = g.as_mut().ok_or("Session closed")?;
            if start.elapsed() > Duration::from_secs(120) {
                let _ = c.kill();
            }
            match c.try_wait() {
                Ok(Some(status)) => {
                    *g = None;
                    break status.success();
                }
                Ok(None) => (),
                Err(_) => {
                    let _ = c.kill();
                    let _ = c.wait();
                    *g = None;
                    break false;
                }
            }
        }
        std::thread::sleep(Duration::from_millis(40))
    };
    let _ = reader.join();
    let outcome = match (ok, mode.as_str()) {
        (true, "demo") => "Text verified",
        (true, _) => "Session ended",
        (false, _) => "Stopped or refused",
    };
    if let Ok(db) = history_db(&app) {
        let _ = db.execute(
            "INSERT INTO runs(mode,outcome) VALUES (?,?)",
            [mode.as_str(), outcome],
        );
        let _=db.execute_batch("DELETE FROM runs WHERE rowid NOT IN (SELECT rowid FROM runs ORDER BY rowid DESC LIMIT 50)");
    }
    Ok(outcome.into())
}
fn main() {
    tauri::Builder::default()
        .manage(Job::default())
        .on_window_event(|w, event| {
            if matches!(event, tauri::WindowEvent::CloseRequested { .. }) {
                cancel(&w.state::<Job>())
            }
        })
        .invoke_handler(tauri::generate_handler![history, run, stop])
        .run(tauri::generate_context!())
        .expect("panel startup failed");
}
