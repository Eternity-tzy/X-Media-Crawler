"""Local rules for link-only posts, gambling ads and Chinese adult content."""

import re
import unicodedata
from urllib.parse import unquote, urlsplit


_URL = re.compile(r'https?://[^\s\u3400-\u9fff]+', re.I)
_VARIANTS = str.maketrans('約砲視頻無碼資網線門聯繫費黃圖賣號愛錄價單國產優內調學進電報頂頁鏈選圍賭場體樂贏錢',
                          '约炮视频无码资网线门联系费黄图卖号爱录价单国产优内调学进电报顶页链选围赌场体乐赢钱')
_EXPLICIT = re.compile(
    r'色情(?:片|视频|直播|网站|资源)|成人(?:片|视频|直播|网站|资源|影片)'
    r'|小黄片|黄网入口|黄色视频|av女优|国产无码|无码(?:视频|流出|自拍)'
    r'|性爱(?:视频|录像)|激情床戏|裸聊|裸照流出|约炮|同城约啪|一夜情交友'
    r'|口交视频|性交视频|肛交|颜射|内射视频|肉棒|自慰视频|淫荡|调教奴'
    r'|福利姬|卖淫服务|上门性爱|招嫖信息群|同城约妹|同城约爱'
)
_TOPIC = re.compile(
    r'同城可约|同城约会|外围女|嫩模|学生妹|私密视频|成人福利|福利视频|裸照|黄推|看片|吃瓜群'
)
_PROMOTION = re.compile(
    r'加微|加v|加我|加群|进群|私信|私聊|联系方式|电报群|加tg|看置顶|主页链接'
    r'|免费领取|在线选人|明码标价|包夜|全套服务|接单|约妹|可空降|上门服务'
)


_GAMBLING = re.compile(
    r'博彩平台|线上博彩|网上赌场|在线赌场|澳门赌场|澳门威尼斯人娱乐城|真人荷官'
    r'|真人百家乐|体育投注|体育博彩|网赌平台|送彩金|首存送|投注返利|棋牌赢钱'
)
_AD_HOST = re.compile(r'casino|sportsbook|porn|xvideos|xhamster|(?:^|\.)bet\d*(?:\.|$)')


def _compact(text: str) -> str:
    normalized = unicodedata.normalize('NFKC', text).lower().translate(_VARIANTS)
    # Strip links before joining words split by spaces, emoji or zero-width marks.
    return ''.join(c for c in _URL.sub('', normalized) if c.isalnum())


def _is_ad(text: str) -> bool:
    compact = _compact(text)
    return bool(_EXPLICIT.search(compact) or _GAMBLING.search(compact) or
                (_TOPIC.search(compact) and _PROMOTION.search(compact)))


def should_skip_tweet(tweet) -> bool:
    """Use X's supplied link metadata without requesting any linked site."""
    post = tweet.retweeted_tweet or tweet
    text = post.full_text or ''
    links = _URL.findall(text)
    # X also represents native photos/videos as t.co links in full_text.
    if links and not _compact(text) and not (post.media or tweet.media):
        return True
    if _is_ad(text) or _is_ad(post.thumbnail_title or ''):
        return True
    for entity in post.urls or []:
        if isinstance(entity, dict):
            links.extend(entity.get(key) for key in ('expanded_url', 'unwound_url') if entity.get(key))
    for link in links:
        try:
            parsed = urlsplit(link)
            host = parsed.hostname or ''
        except ValueError:
            continue
        if _AD_HOST.search(host) or _is_ad(unquote(parsed.path)):
            return True
    return False
