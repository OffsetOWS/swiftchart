"""The HTTP data boundary: verified Supabase identity plus a live paid term."""
from functools import lru_cache
import httpx

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from app.routes.payments import PaymentContext, payment_context
from app.services.payment_store import subscription_active


class PlanRequired(HTTPException):
    def __init__(self, checkout_url):
        super().__init__(402, {'code': 'plan_required', 'checkout_url': checkout_url})


async def plan_required_response(request, exc):
    return JSONResponse(status_code=402, content=exc.detail)


@lru_cache
def require_plan(feature: str):
    if feature not in {'app', 'signals', 'agent'}:
        raise ValueError('Unknown paid feature')

    async def dependency(request: Request, ctx: PaymentContext = Depends(payment_context)):
        rows = await ctx.store.query('profiles', {'select': 'id,plan,subscription_status,subscription_expires_at',
            'id': f'eq.{ctx.user_id}', 'limit': '1'})
        profile = rows[0] if rows else {}
        allowed = {'pro'} if feature == 'agent' else {'basic', 'pro'}
        try:
            active = subscription_active(profile)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(503, 'Entitlement data is unavailable.')
        if profile.get('plan') not in allowed or not active:
            raise PlanRequired(ctx.settings.app_base_url.rstrip('/') + '/app/upgrade')
        request.state.paid_user_id = ctx.user_id
        return ctx

    dependency.plan_feature = feature
    return dependency
