use crate::supervisor::{encode_query_component, validate_identifier, ServerSupervisor};
use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use futures_util::{SinkExt, StreamExt};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use tauri::ipc::Channel;
use tokio::sync::mpsc;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;
use tokio_tungstenite::tungstenite::http::HeaderValue;
use tokio_tungstenite::tungstenite::Message;

const MAX_OUTBOUND_QUEUE: usize = 64;
const MAX_FRAME_BYTES: usize = 512 * 1024;
const MAX_INBOUND_BINARY_BYTES: usize = 8 * 1024 * 1024;

#[derive(Debug, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum StreamKind {
    Events,
    Session {
        id: String,
    },
    Terminal {
        id: String,
    },
    Files,
    Preview {
        session_id: String,
        #[serde(default)]
        udid: Option<String>,
    },
}

#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum StreamEvent {
    Open,
    Message {
        data: String,
    },
    #[serde(rename_all = "camelCase")]
    Binary {
        data_base64: String,
    },
    Close {
        code: u16,
        reason: String,
    },
    Error {
        message: String,
    },
}

enum OutboundCmd {
    Text(String),
    Close,
}

struct StreamEntry {
    owner_label: String,
    generation: u64,
    tx: mpsc::Sender<OutboundCmd>,
}

#[derive(Clone, Default)]
pub struct WsBridge {
    streams: Arc<Mutex<HashMap<String, StreamEntry>>>,
    next_id: Arc<AtomicU64>,
}

impl WsBridge {
    pub async fn open(
        &self,
        owner_label: String,
        kind: StreamKind,
        supervisor: ServerSupervisor,
        channel: Channel<StreamEvent>,
    ) -> Result<String, String> {
        let path = resolve_stream_path(kind)?;
        let target = supervisor.internal_auth_target().await?;

        let stream_id = format!(
            "s-{}-{}",
            target.generation,
            self.next_id.fetch_add(1, Ordering::Relaxed)
        );
        let url = format!("ws://127.0.0.1:{}{path}", target.port);

        let (tx, mut rx) = mpsc::channel::<OutboundCmd>(MAX_OUTBOUND_QUEUE);
        {
            let mut guard = self.streams.lock().unwrap_or_else(|e| e.into_inner());
            guard.insert(
                stream_id.clone(),
                StreamEntry {
                    owner_label,
                    generation: target.generation,
                    tx,
                },
            );
        }

        let streams = self.streams.clone();
        let id_for_task = stream_id.clone();
        let bearer = target.bearer;

        tauri::async_runtime::spawn(async move {
            let mut req = match url.into_client_request() {
                Ok(r) => r,
                Err(err) => {
                    let _ = channel.send(StreamEvent::Error {
                        message: format!("Invalid stream request: {err}"),
                    });
                    cleanup(&streams, &id_for_task);
                    return;
                }
            };

            if let Ok(val) = HeaderValue::from_str(&format!("Bearer {}", bearer.as_str())) {
                req.headers_mut().insert("Authorization", val);
            }
            drop(bearer);

            let ws_stream = match tokio_tungstenite::connect_async(req).await {
                Ok((stream, _)) => stream,
                Err(err) => {
                    let _ = channel.send(StreamEvent::Error {
                        message: format!("Stream connection failed: {err}"),
                    });
                    let _ = channel.send(StreamEvent::Close {
                        code: 1006,
                        reason: err.to_string(),
                    });
                    cleanup(&streams, &id_for_task);
                    return;
                }
            };

            let _ = channel.send(StreamEvent::Open);
            let (mut write, mut read) = ws_stream.split();

            let writer = tauri::async_runtime::spawn(async move {
                while let Some(cmd) = rx.recv().await {
                    match cmd {
                        OutboundCmd::Text(payload) => {
                            if write.send(Message::Text(payload.into())).await.is_err() {
                                break;
                            }
                        }
                        OutboundCmd::Close => {
                            let _ = write.send(Message::Close(None)).await;
                            break;
                        }
                    }
                }
            });

            while let Some(frame) = read.next().await {
                match frame {
                    Ok(Message::Text(text)) => {
                        if channel
                            .send(StreamEvent::Message {
                                data: text.to_string(),
                            })
                            .is_err()
                        {
                            break;
                        }
                    }
                    Ok(Message::Binary(bin)) => {
                        if bin.len() <= MAX_INBOUND_BINARY_BYTES {
                            if let Ok(text) = String::from_utf8(bin.to_vec()) {
                                let _ = channel.send(StreamEvent::Message { data: text });
                            } else {
                                let _ = channel.send(StreamEvent::Binary {
                                    data_base64: STANDARD.encode(&bin),
                                });
                            }
                        }
                    }
                    Ok(Message::Close(frame)) => {
                        let (code, reason) = frame
                            .map(|f| (u16::from(f.code), f.reason.to_string()))
                            .unwrap_or((1000, String::new()));
                        let _ = channel.send(StreamEvent::Close { code, reason });
                        break;
                    }
                    Ok(Message::Ping(_)) | Ok(Message::Pong(_)) | Ok(Message::Frame(_)) => {}
                    Err(err) => {
                        let _ = channel.send(StreamEvent::Error {
                            message: err.to_string(),
                        });
                        let _ = channel.send(StreamEvent::Close {
                            code: 1006,
                            reason: err.to_string(),
                        });
                        break;
                    }
                }
            }

            writer.abort();
            cleanup(&streams, &id_for_task);
        });

        Ok(stream_id)
    }

    pub async fn send(
        &self,
        owner_label: &str,
        stream_id: &str,
        data: String,
        supervisor: &ServerSupervisor,
    ) -> Result<(), String> {
        if data.len() > MAX_FRAME_BYTES {
            return Err("Stream payload exceeded size limit.".to_string());
        }
        let target = supervisor.internal_auth_target().await?;
        let tx = {
            let guard = self.streams.lock().unwrap_or_else(|e| e.into_inner());
            let Some(entry) = guard.get(stream_id) else {
                return Err("Stream is not open.".to_string());
            };
            if entry.owner_label != owner_label || entry.generation != target.generation {
                return Err("Stream belongs to a stale or unauthorized context.".to_string());
            }
            entry.tx.clone()
        };

        tx.try_send(OutboundCmd::Text(data))
            .map_err(|_| "Stream outbound queue is full or closed.".to_string())
    }

    pub fn close(&self, owner_label: &str, stream_id: &str) -> Result<(), String> {
        let removed = {
            let mut guard = self.streams.lock().unwrap_or_else(|e| e.into_inner());
            match guard.get(stream_id) {
                Some(entry) if entry.owner_label == owner_label => guard.remove(stream_id),
                Some(_) => return Err("Unauthorized stream close.".to_string()),
                None => None,
            }
        };
        if let Some(entry) = removed {
            let _ = entry.tx.try_send(OutboundCmd::Close);
        }
        Ok(())
    }

    /// Ends what a window that is gone still listened to.
    pub fn close_owner(&self, owner_label: &str) {
        let ended: Vec<_> = {
            let mut guard = self.streams.lock().unwrap_or_else(|e| e.into_inner());
            let ids: Vec<_> = guard
                .iter()
                .filter(|(_, entry)| entry.owner_label == owner_label)
                .map(|(id, _)| id.clone())
                .collect();
            ids.iter().filter_map(|id| guard.remove(id)).map(|entry| entry.tx).collect()
        };
        for tx in ended {
            let _ = tx.try_send(OutboundCmd::Close);
        }
    }

    pub fn close_all(&self) {
        let drained: Vec<_> = {
            let mut guard = self.streams.lock().unwrap_or_else(|e| e.into_inner());
            guard.drain().map(|(_, entry)| entry.tx).collect()
        };
        for tx in drained {
            let _ = tx.try_send(OutboundCmd::Close);
        }
    }
}

fn cleanup(streams: &Arc<Mutex<HashMap<String, StreamEntry>>>, id: &str) {
    let mut guard = streams.lock().unwrap_or_else(|e| e.into_inner());
    guard.remove(id);
}

fn resolve_stream_path(kind: StreamKind) -> Result<String, String> {
    match kind {
        StreamKind::Events => Ok("/ws/events".to_string()),
        StreamKind::Session { id } => {
            let safe = validate_identifier(&id, "session id")?;
            Ok(format!("/ws/sessions/{safe}"))
        }
        StreamKind::Terminal { id } => {
            let safe = validate_identifier(&id, "terminal id")?;
            Ok(format!("/ws/terminal/{safe}"))
        }
        StreamKind::Files => Ok("/ws/files".to_string()),
        StreamKind::Preview { session_id, udid } => {
            let safe = validate_identifier(&session_id, "session id")?;
            if let Some(u) = udid.filter(|s| !s.trim().is_empty()) {
                let safe_udid = validate_identifier(u.trim(), "simulator udid")?;
                Ok(format!(
                    "/ws/sessions/{safe}/preview/stream?udid={}",
                    encode_query_component(&safe_udid)
                ))
            } else {
                Ok(format!("/ws/sessions/{safe}/preview/stream"))
            }
        }
    }
}
