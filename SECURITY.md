# Security and recovery boundaries

Use disposable data until live tests pass. Telegram can restrict access or delete data. Private Telegram channels are cloud chats. Original mode exposes filenames and contents to Telegram. Encrypted mode still reveals traffic, object sizes and timestamps. The exported key and its passphrase open snapshots and encrypted files. Legacy plaintext exports remain sensitive. New exports use Argon2id (64 MiB, three iterations, one lane) with a random salt and AES-GCM. Store it offline on encrypted removable storage. Losing it can permanently prevent recovery.

DPAPI protects the saved session, API settings and local recovery key for the Windows user. It cannot protect against malware running as that user. SQLite, staging, local cache and demo storage are readable to processes with profile access. Use device encryption and protect your Windows account. Revoke sessions from Telegram's Devices screen if the machine is lost. Uninstall preserves the profile and channels.

The Explorer helper uses inherited standard streams, no network listener. Keep the driver updated. Never send credentials, snapshots, databases, logs with personal information or recovery keys in public issues.

Before distribution review licenses and supply applicable notices and source offers, particularly Qt/PySide6 LGPLv3 and WinFsp GPL with its applicable exceptions or commercial licensing. Review Telethon MIT, cryptography Apache/BSD, .NET, Python, PyInstaller and all transitive dependencies. This development build has no completed redistribution audit.
