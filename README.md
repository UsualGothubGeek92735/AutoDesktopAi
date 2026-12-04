# AutoDesktopAi

AI Buddy is the desktop application in this repository.

A native Windows and Linux desktop assistant that uses a locally running Ollama model. It has no hosted-service message quota; the model context window and PC resources still apply.

## Requirements

- Windows 10+ or 64-bit Linux
- Ollama installed; AI Buddy selects and downloads a hardware-appropriate model on first run
- For source builds: Rust stable (`rustup`, `cargo`) and the native build dependencies for your OS
- For the Python installer bundle: Python 3.10+
- On Linux, XDG desktop utilities are used to open links/files; `espeak-ng` enables spoken replies. The `.deb` installs speech-recognition system dependencies through APT, while the AppImage bundles its speech helper, Vosk, English model, and ALSA recorder. The per-user Python installer uses the host `alsa-utils` and downloads Vosk on first use. Piper playback additionally uses `aplay` (`alsa-utils`). Linux simulated mouse/keyboard control is not currently supported.

## Run

For a source build, run `cargo run --release`. A Windows executable is named `ai-buddy.exe`; Linux produces `ai-buddy`.

```powershell
$bin = Join-Path $env:LOCALAPPDATA 'AiBuddyBuildTools\winlibs-gcc-16.2.0\mingw64\bin'
$env:PATH = "$bin;$env:PATH"
$env:CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = Join-Path $bin 'x86_64-w64-mingw32-gcc.exe'
cargo +stable-x86_64-pc-windows-gnu run --release --target x86_64-pc-windows-gnu
```

Linux source builds use `cargo run --release` after installing the GTK, X11/Wayland, and audio development packages required by Rust GUI dependencies. Running the per-user installation does not require administrator rights. On startup, AI Buddy checks system RAM and logical CPU count, then chooses a matching Qwen2.5 model: 0.5B for lower-resource systems, 1.5B, 3B, or 7B as hardware allows. It downloads the recommended model through local Ollama if missing. Open **Settings > Model** to choose another installed model or enter an Ollama model tag and select **Install**. The chosen model is saved locally; automatic hardware-selected models are re-evaluated when hardware or the adaptive-limits setting changes. **Use hardware-adaptive resource limits** scales chat history, generation length, file/search sizes, and shortcut scanning to detected RAM and CPU. Disable it to use the largest supported profile; a warning explains that this may exhaust resources. GPU memory is not currently detected, and the supported maximums remain capped. Chat replies stream from Ollama in real time, use an adaptive output/history budget, and keep the selected model warm for ten minutes. While a response is starting, click the animated three-dot indicator to open a short, user-facing approach summary; the dots vary their pulse order, and hidden chain-of-thought is not displayed. Chat requests go only to `http://127.0.0.1:11434`; chat history stays in memory for the current app session and is not saved by AI Buddy.

Run `python hardware_profile.py` (or `python3 hardware_profile.py` on Linux) to print the same hardware-based model recommendation used when adaptive hardware limits are enabled. It uses only Python's standard library and does not change app settings; the compiled app continues to detect hardware natively.

The **Python launcher installer** is distributed as `AI-Buddy-launcher-windows-x86_64.zip` or `AI-Buddy-launcher-linux-x86_64.zip`. Extract the bundle and run `python install_launcher.py` (Linux: `python3 install_launcher.py`). It installs to the current user's profile, detects the operating system and CPU architecture, and creates a desktop shortcut without administrator rights. If the matching native executable is missing, the launcher can build it from the bundled Rust sources when Rust is installed. Installing a `.deb` through a package manager such as APT normally requires administrator access; APT automatically installs its declared system dependencies, including Python, virtual-environment support, ALSA microphone tools, and XDG utilities. The app installs Vosk and its speech model into your user data folder automatically on first use. The AppImage bundles its speech runtime and model and does not need system Python or `alsa-utils`; it still relies on the host's Linux desktop session and standard glibc compatibility. Use the per-user Python installer if you do not have administrator access.

Linux CI builds produce an x86-64 `.deb` and `.AppImage`. Windows CI builds produce an x86-64 `.exe`. The **Build AI Buddy** workflow attaches the executables and installer bundles to a uniquely tagged GitHub Release after each successful push to `main`; it can also be run manually on `main`.

## Voice and appearance

- The **Talk** button listens for up to 15 seconds and sends recognized speech to the same local Ollama chat. The Linux `.deb` declares the recorder tools as package dependencies. The AppImage bundles the recorder, Vosk runtime, and its small US-English model. The per-user Python installer downloads Vosk and the model on first use and needs `python3`, `python3-venv`, and `alsa-utils`. Allow microphone access in your desktop settings.
- Replies are not spoken automatically by default. Use **Speak last reply** to replay the newest assistant response, or enable automatic playback in **Settings > Voice** to choose the system/Piper voice, adjust speed, or preview it.
- **Settings > Voice > Browse English voices** lists Piper's available US and UK English models. Download models individually; the app shows each file size, links its model card/license, saves that card with the model, and verifies the model checksum. Models can be removed from the same list. Piper speech is generated and played locally.
- On the first Piper download, AI Buddy installs Piper 1.8.0 in a private environment using Python 3.9+ already available to your user. No administrator access is required. The Piper engine is GPL-3.0-or-later; individual voice models have separate licenses and provenance, so review each linked model card before use. The English catalog offers multiple voices and quality variants, not hundreds of distinct English speakers.
- Set the assistant's display name in **Settings > Name**; it appears in the app header, title bar, and assistant message cards.
- On first launch, AI Buddy asks what name or nickname to use, saves it locally, and restarts. On later launches it greets you by name according to the time of day. Change either name in **Settings > Name**.
- The first-run welcome screen shows the startup status and the [Visual Studio Code logo](https://github.com/microsoft/vscode/blob/main/resources/linux/code.png) as a development-tool attribution. AI inference is provided locally by Ollama, not by VS Code AI; this project is not affiliated with Microsoft.
- Press **Enter** in the message box to send; **Shift+Enter** inserts a new line. A thinking indicator appears until the first response text streams, then the reply displays as it generates.
- AI Buddy offers hardware-scaled suggested follow-up questions below its latest reply; select one to send it. On Windows, replies and completed actions use a system notification when AI Buddy is unfocused or the user has been idle for five minutes; otherwise, the result stays in the app. Notifications are text-only and do not enable speech.
- Windows speech recognition and playback use `System.Speech` locally. Linux uses Vosk for speech recognition and `espeak-ng` or Piper for spoken replies. The AppImage includes the Vosk speech runtime and English model; audio and transcripts are processed locally and are not uploaded by AI Buddy.
- The AppImage includes third-party license notices under `usr/share/licenses/ai-buddy`; the Vosk recognizer and bundled English model are Apache-2.0 licensed. See the [Vosk project](https://github.com/alphacep/vosk-api) and [model catalog](https://alphacephei.com/vosk/models).
- The Windows speech helper runs without opening a console window.
- App and voice preferences are stored under `%LOCALAPPDATA%\AiBuddy` on Windows and `${XDG_CONFIG_HOME:-~/.config}/ai-buddy` on Linux. A custom friendly robot icon is used for the app window, notification-area icon, executable, and desktop shortcut. The app uses a graphite-grey theme with a soft mint accent and a warm, friendly assistant style.
- Piper runtime files and downloaded models are stored alongside the app settings; downloads occur only when selected in Settings. See the [Piper engine license](https://github.com/OHF-Voice/piper1-gpl/blob/main/COPYING), [voice licensing guide](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/LICENSING.md), and [English voice catalog](https://huggingface.co/rhasspy/piper-voices/tree/main/en).

## Actions and learning

- AI Buddy can open built-in apps and discover app shortcuts in your Windows Start Menu/Desktop or Linux application-menu/Desktop folders, in addition to opening websites and files. Shortcut scan work is bounded from 5,000 to 20,000 filesystem entries according to hardware. Discovery is limited to shortcuts (Windows `.lnk` and Linux `.desktop` launchers); it does not search for or execute arbitrary programs or model-supplied commands. Linux app launches use the selected desktop launcher; install apps separately if needed.
- File search is read-only, skips hidden and protected locations, and uses hardware-scaled scan/result limits. File reads and generated text are capped between 32 and 256 KiB; workspace backup/copy limits scale from 16 to 128 MiB per file. Files outside the automatic workspace are never overwritten by the assistant.
- **Settings > Automation** can enable approval-free file reads, creation, edits, folder creation, moves, and copies inside the dedicated `aismart-projects` folder only (`%LOCALAPPDATA%\aismart-projects` on Windows; `$XDG_DATA_HOME/aismart-projects` or `~/.local/share/aismart-projects` on Linux). This is off by default and never elevates privileges. Add workspace subfolders to the blocked list to keep AI Buddy from accessing them. Existing files are backed up before edits and moves; file deletion always requires approval. Protected folders remain blocked, file operations outside the workspace continue to require approval, and automatic file tasks stop after six actions.
- **Settings > Automation > Safe Mode** blocks all AI-triggered computer actions, including file access, app launches, screenshots, clipboard actions, and desktop control. It is enforced by the app even if the model requests an action, cancels pending confirmations when enabled, and is off by default. Turn it off to restore normal action behavior.
- Website/path opens and file reads outside the automatic workspace require confirmation. Reading an approved file makes its contents available to the local Ollama model in the conversation. App launches require confirmation by default; disabling that checkbox changes confirmation only for built-in or discovered app launches.
- **Settings > Apps** lists built-in and discovered apps and lets you block or unblock them. Blocked apps are excluded from prompt resolution and habit suggestions; refreshing the list rescans supported shortcut folders.
- On Windows, explicit desktop-control requests capture a downsized screenshot for local Ollama, then perform at most six requested mouse/keyboard actions without a confirmation prompt. A labeled **AI BUDDY** cursor shows when control is active. Linux can save a screenshot with `gnome-screenshot` but does not yet simulate mouse/keyboard input. Passwords, financial/payment flows, security controls, and destructive confirmation dialogs are off-limits. Screenshot interpretation can be slow on CPU-only systems.
- File actions are restricted to the current user's profile. AI Buddy rejects hidden/protected locations and symbolic-link paths.
- AI Buddy does not execute model-generated commands or scripts, launch arbitrary programs, or elevate privileges. Hardware adaptation does not remove Safe Mode, workspace boundaries, confirmations for destructive actions, or fixed safety caps. Conversation history stays in memory for the current session; local model context and PC resources remain finite.
- Asking to install, replace, or switch operating systems activates **OS Setup Mode**. It is guidance-only: it does not run installation commands, modify disks, or change firmware. On Chromebooks, the Linux container (Crostini) cannot replace ChromeOS; setting up a desktop inside that container is different from installing another host OS. Use **Exit OS Mode** to return to normal chat.
- Closing the window hides AI Buddy to the notification area when supported. Use its tray menu to reopen it or exit.
- Habit learning stores only successful launch counts by app in the local AI Buddy settings folder; it does not save typed prompts. Learning can be disabled on the main screen. To clear counts, open **Settings > Privacy** and confirm the deletion.
- Suggestions match built-in and discovered app names as you type and rank them by launch count. The app does not monitor other apps or capture keystrokes outside its own window.

AI Buddy runs only while the computer is awake. Sleep suspends ordinary desktop apps, and a powered-off PC cannot run the assistant.
