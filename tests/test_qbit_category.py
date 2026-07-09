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
    def raise_for_status(self) -> None:
        return None


class RecordingSession:
    def __init__(self) -> None:
        self.posts = []

    def post(self, url, data=None, timeout=None, **kwargs):
        self.posts.append({"url": url, "data": data, "timeout": timeout, "kwargs": kwargs})
        return FakeResponse()


class QbitCategoryTest(unittest.TestCase):
    def test_create_category_ensures_qbittorrent_category_exists(self) -> None:
        qbit = load_qbit_module()
        client = qbit.QBittorrent("http://qb.example", "admin", "secret", timeout=12)
        session = RecordingSession()
        client.s = session

        client.create_category("rss", save_path="/downloads")

        self.assertEqual(1, len(session.posts))
        self.assertEqual("http://qb.example/api/v2/torrents/createCategory", session.posts[0]["url"])
        self.assertEqual({"category": "rss", "savePath": "/downloads"}, session.posts[0]["data"])
        self.assertEqual(12, session.posts[0]["timeout"])


if __name__ == "__main__":
    unittest.main()
