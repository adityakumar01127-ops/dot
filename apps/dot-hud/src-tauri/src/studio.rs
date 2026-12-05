//! Dot Studio native backend: environment detection, 1-click package installer,
//! masked .env key storage, OS permission pane launcher, and managed daemon lifecycle.

use std::collections::HashMap;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};

const TRACKED_KEYS: [&str; 4] = [
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "CEREBRAS_API_KEY",
];

#[derive(Default)]
pub struct DaemonProcess(pub Mutex<Option<Child>>);

#[derive(Serialize, Clone)]
pub struct KeyStatus {
    pub name: String,
    pub configured: bool,
    pub preview: String,
}

#[derive(Serialize, Clone)]
pub struct EnvStatus {
    pub os: String,
    pub arch: String,
    pub repo_root: String,
    pub uv_installed: bool,
    pub venv_ready: bool,
    pub env_exists: bool,
    pub daemon_running: bool,
    pub keys: Vec<KeyStatus>,
}

pub fn resolve_repo_root() -> PathBuf {
    if let Ok(explicit) = std::env::var("DOT_ROOT") {
        let p = PathBuf::from(explicit);
        if p.join("services/dot-daemon/pyproject.toml").exists() {
            return p;
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        for anc in cwd.ancestors() {
            if anc.join("services/dot-daemon/pyproject.toml").exists() {
                return anc.to_path_buf();
            }
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        for anc in exe.ancestors() {
            if anc.join("services/dot-daemon/pyproject.toml").exists() {
                return anc.to_path_buf();
            }
        }
    }
    if let Ok(home) = std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")) {
        let candidate = PathBuf::from(home).join("dot");
        if candidate.join("services/dot-daemon/pyproject.toml").exists() {
            return candidate;
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn find_uv_binary() -> Option<String> {
    if Command::new("uv").arg("--version").output().map(|o| o.status.success()).unwrap_or(false) {
        return Some("uv".to_string());
    }
    if let Ok(home) = std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")) {
        for rel in [".local/bin/uv", ".cargo/bin/uv", ".local/bin/uv.exe"] {
            let p = PathBuf::from(&home).join(rel);
            if p.exists() {
                return Some(p.to_string_lossy().to_string());
            }
        }
    }
    None
}

/// Verify that an actual Dot daemon (not an unrelated service) is healthy on 127.0.0.1:8765.
pub fn is_daemon_port_open() -> bool {
    let Ok(mut stream) = TcpStream::connect_timeout(
        &"127.0.0.1:8765".parse().unwrap(),
        Duration::from_millis(250),
    ) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(350)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(250)));
    let req = b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nConnection: close\r\n\r\n";
    if stream.write_all(req).is_err() {
        return false;
    }
    let mut buf = [0u8; 512];
    let n = stream.read(&mut buf).unwrap_or(0);
    if n == 0 {
        return false;
    }
    let text = String::from_utf8_lossy(&buf[..n]);
    text.contains("200 OK") && text.contains("\"ok\":true")
}

pub fn mask_secret(val: &str) -> String {
    let trimmed = val.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let chars: Vec<char> = trimmed.chars().collect();
    if chars.len() <= 8 {
        return "••••".to_string();
    }
    let prefix: String = chars[..4].iter().collect();
    let suffix: String = chars[chars.len() - 4..].iter().collect();
    format!("{prefix}••••{suffix}")
}

fn parse_env_map(content: &str) -> HashMap<String, String> {
    let mut map = HashMap::new();
    for line in content.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        if let Some((k, v)) = trimmed.split_once('=') {
            let key = k.trim().to_string();
            let val = v.trim().trim_matches('"').trim_matches('\'').to_string();
            if !key.is_empty() {
                map.insert(key, val);
            }
        }
    }
    map
}

pub fn merge_env_content(existing: &str, updates: &HashMap<String, String>) -> String {
    let mut remaining: HashMap<&String, &String> = updates
        .iter()
        .filter(|(k, v)| !k.trim().is_empty() && !v.trim().is_empty())
        .collect();
    let mut out_lines: Vec<String> = Vec::new();

    for line in existing.lines() {
        let trimmed = line.trim();
        let uncommented = trimmed.trim_start_matches('#').trim();
        let mut replaced = false;
        if let Some((k, _)) = uncommented.split_once('=') {
            let key = k.trim().to_string();
            if let Some(val) = remaining.remove(&key) {
                out_lines.push(format!("{key}={}", val.trim()));
                replaced = true;
            }
        }
        if !replaced {
            out_lines.push(line.to_string());
        }
    }

    let mut extras: Vec<(&String, &String)> = remaining.into_iter().collect();
    extras.sort_by(|a, b| a.0.cmp(b.0));
    for (k, v) in extras {
        out_lines.push(format!("{}={}", k.trim(), v.trim()));
    }
    out_lines.join("\n") + "\n"
}

pub fn open_studio_window(app: &AppHandle) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    let _ = app.set_activation_policy(tauri::ActivationPolicy::Regular);

    if let Some(win) = app.get_webview_window("studio") {
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
        return Ok(());
    }
    let win = WebviewWindowBuilder::new(app, "studio", WebviewUrl::App("studio.html".into()))
        .title("Dot Studio — Setup & Control Center")
        .inner_size(880.0, 620.0)
        .min_inner_size(720.0, 520.0)
        .resizable(true)
        .focused(true)
        .center()
        .build()
        .map_err(|e| e.to_string())?;
    let _ = win.show();
    let _ = win.set_focus();

    let app_for_close = app.clone();
    win.on_window_event(move |ev| {
        if matches!(ev, WindowEvent::Destroyed) {
            #[cfg(target_os = "macos")]
            let _ = app_for_close.set_activation_policy(tauri::ActivationPolicy::Accessory);
        }
    });
    Ok(())
}

#[tauri::command]
pub fn open_studio(app: AppHandle) -> Result<(), String> {
    open_studio_window(&app)
}

#[tauri::command]
pub fn studio_environment_status() -> EnvStatus {
    let root = resolve_repo_root();
    let env_path = root.join(".env");
    let env_text = fs::read_to_string(&env_path).unwrap_or_default();
    let env_map = parse_env_map(&env_text);

    let keys = TRACKED_KEYS
        .iter()
        .map(|k| {
            let val = env_map.get(*k).map(String::as_str).unwrap_or("");
            KeyStatus {
                name: (*k).to_string(),
                configured: !val.trim().is_empty(),
                preview: mask_secret(val),
            }
        })
        .collect();

    let venv_dir = root.join("services/dot-daemon/.venv");

    EnvStatus {
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        repo_root: root.to_string_lossy().to_string(),
        uv_installed: find_uv_binary().is_some(),
        venv_ready: venv_dir.is_dir(),
        env_exists: env_path.exists(),
        daemon_running: is_daemon_port_open(),
        keys,
    }
}

#[tauri::command]
pub fn studio_save_keys(updates: HashMap<String, String>) -> Result<EnvStatus, String> {
    let root = resolve_repo_root();
    let env_path = root.join(".env");
    let base = if env_path.exists() {
        fs::read_to_string(&env_path).map_err(|e| e.to_string())?
    } else {
        fs::read_to_string(root.join(".env.example")).unwrap_or_default()
    };
    let merged = merge_env_content(&base, &updates);
    fs::write(&env_path, merged).map_err(|e| e.to_string())?;

    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&env_path, fs::Permissions::from_mode(0o600));
    }

    Ok(studio_environment_status())
}

#[tauri::command]
pub fn studio_install_packages(app: AppHandle) -> Result<(), String> {
    let uv = find_uv_binary()
        .ok_or_else(|| "uv is not installed yet. Install uv from https://docs.astral.sh/uv/ first.".to_string())?;
    let daemon_dir = resolve_repo_root().join("services/dot-daemon");
    if !daemon_dir.exists() {
        return Err(format!("dot-daemon directory not found at {}", daemon_dir.display()));
    }

    std::thread::spawn(move || {
        let _ = app.emit("studio://log", "Starting device-matched package sync via uv...");
        let mut args = vec!["sync", "--python", "3.12", "--extra", "voice"];
        if cfg!(target_os = "macos") {
            args.extend(["--extra", "macos"]);
        }
        let child = Command::new(&uv)
            .args(&args)
            .current_dir(&daemon_dir)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn();

        match child {
            Ok(mut proc) => {
                if let Some(stderr) = proc.stderr.take() {
                    let reader = BufReader::new(stderr);
                    for line in reader.lines().map_while(Result::ok) {
                        let _ = app.emit("studio://log", line);
                    }
                }
                let ok = proc.wait().map(|s| s.success()).unwrap_or(false);
                let _ = app.emit(
                    "studio://log",
                    if ok { "Package sync completed successfully." } else { "Package sync failed — check logs above." },
                );
                let _ = app.emit("studio://install-done", ok);
            }
            Err(e) => {
                let _ = app.emit("studio://log", format!("Failed to spawn uv: {e}"));
                let _ = app.emit("studio://install-done", false);
            }
        }
    });

    Ok(())
}

fn stop_existing_daemon(state: &DaemonProcess) {
    if let Ok(mut guard) = state.0.lock() {
        if let Some(mut child) = guard.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
    #[cfg(unix)]
    {
        if let Ok(out) = Command::new("lsof").args(["-ti", ":8765", "-sTCP:LISTEN"]).output() {
            let pids = String::from_utf8_lossy(&out.stdout);
            for pid in pids.split_whitespace() {
                let _ = Command::new("kill").arg(pid).status();
            }
        }
    }
}

#[tauri::command]
pub fn studio_daemon_action(
    app: AppHandle,
    state: tauri::State<'_, DaemonProcess>,
    action: String,
) -> Result<String, String> {
    match action.as_str() {
        "stop" => {
            stop_existing_daemon(&state);
            let _ = app.emit("studio://log", "Stopped Dot daemon.");
            Ok("stopped".into())
        }
        "start" | "restart" => {
            if action == "restart" {
                stop_existing_daemon(&state);
                std::thread::sleep(Duration::from_millis(450));
            } else if is_daemon_port_open() {
                let _ = app.emit("studio://log", "Dot daemon already running on 127.0.0.1:8765.");
                return Ok("already_running".into());
            }

            let uv = find_uv_binary()
                .ok_or_else(|| "uv not found in PATH — install uv first.".to_string())?;
            let daemon_dir = resolve_repo_root().join("services/dot-daemon");
            let mut child = Command::new(&uv)
                .args(["run", "python", "-m", "dot_daemon", "--voice", "--debug"])
                .current_dir(&daemon_dir)
                .stdout(Stdio::null())
                .stderr(Stdio::piped())
                .spawn()
                .map_err(|e| format!("Failed to start dot-daemon: {e}"))?;

            if let Some(stderr) = child.stderr.take() {
                let app_clone = app.clone();
                std::thread::spawn(move || {
                    let reader = BufReader::new(stderr);
                    for line in reader.lines().map_while(Result::ok) {
                        let _ = app_clone.emit("studio://log", line);
                    }
                });
            }

            if let Ok(mut guard) = state.0.lock() {
                *guard = Some(child);
            }
            let _ = app.emit("studio://log", "Started Dot voice daemon on 127.0.0.1:8765.");
            Ok("started".into())
        }
        other => Err(format!("Unsupported daemon action: {other}")),
    }
}

#[tauri::command]
pub fn studio_open_permission(pane: String) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    {
        let url = match pane.as_str() {
            "accessibility" => "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
            "microphone" => "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
            _ => "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
        };
        Command::new("open").arg(url).spawn().map_err(|e| e.to_string())?;
        return Ok(());
    }
    #[cfg(target_os = "windows")]
    {
        let uri = match pane.as_str() {
            "microphone" => "ms-settings:privacy-microphone",
            _ => "ms-settings:privacy",
        };
        Command::new("cmd").args(["/C", "start", "", uri]).spawn().map_err(|e| e.to_string())?;
        return Ok(());
    }
    #[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
    {
        let _ = pane;
        Ok(())
    }
}

pub fn should_auto_open_studio(_root: &Path) -> bool {
    !is_daemon_port_open()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn masks_secrets_without_leaking_middle() {
        assert_eq!(mask_secret(""), "");
        assert_eq!(mask_secret("short"), "••••");
        assert_eq!(mask_secret("gsk_1234567890abcd"), "gsk_••••abcd");
    }

    #[test]
    fn merges_env_keys_preserving_comments_and_uncommenting_targets() {
        let base = "# Dot config\n# GROQ_API_KEY=\nGEMINI_API_KEY=old_key\nDOT_BRAIN=auto\n";
        let mut updates = HashMap::new();
        updates.insert("GROQ_API_KEY".into(), "gsk_new".into());
        updates.insert("GEMINI_API_KEY".into(), "AIza_updated".into());
        updates.insert("OPENROUTER_API_KEY".into(), "sk-or-test".into());

        let merged = merge_env_content(base, &updates);
        assert!(merged.contains("# Dot config"));
        assert!(merged.contains("GROQ_API_KEY=gsk_new"));
        assert!(merged.contains("GEMINI_API_KEY=AIza_updated"));
        assert!(merged.contains("OPENROUTER_API_KEY=sk-or-test"));
        assert!(merged.contains("DOT_BRAIN=auto"));
    }
}
