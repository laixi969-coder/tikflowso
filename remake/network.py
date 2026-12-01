"""Bounded HTTP access for model catalogs, inference and reference media."""
import http.client
import ipaddress
import json
import os
import base64
import socket
import time
import urllib.parse
import urllib.request

from . import public_dns

LOCAL = {"localhost", "127.0.0.1", "::1"}


class NoCredentialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("外部服务返回重定向，请配置最终 HTTPS 地址")


def public_https_url(url):
    if not isinstance(url, str) or any(ord(ch) < 33 for ch in url):
        raise ValueError("外部服务地址无效")
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").rstrip(".").lower()
    if (parsed.scheme != "https" or not host or parsed.username is not None
            or parsed.password is not None or parsed.fragment
            or host == "localhost" or host.endswith(".localhost")):
        raise ValueError("外部服务必须使用公开的 HTTPS 地址")
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError("外部服务端口无效")
    if _is_ip(host) and not ipaddress.ip_address(host).is_global:
        raise ValueError("外部服务地址不能指向内网")


def public_connection(address, timeout=60, source_address=None, **kwargs):
    """Resolve once, validate every answer, then connect to the exact approved IP.

    Validating DNS then passing a hostname to create_connection would resolve it
    again and permit DNS rebinding. TLS still checks the original hostname.
    """
    host, port = address
    deadline = time.monotonic() + timeout
    addresses = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    if addresses and not _is_ip(host) and all(public_dns.synthetic(item[4][0]) for item in addresses):
        addresses=public_dns.public_answers(host,port,max(.1,deadline-time.monotonic()))
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global or ipaddress.ip_address(item[4][0]).is_multicast
                            or public_dns.synthetic(item[4][0]) for item in addresses):
        raise ValueError("外部服务地址解析到了内网或保留地址")
    error = None
    for family, kind, proto, _, target in addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("外部服务连接超时")
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(remaining)
            if source_address:
                sock.bind(source_address)
            sock.connect(target)
            return sock
        except OSError as exc:
            error = exc
            sock.close()
    raise error or OSError("外部服务连接失败")


class PublicHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        if self._tunnel_host:
            raise ValueError("外部服务不支持代理隧道")
        self._create_connection = public_connection
        super().connect()


class PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        public_https_url(req.full_url)
        options={'context':self._context}
        if hasattr(self,'_check_hostname'):options['check_hostname']=self._check_hostname
        return self.do_open(PublicHTTPSConnection, req, **options)


def public_opener(redirect):
    # Environment proxies would bypass the validated destination connection.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), PublicHTTPSHandler(), redirect)


def read_bounded(response, limit, timeout):
    deadline = time.monotonic() + timeout
    chunks, size = [], 0
    while size <= limit:
        if time.monotonic() >= deadline:
            raise TimeoutError("外部服务响应超时")
        read = getattr(response, "read1", response.read)
        chunk = read(min(65536, limit + 1 - size))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        size += len(chunk)
    raise ValueError("外部服务响应超过大小上限")


class HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """媒体 CDN 常用重定向；只允许跳转到 HTTPS，且请求不带任何凭证。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_https_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _is_ip(host):
    import ipaddress

    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def multipart(fields, file_field, filename, blob, mime):
    boundary = "----tikflowso" + base64.b16encode(os.urandom(8)).decode()
    parts = []
    for k, v in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
            f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n'
        ).encode()
        + blob
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), "multipart/form-data; boundary=" + boundary



def endpoint_ok(url, local=False):
    parsed = urllib.parse.urlsplit(url)
    if (local and parsed.hostname in LOCAL and parsed.scheme in ('http', 'https')
            and parsed.username is None and parsed.password is None and not parsed.fragment
            and not any(ord(ch) <= 32 for ch in url)):
        return
    public_https_url(url)


def fetch(url, *, key='', body=None, content_type='application/json', timeout=40,
          limit=12*1024*1024, local=False, media=False):
    endpoint_ok(url, local)
    headers = {'User-Agent': 'tikflowso/1.0', 'Content-Type': content_type}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    req = urllib.request.Request(url, data=body, headers=headers)
    if local and urllib.parse.urlsplit(url).hostname in LOCAL:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoCredentialRedirect())
    else:
        opener = public_opener(HttpsOnlyRedirect() if media and not key else NoCredentialRedirect())
    with opener.open(req, timeout=timeout) as response:
        return read_bounded(response, limit, timeout)


def request_json(url, key='', payload=None, timeout=40, *, local=False):
    body = json.dumps(payload).encode() if payload is not None else None
    return json.loads(fetch(url, key=key, body=body, timeout=timeout, local=local))


def download_media(url, timeout=90, limit=25*1024*1024, *, provider=None):
    local = bool(provider and provider.get('local') and
                 urllib.parse.urlsplit(url)[:2] == urllib.parse.urlsplit(provider['base'])[:2])
    return fetch(url, media=True, local=local, limit=limit, timeout=timeout)
