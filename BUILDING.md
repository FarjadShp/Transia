# Building Transia on Windows

These notes describe the current source layout. Packaging is not considered a verified release until the resulting application has been tested on a clean Windows 11 machine.

## Prepare the environment

Use Python 3.12 (64-bit) and install dependencies as described in `INSTALL.txt`:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install --no-deps rapidocr_onnxruntime==1.4.4
pip install pyinstaller
```

## Create the PyInstaller entry point

Create `build_transia.py` in the repository root:

```python
from transia.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
```

## Build an onedir package

Run from the repository root (the folder containing `requirements.txt` and the `transia` package):

```powershell
python -m PyInstaller --noconfirm --clean --windowed --onedir --name Transia --icon "transia\assets\transia.ico" --add-data "transia\assets;transia\assets" --collect-all rapidocr_onnxruntime --collect-all onnxruntime --collect-all PySide6 --collect-all windows_capture build_transia.py
```

Expected output:

```text
dist\Transia\Transia.exe
dist\Transia\_internal\...
```

Keep the entire `dist\Transia` directory together. `Transia.exe` is not intended to be distributed by itself when using `--onedir`.

## Release checklist

- Launch the packaged app and verify that the main window opens.
- Verify bundled fonts, icons, and all UI pages.
- Test screen/window selection, capture, OCR, overlay, hotkeys, and one-time translation.
- Test each translation engine that is advertised in the release notes.
- Test CPU OCR and DirectML on supported hardware; do not claim GPU support based only on a successful build.
- Test on a clean Windows 11 machine without Python installed.
- Zip the complete `dist\Transia` folder and attach that ZIP to the GitHub Release.
- Keep build outputs out of the Git repository; `.gitignore` excludes `build/` and `dist/`.
