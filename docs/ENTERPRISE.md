> **Older package.** This document covers the separate Enterprise.command build. It has no automatic lock, no approved downloads, no backup and no policy keys except `retention_days`. Use the Enterprise mode of the normal Mac app instead: [Security modes](MODES.md). Never run both, because they share one volume.

# Cloudfree Studio Enterprise for macOS

## Scope and startup

This is a separate Apple silicon build. Keep the existing Studio installation and its
data separate. No migration runs. Quit any other managed instance. Extract the
complete folder on a local disk. Check the ZIP digest against a trusted copy.
Open Enterprise.command in Terminal and leave the terminal open while using
Studio. A direct double click on Cloudfree.app shows a launch hint.

Choose a unique passphrase of at least 16 characters, confirm it and store it
under the organization's recovery procedure. There is no password reset.
The launcher forwards it on standard input to hdiutil. Studio stores the managed
workspace under ~/Library/Application Support/Cloudfree Studio Enterprise/
in Workspace.sparsebundle, an AES-256 encrypted sparse APFS image with a
160 GB virtual capacity. It grows as used. Keep enough physical space free.
The image includes chats, media, indexes, logs, local models and managed
temporary files. Native web storage is ephemeral. Studio
keeps favorites, layouts, workflows and unsent texts inside the volume. Pictures,
sound and clips made in the workspace are lost at exit until you save them.

Use Models for local imports where the catalog offers them. Supply the exact
files and the applicable licenses over an approved offline medium. Have IT
stage required engines and other catalog components inside the volume and
verify them before use. No engine binaries or model weights are fetched on
startup. Updates require replacement of the managed package by IT.

Save exports within the encrypted volume. Quit with Command-Q. Closing the
window leaves the server running. Wait for the disk to eject before closing
Terminal. After a crash, forced quit or busy-volume error, check Disk Utility
and eject the unlocked volume before leaving the device. Close files held by
other programs first. A new launch refuses to reuse an already mounted image.

## IT controls

Install the entire package read-only for standard users. Protect the launcher
as well as the bundle. This test artifact has an ad hoc signature and no
public notarization. Verify your distribution chain and apply organization
signing, application control and MDM before production rollout. Block use of
the ordinary edition and unapproved executables on restricted devices.

The managed server listens on loopback port 8884. A session
credential that is new for every server start protects UI access, and the app
sends it only to a server that signed a fresh random value with it. The signed resources include a server
marker. Server checks reject missing credentials, missing network restrictions,
unprotected storage and storage path overrides. The shell blocks normal
external navigation, browser handoff, the native notification bridge and
Web Inspector. The server disables remote model and update actions and the
OpenAI-compatible API. Local catalog import remains possible.

The sandbox-exec profile restricts IP traffic for the app and inherited
children. It also denies name resolution, opening other programs, and writes
to start items, the app itself and the supervisor's folder.
Python rejects nonlocal resolution, binds, connections and datagrams.
Startup checks kernel denial using IPv4 and IPv6 documentation addresses
without transmitting a datagram. The server listens on loopback only.
Apple may change or retire sandbox-exec and hdiutil. Revalidate each OS
upgrade. Never work around a failed startup by launching the ordinary server.

The file security-v2.jsonl at the volume root records startup, blocked
access and network samples. The watcher enumerates descendants via libproc
and samples IP sockets via lsof approximately every two seconds, even at idle.
A classified external peer or nonlocal listener, three consecutive sampling
errors or loss of the native parent trigger a request for server shutdown.
The audit log is local and mutable. It can miss brief flows, orphaned
processes and system services launched independently, including WebKit helpers.
It does not establish that no packets left the device.

Use a separately enforced outbound deny policy for IPv4, IPv6, DNS, proxies,
local relays and system helpers. Allow only required loopback traffic.
Monitor independently at the endpoint and network boundary. Protect against
other users and programs on the same Mac, including access to engine ports.
Keep the volume away from cloud sync, shared drives and unapproved backups.
Control the clipboard, screen capture, external file providers, OS diagnostics,
indexing and removable media through endpoint policy. A mounted image is
readable to the account that unlocked it. Encryption at rest covers the
closed image, not independent copies or system caches.

## Optional retention

The file /Library/Application Support/Cloudfree Studio/policy.json and its
parents must be root-owned, free of symlinks and unwritable by group and
others. The file accepts exactly one integer field. Example for 30 days

    {"retention_days": 30}

Absence or zero disables rotation. The range is 0 through 3650.
At the first launch after the image reaches that age, measured from its
filesystem creation time, the launcher moves the entire closed encrypted
image, including models and audit logs, to the user's Trash. A new workspace
requires a new passphrase. Failure to rotate prevents startup. This is
recoverable retention for a whole workspace. It provides no per-record
expiry, secure erasure, legal hold or backup purge. Manage disposal separately.
Test the policy on a disposable account before deploying it.

## Build and validate

Build the web UI, stage a fresh portable runtime with scripts/portable.py
and its --smoke option, then build mac-app/build.sh --release with
STUDIO_ENTERPRISE_BUILD=1 and STUDIO_PORTABLE_RUNTIME pointing at that
runtime. Distribute both files from mac-app/build together. Run
server/tests/test_enterprise.py and the ordinary server and UI suites.

On a managed test account verify a fresh start, failed unlock, relaunch,
local import, blocked remote actions, export destinations, shutdown,
ejection and policy expiry. Review logs and independent network traces
during startup, idle, processing, shutdown and failure recovery. Use
synthetic inputs before permitting sensitive workloads.
