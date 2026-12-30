use crate::config::Config;
use crate::protocol::{encode_command, Command, MAX_PROTOCOL_LINE_BYTES};
use std::io;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{ChildStdin, Command as TokioCommand};
use tokio::sync::mpsc;

#[derive(Debug, Clone)]
pub struct ExitInfo {
    pub code: Option<i32>,
    pub signal: Option<i32>,
    pub error: Option<String>,
}

impl ExitInfo {
    pub fn from_status(status: std::process::ExitStatus) -> Self {
        #[cfg(unix)]
        {
            use std::os::unix::process::ExitStatusExt;
            Self {
                code: status.code(),
                signal: status.signal(),
                error: None,
            }
        }
        #[cfg(not(unix))]
        {
            Self {
                code: status.code(),
                signal: None,
                error: None,
            }
        }
    }

    pub fn success(&self) -> bool {
        self.code == Some(0) && self.signal.is_none() && self.error.is_none()
    }

    pub fn describe(&self) -> String {
        if let Some(error) = &self.error {
            return format!("wait error: {error}");
        }
        if let Some(signal) = self.signal {
            return format!("signal {signal}");
        }
        match self.code {
            Some(code) => format!("exit code {code}"),
            None => "unknown exit status".to_string(),
        }
    }
}

#[derive(Debug)]
pub enum WorkerMsg {
    Line(String),
    Overlong,
    StdoutError(String),
    Exit(ExitInfo),
}

pub struct WorkerHandle {
    pub generation: u64,
    pub pid: u32,
    stdin: ChildStdin,
    alive: Arc<AtomicBool>,
}

impl WorkerHandle {
    pub async fn send_command(&mut self, command: &Command) -> io::Result<()> {
        let line = encode_command(command)
            .map_err(|err| io::Error::new(io::ErrorKind::InvalidData, err))?;
        self.stdin.write_all(line.as_bytes()).await?;
        self.stdin.flush().await
    }

    pub fn kill(&self, signal: i32) {
        kill_pid(self.pid, signal);
    }
}

impl Drop for WorkerHandle {
    fn drop(&mut self) {
        if self.alive.load(Ordering::SeqCst) {
            kill_pid(self.pid, libc::SIGKILL);
        }
    }
}

pub fn kill_pid(pid: u32, signal: i32) {
    unsafe {
        libc::kill(pid as libc::pid_t, signal as libc::c_int);
    }
}

pub fn spawn(
    config: &Config,
    generation: u64,
) -> io::Result<(WorkerHandle, mpsc::UnboundedReceiver<WorkerMsg>)> {
    let python = config
        .worker_python
        .as_ref()
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "MOCAP_WORKER_PYTHON is not set"))?;
    let engine_root = config
        .engine_root
        .as_ref()
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "MOCAP_ENGINE_ROOT is not set"))?;
    let mut command = TokioCommand::new(python);
    command
        .arg("-m")
        .arg("worker.main")
        .current_dir(&config.repo_root)
        .env("MOCAP_ENGINE_ROOT", engine_root)
        .env("MOCAP_OUTPUT_DIR", &config.output_dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = command.spawn()?;
    let pid = child
        .id()
        .ok_or_else(|| io::Error::other("worker process has no pid"))?;
    let stdin = child
        .stdin
        .take()
        .ok_or_else(|| io::Error::other("worker stdin unavailable"))?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| io::Error::other("worker stdout unavailable"))?;
    let stderr = child
        .stderr
        .take()
        .ok_or_else(|| io::Error::other("worker stderr unavailable"))?;
    let alive = Arc::new(AtomicBool::new(true));
    let (tx, rx) = mpsc::unbounded_channel();

    let stdout_tx = tx.clone();
    let (stdout_done_tx, stdout_done_rx) = tokio::sync::oneshot::channel();
    tokio::spawn(async move {
        let mut reader = BufReader::new(stdout);
        loop {
            match read_line_limited(&mut reader, MAX_PROTOCOL_LINE_BYTES).await {
                Ok(LineOutcome::Eof) => break,
                Ok(LineOutcome::Line(bytes)) => {
                    let line = String::from_utf8_lossy(&bytes).into_owned();
                    if stdout_tx.send(WorkerMsg::Line(line)).is_err() {
                        break;
                    }
                }
                Ok(LineOutcome::TooLong) => {
                    let _ = stdout_tx.send(WorkerMsg::Overlong);
                    break;
                }
                Err(err) => {
                    let _ = stdout_tx.send(WorkerMsg::StdoutError(err.to_string()));
                    break;
                }
            }
        }
        let _ = stdout_done_tx.send(());
    });

    tokio::spawn(async move {
        let mut reader = BufReader::new(stderr);
        loop {
            match read_line_limited(&mut reader, MAX_PROTOCOL_LINE_BYTES).await {
                Ok(LineOutcome::Eof) => break,
                Ok(LineOutcome::Line(bytes)) => {
                    let line = String::from_utf8_lossy(&bytes);
                    tracing::info!(
                        worker_generation = generation,
                        "worker stderr: {}",
                        line.trim_end()
                    );
                }
                Ok(LineOutcome::TooLong) => {
                    tracing::warn!(
                        worker_generation = generation,
                        "worker stderr line too long"
                    );
                    break;
                }
                Err(err) => {
                    tracing::warn!(worker_generation = generation, error = %err, "worker stderr read error");
                    break;
                }
            }
        }
    });

    let wait_alive = alive.clone();
    tokio::spawn(async move {
        let info = match child.wait().await {
            Ok(status) => ExitInfo::from_status(status),
            Err(err) => ExitInfo {
                code: None,
                signal: None,
                error: Some(err.to_string()),
            },
        };
        // 先读尽 stdout 中缓冲的协议行再上报退出，确保退出前紧邻的 `done` 先被处理。
        let _ = tokio::time::timeout(std::time::Duration::from_millis(500), stdout_done_rx).await;
        wait_alive.store(false, Ordering::SeqCst);
        let _ = tx.send(WorkerMsg::Exit(info));
    });

    Ok((
        WorkerHandle {
            generation,
            pid,
            stdin,
            alive,
        },
        rx,
    ))
}

enum LineOutcome {
    Eof,
    Line(Vec<u8>),
    TooLong,
}

async fn read_line_limited<R: tokio::io::AsyncBufRead + Unpin>(
    reader: &mut R,
    limit: usize,
) -> io::Result<LineOutcome> {
    let mut buf: Vec<u8> = Vec::new();
    loop {
        let available = reader.fill_buf().await?;
        if available.is_empty() {
            if buf.is_empty() {
                return Ok(LineOutcome::Eof);
            }
            if buf.last() == Some(&b'\r') {
                buf.pop();
            }
            return Ok(LineOutcome::Line(buf));
        }
        if let Some(pos) = available.iter().position(|byte| *byte == b'\n') {
            if buf.len() + pos > limit {
                return Ok(LineOutcome::TooLong);
            }
            buf.extend_from_slice(&available[..pos]);
            reader.consume(pos + 1);
            if buf.last() == Some(&b'\r') {
                buf.pop();
            }
            return Ok(LineOutcome::Line(buf));
        }
        let len = available.len();
        if buf.len() + len > limit {
            return Ok(LineOutcome::TooLong);
        }
        buf.extend_from_slice(available);
        reader.consume(len);
    }
}
