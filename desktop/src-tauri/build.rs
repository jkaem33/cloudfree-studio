// The commands of the app. Tauri lets every page call a command that is not declared here; a declared one needs a
// permission in capabilities/, which only the app's own pages have. `local_only` in the commands checks the same again.
const COMMANDS: &[&str] = &[
    // main.rs, capabilities/default.json
    "get_view",
    "retry",
    "open_log",
    "open_log_folder",
    "run_diagnostics",
    "copy_details",
    "choose_repo",
    // dialog.rs, capabilities/dialog.json
    "dialog_view",
    "dialog_ready",
    "dialog_answer",
    "dialog_cancel",
    "dialog_pick",
];

fn main() {
    let manifest = tauri_build::AppManifest::new().commands(COMMANDS);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest)).expect("tauri-build failed");
}
