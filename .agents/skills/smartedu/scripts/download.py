#!/usr/bin/env python3
"""Download SmartEdu catalog metadata."""
import json
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

BASE = 'https://s-file-1.ykt.cbern.com.cn/zxx'


class HTTPError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(f'HTTP {status}')


def fetch(url, path):
    for attempt in range(3):
        result = subprocess.run(['curl', '--silent', '--show-error', '--location',
                                 '--connect-timeout', '15', '--max-time', '60',
                                 '--output', str(path), '--write-out', '%{http_code}',
                                 quote(url, safe=':/?=&%')], capture_output=True, text=True)
        code = int(result.stdout) if result.stdout.isdigit() else 0
        if result.returncode == 0 and code == 200:
            return
        if code in (401, 403) or (code and code != 429 and code < 500):
            raise HTTPError(code)
        if attempt == 2:
            raise HTTPError(code)
        time.sleep(2 ** attempt)


def get_json(url):
    with tempfile.TemporaryDirectory(prefix='smartedu-') as tmp:
        path = Path(tmp) / 'response.json'
        fetch(url, path)
        return json.loads(path.read_text())
