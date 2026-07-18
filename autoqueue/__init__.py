import fcntl
import json
import os
import threading
import time

from pynicotine.pluginsystem import BasePlugin

INBOX_DIR = os.path.expanduser('~/nicotine_inbox')
QUEUE_FILE = os.path.join(INBOX_DIR, 'queue.json')
STATUS_FILE = os.path.join(INBOX_DIR, 'status.json')


class Plugin(BasePlugin):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.settings = {
            'poll_interval': 15,
        }
        self.metasettings = {
            'poll_interval': {
                'description': 'Seconds between checks of the download queue file',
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
                self._write_status()
            except Exception as e:
                self.log(f"Auto Queue error: {e}")

            time.sleep(self.settings.get('poll_interval', 15))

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

    def _write_status(self):
        transfers = []

        for transfer in self.core.downloads.transfers.values():
            transfers.append({
                'username': transfer.username,
                'virtual_path': transfer.virtual_path,
                'folder_path': transfer.folder_path,
                'status': transfer.status,
                'size': transfer.size,
            })

        tmp_path = STATUS_FILE + '.tmp'
        with open(tmp_path, 'w') as f:
            json.dump(transfers, f)
        os.replace(tmp_path, STATUS_FILE)

    def download_finished_notification(self, user, virtual_path, real_path):
        self.log(f"Download finished from {user}: {virtual_path}")
        self._write_status()
