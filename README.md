<div align="center">
  <img src="transia/assets/logo.png" alt="Transia app icon" width="88" />
  <h1>Transia</h1>
  <p><strong>Live on-screen translation for Windows games and applications.</strong></p>
  <p>
    <a href="README-FA.md">راهنمای فارسی</a> ·
    <a href="https://github.com/FarjadShp/Transia/releases">Releases</a> ·
    <a href="https://github.com/FarjadShp/Transia/issues">Issues</a>
  </p>
  <p><img src="https://img.shields.io/badge/version-0.3.0-5865F2" alt="Version 0.3.0" />
  <img src="https://img.shields.io/badge/platform-Windows%2011-0078D4" alt="Windows 11" />
  <img src="https://img.shields.io/badge/Python-3.12%2064--bit-3776AB" alt="Python 3.12" /></p>
</div>

---

Transia is a desktop application that reads text from a selected area of your screen, recognizes it with OCR, translates it, and displays the result in a customizable, always-on-top subtitle overlay. It is designed primarily for games, but it can also translate text in other Windows applications.

The project is at **version 0.3.0**. This repository contains the application source code and setup/build instructions. Check [GitHub Releases](https://github.com/FarjadShp/Transia/releases) for downloadable packaged builds, when available.

## Highlights

- **Live screen translation:** continuously watches selected screen regions and translates newly appearing or changed text.
- **Multiple capture regions:** define more than one region for a game or application.
- **OCR on your PC:** text recognition runs locally using RapidOCR / PP-OCR and ONNX Runtime. DirectML GPU acceleration is available where supported, with CPU fallback.
- **Custom subtitle overlay:** adjust font, size, text color, outline, background, placement, and visibility.
- **One-time translation:** select an area and translate it once without starting continuous capture.
- **Per-game profiles:** keep each game's capture regions, selected window, translation bank, AI prompt, ignored words, and speech settings separate.
- **Translation memory:** save translations sentence by sentence, reuse previous results for repeated lines, search and edit entries, and import/export your bank.
- **Ignore list:** exclude words or phrases that belong to game UI rather than dialogue; matching options can be configured per profile.
- **Keyboard shortcuts:** configure global shortcuts for common actions while a game is focused.
- **Speech Studio (optional):** read translated text aloud using supported online or local speech engines. Speech settings are profile-specific; generated audio can be cached. Piper and its voice models are optional downloads and are not bundled with the base app.
- **GitHub update check:** check the project's Releases for a newer version from inside the application.

## Translation engines

Available routes depend on your configuration and network access:

| Engine | What you need | Notes |
|---|---|---|
| Google Cloud Translation | Google Cloud API key | Official Google Cloud API. |
| Gemini | Gemini API key | AI translation; supports model selection and custom prompts. |
| OpenAI-compatible APIs | Provider endpoint, model, and key if required | Can connect to compatible hosted services or local servers. |
| Ollama / LM Studio | A running local server | Local inference; configure the server URL and model. |
| Google / Yandex web translation | No API key | Optional unofficial web routes. They may be rate-limited, changed, or unavailable; enable them knowingly in the app. |
| DeepL (official API) | DeepL API key (a free plan exists) | Official API. Persian availability depends on DeepL for your account; a clear error is shown if refused. |
| Microsoft Translator (official, Azure) | Azure Translator key (+ region) | Official API. Persian (`fa`) is supported as source and target. |
| DeepL / Microsoft Translator web routes | No API key | Optional unofficial routes (DeepL web endpoint, Edge translator token). Not guaranteed to stay free, stable or permitted; may be rate-limited or blocked. Keyless DeepL with Persian has not been verified against the live service. |
| Translation-bank-only mode | Existing saved translations | Reuses the current profile's bank without making a translation request. |

Google, Yandex, DeepL and Microsoft web routes are not official API integrations and may stop working without notice. For a more stable service, use Google Cloud Translation or a configured AI provider.

## Speech Studio

Speech Studio is separate from the translation engine: it speaks the translated result rather than translating the source text.

Depending on what you install and configure, available engines include:

- **Microsoft Edge TTS** — online; no API key; optional `edge-tts` package.
- **Microsoft Azure Speech** — online; requires an Azure Speech key and region.
- **Gemini TTS** — online; requires a Gemini API key and a supported speech model.
- **OpenAI TTS** — online; requires an OpenAI API key and a supported speech model.
- **Piper** — local/offline after downloading its optional private runtime and a voice model.
- **Windows SAPI** — uses voices installed in Windows.
- **eSpeak NG** — uses an external installation when available.

Speech is **off by default**. Piper's runtime and voice models are downloaded only when the user requests them; voice models are stored separately from the application. Engine availability and language/voice support vary. Check the Speech Studio page in the app for current status.

## Requirements

- Windows 11, 64-bit.
- Python **3.12, 64-bit** to run from source. Python 3.13 is not supported by the current OCR dependency setup.
- Internet access for installing dependencies and using online translation/speech services. Local AI translation and downloaded Piper voices can work offline.

## Install and run from source

1. Install Python 3.12 (64-bit).
2. Download or clone this repository.
3. Open PowerShell in the repository's root folder (the folder containing `requirements.txt`).
4. Create and activate a virtual environment:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

5. Install the dependencies:

   ```powershell
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   python -m pip install --no-deps rapidocr_onnxruntime==1.4.4
   ```

   The final `--no-deps` install is intentional. Transia uses `opencv-python-headless`; installing RapidOCR's normal dependency set can add the non-headless OpenCV package alongside it.

6. Start the application:

   ```powershell
   python -m transia
   ```

   You can also use `Install Transia.bat` for setup and `Run Transia.bat` to launch it.

## First-time setup

1. Open **Translation Engines** and choose a translation provider. Add an API key if the selected provider requires one, then test the connection.
2. For local AI translation, start Ollama or LM Studio and enter its OpenAI-compatible API URL and model name.
3. Open **Translation Regions**, refresh the window list, select your game/application, and draw the area containing the text you want to translate.
4. Return to the home page, select the appropriate game profile, and start live translation.
5. Adjust the subtitle overlay in **Subtitle Appearance**.
6. If you want spoken translations, open **Speech Studio**, choose an engine and voice, and enable speech. Download Piper's runtime and a voice model only if you want offline Piper speech.

For games, **Borderless** or **Windowed** mode is generally recommended when selecting a capture window. Some exclusive-fullscreen games or protected windows may not be capturable.

## Game profiles and translation bank

Each profile keeps its own game window, capture regions, translation memory, AI prompt assignment, ignore list, and speech settings. Select the active profile from the home page.

The translation bank stores sentence-level results so repeated text can be reused instead of translated again. You can search, edit, delete, clear, export, and import bank entries. Exported files can be shared or backed up. Keep in mind that a bank belongs to the profile from which it was exported.

## Data, privacy, and API keys

By default, Transia stores settings, profiles, logs, translation banks, audio cache, and downloaded speech assets under:

```text
%APPDATA%\Transia
```

API keys are stored separately using Windows DPAPI by the secret-storage implementation; they are not written to `settings.json` or normal application logs. OCR is performed locally. When you use an online translation or speech provider, the relevant text/audio request is sent to that provider. Local AI endpoints and downloaded offline speech can be used without sending requests to an online AI provider.

Do not publish logs, settings, exported banks, or screenshots that contain private information or API keys. Review and redact diagnostic files before attaching them to a public issue.

## Troubleshooting

- Open **General Settings → Open Data Folder** and inspect `transia.log` and `crash.log`.
- Confirm that the selected game is using Borderless or Windowed mode.
- Check the selected capture window and region if OCR returns no text.
- If an online engine fails, verify internet access, API key, model name, quota, and provider availability.
- If a local model fails, make sure Ollama or LM Studio is running and the configured endpoint is reachable.
- If speech is unavailable, check the selected engine's status in Speech Studio. Optional engines may need installation or credentials.

The diagnostic script can be run from the repository root:

```powershell
python tools/diag.py
```

When reporting a bug, include the Transia version, Windows version, steps to reproduce, and relevant logs after removing personal information and secrets.

## Tests

With the development dependencies installed, run:

```powershell
python -m pytest -q tests
```

Passing tests do not guarantee that every capture backend, GPU driver, game, or speech provider has been tested on every Windows configuration.

## Build a Windows package

See [BUILDING.md](BUILDING.md) for PyInstaller instructions and the release checklist. The standard build keeps Piper and its private runtime separate from the main application. Build and test the complete output folder on a clean Windows 11 system before publishing it. For distribution, zip the complete `dist\Transia` directory rather than sharing only `Transia.exe`.

## Contributing

Bug reports and feature requests are welcome via [GitHub Issues](https://github.com/FarjadShp/Transia/issues). Please search existing issues first and provide clear reproduction steps.

## Credits

Transia is developed by **FarjadShp (Ali)** with AI-assisted development support from **Claude**.

## Third-party components and licenses

Transia uses third-party libraries and assets with their own licenses. See the relevant package metadata and license files in the repository. The bundled Vazirmatn font is licensed under **SIL Open Font License 1.1**; its license is included in `transia/assets/fonts/`.

modify, or redistribute the project. Third-party components retain their own licenses. Piper is distributed separately by the user-requested optional runtime and is licensed under GPL-3.0-or-later; review its license and the applicable voice-model license before redistribution.
