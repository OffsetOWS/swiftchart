from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import logging
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from app.services.base_payments import ADDRESS, BasePaymentVerifier, BaseUnavailableError
from app.services.payment_config import BASE_USDC, PaymentSettings, get_payment_settings
from app.services.payment_intents import PaymentIntentService, QuoteUnavailableError
from app.services.payment_store import PaymentStore, subscription_active
from app.services.payment_http import SupabaseHTTP, payment_client, payment_lifespan


router = APIRouter(lifespan=payment_lifespan)
logger = logging.getLogger(__name__)
Plan = Literal['basic_monthly', 'pro_monthly']


class IntentRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    plan: Plan


class Submission(IntentRequest):
    transaction_hash: str = Field(pattern=r'^0x[0-9a-f]{64}$')
    sender_wallet: str | None = Field(default=None, pattern=r'^0x[0-9a-f]{40}$')

    @field_validator('transaction_hash', 'sender_wallet', mode='before')
    @classmethod
    def normalize_hex(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['approved', 'verified', 'rejected']
    rejection_reason: str | None = Field(default=None, max_length=2000)
    review_note: str | None = Field(default=None, max_length=2000)
    beneficiary: UUID | None = Field(default=None, validation_alias=AliasChoices('beneficiary', 'p_beneficiary'))


@router.on_event('startup')
def log_payment_client_ip_source() -> None:
    logging.getLogger('uvicorn.error').info(
        'Payments client IP source: ASGI request.client.host; trusted Nginx/Uvicorn '
        'normalization occurs upstream; raw forwarded headers are ignored by payments.')


@dataclass
class PaymentContext:
    user_id: str
    store: PaymentStore
    settings: PaymentSettings
    http: httpx.AsyncClient
    entitlements: object


def payment_resources(request: Request):
    try:
        settings = get_payment_settings()
    except ValueError as exc:
        logger.error('Payment settings are invalid')
        raise HTTPException(503, 'Payment service configuration is invalid.') from exc
    key = settings.supabase_service_role_key.get_secret_value()
    if not settings.supabase_url or not key:
        raise HTTPException(503, 'Payment storage/authentication is not configured.')
    client = payment_client(request)
    return settings, client, PaymentStore(SupabaseHTTP(client, settings))


def bearer_token(authorization):
    if not authorization or not authorization.lower().startswith('bearer '):
        raise HTTPException(401, 'Sign in to continue.', headers={'WWW-Authenticate': 'Bearer'})
    token = authorization.split(' ', 1)[1].strip()
    if not token or len(token) > 16384:
        raise HTTPException(401, 'Invalid session.')
    return token


async def verified_user(client, settings, token):
    # Auth verifies signature/expiry AND loads the session. Decoding a JWT locally
    # is never sufficient to grant access or to establish revocation status.
    response = await client.get(settings.supabase_url.rstrip('/') + '/auth/v1/user', headers={
        'Authorization': f'Bearer {token}',
        'apikey': settings.supabase_anon_key.get_secret_value() or settings.supabase_service_role_key.get_secret_value()},
        timeout=settings.payments_request_timeout_seconds)
    if response.status_code in (401, 403):
        raise HTTPException(401, 'Your session has expired. Sign in again.')
    response.raise_for_status()
    try:
        return str(UUID(response.json()['id']))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(401, 'Invalid session.') from exc


async def payment_context(request: Request, authorization: str | None = Header(default=None)):
    try:
        token = bearer_token(authorization)
        settings, client, store = payment_resources(request)
        # Checkout/admin operations always revalidate Auth. Database rate limits
        # belong only to /api/payments/*, never to data or account polling.
        limited = request.url.path.startswith('/api/payments/')
        if limited:
            ip = request.client.host if request.client else 'unknown'
            if await store.rpc('consume_payment_rate_limit', {'p_key': f'ip:{ip}',
                    'p_limit': settings.payments_ip_rate_limit_per_minute}) is not True:
                raise HTTPException(429, 'Payment IP rate limit exceeded.', headers={'Retry-After': '60'})
        user_id = await verified_user(client, settings, token)
        if limited:
            if await store.rpc('consume_payment_rate_limit', {'p_key': f'user:{user_id}',
                    'p_limit': settings.payments_user_rate_limit_per_minute}) is not True:
                raise HTTPException(429, 'Payment user rate limit exceeded.', headers={'Retry-After': '60'})
        yield PaymentContext(user_id, store, settings, client,
                             getattr(request.app.state, 'entitlement_cache', None))
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        # Deliberately omit remote exception text, URLs and credential-bearing headers.
        logger.error('Payment dependency unavailable: %s', type(exc).__name__)
        raise HTTPException(503, 'Payment service is temporarily unavailable. Retry shortly.') from exc


def require_admin(ctx: PaymentContext) -> None:
    if not ctx.settings.is_admin(ctx.user_id):
        raise HTTPException(403, 'Payment admin access required.')


def visible_payment(payment: dict, user_id: str) -> dict:
    if payment['user_id'] == user_id:
        return payment
    return {'transaction_hash': payment['transaction_hash'], 'status': payment['status'],
            'message': 'This transaction has been recorded for its payment beneficiary.'}


@router.post('/payments/intents', status_code=201)
async def create_intent(body: IntentRequest, ctx: PaymentContext = Depends(payment_context)):
    if body.plan == 'pro_monthly' and not ctx.settings.pro_plan_enabled:
        raise HTTPException(409, "Pro isn't available yet. Choose Basic to get started.")
    profiles = await ctx.store.query('profiles', {'select': 'id,plan,subscription_status,subscription_expires_at',
                                                'id': f'eq.{ctx.user_id}', 'limit': '1'})
    if not profiles:
        raise HTTPException(409, 'Your profile is not ready. Sign in again or contact support before paying.')
    active = subscription_active(profiles[0])
    if active and profiles[0].get('plan') == 'pro' and body.plan == 'basic_monthly':
        raise HTTPException(409, "You're on Pro. Renew Pro to extend it.")
    fresh_upgrade = active and profiles[0].get('plan') == 'basic' and body.plan == 'pro_monthly'
    if (not ADDRESS.fullmatch(ctx.settings.payment_wallet)
        or ctx.settings.base_usdc_address.lower() != BASE_USDC
        or not ctx.settings.base_rpc_url.get_secret_value()):
        raise HTTPException(503, 'Base checkout is not configured correctly.')
    try:
        row = await PaymentIntentService(ctx.store.client).create_intent(ctx.user_id, body.plan)
    except QuoteUnavailableError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {**row, 'network': 'Base', 'token': 'USDC', 'wallet_address': ctx.settings.payment_wallet,
            'upgrade_starts_fresh_term': fresh_upgrade,
            'upgrade_message': ('Upgrading to Pro starts a fresh 30-day Pro term. '
                                'Unused Basic days are not carried over.') if fresh_upgrade else None}


@router.post('/payments/submissions')
async def submit(body: Submission, ctx: PaymentContext = Depends(payment_context)):
    payload = {'p_submitter': ctx.user_id, 'p_plan': body.plan,
               'p_transaction_hash': body.transaction_hash, 'p_sender_wallet': body.sender_wallet,
               'p_status': 'pending'}
    logger.info('payment tx=%s decision=pending reason=submission_received', body.transaction_hash)
    try:
        payment = await ctx.store.decide(payload)
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.error('payment tx=%s decision=pending reason=storage_unavailable', body.transaction_hash)
        raise HTTPException(503, 'Payment storage is unavailable. Retry the same hash shortly.') from exc
    if payment['status'] != 'pending':
        logger.info('payment tx=%s decision=%s reason=existing_terminal_row', body.transaction_hash, payment['status'])
        return visible_payment(payment, ctx.user_id)
    logger.info('payment tx=%s decision=pending reason=verification_started', body.transaction_hash)
    try:
        evidence = await BasePaymentVerifier(ctx.http, ctx.settings).verify(body.transaction_hash)
        intent = None
        if evidence.status == 'verified':
            intent = await PaymentIntentService(ctx.store.client).match_transfer(
                Decimal(evidence.received_amount), datetime.fromisoformat(evidence.block_timestamp))
            if intent is None:
                evidence.status = 'needs_review'
                evidence.reason = 'No unique intent matches the exact USDC amount and block timestamp (under/overpaid or outside the quote window).'
        payload.update(p_status=evidence.status, p_reason=evidence.reason,
                       p_received_amount=evidence.received_amount, p_sender_wallet=evidence.sender_wallet,
                       p_block_number=evidence.block_number, p_block_timestamp=evidence.block_timestamp,
                       p_intent_id=intent['id'] if intent else None)
        payment = await ctx.store.decide(payload)
        if payment.get('status') == 'verified' and ctx.entitlements is not None:
            ctx.entitlements.invalidate_user(payment['user_id'])
    except BaseUnavailableError as exc:
        logger.warning('payment tx=%s decision=pending reason=%s', body.transaction_hash, str(exc))
        raise HTTPException(503, str(exc)) from exc
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.error('payment tx=%s decision=pending reason=storage_or_matching_unavailable', body.transaction_hash)
        raise HTTPException(503, 'Payment storage is unavailable. Retry the same hash shortly.') from exc
    logger.info('payment tx=%s decision=%s reason=%s', body.transaction_hash, payment['status'],
                payment.get('rejection_reason') or 'exact_intent_match')
    return visible_payment(payment, ctx.user_id)


@router.get('/payments/submissions/me')
async def my_submissions(limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
                         ctx: PaymentContext = Depends(payment_context)):
    return await ctx.store.query('payments', {'select': '*', 'user_id': f'eq.{ctx.user_id}',
        'order': 'submitted_at.desc', 'limit': str(limit), 'offset': str(offset)})


@router.get('/payments/admin/access')
async def admin_access(ctx: PaymentContext = Depends(payment_context)):
    return {'is_admin': ctx.settings.is_admin(ctx.user_id)}


@router.get('/payments/admin/submissions')
async def admin_submissions(limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
                            ctx: PaymentContext = Depends(payment_context)):
    require_admin(ctx)
    rows = await ctx.store.query('payments', {'select': '*', 'status': 'in.(pending,needs_review)',
        'order': 'submitted_at.asc', 'limit': str(limit), 'offset': str(offset)})
    if not rows:
        return []
    context = await ctx.store.rpc('payment_review_context', {'p_payment_ids': [row['id'] for row in rows]})
    # This service-role lookup runs only after require_admin. Identities never
    # appear on public payment responses or another user's submission history.
    ids = {item['user_id'] for value in context.values() for item in value.get('claimants', [])}
    ids.update(item['owner'] for value in context.values() for item in value.get('closest_intents', []))
    profiles = await ctx.store.query('profiles', {'select': 'id,email,username',
        'id': 'in.(' + ','.join(sorted(ids)) + ')'}) if ids else []
    identities = {profile['id']: profile for profile in profiles}
    for value in context.values():
        for claim in value.get('claimants', []):
            identity = identities.get(claim['user_id'], {})
            claim.update(email=identity.get('email'), username=identity.get('username'))
        for intent in value.get('closest_intents', []):
            identity = identities.get(intent['owner'], {})
            intent.update(owner_email=identity.get('email'), owner_username=identity.get('username'))
    return [{**row, **context.get(row['id'], {'claimants': [], 'closest_intents': []})} for row in rows]


@router.post('/payments/admin/submissions/{payment_id}/review')
async def review(payment_id: UUID, body: Review, ctx: PaymentContext = Depends(payment_context)):
    require_admin(ctx)
    row = await ctx.store.by_id(str(payment_id))
    if row is None:
        raise HTTPException(404, 'Payment not found.')
    if row['status'] == 'verified' and body.status == 'rejected':
        raise HTTPException(409, 'A verified payment cannot be rejected.')
    decision = 'verified' if body.status in ('approved', 'verified') else 'rejected'
    if decision == 'verified' and not (body.review_note or '').strip():
        raise HTTPException(422, 'Manual approval requires a review note.')
    if decision == 'verified':
        if body.beneficiary is None:
            raise HTTPException(422, 'Manual approval requires an explicit beneficiary.')
        if not await ctx.store.query('profiles', {'select': 'id', 'id': f'eq.{body.beneficiary}', 'limit': '1'}):
            raise HTTPException(422, 'Beneficiary has no profile.')
        if row['status'] == 'verified' and row['user_id'] != str(body.beneficiary):
            raise HTTPException(409, 'A verified payment cannot be reassigned.')
    if decision == 'rejected' and not (body.rejection_reason or '').strip():
        raise HTTPException(422, 'Rejection requires a reason.')
    logger.info('payment tx=%s decision=pending reason=admin_review_requested actor=%s', row['transaction_hash'], ctx.user_id)
    result = await ctx.store.decide({'p_submitter': row['user_id'], 'p_plan': row['plan'],
        'p_transaction_hash': row['transaction_hash'], 'p_status': decision,
        'p_reviewed_by': ctx.user_id, 'p_review_note': body.review_note, 'p_reason': body.rejection_reason,
        'p_beneficiary': str(body.beneficiary) if decision == 'verified' else None})
    if result.get('status') == 'verified' and ctx.entitlements is not None:
        ctx.entitlements.invalidate_user(result['user_id'])
    logger.info('payment tx=%s decision=%s reason=admin_review actor=%s', row['transaction_hash'], result['status'], ctx.user_id)
    return result


@router.get('/me/plan')
async def my_plan(ctx: PaymentContext = Depends(payment_context)):
    return await ctx.store.plan(ctx.user_id)


@router.post('/me/telegram/link')
async def create_telegram_link(ctx: PaymentContext = Depends(payment_context)):
    import re
    username = ctx.settings.telegram_bot_username.removeprefix('@')
    if not re.fullmatch(r'[A-Za-z0-9_]{5,32}', username):
        raise HTTPException(503, 'Telegram linking is not configured yet.')
    result = await ctx.store.rpc('create_telegram_link_code', {'p_user_id': ctx.user_id})
    if result.get('status') != 'created':
        messages = {'already_linked': 'Telegram is already connected. Unlink it before connecting another chat.',
                    'inactive_plan': 'An active Basic or Pro plan is required to connect Telegram.'}
        raise HTTPException(409, messages.get(result.get('status'), 'Your account profile is unavailable.'))
    return {'url': f"https://t.me/{username}?start=link_{result['code']}", 'expires_at': result['expires_at']}


@router.delete('/me/telegram')
async def unlink_telegram(ctx: PaymentContext = Depends(payment_context)):
    await ctx.store.rpc('unlink_telegram', {'p_user_id': ctx.user_id})
    return {'telegram_linked': False}


class ComplimentaryGrant(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    user_id: UUID
    plan: Literal['basic', 'pro']
    days: int = Field(ge=1, le=365)
    note: str = Field(min_length=1, max_length=2000)


@router.post('/payments/admin/complimentary')
async def grant_complimentary(body: ComplimentaryGrant, ctx: PaymentContext = Depends(payment_context)):
    require_admin(ctx)
    result = await ctx.store.rpc('grant_complimentary_access', {
        'p_user_id': str(body.user_id), 'p_plan': body.plan, 'p_days': body.days,
        'p_note': body.note, 'p_reviewed_by': ctx.user_id})
    if result.get('status') != 'granted':
        raise HTTPException(409, {'no_profile': 'Beneficiary has no profile.',
            'active_pro': 'Cannot downgrade active Pro access.'}.get(result.get('status'), 'Access was not granted.'))
    if ctx.entitlements is not None:
        ctx.entitlements.invalidate_user(str(body.user_id))
    logger.info('complimentary_access_granted beneficiary=%s reviewed_by=%s plan=%s days=%s grant_id=%s',
        body.user_id, ctx.user_id, body.plan, body.days, result['id'])
    return result
