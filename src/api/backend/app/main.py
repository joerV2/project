"""Local-first cards API. LLM materials are temporarily processed by the job broker."""
import os
import base64
import binascii
import io
import warnings
import asyncio
import secrets
import hashlib
import hmac
import re
import time
import threading
import calendar
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, delete, func, create_engine, select, text, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool

class BodyLimitMiddleware:
    """Bound buffered POST bodies even when Content-Length is absent."""
    def __init__(self, app, limit=24 * 1024 * 1024):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] != 'POST':
            await self.app(scope, receive, send)
            return
        messages, size = [], 0
        limit = 6 * 1024 * 1024 if scope.get('path') == '/api/auth/avatar' else self.limit
        length = next((v for k,v in scope.get('headers',[]) if k==b'content-length'),b'')
        if length.isdigit() and int(length)>limit:
            await send({'type':'http.response.start','status':413,'headers':[(b'content-type', b'application/json')]})
            await send({'type':'http.response.body','body':b'{"detail":"Request too large"}'})
            return
        while True:
            msg = await receive()
            if msg['type'] == 'http.disconnect':
                return
            size += len(msg.get('body', b''))
            if size > limit:
                await send({'type':'http.response.start','status':413,'headers':[(b'content-type', b'application/json')]})
                await send({'type':'http.response.body','body':b'{"detail":"Request too large"}'})
                return
            messages.append(msg)
            if not msg.get('more_body', False):
                break
        it = iter(messages)
        async def replay():
            msg = next(it, None)
            return msg if msg is not None else await receive()
        await self.app(scope, replay, send)

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = 'users'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, server_default=text('false'))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, server_default=text('true'))
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False, server_default=text('0'))
    created_at: Mapped[str | None] = mapped_column(String(40), nullable=True, default=lambda: now())
    last_login_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    subscription: Mapped[str] = mapped_column(String(16), default='free', nullable=False, server_default=text("'free'"))

    subscription_expires_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    queued_plus_months: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    deleted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

    display_name: Mapped[str] = mapped_column(String(100), nullable=False, default='', server_default=text("''"))
    deletion_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    deletion_was_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    avatar: Mapped[str | None] = mapped_column(Text, nullable=True)

# Demo purchases and output-token ledger. No payment credentials or external PSP.
class Purchase(Base):
    __tablename__ = 'subscription_purchases'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    plan: Mapped[str] = mapped_column(String(16), nullable=False)
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    price_rub: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_rub: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    confirmed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    cancelled_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    payment_service: Mapped[str] = mapped_column(String(80), nullable=False, default='internal', server_default=text("'internal'"))
    receipt_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    starts_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    expires_at: Mapped[str | None] = mapped_column(String(40), nullable=True)

class TokenUsage(Base):
    __tablename__ = 'llm_token_usage'
    job_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    plan: Mapped[str] = mapped_column(String(16), nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    delivered_at: Mapped[str] = mapped_column(String(40), nullable=False)
    model: Mapped[str] = mapped_column(String(16), nullable=False, default='fast', server_default=text("'fast'"))

class QuotaReset(Base):
    __tablename__ = 'llm_quota_resets'
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    plus_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pro_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reset_at: Mapped[str] = mapped_column(String(40), nullable=False)

PLUS_LIMIT = 30000
PRO_LONG_LIMIT = 100000
PRICES = {'free': 0, 'plus': 199, 'pro': 499}
PERIODS = (1, 3, 6, 12)

def subscription_periods(user, at=None):
    """Effective periods are derived from UTC timestamps, even between cleanup runs."""
    at = at or datetime.now(timezone.utc)
    if not user or user.deleted_at or user.subscription not in ('plus','pro') or not user.subscription_expires_at: return []
    end = datetime.fromisoformat(user.subscription_expires_at)
    periods = []
    if end > at:
        periods.append({'plan':user.subscription,'starts_at':None,'expires_at':end.isoformat(),'active':True})
    if user.subscription=='pro' and user.queued_plus_months:
        future_end = add_months(end,user.queued_plus_months)
        if future_end > at:
            periods.append({'plan':'plus','starts_at':end.isoformat(),'expires_at':future_end.isoformat(),'active':end<=at})
    return periods

def effective_plan(user):
    return next((p['plan'] for p in subscription_periods(user) if p['active']),'free')

def subscription_view(user):
    periods=subscription_periods(user)
    active=next((p for p in periods if p['active']),None)
    return {'subscription':active['plan'] if active else 'free','subscription_expires_at':active['expires_at'] if active else None,'subscription_periods':periods}

def normalize_subscription(user, at):
    if user.subscription_expires_at and datetime.fromisoformat(user.subscription_expires_at)<=at:
        active=next((p for p in subscription_periods(user,at) if p['active']),None)
        user.subscription=active['plan'] if active else 'free'
        user.subscription_expires_at=active['expires_at'] if active else None
        user.queued_plus_months=0


def add_months(dt, months):
    year, month = divmod(dt.year*12 + dt.month - 1 + months, 12)
    return dt.replace(year=year,month=month+1,day=min(dt.day,calendar.monthrange(year,month+1)[1]))

class CheckoutBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    plan: Literal['plus','pro']
    months: Literal[1,3,6,12]
    id: UUID

def receipt_number(order_id):
    return 'INT-' + UUID(order_id).hex.upper()

def purchase_status(p):
    if p.confirmed_at: return 'paid'
    if p.cancelled_at or datetime.fromisoformat(p.created_at)+timedelta(minutes=30)<=datetime.now(timezone.utc): return 'cancelled'
    return 'pending'

class CancelPurchase(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID

class ConfirmPurchase(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    discount: Literal['day-of-day']

class LoginSession(Base):
    __tablename__ = 'login_sessions'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    device: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    last_seen_at: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_at: Mapped[str] = mapped_column(String(40), nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False)

class BridgeAccount(Base):
    __tablename__ = 'bridge_accounts'
    username: Mapped[str] = mapped_column(String(64), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

class Record(Base):
    __tablename__ = 'records'
    user_id: Mapped[str] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    name: Mapped[str] = mapped_column(String(120), default='', nullable=False)
    parent_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    deck_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    front: Mapped[str] = mapped_column(Text, default='', nullable=False)
    back: Mapped[str] = mapped_column(Text, default='', nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)

class Credentials(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=128)
    invite: str = Field(default='', max_length=256)
    device: str = Field(default='', max_length=200)

class UserUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str | None = Field(default=None,min_length=3,max_length=254)
    display_name: str | None = Field(default=None,max_length=100)
    subscription: Literal['free','plus','pro'] | None = None
    subscription_expires_at: datetime | None = None
    is_admin: bool | None = None
    enabled: bool | None = None
    new_password: str | None = Field(default=None,min_length=10,max_length=128)

class BridgeCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')

class BridgeUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool | None = None
    rotate_key: bool = False

class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    old_password: str = Field(min_length=1,max_length=128)
    new_password: str = Field(min_length=10,max_length=128)

class ProfileChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(min_length=3,max_length=254)
    display_name: str = Field(default='',max_length=100)
    password: str = Field(default='',max_length=128)

class DeleteAccount(BaseModel):
    password: str = Field(min_length=1,max_length=128)

class SessionAction(BaseModel):
    id: UUID

class DeletionAction(BaseModel):
    action: Literal['schedule','restore','purge']

class AvatarChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    image: str | None = Field(default=None, max_length=5592408)


def normalize_avatar(encoded):
    from PIL import Image, ImageOps, ImageFilter, ImageStat
    if encoded is None: return None
    try:
        raw=base64.b64decode(encoded,validate=True)
        if len(raw)>4*1024*1024: raise ValueError('Файл больше 4 МиБ')
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as im:
                if im.format not in ('JPEG','PNG','WEBP'): raise ValueError('Допустимы JPEG, PNG и WebP')
                if im.width*im.height>16_000_000 or max(im.size)>8192: raise ValueError('Изображение слишком большое (до 16 Мп)')
                im=ImageOps.exif_transpose(im)
                im.thumbnail((1024,1024),Image.Resampling.LANCZOS)
                if 'A' in im.getbands() or 'transparency' in im.info:
                    rgba=im.convert('RGBA'); bg=Image.new('RGBA',rgba.size,(245,245,245,255));bg.alpha_composite(rgba);im=bg.convert('RGB')
                else: im=im.convert('RGB')
                w,h=im.size; side=min(w,h); extra=max(w,h)-side
                # Choose a square from several positions using edge detail, with a bias toward the center.
                candidates=[]
                for i in range(5):
                    off=round(extra*i/4); x,y=(off,0) if w>=h else (0,off)
                    crop=im.crop((x,y,x+side,y+side)); gray=crop.resize((96,96)).convert('L').filter(ImageFilter.FIND_EDGES).crop((2,2,94,94))
                    score=ImageStat.Stat(gray).mean[0]-abs(i-2)*1.5
                    candidates.append((score,crop))
                square=max(candidates,key=lambda x:x[0])[1].resize((256,256),Image.Resampling.LANCZOS)
                for quality in (82,70,55,40,25):
                    out=io.BytesIO();square.save(out,'WEBP',quality=quality,method=4)
                    if out.tell()<=65536: return 'data:image/webp;base64,'+base64.b64encode(out.getvalue()).decode('ascii')
                raise ValueError('Не удалось сжать аватар')
    except (ValueError,OSError,binascii.Error,Image.DecompressionBombError,Image.DecompressionBombWarning) as exc:
        raise HTTPException(422,'Некорректное изображение: '+str(exc)[:180])


class Mutation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    kind: Literal['deck', 'card']
    version: int = Field(ge=0, le=2_000_000_000)
    edited_at: datetime | None = None
    deleted: bool = False
    name: str = Field(default='', max_length=120)
    parent_id: UUID | None = None
    deck_id: UUID | None = None
    front: str = Field(default='', max_length=20000)
    back: str = Field(default='', max_length=20000)

    @model_validator(mode='after')
    def validate_content(self):
        if self.edited_at is not None and self.edited_at.tzinfo is None:
            raise ValueError("edited_at must include timezone")
        if self.deleted:
            return self
        if self.kind == 'deck':
            if not self.name.strip():
                raise ValueError('Название коллекции обязательно')
            if self.parent_id == self.id:
                raise ValueError('Коллекция не может быть своим родителем')
        elif self.deck_id is None or not self.front.strip() or not self.back.strip():
            raise ValueError('Карточка требует коллекцию, вопрос и ответ')
        return self

class SyncBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cursor: int = Field(default=0, ge=0, le=2_000_000_000)
    changes: list[Mutation] = Field(default_factory=list, max_length=100)

    @model_validator(mode='after')
    def unique_ids(self):
        if len({c.id for c in self.changes}) != len(self.changes):
            raise ValueError('Повторяющийся ID в пакете')
        return self


def now():
    return datetime.now(timezone.utc).isoformat()


def public(r: Record):
    return {k: getattr(r, k) for k in ('id','kind','name','parent_id','deck_id','front','back','deleted','version','revision','created_at','updated_at')}


def content(m: Mutation):
    if m.deleted:
        return dict(name='', parent_id=None, deck_id=None, front='', back='', deleted=True)
    if m.kind == 'deck':
        return dict(name=m.name.strip(), parent_id=str(m.parent_id) if m.parent_id else None, deck_id=None, front='', back='', deleted=False)
    return dict(name='', parent_id=None, deck_id=str(m.deck_id), front=m.front.strip(), back=m.back.strip(), deleted=False)


def create_app(database_url=None, secret=None, invite=None):
    db_url = database_url or os.environ.get('DATABASE_URL', 'sqlite:///./cards-dev.db')
    key = secret or os.environ.get('JWT_SECRET', '')
    if len(key) < 32:
        raise RuntimeError('JWT_SECRET must be at least 32 characters')
    invite_code = invite if invite is not None else os.environ.get('REGISTER_INVITE', '')
    opts = {'pool_pre_ping': True}
    if db_url.startswith('sqlite'):
        opts['connect_args'] = {'check_same_thread': False}
        if ':memory:' in db_url: opts['poolclass'] = StaticPool
    engine = create_engine(db_url, **opts)
    # SQLite is intended for local development/tests only. Serialize sync there.
    sqlite_lock = threading.RLock()
    hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
    dummy_hash = hasher.hash('not-a-real-password')
    bearer = HTTPBearer(auto_error=False)
    attempts = defaultdict(deque)
    rate_lock = threading.Lock()
    avatar_lock = threading.BoundedSemaphore(2)

    def purge_user(s, u):
        s.execute(delete(LoginSession).where(LoginSession.user_id==u.id))
        stamp=now()
        for p in s.scalars(select(Purchase).where(Purchase.user_id==u.id,Purchase.confirmed_at==None,Purchase.cancelled_at==None)):
            p.cancelled_at=stamp
        s.execute(delete(Record).where(Record.user_id==u.id))
        # Preserve identity and historical purchase/usage records, not credentials or learning content.
        u.deleted_at=stamp;u.deletion_at=None;u.deletion_was_enabled=None
        u.enabled=False;u.is_admin=False;u.token_version+=1;u.password_hash='!deleted';u.avatar=None
        u.subscription='free';u.subscription_expires_at=None;u.queued_plus_months=0

    def cleanup_expired():
        purged=[]
        with sqlite_lock, Session(engine) as s:
            cutoff=now()
            for u in s.scalars(select(User).where(User.deletion_at!=None,User.deletion_at<=cutoff).order_by(User.id).with_for_update()).all():
                purged.append(u.id);purge_user(s,u)
            s.execute(delete(LoginSession).where(LoginSession.expires_at<=cutoff))
            s.commit()
        for uid in purged: cancel_jobs(uid,purge=True)

    async def cleanup_loop():
        while True:
            await asyncio.sleep(60)
            try: cleanup_expired()
            except Exception:
                import logging
                logging.exception('Account cleanup failed')

    @asynccontextmanager
    async def lifespan(app):
        Base.metadata.create_all(engine)
        # Upgrade existing 0.2.0 databases without replacing users or cards.
        with engine.begin() as conn:
            columns = {c['name'] for c in inspect(conn).get_columns('users')}
            for name, ddl in [('is_admin','BOOLEAN NOT NULL DEFAULT false'),('enabled','BOOLEAN NOT NULL DEFAULT true'),('token_version','INTEGER NOT NULL DEFAULT 0'),('created_at','VARCHAR(40)'),('last_login_at','VARCHAR(40)'),('subscription',"VARCHAR(16) NOT NULL DEFAULT 'free'"),('display_name',"VARCHAR(100) NOT NULL DEFAULT ''"),('deletion_at','VARCHAR(40)'),('deletion_was_enabled','BOOLEAN'),('avatar','TEXT'),('subscription_expires_at','VARCHAR(40)'),('queued_plus_months','INTEGER NOT NULL DEFAULT 0'),('deleted_at','VARCHAR(40)')]:
                if name not in columns: conn.execute(text(f'ALTER TABLE users ADD COLUMN {name} {ddl}'))
            if 'subscription_expires_at' not in columns:
                # Preserve explicitly assigned legacy paid tiers for a demonstration month.
                conn.execute(text("UPDATE users SET subscription_expires_at=:expiry WHERE subscription IN ('plus','pro')"),{'expiry':add_months(datetime.now(timezone.utc),1).isoformat()})
            usage_columns = {c['name'] for c in inspect(conn).get_columns('llm_token_usage')}
            if 'model' not in usage_columns: conn.execute(text("ALTER TABLE llm_token_usage ADD COLUMN model VARCHAR(16) NOT NULL DEFAULT 'fast'"))
            purchase_columns = {c['name'] for c in inspect(conn).get_columns('subscription_purchases')}
            for name, ddl in [('cancelled_at','VARCHAR(40)'),('payment_service',"VARCHAR(80) NOT NULL DEFAULT 'internal'"),('receipt_number','VARCHAR(64)')]:
                if name not in purchase_columns: conn.execute(text(f'ALTER TABLE subscription_purchases ADD COLUMN {name} {ddl}'))
            for order_id in conn.execute(text('SELECT id FROM subscription_purchases WHERE confirmed_at IS NOT NULL AND receipt_number IS NULL')).scalars().all():
                conn.execute(text('UPDATE subscription_purchases SET receipt_number=:receipt WHERE id=:id'),{'receipt':receipt_number(order_id),'id':order_id})
        email = os.getenv('BOOTSTRAP_ADMIN_EMAIL','').strip().lower()
        password = os.getenv('BOOTSTRAP_ADMIN_PASSWORD','')
        if email or password:
            if not email or len(password)<10: raise RuntimeError('Configure bootstrap admin email and password (10+ characters)')
            with Session(engine) as session:
                if not session.scalar(select(User.id).where(User.is_admin == True,User.enabled == True).limit(1)):
                    user=session.scalar(select(User).where(User.email==normalized_email(email)))
                    if user:
                        if user.deleted_at: raise RuntimeError('Bootstrap: archived account cannot be restored')
                        if not hasher.verify(user.password_hash,password): raise RuntimeError('Bootstrap: existing user password does not match')
                        user.is_admin=True; user.enabled=True
                    else: session.add(User(id=str(uuid4()),email=normalized_email(email),password_hash=hasher.hash(password),revision=0,is_admin=True,enabled=True))
                    session.commit()
        cleanup_expired()
        task=asyncio.create_task(cleanup_loop())
        try:
            print('App started',flush=True)
            yield
        finally:
            task.cancel()
            try: await task
            except asyncio.CancelledError: pass
            engine.dispose()

    app = FastAPI(title='Конспект → Карточки API', version='0.4.8', lifespan=lifespan,
                  docs_url='/api/docs', redoc_url=None, openapi_url='/api/openapi.json')
    origins = os.getenv('CORS_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173,http://tauri.localhost,https://tauri.localhost,tauri://localhost').split(',')
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in origins if x.strip()], allow_methods=['GET','POST'], allow_headers=['Authorization','Content-Type'])

    def db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    def current(request: Request, auth: HTTPAuthorizationCredentials | None = Depends(bearer)):
        try:
            if auth is None: raise ValueError()
            payload = jwt.decode(auth.credentials,key,algorithms=['HS256'],audience='bogush-cards',options={'require':['exp','sub','aud','sid']})
            uid=str(UUID(payload['sub'])); sid=str(UUID(payload['sid']))
            with Session(engine) as session:
                user=session.get(User,uid); login=session.get(LoginSession,sid)
                if not user or not user.enabled or user.deletion_at or user.deleted_at or payload.get('ver',0)!=user.token_version or not login or login.user_id!=uid or login.token_version!=user.token_version or login.expires_at<=now(): raise ValueError()
                if datetime.fromisoformat(login.last_seen_at)<datetime.now(timezone.utc)-timedelta(seconds=60):
                    login.last_seen_at=now(); session.commit()
            request.state.sid=sid
            return uid
        except (jwt.PyJWTError, ValueError, TypeError, KeyError):
            raise HTTPException(401,'Требуется вход')

    def throttle(request: Request, email: str):
        # Single-worker deployment; limit by peer and normalized email.
        t = time.monotonic()
        keys = ('ip:' + (request.client.host if request.client else 'unknown'), 'email:' + email)
        with rate_lock:
            for k in list(attempts):
                q = attempts[k]
                while q and q[0] < t-60: q.popleft()
                if not q: del attempts[k]
            for k in keys:
                if len(attempts.get(k, ())) >= (30 if k.startswith('ip:') else 8):
                    raise HTTPException(429, 'Слишком много попыток. Повторите через минуту.')
            for k in keys: attempts[k].append(t)

    def normalized_email(value: str):
        value = value.strip().lower()
        if value.count('@') != 1 or any(c.isspace() for c in value) or not all(value.split('@')):
            raise HTTPException(422, 'Некорректный адрес email')
        return value

    def session_response(user, s, request, device):
        sid=str(uuid4()); expires=datetime.now(timezone.utc)+timedelta(days=1)
        s.add(LoginSession(id=sid,user_id=user.id,device=(device or request.headers.get('user-agent','Неизвестное устройство'))[:200],created_at=now(),last_seen_at=now(),expires_at=expires.isoformat(),token_version=user.token_version))
        s.commit()
        token=jwt.encode({'sub':user.id,'sid':sid,'aud':'bogush-cards','ver':user.token_version,'exp':expires},key,algorithm='HS256')
        return {'token':token, **user_info(user,s,include_avatar=True)}

    @app.get('/api/health')
    def health(s: Session = Depends(db)):
        s.execute(text('SELECT 1'))
        return {'status':'ok'}

    @app.get('/api/version')
    def version():
        return {'api':'0.4.8','desktop':'0.4.8','site':'0.4.5'}

    @app.post('/api/auth/register', status_code=201)
    def register(body: Credentials, request: Request, s: Session = Depends(db)):
        import hmac
        email = normalized_email(body.email)
        throttle(request,email)
        if (invite_code and not hmac.compare_digest(body.invite.encode(), invite_code.encode())) or (not invite_code and os.getenv("ALLOW_PUBLIC_REGISTER", "false").lower() != "true"):
            raise HTTPException(403, 'Регистрация требует действующий код приглашения')
        user = User(id=str(uuid4()),email=email,password_hash=hasher.hash(body.password),revision=0,last_login_at=now())
        s.add(user)
        try: s.commit()
        except IntegrityError:
            s.rollback(); raise HTTPException(409, 'Аккаунт уже существует')
        return session_response(user,s,request,body.device)

    @app.post('/api/auth/login')
    def login(body: Credentials, request: Request, s: Session = Depends(db)):
        email = normalized_email(body.email)
        throttle(request,email)
        user = s.scalar(select(User).where(User.email == email).with_for_update())
        try: ok = hasher.verify(user.password_hash if user else dummy_hash, body.password)
        except (VerificationError, InvalidHashError): ok = False
        if not user or not ok or not user.enabled or user.deletion_at or user.deleted_at: raise HTTPException(401, 'Неверный email или пароль')
        if hasher.check_needs_rehash(user.password_hash):
            user.password_hash = hasher.hash(body.password)
        user.last_login_at=now(); s.commit()
        return session_response(user,s,request,body.device)

    @app.post('/api/auth/password')
    def change_password(body: PasswordChange, request: Request, uid: str = Depends(current), s: Session = Depends(db)):
        user = s.scalar(select(User).where(User.id==uid).with_for_update())
        if not user or not user.enabled or user.deletion_at or user.deleted_at: raise HTTPException(401,'Аккаунт недоступен')
        throttle(request,user.email)
        try: ok = hasher.verify(user.password_hash,body.old_password)
        except (VerificationError,InvalidHashError): ok=False
        if not ok: raise HTTPException(403,'Неверный текущий пароль')
        user.password_hash=hasher.hash(body.new_password)
        s.execute(delete(LoginSession).where(LoginSession.user_id==uid,LoginSession.id!=request.state.sid));s.commit()
        return {'status':'ok'}

    def require_password(u, password, request):
        throttle(request,u.email)
        try: ok=hasher.verify(u.password_hash,password)
        except (VerificationError,InvalidHashError): ok=False
        if not ok: raise HTTPException(403,'Неверный текущий пароль')

    @app.post('/api/auth/profile')
    def profile(body:ProfileChange,request:Request,uid:str=Depends(current),s:Session=Depends(db)):
        u=s.scalar(select(User).where(User.id==uid).with_for_update())
        if not u or not u.enabled or u.deletion_at or u.deleted_at: raise HTTPException(401,'Требуется вход')
        email=normalized_email(body.email)
        if email!=u.email: require_password(u,body.password,request)
        u.email=email;u.display_name=body.display_name.strip()
        try:s.commit()
        except IntegrityError:s.rollback();raise HTTPException(409,'Email уже используется')
        return user_info(u,s,include_avatar=True)

    @app.post('/api/auth/avatar')
    def avatar(body:AvatarChange,request:Request,uid:str=Depends(current),s:Session=Depends(db)):
        throttle(request,'avatar:'+uid)
        if not avatar_lock.acquire(blocking=False): raise HTTPException(429,'Сервер обрабатывает изображения. Повторите позже.')
        try: normalized=normalize_avatar(body.image)
        finally: avatar_lock.release()
        u=s.scalar(select(User).where(User.id==uid).with_for_update())
        if not u or not u.enabled or u.deletion_at or u.deleted_at: raise HTTPException(401,'Требуется вход')
        u.avatar=normalized;s.commit()
        return {'avatar':normalized}

    @app.get('/api/auth/sessions')
    def sessions(request:Request,uid:str=Depends(current),s:Session=Depends(db)):
        u=s.get(User,uid)
        return {'sessions':[{'id':a.id,'device':a.device,'created_at':a.created_at,'last_seen_at':a.last_seen_at,'expires_at':a.expires_at,'current':a.id==request.state.sid} for a in s.scalars(select(LoginSession).where(LoginSession.user_id==uid,LoginSession.token_version==u.token_version,LoginSession.expires_at>now()).order_by(LoginSession.last_seen_at.desc()))]}

    @app.post('/api/auth/sessions/revoke')
    def revoke(body:SessionAction,request:Request,uid:str=Depends(current),s:Session=Depends(db)):
        if str(body.id)==request.state.sid: raise HTTPException(409,'Используйте выход для текущей сессии')
        s.execute(delete(LoginSession).where(LoginSession.user_id==uid,LoginSession.id==str(body.id)));s.commit();return {'status':'ok'}

    @app.post('/api/auth/sessions/revoke-others')
    def revoke_others(request:Request,uid:str=Depends(current),s:Session=Depends(db)):
        s.execute(delete(LoginSession).where(LoginSession.user_id==uid,LoginSession.id!=request.state.sid));s.commit();return {'status':'ok'}

    @app.post('/api/auth/logout')
    def logout(request:Request,uid:str=Depends(current),s:Session=Depends(db)):
        s.execute(delete(LoginSession).where(LoginSession.user_id==uid,LoginSession.id==request.state.sid));s.commit();return {'status':'ok'}

    @app.get('/api/auth/export')
    def export_account(uid:str=Depends(current),s:Session=Depends(db)):
        u=s.get(User,uid)
        return {'format':'bogush-account-v1','exported_at':now(),'account':user_info(u,s,include_avatar=True),'records':[public(r) for r in s.scalars(select(Record).where(Record.user_id==uid,Record.deleted==False))]}

    def cancel_jobs(uid,purge=False):
        with broker.lock:
            broker.file_runs.pop(uid,None)
            for key,j in list(broker.jobs.items()):
                if j['uid']!=uid: continue
                if purge: del broker.jobs[key]
                elif j['status'] not in TERMINAL: broker.finish(j,'cancelled','Аккаунт удаляется')

    @app.post('/api/auth/delete')
    def delete_account(body:DeleteAccount,request:Request,uid:str=Depends(current),s:Session=Depends(db)):
        with sqlite_lock:
            users=list(s.scalars(select(User).order_by(User.id).with_for_update()));u=next((x for x in users if x.id==uid),None)
            if not u or not u.enabled or u.deletion_at or u.deleted_at: raise HTTPException(401,'Требуется вход')
            require_password(u,body.password,request)
            if u.is_admin and not any(x.id!=uid and x.is_admin and x.enabled and not x.deletion_at for x in users): raise HTTPException(409,'Нельзя удалить последнего активного администратора')
            u.deletion_was_enabled=u.enabled;u.deletion_at=(datetime.now(timezone.utc)+timedelta(days=14)).isoformat();u.enabled=False;u.token_version+=1
            s.execute(delete(LoginSession).where(LoginSession.user_id==uid));s.commit()
        cancel_jobs(uid)
        return {'deletion_at':u.deletion_at}

    @app.post('/api/sync')
    def sync(body: SyncBody, uid: str = Depends(current), s: Session = Depends(db)):
        # User row lock serializes revisions and mutations across workers/devices on PostgreSQL.
        from contextlib import nullcontext
        with (sqlite_lock if db_url.startswith('sqlite') else nullcontext()):
            user = s.scalar(select(User).where(User.id == uid).with_for_update())
            if not user or user.deletion_at or user.deleted_at: raise HTTPException(401, 'Аккаунт недоступен')
            if body.cursor > user.revision: raise HTTPException(409, 'Курсор новее сервера; восстановите локальный профиль из резервной копии')
            results = []
            records = {r.id:r for r in s.scalars(select(Record).where(Record.user_id == uid))}

            def live_deck(id):
                r = records.get(id)
                return r if r and r.kind == 'deck' and not r.deleted else None

            def reject(m, msg, current=None, code='invalid'):
                results.append({'id':str(m.id),'status':'conflict','reason':msg,'code':code,'record':public(current) if current else None})

            # Client sends parent decks before children, cards before deck tombstones.
            for m in body.changes:
                mid = str(m.id); old = records.get(mid); data = content(m)
                if old and old.kind != m.kind:
                    reject(m,'Тип записи не может изменяться',old); continue
                same=old and all(getattr(old,k)==v for k,v in data.items())
                # New clients carry mutation time; old clients retain strict optimistic locking.
                stamp=min(m.edited_at.astimezone(timezone.utc),datetime.now(timezone.utc)+timedelta(seconds=30)) if m.edited_at else datetime.now(timezone.utc)
                if old and m.edited_at is not None and stamp<=datetime.fromisoformat(old.updated_at):
                    if same: results.append({'id':mid,'status':'ok','record':public(old)})
                    else: reject(m,'Сохранена более свежая версия',old,'stale')
                    continue
                if m.edited_at is None and m.version!=(old.version if old else 0):
                    if same: results.append({'id':mid,'status':'ok','record':public(old)})
                    else: reject(m,'Запись изменена на другом устройстве',old,'stale')
                    continue
                if not old and m.version!=0:
                    reject(m,'Запись отсутствует',None);continue
                if same and m.edited_at is None:
                    results.append({'id':mid,'status':'ok','record':public(old)});continue
                if not m.deleted:
                    if m.kind == 'card' and not live_deck(data['deck_id']):
                        reject(m,'Коллекция не найдена или удалена',old); continue
                    if m.kind == 'deck' and (not old or old.deleted or old.parent_id != data['parent_id']):
                        # Root is level 0: at most five nested subcollections.
                        parent_id = data['parent_id']; seen = {mid}; depth = 0
                        invalid = False
                        while parent_id:
                            parent = live_deck(parent_id)
                            if not parent or parent_id in seen:
                                invalid = True; break
                            seen.add(parent_id); depth += 1; parent_id = parent.parent_id
                        if invalid:
                            reject(m,'Родитель не найден или образуется цикл',old); continue
                        children = defaultdict(list)
                        for r in records.values():
                            if r.kind == 'deck' and not r.deleted and r.parent_id:
                                children[r.parent_id].append(r.id)
                        pending = [(mid,depth)]; visited = set()
                        while pending:
                            node, level = pending.pop()
                            if node in visited or level > 5:
                                invalid = True; break
                            visited.add(node)
                            pending.extend((child,level+1) for child in children[node])
                        if invalid:
                            reject(m,'Не более 5 уровней подколлекций; учитывается вся переносимая ветвь',old); continue
                if m.deleted and m.kind == 'deck' and any(not r.deleted and (r.parent_id == mid or r.deck_id == mid) for r in records.values()):
                    reject(m,'Сначала удалите или переместите содержимое коллекции',old); continue
                if old is None:
                    old = Record(id=mid,user_id=uid,kind=m.kind,version=0,revision=0,created_at=now(),updated_at=now())
                    records[mid]=old; s.add(old)
                for k,v in data.items(): setattr(old,k,v)
                user.revision += 1; old.version += 1; old.revision = user.revision; old.updated_at = stamp.isoformat()
                results.append({'id':mid,'status':'ok','record':public(old)})
            s.commit()
            # Latest state for all records changed since cursor; tombstones are retained.
            updates = sorted((public(r) for r in records.values() if r.revision > body.cursor),key=lambda r:r['revision'])
            return {'cursor':user.revision,'results':results,'updates':updates}

    def admin(uid: str = Depends(current), s: Session = Depends(db)):
        u=s.get(User,uid)
        if not u or not u.is_admin or not u.enabled: raise HTTPException(403,'Требуются права администратора')
        return uid

    def user_info(u,s=None,include_avatar=False):
        info={'user_id':u.id,'email':u.email,'display_name':u.display_name,'is_admin':u.is_admin,'enabled':u.enabled,'created_at':u.created_at,'last_login_at':u.last_login_at,**subscription_view(u),'deletion_at':u.deletion_at,'deleted_at':u.deleted_at}
        if include_avatar: info['avatar']=u.avatar
        if s is not None:
            counts=dict(s.execute(select(Record.kind,func.count()).where(Record.user_id==u.id,Record.deleted==False).group_by(Record.kind)).all())
            info.update(card_count=counts.get('card',0),collection_count=counts.get('deck',0))
        return info

    @app.get('/api/auth/me')
    def me(uid:str=Depends(current),s:Session=Depends(db)):
        return user_info(s.get(User,uid),s,include_avatar=True)

    @app.get('/api/admin/users')
    def users(uid:str=Depends(admin),s:Session=Depends(db)):
        counts = defaultdict(dict)
        for owner, kind, count in s.execute(select(Record.user_id,Record.kind,func.count()).where(Record.deleted == False).group_by(Record.user_id,Record.kind)):
            counts[owner][kind] = count
        return {'users':[{**user_info(u),'card_count':counts[u.id].get('card',0),'collection_count':counts[u.id].get('deck',0)} for u in s.scalars(select(User).order_by(User.created_at.desc().nulls_last(),User.id))]}

    @app.get('/api/admin/users/{user_id}/records')
    def admin_records(user_id:str,uid:str=Depends(admin),s:Session=Depends(db)):
        u=s.get(User,user_id)
        if not u: raise HTTPException(404,'Пользователь не найден')
        rows=list(s.scalars(select(Record).where(Record.user_id==user_id,Record.deleted==False)))
        return {'user':user_info(u),'records':[public(r) for r in rows]}

    @app.post('/api/admin/users/{user_id}/records')
    def admin_save_records(user_id:str,body:SyncBody,uid:str=Depends(admin),s:Session=Depends(db)):
        if not s.scalar(select(User.id).where(User.id==user_id)): raise HTTPException(404,'Пользователь не найден')
        # Same mutation validation, row locking, revisions and tombstones as desktop sync.
        return sync(body,user_id,s)

    @app.post('/api/admin/users/{user_id}')
    def user_update(user_id:str,body:UserUpdate,uid:str=Depends(admin),s:Session=Depends(db)):
        with sqlite_lock:
            # Lock all user rows in consistent order; prevent removing the final admin.
            all_users=list(s.scalars(select(User).order_by(User.id).with_for_update()))
            actor=next((x for x in all_users if x.id==uid),None)
            if not actor or not actor.is_admin or not actor.enabled: raise HTTPException(403,'Требуются права администратора')
            u=next((x for x in all_users if x.id==user_id),None)
            if not u: raise HTTPException(404,'Пользователь не найден')
            if u.deleted_at: raise HTTPException(409,'Аккаунт удалён окончательно')
            if u.deletion_at: raise HTTPException(409,'Сначала восстановите аккаунт')
            if user_id==uid and (body.enabled is False or body.is_admin is False): raise HTTPException(409,'Нельзя блокировать или лишать прав собственный аккаунт')
            if body.email is not None:
                email=normalized_email(body.email)
                if any(x.email==email and x.id!=u.id for x in all_users): raise HTTPException(409,'Email уже используется')
                u.email=email
            if body.display_name is not None: u.display_name=body.display_name.strip()
            if body.subscription is not None or 'subscription_expires_at' in body.model_fields_set:
                t=datetime.now(timezone.utc);normalize_subscription(u,t)
                old_plan=u.subscription;old_end=u.subscription_expires_at
                plan=body.subscription or effective_plan(u)
                if plan=='free': u.subscription='free';u.subscription_expires_at=None;u.queued_plus_months=0
                else:
                    expiry=body.subscription_expires_at
                    if expiry is not None:
                        if expiry.tzinfo is None: raise HTTPException(422,'Укажите часовой пояс срока подписки')
                        u.subscription_expires_at=expiry.astimezone(timezone.utc).isoformat()
                    elif effective_plan(u)!=plan:
                        u.subscription_expires_at=add_months(datetime.now(timezone.utc),1).isoformat()
                    u.subscription=plan
                    if plan!=old_plan: u.queued_plus_months=0
                    elif plan=='pro' and u.queued_plus_months and old_end!=u.subscription_expires_at:
                        shift_queued_purchases(s,u,old_end,u.subscription_expires_at)
            if body.is_admin is not None: u.is_admin=body.is_admin
            if body.enabled is not None and body.enabled!=u.enabled: u.enabled=body.enabled;u.token_version+=1
            if body.new_password is not None: u.password_hash=hasher.hash(body.new_password);u.token_version+=1
            if body.enabled is not None or body.new_password is not None:
                s.execute(delete(LoginSession).where(LoginSession.user_id==u.id,LoginSession.token_version!=u.token_version))
            if not any(x.enabled and x.is_admin for x in all_users): raise HTTPException(409,'Нужен хотя бы один активный администратор')
            try: s.commit()
            except IntegrityError: s.rollback(); raise HTTPException(409,'Email уже используется')
        if not u.enabled:
            with broker.lock:
                broker.file_runs.pop(u.id,None)
                for j in broker.jobs.values():
                    if j['uid']==u.id and j['status'] not in TERMINAL: broker.finish(j,'cancelled','Аккаунт заблокирован')
        return user_info(u)

    @app.post('/api/admin/users/{user_id}/deletion')
    def account_deletion(user_id:str,body:DeletionAction,uid:str=Depends(admin),s:Session=Depends(db)):
        with sqlite_lock:
            all_users=list(s.scalars(select(User).order_by(User.id).with_for_update()));actor=next((x for x in all_users if x.id==uid),None);u=next((x for x in all_users if x.id==user_id),None)
            if not actor or not actor.enabled or not actor.is_admin or actor.deletion_at: raise HTTPException(403,'Требуются права администратора')
            if not u: raise HTTPException(404,'Пользователь не найден')
            if u.deleted_at: raise HTTPException(409,'Аккаунт удалён окончательно')
            if body.action=='schedule':
                if u.id==uid: raise HTTPException(409,'Используйте настройки своего аккаунта')
                if u.deletion_at: raise HTTPException(409,'Аккаунт уже ожидает удаления')
                if u.is_admin and not any(x.id!=u.id and x.is_admin and x.enabled and not x.deletion_at for x in all_users): raise HTTPException(409,'Нельзя удалить последнего активного администратора')
                u.deletion_was_enabled=u.enabled;u.deletion_at=(datetime.now(timezone.utc)+timedelta(days=14)).isoformat();u.enabled=False;u.token_version+=1
                s.execute(delete(LoginSession).where(LoginSession.user_id==u.id))
            else:
                if not u.deletion_at: raise HTTPException(409,'Аккаунт не ожидает удаления')
                if body.action=='restore':
                    if u.deletion_at<=now(): raise HTTPException(409,'Срок восстановления истёк')
                    u.deletion_at=None;u.enabled=u.deletion_was_enabled is not False;u.deletion_was_enabled=None;u.token_version+=1
                else: purge_user(s,u)
            s.commit()
        if body.action in ('schedule','purge'): cancel_jobs(user_id,purge=body.action=='purge')
        return {'status':'ok'}

    def utc_day(): return datetime.now(timezone.utc).date().isoformat()

    def plan_for(uid):
        with Session(engine) as s:
            u=s.get(User,uid);return effective_plan(u) if u and u.enabled and not u.deletion_at and not u.deleted_at else 'free'

    def raw_usage(s,uid,day,bucket=None):
        q=select(func.coalesce(func.sum(TokenUsage.tokens),0)).where(TokenUsage.user_id==uid,TokenUsage.day==day)
        if bucket=='plus': q=q.where(TokenUsage.plan=='plus')
        elif bucket=='pro_long': q=q.where(TokenUsage.plan=='pro',TokenUsage.model=='smart_long')
        return int(s.scalar(q) or 0)

    def quota_balance(s,uid,day,bucket):
        """Reconstruct a capped daily credit balance from the durable usage ledger.
        A manual reset starts a new accounting epoch; it never deletes usage.
        Skip empty days arithmetically rather than creating daily DB rows.
        """
        limit=PLUS_LIMIT if bucket=='plus' else PRO_LONG_LIMIT
        target=datetime.fromisoformat(day).date()
        reset=s.scalar(select(QuotaReset).where(QuotaReset.user_id==uid,QuotaReset.day<=day).order_by(QuotaReset.day.desc()).limit(1))
        q=select(TokenUsage.day,func.sum(TokenUsage.tokens)).where(TokenUsage.user_id==uid,TokenUsage.day<=day)
        if bucket=='plus': q=q.where(TokenUsage.plan=='plus')
        else: q=q.where(TokenUsage.plan=='pro',TokenUsage.model=='smart_long')
        if reset: q=q.where(TokenUsage.day>=reset.day)
        balance=limit; previous=datetime.fromisoformat(reset.day).date() if reset else None
        offset=(reset.plus_offset if bucket=='plus' else reset.pro_offset) if reset else 0
        for key,total in s.execute(q.group_by(TokenUsage.day).order_by(TokenUsage.day)):
            date=datetime.fromisoformat(key).date()
            if previous is not None: balance=min(limit,balance+(date-previous).days*limit)
            balance-=max(0,int(total)-(offset if reset and key==reset.day else 0))
            previous=date
        if previous is not None: balance=min(limit,balance+(target-previous).days*limit)
        return balance

    def quota_used(s,uid,day,bucket):
        limit=PLUS_LIMIT if bucket=='plus' else PRO_LONG_LIMIT
        return limit-quota_balance(s,uid,day,bucket)

    def usage_total(uid,day,bucket='plus'):
        with Session(engine) as s: return quota_used(s,uid,day,bucket)

    def quota_info(s,u,day):
        plan=effective_plan(u)
        bucket={'plus':'plus','pro':'pro_long'}.get(plan)
        limit={'plus':PLUS_LIMIT,'pro':PRO_LONG_LIMIT}.get(plan,0)
        balance=quota_balance(s,u.id,day,bucket) if bucket else 0
        reserved=broker.reserved(u.id,day,bucket) if bucket else 0
        reset=(datetime.fromisoformat(day).replace(tzinfo=timezone.utc)+timedelta(days=1)).isoformat()
        return {**subscription_view(u),'used_tokens':limit-balance,'daily_limit':limit,'remaining_tokens':balance,'reserved_tokens':reserved,'available_tokens':max(0,balance-reserved),'debt_tokens':max(0,-balance),'next_day_tokens':min(limit,balance+limit),'total_output_tokens':raw_usage(s,u.id,day),'quota_mode':bucket,'reset_at':reset}

    @app.get('/api/admin/users/{user_id}/quota')
    def admin_quota(user_id:str,uid:str=Depends(admin),s:Session=Depends(db)):
        with broker.lock:
            u=s.get(User,user_id)
            if not u: raise HTTPException(404,'Пользователь не найден')
            broker.cleanup()
            return quota_info(s,u,broker.utc_day())

    @app.post('/api/admin/users/{user_id}/quota/reset')
    def admin_quota_reset(user_id:str,uid:str=Depends(admin),s:Session=Depends(db)):
        # Same lock as delivery/reservation. Keep the actual token ledger intact.
        with broker.lock:
            u=s.scalar(select(User).where(User.id==user_id).with_for_update())
            if not u: raise HTTPException(404,'Пользователь не найден')
            if u.deleted_at or u.deletion_at: raise HTTPException(409,'Аккаунт недоступен')
            day=broker.utc_day(); reset=s.get(QuotaReset,(user_id,day))
            if not reset:
                reset=QuotaReset(user_id=user_id,day=day,reset_at=now());s.add(reset)
            reset.plus_offset=raw_usage(s,user_id,day,'plus');reset.pro_offset=raw_usage(s,user_id,day,'pro_long');reset.reset_at=now()
            s.commit();broker.cleanup()
            return quota_info(s,u,day)


    def record_delivery(j):
        # Called under the single-process broker lock. PK prevents double charging on retry.
        if not j.get('output_tokens') or not j.get('result',{}).get('cards'): return
        with Session(engine) as s:
            if s.get(TokenUsage,j['id']): return
            user=s.scalar(select(User).where(User.id==j['uid']).with_for_update())
            if not user or user.deleted_at or user.deletion_at: raise HTTPException(404,'Аккаунт недоступен')
            # A reset must not erase the cost of a still-undelivered older job.
            latest_reset=s.scalar(select(func.max(QuotaReset.day)).where(QuotaReset.user_id==j['uid'],QuotaReset.day<=broker.utc_day())) if j.get('quota_bucket') else None
            accounting_day=max(j['usage_day'],latest_reset) if latest_reset else j['usage_day']
            s.add(TokenUsage(job_id=j['id'],user_id=j['uid'],day=accounting_day,plan=j['plan'],model=j.get('mode',j['model']),tokens=j['output_tokens'],delivered_at=now()))
            try: s.commit()
            except IntegrityError:
                s.rollback()
                if not s.get(TokenUsage,j['id']): raise

    def purchase_info(p):
        return {k:getattr(p,k) for k in ('id','user_id','plan','months','price_rub','created_at','confirmed_at','starts_at','expires_at','payment_service','receipt_number')} | {'status':purchase_status(p)}

    @app.get('/api/subscriptions/plans')
    def plans():
        return {'prices':PRICES,'periods':PERIODS,'plus_daily_limit':PLUS_LIMIT,'pro_daily_limit':PRO_LONG_LIMIT,'currency':'RUB','demo':True,'models':{'free':[],'plus':['fast'],'pro':['fast','smart','smart_long']}}

    @app.get('/api/subscriptions/me')
    def my_subscription(include_purchases:bool=True,uid:str=Depends(current),s:Session=Depends(db)):
        with broker.lock:
            broker.cleanup();u=s.get(User,uid);day=broker.utc_day()
            return quota_info(s,u,day)|({'purchases':[purchase_info(p) for p in s.scalars(select(Purchase).where(Purchase.user_id==uid).order_by(Purchase.created_at.desc(),Purchase.id).limit(100))]} if include_purchases else {})

    @app.post('/api/subscriptions/checkout')
    def checkout(body:CheckoutBody,uid:str=Depends(current),s:Session=Depends(db)):
        with sqlite_lock:
            u=s.scalar(select(User).where(User.id==uid).with_for_update())
            if not u or not u.enabled or u.deletion_at or u.deleted_at: raise HTTPException(403,'Аккаунт недоступен')
            p=s.get(Purchase,str(body.id))
            if p:
                if p.user_id!=uid or p.plan!=body.plan or p.months!=body.months: raise HTTPException(409,'Заказ уже существует')
                return purchase_info(p)
            # Keep order history, including cancelled/expired orders.
            cutoff=(datetime.now(timezone.utc)-timedelta(minutes=30)).isoformat()
            if s.scalar(select(func.count()).select_from(Purchase).where(Purchase.user_id==uid,Purchase.confirmed_at==None,Purchase.cancelled_at==None,Purchase.created_at>=cutoff))>=10: raise HTTPException(429,'Слишком много открытых заказов. Повторите позже.')
            p=Purchase(id=str(body.id),user_id=uid,plan=body.plan,months=body.months,price_rub=PRICES[body.plan]*body.months,paid_rub=0,created_at=now());s.add(p);s.commit();return purchase_info(p)

    @app.get('/api/subscriptions/checkout/{id}')
    def checkout_view(id:UUID,uid:str=Depends(current),s:Session=Depends(db)):
        p=s.get(Purchase,str(id))
        if not p or p.user_id!=uid: raise HTTPException(404,'Заказ не найден')
        return purchase_info(p)

    def shift_queued_purchases(s,u,old_end,new_end):
        # Dates of paid waiting periods follow the extended Pro period.
        if not old_end or not new_end: return
        base=datetime.fromisoformat(new_end);months=0
        for p in s.scalars(select(Purchase).where(Purchase.user_id==u.id,Purchase.plan=='plus',Purchase.confirmed_at!=None,Purchase.starts_at>=old_end).order_by(Purchase.starts_at,Purchase.created_at,Purchase.id)):
            p.starts_at=add_months(base,months).isoformat();months+=p.months;p.expires_at=add_months(base,months).isoformat()

    @app.post('/api/subscriptions/confirm')
    def confirm_purchase(body:ConfirmPurchase,uid:str=Depends(current),s:Session=Depends(db)):
        with sqlite_lock:
            u=s.scalar(select(User).where(User.id==uid).with_for_update());p=s.get(Purchase,str(body.id))
            if not u or not u.enabled or u.deletion_at or u.deleted_at: raise HTTPException(403,'Аккаунт недоступен')
            if not p or p.user_id!=uid: raise HTTPException(404,'Заказ не найден')
            if not p.confirmed_at:
                t=datetime.now(timezone.utc)
                if purchase_status(p)!='pending': raise HTTPException(409,'Заказ отменён или срок оплаты истёк. Создайте новый.')
                normalize_subscription(u,t)
                active=effective_plan(u)
                if active=='pro' and p.plan=='plus':
                    base=datetime.fromisoformat(u.subscription_expires_at)
                    start=add_months(base,u.queued_plus_months)
                    u.queued_plus_months+=p.months
                    expiry=add_months(base,u.queued_plus_months).isoformat()
                else:
                    old_end=u.subscription_expires_at
                    start=datetime.fromisoformat(old_end) if active==p.plan else t
                    expiry=add_months(start,p.months).isoformat()
                    if active=='pro' and p.plan=='pro' and u.queued_plus_months:
                        shift_queued_purchases(s,u,old_end,expiry)
                    elif active!=p.plan:
                        u.queued_plus_months=0
                    u.subscription=p.plan;u.subscription_expires_at=expiry
                p.confirmed_at=t.isoformat();p.starts_at=start.isoformat();p.expires_at=expiry;p.paid_rub=0;p.receipt_number=receipt_number(p.id);s.commit()
            return {'purchase':purchase_info(p),'account':user_info(u,s,include_avatar=True)}

    @app.post('/api/subscriptions/cancel')
    def cancel_purchase(body:CancelPurchase,uid:str=Depends(current),s:Session=Depends(db)):
        with sqlite_lock:
            u=s.scalar(select(User).where(User.id==uid).with_for_update());p=s.get(Purchase,str(body.id))
            if not u or not u.enabled or u.deletion_at or u.deleted_at: raise HTTPException(403,'Аккаунт недоступен')
            if not p or p.user_id!=uid: raise HTTPException(404,'Заказ не найден')
            if p.confirmed_at: raise HTTPException(409,'Оплаченный заказ нельзя отменить')
            if not p.cancelled_at: p.cancelled_at=now();s.commit()
            return purchase_info(p)

    @app.post('/api/subscriptions/free')
    def switch_free(uid:str=Depends(current),s:Session=Depends(db)):
        with sqlite_lock:
            u=s.scalar(select(User).where(User.id==uid).with_for_update())
            if not u or not u.enabled or u.deletion_at or u.deleted_at: raise HTTPException(403,'Аккаунт недоступен')
            # No automatic renewal: FREE begins after all purchased periods.
            normalize_subscription(u,datetime.now(timezone.utc));s.commit()
            return user_info(u,s,include_avatar=True)

    @app.get('/api/admin/purchases')
    def admin_purchases(uid:str=Depends(admin),s:Session=Depends(db),offset:int=0):
        if offset<0: raise HTTPException(422,'Некорректное смещение')
        rows=s.execute(select(Purchase,User.email,User.display_name).join(User,User.id==Purchase.user_id).order_by(Purchase.created_at.desc(),Purchase.id).offset(offset).limit(101)).all()
        return {'purchases':[purchase_info(p)|{'email':email,'display_name':name} for p,email,name in rows[:100]],'next_offset':offset+100 if len(rows)>100 else None}

    def bridge_digest(name):
        with Session(engine) as s:
            a=s.get(BridgeAccount,name)
            return a.key_hash if a and a.enabled else ''

    from .llm import install, TERMINAL
    install(app,current,bridge_digest,plan_for,usage_total,record_delivery,utc_day,PLUS_LIMIT,PRO_LONG_LIMIT)
    broker=app.state.broker

    def bridge_info(a):
        w=broker.workers.get(a.username)
        return {'username':a.username,'enabled':a.enabled,'online':a.enabled and a.username in broker.live(),'models':w['models'] if w else {},'capacity':w['capacity'] if w else 0,'reports_usage':bool(w and w.get('reports_usage')),'active':len(broker.active(a.username)),'last_seen_seconds':round(time.monotonic()-w['seen']) if w else None}

    @app.get('/api/admin/bridges')
    def bridge_list(uid:str=Depends(admin),s:Session=Depends(db)):
        with broker.lock:
            broker.cleanup()
            return {'bridges':[bridge_info(a) for a in s.scalars(select(BridgeAccount).order_by(BridgeAccount.username))]}

    @app.post('/api/admin/bridges',status_code=201)
    def bridge_add(body:BridgeCreate,uid:str=Depends(admin),s:Session=Depends(db)):
        token=secrets.token_urlsafe(32)
        a=BridgeAccount(username=body.username,key_hash=hashlib.sha256(token.encode()).hexdigest(),enabled=True)
        with broker.lock:
            s.add(a)
            try:s.commit()
            except IntegrityError:s.rollback();raise HTTPException(409,'Имя моста уже существует')
            return {'bridge':bridge_info(a),'key':token}

    @app.post('/api/admin/bridges/{username}')
    def bridge_update(username:str,body:BridgeUpdate,uid:str=Depends(admin),s:Session=Depends(db)):
        with broker.lock:
            a=s.get(BridgeAccount,username)
            if not a: raise HTTPException(404,'Мост не найден')
            token=None
            if body.enabled is not None:a.enabled=body.enabled
            if body.rotate_key:token=secrets.token_urlsafe(32);a.key_hash=hashlib.sha256(token.encode()).hexdigest()
            s.commit()
            if not a.enabled or token:
                for j in broker.active(username):broker.finish(j,'failed','Ключ моста отозван или мост отключён')
                broker.workers.pop(username,None)
            return {'bridge':bridge_info(a),'key':token}

    return app


def factory():
    return create_app()
