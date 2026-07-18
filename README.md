# Nicotine+ Auto Queue

A small [Nicotine+](https://nicotine-plus.org/) plugin that lets an external program (a download manager, a script, anything) queue Soulseek downloads without talking to Nicotine+ directly. It watches a JSON "inbox" file, queues whatever it finds using Nicotine+'s own download API, and writes back the live state of every transfer so the external program can track completion.

This was built to let [Headphones](https://github.com/rembo10/headphones) (a music library manager) trigger downloads through Nicotine+, while still using another tool (e.g. [slskd](https://github.com/slskd/slskd)) for searching. Nothing in the plugin is Headphones-specific though — any program that can read/write JSON files can use it.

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

## Settings

Configurable from Nicotine+'s plugin settings dialog:

| Setting | Default | Description |
|---|---|---|
| `poll_interval` | `15` | Seconds between checks of the queue file |

## Notes

- Multiple entries can be written at once (a list of `[user, path]` pairs); the plugin drains the whole file each cycle.
- Writes to the queue file use `fcntl` file locking so it's safe to append from a producer while the plugin is mid-read.
- The plugin only *reads* `queue.json` and only *writes* `status.json` — it never deletes or modifies files outside `~/nicotine_inbox/`.
