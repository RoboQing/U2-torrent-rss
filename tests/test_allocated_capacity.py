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


class AllocatedCapacityTest(unittest.TestCase):
    def test_parse_allocation_limit_requires_positive_buffer(self) -> None:
        qbit = load_qbit_module()

        self.assertEqual(80 * 1024**3, qbit.parse_allocation_limit("80G"))
        with self.assertRaises(ValueError):
            qbit.parse_allocation_limit("")
        with self.assertRaises(ValueError):
            qbit.parse_allocation_limit("0")

    def test_allocated_torrent_bytes_counts_all_states_under_save_path(self) -> None:
        qbit = load_qbit_module()
        torrents = [
            {"state": "downloading", "size": 50, "save_path": "/downloads"},
            {"state": "uploading", "size": 20, "save_path": "/downloads"},
            {"state": "pausedDL", "size": 10, "save_path": "/downloads"},
            {"state": "pausedUP", "total_size": 5, "save_path": "/downloads"},
            {"state": "downloading", "size": 100, "save_path": "/other"},
        ]

        self.assertEqual(85, qbit.allocated_torrent_bytes(torrents, "/downloads"))

    def test_allocated_torrent_bytes_can_count_all_savepaths(self) -> None:
        qbit = load_qbit_module()
        torrents = [
            {"size": 50, "save_path": "/downloads"},
            {"size": 100, "save_path": "/other"},
        ]

        self.assertEqual(150, qbit.allocated_torrent_bytes(torrents, "/downloads", include_all_savepaths=True))

    def test_allocated_capacity_subtracts_previous_torrents_and_this_run_reserved(self) -> None:
        qbit = load_qbit_module()

        status = qbit.allocated_capacity_status(
            total_capacity=100,
            allocated_bytes=50,
            reserved_bytes=20,
            new_torrent_size=30,
        )

        self.assertTrue(status.fits)
        self.assertEqual(30, status.available_bytes)

    def test_allocated_capacity_rejects_when_this_run_reserved_exhausts_capacity(self) -> None:
        qbit = load_qbit_module()

        status = qbit.allocated_capacity_status(
            total_capacity=100,
            allocated_bytes=50,
            reserved_bytes=20,
            new_torrent_size=31,
        )

        self.assertFalse(status.fits)
        self.assertEqual(30, status.available_bytes)


if __name__ == "__main__":
    unittest.main()
