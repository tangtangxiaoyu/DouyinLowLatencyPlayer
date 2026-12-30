"""Public Douyin room-page parser. No embedded cookies or signature generation."""
from __future__ import annotations

import html
import json
import re
import uuid
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

import requests

USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
              'AppleWebKit/537.36 (KHTML, like Gecko) '
              'Chrome/131.0.0.0 Safari/537.36')
REFERER = 'https://live.douyin.com/'

class ResolveError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

@dataclass(frozen=True)
class Target:
    kind: str
    value: str

@dataclass(frozen=True)
class Room:
    room_id: str
    title: str
    author: str
    stream_url: str
    quality: str = ''

def normalize_input(value: str, direct: bool = False) -> Target:
    value = value.strip()
    if not value:
        raise ResolveError('empty', '请先输入直播间 ID 或直播间链接。')
    if direct:
        try:
            p = urlsplit(value)
        except ValueError as error:
            raise ResolveError('input', '流地址格式不正确，请重新复制完整 URL。') from error
        if p.scheme.lower() not in ('http', 'https', 'rtmp', 'rtmps', 'rtsp') or not p.hostname:
            raise ResolveError('input', '流地址需要以 http://、https://、rtmp:// 或 rtsp:// 开头。')
        if p.username or p.password or any(ord(c) in (10, 13) for c in value):
            raise ResolveError('input', '流地址不能包含账号密码或换行。')
        return Target('stream', value)
    if re.fullmatch(r'[0-9]{1,24}', value):
        return Target('room', value)
    # Also accept a pasted share message containing a complete live URL.
    m = re.search(r'https?://[^\s<>"，。]+', value)
    if m:
        try:
            p = urlsplit(m.group(0))
        except ValueError as error:
            raise ResolveError('input', '直播间链接格式不正确，请重新复制完整 URL。') from error
        if p.hostname in ('live.douyin.com', 'www.live.douyin.com'):
            rid = p.path.strip('/').split('/')[0]
            if re.fullmatch(r'[0-9]{1,24}', rid):
                return Target('room', rid)
        if p.hostname == 'v.douyin.com':
            return Target('short', m.group(0))
    raise ResolveError('input', '请输入数字直播间 ID，或 live.douyin.com 的完整直播间链接。流地址请切换到“手动流地址”。')

class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.inside = False
        self.parts = []
        self.current = []
    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self.inside = True
            self.current = []
    def handle_data(self, data):
        if self.inside:
            self.current.append(data)
    def handle_endtag(self, tag):
        if tag == 'script' and self.inside:
            self.parts.append(''.join(self.current))
            self.inside = False

def page_objects(page: str):
    """Read JSON scripts and joined React flight chunks (including split records)."""
    parser = _Scripts()
    parser.feed(page)
    decoder = json.JSONDecoder()
    chunks = []
    for script in parser.parts:
        stripped = script.strip()
        if stripped.startswith(('{', '[', '%7B', '%7b')):
            try:
                yield json.loads(unquote(stripped))
            except ValueError:
                pass
        if '__pace_f' in script or '__next_f' in script:
            for match in re.finditer(r'\.push\(', script):
                try:
                    args, _ = decoder.raw_decode(script, match.end())
                    if isinstance(args, list) and len(args) > 1 and isinstance(args[1], str):
                        chunks.append(args[1])
                except ValueError:
                    pass
    # Newer pages also emit length-prefixed text records without a trailing
    # newline. Try complete individual chunks before the joined legacy records.
    for record in chunks + ''.join(chunks).splitlines():
        _, sep, body = record.partition(':')
        if sep and body.startswith(('[', '{')):
            try:
                yield json.loads(body)
            except ValueError:
                pass

def walk_objects(value, depth=0):
    if depth > 32:
        return
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from walk_objects(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from walk_objects(item, depth + 1)
    elif isinstance(value, str) and value.startswith(('{', '[')):
        try:
            yield from walk_objects(json.loads(value), depth + 1)
        except ValueError:
            pass

def _stream_options(room: dict):
    stream = room.get('stream_url') or {}
    if not isinstance(stream, dict):
        return []
    options = []
    for key, url in (stream.get('flv_pull_url') or {}).items():
        if isinstance(url, str) and url.startswith(('http://', 'https://')) and 'only_audio=1' not in url:
            options.append((key, html.unescape(url)))
    if not options:
        # Alternate SDK schema: the public page may store another JSON string.
        sdk = stream.get('live_core_sdk_data') or {}
        raw = (sdk.get('pull_data') or {}).get('stream_data', '{}')
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
            for key, info in (data.get('data') or {}).items():
                main = info.get('main') or {}
                url = main.get('flv') or main.get('hls')
                if isinstance(url, str) and url.startswith(('http://', 'https://')):
                    options.append((key, html.unescape(url)))
        except (ValueError, AttributeError, TypeError):
            pass
    if not options:
        for key in ('hls_pull_url_map',):
            for quality, url in (stream.get(key) or {}).items():
                if isinstance(url, str) and url.startswith(('http://', 'https://')):
                    options.append((quality, html.unescape(url)))
        url = stream.get('hls_pull_url')
        if not options and isinstance(url, str) and url.startswith(('http://', 'https://')):
            options.append(('HLS', html.unescape(url)))
    # Prefer H.264 HD as a practical bandwidth/decoding compromise.
    ranks = {'hd1': 0, 'HD1': 0, 'hd': 0, 'sd2': 1, 'SD2': 1, 'sd': 1,
             'origin': 2, 'FULL_HD1': 2, 'full_hd1': 2, 'uhd': 3, 'sd1': 4, 'SD1': 4}
    return sorted(options, key=lambda item: ranks.get(item[0], 5))

def extract_room(objects, rid: str) -> Room:
    offline = False
    for obj in objects:
        for node in walk_objects(obj):
            # A room must be identified by its own metadata, not a nested owner status.
            if 'stream_url' not in node and not ('status' in node and ('id_str' in node or 'title' in node)):
                continue
            status = node.get('status')
            options = _stream_options(node)
            if status is not None and str(status) != '2':
                if 'title' in node or 'stream_url' in node:
                    offline = True
                continue
            if options:
                quality, url = options[0]
                owner = node.get('owner') or node.get('anchor') or {}
                return Room(rid, str(node.get('title') or '抖音直播'),
                            str(owner.get('nickname') or ''), url, quality)
    if offline:
        raise ResolveError('offline', '该直播间当前未开播或直播已结束。开播后可点击重试。')
    raise ResolveError('schema', '未能从公开页面取得视频流。直播间可能不存在、需要登录，或平台页面已变化。请核对 ID，也可用手动流地址排查。')

def parse_page(page: str, rid: str) -> Room:
    return extract_room(page_objects(page), rid)

def resolve(target: Target) -> Room:
    if target.kind == 'stream':
        return Room('', '手动视频流', '', target.value, '直连')
    with requests.Session() as session:
        session.headers.update({'User-Agent': USER_AGENT, 'Referer': REFERER})
        # A fresh anonymous page session, never a copied login cookie.
        session.cookies.set('__ac_nonce', uuid.uuid4().hex[:21], domain='.douyin.com')
        rid = target.value
        try:
            if target.kind == 'short':
                response = session.get(target.value, timeout=(5, 10), allow_redirects=True)
                response.raise_for_status()
                expanded = normalize_input(response.url)
                if expanded.kind != 'room':
                    raise ResolveError('input', '该分享链接未跳转到直播间，请复制浏览器中的完整直播间地址。')
                rid = expanded.value
            response = session.get(REFERER + rid, timeout=(5, 12))
            response.raise_for_status()
            response.encoding = 'utf-8'
            try:
                return parse_page(response.text, rid)
            except ResolveError as error:
                if error.code == 'offline':
                    raise
                page_error = error
            # Public web endpoint fallback, no generated platform signatures.
            response = session.get(REFERER + 'webcast/room/web/enter/', params={
                'aid': '6383', 'app_name': 'douyin_web', 'live_id': '1',
                'device_platform': 'web', 'language': 'zh-CN',
                'enter_from': 'web_live', 'cookie_enabled': 'true', 'web_rid': rid,
            }, timeout=(5, 10))
            if response.ok and response.content:
                try:
                    return extract_room([response.json()], rid)
                except ResolveError as error:
                    if error.code == 'offline':
                        raise
                except ValueError:
                    pass
            raise page_error
        except requests.exceptions.Timeout as error:
            raise ResolveError('network', '请求直播间超时，请检查网络后重试。') from error
        except requests.exceptions.RequestException as error:
            raise ResolveError('network', '无法连接直播平台，请检查网络、代理设置或稍后重试。') from error
