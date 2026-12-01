"""Resolve shared video posts and direct MP4 links."""
import re
from urllib.parse import urlencode, urlsplit

from . import network, platforms

SERVICES = {
    'douyin.com': ('/api/v1/douyin/app/v3/fetch_one_video_by_share_url', 'share_url'),
    'iesdouyin.com': ('/api/v1/douyin/app/v3/fetch_one_video_by_share_url', 'share_url'),
    'xiaohongshu.com': ('/api/v1/xiaohongshu/app_v2/get_video_note_detail', 'share_text'),
    'xhslink.com': ('/api/v1/xiaohongshu/app_v2/get_video_note_detail', 'share_text'),
    'tiktok.com': ('/api/v1/tiktok/app/v3/fetch_one_video_by_share_url', 'share_url'),
}


def source(text):
    if not isinstance(text, str) or len(text) > 3000:
        raise ValueError('请粘贴有效的分享链接或视频直链')
    match = re.search(r'https?://[^\s<>"，。；！）【】]+', text)
    if not match:
        raise ValueError('请粘贴分享链接或 HTTPS 视频直链')
    url = match.group().rstrip(').,')
    host = (urlsplit(url).hostname or '').lower()
    service = next((api for domain, api in SERVICES.items() if host == domain or host.endswith('.'+domain)), None)
    if service and url.startswith('http://'):
        url = 'https://' + url[7:]
    network.public_https_url(url)
    return url, service


def playable(node):
    if isinstance(node, list):
        nodes = node
    elif isinstance(node, dict):
        for key in ('play_addr','play_addr_h264','playAddr','play_url','master_url','masterUrl','origin_video_url',
                    'media_url','video_url','download_addr','backup_url'):
            item = node.get(key)
            if isinstance(item, dict):
                item = item.get('url_list') or item.get('urlList') or item.get('UrlList') or item.get('url')
            urls = item if isinstance(item, list) else [item]
            for url in urls:
                if isinstance(url, str) and url.startswith('https://'):
                    return url
        nodes = node.values()
    else:
        return None
    return next((found for value in nodes if (found := playable(value))), None)


def download(text):
    url, service = source(text)
    if service:
        cfg = platforms.require('share')
        path, field = service
        doc = platforms.invoke(cfg, path+'?'+urlencode({field:url}), role='share')
        if doc.get('code',200) not in (0,200,'200') or not (url := playable(doc)):
            raise ValueError('分享链接没有返回可读取的视频，请检查原片是否可用或上传 MP4')
    return network.download_media(url)
