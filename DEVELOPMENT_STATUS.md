# SaboDrive development status and remaining tasks

**Experimental checkpoint, not release-ready.** The local demo uses real disk files. No Telegram login, real channel changes, physical drive mount or reboot test was performed. Keep original files.

## Implemented

- [x] Windows Python 3.12 dependencies, SQLite schema v1 with transactions and UUIDs, DPAPI and mock storage
- [x] Telethon login, password challenge, saved session, private channel creation, ID and ownership checks, document transport and limit lookup in source
- [x] Staging, streaming splitting, part and whole hashes, resumable queue, duplicate references, range reads, cache, encrypted folders, verified full metadata backups and empty-profile restore
- [x] C# WinFsp host compiled with winfsp.net 2.2.26323 and self-contained .NET publish. Python 3.12 winfspy wheel unavailable
- [x] Desktop onboarding, demo, folder navigation, upload and download, rename, recycle and restore, channel and transfer tables, tray and basic drive settings
- [x] PyInstaller and Inno Setup build scripts, source and recovery instructions

## Verified locally

18 pytest cases passed on Windows 11 with Python 3.12.10. Tests include Windows DPAPI, mocked channel privacy checks, illegal names, 5 GB split arithmetic only, small multipart plain and encrypted round trips, restart after network interruption, cache eviction, deduplication, recycle, tampered index, missing and corrupt parts, zero-byte files, failed backup staging retention, Python callback simulation and offscreen Qt demo. A sample 10,000-row SQLite listing took 64 ms excluding rendering. No live destructive tests. Repeat with the README commands.

## Next work in priority order

1. [ ] Verify the generated app and installer on clean Windows 10 and 11 x64 VMs. Install official WinFsp and test mount, unmount, Explorer copy/paste, file locks, simultaneous handles, volume and ACL behavior, shutdown and interrupted writes. The current bridge serializes requests. Verify security callbacks and NT status propagation.
2. [ ] Add opt-in integration tests using dedicated private test channels. Verify login, 2FA, channel ownership, rate limits, upload, file references, fresh-session restore and revocation. Add resend and QR, global flood scheduling, retry/backoff, shared-channel fallback and account switching. Reconcile ambiguous sends to avoid orphan documents.
3. [ ] Protect interrupted imports and open writes with a durable journal, recovery UI, fsync boundaries, cancellation and safe shutdown. Handle failed directory changes and rollback channel renames. Coordinate concurrent backups and single-writer access across PCs. Prevent reusing missing duplicate content.
4. [ ] Support editing existing files, versioned atomic overwrites, attributes, temporary Office files, cross-channel verified moves/copies and retention-aware permanent deletion. Keep shared references safe. Review original timestamps, reserved names and large directory pagination.
5. [ ] Exercise real >2 GB and >100 GB files, byte parity and VLC, MPV, Photos, PDF and Windows Media Player seeking. Add adaptive prefetch, seek cancellation, interactive priority, offline pinning, thumbnails and cache/staging location selection. Reduce per-block and per-snapshot overhead.
6. [ ] Implement authenticated incremental metadata updates, Telegram index discovery, managed-message recovery scanner, access hash refresh, encrypted portable key export and safer key rotation. Validate hostile imports and recover the previous profile atomically on restore failures.
7. [ ] Add managed-only phone sync, album import, missing-file reconciliation, full transfer progress/speed/ETA and controls, network limits, folder drops, grid view, multiselect, context menus, advanced settings, notifications, auto-lock and repair tools.
8. [ ] Run extended failure, performance, privacy and security reviews. Test upgrades and uninstall, collect dependency license notices, sign binaries and verify all acceptance criteria before release.

See README.md for source layout, PowerShell commands, current restrictions and profile recovery.

## Build checkpoint
PyInstaller built dist/SaboDrive/SaboDrive.exe with the self-contained host. The isolated packaged launch created a SaboDrive window. Inno Setup produced dist/SaboDrive-Setup.exe (73,409,296 bytes). Installer execution and installed app behavior remain untested. Binaries are local and ignored by Git.

## Recovery checkpoint
22 offline tests passed. Schema v2 journals open writes and persists unsaved index changes. Interrupted staging stays local. Recovery saves an exclusive .partial copy. Resuming and deduplicating recheck verified parts without using cache. Verify checks synchronized files. Rename failures leave local titles intact. Test coverage includes simulated process loss, failed writes, concurrent backup mutations and a missing duplicate source. Real power loss, driver and Telegram tests remain outstanding.

## Key protection checkpoint
24 offline tests passed. New recovery exports require a passphrase. An authenticated snapshot and its DPAPI-protected key commit in one SQLite transaction. Tested wrong passphrases, altered envelopes, legacy import, malicious authenticated metadata and restart after restore. The app now rejects snapshots above 256 MiB. Test actual cross-machine recovery and implement bounded incremental snapshots before relying on large profiles.
