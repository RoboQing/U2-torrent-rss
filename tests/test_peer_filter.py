import importlib.util
from pathlib import Path
import sys
import unittest


def load_qbit_module():
    spec = importlib.util.spec_from_file_location("qbit_under_test", Path("qbit/qbit_rss_space_manager.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["qbit_under_test"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PeerFilterTest(unittest.TestCase):
    def test_parse_rss_keeps_page_link_separate_from_enclosure_url(self) -> None:
        qbit = load_qbit_module()
        rss = b"""<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <item>
      <title>U2 torrent</title>
      <link>https://u2.dmhy.org/details.php?id=123</link>
      <enclosure url="https://u2.dmhy.org/download.php?id=123&amp;passkey=secret" type="application/x-bittorrent" />
      <guid isPermaLink="false">u2:123</guid>
    </item>
  </channel>
</rss>
"""

        item = qbit.parse_rss(rss)[0]

        self.assertEqual("https://u2.dmhy.org/download.php?id=123&passkey=secret", item.url)
        self.assertEqual("https://u2.dmhy.org/details.php?id=123", item.page_url)

    def test_u2_details_url_can_be_derived_from_download_url(self) -> None:
        qbit = load_qbit_module()
        item = qbit.RssItem(
            item_id="1",
            title="U2 torrent",
            url="https://u2.dmhy.org/download.php?id=123&passkey=secret",
        )

        self.assertEqual("https://u2.dmhy.org/details.php?id=123", qbit.u2_details_url_for_item(item))

    def test_parse_u2_peer_stats_reads_seeders_and_leechers(self) -> None:
        qbit = load_qbit_module()
        html = b'<html><div id="peercount"><b>4</b> seeders, <b>9</b> leechers</div></html>'

        self.assertEqual(qbit.PeerStats(seeders=4, leechers=9), qbit.parse_u2_peer_stats(html))

    def test_peer_policy_skips_high_seeder_count(self) -> None:
        qbit = load_qbit_module()

        reason = qbit.peer_filter_skip_reason(qbit.PeerStats(seeders=5, leechers=20), max_seeders=4, min_leech_seed_ratio=2.0)

        self.assertIn("seeders 5 > 4", reason)

    def test_peer_policy_skips_low_leecher_to_seeder_ratio(self) -> None:
        qbit = load_qbit_module()

        reason = qbit.peer_filter_skip_reason(qbit.PeerStats(seeders=4, leechers=7), max_seeders=4, min_leech_seed_ratio=2.0)

        self.assertIn("leecher/seeder ratio 1.75 < 2.00", reason)

    def test_peer_policy_allows_dead_torrents_to_existing_dead_policy(self) -> None:
        qbit = load_qbit_module()

        self.assertIsNone(qbit.peer_filter_skip_reason(qbit.PeerStats(seeders=0, leechers=0), max_seeders=4, min_leech_seed_ratio=2.0))


if __name__ == "__main__":
    unittest.main()
