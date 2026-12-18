from .config import plugin_config
from .dedupe import Dedupe
from .paths import dedupe_database_path, stats_database_path, task_root
from .relay import FileRelay
from .service import ParseHubService
from .stats import Stats

RELAY = FileRelay(
    task_root(),
    port=plugin_config.parsehub_relay_port,
    public_host=plugin_config.parsehub_relay_host,
)
SERVICE = ParseHubService(
    plugin_config,
    dedupe=Dedupe(dedupe_database_path()),
    stats=Stats(stats_database_path()),
    relay=RELAY,
)
