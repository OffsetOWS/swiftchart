"""Server credentials: opaque API keys are not bearer session JWTs."""


def service_headers(key: str) -> dict[str, str]:
    headers = {'apikey': key}
    if not key.startswith('sb_secret_'):
        headers['Authorization'] = f'Bearer {key}'
    return headers
