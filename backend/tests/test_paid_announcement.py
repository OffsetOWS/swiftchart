import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.announce_paid_plans import audience,claim,execute,message,require_administrator,send_campaign
from app.services.payment_config import PaymentSettings


def test_dry_run_prints_count_and_exact_message_without_network(tmp_path,capsys):
    path=tmp_path/'audience.json';path.write_text(json.dumps({'subscribers':[1,2,1]}))
    result=asyncio.run(execute(SimpleNamespace(env_file=None,state_file=[path],effective_date='<TBA>',send=False)))
    assert result['recipient_count']==2
    assert result['message']=='SwiftChart is moving to paid plans  <TBA>.'
    assert 'recipient_count' in capsys.readouterr().out


def test_audience_combines_and_deduplicates_legacy_and_env_chats(tmp_path):
    path=tmp_path/'audience.json';path.write_text(json.dumps({'subscribers':[1,-100,2]}))
    assert audience([path],'2,3')==[-100,1,2,3]


def test_campaign_sends_once_per_recipient(tmp_path):
    bot=SimpleNamespace(send_message=AsyncMock())
    ledger=tmp_path/'private'/'campaign.json'
    async def run():
        assert (await send_campaign([1,2],message('on 5 Dec 2026'),ledger,bot))['attempted']==2
        assert (await send_campaign([1,2],message('on 5 Dec 2026'),ledger,bot))['attempted']==0
    asyncio.run(run());assert bot.send_message.await_count==2


def test_ambiguous_send_stops_and_does_not_retry(tmp_path):
    bot=SimpleNamespace(send_message=AsyncMock(side_effect=RuntimeError('ambiguous')))
    ledger=tmp_path/'campaign.json'
    with pytest.raises(RuntimeError):asyncio.run(send_campaign([1,2],message('soon'),ledger,bot))
    assert not claim(ledger,1,message('soon'))
    assert json.loads(ledger.read_text())['claimed']==['1']


def test_message_change_is_not_silently_resent(tmp_path):
    path=tmp_path/'campaign.json';assert claim(path,1,'first')
    with pytest.raises(ValueError):claim(path,1,'changed')


def test_send_requires_real_date_and_explicit_approval_reference(tmp_path):
    path=tmp_path/'audience.json';path.write_text('{"subscribers":[1]}')
    with pytest.raises(ValueError):asyncio.run(execute(SimpleNamespace(env_file=None,state_file=[path],effective_date='<TBA>',send=True,approval_reference=None,ledger=None)))


def test_non_admin_cannot_send():
    settings=PaymentSettings(_env_file=None,supabase_url='https://db.example',supabase_anon_key='public',admin_user_ids='admin')
    response=SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'id':'ordinary-user'})
    client=SimpleNamespace(get=AsyncMock(return_value=response))
    with pytest.raises(PermissionError):asyncio.run(require_administrator('token',settings,client))
