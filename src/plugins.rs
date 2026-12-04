use std::{
    fs::{self, OpenOptions},
    io::{self, Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::mpsc,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    thread,
    time::{Duration, Instant},
};

use serde::{Deserialize, Serialize};

pub const MAX_PLUGIN_PACKAGE_BYTES: u64 = 1024 * 1024;
const MAX_PLUGIN_SOURCE_BYTES: usize = 512 * 1024;
const MAX_PLUGIN_REQUEST_BYTES: usize = 2 * 1024;
const MAX_PLUGIN_OUTPUT_BYTES: usize = 64 * 1024;
const PLUGIN_TIMEOUT: Duration = Duration::from_secs(15);
const PLUGIN_OUTPUT_DRAIN_TIMEOUT: Duration = Duration::from_secs(1);

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct PluginManifest {
    pub format_version: u32,
    pub id: String,
    pub name: String,
    pub description: String,
    pub language: String,
    pub runtime: String,
    #[serde(default)]
    pub runtime_args: Vec<String>,
    pub entrypoint: String,
    pub source: String,
}

#[derive(Clone)]
pub struct PluginRecord {
    pub manifest: PluginManifest,
    pub package_path: PathBuf,
}

pub struct PluginLoadResult {
    pub plugins: Vec<PluginRecord>,
    pub errors: Vec<String>,
}

#[derive(Deserialize)]
struct PluginResponse {
    text: String,
}

pub fn validate_manifest(manifest: &PluginManifest) -> Result<(), String> {
    if manifest.format_version != 1 {
        return Err(format!(
            "Unsupported plugin format version: {}.",
            manifest.format_version
        ));
    }
    if !valid_plugin_id(&manifest.id) {
        return Err(
            "Plugin IDs must use 1–64 lowercase letters, digits, hyphens, underscores, or dots, and start with a letter or digit."
                .to_owned(),
        );
    }
    if !valid_label(&manifest.name, 80) {
        return Err("Plugin names must contain 1–80 printable characters.".to_owned());
    }
    if !valid_label(&manifest.description, 500) {
        return Err("Plugin descriptions must contain 1–500 printable characters.".to_owned());
    }
    if !valid_label(&manifest.language, 40) {
        return Err("Plugin language must contain 1–40 printable characters.".to_owned());
    }
    if manifest.runtime.trim().is_empty()
        || manifest.runtime.len() > 1024
        || manifest.runtime.chars().any(char::is_control)
    {
        return Err("Plugin runtime must be a non-empty executable name or path.".to_owned());
    }
    if manifest.runtime_args.len() > 16
        || manifest
            .runtime_args
            .iter()
            .any(|arg| arg.len() > 1024 || arg.chars().any(char::is_control))
    {
        return Err("Plugin runtime arguments exceed the allowed limits.".to_owned());
    }
    if !valid_entrypoint(&manifest.entrypoint) {
        return Err(
            "Plugin entrypoint must be a plain filename with a short extension.".to_owned(),
        );
    }
    if manifest.source.is_empty() || manifest.source.len() > MAX_PLUGIN_SOURCE_BYTES {
        return Err(format!(
            "Plugin source must contain 1–{} bytes.",
            MAX_PLUGIN_SOURCE_BYTES
        ));
    }
    Ok(())
}

pub fn import_plugin(package_path: &Path, plugin_dir: &Path) -> Result<PluginRecord, String> {
    let metadata = fs::symlink_metadata(package_path)
        .map_err(|error| format!("Could not inspect plugin file: {error}"))?;
    if !metadata.file_type().is_file() || metadata.len() > MAX_PLUGIN_PACKAGE_BYTES {
        return Err(format!(
            "Choose a regular .aiplugin file no larger than {} MiB.",
            MAX_PLUGIN_PACKAGE_BYTES / (1024 * 1024)
        ));
    }
    if package_path
        .extension()
        .and_then(|extension| extension.to_str())
        .is_none_or(|extension| !extension.eq_ignore_ascii_case("aiplugin"))
    {
        return Err("Plugin files must use the .aiplugin extension.".to_owned());
    }

    let contents = fs::read(package_path)
        .map_err(|error| format!("Could not read the plugin file: {error}"))?;
    let manifest = parse_manifest(&contents)?;
    fs::create_dir_all(plugin_dir)
        .map_err(|error| format!("Could not create the plugin directory: {error}"))?;
    let installed_path = plugin_dir.join(format!("{}.aiplugin", manifest.id));
    let mut installed = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&installed_path)
        .map_err(|error| {
            if error.kind() == io::ErrorKind::AlreadyExists {
                format!(
                    "A plugin with ID “{}” is already installed. Remove it before importing an update.",
                    manifest.id
                )
            } else {
                format!("Could not install the plugin: {error}")
            }
        })?;
    if let Err(error) = installed.write_all(&contents) {
        let _ = fs::remove_file(&installed_path);
        return Err(format!("Could not finish installing the plugin: {error}"));
    }
    installed
        .sync_all()
        .map_err(|error| format!("Could not save the plugin file: {error}"))?;

    Ok(PluginRecord {
        manifest,
        package_path: installed_path,
    })
}

pub fn load_plugins(plugin_dir: &Path) -> Result<PluginLoadResult, String> {
    let entries = match fs::read_dir(plugin_dir) {
        Ok(entries) => entries,
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            return Ok(PluginLoadResult {
                plugins: Vec::new(),
                errors: Vec::new(),
            });
        }
        Err(error) => {
            return Err(format!(
                "Could not read plugin directory {}: {error}",
                plugin_dir.display()
            ));
        }
    };

    let mut plugins = Vec::new();
    let mut errors = Vec::new();
    for entry in entries {
        let entry = entry.map_err(|error| format!("Could not list installed plugins: {error}"))?;
        let path = entry.path();
        if path
            .extension()
            .and_then(|extension| extension.to_str())
            .is_none_or(|extension| !extension.eq_ignore_ascii_case("aiplugin"))
        {
            continue;
        }
        let metadata = fs::symlink_metadata(&path)
            .map_err(|error| format!("Could not inspect {}: {error}", path.display()))?;
        if !metadata.file_type().is_file() || metadata.len() > MAX_PLUGIN_PACKAGE_BYTES {
            errors.push(format!(
                "Skipped {} because it is not a regular plugin file within the size limit.",
                path.display()
            ));
            continue;
        }
        let contents = fs::read(&path)
            .map_err(|error| format!("Could not read {}: {error}", path.display()))?;
        match parse_manifest(&contents) {
            Ok(manifest) => plugins.push(PluginRecord {
                manifest,
                package_path: path,
            }),
            Err(error) => errors.push(format!(
                "Skipped invalid plugin {}: {error}",
                path.display()
            )),
        }
    }
    plugins.sort_by(|left, right| {
        left.manifest
            .name
            .to_lowercase()
            .cmp(&right.manifest.name.to_lowercase())
    });
    Ok(PluginLoadResult { plugins, errors })
}

pub fn run_plugin(
    plugin: &PluginRecord,
    request: &str,
    plugin_dir: &Path,
    cancel_flag: Arc<AtomicBool>,
) -> Result<String, String> {
    validate_manifest(&plugin.manifest)?;
    if cancel_flag.load(Ordering::Acquire) {
        return Err("Safe Mode blocked plugin execution.".to_owned());
    }
    if request.trim().is_empty() || request.len() > MAX_PLUGIN_REQUEST_BYTES {
        return Err("Plugin input must contain 1–2,048 bytes.".to_owned());
    }

    let runtime_dir = plugin_dir.join(&plugin.manifest.id);
    fs::create_dir_all(&runtime_dir)
        .map_err(|error| format!("Could not prepare plugin files: {error}"))?;
    let script_path = runtime_dir.join(&plugin.manifest.entrypoint);
    match fs::symlink_metadata(&script_path) {
        Ok(metadata) if metadata.file_type().is_file() => {}
        Ok(_) => return Err("The plugin entrypoint is not a regular file.".to_owned()),
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        Err(error) => return Err(format!("Could not inspect the plugin entrypoint: {error}")),
    }
    fs::write(&script_path, plugin.manifest.source.as_bytes())
        .map_err(|error| format!("Could not prepare plugin script: {error}"))?;

    let input = serde_json::to_vec(&serde_json::json!({
        "plugin_id": plugin.manifest.id,
        "request": request,
    }))
    .map_err(|error| format!("Could not encode plugin input: {error}"))?;
    let mut command = Command::new(&plugin.manifest.runtime);
    command
        .args(&plugin.manifest.runtime_args)
        .arg(&script_path)
        .current_dir(&runtime_dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hide_console_window(&mut command);
    let mut child = command
        .spawn()
        .map_err(|error| format!("Could not start plugin runtime: {error}"))?;
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "Could not capture plugin output.".to_owned())?;
    let stderr = child
        .stderr
        .take()
        .ok_or_else(|| "Could not capture plugin errors.".to_owned())?;
    let (stdout_sender, stdout_receiver) = mpsc::channel();
    thread::spawn(move || {
        let _ = stdout_sender.send(read_limited(stdout, MAX_PLUGIN_OUTPUT_BYTES));
    });
    let (stderr_sender, stderr_receiver) = mpsc::channel();
    thread::spawn(move || {
        let _ = stderr_sender.send(read_limited(stderr, MAX_PLUGIN_OUTPUT_BYTES));
    });

    let mut stdin = child
        .stdin
        .take()
        .ok_or_else(|| "Could not provide plugin input.".to_owned())?;
    if let Err(error) = stdin.write_all(&input) {
        let _ = child.kill();
        let _ = child.wait();
        return Err(format!("Could not send input to the plugin: {error}"));
    }
    drop(stdin);

    let started = Instant::now();
    let status = loop {
        if cancel_flag.load(Ordering::Acquire) {
            let _ = child.kill();
            let _ = child.wait();
            return Err("Safe Mode was enabled; the plugin process was stopped.".to_owned());
        }
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) if started.elapsed() < PLUGIN_TIMEOUT => {
                thread::sleep(Duration::from_millis(50));
            }
            Ok(None) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err("Plugin timed out after 15 seconds and was stopped.".to_owned());
            }
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("Could not monitor plugin process: {error}"));
            }
        }
    };

    let (stdout, stdout_truncated) = stdout_receiver
        .recv_timeout(PLUGIN_OUTPUT_DRAIN_TIMEOUT)
        .map_err(|error| format!("Plugin output stream did not close: {error}"))?
        .map_err(|error| format!("Could not read plugin output: {error}"))?;
    let (stderr, _) = stderr_receiver
        .recv_timeout(PLUGIN_OUTPUT_DRAIN_TIMEOUT)
        .map_err(|error| format!("Plugin error stream did not close: {error}"))?
        .map_err(|error| format!("Could not read plugin errors: {error}"))?;
    if stdout_truncated {
        return Err("Plugin output exceeded the 64 KiB limit.".to_owned());
    }
    if !status.success() {
        let details = String::from_utf8_lossy(&stderr).trim().to_owned();
        return Err(if details.is_empty() {
            format!("Plugin exited with {status}.")
        } else {
            format!("Plugin failed: {details}")
        });
    }
    let response: PluginResponse = serde_json::from_slice(&stdout)
        .map_err(|error| format!("Plugin returned invalid JSON: {error}"))?;
    if response.text.len() > MAX_PLUGIN_OUTPUT_BYTES {
        return Err("Plugin response text exceeded the 64 KiB limit.".to_owned());
    }
    Ok(response.text)
}

fn parse_manifest(contents: &[u8]) -> Result<PluginManifest, String> {
    if contents.len() > MAX_PLUGIN_PACKAGE_BYTES as usize {
        return Err("Plugin package exceeds the 1 MiB size limit.".to_owned());
    }
    let manifest: PluginManifest = serde_json::from_slice(contents)
        .map_err(|error| format!("Invalid plugin JSON: {error}"))?;
    validate_manifest(&manifest)?;
    Ok(manifest)
}

fn valid_plugin_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 64
        && id.bytes().enumerate().all(|(index, byte)| {
            byte.is_ascii_lowercase()
                || byte.is_ascii_digit()
                || (index > 0 && matches!(byte, b'-' | b'_' | b'.'))
        })
}

fn valid_label(value: &str, max_chars: usize) -> bool {
    let trimmed = value.trim();
    !trimmed.is_empty()
        && trimmed.chars().count() <= max_chars
        && !trimmed.chars().any(char::is_control)
}

fn valid_entrypoint(entrypoint: &str) -> bool {
    let mut parts = entrypoint.split('.');
    let Some(stem) = parts.next() else {
        return false;
    };
    let Some(extension) = parts.next() else {
        return false;
    };
    parts.next().is_none()
        && !stem.is_empty()
        && stem.len() <= 64
        && extension.len() <= 12
        && stem
            .bytes()
            .chain(extension.bytes())
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'))
        && !entrypoint.contains(['/', '\\', ':'])
}

fn read_limited(mut reader: impl Read, limit: usize) -> io::Result<(Vec<u8>, bool)> {
    let mut output = Vec::new();
    let mut truncated = false;
    let mut buffer = [0; 4096];
    loop {
        let bytes_read = reader.read(&mut buffer)?;
        if bytes_read == 0 {
            break;
        }
        let remaining = limit.saturating_sub(output.len());
        output.extend_from_slice(&buffer[..bytes_read.min(remaining)]);
        truncated |= bytes_read > remaining;
    }
    Ok((output, truncated))
}

#[cfg(windows)]
fn hide_console_window(command: &mut Command) {
    use std::os::windows::process::CommandExt;
    command.creation_flags(0x08000000);
}

#[cfg(not(windows))]
fn hide_console_window(_: &mut Command) {}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn manifest() -> PluginManifest {
        PluginManifest {
            format_version: 1,
            id: "hello-world".to_owned(),
            name: "Hello World".to_owned(),
            description: "Returns a message for the assistant.".to_owned(),
            language: "python".to_owned(),
            runtime: "python".to_owned(),
            runtime_args: Vec::new(),
            entrypoint: "main.py".to_owned(),
            source: "import json, sys\nrequest = json.load(sys.stdin)\nprint(json.dumps({'text': request['request']}))\n".to_owned(),
        }
    }

    fn temporary_directory() -> PathBuf {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        std::env::temp_dir().join(format!(
            "ai-buddy-plugin-test-{}-{unique}",
            std::process::id()
        ))
    }

    #[test]
    fn validates_plugin_manifest_and_rejects_unsafe_paths() {
        let mut plugin = manifest();
        assert!(validate_manifest(&plugin).is_ok());

        plugin.entrypoint = "..\\outside.py".to_owned();
        assert!(validate_manifest(&plugin).is_err());
        plugin.entrypoint = "main.py".to_owned();
        plugin.id = "../outside".to_owned();
        assert!(validate_manifest(&plugin).is_err());
    }

    #[test]
    fn imports_and_loads_a_plugin_package() {
        let root = temporary_directory();
        fs::create_dir_all(&root).unwrap();
        let package_path = root.join("hello.aiplugin");
        fs::write(&package_path, serde_json::to_vec(&manifest()).unwrap()).unwrap();

        let plugin_dir = root.join("plugins");
        let installed = import_plugin(&package_path, &plugin_dir).unwrap();
        let loaded = load_plugins(&plugin_dir).unwrap();
        assert_eq!(installed.manifest.id, "hello-world");
        assert_eq!(loaded.plugins.len(), 1);
        assert_eq!(loaded.plugins[0].manifest.name, "Hello World");

        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn example_plugin_package_matches_the_current_format() {
        let package = include_bytes!("../examples/hello_world.aiplugin");
        let parsed = parse_manifest(package).unwrap();
        assert_eq!(parsed.id, "hello-world");
    }

    #[test]
    fn safe_mode_cancellation_prevents_starting_a_plugin() {
        let root = temporary_directory();
        let result = run_plugin(
            &PluginRecord {
                manifest: manifest(),
                package_path: root.join("hello-world.aiplugin"),
            },
            "test input",
            &root,
            Arc::new(AtomicBool::new(true)),
        );
        assert!(result.unwrap_err().contains("Safe Mode"));
        assert!(!root.exists());
    }

    #[test]
    fn runs_a_script_through_its_installed_language_runtime() {
        let root = temporary_directory();
        fs::create_dir_all(&root).unwrap();
        let mut plugin = manifest();
        let python = if Command::new("python").arg("--version").output().is_ok() {
            "python"
        } else {
            "python3"
        };
        plugin.runtime = python.to_owned();

        let result = run_plugin(
            &PluginRecord {
                manifest: plugin,
                package_path: root.join("hello-world.aiplugin"),
            },
            "test input",
            &root,
            Arc::new(AtomicBool::new(false)),
        )
        .unwrap();
        assert_eq!(result, "test input");

        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn drains_excess_output_without_retaining_it() {
        let data = vec![b'x'; 20];
        let (output, truncated) = read_limited(data.as_slice(), 8).unwrap();
        assert_eq!(output.len(), 8);
        assert!(truncated);
    }
}
