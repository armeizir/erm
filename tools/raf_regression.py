"""Run the complete Django suite with real network connections forbidden."""
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    sys.path.insert(0, str(root))
    os.environ['DJANGO_SETTINGS_MODULE'] = 'riskproject.settings.test'
    os.environ['EMAIL_BACKEND'] = 'django.core.mail.backends.locmem.EmailBackend'
    attempted = []

    def forbidden(*args, **kwargs):
        attempted.append(True)
        raise RuntimeError('Real network I/O is forbidden in RAF regression. Mock the external boundary.')

    from django.core.management import execute_from_command_line
    code = 0
    with patch.object(socket.socket, 'connect', forbidden), patch.object(socket.socket, 'connect_ex', forbidden), patch.object(socket, 'create_connection', forbidden):
        try:
            execute_from_command_line(['manage.py', 'test', '--noinput', *sys.argv[1:]])
        except SystemExit as exc:
            code = exc.code or 0
    print(f'Real network connection attempts: {len(attempted)}', flush=True)
    return code or int(bool(attempted))


if __name__ == '__main__':
    raise SystemExit(main())
