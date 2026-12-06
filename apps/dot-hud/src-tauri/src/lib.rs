//! Dot floating HUD: tightly-bounded transparent window that resizes only on
//! HUD state transitions (no full-screen click-through window — see Tauri #15947),
//! plus a native global kill-switch shortcut.

use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, WebviewWindow};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

mod studio;

pub const EDGE_MARGIN: f64 = 8.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "UPPERCASE")]
pub enum HudState {
    Dormant,
    Listening,
    Acting,
    Confirm,
    Interact,
}

pub fn size_for_state(s: HudState) -> (f64, f64) {
    match s {
        HudState::Dormant => (48.0, 48.0),
        HudState::Listening => (64.0, 64.0),
        HudState::Acting => (200.0, 48.0),
        HudState::Confirm => (260.0, 96.0),
        HudState::Interact => (320.0, 190.0),
    }
}

/// Monitor rect + window size (all logical px) -> top-left that hugs the right edge,
/// keeping the window's vertical centre and clamping it on-screen.
pub fn anchor_right(mon: (f64, f64, f64, f64), win: (f64, f64), center_y: f64) -> (f64, f64) {
    let (mx, my, mw, mh) = mon;
    let (w, h) = win;
    let x = mx + mw - w - EDGE_MARGIN;
    let lo = my + EDGE_MARGIN;
    let hi = (my + mh - h - EDGE_MARGIN).max(lo);
    let y = (center_y - h / 2.0).clamp(lo, hi);
    (x, y)
}

fn place(window: &WebviewWindow, size: Option<(f64, f64)>, center_override: Option<f64>) -> tauri::Result<()> {
    let scale = window.scale_factor()?;
    let cur_pos = window.outer_position()?.to_logical::<f64>(scale);
    let cur_size = window.outer_size()?.to_logical::<f64>(scale);
    let (w, h) = size.unwrap_or((cur_size.width, cur_size.height));
    let monitor = match window.current_monitor()? {
        Some(m) => Some(m),
        None => window.primary_monitor()?,
    };
    let Some(mon) = monitor else {
        return window.set_size(LogicalSize::new(w, h));
    };
    let ms = mon.scale_factor();
    let mp = mon.position().to_logical::<f64>(ms);
    let msz = mon.size().to_logical::<f64>(ms);
    let center_y = center_override.unwrap_or(cur_pos.y + cur_size.height / 2.0);
    let (x, y) = anchor_right((mp.x, mp.y, msz.width, msz.height), (w, h), center_y);

    let same_size = (cur_size.width - w).abs() < 0.5 && (cur_size.height - h).abs() < 0.5;
    let same_pos = (cur_pos.x - x).abs() < 1.0 && (cur_pos.y - y).abs() < 1.0;
    if !same_size {
        window.set_size(LogicalSize::new(w, h))?;
    }
    if !same_pos || !same_size {
        window.set_position(LogicalPosition::new(x, y))?;
    }
    Ok(())
}

#[tauri::command]
fn resize_for_state(window: WebviewWindow, state: HudState) -> Result<(), String> {
    place(&window, Some(size_for_state(state)), None).map_err(|e| e.to_string())?;
    if state == HudState::Interact {
        let _ = window.set_focus();
    }
    Ok(())
}

#[tauri::command]
fn snap_to_edge(window: WebviewWindow) -> Result<(), String> {
    place(&window, None, None).map_err(|e| e.to_string())
}

#[derive(Default, Serialize, Clone)]
struct ShortcutStatus {
    active: Option<String>,
    error: Option<String>,
}

#[tauri::command]
fn shortcut_status(state: tauri::State<'_, Mutex<ShortcutStatus>>) -> ShortcutStatus {
    state.lock().map(|s| s.clone()).unwrap_or_default()
}

fn cmd_or_ctrl() -> Modifiers {
    if cfg!(target_os = "macos") {
        Modifiers::SUPER
    } else {
        Modifiers::CONTROL
    }
}

/// Primary: CmdOrCtrl+Shift+Escape (spec). Windows reserves Ctrl+Shift+Esc for
/// Task Manager, so fall back to CmdOrCtrl+Alt+Shift+K and report it loudly.
fn register_kill_switch(app: &AppHandle) -> ShortcutStatus {
    let primary = Shortcut::new(Some(cmd_or_ctrl() | Modifiers::SHIFT), Code::Escape);
    let fallback = Shortcut::new(Some(cmd_or_ctrl() | Modifiers::ALT | Modifiers::SHIFT), Code::KeyK);
    let interact_sc = Shortcut::new(Some(cmd_or_ctrl() | Modifiers::SHIFT), Code::Space);
    let studio_sc = Shortcut::new(Some(cmd_or_ctrl() | Modifiers::SHIFT), Code::Comma);
    let gs = app.global_shortcut();
    let _ = gs.register(interact_sc);
    let _ = gs.register(studio_sc);
    match gs.register(primary) {
        Ok(()) => ShortcutStatus { active: Some(primary.to_string()), error: None },
        Err(e1) => {
            eprintln!("dot: kill-switch {primary} unavailable ({e1}); trying fallback");
            match gs.register(fallback) {
                Ok(()) => ShortcutStatus {
                    active: Some(fallback.to_string()),
                    error: Some(format!("{primary} unavailable ({e1}); using {fallback}")),
                },
                Err(e2) => ShortcutStatus {
                    active: None,
                    error: Some(format!("no kill-switch hotkey could be registered: {e1}; {e2}")),
                },
            }
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        if shortcut.key == Code::Space {
                            let _ = app.emit("dot://interact", shortcut.to_string());
                        } else if shortcut.key == Code::Comma {
                            let _ = studio::open_studio_window(app);
                        } else {
                            let _ = app.emit("dot://kill", shortcut.to_string());
                        }
                    }
                })
                .build(),
        )
        .manage(Mutex::new(ShortcutStatus::default()))
        .manage(studio::DaemonProcess::default())
        .invoke_handler(tauri::generate_handler![
            resize_for_state,
            snap_to_edge,
            shortcut_status,
            studio::open_studio,
            studio::studio_environment_status,
            studio::studio_save_keys,
            studio::studio_install_packages,
            studio::studio_daemon_action,
            studio::studio_open_permission,
            studio::studio_get_autostart,
            studio::studio_set_autostart,
        ])
        .setup(|app| {
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory); // no Dock icon / app switcher entry

            let status = register_kill_switch(app.handle());
            if let Some(err) = &status.error {
                eprintln!("dot: {err}");
            }
            *app.state::<Mutex<ShortcutStatus>>().lock().unwrap() = status;

            if let Some(win) = app.get_webview_window("dot") {
                let mid = win
                    .current_monitor()?
                    .or(win.primary_monitor()?)
                    .map(|m| {
                        let s = m.scale_factor();
                        m.position().to_logical::<f64>(s).y + m.size().to_logical::<f64>(s).height / 2.0
                    });
                place(&win, Some(size_for_state(HudState::Dormant)), mid)?;
            }
            if let Err(e) = studio::setup_system_tray(app.handle()) {
                eprintln!("dot: system tray unavailable: {e}");
            }
            studio::auto_start_daemon_if_ready(app.handle());
            studio::start_daemon_watchdog(app.handle().clone());
            if studio::should_auto_open_studio(&studio::resolve_repo_root()) {
                let _ = studio::open_studio_window(app.handle());
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running dot-hud");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sizes_match_spec() {
        assert_eq!(size_for_state(HudState::Dormant), (48.0, 48.0));
        assert_eq!(size_for_state(HudState::Listening), (64.0, 64.0));
        assert_eq!(size_for_state(HudState::Acting), (200.0, 48.0));
        assert_eq!(size_for_state(HudState::Confirm), (260.0, 96.0));
        assert_eq!(size_for_state(HudState::Interact), (320.0, 190.0));
    }

    #[test]
    fn hugs_right_edge_and_keeps_center() {
        let mon = (0.0, 0.0, 1440.0, 900.0);
        let (x, y) = anchor_right(mon, (48.0, 48.0), 450.0);
        assert_eq!(x, 1440.0 - 48.0 - EDGE_MARGIN);
        assert_eq!(y, 450.0 - 24.0);
        // growing to the pill keeps the same vertical centre
        let (x2, y2) = anchor_right(mon, (200.0, 48.0), 450.0);
        assert_eq!(x2, 1440.0 - 200.0 - EDGE_MARGIN);
        assert_eq!(y2, y);
    }

    #[test]
    fn clamps_to_monitor() {
        let mon = (0.0, 0.0, 1440.0, 900.0);
        assert_eq!(anchor_right(mon, (260.0, 96.0), -500.0).1, EDGE_MARGIN);
        assert_eq!(anchor_right(mon, (260.0, 96.0), 5000.0).1, 900.0 - 96.0 - EDGE_MARGIN);
    }

    #[test]
    fn secondary_monitor_offset() {
        let mon = (1440.0, -200.0, 1920.0, 1080.0);
        let (x, y) = anchor_right(mon, (64.0, 64.0), 340.0);
        assert_eq!(x, 1440.0 + 1920.0 - 64.0 - EDGE_MARGIN);
        assert_eq!(y, 340.0 - 32.0);
    }

    #[test]
    fn state_deserializes_from_protocol_strings() {
        let s: HudState = serde_json::from_str("\"CONFIRM\"").unwrap();
        assert_eq!(s, HudState::Confirm);
        assert!(serde_json::from_str::<HudState>("\"SLEEPING\"").is_err());
    }
}
