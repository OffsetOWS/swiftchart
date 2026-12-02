"""Render reviewed nginx templates locally. Never installs or reloads a server."""
import argparse
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def render(domain: str, port: str, mode: str) -> str:
    if (not domain or len(domain) > 253 or '.' not in domain
        or not all(re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', label)
                   for label in domain.split('.')) or domain.replace('.', '').isdigit()):
        raise ValueError('API_DOMAIN must be a DNS hostname, without scheme, path, IP or nginx syntax')
    if not port.isascii() or not port.isdigit() or not 1024 <= int(port) <= 65535:
        raise ValueError('UVICORN_PORT must be an unprivileged TCP port')
    if mode not in {'http', 'https'}:
        raise ValueError('Choose the http ACME bootstrap or the https API template')
    template = (ROOT / f'config/nginx/swiftchart-api-{mode}.conf').read_text()
    # Only our two placeholders are substituted: nginx's $host etc. stay literal.
    return template.replace('${API_DOMAIN}', domain.lower()).replace('${UVICORN_PORT}', port)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['http', 'https'], required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    body = render(os.environ.get('API_DOMAIN', ''), os.environ.get('UVICORN_PORT', '8000'), args.mode)
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as output:
        output.write(body)
