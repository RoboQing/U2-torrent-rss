import contextlib
import io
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


class FakeResponse:
    status_code = 200
    content = b"<html>not a torrent</html>"

    def raise_for_status(self) -> None:
        return None


class FakeSession:
    def get(self, *args, **kwargs):
        return FakeResponse()


class RssSizeHintTest(unittest.TestCase):
    def test_parse_rss_reads_enclosure_length_as_size_hint(self) -> None:
        qbit = load_qbit_module()
        rss = b"""<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <item>
      <title>Known size torrent</title>
      <enclosure url="https://u2.example/download.php?id=1" length="1073741824" type="application/x-bittorrent" />
      <guid isPermaLink="false">u2:magic:1:tid:1</guid>
    </item>
  </channel>
</rss>
"""

        items = qbit.parse_rss(rss)

        self.assertEqual(1, len(items))
        self.assertEqual(1073741824, items[0].size_hint)

    def test_prepare_uses_rss_size_hint_when_torrent_body_cannot_be_parsed(self) -> None:
        qbit = load_qbit_module()
        item = qbit.RssItem(
            item_id="rss-item",
            title="Known size torrent",
            url="https://u2.example/download.php?id=1",
            size_hint=536870912,
        )

        with contextlib.redirect_stdout(io.StringIO()):
            prepared = qbit.prepare_rss_item_for_add(
                http=FakeSession(),
                item=item,
                timeout=5,
                fallback_size=None,
                existing_hashes=set(),
            )

        self.assertIsNotNone(prepared)
        assert prepared is not None
        self.assertEqual(536870912, prepared.torrent_size)
        self.assertIsNone(prepared.torrent_bytes)
        self.assertEqual("Known size torrent", prepared.torrent_name)


if __name__ == "__main__":
    unittest.main()
