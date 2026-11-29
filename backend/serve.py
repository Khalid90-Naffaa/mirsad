"""Windows launcher: read .env and use an available local port without killing processes."""
import os
import socket
from pathlib import Path

from dotenv import load_dotenv


def available(port):
    with socket.socket() as probe:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(('127.0.0.1', port))
            return True
        except OSError:
            return False


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=False)
    port = int(os.environ.get('RASED_PORT', '8001'))
    if not 1024 <= port <= 65525:
        raise SystemExit('RASED_PORT must be between 1024 and 65525')
    requested = port
    while not available(port) and port < requested + 10:
        port += 1
    if not available(port):
        raise SystemExit('No available local port; set RASED_PORT in .env')
    if requested != port:
        print('Requested port is occupied; no process was stopped.')
    print(f'Mirsad: http://127.0.0.1:{port}', flush=True)
    print('Add the key in .env, then restart this launcher. Never paste the key into chat.', flush=True)
    import uvicorn
    uvicorn.run('backend.app:app', host='127.0.0.1', port=port, workers=1, log_level='warning')


if __name__ == '__main__':
    main()
