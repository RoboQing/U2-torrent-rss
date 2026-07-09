# qbit-rss-space-manager Docker

This Docker wrapper runs `qbit_rss_space_manager.py` in a loop.
It reads torrent entries from an RSS feed, checks free disk space before adding
new torrents, and can delete old completed qBittorrent torrents when space is
not enough.

## Files

- `Dockerfile`: builds the Python image.
- `entrypoint.sh`: converts environment variables into script arguments and loops forever.
- `docker-compose.yml`: example service definition.
- `.env.example`: minimal required configuration template.
- `qbit_rss_space_manager.py`: main RSS/import/cleanup script.

## Usage

```bash
cp .env.example .env
# edit .env and fill QB_RSS_URL / QB_PASSWORD
# edit docker-compose.yml and mount the same download path qBittorrent uses

docker compose up -d --build
```

The minimal `.env` only needs:

```env
QB_RSS_URL=
QB_PASSWORD=
```

Add optional variables to `.env` only when you want to override the defaults
listed below.

## Important Path Rule

`SAVE_PATH` must exist inside this container, and it should match the save path
qBittorrent sees. For example, if qBittorrent saves to `/downloads`, mount the
same host download directory to `/downloads` here.

## Environment Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `QB_RSS_URL` | Required, no default | RSS feed URL. Put passkey/token URLs here instead of in command history. |
| `QB_PASSWORD` | Required, no default | qBittorrent WebUI password. |
| `QB_URL` | `http://host.docker.internal:8080` | qBittorrent WebUI base URL reachable from this container. |
| `QB_USER` | `admin` | qBittorrent WebUI username. |
| `SAVE_PATH` | `/downloads` | Download path used for free-space checks and passed to qBittorrent for new torrents. |
| `RSS_INTERVAL_SECONDS` | `600` | Seconds to wait between RSS refresh runs. Must be a positive integer. |
| `STATE_FILE` | `/state/seen.json` | JSON file storing RSS entries already processed. Mount `/state` to persist it. |
| `MAX_ITEMS` | `10` | Maximum new RSS items to process per run. |
| `FIRST_RUN_SKIP_EXISTING` | `true` | On first run with no state file, mark current RSS rows as seen without adding them. |
| `INCLUDE_REGEX` | Unset | Only process RSS items whose title or URL matches this regex. |
| `EXCLUDE_REGEX` | Unset | Skip RSS items whose title or URL matches this regex. |
| `BUFFER` | `5G` | Extra free space to keep beyond the size of the torrent being added. Supports values like `500M`, `5G`, `1.5T`. |
| `FALLBACK_SIZE` | Unset | Conservative size to assume for magnet links or torrents whose size cannot be parsed. If unset, unknown-size items are skipped. |
| `TORRENT_CATEGORY` | `rss` | qBittorrent category assigned to newly added torrents. |
| `CATEGORY` | Unset | Backward-compatible alias for `TORRENT_CATEGORY`; only used when `TORRENT_CATEGORY` is unset. Prefer `TORRENT_CATEGORY`. |
| `TORRENT_TAGS` | `rss-auto` | Comma-separated tags assigned to newly added torrents. |
| `PAUSED` | `false` | Add new torrents paused when set to `true`, `1`, `yes`, `y`, or `on`. |
| `AUTO_TMM` | Unset | Set qBittorrent Automatic Torrent Management for added torrents. Valid values: `true` or `false`. |
| `CLEAN_CATEGORY` | `rss` | Only delete completed torrents from this qBittorrent category. |
| `CLEAN_ALL_SAVEPATHS` | `false` | When `true`, cleanup may delete eligible completed torrents outside `SAVE_PATH`. |
| `MIN_RATIO` | `0.0` | Only delete completed torrents with ratio greater than or equal to this value. |
| `KEEP_DAYS` | `0` | Do not delete completed torrents newer than this many days. `0` disables the age protection. |
| `PROTECT_TAGS` | Unset | Comma-separated tags that protect torrents from deletion. |
| `DELETE_WAIT` | `30` | Seconds to wait after each deletion before checking free space again. |
| `TIMEOUT` | `30` | HTTP timeout in seconds for RSS, torrent downloads, and qBittorrent API calls. |
| `DRY_RUN` | `false` | When `true`, show what would be added/deleted without changing qBittorrent or the state file. |

Boolean variables accept `1`, `true`, `yes`, `y`, or `on` as true values. Any
other value is treated as false.

## Test Mode

Set this in `.env` first if you want to inspect behavior without adding or
deleting torrents:

```env
DRY_RUN=true
```

For real operation, remove it or set:

```env
DRY_RUN=false
```
