"""Localization core independent of Qt and model runtime libraries."""

from hashlib import sha256

# The single version source: hatch reads it for package metadata, tools/release_rules.py
# reads it for release names, and standalone builds compile it in. Keep it a plain literal.
__version__ = "0.7.0"

# sha256 of a module's source file as read when the module was imported; None when the
# source is not readable (compiled builds). review_context_cache keys persisted derived data
# with the digests of the code that is actually loaded, not of files edited afterwards.
LOADED_SOURCES: dict[str, str | None] = {}


def record_loaded_source(name: str, file: str | None) -> None:
    """Record the digest of a module's source; call it from the module's own import."""
    digest = None
    if isinstance(file, str) and file.endswith(".py"):
        try:
            with open(file, "rb") as stream:
                digest = sha256(stream.read()).hexdigest()
        except OSError:
            digest = None
    LOADED_SOURCES[name] = digest
