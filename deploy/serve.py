"""拾知单进程部署入口。公开页面只提供静态资源，学习接口必须登录。"""
import asyncio
import hashlib
import json
import re
import secrets
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

import anyio
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from server.main import app as study_app, static

COOKIE = 'shizhi_session'
LIFETIME = 7 * 24 * 3600
MAX_SESSIONS = 32
MAX_FAILURES = 8
WINDOW = 60


@dataclass
class Session:
    expires: float
    closed: asyncio.Event = field(default_factory=asyncio.Event)


class WebAccess:
    def __init__(self, application, digest: bytes, index: str):
        if len(digest) != 32:
            raise RuntimeError('请设置网页访问密码')
        self.application = application
        self.digest = digest
        self.index = index
        self.sessions: dict[str, Session] = {}
        self.failures: dict[str, deque] = {}

    def revoke(self, token):
        session = self.sessions.pop(token, None)
        if session:
            session.closed.set()

    def active(self, token):
        session = self.sessions.get(token)
        if session and session.expires <= monotonic():
            self.revoke(token)
            return None
        return session

    async def login(self, request, old_token, cookie):
        if request.headers.get('content-type', '').split(';')[0].lower() != 'application/json':
            return JSONResponse({'detail': '请在登录页填写账号和密码。'}, 415)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 2048:
                return JSONResponse({'detail': '账号或密码过长。'}, 413)
            raw.extend(chunk)
        # Nginx 覆盖 X-Real-IP。隧道请求直接使用回环地址。
        addr = request.headers.get('x-real-ip') or (request.client.host if request.client else 'local')
        now = monotonic()
        if addr not in self.failures and len(self.failures) >= 1024:
            self.failures = {k: v for k, v in self.failures.items() if v[-1] > now - WINDOW}
            if len(self.failures) >= 1024:
                return JSONResponse({'detail': '请一分钟后再试。'}, 429)
        recent = self.failures.get(addr, deque())
        while recent and recent[0] <= now - WINDOW:
            recent.popleft()
        if len(recent) >= MAX_FAILURES:
            return JSONResponse({'detail': '尝试次数过多，请一分钟后再试。'}, 429,
                                headers={'Retry-After': str(WINDOW)})
        try:
            data = json.loads(raw)
            name, password = data['username'], data['password']
            if (not isinstance(name, str) or not isinstance(password, str)
                    or not 1 <= len(name) <= 128 or ':' in name or not 1 <= len(password) <= 512):
                raise ValueError
            # 沿用部署时随机生成的 192 位口令及其摘要。
            pair = (name + ':' + password).encode('utf-8')
        except (KeyError, TypeError, ValueError, RecursionError):
            return JSONResponse({'detail': '请检查账号和密码的格式。'}, 400)
        if not secrets.compare_digest(hashlib.sha256(pair).digest(), self.digest):
            recent.append(now)
            self.failures[addr] = recent
            return JSONResponse({'detail': '账号或密码不正确，请重新输入。'}, 401)
        self.failures.pop(addr, None)
        self.revoke(old_token)
        while len(self.sessions) >= MAX_SESSIONS:
            self.revoke(next(iter(self.sessions)))
        token = secrets.token_urlsafe(32)
        self.sessions[token] = Session(now + LIFETIME)
        response = JSONResponse({'authenticated': True})
        response.set_cookie(COOKIE, token, max_age=LIFETIME, **cookie)
        return response

    async def events(self, scope, receive, send, session):
        # 结束已经打开的事件流，让其他标签页也能及时回到登录页。
        async with anyio.create_task_group() as group:
            async def watch():
                with anyio.move_on_after(max(0, session.expires - monotonic())):
                    await session.closed.wait()
                group.cancel_scope.cancel()

            group.start_soon(watch)
            await self.application(scope, receive, send)
            group.cancel_scope.cancel()

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'websocket':
            return await send({'type': 'websocket.close', 'code': 1008})
        if scope['type'] != 'http':
            return await self.application(scope, receive, send)

        request = Request(scope, receive)
        path, method = scope['path'], request.method
        headers = request.headers
        scheme = headers.get('x-forwarded-proto', scope.get('scheme', 'http'))
        secure = scheme == 'https'
        cookie = dict(httponly=True, samesite='lax', secure=secure,
                      path='/shizhi/' if secure else '/')
        token = request.cookies.get(COOKIE, '')
        session = self.active(token)
        started = finished = False

        async def secure_send(message):
            nonlocal started, finished
            if message['type'] == 'http.response.start':
                started = True
                extra = [(b'x-frame-options', b'DENY'), (b'x-content-type-options', b'nosniff'),
                         (b'referrer-policy', b'no-referrer')]
                if not path.startswith('/assets/'):
                    message['headers'] = [(k, v) for k, v in message['headers'] if k != b'cache-control']
                    extra.append((b'cache-control', b'no-store'))
                message['headers'] = [*message['headers'], *extra]
            elif message['type'] == 'http.response.body':
                finished = not message.get('more_body', False)
            await send(message)

        origin = headers.get('origin')
        expected = scheme + '://' + headers.get('host', '')
        if (method not in ('GET', 'HEAD', 'OPTIONS') and (
            (origin and origin.lower() != expected.lower())
            or headers.get('sec-fetch-site') == 'cross-site'
        )):
            response = JSONResponse({'detail': '请从拾知页面提交。'}, 403)
        elif method in ('GET', 'HEAD') and path in ('/', '/index.html'):
            mode = 'active' if session else 'guest'
            page = self.index.replace('<head>', '<head><meta name="shizhi-session" content="' + mode + '">', 1)
            if not session:
                page = page.replace('拾知 · 学习空间', '登录 · 拾知')
            response = HTMLResponse(page)
        elif method in ('GET', 'HEAD') and (
            path in ('/leaf.svg', '/study.svg') or re.fullmatch(r'/assets/[\w.-]+\.(js|css|svg|woff2?)', path)
        ):
            return await self.application(scope, receive, secure_send)
        elif path == '/api/auth/login' and method == 'POST':
            response = await self.login(request, token, cookie)
        elif path == '/api/auth/logout' and method == 'POST':
            self.revoke(token)
            response = JSONResponse({'authenticated': False})
            response.delete_cookie(COOKIE, **cookie)
        elif path == '/api/auth/session' and method == 'GET':
            response = JSONResponse({'authenticated': bool(session)})
        elif not session:
            response = JSONResponse({'detail': '请重新登录后继续。'}, 401)
        elif method == 'GET' and (path == '/api/events' or re.fullmatch(r'/api/chats/\d+/runs/\d+/events', path)):
            await self.events(scope, receive, secure_send, session)
            if started and not finished and (session.closed.is_set() or session.expires <= monotonic()):
                await send({'type': 'http.response.body', 'body': b''})
            return
        else:
            return await self.application(scope, receive, secure_send)
        await response(scope, receive, secure_send)


app = WebAccess(study_app, bytes.fromhex(Path('/run/web.sha256').read_text('ascii').strip()),
                (static / 'index.html').read_text('utf-8'))
