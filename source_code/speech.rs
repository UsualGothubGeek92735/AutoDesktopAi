use std::{
    fs,
    path::{Path, PathBuf},
    process::{Child, Command, Output, Stdio},
    time::{SystemTime, UNIX_EPOCH},
};

const VOSK_VERSION: &str = "0.3.45";
const MODEL_NAME: &str = "vosk-model-small-en-us-0.15";
const MODEL_URL: &str = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip";
const MODEL_INSTALL_SCRIPT: &str = r#"
import os
import pathlib
import shutil
import urllib.request
import zipfile

archive = pathlib.Path(os.environ["AI_BUDDY_MODEL_ARCHIVE"])
destination = pathlib.Path(os.environ["AI_BUDDY_MODEL_DESTINATION"])
staging = pathlib.Path(os.environ["AI_BUDDY_MODEL_STAGING"])
url = os.environ["AI_BUDDY_MODEL_URL"]
limit = 100 * 1024 * 1024
request = urllib.request.Request(url, headers={"User-Agent": "AI-Buddy"})
size = 0
try:
    with urllib.request.urlopen(request, timeout=60) as response, archive.open("wb") as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise ValueError("The speech model download exceeded the size limit.")
            output.write(chunk)

    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if not entries or len(entries) > 50000:
            raise ValueError("The speech model archive has an invalid number of entries.")
        expanded_size = 0
        prefix = "vosk-model-small-en-us-0.15"
        for entry in entries:
            path = pathlib.PurePosixPath(entry.filename)
            mode = (entry.external_attr >> 16) & 0o170000
            if path.is_absolute() or ".." in path.parts or not path.parts or path.parts[0] != prefix:
                raise ValueError("The speech model archive contains an unsafe path.")
            if mode == 0o120000:
                raise ValueError("The speech model archive contains a symbolic link.")
            expanded_size += entry.file_size
            if expanded_size > 150 * 1024 * 1024:
                raise ValueError("The extracted speech model exceeded the size limit.")
        if staging.exists():
            raise FileExistsError(f"Speech model staging folder already exists: {staging}")
        bundle.extractall(staging)
    extracted = staging / prefix
    if not (extracted / "am" / "final.mdl").is_file() or not (extracted / "conf" / "model.conf").is_file():
        raise ValueError("The downloaded speech model is missing required model files.")
    extracted.rename(destination)
finally:
    if archive.exists():
        archive.unlink()
    if staging.exists():
        shutil.rmtree(staging)
"#;
const RECOGNIZE_WAV_SCRIPT: &str = r#"
import json
import sys
import wave
from vosk import KaldiRecognizer, Model

model = Model(sys.argv[1])
with wave.open(sys.argv[2], "rb") as audio:
    if audio.getnchannels() != 1 or audio.getsampwidth() != 2 or audio.getframerate() != 16000:
        raise ValueError("The microphone recording is not mono 16 kHz 16-bit audio.")
    recognizer = KaldiRecognizer(model, audio.getframerate())
    while True:
        frames = audio.readframes(4000)
        if not frames:
            break
        recognizer.AcceptWaveform(frames)
    result = json.loads(recognizer.FinalResult())
print(result.get("text", "").strip())
"#;

pub fn recognize(app_data_dir: &Path) -> Result<String, String> {
    if std::env::var_os("APPIMAGE").is_some() {
        let app_dir = std::env::var_os("APPDIR")
            .map(PathBuf::from)
            .ok_or_else(|| "The running AppImage did not provide its runtime folder.".to_owned())?;
        let model = app_dir
            .join("usr")
            .join("share")
            .join("ai-buddy")
            .join("speech-models")
            .join(MODEL_NAME);
        let helper_dir = app_dir
            .join("usr")
            .join("lib")
            .join("ai-buddy")
            .join("speech-helper");
        let helper = helper_dir.join("speech-recognizer");
        let arecord = app_dir.join("usr").join("bin").join("arecord");
        if !helper.is_file() || !model_is_valid(&model) || !arecord.is_file() {
            return Err(
                "The AppImage is missing its bundled speech-recognition files. Re-download the complete AppImage."
                    .to_owned(),
            );
        }
        return recognize_with_bundled_runtime(&helper, &model, &arecord);
    }

    let runtime_dir = app_data_dir.join("speech-runtime");
    let runtime_python = runtime_python(&runtime_dir);
    fs::create_dir_all(app_data_dir)
        .map_err(|error| format!("Could not create the speech data folder: {error}"))?;

    if !runtime_python.is_file() || !vosk_is_installed(&runtime_python) {
        install_runtime(&runtime_dir, &runtime_python)?;
    }

    let model_dir = app_data_dir.join("speech-models").join(MODEL_NAME);
    ensure_model(app_data_dir, &runtime_python, &model_dir)?;

    let recording_dir = app_data_dir.join("speech-recordings");
    fs::create_dir_all(&recording_dir)
        .map_err(|error| format!("Could not create the temporary recording folder: {error}"))?;
    let recording = temporary_path(&recording_dir, "microphone.wav")?;
    let result = record_and_recognize(&runtime_python, &model_dir, &recording);
    let cleanup = fs::remove_file(&recording)
        .map_err(|error| format!("Could not remove the temporary microphone recording: {error}"));
    match (result, cleanup) {
        (Ok(text), Ok(())) => Ok(text),
        (Err(error), Ok(())) => Err(error),
        (Err(error), Err(cleanup_error)) => Err(format!(
            "{error} Temporary recording cleanup also failed: {cleanup_error}"
        )),
        (Ok(_), Err(error)) => Err(error),
    }
}

pub fn start_wake_listener(app_data_dir: &Path, assistant_name: &str) -> Result<Child, String> {
    let mut command = if std::env::var_os("APPIMAGE").is_some() {
        let app_dir = std::env::var_os("APPDIR")
            .map(PathBuf::from)
            .ok_or_else(|| "The running AppImage did not provide its runtime folder.".to_owned())?;
        let model = app_dir
            .join("usr")
            .join("share")
            .join("ai-buddy")
            .join("speech-models")
            .join(MODEL_NAME);
        let helper = app_dir
            .join("usr")
            .join("lib")
            .join("ai-buddy")
            .join("speech-helper")
            .join("speech-recognizer");
        let arecord = app_dir.join("usr").join("bin").join("arecord");
        if !helper.is_file() || !model_is_valid(&model) || !arecord.is_file() {
            return Err(
                "The AppImage is missing its bundled wake-word speech files. Re-download the complete AppImage."
                    .to_owned(),
            );
        }
        let mut command = Command::new(helper);
        command
            .arg("--model")
            .arg(&model)
            .arg("--arecord")
            .arg(&arecord);
        command
    } else {
        fs::create_dir_all(app_data_dir)
            .map_err(|error| format!("Could not create the speech data folder: {error}"))?;
        let runtime_dir = app_data_dir.join("speech-runtime");
        let runtime_python = runtime_python(&runtime_dir);
        if !runtime_python.is_file() || !vosk_is_installed(&runtime_python) {
            install_runtime(&runtime_dir, &runtime_python)?;
        }
        let model = app_data_dir.join("speech-models").join(MODEL_NAME);
        ensure_model(app_data_dir, &runtime_python, &model)?;
        let arecord =
            PathBuf::from(std::env::var_os("AI_BUDDY_ARECORD").unwrap_or_else(|| "arecord".into()));
        let mut command = Command::new(runtime_python);
        command
            .arg("-c")
            .arg(include_str!("../packaging/linux/speech_recognizer.py"))
            .arg("--model")
            .arg(&model)
            .arg("--arecord")
            .arg(&arecord);
        command
    };

    command
        .arg("--wake-name")
        .arg(assistant_name)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|error| format!("Could not start local wake-word listening: {error}"))
}

fn recognize_with_bundled_runtime(
    helper: &Path,
    model: &Path,
    arecord: &Path,
) -> Result<String, String> {
    let output = run(
        Command::new(helper)
            .arg("--model")
            .arg(model)
            .arg("--arecord")
            .arg(arecord),
        "Could not start bundled Linux speech recognition",
    )?;
    check_output(&output, "Bundled Linux speech recognition failed")?;
    recognized_text(&output.stdout)
}

fn install_runtime(runtime_dir: &Path, python: &Path) -> Result<(), String> {
    if !python.is_file() {
        let output = run(
            Command::new("python3")
                .args(["-m", "venv"])
                .arg(runtime_dir),
            "Could not create the private speech-recognition environment. Install Python 3 and python3-venv, then try again.",
        )?;
        check_output(
            &output,
            "Could not create the private speech-recognition environment. Install Python 3 and python3-venv, then try again.",
        )?;
    }

    let output = run(
        Command::new(python).args([
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-warn-script-location",
            &format!("vosk=={VOSK_VERSION}"),
        ]),
        "Could not install local speech recognition. Check your internet connection and Python 3 installation.",
    )?;
    check_output(
        &output,
        "Could not install local speech recognition. Check your internet connection and Python 3 installation.",
    )?;
    Ok(())
}

fn vosk_is_installed(python: &Path) -> bool {
    run(
        Command::new(python).args(["-c", "import vosk"]),
        "Could not check the speech-recognition installation",
    )
    .map(|output| output.status.success())
    .unwrap_or(false)
}

fn ensure_model(app_data_dir: &Path, python: &Path, model_dir: &Path) -> Result<(), String> {
    if model_is_valid(model_dir) {
        return Ok(());
    }
    if model_dir.exists() {
        return Err(format!(
            "The local speech model folder is incomplete: {}. Remove that folder and press Talk to download it again.",
            model_dir.display()
        ));
    }

    let model_root = model_dir
        .parent()
        .ok_or_else(|| "Could not determine the speech model folder.".to_owned())?;
    fs::create_dir_all(model_root)
        .map_err(|error| format!("Could not create the speech model folder: {error}"))?;
    let staging = temporary_path(model_root, "speech-model.download")?;
    let archive = temporary_path(app_data_dir, "speech-model.zip")?;
    let output = run(
        Command::new(python)
            .args(["-c", MODEL_INSTALL_SCRIPT])
            .env("AI_BUDDY_MODEL_ARCHIVE", &archive)
            .env("AI_BUDDY_MODEL_DESTINATION", model_dir)
            .env("AI_BUDDY_MODEL_STAGING", &staging)
            .env("AI_BUDDY_MODEL_URL", MODEL_URL),
        "Could not start the local speech-model installer",
    )?;
    check_output(
        &output,
        "Could not download or install the offline speech model. Check your internet connection and available disk space.",
    )?;
    if !model_is_valid(model_dir) {
        return Err(format!(
            "The speech-model installer did not create a usable model at {}.",
            model_dir.display()
        ));
    }
    Ok(())
}

fn model_is_valid(model_dir: &Path) -> bool {
    model_dir.join("am").join("final.mdl").is_file()
        && model_dir.join("conf").join("model.conf").is_file()
}

fn record_and_recognize(
    python: &Path,
    model_dir: &Path,
    recording: &Path,
) -> Result<String, String> {
    let output = run(
        Command::new("arecord")
            .args([
                "-q", "-D", "default", "-f", "S16_LE", "-r", "16000", "-c", "1", "-d", "15",
            ])
            .arg(recording),
        "Could not access a microphone. Install alsa-utils, check microphone permissions, and make sure an input device is available.",
    )?;
    check_output(
        &output,
        "Microphone recording failed. Check microphone permissions, the default ALSA input device, and that alsa-utils is installed.",
    )?;

    let output = run(
        Command::new(python)
            .args(["-c", RECOGNIZE_WAV_SCRIPT])
            .arg(model_dir)
            .arg(recording),
        "Could not start offline speech recognition",
    )?;
    check_output(&output, "Offline speech recognition failed")?;
    recognized_text(&output.stdout)
}

fn recognized_text(output: &[u8]) -> Result<String, String> {
    let text = String::from_utf8_lossy(output).trim().to_owned();
    if text.is_empty() {
        Err("No speech was recognized. Please try again.".to_owned())
    } else {
        Ok(text)
    }
}

fn temporary_path(directory: &Path, name: &str) -> Result<PathBuf, String> {
    let nonce = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|error| format!("System clock is invalid: {error}"))?
        .as_nanos();
    Ok(directory.join(format!("{}-{nonce}-{name}", std::process::id())))
}

fn runtime_python(runtime_dir: &Path) -> PathBuf {
    runtime_dir.join("bin").join("python")
}

fn run(command: &mut Command, failure: &str) -> Result<Output, String> {
    command
        .output()
        .map_err(|error| format!("{failure}: {error}"))
}

fn check_output(output: &Output, failure: &str) -> Result<(), String> {
    if output.status.success() {
        return Ok(());
    }
    let details = String::from_utf8_lossy(if output.stderr.is_empty() {
        &output.stdout
    } else {
        &output.stderr
    })
    .trim()
    .to_owned();
    Err(if details.is_empty() {
        format!("{failure} (process exited with {}).", output.status)
    } else {
        format!("{failure}: {details}")
    })
}

#[cfg(test)]
mod tests {
    use super::{check_output, model_is_valid, recognized_text};
    use std::os::unix::process::ExitStatusExt;

    #[test]
    fn model_is_ready_only_when_required_files_exist() {
        let root =
            std::env::temp_dir().join(format!("ai-buddy-speech-test-{}", std::process::id()));
        let model = root.join("model");
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(model.join("am")).unwrap();
        std::fs::create_dir_all(model.join("conf")).unwrap();
        assert!(!model_is_valid(&model));
        std::fs::write(model.join("am/final.mdl"), b"model").unwrap();
        std::fs::write(model.join("conf/model.conf"), b"config").unwrap();
        assert!(model_is_valid(&model));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn command_errors_preserve_diagnostic_output() {
        let output = std::process::Output {
            status: std::process::ExitStatus::from_raw(1 << 8),
            stdout: Vec::new(),
            stderr: b"microphone unavailable".to_vec(),
        };
        assert_eq!(
            check_output(&output, "recording failed").unwrap_err(),
            "recording failed: microphone unavailable"
        );
    }

    #[test]
    fn empty_recognition_is_reported_instead_of_returning_success() {
        assert!(recognized_text(b" \n").is_err());
        assert_eq!(recognized_text(b"hello there\n").unwrap(), "hello there");
    }
}
