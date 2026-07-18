import fcntl
import json
import os
import threading
import time
from urllib.parse import quote

import requests

from pynicotine.pluginsystem import BasePlugin

INBOX_DIR = os.path.expanduser('~/nicotine_inbox')
QUEUE_FILE = os.path.join(INBOX_DIR, 'queue.json')
STATUS_FILE = os.path.join(INBOX_DIR, 'status.json')

AUDIO_EXTENSIONS = (
    '.mp3', '.flac', '.wav', '.m4a', '.aac', '.ogg', '.wma', '.dsf',
    '.ape', '.alac', '.aiff', '.opus',
)


class Plugin(BasePlugin):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.settings = {
            'poll_interval': 15,
            'slskd_api_url': '',
            'slskd_api_key': '',
            'slskd_sync_max_per_run': 60,
        }
        self.metasettings = {
            'poll_interval': {
                'description': 'Seconds between checks of the download queue file',
                'type': 'int',
                'minimum': 1,
            },
            'slskd_api_url': {
                'description': (
                    "Base URL of slskd's API, e.g. http://localhost:5030/api/v0. "
                    "Leave empty to disable syncing with slskd."
                ),
                'type': 'string',
            },
            'slskd_api_key': {
                'description': "API key for slskd (sent as the X-API-Key header).",
                'type': 'string',
            },
            'slskd_sync_max_per_run': {
                'description': (
                    'Max number of files pushed to slskd per poll cycle. '
                    'Keeps a big backlog from making one cycle run long.'
                ),
                'type': 'int',
                'minimum': 1,
            },
        }
        self.running = False
        self.thread = None

    def init(self):
        os.makedirs(INBOX_DIR, exist_ok=True)
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        self.log("Auto Queue started, watching %s" % QUEUE_FILE)

    def disable(self):
        self.running = False

    def _loop(self):
        while self.running:
            try:
                self._process_queue()
                transfers = self._collect_transfers()
                self._write_status(transfers)
                self._sync_from_slskd(transfers)
                self._sync_to_slskd(transfers)
            except Exception as e:
                self.log(f"Auto Queue error: {e}")

            time.sleep(self.settings.get('poll_interval', 15))

    # -- external inbox (any program can drop [username, virtual_path] pairs here) --

    def _process_queue(self):
        if not os.path.exists(QUEUE_FILE):
            return

        with open(QUEUE_FILE, 'a+') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            content = f.read()

            try:
                entries = json.loads(content) if content.strip() else []
            except json.JSONDecodeError:
                entries = []

            if entries:
                f.seek(0)
                f.truncate()
                json.dump([], f)

            fcntl.flock(f, fcntl.LOCK_UN)

        for entry in entries:
            if not isinstance(entry, list) or len(entry) < 2:
                continue

            user, virtual_path = entry[0], entry[1]

            try:
                self.core.downloads.enqueue_download(user, virtual_path)
                self.log(f"Queued download from {user}: {virtual_path}")
            except Exception as e:
                self.log(f"Failed to queue download from {user} ({virtual_path}): {e}")

    # -- status file (any program can read this to track transfer progress) --

    def _collect_transfers(self):
        transfers = []

        for transfer in self.core.downloads.transfers.values():
            transfers.append({
                'username': transfer.username,
                'virtual_path': transfer.virtual_path,
                'folder_path': transfer.folder_path,
                'status': transfer.status,
                'size': transfer.size,
            })

        return transfers

    def _write_status(self, transfers):
        tmp_path = STATUS_FILE + '.tmp'
        with open(tmp_path, 'w') as f:
            json.dump(transfers, f)
        os.replace(tmp_path, STATUS_FILE)

    def download_finished_notification(self, user, virtual_path, real_path):
        self.log(f"Download finished from {user}: {virtual_path}")
        self._write_status(self._collect_transfers())

    # -- two-way sync with slskd, so both clients work on the same downloads --

    def _slskd_api_url(self):
        return self.settings.get('slskd_api_url', '').rstrip('/')

    def _slskd_headers(self):
        return {'X-API-Key': self.settings.get('slskd_api_key', '')}

    def _fetch_slskd_downloads(self, api_url):
        resp = requests.get(f'{api_url}/transfers/downloads', headers=self._slskd_headers(), timeout=10)
        resp.raise_for_status()
        return resp.json()

    def _sync_from_slskd(self, known_transfers):
        # Anything slskd already has queued/active gets mirrored into
        # Nicotine+, so Nicotine+ works on it too (soularr/Lidarr or
        # slskd's own web UI can queue downloads directly in slskd).
        api_url = self._slskd_api_url()
        if not api_url:
            return

        known = {(t['username'], t['virtual_path']) for t in known_transfers}

        try:
            slskd_downloads = self._fetch_slskd_downloads(api_url)
        except Exception as e:
            self.log(f"failed to fetch slskd downloads: {e}")
            return

        for transfer in slskd_downloads:
            user = transfer.get('username')
            for directory in transfer.get('directories', []):
                for file in directory.get('files', []):
                    if file.get('state', '').startswith('Completed'):
                        continue

                    filename = file.get('filename')
                    if not user or not filename or (user, filename) in known:
                        continue

                    try:
                        self.core.downloads.enqueue_download(user, filename, size=file.get('size', 0))
                        self.log(f"mirrored from slskd: {user} - {filename}")
                        known.add((user, filename))
                    except Exception as e:
                        self.log(f"failed to queue {user} - {filename} from slskd: {e}")

    def _sync_to_slskd(self, known_transfers):
        # Anything Nicotine+ has pending gets pushed to slskd too, so
        # slskd's own connection also works on getting it.
        api_url = self._slskd_api_url()
        if not api_url:
            return

        pending = [
            t for t in known_transfers
            if t['status'] != 'Finished' and t['virtual_path'].lower().endswith(AUDIO_EXTENSIONS)
        ]
        if not pending:
            return

        try:
            slskd_downloads = self._fetch_slskd_downloads(api_url)
        except Exception as e:
            self.log(f"failed to fetch slskd downloads for sync: {e}")
            return

        slskd_known = set()
        for transfer in slskd_downloads:
            user = transfer.get('username')
            for directory in transfer.get('directories', []):
                for file in directory.get('files', []):
                    slskd_known.add((user, file.get('filename')))

        max_per_run = self.settings.get('slskd_sync_max_per_run', 60)
        added = 0

        for t in pending:
            if added >= max_per_run:
                break

            key = (t['username'], t['virtual_path'])
            if key in slskd_known:
                continue

            url = f"{api_url}/transfers/downloads/{quote(t['username'], safe='')}"
            payload = [{'filename': t['virtual_path'], 'size': t.get('size', 0)}]

            try:
                r = requests.post(url, headers=self._slskd_headers(), json=payload, timeout=5)
                if r.ok:
                    self.log(f"mirrored to slskd: {t['username']} - {t['virtual_path']}")
                    added += 1
                else:
                    self.log(f"slskd rejected {t['username']} - {t['virtual_path']}: HTTP {r.status_code}")
            except requests.RequestException as e:
                self.log(f"failed to push {t['username']} - {t['virtual_path']} to slskd: {e}")
