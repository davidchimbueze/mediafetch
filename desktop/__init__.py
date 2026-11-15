"""
MediaFetch Desktop Package.
"""
from .app import MediaFetchApp, main

__all__ = ["MediaFetchApp", "main"]

# Backward compatibility alias
ArgusStudioApp = MediaFetchApp
