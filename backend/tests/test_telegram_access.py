import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import telegram_access as access
from app.services import telegram_dispatch as dispatch
from app.services import telegram_subscriptions as subscriptions
from app.services.payment_config import PaymentSettings


@pytest.mark.parametrize('key', ['private-service-key', 'sb_secret_mock-staging'])
def test_bot_access_rpc_accepts_legacy_and_modern_server_credentials(monkeypatch, key):
    settings = PaymentSettings(_env_file=None, supabase_url='https://db.example', supabase_service_role_key=key)
    monkeypatch.setattr(access, 'get_payment_settings', lambda: settings)
    def handler(request):
        assert request.headers['apikey'] == key
        if key.startswith('sb_secret_'):
            assert 'authorization' not in request.headers
        else:
            assert request.headers['authorization'] == 'Bearer ' + key
        return httpx.Response(200, json=True)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: real(**kwargs, transport=httpx.MockTransport(handler)))
    assert asyncio.run(access.has_access(123, 'agent')) is True


def update(chat=123, kind='private'):
    return SimpleNamespace(effective_chat=SimpleNamespace(id=chat,type=kind),
                           effective_message=SimpleNamespace(reply_text=AsyncMock()))


@pytest.mark.parametrize('result,allowed', [(True,True),(False,False),('true',False),(None,False)])
def test_access_calls_shared_postgres_predicate(monkeypatch,result,allowed):
    call=AsyncMock(return_value=result);monkeypatch.setattr(access,'rpc',call)
    monkeypatch.setattr(access,'report_access_outage',AsyncMock())
    assert asyncio.run(access.has_access(123,'agent')) is allowed
    call.assert_awaited_once_with('telegram_has_access',{'p_chat_id':'123','p_feature':'agent'})


def test_unavailable_fails_closed(monkeypatch):
    monkeypatch.setattr(access,'rpc',AsyncMock(side_effect=httpx.ConnectError('offline')))
    assert asyncio.run(access.has_access(123,'signals')) is False


@pytest.mark.parametrize('chat,feature', [(None,'signals'),(-100,'agent'),(123,'unknown')])
def test_invalid_chat_or_feature_never_calls_database(monkeypatch,chat,feature):
    call=AsyncMock();monkeypatch.setattr(access,'rpc',call)
    assert asyncio.run(access.has_access(chat,feature)) is False
    call.assert_not_called()


@pytest.mark.parametrize('allowed', [False,True])
def test_send_boundary_gates_tp_and_signal_delivery(monkeypatch,allowed):
    gate=AsyncMock(return_value=allowed);monkeypatch.setattr(dispatch,'has_access',gate)
    bot=SimpleNamespace(send_message=AsyncMock(return_value='sent'))
    wrapper=dispatch.PaidSignalBot(bot)
    if allowed: assert asyncio.run(wrapper.send_message(chat_id=123,text='TP1 hit'))=='sent'
    else:
        with pytest.raises(dispatch.TelegramAccessDenied): asyncio.run(wrapper.send_message(chat_id=123,text='TP1 hit'))
        bot.send_message.assert_not_called()
    gate.assert_awaited_once_with(123,'signals',delivery=True)


@pytest.mark.parametrize('feature', ['agent','signals'])
def test_denied_command_gets_one_reply_no_partial_answer(monkeypatch,feature):
    monkeypatch.setattr(access,'has_access',AsyncMock(return_value=False))
    u=update();assert asyncio.run(access.require_access(u,feature)) is False
    u.effective_message.reply_text.assert_awaited_once()
    assert '/app/upgrade' in u.effective_message.reply_text.call_args.args[0]


def test_group_cannot_use_private_entitlement(monkeypatch):
    gate=AsyncMock(return_value=True);monkeypatch.setattr(access,'has_access',gate)
    u=update(-123,'group');assert asyncio.run(access.require_access(u,'agent')) is False
    gate.assert_not_called()


@pytest.mark.parametrize('status,fragment', [('linked','Connected. Your Pro plan is active until'),
 ('chat_in_use','already linked to another account'),('invalid_code','expired or was already used'),
 ('inactive_plan','inactive')])
def test_link_handler_clear_single_reply(monkeypatch,status,fragment):
    call=AsyncMock(return_value={'status':status,'plan':'pro','expires_at':'2027-01-01T12:00:00+00:00'})
    monkeypatch.setattr(access,'rpc',call)
    u=update();ctx=SimpleNamespace(args=['link_'+'a'*32])
    assert asyncio.run(access.handle_link_start(u,ctx)) is True
    call.assert_awaited_once_with('consume_telegram_link_code',{'p_code':'a'*32,'p_chat_id':'123'})
    u.effective_message.reply_text.assert_awaited_once()
    assert fragment in u.effective_message.reply_text.call_args.args[0]


def test_reminder_job_sweeps_both_and_delivers_claims_once(monkeypatch):
    claimed=False;finished=[]
    async def rpc(name,payload):
        nonlocal claimed
        if name=='claim_subscription_notifications':
            if claimed:return []
            claimed=True;return [{'id':'one','kind':'renewal'},{'id':'two','kind':'expired'}]
        if name=='subscription_notification_target':return '123'
        if name=='finish_subscription_notification':finished.append(payload)
    mock=AsyncMock(side_effect=rpc);monkeypatch.setattr(subscriptions,'rpc',mock)
    bot=SimpleNamespace(send_message=AsyncMock())
    assert asyncio.run(subscriptions.run_daily_job(bot))=={'sent':2,'failed':0}
    assert asyncio.run(subscriptions.run_daily_job(bot))=={'sent':0,'failed':0}
    assert [call.args[0] for call in mock.await_args_list[:2]]==['sweep_expired_subscriptions','sweep_expired_payment_intents']
    assert bot.send_message.await_count==2
    assert 'Renew to keep your signals' in bot.send_message.await_args_list[0].kwargs['text']
    assert 'signals are paused' in bot.send_message.await_args_list[1].kwargs['text']
    assert len(finished)==2


def test_ambiguous_delivery_failure_is_recorded_without_token_or_retry(monkeypatch):
    async def rpc(name,payload):
        if name=='claim_subscription_notifications':return [{'id':'one','kind':'expired'}]
        if name=='subscription_notification_target':return '123'
    call=AsyncMock(side_effect=rpc);monkeypatch.setattr(subscriptions,'rpc',call)
    bot=SimpleNamespace(send_message=AsyncMock(side_effect=RuntimeError('token-secret')))
    assert asyncio.run(subscriptions.run_daily_job(bot))=={'sent':0,'failed':1}
    call.assert_awaited_with('finish_subscription_notification',{'p_id':'one','p_error':'RuntimeError'})


def test_legacy_json_and_env_never_grant_access(monkeypatch,tmp_path):
    from bot import storage
    path=tmp_path/'legacy.json';path.write_text('{"subscribers":[123]}')
    monkeypatch.setenv('BOT_STATE_PATH',str(path));monkeypatch.setenv('TELEGRAM_ALERT_CHAT_IDS','456')
    monkeypatch.setattr(dispatch,'signal_chat_ids',AsyncMock(return_value={789}))
    assert asyncio.run(storage.get_subscribers())=={789}


@pytest.mark.parametrize('allowed',[False,True])
def test_real_agent_handler_denies_before_model_and_allows_paid_pro_without_legacy_allowlist(monkeypatch,allowed):
    from trading_agent_bot import handlers
    u=update();u.effective_user=SimpleNamespace(id=123);u.effective_message.text='Analyze BTC'
    gate=AsyncMock(return_value=allowed);monkeypatch.setattr(access,'has_access',gate)
    service=SimpleNamespace(handle_message=AsyncMock(return_value='A complete answer.'))
    ctx=SimpleNamespace(application=SimpleNamespace(bot_data={handlers.SERVICE_KEY:service,handlers.SETTINGS_KEY:None}),
                        bot=SimpleNamespace(send_chat_action=AsyncMock()))
    asyncio.run(handlers.handle_text(u,ctx))
    if allowed:
        service.handle_message.assert_awaited_once()
        assert u.effective_message.reply_text.call_args.args[0]=='A complete answer.'
    else:
        service.handle_message.assert_not_called();ctx.bot.send_chat_action.assert_not_called()
        u.effective_message.reply_text.assert_awaited_once()
        assert 'Pro plan' in u.effective_message.reply_text.call_args.args[0]


def test_agent_expiring_during_analysis_gets_upgrade_reply_and_no_partial_answer(monkeypatch):
    from trading_agent_bot import handlers
    u=update();u.effective_user=SimpleNamespace(id=123);u.effective_message.text='Analyze BTC'
    monkeypatch.setattr(access,'has_access',AsyncMock(side_effect=[True,False]))
    service=SimpleNamespace(handle_message=AsyncMock(return_value='Private paid analysis'))
    ctx=SimpleNamespace(application=SimpleNamespace(bot_data={handlers.SERVICE_KEY:service,handlers.SETTINGS_KEY:None}),
                        bot=SimpleNamespace(send_chat_action=AsyncMock()))
    asyncio.run(handlers.handle_text(u,ctx))
    u.effective_message.reply_text.assert_awaited_once()
    assert 'Private paid analysis' not in u.effective_message.reply_text.call_args.args[0]
    assert '/app/upgrade' in u.effective_message.reply_text.call_args.args[0]


def test_subscribe_denied_is_one_checkout_reply_and_cannot_change_preference(monkeypatch):
    monkeypatch.setattr(access,'has_access',AsyncMock(return_value=False))
    call=AsyncMock();monkeypatch.setattr(access,'rpc',call)
    u=update();asyncio.run(access.set_alerts(u,True))
    u.effective_message.reply_text.assert_awaited_once();call.assert_not_called()


def test_legacy_forex_adapter_injects_paid_recipients_without_editing_forex(monkeypatch):
    import sys
    from types import ModuleType
    forex=ModuleType('app.forex');forex.telegram=SimpleNamespace(_telegram_subscribers=lambda:['unpaid'])
    monkeypatch.setitem(sys.modules,'app.forex',forex)
    monkeypatch.setattr(dispatch,'signal_chat_ids',AsyncMock(return_value={123,789}))
    dispatch.install_legacy_recipient_adapter()
    async def run():
        await dispatch.prepare_signal_dispatch()
        assert forex.telegram._telegram_subscribers()==['123','789']
    asyncio.run(run())
    assert forex.telegram._telegram_subscribers()==[]


@pytest.mark.parametrize('source',['recipients','access','delivery'])
def test_failed_entitlement_rpc_reports_admin_and_denies(monkeypatch,source):
    monkeypatch.setattr(access,'rpc',AsyncMock(side_effect=httpx.ConnectError('offline')))
    alert=AsyncMock();monkeypatch.setattr(access,'report_access_outage',alert)
    if source=='recipients': assert asyncio.run(access.signal_chat_ids())==set()
    else: assert asyncio.run(access.has_access(123,'signals',delivery=source=='delivery')) is False
    alert.assert_awaited_once()


def test_recipient_fetch_yields_to_event_loop(monkeypatch):
    events=[]
    async def fetch(*args):
        await asyncio.sleep(0)
        events.append('rpc')
        return [{'chat_id':'123'}]
    monkeypatch.setattr(access,'rpc',fetch)
    async def run():
        task=asyncio.create_task(access.signal_chat_ids())
        await asyncio.sleep(0)
        events.append('heartbeat')
        assert await task=={123}
    asyncio.run(run())
    assert events==['heartbeat','rpc']


@pytest.mark.parametrize('failed',[False,True])
def test_admin_alert_throttle_shared_by_concurrent_failures_and_rpc_types(monkeypatch,caplog,failed,tmp_path):
    import logging
    from app.services import telegram_admin_alerts as admin
    from app.services.payment_config import PaymentSettings
    config=PaymentSettings(_env_file=None,admin_telegram_chat_id='987',telegram_bot_token='test-private-token')
    monkeypatch.setattr(admin,'get_payment_settings',lambda:config)
    monkeypatch.setattr(admin,'STATE_DIRECTORY',tmp_path/'throttle')
    now=[1000.0];monkeypatch.setattr(admin.time,'time',lambda:now[0])
    sends=[]
    async def handler(request):
        sends.append(request)
        return httpx.Response(503 if failed else 200,json={'ok':not failed})
    real=httpx.AsyncClient
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:real(**kw,transport=httpx.MockTransport(handler)))
    caplog.set_level(logging.INFO)
    async def run():
        await asyncio.gather(*(admin.report_access_outage(source) for source in ['telegram_signal_recipients','telegram_has_access']*10))
        assert len(sends)==1
        now[0]+=899
        await admin.report_access_outage('telegram_has_access');assert len(sends)==1
        now[0]+=1
        await admin.report_access_outage('telegram_signal_recipients');assert len(sends)==2
    asyncio.run(run())
    assert 'telegram_admin_alert_throttled' in caplog.text
    assert 'test-private-token' not in caplog.text
    assert ('telegram_admin_alert_failed' if failed else 'telegram_admin_alert_sent') in caplog.text


def test_admin_alert_claim_survives_process_restart_and_races(tmp_path,monkeypatch):
    import concurrent.futures
    from app.services import telegram_admin_alerts as admin
    monkeypatch.setattr(admin,'STATE_DIRECTORY',tmp_path/'throttle')
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(lambda _:admin._claim_slot('project:admin',1000),range(24)))==1
    # No in-memory state participates: a fresh caller still reads the claim.
    assert admin._claim_slot('project:admin',1899) is False
    assert admin._claim_slot('project:admin',1900) is True
