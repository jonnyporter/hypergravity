//! The preview is a frame in the page of the app here. Only Windows has a browser of its own for it.

use crate::require_trusted;
use serde_json::Value;
use tauri::{AppHandle, WebviewWindow};

fn none<T>(window: &WebviewWindow) -> Result<T, String> {
    require_trusted(window)?;
    Err("There is no such preview on this computer.".to_string())
}

pub fn forget(_: &AppHandle, _: &str) {}

#[tauri::command]
pub async fn preview_open(window: WebviewWindow) -> Result<Value, String> {
    none(&window)
}

#[tauri::command]
pub async fn preview_ask(window: WebviewWindow) -> Result<Value, String> {
    none(&window)
}

#[tauri::command]
pub fn preview_close(window: WebviewWindow) -> Result<(), String> {
    none(&window)
}
