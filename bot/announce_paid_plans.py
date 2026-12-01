"""One-time administrator campaign. Dry-run is the default; never sends implicitly."""
import argparse
import asyncio
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys

import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
CAMPAIGN='paid-plans-migration-v1'


def audience(paths,extra=''):
    ids=set()
    for path in paths:
        value=json.loads(Path(path).read_text())
        rows=value.get('subscribers',[])
        if not isinstance(rows,list):raise ValueError('Expected the legacy subscriber list')
        ids.update(int(chat) for chat in rows)
    ids.update(int(chat.strip()) for chat in extra.split(',') if chat.strip())
    ids.discard(0)
    return sorted(ids)


def message(effective_date):
    return f'SwiftChart is moving to paid plans  {effective_date}.'


async def require_administrator(token,settings,client):
    key=settings.supabase_anon_key.get_secret_value() or settings.supabase_service_role_key.get_secret_value()
    if not token or not key or not settings.supabase_url:
        raise ValueError('A verified ADMIN_ACCESS_TOKEN and Supabase authentication configuration are required')
    response=await client.get(settings.supabase_url.rstrip('/')+'/auth/v1/user',headers={'apikey':key,'Authorization':f'Bearer {token}'})
    response.raise_for_status()
    if not settings.is_admin(response.json().get('id')):
        raise PermissionError('Only an authenticated payment administrator may send this campaign')


def claim(path,chat_id,text):
    path=Path(path);path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'r+') as state:
        fcntl.flock(state,fcntl.LOCK_EX)
        raw=state.read();data=json.loads(raw) if raw else {'campaign':CAMPAIGN,'message_hash':hashlib.sha256(text.encode()).hexdigest(),'claimed':[]}
        if data['campaign']!=CAMPAIGN or data['message_hash']!=hashlib.sha256(text.encode()).hexdigest():
            raise ValueError('Campaign message differs from the durable ledger; stop and review before sending')
        if str(chat_id) in data['claimed']:return False
        # Persist before Telegram I/O. Failed/ambiguous attempts never auto-retry.
        data['claimed'].append(str(chat_id));state.seek(0);state.write(json.dumps(data));state.truncate();state.flush();os.fsync(state.fileno())
    return True


async def send_campaign(ids,text,ledger,bot):
    attempted=skipped=0
    for chat in ids:
        if not await asyncio.to_thread(claim,ledger,chat,text):skipped+=1;continue
        await bot.send_message(chat_id=chat,text=text)
        attempted+=1
    return {'attempted':attempted,'already_claimed':skipped}


async def execute(args):
    from dotenv import load_dotenv
    if args.env_file:load_dotenv(args.env_file)
    ids=audience(args.state_file,os.getenv('TELEGRAM_ALERT_CHAT_IDS',''))
    text=message(args.effective_date)
    preview={'dry_run':not args.send,'recipient_count':len(ids),'message':text,'campaign':CAMPAIGN}
    print(json.dumps(preview,ensure_ascii=False))
    if not args.send:return preview
    if args.effective_date=='<TBA>' or not args.approval_reference or not args.ledger:
        raise ValueError('Sending requires an actual effective date, approval reference and durable ledger path')
    from app.services.payment_config import PaymentSettings
    settings=PaymentSettings()
    async with httpx.AsyncClient(timeout=10) as client:
        await require_administrator(os.getenv('ADMIN_ACCESS_TOKEN',''),settings,client)
    from telegram import Bot
    token=os.getenv('TELEGRAM_BOT_TOKEN','')
    if not token:raise ValueError('TELEGRAM_BOT_TOKEN is required')
    async with Bot(token) as bot:
        result=await send_campaign(ids,text,args.ledger,bot)
    print(json.dumps({'campaign':CAMPAIGN,'approval_reference':args.approval_reference,**result}))
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--state-file',type=Path,action='append',required=True)
    parser.add_argument('--env-file',type=Path)
    parser.add_argument('--effective-date',default='<TBA>')
    parser.add_argument('--send',action='store_true')
    parser.add_argument('--approval-reference')
    parser.add_argument('--ledger',type=Path)
    args=parser.parse_args()
    try:asyncio.run(execute(args))
    except Exception as exc:
        # Never print a credential-bearing HTTP/Telegram URL on failures.
        print(f'Announcement stopped: {type(exc).__name__}. No automatic retries; inspect the ledger before resuming.',file=sys.stderr)
        raise SystemExit(1)


if __name__=='__main__':main()
