from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    env: str = "production"            # anything but "development" gets the strict checks
    secret_key: str = ""               # Fernet key for stored calendar tokens and signing secrets
    google_client_id: str = ""
    google_client_secret: str = ""
    inbound_sms_secret: str = ""
    allowed_origins: tuple[str, ...] = ()
    files_dir: str = "/var/lib/sqw/files"
    clamd_socket: str = "/run/clamav/clamd.ctl"

    @property
    def production(self) -> bool:
        return self.env != "development"

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ
        return cls(
            database_url=e["DATABASE_URL"], env=e.get("APP_ENV", "production"), secret_key=e.get("SECRET_KEY", ""),
            google_client_id=e.get("GOOGLE_CLIENT_ID", ""), google_client_secret=e.get("GOOGLE_CLIENT_SECRET", ""),
            inbound_sms_secret=e.get("INBOUND_SMS_SECRET", ""),
            allowed_origins=tuple(o.strip() for o in e.get("ALLOWED_ORIGINS", "").split(",") if o.strip()),
            files_dir=e.get("FILES_DIR", cls.files_dir), clamd_socket=e.get("CLAMD_SOCKET", cls.clamd_socket),
        )
