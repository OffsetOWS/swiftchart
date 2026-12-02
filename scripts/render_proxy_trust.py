"""Generate Nginx trust from verified project egress CIDRs, never guessed ranges."""
import argparse
import ipaddress
import os
from pathlib import Path


def render(value, require_vercel=False):
    networks=[]
    for item in value.split(','):
        if not item.strip():continue
        network=ipaddress.ip_network(item.strip(),strict=True)
        if network.prefixlen != network.max_prefixlen or not network.is_global:
            raise ValueError('Only verified public proxy host addresses (/32 or /128) are allowed; no broad, private or loopback trust')
        networks.append(network)
    if require_vercel and not networks:
        raise ValueError('VERCEL_TRUSTED_PROXY_CIDRS is required for a Vercel-rewrite deployment')
    return '# Generated from verified Vercel project egress addresses.\n'+''.join(f'set_real_ip_from {network};\n' for network in networks)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--require-vercel',action='store_true')
    args=parser.parse_args()
    try: content=render(os.getenv('VERCEL_TRUSTED_PROXY_CIDRS',''),args.require_vercel)
    except ValueError as exc:parser.error(str(exc))
    args.output.write_text(content)


if __name__=='__main__':main()
