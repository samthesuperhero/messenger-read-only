"""Validate INI settings, read credential files and render Moscow timestamps."""

import configparser
import os
import re
import stat
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    MOSCOW = ZoneInfo("Europe/Moscow")
except ZoneInfoNotFoundError:
    # Windows development environments may lack IANA data. Current Moscow offset is UTC+3.
    MOSCOW = timezone(timedelta(hours=3))


def stamp(epoch: float) -> str:
    """Format a Unix instant in Moscow local time for logs and wire envelopes.

    :param epoch: Seconds since the Unix epoch.
    :returns: Russian date and 24-hour local time to second precision.
    """
    return datetime.fromtimestamp(epoch, MOSCOW).strftime("%d.%m.%Y %H:%M:%S")


def source_id(value: str) -> int:
    """Validate a canonical, nonzero signed 64-bit source from dialog discovery.

    :param value: ASCII decimal CLI argument or previously stored source.
    :returns: Integer safe for native entity resolution.
    :raises ValueError: Malformed, zero or out-of-range input.
    """
    if not re.fullmatch(r"-?[1-9][0-9]{0,18}",value) or not -(2**63) <= int(value) < 2**63:
        raise ValueError("invalid source ID")
    return int(value)


def label(value: str) -> str:
    """Validate an operator-defined opaque ID before it can form a path or SQL key.

    :param value: Candidate account or consumer label.
    :returns: The original validated ID.
    :raises ValueError: If the ID contains separators or exceeds 64 characters.
    """
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", value):
        raise ValueError("invalid identifier")
    return value


def callback(url: str) -> str:
    """Validate a credential-bound callback URL and disallow cleartext off loopback.

    :param url: Absolute destination supplied by the operator.
    :returns: Validated URL.
    """
    parsed = urlsplit(url)
    if not parsed.hostname or parsed.username or parsed.password or parsed.fragment or not (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1"))):
        raise ValueError("callback requires HTTPS or numeric loopback HTTP")
    return url


def secret(path: Path) -> str:
    """Read a single opaque UTF-8 credential, permitting one trailing line ending.

    :param path: Operator-provisioned credential path.
    :returns: Nonempty credential with no embedded CR/LF.
    """
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_mode & 0o037):
        raise PermissionError("unsafe secret file")
    value = path.read_text(encoding="utf8").removesuffix("\n")
    if not value or "\n" in value or "\r" in value:
        raise ValueError("invalid secret file")
    return value


@dataclass(frozen=True)
class Policy:
    """Validated operating limits shared by service, operator CLI and fixtures."""

    # Elapsed days to retain acknowledged bodies, finished jobs and settled event IDs.
    payload_days: int = 7
    job_days: int = 30
    dedup_days: int = 90
    # Simultaneous upstream file reads overall and per identity.
    downloads_global: int = 8
    downloads_per_account: int = 2
    # Concurrent history pages per account and outstanding jobs per destination.
    scans_per_account: int = 1
    jobs_per_consumer: int = 100
    # Parallel HTTP requests per destination and native queued batches per account.
    callbacks_per_consumer: int = 4
    updates_per_account: int = 2048
    # Failed attempts before blocking and local retry ceiling in seconds.
    block_after: int = 5
    retry_max_seconds: int = 300

    def __post_init__(self) -> None:
        """Reject unsafe bounds and deduplication shorter than retained payloads."""
        for field in fields(self):
            if not 1 <= getattr(self,field.name) <= 2147483647:
                raise ValueError("invalid operating limit")
        if self.dedup_days < self.payload_days:
            raise ValueError("deduplication must cover payload lifetime")


class Settings:
    """Validated paths, network port, media retention and lazy account credentials."""

    def __init__(self, path: Path):
        """Load the requested INI; known prefixed environment keys override its contents.

        :param path: Required existing configuration file.
        """
        ini = configparser.ConfigParser(interpolation=None)
        with path.open(encoding="utf8") as stream:
            ini.read_file(stream)

        def setting(section: str, key: str, fallback: str) -> str:
            """Return the effective string for one nonsecret setting.

            :param section: INI section containing the nonsecret option.
            :param key: INI option name used in the environment override.
            :param fallback: Built-in string value used when the file omits the option.
            """
            return os.getenv(f"MESSENGER_READ_ONLY_{section.upper()}__{key.upper()}", ini.get(section, key, fallback=fallback))

        values = {}
        for field in fields(Policy):
            section = "retention" if field.name.endswith("_days") else "delivery" if field.name in ("block_after","retry_max_seconds") else "limits"
            values[field.name] = int(setting(section,field.name,str(field.default)))
        self.policy = Policy(**values)
        # Threshold for sanitized application events, independent of library loggers.
        self.log_level = setting("logging","level","INFO").strip().upper()
        if self.log_level not in ("INFO","DEBUG"):
            raise ValueError("logging.level must be INFO or DEBUG")
        self.port = int(setting("server", "port", "8765"))
        self.days = int(setting("media", "cache_idle_days", "60"))
        self.state = Path(setting("storage", "state", "/var/lib/messenger-read-only"))
        self.cache = Path(setting("storage", "cache", "/var/cache/messenger-read-only/attachments"))
        # Elapsed minutes between account-local membership scans.
        self.directory_refresh_minutes = int(setting("account","directory_refresh_minutes","60"))
        if not 1 <= self.directory_refresh_minutes <= 2147483647:
            raise ValueError("invalid directory refresh interval")
        self.api_id = int(setting("account", "api_id", "") or 0)
        self.hash_file = Path(setting("account", "api_hash_file", "/etc/messenger-read-only/secrets/telegram-api-hash.secret"))
        if not 1 <= self.port <= 65535 or self.days < 1 or self.api_id < 0 or not all(p.is_absolute() for p in (self.state, self.cache, self.hash_file)):
            raise ValueError("invalid port, retention, account identity or filesystem path")
        state, cache = self.state.resolve(), self.cache.resolve()
        if state.is_relative_to(cache) or cache.is_relative_to(state) or cache == cache.parent:
            raise ValueError("use separate private state and cache directories")

    def session(self, account: str, generation: str | None = None) -> Path:
        """Return a private per-account Telethon file path.

        :param account: Validated local account label.
        :param generation: Opaque registration generation or None for legacy sessions.
        :returns: Absolute SQLite session location.
        """
        folder = self.state / "sessions" / label(account)
        if generation is not None:
            if not re.fullmatch(r"[a-f0-9]{32}",generation):
                raise ValueError("invalid session generation")
            folder = folder / generation
        return folder / "telegram-user.session"
