# SaboDrive development status and remaining tasks

**Experimental checkpoint, not release-ready.** The local demo uses real disk files. No Telegram login, real channel changes, physical drive mount or reboot test was performed. Keep original files.

## Implemented

- [x] Windows Python 3.12 dependencies, SQLite schema v5 with transactions and UUIDs, DPAPI and mock storage
- [x] Telethon login, password challenge, saved session, private channel creation, ID and ownership checks, document transport and limit lookup in source
- [x] Staging, streaming splitting, part and whole hashes, resumable queue, duplicate references, range reads, cache, encrypted folders, verified full metadata backups and empty-profile restore
- [x] C# WinFsp host compiled with winfsp.net 2.2.26323 and self-contained .NET publish. Python 3.12 winfspy wheel unavailable
- [x] Desktop onboarding, demo, folder navigation, upload and download, rename, recycle and restore, channel and transfer tables, tray and basic drive settings
- [x] PyInstaller and Inno Setup build scripts, source and recovery instructions

## Verified locally

34 pytest cases passed on Windows 11 with Python 3.12.10. Tests include Windows DPAPI, mocked channel privacy checks, illegal names, 5 GB split arithmetic only, small multipart plain and encrypted round trips, restart after network interruption, cache eviction, deduplication, recycle, tampered index, missing and corrupt parts, zero-byte files, failed backup staging retention, Python callback simulation, compiled C# callback and pipe probe, encrypted portable keys, restart-safe offline files, read-ahead and edits with version recovery and offscreen Qt demo. A sample 10,000-row SQLite listing took 64 ms excluding rendering. No live destructive tests. Repeat with the README commands.

## Next work in priority order

1. [ ] Verify the generated app and installer on clean Windows 10 and 11 x64 VMs. Install official WinFsp and test mount, unmount, Explorer copy/paste, file locks, simultaneous handles, volume and ACL behavior, shutdown and interrupted writes. The current bridge serializes requests. Verify security callbacks and NT status propagation.
2. [ ] Run the two documented opt-in integration tests in isolated environments. Verify login, 2FA, channel ownership, rate limits, upload, file references, fresh-session restore and revocation. Add QR, shared-channel fallback and account switching. Validate resend, persistent wait handling and bounded retries against the live API. Reconcile ambiguous sends to avoid orphan documents.
3. [ ] Stress-test the new journal and recovery UI under power loss. Harden shutdown and exercise cancellation during network stalls. Handle failed directory changes and rollback channel renames. Coordinate concurrent backups and single-writer access across PCs.
4. [ ] Verify synchronized edits and previous versions on an actual volume. Add atomic rename replacement, attributes, temporary Office files, cross-channel folder moves and server-assisted copying and retention-aware permanent deletion. Keep shared references safe. Review original timestamps, reserved names and large directory pagination.
5. [ ] Exercise real >2 GB and >100 GB files, byte parity and VLC, MPV, Photos, PDF and Windows Media Player seeking. Tune read-ahead and seek cancellation with actual players. Add interactive priority, thumbnails and cache/staging location selection. Reduce per-block and per-snapshot overhead.
6. [ ] Implement authenticated incremental metadata updates, Telegram index discovery, managed-message recovery scanner, access hash refresh, safer key rotation. Validate hostile imports and recover the previous profile atomically on restore failures.
7. [ ] Extend manual managed-channel inbox with automatic phone sync, album import, missing-file reconciliation, download transfer history, network limits, resilient bulk import, grid view, multiselect, context menus, advanced settings, notifications, auto-lock and repair tools.
8. [ ] Run extended failure, performance, privacy and security reviews. Test upgrades and uninstall, collect dependency license notices, sign binaries and verify all acceptance criteria before release.

See README.md for source layout, PowerShell commands, current restrictions and profile recovery.

## Build checkpoint
PyInstaller built dist/SaboDrive/SaboDrive.exe with the self-contained host. The isolated packaged launch created a SaboDrive window. Inno Setup produced dist/SaboDrive-Setup.exe (73,426,890 bytes). Installer execution and installed app behavior remain untested. Binaries are local and ignored by Git.

## Recovery checkpoint
22 offline tests passed. Schema v2 journals open writes and persists unsaved index changes. Interrupted staging stays local. Recovery saves an exclusive .partial copy. Resuming and deduplicating recheck verified parts without using cache. Verify checks synchronized files. Rename failures leave local titles intact. Test coverage includes simulated process loss, failed writes, concurrent backup mutations and a missing duplicate source. Real power loss, driver and Telegram tests remain outstanding.

## Key protection checkpoint
24 offline tests passed. New recovery exports require a passphrase. An authenticated snapshot and its DPAPI-protected key commit in one SQLite transaction. Tested wrong passphrases, altered envelopes, legacy import, malicious authenticated metadata and restart after restore. The app now rejects snapshots above 256 MiB. Test actual cross-machine recovery and implement bounded incremental snapshots before relying on large profiles.

## Explorer and version checkpoint
The self-contained C# host exposes --probe for isolated callback and inherited-pipe testing. It passed against the Python backend without a driver. Offline copies survive restart and cache clear. Read-ahead adapts up to four blocks. Schema v3 separates edited content generations, preserves the old version in Recycle bin and keeps it visible in backups until the replacement verifies. Recovery can restore the old file after interrupted edits. Pinned copies remain with the previous version. Pin the replacement again if needed. Real Explorer behavior remains unverified.

## File management and transfer checkpoint
33 passed, 2 live tests skipped. Schema v4 journals cross-channel moves. Desktop More supports folder import, verified copy and move for synchronized files. New tests cover interrupted moves, nested folders, blocked encryption downgrade, saved Telegram flood waits and cancellation at the last part. Telegram upload progress and resend paths remain unverified live.


## Pause at requested usage cutoff

34 offline tests passed, 2 live tests skipped. Schema v5 adds a manual document inbox for selected managed unencrypted channels. Scans up to 100 messages per batch, validates filenames and hashes on import. Tested with a mock only. Photo messages, periodic reconciliation, album grouping and deleted-message detection remain pending.

**Resume here** — rebuild with .\build.ps1 first. Local Windows builds predate the cross-channel, transfer control, flood-wait and inbox updates. Smoke-test the new packages, then follow the priority list above. No Telegram account or real driver was used during this session.
