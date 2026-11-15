import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from browser_support import prepare_browser_assets

URL = 'https://cdn.jsdelivr.net/npm/example@1.2.3/example.js'
HTML = '<script src="' + URL + '"></script>'


class Response(io.BytesIO):
    def geturl(self):
        return URL


class BrowserAssetTests(unittest.TestCase):
    def test_pinned_library_is_downloaded_once_and_reused_offline(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch('browser_support.urlopen', return_value=Response(b'/* fixture */')) as fetch:
                first = prepare_browser_assets(HTML, root)
                self.assertEqual(fetch.call_count, 1)
            with patch('browser_support.urlopen', side_effect=AssertionError('Unexpected network request')):
                self.assertEqual(prepare_browser_assets(HTML, root), first)

    def test_corrupt_cached_library_is_refetched(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch('browser_support.urlopen', return_value=Response(b'first')):
                path = prepare_browser_assets(HTML, root)[URL]
            path.write_bytes(b'corrupt')
            with patch('browser_support.urlopen', return_value=Response(b'correct')):
                prepare_browser_assets(HTML, root)
            self.assertEqual(path.read_bytes(), b'correct')

    def test_untrusted_or_unpinned_urls_are_rejected_before_fetch(self):
        with tempfile.TemporaryDirectory() as temporary:
            for url in ['http://192.168.50.24:8080/api/v1/live', 'https://cdn.jsdelivr.net/npm/example/latest.js']:
                with patch('browser_support.urlopen') as fetch:
                    with self.assertRaises(ValueError):
                        prepare_browser_assets('<script src="' + url + '"></script>', Path(temporary))
                    fetch.assert_not_called()

    def test_html_error_page_is_not_cached_as_javascript(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch('browser_support.urlopen', return_value=Response(b'<html>error</html>')):
                with self.assertRaises(ValueError):
                    prepare_browser_assets(HTML, Path(temporary))
            self.assertFalse(list((Path(temporary) / 'test-results/browser-assets').glob('*.js')))


if __name__ == '__main__':
    unittest.main()
