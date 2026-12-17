"""The model must know which available tool is for a web search, and when it is not."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'agent'), str(ROOT)]

import agent  # noqa: E402
import mcp_prompt  # noqa: E402


class SearchPriorityDescriptionTests(unittest.TestCase):
    def test_http_is_never_the_search_choice_when_the_browser_is_available(self):
        rule = agent._web_choice_rule({'browser', 'http_request', 'fs_read', 'shell_run'})
        self.assertIn('pc__browser action="search" first', rule)
        self.assertIn('web__http_request is for a known URL or API', rule)
        self.assertIn('not a web search engine', rule)
        self.assertNotIn('search__web_search', rule)
        self.assertNotIn('Search the web', rule)

    def test_mcp_search_comes_first_when_enabled_and_browser_is_still_for_interaction(self):
        rule = agent._web_choice_rule({'web_search', 'web_visit', 'browser', 'http_request', 'fs_read'})
        self.assertIn('use search__web_search first', rule)
        self.assertIn('search__web_visit', rule)
        self.assertIn('pc__browser for interactive pages', rule)
        self.assertIn('web__http_request is for a known URL or API', rule)

    def test_disabled_search_tool_name_does_not_leak_into_http_description(self):
        description = mcp_prompt._dynamic_description(
            'web__http_request', {'web__http_request', 'pc__browser', 'web__download'})
        self.assertIn('pc__browser action="search" first', description)
        self.assertIn('not a search engine', description)
        self.assertNotIn('search__web_search', description)

    def test_browser_description_leads_with_search_when_no_search_tool_exists(self):
        description = mcp_prompt._dynamic_description(
            'pc__browser', {'pc__browser', 'web__http_request'})
        self.assertIn('use this browser FIRST: action="search"', description)
        self.assertIn('Do not use web__http_request as a search engine', description)
        self.assertNotIn('search__web_search', description)

    def test_browser_description_yields_search_priority_when_search_exists(self):
        description = mcp_prompt._dynamic_description(
            'pc__browser', {'pc__browser', 'search__web_search', 'web__http_request'})
        self.assertIn('use search__web_search first', description)
        self.assertIn('runs in the background even while the browser panel is closed', description)
        self.assertNotIn('Do not use web__http_request', description)

    def test_search_description_says_use_first_and_does_not_name_disabled_visit(self):
        description = mcp_prompt._dynamic_description('search__web_search', {'search__web_search'})
        self.assertIn('Use this first', description)
        self.assertIn('title, link and snippet', description)
        self.assertNotIn('web_visit', description)

    def test_no_browser_word_when_browser_is_disabled(self):
        description = mcp_prompt._dynamic_description(
            'web__http_request', {'web__http_request', 'search__web_search', 'web__download'})
        self.assertIn('use search__web_search first', description)
        self.assertNotIn('browser', description.lower())


if __name__ == '__main__':
    unittest.main()
