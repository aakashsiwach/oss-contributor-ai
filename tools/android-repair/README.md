# Android Repair Assistant (Windows + local MCP)

Free-first, open-source diagnostic companion for Android device recovery. Initial target: OPPO A12.

## What this starter does

- Detects Android devices visible through Android Debug Bridge (ADB).
- Lists ADB device state and basic properties when the device permits authorized debugging.
- Detects Fastboot devices (if the model/bootloader exposes Fastboot).
- Collects safe, non-destructive diagnostic output for technician review.
- Offers an optional local Ollama endpoint to summarize diagnostic text.
- Provides an optional local MCP server for MCP-capable desktop/IDE clients running on the same Windows PC.

## What it does not do

- It does not guess, brute-force, crack, or bypass a screen PIN.
- It does not exploit OPPO/MediaTek security, remove account verification, or perform hidden destructive operations.
- It does not claim ADB access is available while the phone is locked; modern Android usually requires USB debugging to have been enabled and this computer authorized beforehand.
- It does not guarantee data-preserving unlock. Official recovery may require a factory reset and can trigger Google account verification.

## Requirements

- Windows 10/11
- Python 3.11+
- Android Platform Tools (ADB/Fastboot) installed and on PATH
- Optional: Ollama running locally at `http://127.0.0.1:11434`
- Optional MCP integration: `pip install "mcp[cli]"`

## Run the GUI

```powershell
cd tools/android-repair
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

## Run the local MCP server

```powershell
pip install "mcp[cli]"
python mcp_server.py
```

Configure this as a **local stdio MCP server** in a desktop/IDE MCP host. The server runs on the same PC as the USB device and exposes read-only diagnostic tools. ChatGPT cloud MCP connectors cannot directly access localhost or your PC's USB hardware; use a local MCP-capable desktop bridge/client, or use the GUI and paste its diagnostic report into ChatGPT.

## OPPO A12 recovery note

For a forgotten 4-digit screen PIN, this app can help identify device state and prepare a support/repair report, but it cannot decrypt user data or safely remove the lock. Contact an OPPO service center for official recovery options. Before any reset, understand that local data may be erased and the phone may ask for the previously synced Google account after reset.

## Security

- ADB commands are limited to read-only diagnostics.
- No shell command is accepted from AI/model output.
- No unlock/reset/flash command is exposed through MCP.
- Keep USB debugging disabled unless needed, and revoke debugging authorizations afterward.
