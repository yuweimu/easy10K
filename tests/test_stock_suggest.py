import unittest
from suggest.stock_suggest import SearchEngine

class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.engine = SearchEngine()
    def test_code(self):
        self.assertEqual(self.engine.search('600000')[0].stock_id,'600000.sh')
    def test_search_forms(self):
        for query in ('浦发银行','pfyh','pufayinhang','浦 发　银行'):
            self.assertEqual(self.engine.search(query)[0].stock_id,'600000.sh')
    def test_filter_and_cache(self):
        self.engine.search('600')
        result = self.engine.search('600',('1400',))
        self.assertTrue(all(s.subtype == '1400' for s in result))
    def test_empty(self): self.assertEqual(self.engine.search(''),())
    def test_polyphonic(self):
        self.assertGreater(len(self.engine.translator.translate('行')),1)

if __name__ == '__main__': unittest.main()

class ApiTests(unittest.TestCase):
    def test_endpoints(self):
        from fastapi.testclient import TestClient
        from suggest.app import app
        with TestClient(app) as client:
            self.assertGreater(client.get('/health').json()['stocks'], 0)
            response = client.get('/search',params={'text':'pfyh','count':1})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()['info']['stocks'][0]['stockId'],'600000.sh')
            self.assertEqual(client.get('/search',params={'count':'bad'}).status_code,422)
            self.assertTrue(client.get('/translate',params={'text':'银行'}).json()['pinyin'])
