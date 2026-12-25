# WE Internet Quota Tracker – My WE (Telecom Egypt)

![README views](https://visitor-badge.laobi.icu/badge?page_id=spyisme.we-quota-tracker&left_text=views)

<p align="center">
  <img src="imgs/mywe.png" alt="WE Internet Quota Tracker showing remaining Telecom Egypt internet quota" width="45%" />
  <img src="imgs/mywe2.jpeg" alt="Preview 2" width="45%" />
</p>

MyWE is a lightweight Python desktop application for monitoring your Telecom Egypt (WE) home internet quota in real time.

Track your remaining internet quota, consumed data, usage history, and subscription renewal date directly from your Windows desktop. The application includes automated captcha solving, system tray integration, and a headless monitoring mode with a remote dashboard.

Built for Telecom Egypt WE subscribers who want a convenient way to monitor their home internet usage without repeatedly logging into the My WE portal.

---

## Features

- **Live Quota Tracking**: Real-time circular progress gauge showing remaining, used, and total gigabytes, with a color-coded ring (green / yellow / red) and percentage.
- **Remaining Days Display**: Shows days left until quota renewal (`remainingDaysForRenewal` from the API, with an `expireTime`-based fallback), color-coded as the renewal date approaches.
- **Smart Auto Re-Login**: When the session expires, the app re-authenticates automatically (captcha included) — up to **3 automatic logins per rolling hour**. After that, it stops and requires a manual "Relogin" click to avoid hammering the login endpoint. Saving credentials in Settings resets the budget.
- **AI Captcha Solving**: Automatically resolves login captchas via Google Gemini (`gemini-3.1-flash`) using standard `urllib.request`.
- **System Tray Integration**: Native Windows system tray integration via `ctypes` (`Shell_NotifyIconW`) with customizable popup menu (Show/Hide, Settings, Reset Position, Exit).
- **Vector UI**: Crisp vector-rendered settings gear button via native Tkinter canvas (no Pillow dependency).
- **Usage History & Deltas**: Persistent, unlimited usage log (`quota_log.json`) tracking 30-minute consumption deltas.
- **Built-in Configuration UI**: Modal settings dialog to enter your credentials and API key directly in the app.
- **Single Instance & Desktop Pinning**: Native mutex-based single instance handling and desktop-pinning behavior.
- **Lightweight Executable**: Compiles into a compact standalone `.exe` (~11MB) using PyInstaller.

---

## Prerequisites

- **Python**: Python 3.10 or newer (Standard Library only)
- **WE Account**: Your landline number (with governorate code, e.g., `02xxxxxxx`) and My WE password
- **Google AI Studio API Key**: A free API key from [Google AI Studio](https://aistudio.google.com/) for Gemini captcha solving

---

## Installation

1. **Clone this repository**:
   ```bash
   git clone https://github.com/spyisme/we-quota-tracker.git
   ```

2. **(Optional) Install packaging dependencies**:
   No external packages are required to run the application from source. If you plan to build the standalone `.exe`, install `pyinstaller`:
   ```bash
   pip install -r requirements.txt
   ```

---

## Configuration

You can enter your credentials directly in the GUI settings dialog upon launch, or create/edit `config.json` in the project root:

```json
{
  "LANDLINE": "02xxxxxxx",
  "MY_WE_PASSWORD": "your_password_here",
  "GOOGLE_API_KEY": "AIzaSy..."
}
```

---

## Usage

### Run the GUI Application
```bash
python -m src.gui
```

### Run the CLI Quick Check
For a quick terminal check without launching the GUI:
```bash
python main.py
```

### Build Standalone Executables (.exe)
To package the desktop app into a standalone Windows executable (`dist/MyWE.exe`):
```bash
python scripts/build.py
```
Other targets: `python scripts/build.py headlessgui` builds the remote widget (`dist/HeadlessGUI.exe`), and `python scripts/build.py headless` builds the headless server itself (`dist/Headless.exe`, console app — put a `config.json` with your credentials and `HEADLESS_API_KEY` next to it).

---

## Headless Mode (server + remote widget)

Run the tracker on a headless machine (server, NAS, Raspberry Pi...) and view it from anywhere on your network.

**1. Start the headless server** (same `config.json` as the desktop app):
```bash
python headless.py --host 0.0.0.0 --port 8787 --interval 120
```
On first run it generates a random API key, saves it to `config.json` (`HEADLESS_API_KEY`) and prints the dashboard URL. It runs the same auto-relogin logic as the app (max 3 automatic logins per rolling hour, then it waits for a manual relogin).

**2. View the data** — any of:
- **Browser dashboard**: open `http://<server-ip>:8787/?key=YOUR_KEY` (auto-refreshing, color-coded gauge with remaining days and a Relogin button). The "Usage history" link opens `http://<server-ip>:8787/history?key=YOUR_KEY` — a chart of consumed quota over the full recorded history, with GB/hour average.
- **JSON API** (requires the `X-API-Key` header):
  - `GET /api/quota` — latest quota state
  - `GET /api/history` — full usage history (unlimited)
  - `POST /api/relogin` — manual re-login (always allowed)
- **Remote desktop widget** (`headlessgui.py` / `HeadlessGUI.exe`): the same widget UI as the main app, but it reads from the server's API instead of querying WE directly. Set the server URL and API key in its settings (gear icon); they're stored in its own `config.json` next to it.

---

## Project Structure

```
├── src/
│   ├── __init__.py
│   ├── gui.py          # Main Tkinter desktop application & Win32 system tray
│   └── capsolver.py    # Gemini AI OCR captcha solver module (urllib)
├── scripts/
│   └── build.py        # PyInstaller build automation script (MyWE / HeadlessGUI)
├── headless.py         # Headless server: HTML dashboard + JSON API (stdlib only)
├── headlessgui.py      # Remote desktop widget reading from the headless server
├── main.py             # Terminal quick-check CLI script
├── requirements.txt    # Build-only dependencies (PyInstaller)
├── README.md           # Project documentation
└── .gitignore          # Git ignore rules for session data and credentials
```

---

## License

This project is for personal educational use. Not affiliated with or endorsed by Telecom Egypt (WE).
Inspired by karimawi.
