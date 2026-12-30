use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::path::Path;
use std::sync::{Arc, Mutex, Once, OnceLock};
use tracing_subscriber::fmt::MakeWriter;

struct LogFile {
    id: u64,
    file: File,
}

struct Registry {
    files: Mutex<Vec<LogFile>>,
    next_id: Mutex<u64>,
}

fn registry() -> &'static Arc<Registry> {
    static REGISTRY: OnceLock<Arc<Registry>> = OnceLock::new();
    REGISTRY.get_or_init(|| {
        Arc::new(Registry {
            files: Mutex::new(Vec::new()),
            next_id: Mutex::new(1),
        })
    })
}

static INIT: Once = Once::new();

pub struct LogGuard {
    id: u64,
}

impl Drop for LogGuard {
    fn drop(&mut self) {
        if let Ok(mut files) = registry().files.lock() {
            files.retain(|entry| entry.id != self.id);
        }
    }
}

pub fn init_logging() {
    INIT.call_once(|| {
        let filter = tracing_subscriber::EnvFilter::try_from_default_env()
            .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info"));
        let _ = tracing_subscriber::fmt()
            .with_ansi(false)
            .with_env_filter(filter)
            .with_writer(BroadcastWriter)
            .try_init();
    });
}

pub fn register_log_file(output_dir: &Path) -> io::Result<LogGuard> {
    std::fs::create_dir_all(output_dir)?;
    let file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(output_dir.join("shell.log"))?;
    let reg = registry();
    let id = {
        let mut next = reg
            .next_id
            .lock()
            .map_err(|_| io::Error::other("log registry lock poisoned"))?;
        let id = *next;
        *next += 1;
        id
    };
    reg.files
        .lock()
        .map_err(|_| io::Error::other("log registry lock poisoned"))?
        .push(LogFile { id, file });
    Ok(LogGuard { id })
}

struct BroadcastWriter;

struct BroadcastWriterGuard;

impl<'a> MakeWriter<'a> for BroadcastWriter {
    type Writer = BroadcastWriterGuard;

    fn make_writer(&'a self) -> Self::Writer {
        BroadcastWriterGuard
    }
}

impl Write for BroadcastWriterGuard {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let _ = io::stderr().write_all(buf);
        if let Ok(mut files) = registry().files.lock() {
            for entry in files.iter_mut() {
                let _ = entry.file.write_all(buf);
                let _ = entry.file.flush();
            }
        }
        Ok(buf.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        let _ = io::stderr().flush();
        if let Ok(mut files) = registry().files.lock() {
            for entry in files.iter_mut() {
                let _ = entry.file.flush();
            }
        }
        Ok(())
    }
}
