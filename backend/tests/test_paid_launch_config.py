import pytest
import os
from pathlib import Path
import subprocess
from app.config import Settings
from scripts.render_paid_api_nginx import render


@pytest.mark.parametrize('value', ['', '*', 'https://*.vercel.app', 'http://site.example',
    'https://127.0.0.1', 'https://localhost', 'https://site.example/path',
    'https://user:password@site.example', 'https://site.example?query=1'])
def test_production_cors_fails_closed(value):
    with pytest.raises(ValueError):
        Settings(_env_file=None, environment='production', frontend_origins=value).cors_origins()


def test_production_cors_allows_only_the_exact_configured_origins():
    settings = Settings(_env_file=None, environment='production',
        frontend_origins='https://site.example, https://project.vercel.app,https://site.example')
    assert settings.cors_origins() == ['https://site.example', 'https://project.vercel.app']


@pytest.mark.parametrize('domain', ['', 'https://api.example', 'api.example/path',
    '127.0.0.1', 'api.example;return 200;', 'api.example\nserver {}'])
def test_nginx_renderer_rejects_unsafe_domain(domain):
    with pytest.raises(ValueError):
        render(domain, '8000', 'https')


def test_nginx_renderer_preserves_peer_normalization_and_internal_route_denial():
    text = render('API.EXAMPLE.TEST', '8001', 'https')
    assert 'server_name api.example.test;' in text
    assert 'proxy_pass http://127.0.0.1:8001;' in text
    assert 'proxy_set_header X-Forwarded-For $remote_addr;' in text
    assert 'location / { return 404; }' in text
    assert '${' not in text
    assert 'return 503' in render('api.example.test', '8001', 'http')


@pytest.mark.parametrize('port', ['80', '65536', '8000; quit', '８０００'])
def test_nginx_renderer_rejects_invalid_port(port):
    with pytest.raises(ValueError):
        render('api.example.test', port, 'https')


def test_frontend_deploy_refuses_before_any_vercel_action_without_approval(tmp_path):
    git = tmp_path / 'git'
    git.write_text('#!/bin/sh\ncase "$1" in status) exit 0;; rev-parse) echo candidate;; branch) echo launch/paid-plans;; esac\n')
    git.chmod(0o700)
    npx = tmp_path / 'npx'
    marker = tmp_path / 'vercel-contacted'
    npx.write_text(f'#!/bin/sh\ntouch "{marker}"\nexit 99\n')
    npx.chmod(0o700)
    env = {key: value for key, value in os.environ.items() if key not in {'APPROVED_RELEASE_SHA', 'RELEASE_SOAK_REPORT'}}
    env['PATH'] = str(tmp_path) + os.pathsep + env['PATH']
    script = Path(__file__).resolve().parents[2] / 'scripts/deploy_frontend.sh'
    result = subprocess.run(['bash', str(script)], env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert 'Explicit approval' in result.stderr
    assert not marker.exists()
