import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from examples.adult_filter import should_skip_tweet
from examples.crawl_tweets import crawl


def post(text, *, media=None, original=None, urls=None, title=None, id='1'):
    return SimpleNamespace(id=id, full_text=text, media=media, retweeted_tweet=original,
                           urls=urls, thumbnail_title=title)


class AdultFilterTests(unittest.IsolatedAsyncioTestCase):
    def test_matches(self):
        for text in ['成人影片', '約🔥砲', '無 碼 視\u200b頻', 'ＡＶ女優', '同城可约，加Ｖ', '私信看私密视频']:
            with self.subTest(text=text):
                self.assertTrue(should_skip_tweet(post(text)))

    def test_keeps(self):
        for text in [None, '', '黄色的花', '成人教育', '性健康科普', '摄影可约，欢迎私信',
                     '维修上门服务，私信报价', '室内射箭', '新闻 https://t.co/abc', '学生妹的日常']:
            with self.subTest(text=text):
                self.assertFalse(should_skip_tweet(post(text)))

    def test_links_and_native_media(self):
        link = 'https://t.co/jHe42g3OsS'
        self.assertTrue(should_skip_tweet(post(link)))
        self.assertTrue(should_skip_tweet(post(f'👉 {link}  {link}')))
        photo = post(link, media=[object()])
        self.assertFalse(should_skip_tweet(photo))
        self.assertFalse(should_skip_tweet(post('RT @user: ' + link, original=photo)))

    def test_ad_metadata(self):
        text = '看看这里 https://t.co/abc'
        self.assertTrue(should_skip_tweet(post(text, title='線上博彩')))
        self.assertTrue(should_skip_tweet(post(text, urls=[{'expanded_url': 'https://casino.example'}])))
        self.assertTrue(should_skip_tweet(post('注册送彩金', media=[object()])))

    async def test_filter_before_save(self):
        class Page(list):
            next_cursor = None

        blocked = post('https://t.co/abc')
        clean = post('海边日落', id='2', media=[object()])
        for enabled, media_only, empty in [(True, False, False), (True, False, True),
                                           (False, False, False), (True, True, False)]:
            with self.subTest(enabled=enabled, media_only=media_only, empty=empty), TemporaryDirectory() as tmp:
                first = Page([blocked])
                first.next_cursor = 'more'
                first.next = AsyncMock(return_value=Page([blocked, clean]))
                priority = Page([] if empty else [clean])
                client = SimpleNamespace(search_tweet=AsyncMock(side_effect=[first, priority]))
                args = SimpleNamespace(output=Path(tmp), cookies=Path(tmp) / 'cookies.json',
                                       interval=0, limit=1, query='海边', media_only=media_only,
                                       filter_zh_adult=enabled)
                messages = []
                with patch('examples.crawl_tweets.save_tweet', return_value={'media': []}) as save:
                    await crawl(client, None, args, on_status=messages.append)
                    save.assert_awaited_once_with(None, clean if enabled else blocked,
                                                  args.output, media_only=media_only)
                self.assertEqual(first.next.await_count, int(enabled and (media_only or empty)))
                if enabled and not media_only:
                    client.search_tweet.assert_awaited_with('(海边) (-filter:links OR filter:media)', 'Latest', count=1)
                    self.assertIn('已过滤 1 条', messages[1])
                else:
                    self.assertEqual(client.search_tweet.await_count, 1)
