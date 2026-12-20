"""File visibility of a disk."""

from enum import Enum


class Visibility(str, Enum):
    PUBLIC = "public"    # files may have direct URLs (served by the web server / CDN)
    PRIVATE = "private"  # no direct URLs; access goes through temporary signed URLs or your endpoints
