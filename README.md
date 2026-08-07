# Nicotine+ Auto Queue

A small [Nicotine+](https://nicotine-plus.org/) plugin that lets an external program (a download manager, a script, anything) queue Soulseek downloads without talking to Nicotine+ directly. It watches a JSON "inbox" file, queues whatever it finds using Nicotine+'s own download API, and writes back the live state of every transfer so the external program can track completion.

It can also keep its downloads two-way synced with a running [slskd](https://github.com/slskd/slskd) instance, so both clients end up working on the same files regardless of which one a download originated in.

This was built to let [Headphones](https://github.com/rembo10/headphones) (a music library manager) trigger downloads through Nicotine+, while still using slskd for searching (and for anything else that queues downloads in slskd directly, e.g. soularr/Lidarr). Nothing in the plugin is Headphones-specific though — any program that can read/write JSON files can use the inbox/status side, independently of the slskd sync.

## How it works

- Drop `[username, virtual_path]` pairs into `~/nicotine_inbox/queue.json`.
- The plugin polls that file every few seconds, queues each entry via `core.downloads.enqueue_download()`, and empties the file.
- It continuously writes `~/nicotine_inbox/status.json`: a flat list of every transfer Nicotine+ currently knows about (`username`, `virtual_path`, `folder_path`, `status`, `size`), refreshed on a timer and whenever a download finishes.
- Your program reads `status.json` to know what's queued, transferring, finished, or dead (`Cancelled`, `User logged off`, `Connection timeout`, etc. — see `pynicotine.transfers.TransferStatus` for the full list of status strings).

No polling of Nicotine+ internals from outside the process, no D-Bus, no extra dependencies — just two JSON files and a background thread running inside Nicotine+ itself.

## Installation

Copy the `autoqueue` folder into Nicotine+'s **user data** plugin directory (not `~/.config/nicotine`, which is config-only):

```bash
cp -r autoqueue ~/.local/share/nicotine/plugins/
```

Then in Nicotine+: **Preferences → Plugins → Auto Queue → enable**.

## Example: queueing a download

```python
import json, os

QUEUE_FILE = os.path.expanduser('~/nicotine_inbox/queue.json')
os.makedirs(os.path.dirname(QUEUE_FILE), exist_ok=True)

with open(QUEUE_FILE, 'w') as f:
    json.dump([["someuser", "Music\\Artist\\Album\\01 - Track.flac"]], f)
```

Within one poll cycle, Nicotine+ will start queueing the download. Poll `~/nicotine_inbox/status.json` afterwards to watch it progress.

## Syncing with slskd (optional)

Set `slskd_api_url` (e.g. `http://localhost:5030/api/v0`) and `slskd_api_key` in the plugin settings to enable two-way sync, each poll cycle:

- **slskd → Nicotine+**: any non-completed download slskd has queued (from its own web UI, or from something like soularr/Lidarr talking to slskd directly) gets mirrored into Nicotine+ via `enqueue_download()`.
- **Nicotine+ → slskd**: any pending (not-yet-`Finished`) audio download in Nicotine+ gets pushed to slskd via `POST /transfers/downloads/{username}`.

Both directions dedupe on **release**, not on the exact (user, path) pair: the album/compilation folder name (or the track title itself, for a loose single file). This matters because the same release is often available from more than one user — deduping by username would happily queue it a second time from someone else, doubling the transfer for nothing. Concretely: all tracks belonging to one release from one user/directory get queued together in the same pass, but once that release is known, a *different* user's copy of it is skipped. Leave `slskd_api_url` empty to disable this entirely and run as a plain Nicotine+ queue/status bridge.

Generic multi-disc folder names ("CD1", "Disc 2", ...) aren't distinctive enough to dedupe/match on by themselves — countless unrelated box sets all have a folder literally named "CD2". When the current folder looks like a bare disc number, the parent folder above it is folded in too, so the release key stays specific to that one release.

### Alternative-source search

When a release's current source fails outright (an unreachable/offline user — nothing gets through for any file in that release), the plugin searches slskd's network for a *different* user offering the same release and queues that instead:

- A release pushed to slskd that the target user rejects gets re-searched, and a new source (if found) is queued in slskd.
- A Nicotine+ transfer that dead-ends (`Cancelled`, `User logged off`, `Connection timeout`, `Local file error`, ...) gets re-searched too, and a new source (if found) is queued in Nicotine+.

Both directions use the failed release's key as the search text, prefer a result with a free upload slot, and take whichever other user offers the most matching files. A given (user, release) pairing that fails is backed off for 30 minutes before being retried, and searches are capped per poll cycle (`slskd_alt_search_max_per_run`) so a large batch of failures can't make one cycle take forever.

## Settings

Configurable from Nicotine+'s plugin settings dialog:

| Setting | Default | Description |
|---|---|---|
| `poll_interval` | `15` | Seconds between checks of the queue file |
| `slskd_api_url` | *(empty)* | Base URL of slskd's API, e.g. `http://localhost:5030/api/v0`. Empty disables slskd sync. |
| `slskd_api_key` | *(empty)* | slskd API key, sent as the `X-API-Key` header. |
| `slskd_sync_max_per_run` | `60` | Max files pushed to slskd per cycle, so a large backlog can't make one cycle run long. |
| `slskd_alt_search_max_per_run` | `5` | Max alternative-source searches per cycle. Each search takes several seconds, so this bounds cycle time. |

## Notes

- Multiple entries can be written at once (a list of `[user, path]` pairs); the plugin drains the whole file each cycle.
- Writes to the queue file use `fcntl` file locking so it's safe to append from a producer while the plugin is mid-read.
- The plugin only *reads* `queue.json` and only *writes* `status.json` — it never deletes or modifies files outside `~/nicotine_inbox/`.
- The slskd API key lives in your local Nicotine+ settings, never in this repo — don't hardcode it if you fork/modify the plugin.
