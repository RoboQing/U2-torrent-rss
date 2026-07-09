from pathlib import Path
import unittest


REQUIRED_ENV = {
    "QB_RSS_URL": "",
    "QB_PASSWORD": "",
}

ENTRYPOINT_DEFAULTS = {
    "QB_URL": "http://host.docker.internal:8080",
    "QB_USER": "admin",
    "SAVE_PATH": "/downloads",
    "RSS_INTERVAL_SECONDS": "600",
    "STATE_FILE": "/state/seen.json",
    "BUFFER": "5G",
    "MAX_ITEMS": "10",
    "TORRENT_CATEGORY": "rss",
    "TORRENT_TAGS": "rss-auto",
    "CLEAN_CATEGORY": "rss",
    "CLEAN_ALL_SAVEPATHS": "false",
    "MIN_RATIO": "0.0",
    "KEEP_DAYS": "0",
    "DELETE_WAIT": "30",
    "TIMEOUT": "30",
    "DRY_RUN": "false",
    "FIRST_RUN_SKIP_EXISTING": "true",
}

OPTIONAL_WITHOUT_DEFAULT = {
    "INCLUDE_REGEX",
    "EXCLUDE_REGEX",
    "FALLBACK_SIZE",
    "PAUSED",
    "AUTO_TMM",
    "PROTECT_TAGS",
    "CATEGORY",
}


def env_file_values(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        values[key] = value
    return values


class EnvDocumentationTest(unittest.TestCase):
    def test_env_example_contains_only_required_values(self) -> None:
        self.assertEqual(REQUIRED_ENV, env_file_values(".env.example"))

    def test_entrypoint_defaults_match_documented_defaults(self) -> None:
        entrypoint = Path("entrypoint.sh").read_text(encoding="utf-8")

        self.assertIn(f'interval="${{RSS_INTERVAL_SECONDS:-{ENTRYPOINT_DEFAULTS["RSS_INTERVAL_SECONDS"]}}}"', entrypoint)
        self.assertIn(f'torrent_category="${{TORRENT_CATEGORY:-{ENTRYPOINT_DEFAULTS["TORRENT_CATEGORY"]}}}"', entrypoint)
        self.assertIn(f'clean_category="${{CLEAN_CATEGORY:-{ENTRYPOINT_DEFAULTS["CLEAN_CATEGORY"]}}}"', entrypoint)

        inline_defaults = {
            "QB_URL",
            "QB_USER",
            "SAVE_PATH",
            "STATE_FILE",
            "BUFFER",
            "MAX_ITEMS",
            "TORRENT_TAGS",
            "MIN_RATIO",
            "KEEP_DAYS",
            "DELETE_WAIT",
            "TIMEOUT",
            "CLEAN_ALL_SAVEPATHS",
            "FIRST_RUN_SKIP_EXISTING",
            "DRY_RUN",
        }
        for name in inline_defaults:
            with self.subTest(name=name):
                self.assertIn(f'${{{name}:-{ENTRYPOINT_DEFAULTS[name]}}}', entrypoint)

    def test_dockerfile_defaults_match_documented_defaults(self) -> None:
        dockerfile = Path("Dockerfile").read_text(encoding="utf-8")

        dockerfile_defaults = {
            "RSS_INTERVAL_SECONDS",
            "QB_URL",
            "QB_USER",
            "SAVE_PATH",
            "STATE_FILE",
            "BUFFER",
            "MAX_ITEMS",
            "TORRENT_CATEGORY",
            "TORRENT_TAGS",
            "CLEAN_CATEGORY",
            "MIN_RATIO",
            "KEEP_DAYS",
            "DELETE_WAIT",
            "TIMEOUT",
            "DRY_RUN",
            "FIRST_RUN_SKIP_EXISTING",
        }
        for name in dockerfile_defaults:
            with self.subTest(name=name):
                self.assertIn(f"{name}={ENTRYPOINT_DEFAULTS[name]}", dockerfile)

    def test_readme_documents_every_env_variable(self) -> None:
        readme = Path("README.md").read_text(encoding="utf-8")
        all_env_names = set(REQUIRED_ENV) | set(ENTRYPOINT_DEFAULTS) | OPTIONAL_WITHOUT_DEFAULT

        for name in sorted(all_env_names):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", readme)


if __name__ == "__main__":
    unittest.main()
