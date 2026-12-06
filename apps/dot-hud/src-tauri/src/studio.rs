//! Dot Studio native backend: environment detection, 1-click package installer,
//! masked .env key storage, OS permission pane launcher, and managed daemon lifecycle.

use std::collections::HashMap;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::Duration;

use serde::Serialize;
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};

const TRACKED_KEYS: [&str; 5] = [
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "CEREBRAS_API_KEY",
    "ELEVENLABS_API_KEY",
];

#[derive(Default)]
pub struct DaemonProcess {
    pub child: Mutex<Option<Child>>,
    pub keep_alive: AtomicBool,
}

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
    pub autostart_enabled: bool,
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
    for sys_path in ["/opt/homebrew/bin/uv", "/usr/local/bin/uv"] {
        if Path::new(sys_path).exists() {
            return Some(sys_path.to_string());
        }
    }
    None
}

fn enriched_gui_path() -> String {
    let cur = std::env::var("PATH").unwrap_or_else(|_| "/usr/bin:/bin:/usr/sbin:/sbin".to_string());
    if cfg!(target_os = "windows") {
        return cur;
    }
    let mut extras: Vec<String> = Vec::new();
    if let Ok(home) = std::env::var("HOME") {
        extras.push(format!("{home}/.local/bin"));
        extras.push(format!("{home}/.cargo/bin"));
    }
    extras.push("/opt/homebrew/bin".to_string());
    extras.push("/usr/local/bin".to_string());
    extras.push(cur);
    extras.join(":")
}

pub fn is_environment_configured(root: &Path) -> bool {
    root.join("services/dot-daemon/.venv").is_dir() && root.join(".env").exists()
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
        autostart_enabled: studio_get_autostart(),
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
    if let Ok(mut guard) = state.child.lock() {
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

pub fn spawn_daemon_process(app: &AppHandle, state: &DaemonProcess) -> Result<String, String> {
    let root = resolve_repo_root();
    let daemon_dir = root.join("services/dot-daemon");
    let venv_py = if cfg!(target_os = "windows") {
        daemon_dir.join(".venv/Scripts/python.exe")
    } else {
        daemon_dir.join(".venv/bin/python")
    };

    let mut cmd = if venv_py.exists() {
        let mut c = Command::new(&venv_py);
        c.args(["-m", "dot_daemon", "--voice", "--debug"]);
        c
    } else {
        let uv = find_uv_binary()
            .ok_or_else(|| "uv not found in PATH — install uv first.".to_string())?;
        let mut c = Command::new(&uv);
        c.args(["run", "python", "-m", "dot_daemon", "--voice", "--debug"]);
        c
    };

    let mut child = cmd
        .current_dir(&daemon_dir)
        .env("PATH", enriched_gui_path())
        .env("DOT_ROOT", root.to_string_lossy().to_string())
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

    if let Ok(mut guard) = state.child.lock() {
        *guard = Some(child);
    }
    state.keep_alive.store(true, Ordering::Relaxed);
    let _ = app.emit("studio://log", "Started Dot voice daemon on 127.0.0.1:8765.");
    Ok("started".into())
}

pub fn auto_start_daemon_if_ready(app: &AppHandle) {
    let root = resolve_repo_root();
    if is_daemon_port_open() {
        app.state::<DaemonProcess>().keep_alive.store(true, Ordering::Relaxed);
        return;
    }
    if !is_environment_configured(&root) {
        return;
    }
    let app_clone = app.clone();
    std::thread::spawn(move || {
        let state = app_clone.state::<DaemonProcess>();
        if !is_daemon_port_open() {
            let _ = spawn_daemon_process(&app_clone, &state);
        } else {
            state.keep_alive.store(true, Ordering::Relaxed);
        }
    });
}

#[tauri::command]
pub fn studio_daemon_action(
    app: AppHandle,
    state: tauri::State<'_, DaemonProcess>,
    action: String,
) -> Result<String, String> {
    match action.as_str() {
        "stop" => {
            state.keep_alive.store(false, Ordering::Relaxed);
            stop_existing_daemon(&state);
            let _ = app.emit("studio://log", "Stopped Dot daemon.");
            Ok("stopped".into())
        }
        "start" | "restart" => {
            state.keep_alive.store(true, Ordering::Relaxed);
            if action == "restart" {
                stop_existing_daemon(&state);
                std::thread::sleep(Duration::from_millis(450));
            } else if is_daemon_port_open() {
                let _ = app.emit("studio://log", "Dot daemon already running on 127.0.0.1:8765.");
                return Ok("already_running".into());
            }
            spawn_daemon_process(&app, &state)
        }
        other => Err(format!("Unsupported daemon action: {other}")),
    }
}

pub fn start_daemon_watchdog(app: AppHandle) {
    if is_daemon_port_open() {
        app.state::<DaemonProcess>().keep_alive.store(true, Ordering::Relaxed);
    }
    std::thread::spawn(move || {
        let mut misses: u32 = 0;
        loop {
            std::thread::sleep(Duration::from_secs(5));
            let state = app.state::<DaemonProcess>();
            if !state.keep_alive.load(Ordering::Relaxed) {
                misses = 0;
                continue;
            }
            if is_daemon_port_open() {
                misses = 0;
                continue;
            }
            misses += 1;
            if misses >= 3 {
                misses = 0;
                let _ = app.emit("studio://log", "Watchdog: Dot daemon offline — auto-restarting...");
                let _ = spawn_daemon_process(&app, &state);
            }
        }
    });
}

pub fn build_tray_rgba_16x16() -> Vec<u8> {
    let mut buf = vec![0u8; 16 * 16 * 4];
    for y in 0..16 {
        for x in 0..16 {
            let dx = x as f32 - 7.5;
            let dy = y as f32 - 7.5;
            let dist = (dx * dx + dy * dy).sqrt();
            let idx = (y * 16 + x) * 4;
            if dist <= 5.2 {
                // Crisp cobalt core (#1D4ED8)
                buf[idx] = 29;
                buf[idx + 1] = 78;
                buf[idx + 2] = 216;
                buf[idx + 3] = 255;
            } else if dist <= 6.6 {
                // Soft anti-aliased ring
                buf[idx] = 255;
                buf[idx + 1] = 255;
                buf[idx + 2] = 255;
                buf[idx + 3] = 210;
            }
        }
    }
    buf
}

pub fn setup_system_tray(app: &AppHandle) -> tauri::Result<()> {
    let i_studio = MenuItem::with_id(app, "open_studio", "Open Dot Studio", true, None::<&str>)?;
    let i_listen = MenuItem::with_id(app, "toggle_listen", "Toggle Listening", true, None::<&str>)?;
    let i_restart = MenuItem::with_id(app, "restart_daemon", "Restart Daemon", true, None::<&str>)?;
    let i_quit = MenuItem::with_id(app, "quit_dot", "Quit Dot", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&i_studio, &i_listen, &i_restart, &i_quit])?;
    let icon = Image::new_owned(build_tray_rgba_16x16(), 16, 16);

    TrayIconBuilder::with_id("dot-tray")
        .icon(icon)
        .tooltip("Dot Autonomous OS Agent")
        .menu(&menu)
        .on_menu_event(|app, ev| match ev.id().as_ref() {
            "open_studio" => {
                let _ = open_studio_window(app);
            }
            "toggle_listen" => {
                let _ = app.emit("dot://toggle-listen", ());
            }
            "restart_daemon" => {
                let state = app.state::<DaemonProcess>();
                state.keep_alive.store(true, Ordering::Relaxed);
                stop_existing_daemon(&state);
                std::thread::sleep(Duration::from_millis(350));
                let _ = spawn_daemon_process(app, &state);
            }
            "quit_dot" => {
                let state = app.state::<DaemonProcess>();
                state.keep_alive.store(false, Ordering::Relaxed);
                stop_existing_daemon(&state);
                app.exit(0);
            }
            _ => {}
        })
        .build(app)?;
    Ok(())
}

pub fn build_macos_launch_agent_plist(exe_path: &str, repo_root: &str) -> String {
    format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>dev.dot.hud</string>
  <key>ProgramArguments</key>
  <array>
    <string>{exe_path}</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>DOT_ROOT</key>
    <string>{repo_root}</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
</dict>
</plist>
"#
    )
}

fn autostart_file_path() -> Option<PathBuf> {
    if cfg!(target_os = "macos") {
        let home = std::env::var("HOME").ok()?;
        Some(PathBuf::from(home).join("Library/LaunchAgents/dev.dot.hud.plist"))
    } else if cfg!(target_os = "windows") {
        let appdata = std::env::var("APPDATA").ok()?;
        Some(PathBuf::from(appdata).join("Microsoft/Windows/Start Menu/Programs/Startup/dot-hud.cmd"))
    } else {
        let home = std::env::var("HOME").ok()?;
        Some(PathBuf::from(home).join(".config/autostart/dot.desktop"))
    }
}

#[tauri::command]
pub fn studio_get_autostart() -> bool {
    autostart_file_path().map(|p| p.exists()).unwrap_or(false)
}

#[tauri::command]
pub fn studio_set_autostart(enabled: bool) -> Result<bool, String> {
    let path = autostart_file_path().ok_or_else(|| "Unable to resolve autostart path".to_string())?;
    if !enabled {
        if path.exists() {
            fs::remove_file(&path).map_err(|e| e.to_string())?;
        }
        return Ok(false);
    }
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let exe = std::env::current_exe()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_else(|_| "dot-hud".to_string());
    let root = resolve_repo_root().to_string_lossy().to_string();

    let body = if cfg!(target_os = "macos") {
        build_macos_launch_agent_plist(&exe, &root)
    } else if cfg!(target_os = "windows") {
        format!("@echo off\r\nset DOT_ROOT={root}\r\nstart \"\" \"{exe}\"\r\n")
    } else {
        format!(
            "[Desktop Entry]\nType=Application\nName=Dot HUD\nExec=env DOT_ROOT=\"{root}\" \"{exe}\"\nX-GNOME-Autostart-enabled=true\n"
        )
    };
    fs::write(&path, body).map_err(|e| e.to_string())?;
    Ok(true)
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

pub fn should_auto_open_studio(root: &Path) -> bool {
    !is_environment_configured(root)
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

    #[test]
    fn builds_valid_macos_launch_agent_plist() {
        let plist = build_macos_launch_agent_plist("/Applications/Dot.app/Contents/MacOS/dot-hud", "/Users/admin/dot");
        assert!(plist.contains("<string>dev.dot.hud</string>"));
        assert!(plist.contains("<string>/Applications/Dot.app/Contents/MacOS/dot-hud</string>"));
        assert!(plist.contains("<string>/Users/admin/dot</string>"));
        assert!(plist.contains("<key>RunAtLoad</key>"));
    }

    #[test]
    fn tray_icon_rgba_buffer_has_valid_dimensions_and_opaque_core() {
        let rgba = build_tray_rgba_16x16();
        assert_eq!(rgba.len(), 16 * 16 * 4);
        let center = (8 * 16 + 8) * 4;
        assert_eq!(rgba[center + 3], 255);
    }

    #[test]
    fn auto_open_studio_triggers_only_when_unconfigured() {
        let missing = PathBuf::from("/nonexistent/dot/test/path");
        assert!(!is_environment_configured(&missing));
        assert!(should_auto_open_studio(&missing));
    }
}
