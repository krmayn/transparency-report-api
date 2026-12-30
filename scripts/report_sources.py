"""Publisher cadence, collector command and maximum normal interval between checks."""
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Source:
    name: str
    cadence: str
    command: str
    days: int
    peak_months: tuple[int, ...] = ()

    def due(self, previous: str | None, today: date) -> bool:
        if previous is None:
            return True
        last = date.fromisoformat(previous)
        # Catch the start of a filing window even when a routine check just ran.
        if today.month in self.peak_months:
            return last < today.replace(day=1) or today - last >= timedelta(days=3)
        return today - last >= timedelta(days=self.days)


SOURCES = (
    Source("dsa-tdb", "monthly", "build_dsa_tdb.py --refresh", 7),
    Source("india-it-rules", "monthly", "build_india.py --refresh", 7),
    Source("china-ciirc", "monthly", "build_ciirc.py --refresh", 7),
    Source("taiwan-anti-fraud", "monthly + annual", "build_taiwan.py --download --google", 7),
    Source("tiktok-cger", "quarterly", "build_cger.py --download", 14, (3, 6, 9, 12)),
    Source("meta-cser", "quarterly observations", "build_cser.py --download", 14),
    Source("android-security", "rolling + quarterly", "build_android.py --download", 28),
    Source("brazil-eca", "semiannual", "build_eca.py", 28, (3, 9)),
    Source("regional-transparency", "semiannual (Texas)", "build_regional.py --download", 28, (3, 9)),
    Source("google-user-data", "semiannual", "build_userdata.py --download", 14),
    Source("google-government-removals", "semiannual", "update_google_removals.py --download", 14),
    Source("korea-transparency", "semiannual", "build_korea.py --download", 28),
    Source("apple-transparency", "semiannual", "build_apple.py --download", 28),
    Source("microsoft-lerr", "semiannual", "build_microsoft.py --download", 28),
    Source("linkedin-transparency", "semiannual", "build_linkedin.py --download", 28),
    Source("snap-transparency", "semiannual", "build_snap.py --download", 28),
    Source("tiktok-transparency", "semiannual", "build_tiktok.py --download", 28),
    Source("github-transparency", "mixed", "build_github.py --download", 28),
    Source("discord-transparency", "irregular", "build_discord.py --download", 28),
)

# Public table names plus the dimension along which coverage may differ.
# One source can feed multiple tables. The field values come from the database.
COVERAGE: dict[str, dict[str, str | None]] = {
    "dsa-tdb": {"dsa_tdb_metrics": None},
    "india-it-rules": {"india_metrics": "platform"},
    "china-ciirc": {"ciirc_metrics": None},
    "taiwan-anti-fraud": {"taiwan_metrics": "publisher"},
    "tiktok-cger": {"tiktok_cger_metrics": None},
    "meta-cser": {"cser_metrics": "app"},
    "android-security": {"android_metrics": "section"},
    "brazil-eca": {"brazil_eca_reports": None, "brazil_eca_metrics": None},
    "regional-transparency": {"regional_metrics": "jurisdiction"},
    "google-user-data": {"google_userdata_metrics": "dataset"},
    "google-government-removals": {"gr_removals": None},
    "korea-transparency": {"korea_metrics": "platform"},
    "apple-transparency": {"apple_requests": None, "apple_national_security": None},
    "microsoft-lerr": {"microsoft_metrics": "section"},
    "linkedin-transparency": {"linkedin_metrics": "dataset"},
    "snap-transparency": {"snap_metrics": "section"},
    "tiktok-transparency": {"tiktok_metrics": "dataset"},
    "github-transparency": {"github_metrics": "dataset"},
    "discord-transparency": {"discord_metrics": "section"},
}
