"""What Admin -> Settings offers here, and where this app's own answers differ.

The editor is appcore's, the same in every app of the suite: whether the file can be
written, what a typed value becomes, and a save that keeps every comment where it was
(decisions.md #78). `database` and `app_name` are shown read-only because changing
either from a web form is a way to lose a database.

Everything editable records whether it applies immediately or needs a restart.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from appcore.shell.configfile import (  # noqa: F401 - asked for through this module
    ConfigFile,
    Option,
    coerce,
    config_path,
    creatable,
    effective,
    load,
    not_yet_provided,
    overridden_by_environment,
    render,
    writability,
)

from . import clock, features

# The editable surface. Anything not listed here is deliberately not editable
# from the web: see the module docstring.
OPTIONS: tuple[Option, ...] = (
    Option(("timezone",), "Timezone", "text",
           "The zone every date decision is made in. An IANA name, e.g. "
           "Australia/Melbourne.",
           link="https://en.wikipedia.org/wiki/List_of_tz_database_time_zones",
           link_text="List of IANA time zones"),
    Option(("log_level",), "Log level", "choice",
           "How much the application writes to its log.",
           restart=True, choices=("DEBUG", "INFO", "WARNING", "ERROR")),

    Option(("price_feed", "enabled"), "Fetch prices", "bool",
           "The daily price and exchange-rate feed. Off means valuations stay at "
           "the last stored close.", restart=True),
    Option(("price_feed", "hour"), "Feed hour", "int",
           "Hour of the daily run. Set it after your market closes.", minimum=0, maximum=23),
    Option(("price_feed", "minute"), "Feed minute", "int",
           "Minute of the daily run.", minimum=0, maximum=59),
    Option(("price_feed", "backfill_start"), "Backfill from", "date",
           "How far back to fetch history when an instrument is first seen."),

    Option(("auth", "session_ttl_days"), "Session length (days)", "int",
           "How long a session lasts. Every request pushes the expiry out again.", minimum=1, maximum=365),
    Option(("auth", "cookie_secure"), "HTTPS-only cookie", "bool",
           "Send the session cookie only over HTTPS. Turning this on without TLS "
           "stops anyone signing in."),
    Option(("auth", "rate_limit", "max_attempts"), "Failed sign-ins allowed", "int",
           "Failures on one account, from any address, before it is locked out.", minimum=1, maximum=100),
    Option(("auth", "rate_limit", "window_minutes"), "Counting window (minutes)", "int",
           "How long failures count towards a lockout.",
           minimum=1, maximum=1440),
    Option(("auth", "rate_limit", "lockout_minutes"), "Lockout (minutes)", "int",
           "How long a lockout lasts.", minimum=1, maximum=1440),

    Option(("auth", "session_idle_minutes"), "Idle timeout (minutes)", "int",
           "How long a session survives with no requests.", minimum=1, maximum=10080),
    Option(("auth", "session_absolute_days"), "Maximum session age (days)", "int",
           "How long a session lasts however active it is. This is the cap a "
           "stolen cookie runs into.", minimum=1, maximum=365),
    Option(("auth", "idle_warning_seconds"), "Idle warning (seconds)", "int",
           "How long before the timeout to warn, and blur the figures on "
           "screen.", minimum=0, maximum=3600),
    Option(("auth", "trusted_proxies"), "Trusted proxies", "list",
           "Addresses or ranges whose X-Forwarded-For and X-Forwarded-Proto "
           "headers are believed. One per line."),

    Option(("auth", "webauthn", "enabled"), "Passkeys", "bool",
           "Whether passkeys can be added and used to sign in. Needs HTTPS and "
           "the two settings below."),
    Option(("auth", "webauthn", "rp_id"), "Passkey domain", "text",
           "The domain passkeys are bound to. Change it and every existing passkey "
           "stops working.",
           optional=True),
    Option(("auth", "webauthn", "rp_name"), "Passkey prompt name", "text",
           "What the browser's passkey prompt calls this site.",
           optional=True),
    Option(("auth", "webauthn", "origins"), "Passkey origins", "list",
           "The full URLs passkeys may be used from. One per line."),

    Option(("auth", "oidc", "enabled"), "Single sign-on", "bool",
           "Whether sign-in can be handed to an external identity provider."),
    Option(("auth", "oidc", "issuer"), "Provider URL", "text",
           "The provider's issuer URL. Its configuration is read from here.",
           optional=True),
    Option(("auth", "oidc", "client_id"), "Client ID", "text",
           "The client ID the provider issued for Stocktake.",
           optional=True),
    Option(("auth", "oidc", "client_auth"), "Client authentication", "choice",
           "How the token request proves who it is. Basic sends the client "
           "secret; none is a public client, which has no secret and relies on "
           "PKCE alone.", choices=("basic", "none")),
    Option(("auth", "oidc", "redirect_uri"), "Redirect URL", "text",
           "Where the provider sends people back to. Must match what it has "
           "registered.", optional=True),
    Option(("auth", "oidc", "button_label"), "Sign-in button", "text",
           "What the button on the login page says.", optional=True),
    Option(("auth", "oidc", "provisioning"), "Who may sign in", "choice",
           "Linked accounts only, holders of an invite, or anyone the provider "
           "authenticates.", choices=("off", "invite", "open")),
    Option(("auth", "oidc", "scopes"), "Scopes", "list",
           "Requested at sign-in. One per line."),

    Option(("price_feed", "quotes_enabled"), "Live quotes", "bool",
           "Whether prices refresh while a market is open, as well as at the "
           "daily close.", restart=True),
    Option(("price_feed", "quote_interval_minutes"), "Live quote interval (minutes)",
           "int", "How often live quotes refresh while a market is open.",
           minimum=1, maximum=1440),
    Option(("price_feed", "timezone"), "Feed timezone", "text",
           "The zone the daily run is scheduled in. Empty follows the timezone above.",
           optional=True),

    Option(("maintenance", "enabled"), "Daily housekeeping", "bool",
           "Whether the nightly sweep runs: expired sessions, old sign-in "
           "attempts, half-finished imports.", restart=True),
    Option(("maintenance", "hour"), "Housekeeping hour", "int",
           "Hour of the nightly sweep.",
           minimum=0, maximum=23),
    Option(("maintenance", "minute"), "Housekeeping minute", "int",
           "Minute of the nightly sweep.", minimum=0, maximum=59),
    Option(("maintenance", "attempt_retention_days"), "Keep sign-in attempts (days)",
           "int", "How long failed sign-ins are kept. They drive lockout; they "
           "are not an audit log.", minimum=1, maximum=365),
    Option(("maintenance", "staged_upload_hours"), "Keep unfinished imports (hours)",
           "int", "How long a previewed but uncommitted import is kept. It holds real "
           "trade data.", minimum=1, maximum=720),

    Option(("metrics", "enabled"), "Prometheus metrics", "bool",
           "Whether /metrics is served. It publishes machine health only — no "
           "holdings, no values."),

    Option(("links", "sundries"), "Sundries address", "url",
           "Where Sundries is, as this server reaches it.", optional=True),
    Option(("links", "refresh_hours"), "Fetch from linked apps (hours)", "int",
           "How often figures from the other apps are fetched. 0 is only when asked.",
           minimum=0, maximum=168),

    Option(("imports", "max_upload_mb"), "Maximum upload (MB)", "int",
           "The largest file an import will accept.", minimum=1, maximum=200),
    Option(("imports", "ocr", "enabled"), "Read scanned PDFs", "bool",
           "Whether image-only PDFs are put through local OCR. Nothing is sent "
           "anywhere."),

    Option(("imports", "allow_new_instruments"), "Create instruments on import", "bool",
           "Whether an import may create instruments it doesn't recognise. Off "
           "stops the import on an unknown ticker."),
)

# Optional features, appended from the registry rather than typed out here:
# a feature's name and description live in `app/features.py`, and repeating
# them would give the settings page a second chance to disagree with the setup
# wizard about what a feature is.
OPTIONS = OPTIONS + tuple(
    Option(("features", f.key), f.name, "bool", f.blurb)
    for f in features.FEATURES
)

_editor = ConfigFile(OPTIONS, Path(__file__).resolve().parent)
BY_NAME = _editor.by_name
save, write_tree = _editor.save, _editor.write_tree


def shown(settings, option: Option) -> Any:
    """The value the settings form shows: the one in use, except a feed
    timezone nothing sets, which shows as the empty box that means "follow
    the timezone above".

    Shown filled, it was posted back with the rest of the form: the first save
    of anything wrote the zone it was following into the file, and a new
    timezone after that left the daily run in the old one.
    """
    if option.path == ("price_feed", "timezone") and not overridden_by_environment(option):
        try:
            follows = (load().get("price_feed") or {}).get("timezone") is None
        except OSError:
            follows = False     # unreadable: show what is in use, as before
        if follows:
            return None
    return effective(settings, option)


def apply_live(settings, values: dict[str, Any]) -> list[str]:
    """Push saved values onto the running settings object, and say which of them
    wait for a restart."""
    feed = BY_NAME["price_feed.timezone"]
    follows = values.get(feed.name, shown(settings, feed)) is None
    pending = _editor.apply_live(settings, values)
    clock.configure(settings.timezone)
    if follows:
        settings.price_feed.timezone = settings.timezone
    return pending
