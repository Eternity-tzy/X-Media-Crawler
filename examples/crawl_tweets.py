"""Search X posts by keyword and save their metadata and media."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import math
import shutil
import subprocess
import sys
import time
import warnings
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile
from urllib.parse import parse_qs, urlsplit

import httpx

from twikit import Client, Forbidden, TooManyRequests, Tweet, TwitterException, Unauthorized
from twikit.media import AnimatedGif, Photo, Video

DEFAULT_INTERVAL = 30


@contextmanager
def atomic_output(destination: Path) -> Iterator[Path]:
    with NamedTemporaryFile(dir=destination.parent, suffix='.part', delete=False) as handle:
        temporary = Path(handle.name)
    try:
        yield temporary
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


async def download_file(
    http: httpx.AsyncClient, url: str, destination: Path, mime_prefix: str
) -> None:
    with atomic_output(destination) as temporary:
        async with http.stream('GET', url) as response:
            response.raise_for_status()
            content_type = response.headers.get('content-type', '').split(';', 1)[0].lower()
            if content_type not in ('', 'application/octet-stream') and not content_type.startswith(mime_prefix):
                raise ValueError(f'Unexpected media content type: {content_type}')
            with temporary.open('wb') as handle:
                async for chunk in response.aiter_bytes():
                    handle.write(chunk)
        if not temporary.stat().st_size:
            raise ValueError('The media response was empty.')


async def download_playlist(url: str, destination: Path) -> None:
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise ValueError('Install FFmpeg and add it to PATH to download HLS video.')
    with atomic_output(destination) as temporary, TemporaryFile() as stderr:
        command = [
            ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
            '-rw_timeout', '30000000', '-i', url, '-c', 'copy', '-f', 'mp4', str(temporary),
        ]
        # Twikit uses a selector loop on Windows, which does not support asyncio subprocesses.
        with subprocess.Popen(command, stderr=stderr) as process:
            try:
                while process.poll() is None:
                    await asyncio.sleep(0.2)
            finally:
                if process.returncode is None:
                    process.kill()
        if process.returncode:
            stderr.seek(0)
            message = stderr.read().decode(errors='replace').strip()
            raise ValueError(message or 'FFmpeg download failed.')
        if not temporary.stat().st_size:
            raise ValueError('FFmpeg produced an empty file.')


def video_source(media: Video | AnimatedGif) -> tuple[str, bool]:
    mp4 = max(
        (
            stream for stream in media.streams
            if stream.url and (
                stream.content_type == 'video/mp4' or urlsplit(stream.url).path.lower().endswith('.mp4')
            )
        ),
        key=lambda stream: stream.bitrate or 0,
        default=None,
    )
    if mp4:
        return mp4.url, False
    for variant in (media.video_info or {}).get('variants') or []:
        url = variant.get('url')
        content_type = variant.get('content_type') or variant.get('content-type') or ''
        if url and (urlsplit(url).path.lower().endswith('.m3u8') or 'mpegurl' in content_type.lower()):
            return url, True
    raise ValueError('This post has no downloadable MP4 or HLS video variant.')


async def save_media(
    http: httpx.AsyncClient, media: Photo | Video | AnimatedGif, directory: Path, index: int
) -> dict:
    record = {'id': media.id, 'type': media.type}
    try:
        if isinstance(media, Photo):
            url = media.media_url
            if not url:
                raise ValueError('This post has no image URL.')
            parsed = urlsplit(url)
            extension = parse_qs(parsed.query).get('format', [Path(parsed.path).suffix[1:]])[0].lower()
            if extension not in {'jpg', 'jpeg', 'png', 'webp', 'gif', 'avif'}:
                extension = 'jpg'
            is_playlist = False
            mime_prefix = 'image/'
        else:
            url, is_playlist = video_source(media)
            extension = 'mp4'
            mime_prefix = 'video/'

        record['url'] = url
        media_id = media.id
        stem = media_id if media_id and media_id.isascii() and media_id.isdecimal() else f'{index:02d}'
        destination = directory / f'{stem}.{extension}'
        if not destination.is_file() or not destination.stat().st_size:
            if is_playlist:
                await download_playlist(url, destination)
            else:
                await download_file(http, url, destination, mime_prefix)
        record['file'] = destination.name
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as error:
        record['error'] = str(error)
        print(f'Post {directory.name}, media {index}: {error}', file=sys.stderr)
    return record


async def save_tweet(
    http: httpx.AsyncClient, tweet: Tweet, output: Path, *, media_only: bool = False
) -> dict | None:
    attachments = tweet.media
    if not attachments and (original := tweet.retweeted_tweet):
        attachments = original.media
    if media_only and not attachments:
        return None

    directory = output / tweet.id
    directory.mkdir(parents=True, exist_ok=True)
    media = [
        await save_media(http, item, directory, index)
        for index, item in enumerate(attachments, start=1)
    ]
    data = {
        'id': tweet.id,
        'url': f'https://x.com/i/web/status/{tweet.id}',
        'author': tweet.user.screen_name,
        'created_at': tweet.created_at_datetime.isoformat(),
        'media': media,
    }
    if not media_only:
        data['text'] = tweet.full_text
    filename = 'media.json' if media_only else 'tweet.json'
    with atomic_output(directory / filename) as temporary:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return data


class SearchPacer:
    """Share search timing between pages and consecutive runs using the same cookie file."""

    def __init__(self, cookies: Path, interval: int, on_status: Callable[[str], None] | None):
        self.path = cookies.with_name(f'.{cookies.name}.search.json')
        self.interval = interval
        self.on_status = on_status
        self.last = self.reset = 0.0
        try:
            state = json.loads(self.path.read_text(encoding='utf-8'))
            last, reset = float(state['last']), float(state['reset'])
            if math.isfinite(last) and math.isfinite(reset):
                self.last, self.reset = last, reset
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            pass

    def save(self):
        try:
            with atomic_output(self.path) as tmp:
                tmp.write_text(json.dumps(dict(last=self.last, reset=self.reset)), encoding='utf-8')
        except OSError:
            warnings.warn('Could not persist search timing across runs.')

    async def request(self, fetch):
        deadline = max(self.last + self.interval, self.reset)
        while (remaining := deadline - time.time()) > 0:
            if self.on_status:
                reason = 'X 限流冷却' if self.reset > time.time() else '搜索间隔'
                self.on_status(f'{reason} · {math.ceil(remaining)} 秒后继续搜索')
            else:
                print(f'Waiting {math.ceil(remaining)} seconds before searching.', flush=True)
            await asyncio.sleep(min(1, remaining) if self.on_status else remaining)
        if self.on_status:
            self.on_status('正在搜索 X…')
        self.last = time.time()
        self.save()
        try:
            return await fetch()
        except TooManyRequests as error:
            retry = rate_limit_retry_at(error)
            self.reset = retry.timestamp() if retry else time.time() + 900
            self.save()
            raise


async def crawl(
    client: Client, http: httpx.AsyncClient, args: argparse.Namespace,
    on_post: Callable[[dict], None] | None = None,
    on_status: Callable[[str], None] | None = None,
) -> int:
    seen_tweets = set()
    seen_cursors = set()
    failed_downloads = 0
    media_only = getattr(args, 'media_only', False)
    query = f'({args.query}) filter:media' if media_only else args.query
    pacer = SearchPacer(args.cookies, args.interval, on_status)
    result = await pacer.request(lambda: client.search_tweet(query, 'Latest', count=min(args.limit, 20)))
    args.output.mkdir(parents=True, exist_ok=True)
    while True:
        for tweet in result:
            if tweet.id in seen_tweets:
                continue
            record = await save_tweet(http, tweet, args.output, media_only=media_only)
            if record is None:
                continue
            seen_tweets.add(tweet.id)
            failed_downloads += sum('error' in item for item in record['media'])
            if on_post is not None:
                on_post(record)
            if len(seen_tweets) == args.limit:
                break
        cursor = result.next_cursor
        if len(seen_tweets) == args.limit or not cursor or cursor in seen_cursors:
            break
        seen_cursors.add(cursor)
        result = await pacer.request(result.next)
    print(f'Saved {len(seen_tweets)} posts to {args.output}. Failed media downloads: {failed_downloads}.')
    return int(bool(failed_downloads))


def read_login_secret(label: str) -> str:
    terminal_required = 'Open the PyCharm Terminal with Alt+F12 and rerun the command to enter credentials.'
    if sys.platform == 'win32' and not sys.stdin.isatty():
        raise ValueError(terminal_required)

    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            if sys.version_info >= (3, 14):
                return getpass.getpass(f'{label} [masked with *]: ', echo_char='*')
            return getpass.getpass(f'{label} [input hidden]: ')
        except getpass.GetPassWarning as error:
            raise ValueError(terminal_required) from error


def rate_limit_retry_at(error: TooManyRequests) -> datetime | None:
    now = datetime.now(timezone.utc)
    retry_times = []
    if error.rate_limit_reset is not None:
        try:
            retry_times.append(datetime.fromtimestamp(error.rate_limit_reset, timezone.utc))
        except (OSError, OverflowError, ValueError):
            pass

    retry_after = httpx.Headers(error.headers).get('retry-after', '').strip()
    if retry_after:
        try:
            if retry_after.isascii() and retry_after.isdecimal():
                retry_times.append(now + timedelta(seconds=int(retry_after)))
            else:
                retry_time = parsedate_to_datetime(retry_after)
                if retry_time.tzinfo is None:
                    retry_time = retry_time.replace(tzinfo=timezone.utc)
                retry_times.append(retry_time)
        except (OverflowError, ValueError):
            pass
    return max((retry_time for retry_time in retry_times if retry_time > now), default=None)


async def run(args: argparse.Namespace, on_post: Callable[[dict], None] | None = None,
              on_status: Callable[[str], None] | None = None) -> int:
    client = Client()
    async with client.http, httpx.AsyncClient(follow_redirects=True, timeout=30.0) as media_http:
        if args.login:
            try:
                await client.login(
                    auth_info_1=input('X username or email: ').strip(),
                    auth_info_2=input('Second login identifier (optional): ').strip() or None,
                    password=read_login_secret('X password'),
                    totp_secret=read_login_secret('Authenticator setup key (optional)').strip() or None,
                )
            except Forbidden as error:
                raise ValueError(
                    'X refused the password sign-in request (HTTP 403). '
                    'Sign in on x.com in your browser and use the session with --cookies.'
                ) from error
            args.cookies.parent.mkdir(parents=True, exist_ok=True)
            client.save_cookies(str(args.cookies))
        else:
            client.load_cookies(str(args.cookies))
        return await crawl(client, media_http, args, on_post, on_status)


def search_query(keywords: list[str]) -> str:
    if len(keywords) == 1:
        return keywords[0]
    return ' OR '.join(f'({keyword})' for keyword in keywords)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'keywords', nargs='+', metavar='KEYWORD',
        help='One or more X search terms or queries. Separate arguments are joined with OR.',
    )
    parser.add_argument('--output', type=Path, default=Path('downloads'), help='Output directory')
    parser.add_argument('--limit', type=int, default=100, help='Maximum total number of unique posts to save')
    parser.add_argument('--interval', type=int, default=DEFAULT_INTERVAL,
                        help='Minimum seconds between search requests (default: %(default)s)')
    parser.add_argument('--media-only', action='store_true', help='Save images, videos and a media index')
    parser.add_argument('--cookies', type=Path, default=Path('cookies.json'), help='Twikit cookie file')
    parser.add_argument('--login', action='store_true', help='Sign in interactively and save cookies')
    args = parser.parse_args()
    if not 1 <= args.interval <= 3600:
        parser.error('--interval must be between 1 and 3600 seconds.')
    keywords = [keyword.strip() for keyword in args.keywords]
    if not all(keywords) or args.limit < 1:
        parser.error('Provide nonempty keywords and a positive --limit.')
    args.query = search_query(keywords)
    if not args.login and not args.cookies.is_file():
        parser.error(f'Cookie file {args.cookies} was not found. Run with --login to create it.')
    try:
        return asyncio.run(run(args))
    except TooManyRequests as error:
        retry_at = rate_limit_retry_at(error)
        print('X rate-limited the request (HTTP 429). Files already saved are kept.', file=sys.stderr)
        if retry_at is not None:
            local_time = retry_at.astimezone().isoformat(sep=' ', timespec='seconds')
            print(f'Retry after {local_time}.', file=sys.stderr)
        else:
            print('X gave no reset time. Search cooldown: 15 minutes.', file=sys.stderr)
    except Unauthorized:
        print('X rejected the session. Try running again with --login.', file=sys.stderr)
    except TwitterException as error:
        print(f'X request failed ({type(error).__name__}).', file=sys.stderr)
    except EOFError:
        print('Terminal input ended during X sign-in. Rerun the command in PyCharm Terminal.', file=sys.stderr)
    except httpx.HTTPStatusError as error:
        print(f'{error.request.url.host} returned HTTP {error.response.status_code}.', file=sys.stderr)
    except (httpx.HTTPError, OSError, ValueError) as error:
        detail = str(error).strip()
        message = f'Crawl failed ({type(error).__name__})'
        print(f'{message}: {detail}' if detail else f'{message}.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
