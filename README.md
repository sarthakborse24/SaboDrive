# SaboDrive for Windows

Experimental single-PC Telegram storage client. Start with **Open local demo** and disposable files. The desktop client works independently of Explorer. Live Telegram and the WinFsp mount still require testing. Never use this build as the sole copy of a file.

## Start on Windows x64

1. Run the locally built `dist\SaboDrive-Setup.exe` or open `dist\SaboDrive\SaboDrive.exe` with its entire folder intact. Builds are unsigned. Git contains source only.
2. Choose **Open local demo**. Create Vacation, double-click it, upload a file and wait for **Transfers → complete**. Select the file under Files and choose Download into an empty directory. The mock provider writes to local disk and uses 8 MiB parts.
3. For Explorer, install [WinFsp](https://winfsp.dev/rel/) separately using its official installer. Select a free letter and click Mount. Default T if available. Capacity and free space displayed by Explorer are synthetic, both default to 1 TiB. Change under Drive settings. Unmount before exiting. Use Exit to quit instead of closing to tray.
4. Only after reviewing [status](DEVELOPMENT_STATUS.md), obtain personal API ID and hash from [API development tools](https://my.telegram.org). Enter them locally along with the international phone number. Send code, Sign in, then enter your two-step password if prompted. Saved sessions are Windows-user protected. Never share them.
5. Export the recovery key to secure removable storage before live writes. Enter a strong unique passphrase and store it separately. New exports use Argon2id and AES-256-GCM. Previous 64-character hex keys can still be imported. Creating a top-level folder creates a private channel. Root files use SaboDrive_Root. Nested folders reuse their parent channel. Encrypted folders use opaque remote names. Backup now writes encrypted metadata into SaboDrive_Index. Each verified upload also triggers a full snapshot. This can be slow and consume bandwidth and Telegram rate limits.
6. Keep a separate copy of snapshot.enc from the profile. For recovery, sign into the same account on a fresh profile and choose Restore index **before** creating any folders or backups. Supply the exported key and authenticated snapshot. You can manually download SaboDrive.enc from your managed index channel. Demo restoration additionally needs the original mock storage. Keep the old profile intact. Session-specific channel access hashes may need refreshing after a new login.

## Develop from PowerShell

Use Python 3.12 x64, uv, .NET SDK 10 or compatible newer SDK, and Inno Setup 6 installed per user. Run from the repository root.

```powershell
uv venv --python 3.12
uv pip install -r requirements.txt
dotnet publish drive -c Release -r win-x64 --self-contained true -o build/host
.\.venv\Scripts\python.exe main.py
.\.venv\Scripts\python.exe -m pytest -q
.\build.ps1
```

## Source map and design

| File | Responsibility |
|---|---|
| main.py | PySide6 UI, qasync loop, tray, desktop transfer worker, profile lock |
| local.py | SQLite WAL schema, DPAPI, name validation, rotating event log and disk mock |
| telegram_store.py | Telethon user session, private managed channel checks, aligned document reads |
| engine.py | UUID namespace, staging, hashing, multipart journal, LRU, snapshots, recovery |
| mount.py | File handles, path resolution and inherited child process pipes |
| drive/ | C# WinFsp callbacks and per-user volume security descriptor |
| test_*.py | Offline pytest coverage |
| build.ps1, setup.iss, requirements.txt | Windows build and pinned Python environment |

SQLite nodes represent files and folders. Channel IDs and access hashes are stored separately. Parts reference shared content IDs. Exact duplicates within a channel and encryption boundary share storage. Recycle hides records while retaining remote content. No permanent remote deletion. Verified part rows survive retry. Pause takes effect between parts. A failed backup keeps staged data. Reads map offsets to parts and verify SHA-256 per 512 KiB block. AES-GCM uses independent random nonces with content and position as associated data. Encrypted parts reserve 28 bytes per block. Explorer reads use bounded adaptive read-ahead. Choose More → Keep offline for a local copy of a file or current folder contents. Release offline copy removes the pin. Pinned files and cache are local plaintext. Cache defaults to 5 GiB. Clear cache leaves staging intact.

## Troubleshooting

- Profile files live under %LOCALAPPDATA%\SaboDrive. Never remove this directory while uploads are pending. Use Recovery to save interrupted writes as .partial copies for inspection. Do not assume the write finished.
- If mounting fails, check WinFsp, the bundled host, and drive letter. Use the desktop file browser while investigating. Explorer edits stage a full verified copy unless overwriting from scratch. Recycle bin retains previous versions. For interrupted edits use Recovery → Restore previous version. Partial bytes are retained.
- If a transfer fails, preserve the original, check connectivity, available disk space and channel privacy, then Resume. Leave enough free space for the full staging copy plus one part. Do not rename or share managed channels from Telegram.
- See [security](SECURITY.md) and [remaining tasks](DEVELOPMENT_STATUS.md) before testing with personal data.

Reference material used for integration includes [Telegram file API](https://core.telegram.org/api/files), [Telethon](https://docs.telethon.dev/en/stable/modules/client.html), [WinFsp](https://winfsp.dev/doc/WinFsp-Tutorial/), [Windows DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) and [cryptography AEAD](https://cryptography.io/en/latest/hazmat/primitives/aead/).

## Optional integration tests

Default pytest runs skip both live tests. Publish the host before running the offline suite to include the compiled pipe probe. For a real driver test in an isolated Windows test environment, install WinFsp and run the following. The test mounts a free letter using temporary mock storage and unmounts it on exit.

```powershell
$env:SABO_MOUNT_TEST = "temporary"
try { .\.venv\Scripts\python.exe -m pytest integration/test_windows_live.py -q } finally { Remove-Item Env:SABO_MOUNT_TEST }
```

For the Telegram test, use a separate Windows profile with a dedicated test Telegram account. Sign in locally using SaboDrive and exit the app. This test creates one private test channel and uploads a random binary document. It leaves both in place for inspection. Never point it at a personal account.

```powershell
$env:SABO_TEST_USER_ID = Read-Host "Dedicated test account numeric ID"
$env:SABO_TELEGRAM_TEST = "create-private-test-channel"
try { .\.venv\Scripts\python.exe -m pytest integration/test_telegram_live.py -q } finally { Remove-Item Env:SABO_TELEGRAM_TEST, Env:SABO_TEST_USER_ID }
```

### Files and transfers

More → Import folder imports a directory tree, including empty directories. Folder drops work too. Links, junctions and common Windows temporary files are skipped. Choose a synchronized file and More → Copy to folder or Move to folder. Cross-channel transfers stage and verify a copy before recycling the source. Moving an encrypted file into an unencrypted destination is blocked. If the source changes before verification the move retains the source.

Pause and Cancel stop at part boundaries. Resume all resumes paused transfers only. Select a cancelled or failed row and click Resume to retry it. Staging stays on disk. Clear completed removes queue history only. The upload rate and time remaining refer to the current Telegram part and exclude verification and index backup.
