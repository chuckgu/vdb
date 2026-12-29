//! Shared by the internal verification benchmarks and the CLI process tests.
use serde_json::json;
use std::{
    env, fs,
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

pub struct Run {
    pub dir: PathBuf,
    pub full: bool,
}

impl Run {
    pub fn start(name: &str) -> Self {
        let full = env::var_os("VDB_BENCH_FULL").as_deref() == Some("1".as_ref());
        let root = env::var_os("VDB_BENCH_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| {
                let stamp = SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .unwrap()
                    .as_nanos();
                Path::new(env!("CARGO_MANIFEST_DIR"))
                    .join(format!("../../target/benchmarks/{stamp}"))
            });
        fs::create_dir_all(&root).unwrap();
        let dir = root.join(name);
        // Some tests remove DB files after the audit. Never reuse an existing directory.
        fs::create_dir(&dir).unwrap_or_else(|e| panic!("expected fresh {}: {e}", dir.display()));
        let metadata = json!({
            "workload":name, "full":full, "vdb":env!("CARGO_PKG_VERSION"),
            "os":env::consts::OS, "arch":env::consts::ARCH,
            "debug_assertions":cfg!(debug_assertions)
        });
        fs::write(
            dir.join("environment.json"),
            serde_json::to_vec_pretty(&metadata).unwrap(),
        )
        .unwrap();
        println!(
            "{} results in {}",
            if full { "Full" } else { "Smoke" },
            dir.display()
        );
        Self { dir, full }
    }
}
