// Run before every test file (bunfig.toml): the tests never see the settings a machine's daemon runs with. Its
// environment (the build sets these for the daemon, and a shell started from the session has them) would otherwise
// limit what the engine syncs in every test (PROTONDRIVE_SYNC_ONLY) and where its folder is (PROTON_DRIVE_SYNC_DIR).
for (const name of ['PROTONDRIVE_SYNC_ONLY', 'PROTONDRIVE_FROZEN', 'PROTONDRIVE_PUBLISHABLE', 'PROTON_DRIVE_SYNC_DIR']) {
    delete process.env[name];
}
