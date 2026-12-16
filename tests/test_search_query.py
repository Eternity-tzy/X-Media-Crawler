import unittest

from examples.crawl_tweets import search_query


class SearchQueryTests(unittest.TestCase):
    def test_both_directions(self):
        self.assertEqual(search_query(['海边日落']), '(海边日落 OR 海邊日落)')
        self.assertEqual(search_query(['海邊日落']), '(海邊日落 OR 海边日落)')
        self.assertEqual(search_query(['台湾']), '(台湾 OR 臺灣 OR 台灣)')

    def test_syntax(self):
        self.assertEqual(search_query(['"中国 城市" filter:media -广告']),
                         '("中国 城市" OR "中國 城市") filter:media -广告')
        self.assertEqual(search_query(['from:abc lang:zh 山水']), 'from:abc lang:zh 山水')
        self.assertEqual(search_query(['海边', '山水']), '((海边 OR 海邊)) OR (山水)')
        self.assertEqual(search_query(['url:"海边" -filter:links']), 'url:"海边" -filter:links')
