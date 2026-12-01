# Hard-paywall local browser verification

Captures use mocked accounts/API data and existing development authentication.
No production credentials, funds, messages or model calls are involved.

Checks cover every data-screen route for unpaid/expired/signed-out users,
Basic/Pro access, exact expiry, HTTP 402, Supabase outage, account/support
recovery, disabled-checkout behavior and admin grant validation.

[Results](results.json). Desktop/mobile captures cover unpaid checkout,
login, account recovery, Basic/Pro Home, outage state and the admin grant form.
Run `frontend/verification/paywall.mjs` with the existing browser test previews.
