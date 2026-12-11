"""Supervise the temporary class-demo tunnel; not a production domain service.

Run only on the authorized VPS through terra-demo-tunnel.service. The backend
stays on loopback. A new tunnel hostname updates Origin checks before accepting
writes. No API keys, private mapping data or third-party analytics are used.
"""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys


def main():
    root = Path(os.environ.get('TERRA_DEMO_ROOT', '/home/tradingbot/terra')).resolve()
    binary = root / 'bin' / 'cloudflared'
    config = root / 'config'
    config.mkdir(mode=0o700, exist_ok=True)
    command = [str(binary), 'tunnel', '--no-autoupdate', '--url',
               'http://127.0.0.1:8781', '--metrics', '127.0.0.1:29451']
    process = subprocess.Popen(command, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, bufsize=1)

    def stop(signum, frame):
        process.terminate()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    previous = None
    try:
        for line in process.stdout:
            print(line.rstrip(), flush=True)
            match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com\b', line)
            if not match or match[0] == previous:
                continue
            previous = match[0]
            environment = config / 'app.env'
            # These are the only values this supervisor owns; SMTP settings
            # belong in a separate optional mail.env environment file.
            content = f'TERRA_ORIGIN={previous}\nTERRA_DATA={root}/data\n'
            temporary = config / 'app.env.next'
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, 'w') as output:
                output.write(content)
            os.replace(temporary, environment)
            (config / 'public-url.txt').write_text(previous + '\n')
            subprocess.run(['systemctl', '--user', 'restart', 'terra-web.service'], check=True)
            print('Terra demo origin updated.', flush=True)
        return process.wait()
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == '__main__':
    sys.exit(main())
