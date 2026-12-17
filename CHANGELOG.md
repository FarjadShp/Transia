# Changelog

All notable changes to Transia are documented in this file, with the newest release listed first.

Each version is organized into the following sections where applicable: **Added**, **Changed**, **Improved**, **Fixed**, **Technical**, and **Known Limitations**.

Only implemented changes are documented. Testing status and known limitations are explicitly identified.

---

## [0.3.0] – Release

### Added

- **DeepL and Microsoft Translator integration:** Added two connection modes for each translation engine:
  - **Unofficial (Keyless):** Allows using the services without an API key. Includes request throttling, cooldown handling for HTTP 403/429 responses, and graceful failure handling when services are unavailable. Disabled by default and requires explicit user activation.
  - **Official API:** Supports authenticated API requests using user-provided API keys. Microsoft Translator also supports region configuration and optional custom endpoints.
- **Automatic source language detection:** Added automatic source-language detection for the four new translation engine configurations, where supported by the respective service.
- **Multilingual interface:** Introduced a dedicated internationalization system (`transia/i18n`, `transia/locales/*.json`) with English as the default language and Persian as an additional language. Language switching takes effect immediately without restarting the application or interrupting OCR and translation processes. Interface language settings remain independent of translation language settings.
- **Theme system:** Added three appearance options:
  - System (default): Follows the operating system's appearance and updates dynamically.
  - Light
  - Dark
- **Centralized theme management:** Introduced a shared color palette in `transia/ui/theme.py`.
- **Menu footer controls:** Added dedicated General Settings (gear) and About (?) buttons at the bottom of the left sidebar, including tooltips.
- **String extraction utility:** Added `tools/extract_strings.py` to extract interface strings and identify untranslated text.

### Changed

- **Persian layout:** The sidebar remains on the physical left side of the window, consistent with version 0.2.0. The page scrollbar is also positioned on the left in both Persian and English interfaces, while text direction and content alignment follow the selected language.
- **Dark theme:** Restored Transia's original dark color scheme, featuring cool charcoal backgrounds and cyan accents, replacing the previously experimented warm color palette.
- **Light theme:** Retains the Transia brand color palette.
- **Shortcuts:** Moved the Shortcuts section from its dedicated page into General Settings without changing existing actions, default key bindings, or behavior.
- **Navigation:** General Settings and About are now accessible through the sidebar footer instead of the main navigation list.
- **Light theme color palette:**
  - Menu: `#FFD9AC`
  - Content: `#FFFFF0`
  - Accent colors: `#92FFD4` and `#FFE7B0`
  - Dark theme uses corresponding darker color variants.
- **Version management:** Set the application version to 0.3.0, using `transia/__init__.py` as the single source of truth. The About page, update checker, and README version badges use the same version.

### Improved

- **Shortcuts layout:** Reworked the shortcuts interface into a consistent grid with uniform row heights, spacing, key-box widths, and alignment across different window sizes. Conflict and status messages no longer cause rows to shift.
- **Theme-aware status indicators:** Status messages, error messages, and invalid input fields now use colors from the active theme, ensuring better readability in both Light and Dark modes.
- **Input controls:** Added theme-specific arrow styling for spin boxes and combo boxes.

### Fixed

- **Persian sidebar positioning:** Fixed an issue where the sidebar could unexpectedly move to the right in Persian mode after the navigation menu changes.
- **Application startup crash:** Fixed a `TypeError` in `QSystemTrayIcon` caused by a variable in the new menu footer shadowing the application icon. Covered by `test_window_with_tray_builds`.
- **OCR concurrency crash:** Fixed a potential native access violation in ONNX Runtime when multiple OCR operations overlapped, such as starting a one-time translation while live translation was running. OCR inference is now serialized to prevent concurrent execution.
- **Theme contrast issues:** Fixed status and error text using hardcoded bright colors that were difficult to read on light backgrounds. These elements now adapt to the active theme.

### Technical

- **New modules:**
  - `engines/deepl.py`
  - `engines/microsoft.py`
  - `ui/theme.py`
  - `i18n/__init__.py`
  - `locales/en.json`
  - `locales/fa.json`
- **HTTP client enhancements:** Extended `HttpClient` with `params`, `post_body`, and `get_text` support.
- **New exceptions:** Added `QuotaError` (HTTP 456) and `UnsupportedLanguageError`.
- **Interface localization:** Constant UI strings are translated through a lightweight shim integrated with Qt text setters (`i18n.install_shims`). Dynamically composed strings use `trf()`.
- **Automated tests:** Added `tests/test_deepl_microsoft.py` and `tests/test_i18n_theme_layout.py`. Existing UI tests were also updated to reflect the new navigation structure.

### Known Limitations

- **Whole-screen translation:** A separate one-time whole-window/screen translation option was considered but intentionally excluded. The Home page's Quick Access buttons retain their original version 0.2.0 order and layout.
- **DeepL and Microsoft keyless modes:** Their live-service compatibility has not been verified. Request construction, response parsing, error handling, and Persian language-code handling have been tested using a simulated transport, but live network testing was unavailable during development.
- **DeepL Persian support:** Persian support through the unofficial keyless route remains unverified. If the service does not support the requested language pair, the application reports an appropriate error.
- **English localization:** Some low-level Speech Studio and offline-model engine messages are still displayed in Persian when the interface language is English.

---

## [0.2.0]

### Added

- **Speech Studio (Text-to-Speech):** Introduced a dedicated text-to-speech section, disabled by default, with support for:
  - Microsoft Edge TTS
  - Azure Speech
  - Gemini TTS
  - OpenAI TTS
  - Piper (offline, with optional user-downloaded models)
  - Windows SAPI
  - eSpeak NG
- **Per-profile voice settings:** Speech settings can be configured independently for each game profile.
- **Asynchronous speech queue:** Added queued playback, cancellation, and caching.
- **Read-only audio mode:** Allows translated text to be spoken without displaying subtitles.
- **Update checker:** Added an update-checking feature to the About page using GitHub Releases and semantic versioning (SemVer). Supports stable releases, manual checks, and optional automatic checks. Updates are not downloaded automatically.
- **About page improvements:** Added library version information, license details, and project links, retrieved from installed packages. Internal components and external services are documented separately.