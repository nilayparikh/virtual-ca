"""Generic Information Packs for mandatory and developmental learning.

Packs are supplementary, data-driven knowledge collections loaded from Docling
JSON plus an optional ``annotations.json``. They never modify statutory nodes.
Learning a pack with an existing ``pack_id`` replaces the whole previous pack.
"""

from virtual_ca.packs.loader import LoadedPack, load_pack
from virtual_ca.packs.models import (
    PackAnnotations,
    PackDocumentRef,
    PackFact,
    PackLink,
    PackLoadError,
    PackManifest,
    PackNotFoundError,
    PackReport,
    PackResetReport,
    PackValidationError,
)

__all__ = [
    "LoadedPack",
    "PackAnnotations",
    "PackDocumentRef",
    "PackFact",
    "PackLink",
    "PackLoadError",
    "PackManifest",
    "PackNotFoundError",
    "PackReport",
    "PackResetReport",
    "PackValidationError",
    "load_pack",
]
