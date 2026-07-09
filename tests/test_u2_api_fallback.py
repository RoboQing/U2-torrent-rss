import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest


def load_catch_magic_module():
    sys.modules.setdefault("pytz", types.SimpleNamespace(timezone=lambda name: None))
    sys.modules.setdefault("bs4", types.SimpleNamespace(BeautifulSoup=object))
    sys.modules.setdefault(
        "loguru",
        types.SimpleNamespace(
            logger=types.SimpleNamespace(
                catch=lambda *args, **kwargs: (lambda fn: fn),
                add=lambda *args, **kwargs: None,
                info=lambda *args, **kwargs: None,
                warning=lambda *args, **kwargs: None,
                error=lambda *args, **kwargs: None,
                exception=lambda *args, **kwargs: None,
                debug=lambda *args, **kwargs: None,
            )
        ),
    )
    sys.modules.setdefault(
        "requests",
        types.SimpleNamespace(
            get=lambda *args, **kwargs: None,
            ReadTimeout=TimeoutError,
            ConnectTimeout=ConnectionError,
        ),
    )
    os.environ.setdefault("U2_COOKIE", "dummy-cookie")
    os.environ.setdefault("U2_DATA_DIR", str(Path.cwd() / ".test-u2-data"))
    spec = importlib.util.spec_from_file_location("catch_magic_under_test", Path("u2-catchmagic/catch_magic.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["catch_magic_under_test"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class U2ApiFallbackTest(unittest.TestCase):
    def test_missing_data_promotion_raises_api_fallback_error_not_key_error(self) -> None:
        catch_magic = load_catch_magic_module()

        with self.assertRaises(catch_magic.ApiFallbackError):
            catch_magic.api_promotions_from_response({"status": "error", "message": "bad token"})

    def test_valid_api_response_returns_promotion_list(self) -> None:
        catch_magic = load_catch_magic_module()
        promotions = [{"promotion_id": 1, "torrent_id": 2}]

        self.assertEqual(promotions, catch_magic.api_promotions_from_response({"data": {"promotion": promotions}}))

    def test_parse_u2_size_bytes_handles_binary_units(self) -> None:
        catch_magic = load_catch_magic_module()

        self.assertEqual(1610612736, catch_magic.parse_u2_size_bytes("1.5 GiB"))
        self.assertEqual(734003200, catch_magic.parse_u2_size_bytes("700 MiB"))

    def test_rss_item_uses_original_download_link_and_length(self) -> None:
        catch_magic = load_catch_magic_module()
        catcher = catch_magic.CatchMagic()
        download_url = "https://u2.dmhy.org/download.php?id=2&passkey=secret&https=1"

        catcher._append_rss_item(
            magic_id=1,
            tid="2",
            to_name="Known size torrent",
            enclosure_url=download_url,
            length=123456789,
        )

        item = catcher.rss_items[0]
        self.assertEqual(download_url, item["enclosure"])
        self.assertEqual(123456789, item["length"])


if __name__ == "__main__":
    unittest.main()
