"""Browser-owned, expiring Telegram Start links for an administrator's bot."""
from datetime import timedelta
import hashlib
import re
import secrets

from fastapi import HTTPException
from sqlalchemy import delete, select, update

from .database import MCPTelegramCursor, MCPTelegramLink, Session, now
from .mcp_services import request_json, ServiceError
from .security import COOKIE, token_digest


def bot_settings(app):
    settings=app.state.settings
    token=settings.telegram_bot_token or ""
    username=(settings.telegram_bot_username or "").lstrip("@")
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,160}",token) or not re.fullmatch(r"[A-Za-z0-9_]{5,32}",username):
        raise HTTPException(503,"Telegram is not available yet. Please contact your administrator.")
    return token,username,hashlib.sha256(token.encode()).hexdigest()


def start_link(db,request,wid,uid,allow_write):
    token,username,bot_digest=bot_settings(request.app)
    result=request_json(request.app,"POST",f"https://api.telegram.org/bot{token}/getMe",body={})
    if not result.get("ok") or result.get("result",{}).get("username","").casefold()!=username.casefold():
        raise ServiceError("The administrator's Telegram bot setup needs attention")
    value=secrets.token_urlsafe(32)
    digest=hashlib.sha256(value.encode()).hexdigest()
    db.execute(delete(MCPTelegramLink).where((MCPTelegramLink.expires_at<=now()) | ((MCPTelegramLink.workspace_id==wid)&(MCPTelegramLink.user_id==uid))))
    db.add(MCPTelegramLink(id=digest,workspace_id=wid,user_id=uid,session_digest=token_digest(request.cookies.get(COOKIE,"")),bot_digest=bot_digest,allow_write=allow_write,expires_at=now()+timedelta(minutes=10)))
    db.commit()
    return {"link_id":digest,"url":f"https://t.me/{username}?start={value}","expires_in":600}


def poll_updates(app):
    token,username,bot_digest=bot_settings(app)
    # Polling is only active while a user is linking. Use a dedicated bot and
    # one backend process, as with the application's existing scheduler.
    with app.state.telegram_poll_lock, app.state.database() as db:
        cursor=db.get(MCPTelegramCursor,bot_digest)
        if not cursor:
            cursor=MCPTelegramCursor(bot_digest=bot_digest,offset=0)
            db.add(cursor);db.commit()
        result=request_json(app,"POST",f"https://api.telegram.org/bot{token}/getUpdates",body={"offset":cursor.offset,"limit":50,"timeout":0,"allowed_updates":["message"]})
        if not result.get("ok") or not isinstance(result.get("result"),list):
            raise ServiceError("Telegram linking is unavailable. Please contact your administrator.")
        for item in result["result"]:
            if not isinstance(item,dict) or not isinstance(item.get("update_id"),int):
                continue
            cursor.offset=max(cursor.offset,item["update_id"]+1)
            message=item.get("message",{})
            if not isinstance(message,dict):
                continue
            chat,sender=message.get("chat",{}),message.get("from",{})
            text=message.get("text","")
            match=re.fullmatch(r"/start(?:@"+re.escape(username)+r")? ([A-Za-z0-9_-]{43})",text) if isinstance(text,str) else None
            if not match or chat.get("type")!="private" or sender.get("is_bot") or not isinstance(chat.get("id"),int) or chat.get("id")!=sender.get("id"):
                continue
            digest=hashlib.sha256(match[1].encode()).hexdigest()
            link=db.get(MCPTelegramLink,digest)
            session=db.get(Session,link.session_digest) if link else None
            if not link or link.expires_at<=now() or link.bot_digest!=bot_digest or link.chat_id or not session or session.expires_at<=now() or session.user_id!=link.user_id:
                continue
            identity=("@"+str(sender["username"])) if sender.get("username") else str(sender.get("first_name","Telegram user"))
            db.execute(update(MCPTelegramLink).where(MCPTelegramLink.id==digest,MCPTelegramLink.chat_id.is_(None)).values(chat_id=str(chat["id"]),identity=identity[:200]))
        db.commit()


def owned_link(db,request,link_id,wid,uid):
    link=db.get(MCPTelegramLink,link_id)
    if not link or link.workspace_id!=wid or link.user_id!=uid or link.session_digest!=token_digest(request.cookies.get(COOKIE,"")):
        raise HTTPException(404,"Telegram link not found. Start connecting again.")
    if link.expires_at<=now():
        raise HTTPException(410,"Telegram link expired. Connect again.")
    if link.bot_digest!=bot_settings(request.app)[2]:
        raise HTTPException(409,"Telegram setup changed. Connect again.")
    return link
