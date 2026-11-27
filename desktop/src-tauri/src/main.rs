//! GitForge desktop: a native window around the GitForge app server.
//!
//! The engine ships as a sidecar binary (PyInstaller). On start, this runs
//! `gitforge app --port 0 --no-open --sidecar`, shows a splash page until the engine prints
//! `GitForge app: <url>`, then loads that URL. On quit it sends `quit` on the engine's stdin
//! so runs in progress stop their agents, and kills it only if it does not exit in time.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

const READY_PREFIX: &str = "GitForge app: ";
const SHUTDOWN_GRACE: Duration = Duration::from_secs(15);

struct Engine {
    child: Mutex<Option<CommandChild>>,
    exited: Arc<AtomicBool>,
}

/// The URL the engine announced on a stdout line, if this is that line.
fn ready_url(line: &str) -> Option<Url> {
    Url::parse(line.trim().strip_prefix(READY_PREFIX)?).ok()
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .setup(|app| {
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("GitForge")
                .inner_size(1280.0, 840.0)
                .min_inner_size(720.0, 480.0)
                .build()?;
            let (mut events, child) = app
                .shell()
                .sidecar("gitforge")?
                .args(["app", "--port", "0", "--no-open", "--sidecar"])
                .spawn()?;
            let exited = Arc::new(AtomicBool::new(false));
            app.manage(Engine { child: Mutex::new(Some(child)), exited: exited.clone() });

            tauri::async_runtime::spawn(async move {
                let mut pending = String::new();
                while let Some(event) = events.recv().await {
                    match event {
                        CommandEvent::Stdout(bytes) => {
                            pending.push_str(&String::from_utf8_lossy(&bytes));
                            while let Some(end) = pending.find('\n') {
                                let line: String = pending.drain(..=end).collect();
                                if let Some(url) = ready_url(&line) {
                                    println!("{READY_PREFIX}{}", url.origin().ascii_serialization());
                                    let _ = window.navigate(url);
                                } else {
                                    print!("{line}");
                                }
                            }
                        }
                        CommandEvent::Stderr(bytes) => eprint!("{}", String::from_utf8_lossy(&bytes)),
                        CommandEvent::Terminated(status) => {
                            eprintln!("GitForge engine exited ({:?})", status.code);
                            exited.store(true, Ordering::SeqCst);
                            let _ = window.eval("document.body.dataset.state = 'stopped'");
                            break;
                        }
                        _ => {}
                    }
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building GitForge");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            let engine = handle.state::<Engine>();
            let child = engine.child.lock().expect("engine lock").take();
            if let Some(mut child) = child {
                let _ = child.write(b"quit\n");
                let deadline = Instant::now() + SHUTDOWN_GRACE;
                while !engine.exited.load(Ordering::SeqCst) && Instant::now() < deadline {
                    std::thread::sleep(Duration::from_millis(100));
                }
                if !engine.exited.load(Ordering::SeqCst) {
                    let _ = child.kill();
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_ready_line() {
        let url = ready_url("GitForge app: http://127.0.0.1:5123/?token=abc\n").unwrap();
        assert_eq!(url.port(), Some(5123));
        assert_eq!(url.query(), Some("token=abc"));
        assert!(ready_url("INFO: started\n").is_none());
        assert!(ready_url("GitForge app: not a url").is_none());
    }
}
