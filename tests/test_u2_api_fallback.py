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


if __name__ == "__main__":
    unittest.main()
