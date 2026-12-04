use std::{
    collections::{HashMap, HashSet},
    ffi::OsStr,
    fs,
    path::{Path, PathBuf},
    process::{Command, Output},
    time::{SystemTime, UNIX_EPOCH},
};

use serde::Deserialize;

const PIPER_PACKAGE_VERSION: &str = "1.8.0";
const HUGGING_FACE_BASE: &str = "https://huggingface.co/rhasspy/piper-voices";
const MAX_MODEL_BYTES: u64 = 512 * 1024 * 1024;
const MAX_CONFIG_BYTES: u64 = 2 * 1024 * 1024;
const MAX_CARD_BYTES: u64 = 1024 * 1024;
const MAX_CATALOG_PAGES: usize = 64;
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x08000000;
#[cfg(windows)]
const FETCH_JSON_SCRIPT: &str = "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false); $headers=@{'User-Agent'='AI-Buddy'}; $response=Invoke-WebRequest -UseBasicParsing -Uri $env:AI_BUDDY_URL -Headers $headers; $next=$null; $link=[string]$response.Headers['Link']; if ($link -match '<([^>]+)>;\\s*rel=\"next\"') { $next=$Matches[1] }; ConvertTo-Json -InputObject @{content=$response.Content; next=$next} -Depth 4 -Compress";
#[cfg(windows)]
const DOWNLOAD_FILE_SCRIPT: &str = "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri $env:AI_BUDDY_URL -OutFile $env:AI_BUDDY_OUTPUT";
#[cfg(windows)]
const SHA256_FILE_SCRIPT: &str = "$ErrorActionPreference='Stop'; (Get-FileHash -LiteralPath $env:AI_BUDDY_FILE -Algorithm SHA256).Hash";
#[cfg(windows)]
const PLAY_WAV_SCRIPT: &str = "$ErrorActionPreference='Stop'; $player=New-Object System.Media.SoundPlayer($env:AI_BUDDY_WAV); $player.Load(); $player.PlaySync(); $player.Dispose()";
#[cfg(target_os = "linux")]
const FETCH_JSON_SCRIPT: &str = "import json, os, re, urllib.request\nrequest = urllib.request.Request(os.environ['AI_BUDDY_URL'], headers={'User-Agent': 'AI-Buddy'})\nwith urllib.request.urlopen(request, timeout=30) as response:\n    content = response.read().decode('utf-8')\n    link = response.headers.get('Link', '')\nmatch = re.search(r'<([^>]+)>;\\s*rel=\"next\"', link)\nprint(json.dumps({'content': content, 'next': match.group(1) if match else None}))\n";
#[cfg(target_os = "linux")]
const DOWNLOAD_FILE_SCRIPT: &str = "import os, urllib.request\nrequest = urllib.request.Request(os.environ['AI_BUDDY_URL'], headers={'User-Agent': 'AI-Buddy'})\nsize = 0\nwith urllib.request.urlopen(request, timeout=60) as response, open(os.environ['AI_BUDDY_OUTPUT'], 'wb') as output:\n    while True:\n        chunk = response.read(1024 * 1024)\n        if not chunk:\n            break\n        size += len(chunk)\n        if size > 514 * 1024 * 1024:\n            raise ValueError('Downloaded file exceeds the safe size limit.')\n        output.write(chunk)\n";
#[cfg(target_os = "linux")]
const SHA256_FILE_SCRIPT: &str = "import hashlib, os\nhasher = hashlib.sha256()\nwith open(os.environ['AI_BUDDY_FILE'], 'rb') as file:\n    for chunk in iter(lambda: file.read(1024 * 1024), b''):\n        hasher.update(chunk)\nprint(hasher.hexdigest())\n";
const PIPER_SYNTHESIS_SCRIPT: &str = "import sys, wave\nfrom piper import PiperVoice, SynthesisConfig\nvoice = PiperVoice.load(sys.argv[1])\nwith wave.open(sys.argv[2], 'wb') as output:\n    voice.synthesize_wav(sys.argv[3], output, syn_config=SynthesisConfig(length_scale=float(sys.argv[4])))\n";

#[derive(Clone, Debug)]
pub struct PiperVoice {
    pub id: String,
    pub locale: String,
    pub quality: String,
    pub model_size: u64,
    config_size: u64,
    card_size: u64,
    model_path: String,
    model_sha256: String,
    config_path: String,
    card_path: String,
}

impl PiperVoice {
    pub fn model_card_url(&self) -> String {
        format!("{HUGGING_FACE_BASE}/blob/main/{}", self.card_path)
    }

    pub fn model_size_label(&self) -> String {
        if self.model_size >= 1024 * 1024 * 1024 {
            format!(
                "{:.1} GB",
                self.model_size as f64 / (1024.0 * 1024.0 * 1024.0)
            )
        } else {
            format!("{:.0} MB", self.model_size as f64 / (1024.0 * 1024.0))
        }
    }
}

#[derive(Deserialize)]
struct HubEntry {
    #[serde(rename = "type")]
    kind: String,
    path: String,
    size: u64,
    #[serde(default)]
    lfs: Option<LfsEntry>,
}

#[derive(Deserialize)]
struct LfsEntry {
    oid: String,
}

#[derive(Deserialize)]
struct CatalogPage {
    content: String,
    next: Option<String>,
}

pub fn fetch_catalog() -> Result<Vec<PiperVoice>, String> {
    let mut entries = HashMap::new();
    for locale in ["en_US", "en_GB"] {
        let mut next_url = Some(format!(
            "https://huggingface.co/api/models/rhasspy/piper-voices/tree/main/en/{locale}?recursive=true&expand=true&limit=100"
        ));
        let mut page_count = 0;
        while let Some(url) = next_url.take() {
            if !url.starts_with("https://huggingface.co/api/models/rhasspy/piper-voices/tree/main/")
            {
                return Err("The Piper catalog returned an unexpected page URL.".to_owned());
            }
            if page_count >= MAX_CATALOG_PAGES {
                return Err("The Piper catalog exceeded the safe pagination limit.".to_owned());
            }
            page_count += 1;
            let response =
                platform_script_output(FETCH_JSON_SCRIPT, &[("AI_BUDDY_URL", OsStr::new(&url))])?;
            check_output(&response, "Could not load the Piper voice catalog")?;
            let page = parse_catalog_page(&response.stdout)?;
            let files = parse_hub_entries(&page.content)?;
            for entry in files {
                if entry.kind == "file" {
                    entries.insert(entry.path.clone(), entry);
                }
            }
            next_url = page.next;
        }
    }

    build_catalog(entries)
}

fn parse_catalog_page(json: &[u8]) -> Result<CatalogPage, String> {
    serde_json::from_slice(json).map_err(|error| format!("Invalid Piper catalog page: {error}"))
}

fn parse_hub_entries(json: &str) -> Result<Vec<HubEntry>, String> {
    serde_json::from_str(json).map_err(|error| format!("Invalid Piper catalog response: {error}"))
}

fn build_catalog(entries: HashMap<String, HubEntry>) -> Result<Vec<PiperVoice>, String> {
    let paths: HashSet<&str> = entries.keys().map(String::as_str).collect();
    let mut catalog = Vec::new();

    for model in entries.values() {
        if !model.path.ends_with(".onnx") || model.size == 0 || model.size > MAX_MODEL_BYTES {
            continue;
        }
        let parts: Vec<&str> = model.path.split('/').collect();
        if parts.len() != 5
            || parts[0] != "en"
            || !matches!(parts[1], "en_US" | "en_GB")
            || !is_safe_segment(parts[2])
            || !matches!(parts[3], "low" | "medium" | "high" | "x_low")
        {
            continue;
        }

        let Some(id) = parts[4].strip_suffix(".onnx") else {
            continue;
        };
        if !is_safe_voice_id(id) {
            continue;
        }
        if !id.starts_with(&format!("{}-", parts[1])) || !id.ends_with(&format!("-{}", parts[3])) {
            continue;
        }

        let Some(parent) = model.path.rsplit_once('/') else {
            continue;
        };
        let config_path = format!("{}.json", model.path);
        let card_path = format!("{}/MODEL_CARD", parent.0);
        let (Some(config), Some(card)) = (entries.get(&config_path), entries.get(&card_path))
        else {
            continue;
        };
        if !paths.contains(config.path.as_str()) || !paths.contains(card.path.as_str()) {
            continue;
        }
        if config.size == 0
            || config.size > MAX_CONFIG_BYTES
            || card.size == 0
            || card.size > MAX_CARD_BYTES
        {
            continue;
        }
        let Some(lfs) = model.lfs.as_ref() else {
            continue;
        };
        if !is_sha256(&lfs.oid) {
            continue;
        }

        catalog.push(PiperVoice {
            id: id.to_owned(),
            locale: parts[1].to_owned(),
            quality: parts[3].to_owned(),
            model_size: model.size,
            config_size: config.size,
            card_size: card.size,
            model_path: model.path.clone(),
            model_sha256: lfs.oid.to_ascii_lowercase(),
            config_path,
            card_path,
        });
    }

    catalog.sort_by(|left, right| left.locale.cmp(&right.locale).then(left.id.cmp(&right.id)));
    if catalog.is_empty() {
        return Err("The Piper catalog contained no usable English voices.".to_owned());
    }
    Ok(catalog)
}

pub fn installed_voice_ids(app_dir: &Path) -> Result<HashSet<String>, String> {
    let voices_dir = app_dir.join("voices");
    let root_metadata = match fs::symlink_metadata(&voices_dir) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(HashSet::new()),
        Err(error) => {
            return Err(format!(
                "Could not inspect the local voice folder {}: {error}",
                voices_dir.display()
            ));
        }
    };
    if root_metadata.file_type().is_symlink() || !root_metadata.is_dir() {
        return Err("The local voice folder is not a regular folder.".to_owned());
    }
    let entries = match fs::read_dir(&voices_dir) {
        Ok(entries) => entries,
        Err(error) => {
            return Err(format!(
                "Could not read the local voice folder {}: {error}",
                voices_dir.display()
            ));
        }
    };

    let mut installed = HashSet::new();
    for entry in entries {
        let entry = entry.map_err(|error| format!("Could not inspect local voices: {error}"))?;
        let metadata = entry
            .file_type()
            .map_err(|error| format!("Could not inspect {}: {error}", entry.path().display()))?;
        let Some(id) = entry.file_name().to_str().map(str::to_owned) else {
            continue;
        };
        if !metadata.is_dir() || metadata.is_symlink() || !is_safe_voice_id(&id) {
            continue;
        }
        let folder = entry.path();
        if folder.join(format!("{id}.onnx")).is_file()
            && folder.join(format!("{id}.onnx.json")).is_file()
            && folder.join("MODEL_CARD").is_file()
        {
            installed.insert(id);
        }
    }
    Ok(installed)
}

pub fn install_engine(app_dir: &Path) -> Result<(), String> {
    let runtime_dir = app_dir.join("piper-runtime");
    fs::create_dir_all(app_dir)
        .map_err(|error| format!("Could not create {}: {error}", app_dir.display()))?;
    let system_python = find_python()?;
    let venv = run_command(
        Command::new(&system_python)
            .args(["-m", "venv"])
            .arg(&runtime_dir),
        "Could not create the user-local Piper Python environment",
    )?;
    check_output(
        &venv,
        "Could not create the user-local Piper Python environment",
    )?;

    let runtime_python = runtime_python(&runtime_dir);
    let install = run_command(
        Command::new(&runtime_python).args([
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            &format!("piper-tts=={PIPER_PACKAGE_VERSION}"),
        ]),
        "Could not install Piper",
    )?;
    check_output(&install, "Could not install Piper")?;

    let verify = run_command(
        Command::new(&runtime_python).args(["-c", "import piper; print(piper.__file__)"]),
        "Could not verify the Piper installation",
    )?;
    check_output(&verify, "Could not verify the Piper installation")?;
    Ok(())
}

pub fn engine_installed(app_dir: &Path) -> bool {
    let python = runtime_python(&app_dir.join("piper-runtime"));
    if !python.is_file() {
        return false;
    }
    run_command(
        Command::new(python).args(["-c", "import piper"]),
        "Could not verify Piper",
    )
    .map(|output| output.status.success())
    .unwrap_or(false)
}

fn find_python() -> Result<PathBuf, String> {
    #[cfg(windows)]
    for (program, args) in [
        (
            "python.exe",
            vec![
                "-c",
                "import sys; print(sys.executable if sys.version_info >= (3, 9) else '')",
            ],
        ),
        (
            "py.exe",
            vec![
                "-3",
                "-c",
                "import sys; print(sys.executable if sys.version_info >= (3, 9) else '')",
            ],
        ),
    ] {
        let output = match run_command(
            Command::new(program).args(args),
            "Could not find Python 3.9 or newer",
        ) {
            Ok(output) if output.status.success() => output,
            _ => continue,
        };
        let path = String::from_utf8_lossy(&output.stdout).trim().to_owned();
        if !path.is_empty() {
            return Ok(PathBuf::from(path));
        }
    }
    #[cfg(target_os = "linux")]
    for program in ["python3", "python"] {
        let output = match run_command(
            Command::new(program).args([
                "-c",
                "import sys; print(sys.executable if sys.version_info >= (3, 9) else '')",
            ]),
            "Could not find Python 3.9 or newer",
        ) {
            Ok(output) if output.status.success() => output,
            _ => continue,
        };
        let path = String::from_utf8_lossy(&output.stdout).trim().to_owned();
        if !path.is_empty() {
            return Ok(PathBuf::from(path));
        }
    }
    #[cfg(windows)]
    let message = "Python 3.9 or newer is required for downloadable Piper voices. Install Python for your Windows user account, then retry; administrator access is not needed.";
    #[cfg(target_os = "linux")]
    let message = "Python 3.9 or newer is required for downloadable Piper voices. Install Python 3 and its venv package, then retry.";
    Err(message.to_owned())
}

fn runtime_python(runtime_dir: &Path) -> PathBuf {
    #[cfg(windows)]
    return runtime_dir.join("Scripts").join("python.exe");
    #[cfg(target_os = "linux")]
    return runtime_dir.join("bin").join("python");
}

pub fn download_voice(app_dir: &Path, voice: &PiperVoice) -> Result<(), String> {
    if !is_safe_voice_id(&voice.id)
        || !voice.model_path.ends_with(&format!("/{}.onnx", voice.id))
        || !voice
            .config_path
            .ends_with(&format!("/{}.onnx.json", voice.id))
        || !voice.card_path.ends_with("/MODEL_CARD")
        || !is_sha256(&voice.model_sha256)
        || voice.model_size == 0
        || voice.model_size > MAX_MODEL_BYTES
    {
        return Err("The selected Piper voice metadata is invalid.".to_owned());
    }
    let folder = app_dir.join("voices").join(&voice.id);
    ensure_voice_root(app_dir, true)?;
    fs::create_dir_all(&folder)
        .map_err(|error| format!("Could not create the voice folder: {error}"))?;

    let model_file = folder.join(format!("{}.onnx", voice.id));
    let config_file = folder.join(format!("{}.onnx.json", voice.id));
    let card_file = folder.join("MODEL_CARD");
    let model_temp = folder.join(format!("{}.onnx.download", voice.id));
    let config_temp = folder.join(format!("{}.onnx.json.download", voice.id));
    let card_temp = folder.join("MODEL_CARD.download");

    let result = (|| {
        let base = format!("{HUGGING_FACE_BASE}/resolve/main/");
        download_file(
            &format!("{base}{}?download=true", voice.card_path),
            &card_temp,
        )?;
        download_file(
            &format!("{base}{}?download=true", voice.config_path),
            &config_temp,
        )?;
        download_file(
            &format!("{base}{}?download=true", voice.model_path),
            &model_temp,
        )?;

        verify_file_size(&config_temp, voice.config_size, "voice configuration")?;
        verify_file_size(&card_temp, voice.card_size, "voice model card")?;
        let model_size = fs::metadata(&model_temp)
            .map_err(|error| format!("Could not verify the downloaded voice model: {error}"))?
            .len();
        if model_size != voice.model_size {
            return Err(format!(
                "Voice model size verification failed (expected {} bytes, received {model_size}).",
                voice.model_size
            ));
        }
        let actual_hash = sha256_file(&model_temp)?;
        if actual_hash != voice.model_sha256 {
            return Err("Voice model checksum verification failed.".to_owned());
        }

        replace_file(&card_temp, &card_file)?;
        replace_file(&config_temp, &config_file)?;
        replace_file(&model_temp, &model_file)?;
        Ok(())
    })();

    for temporary in [&model_temp, &config_temp, &card_temp] {
        if temporary.exists() {
            fs::remove_file(temporary).map_err(|error| {
                format!(
                    "Could not remove temporary voice file {}: {error}",
                    temporary.display()
                )
            })?;
        }
    }
    if let Err(error) = result {
        return Err(error);
    }
    Ok(())
}

fn download_file(url: &str, path: &Path) -> Result<(), String> {
    let output_path = path.as_os_str();
    let output = platform_script_output(
        DOWNLOAD_FILE_SCRIPT,
        &[
            ("AI_BUDDY_URL", OsStr::new(url)),
            ("AI_BUDDY_OUTPUT", output_path),
        ],
    )?;
    check_output(&output, "Could not download the Piper voice file")
}

fn sha256_file(path: &Path) -> Result<String, String> {
    let output =
        platform_script_output(SHA256_FILE_SCRIPT, &[("AI_BUDDY_FILE", path.as_os_str())])?;
    check_output(&output, "Could not verify the Piper voice checksum")?;
    Ok(String::from_utf8_lossy(&output.stdout)
        .trim()
        .to_ascii_lowercase())
}

fn replace_file(source: &Path, destination: &Path) -> Result<(), String> {
    if destination.exists() {
        fs::remove_file(destination).map_err(|error| {
            format!(
                "Could not replace the existing voice file {}: {error}",
                destination.display()
            )
        })?;
    }
    fs::rename(source, destination).map_err(|error| {
        format!(
            "Could not finish saving the voice file {}: {error}",
            destination.display()
        )
    })
}

fn verify_file_size(path: &Path, expected: u64, description: &str) -> Result<(), String> {
    let actual = fs::metadata(path)
        .map_err(|error| format!("Could not verify the downloaded {description}: {error}"))?
        .len();
    if actual != expected {
        return Err(format!(
            "The downloaded {description} size did not match the catalog (expected {expected} bytes, received {actual})."
        ));
    }
    Ok(())
}

fn ensure_voice_root(app_dir: &Path, create: bool) -> Result<PathBuf, String> {
    let voices_dir = app_dir.join("voices");
    if create {
        fs::create_dir_all(&voices_dir)
            .map_err(|error| format!("Could not create the local voice folder: {error}"))?;
    }
    let metadata = fs::symlink_metadata(&voices_dir)
        .map_err(|error| format!("Could not inspect the local voice folder: {error}"))?;
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err("The local voice folder is not a regular folder.".to_owned());
    }
    Ok(voices_dir)
}

pub fn remove_voice(app_dir: &Path, id: &str) -> Result<(), String> {
    if !is_safe_voice_id(id) {
        return Err("The selected voice identifier is invalid.".to_owned());
    }
    let voices_dir = ensure_voice_root(app_dir, false)?;
    let folder = voices_dir.join(id);
    let metadata = match fs::symlink_metadata(&folder) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Err("That voice is not installed.".to_owned());
        }
        Err(error) => return Err(format!("Could not inspect the voice folder: {error}")),
    };
    if metadata.file_type().is_symlink() || !metadata.is_dir() {
        return Err("The local voice path is not a regular folder.".to_owned());
    }
    fs::remove_dir_all(&folder)
        .map_err(|error| format!("Could not remove the downloaded voice: {error}"))
}

pub fn synthesize(app_dir: &Path, voice_id: &str, text: &str, rate: i32) -> Result<(), String> {
    if !is_safe_voice_id(voice_id) {
        return Err("The selected Piper voice identifier is invalid.".to_owned());
    }
    let voices_dir = ensure_voice_root(app_dir, false)?;
    let voice_dir = voices_dir.join(voice_id);
    let voice_metadata = fs::symlink_metadata(&voice_dir)
        .map_err(|error| format!("Could not inspect the selected voice: {error}"))?;
    if voice_metadata.file_type().is_symlink() || !voice_metadata.is_dir() {
        return Err("The selected voice path is not a regular folder.".to_owned());
    }
    let model = voice_dir.join(format!("{voice_id}.onnx"));
    let config = voice_dir.join(format!("{voice_id}.onnx.json"));
    if !model.is_file() || !config.is_file() || !voice_dir.join("MODEL_CARD").is_file() {
        return Err("Download this Piper voice before selecting it.".to_owned());
    }
    let python = runtime_python(&app_dir.join("piper-runtime"));
    if !python.is_file() {
        return Err("The local Piper voice engine is not installed.".to_owned());
    }

    let temp_dir = app_dir.join("voice-audio");
    fs::create_dir_all(&temp_dir)
        .map_err(|error| format!("Could not create a temporary audio folder: {error}"))?;
    let nonce = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|error| format!("System clock is invalid: {error}"))?
        .as_nanos();
    let wav_file = temp_dir.join(format!("speech-{}-{nonce}.wav", std::process::id()));
    let length_scale = (1.0 - f64::from(rate.clamp(-5, 5)) * 0.08).to_string();

    let synthesis = run_command(
        Command::new(&python)
            .args(["-c", PIPER_SYNTHESIS_SCRIPT])
            .arg(&model)
            .arg(&wav_file)
            .arg(text)
            .arg(length_scale),
        "Piper could not synthesize speech",
    )
    .and_then(|output| check_output(&output, "Piper could not synthesize speech"));

    if let Err(error) = synthesis {
        if wav_file.exists() {
            fs::remove_file(&wav_file).map_err(|cleanup_error| {
                format!("{error} Temporary audio cleanup also failed: {cleanup_error}")
            })?;
        }
        return Err(error);
    }

    #[cfg(windows)]
    let playback = powershell_output(PLAY_WAV_SCRIPT, &[("AI_BUDDY_WAV", wav_file.as_os_str())])
        .and_then(|output| check_output(&output, "Windows could not play the Piper audio"));
    #[cfg(target_os = "linux")]
    let playback = run_command(
        Command::new("aplay").arg(&wav_file),
        "Could not play the Piper audio (install alsa-utils)",
    )
    .and_then(|output| {
        check_output(
            &output,
            "Could not play the Piper audio (install alsa-utils)",
        )
    });
    let cleanup = fs::remove_file(&wav_file)
        .map_err(|error| format!("Could not remove temporary audio: {error}"));
    match (playback, cleanup) {
        (Ok(()), Ok(())) => Ok(()),
        (Err(error), _) => Err(error),
        (Ok(()), Err(error)) => Err(error),
    }
}

#[cfg(windows)]
fn platform_script_output(script: &str, variables: &[(&str, &OsStr)]) -> Result<Output, String> {
    let mut command = Command::new("powershell.exe");
    command.args([
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        script,
    ]);
    for (name, value) in variables {
        command.env(name, value);
    }
    run_command(&mut command, "Could not start Windows PowerShell")
}

#[cfg(target_os = "linux")]
fn platform_script_output(script: &str, variables: &[(&str, &OsStr)]) -> Result<Output, String> {
    let mut command = Command::new("python3");
    command.args(["-c", script]);
    for (name, value) in variables {
        command.env(name, value);
    }
    run_command(&mut command, "Could not start Python 3")
}

#[cfg(windows)]
fn powershell_output(script: &str, variables: &[(&str, &OsStr)]) -> Result<Output, String> {
    platform_script_output(script, variables)
}

fn run_command(command: &mut Command, failure: &str) -> Result<Output, String> {
    hide_console(command);
    command
        .output()
        .map_err(|error| format!("{failure}: {error}"))
}

fn check_output(output: &Output, failure: &str) -> Result<(), String> {
    if output.status.success() {
        Ok(())
    } else {
        let details = String::from_utf8_lossy(&output.stderr).trim().to_owned();
        Err(if details.is_empty() {
            format!("{failure} (process exited with {}).", output.status)
        } else {
            format!("{failure}: {details}")
        })
    }
}

fn hide_console(command: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(not(windows))]
    let _ = command;
}

fn is_safe_segment(segment: &str) -> bool {
    !segment.is_empty()
        && segment
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'))
}

fn is_safe_voice_id(id: &str) -> bool {
    id.len() <= 80 && is_safe_segment(id)
}

fn is_sha256(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(path: &str, size: u64, hash: Option<&str>) -> HubEntry {
        HubEntry {
            kind: "file".to_owned(),
            path: path.to_owned(),
            size,
            lfs: hash.map(|oid| LfsEntry {
                oid: oid.to_owned(),
            }),
        }
    }

    #[test]
    fn catalog_includes_only_complete_english_voice_models_with_hashes() {
        let hash = "a".repeat(64);
        let mut entries = HashMap::new();
        entries.insert(
            "en/en_US/joe/medium/en_US-joe-medium.onnx".to_owned(),
            entry(
                "en/en_US/joe/medium/en_US-joe-medium.onnx",
                64_000_000,
                Some(&hash),
            ),
        );
        entries.insert(
            "en/en_US/joe/medium/en_US-joe-medium.onnx.json".to_owned(),
            entry("en/en_US/joe/medium/en_US-joe-medium.onnx.json", 500, None),
        );
        entries.insert(
            "en/en_US/joe/medium/MODEL_CARD".to_owned(),
            entry("en/en_US/joe/medium/MODEL_CARD", 400, None),
        );
        entries.insert(
            "en/en_US/unsafe/medium/../../outside.onnx".to_owned(),
            entry(
                "en/en_US/unsafe/medium/../../outside.onnx",
                1000,
                Some(&hash),
            ),
        );
        entries.insert(
            "en/en_US/no_card/medium/en_US-no_card-medium.onnx".to_owned(),
            entry(
                "en/en_US/no_card/medium/en_US-no_card-medium.onnx",
                1000,
                Some(&hash),
            ),
        );
        entries.insert(
            "en/en_US/no_hash/medium/en_US-no_hash-medium.onnx".to_owned(),
            entry(
                "en/en_US/no_hash/medium/en_US-no_hash-medium.onnx",
                1000,
                None,
            ),
        );

        let catalog = build_catalog(entries).unwrap();
        assert_eq!(catalog.len(), 1);
        assert_eq!(catalog[0].id, "en_US-joe-medium");
        assert_eq!(catalog[0].locale, "en_US");
        assert_eq!(catalog[0].model_size_label(), "61 MB");
        assert!(catalog[0].model_card_url().ends_with("/MODEL_CARD"));
    }

    #[test]
    fn catalog_parser_accepts_hugging_face_lfs_metadata() {
        let json = r#"[{"type":"file","path":"en/en_US/joe/medium/en_US-joe-medium.onnx","size":10,"lfs":{"oid":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}}]"#;
        let entries = parse_hub_entries(json).unwrap();
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].size, 10);
        assert!(entries[0].lfs.is_some());
        assert!(parse_hub_entries("not json").is_err());
    }

    #[test]
    fn catalog_page_parser_keeps_the_next_page_url_and_raw_entries() {
        let page: CatalogPage = parse_catalog_page(
            br#"{"content":"[{\"type\":\"file\",\"path\":\"en/en_US/joe/medium/en_US-joe-medium.onnx\",\"size\":10}]","next":"https://huggingface.co/api/models/rhasspy/piper-voices/tree/main/en%2Fen_US?cursor=abc"}"#,
        )
        .unwrap();
        assert!(page.next.unwrap().contains("cursor=abc"));
        assert_eq!(parse_hub_entries(&page.content).unwrap().len(), 1);
        assert!(parse_catalog_page(b"not json").is_err());
    }

    #[test]
    fn voice_ids_and_checksums_are_strictly_validated() {
        assert!(is_safe_voice_id("en_US-joe-medium"));
        assert!(!is_safe_voice_id("../voice"));
        assert!(!is_safe_voice_id("voice name"));
        assert!(is_sha256(&"0".repeat(64)));
        assert!(!is_sha256("abc"));
    }
}
