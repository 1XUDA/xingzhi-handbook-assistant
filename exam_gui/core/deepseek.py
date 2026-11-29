# -*- coding: utf-8 -*-
"""DeepSeek / OpenAI 兼容客户端（纯标准库，不引 SDK）。

三件事：
1. 流式对话（SSE 解析），给思考流逐 token 用
2. 拉 /models 自动识别可用模型
3. 把网络异常翻成能看懂的短句（URLError 只给类名等于没说）

网络策略：**显式忽略一切代理**（系统代理、http_proxy/https_proxy 环境变量都不走），
直连 base_url。ProxyHandler({}) 会把 urllib 的代理发现彻底关掉。

URL 安全：只允许 https + 白名单域名，禁 IP 字面量与非 443 端口，禁跟随重定向。
"""
import ipaddress
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request


class AIError(RuntimeError):
    pass


class AIAuthError(AIError):
    pass


class AIRateLimit(AIError):
    pass


class AIUnavailable(AIError):
    pass


class AIEmptyResponse(AIUnavailable):
    """接口结束但没有最终答案，不能用思考内容代替答案。"""
    pass


DEFAULT_HOSTS = ('api.deepseek.com',)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向：白名单域名 302 到别处也要拦住。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise AIError('拒绝跟随重定向：%s' % newurl)


def build_opener():
    """直连 opener：ProxyHandler({}) 显式关闭代理发现。"""
    return urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))


_OPENER = build_opener()


def validate_base_url(base_url, allowed_hosts=None):
    """只放行 https + 白名单域名，禁止 IP 字面量、环回与链路本地地址。

    不做通用 DNS 私网判定：Clash fake-ip 会把 api.deepseek.com 解析到
    198.18.0.20，按解析结果拦私网会把正常请求全部误杀。这里只拦三类明确的
    本机/内网指向：localhost 名称、环回地址、链路本地/未指定地址。
    白名单之外的域名一律拒绝，这才是防 SSRF 的主闸门。
    """
    url = (base_url or '').strip().rstrip('/')
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https':
        raise ValueError('DeepSeek 仅允许 HTTPS')
    host = (parsed.hostname or '').lower()
    if host not in DEFAULT_HOSTS:
        raise ValueError('DeepSeek 仅允许 api.deepseek.com')
    if parsed.port not in (None, 443) or parsed.username or parsed.password:
        raise ValueError('DeepSeek 仅允许官方 HTTPS 端口')
    if parsed.path not in ('', '/v1') or parsed.query or parsed.fragment:
        raise ValueError('DeepSeek 服务路径必须是根路径或 /v1')
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # 域名：解析一次，拒绝环回/链路本地/未指定（198.18.x 等 fake-ip 不拦）
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror:
            infos = []
        for info in infos:
            try:
                addr = ipaddress.ip_address(info[4][0])
            except ValueError:
                continue
            if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
                raise ValueError('base_url 解析到本机/链路本地地址，拒绝：%s' % info[4][0])
    else:
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            raise ValueError('base_url 不允许指向本机/链路本地：%s' % host)
        if ip.is_private or ip.is_reserved:
            raise ValueError('base_url 不允许用内网 IP 字面量：%s' % host)
    return url


def explain_network_error(exc):
    """把 URLError 的 reason 翻译成能看懂的短句。"""
    reason = getattr(exc, 'reason', exc)
    text = str(reason)
    if isinstance(reason, socket.gaierror):
        return '域名解析失败（DNS 不通或域名写错）：%s' % text
    if isinstance(reason, ConnectionRefusedError):
        return '连接被拒绝（端口/服务未监听）：%s' % text
    low = text.lower()
    if isinstance(reason, (TimeoutError, socket.timeout)) or 'timed out' in low:
        return '连接超时（网络不通）：%s' % text
    if 'certificate' in low or 'ssl' in low:
        return 'TLS 证书校验失败：%s' % text
    if 'getaddrinfo' in low:
        return '域名解析失败：%s' % text
    if 'connection reset' in low:
        return '连接被重置（可能被中间设备拦截）：%s' % text
    return text or exc.__class__.__name__


class DeepSeek:
    def __init__(self, cfg):
        cfg = cfg or {}
        hosts = cfg.get('allowed_hosts') or list(DEFAULT_HOSTS)
        self.allowed_hosts = [str(h).strip().lower() for h in hosts if str(h).strip()]
        self.api_key = cfg.get('api_key') or ''
        self.base_url = validate_base_url(
            cfg.get('base_url') or 'https://api.deepseek.com', self.allowed_hosts)
        self.model = cfg.get('model') or 'deepseek-chat'
        self.temperature = float(cfg.get('temperature') or 0.0)
        self.timeout = float(cfg.get('timeout_s') or 40)
        self.retries = int(cfg.get('retries') or 3)
        self.backoff = list(cfg.get('backoff_s') or [1, 3, 9])
        self.max_tokens = int(cfg.get('max_tokens') or 800)
        self.opener = _OPENER

    def ready(self):
        return bool(self.api_key)

    # ---- 模型列表 ------------------------------------------------------
    def list_models(self, timeout=15):
        """GET /models → ['deepseek-chat', ...]。兼容 {data:[{id}]} / {models:[...]} / 裸数组。"""
        if not self.api_key:
            raise AIAuthError('未配置 API key')
        url = validate_base_url(self.base_url, self.allowed_hosts) + '/models'
        req = urllib.request.Request(url, headers={
            'Authorization': 'Bearer ' + self.api_key,
            'Accept': 'application/json'})
        try:
            with self.opener.open(req, timeout=timeout) as r:
                raw = r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            body = ''
            try:
                body = e.read().decode('utf-8', 'replace')[:160]
            except Exception:                  # noqa: BLE001
                pass
            if e.code in (401, 402, 403):
                raise AIAuthError('HTTP %d %s' % (e.code, body)) from e
            raise AIError('HTTP %d %s' % (e.code, body)) from e
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
            raise AIUnavailable(explain_network_error(e)) from e

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise AIError('返回不是 JSON：%s' % raw[:120]) from e

        items = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get('data') or data.get('models') or []
        ids = []
        for m in items:
            mid = m.get('id') if isinstance(m, dict) else (m if isinstance(m, str) else None)
            if mid and mid not in ids:
                ids.append(mid)
        return ids

    # ---- 主入口 --------------------------------------------------------
    def stream_chat(self, messages, on_token=None, cancel=None, on_status=None):
        """流式对话，返回完整文本。on_token(str) 每收到一段就回调。"""
        if not self.api_key:
            raise AIAuthError('未配置 API key')
        payload = {
            'model': self.model,
            'messages': messages,
            'stream': True,
            'temperature': self.temperature,
            'max_tokens': self.max_tokens,
        }

        last = None
        switched = False
        for attempt in range(self.retries):
            if cancel is not None and cancel():
                raise AIUnavailable('已取消')
            try:
                return self._once(json.dumps(payload).encode('utf-8'), on_token, cancel)
            except AIAuthError:
                raise
            except AIEmptyResponse as e:
                last = e
                # 官方 flash / v4-pro 默认可能只返回思考内容；保留首次原模式，
                # 无最终答案时再试非思考模式，不能将思考内容当作答案。
                if not switched and self.model in ('deepseek-flash', 'deepseek-v4-pro'):
                    switched = True
                    payload['thinking'] = {'type': 'disabled'}
                    if on_status is not None:
                        on_status('AI 没有返回最终答案，正在切换非思考模式重试')
                    if cancel is not None and cancel():
                        raise AIUnavailable('已取消')
                    try:
                        return self._once(json.dumps(payload).encode('utf-8'), on_token, cancel)
                    except AIAuthError:
                        raise
                    except (AIRateLimit, AIUnavailable) as retry_error:
                        last = retry_error
                if attempt == self.retries - 1:
                    break
                wait = self.backoff[min(attempt, len(self.backoff) - 1)]
                time.sleep(wait)
            except (AIRateLimit, AIUnavailable) as e:
                last = e
                if attempt == self.retries - 1:
                    break
                wait = self.backoff[min(attempt, len(self.backoff) - 1)]
                time.sleep(wait)
        raise last or AIUnavailable('调用失败')

    def _once(self, body, on_token, cancel):
        url = validate_base_url(self.base_url, self.allowed_hosts) + '/chat/completions'
        req = urllib.request.Request(
            url, data=body,
            headers={'Authorization': 'Bearer ' + self.api_key,
                     'Content-Type': 'application/json',
                     'Accept': 'text/event-stream'},
            method='POST')
        try:
            resp = self.opener.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            code = e.code
            detail = ''
            try:
                detail = e.read().decode('utf-8', 'replace')[:200]
            except Exception:                  # noqa: BLE001
                pass
            if code in (401, 402, 403):
                raise AIAuthError('%d %s' % (code, detail)) from e
            if code == 429 or code >= 500:
                raise AIRateLimit('%d %s' % (code, detail)) from e
            raise AIError('%d %s' % (code, detail)) from e
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
            raise AIUnavailable(explain_network_error(e)) from e

        parts = []
        reasoning_seen = False
        finish_reason = None
        try:
            for raw in resp:
                if cancel is not None and cancel():
                    raise AIUnavailable('已取消')
                line = raw.decode('utf-8', 'replace').strip()
                if not line or not line.startswith('data:'):
                    continue
                data = line[5:].strip()
                if data == '[DONE]':
                    break
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = obj.get('choices') or []
                if not choices:
                    continue
                finish_reason = choices[0].get('finish_reason') or finish_reason
                delta = choices[0].get('delta') or {}
                reasoning_seen = reasoning_seen or bool(delta.get('reasoning_content'))
                piece = delta.get('content')
                if not piece:
                    continue
                parts.append(piece)
                if on_token is not None:
                    on_token(piece)
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
            raise AIUnavailable(explain_network_error(e)) from e
        finally:
            try:
                resp.close()
            except Exception:                  # noqa: BLE001
                pass
        text = ''.join(parts)
        if not text:
            detail = '，仅收到思考内容' if reasoning_seen else ''
            if finish_reason == 'length':
                detail += '，达到输出长度上限'
            raise AIEmptyResponse('空响应%s' % detail)
        return text

    # ---- 探活 ----------------------------------------------------------
    def probe(self, timeout=12):
        """轻量探活：/models 要鉴权，能区分 key 失效和网络不通。"""
        if not self.api_key:
            return False, '未配置 API key'
        try:
            url = validate_base_url(self.base_url, self.allowed_hosts) + '/models'
            req = urllib.request.Request(url, headers={
                'Authorization': 'Bearer ' + self.api_key})
            with self.opener.open(req, timeout=timeout) as r:
                r.read(64)
            return True, self.model
        except urllib.error.HTTPError as e:
            if e.code in (401, 402, 403):
                return False, 'HTTP %d（key 无效或欠费）' % e.code
            if e.code == 404:
                return False, 'HTTP 404（base_url 路径不对，检查是否要带 /v1）'
            return False, 'HTTP %d' % e.code
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError) as e:
            return False, explain_network_error(e)
        except Exception as e:                 # noqa: BLE001
            return False, str(e) or e.__class__.__name__
