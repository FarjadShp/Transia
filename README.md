# Transia

**Live on-screen text translation for Windows.** Transia captures a selected area of a game or application, recognizes the visible text with OCR, translates it, and displays the result in an on-screen subtitle overlay.

[فارسی](README-FA.md)

> **Project status:** Early development (`0.1.0`). The source and setup scripts are provided for testing. The packaged Windows executable will be published through GitHub Releases after it has been built and tested on a clean Windows system.

## Features

- Select a target window and one or more screen regions for translation.
- Live OCR and translation with an on-screen subtitle overlay.
- One-time translation and configurable global keyboard shortcuts.
- Per-game profiles with separate translation memory, regions, prompts, and ignored words.
- Subtitle appearance controls, including font, size, colors, outline, and background.
- Translation engines:
  - Google Cloud Translation (API key required).
  - Gemini and OpenAI-compatible API engines (API key required where applicable).
  - Local AI endpoints compatible with the OpenAI API, including Ollama and LM Studio.
  - Optional unofficial Google and Yandex web translation routes; these may be rate-limited or unavailable and require explicit opt-in in the app.
- Windows GPU OCR acceleration through ONNX Runtime DirectML where supported; CPU fallback is available.

## Requirements

- Windows 11, 64-bit.
- Python **3.12, 64-bit** for running from source. Python 3.13 is not supported by the current OCR dependency setup.
- Internet access for installation and for online translation engines. A local AI server can be used for local inference.

## Run from source

1. Install Python 3.12 (64-bit).
2. Download or clone this repository.
3. Open PowerShell in the repository folder.
4. Create and activate a virtual environment:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

5. Install dependencies:

   ```powershell
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   pip install --no-deps rapidocr_onnxruntime==1.4.4
   ```

   `--no-deps` is intentional: the project uses `opencv-python-headless`, while RapidOCR's normal dependency metadata may install the non-headless OpenCV package.

6. Start Transia:

   ```powershell
   python -m transia
   ```

   Alternatively, run `Install Transia.bat` once and then `Run Transia.bat`.

## First use

1. Open **Translation Engines**, choose an engine, add its API key if required, and test the connection.
2. For local inference, start Ollama or LM Studio and configure its local API endpoint and model in Transia.
3. Open **Translation Regions**, refresh the window list, select the target game/application, and draw the subtitle region.
4. Return to the home page and start live translation.
5. Customize the overlay in **Subtitle Appearance**.

For games, Borderless or Windowed display mode is recommended when selecting the capture window.

## Data and API-key storage

On Windows, Transia stores its user data under `%APPDATA%\Transia` by default. This includes settings, profiles, logs, and translation data. API keys are stored separately using Windows DPAPI and are not written to `settings.json` or application logs by the secret-storage implementation.

Do not commit personal settings, API keys, logs, or user data to this repository. The `.gitignore` excludes common local files, but review `git status` before every commit.

## Tests

With the development dependencies installed, run:

```powershell
python -m pytest -q tests
```

The presence of tests does not imply that every hardware capture backend or GPU configuration has been tested on every Windows device.

## Troubleshooting

Open **General Settings → Open Data Folder** and inspect `transia.log` and `crash.log`. The diagnostic script can be run with:

```powershell
python tools/diag.py
```

Remove or redact personal information and secrets before sharing logs publicly or attaching them to an issue.

## Building a Windows executable

The source distribution is the canonical project. A packaged executable should be attached to a versioned GitHub Release, not committed to the source tree. See [BUILDING.md](BUILDING.md) for the current packaging notes. Always test the complete output folder on a Windows machine that does not have Python installed before publishing it.

## Third-party assets

The bundled Vazirmatn font files and their license are in `transia/assets/fonts/`. Keep `Vazirmatn-OFL.txt` with the font files when redistributing the project.

## Contributing and support

Bug reports and feature requests are welcome through GitHub Issues. Include the Windows version, Transia version, steps to reproduce, and relevant redacted logs. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

No license has been selected for the Transia source code yet. Until a project license is added, the source is publicly visible but is **not** automatically licensed for reuse, modification, or redistribution. The bundled Vazirmatn font has its own license; see `transia/assets/fonts/Vazirmatn-OFL.txt`.
