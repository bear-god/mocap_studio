use mocap_server::config::Config;
use mocap_server::server::start_server;

#[tokio::main]
async fn main() {
    let config = match Config::from_env() {
        Ok(config) => config,
        Err(err) => {
            eprintln!("mocap-server: configuration error: {err}");
            std::process::exit(1);
        }
    };
    let handle = match start_server(config).await {
        Ok(handle) => handle,
        Err(err) => {
            eprintln!("mocap-server: startup failed: {err}");
            std::process::exit(1);
        }
    };
    wait_for_signal().await;
    handle.shutdown().await;
}

async fn wait_for_signal() {
    #[cfg(unix)]
    {
        use tokio::signal::unix::{signal, SignalKind};
        let mut terminate = match signal(SignalKind::terminate()) {
            Ok(stream) => stream,
            Err(_) => {
                let _ = tokio::signal::ctrl_c().await;
                return;
            }
        };
        tokio::select! {
            _ = tokio::signal::ctrl_c() => {}
            _ = terminate.recv() => {}
        }
    }
    #[cfg(not(unix))]
    {
        let _ = tokio::signal::ctrl_c().await;
    }
}
