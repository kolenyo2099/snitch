"""The keys to the Copernicus archive.

Anybody may search the catalogue of the Copernicus Data Space Ecosystem. Its images lie in an
S3 store that wants a pair of keys. Whoever has a free account makes them by hand and chooses
the day on which they end, as described at ``HOWTO``. The OAuth clients of the same site open
other services, not this one.
"""
from __future__ import annotations
import os

KEYS = ("CDSE_S3_ACCESS_KEY", "CDSE_S3_SECRET_KEY")
HOWTO = "https://documentation.dataspace.copernicus.eu/APIs/S3.html"

#: What GDAL has to know. The store answers on paths, not on a host name for every bucket.
STORE = {"AWS_S3_ENDPOINT": "eodata.dataspace.copernicus.eu", "AWS_HTTPS": "YES",
         "AWS_VIRTUAL_HOSTING": "FALSE", "AWS_REGION": "default", "AWS_NO_SIGN_REQUEST": "NO"}

#: One account may hold this many connections at a time.
CONNECTIONS = 4


def configured() -> bool:
    return all(os.environ.get(k) for k in KEYS)


def session():
    """The keys in the one form rasterio accepts them. It refuses AWS settings passed as plain
    options, so the obvious ``rasterio.Env(AWS_ACCESS_KEY_ID=…)`` fails on every read."""
    from rasterio.session import Session
    access, secret = (os.environ.get(k, "") for k in KEYS)
    options = {**STORE, "AWS_ACCESS_KEY_ID": access, "AWS_SECRET_ACCESS_KEY": secret,
               "AWS_SESSION_TOKEN": ""}

    class Keys(Session):
        @classmethod
        def hascreds(cls, config):
            return "AWS_ACCESS_KEY_ID" in config

        @property
        def credentials(self):
            return options

        def get_credential_options(self):
            return options

    return Keys()
