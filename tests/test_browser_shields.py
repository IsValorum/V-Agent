import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT / 'desktop' / 'src-tauri' / 'resources'


class BrowserShieldsDataTests(unittest.TestCase):
    def test_brave_privacy_lists_are_bundled_without_rewards_or_wallets(self):
        metadata = json.loads((RESOURCES / 'browser-adblock-filters.json').read_text(encoding='utf-8'))
        names = [source['name'] for source in metadata['sources']]
        self.assertIn('EasyList', names)
        self.assertIn('EasyPrivacy', names)
        self.assertIn('Brave Specific', names)
        self.assertIn('Brave Cookie Specific', names)
        self.assertIn('Brave Social', names)
        self.assertTrue(any('First Party CNAME' in name for name in names))
        self.assertEqual(metadata['engine'], 'brave/adblock-rust (crate `adblock`)')
        self.assertGreater(metadata['bytes'], 5_000_000)
        self.assertFalse(any(word in ' '.join(names).lower() for word in ('reward', 'wallet', 'crypto')))
        bundle = (RESOURCES / 'browser-adblock-filters.txt').read_text(encoding='utf-8')
        self.assertIn('! Title: EasyList', bundle)
        self.assertIn('! Title: EasyPrivacy', bundle)

    def test_query_and_debounce_data_are_complete(self):
        rules = json.loads((RESOURCES / 'browser-shields-query-rules.json').read_text(encoding='utf-8'))
        params = {param for rule in rules for param in rule.get('params', [])}
        self.assertTrue({'utm_source', 'utm_campaign', 'fbclid', 'gclid'} <= params)
        debounce = json.loads((RESOURCES / 'browser-shields-debounce.json').read_text(encoding='utf-8'))
        self.assertTrue(any(rule.get('action') == 'redirect' and rule.get('param') for rule in debounce))


if __name__ == '__main__':
    unittest.main()
