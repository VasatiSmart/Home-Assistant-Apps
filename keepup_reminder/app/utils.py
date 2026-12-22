# utils.py
# =============================================================================
# UTILITY FUNCTIONS FOR TIMEZONE AND DATETIME HANDLING
# =============================================================================
# This file contains helper functions for managing timezones and datetime operations.
# These utilities ensure consistent timezone handling throughout the application.
#
# WHAT THIS FILE DOES:
# - Reads user timezone configuration from Home Assistant add-on settings
# - Converts datetimes to UTC for consistent storage
# - Formats datetimes for API responses
# - Handles timezone-aware and naive datetime objects
#
# KEY CONCEPTS:
# - All datetimes are stored in UTC in the database
# - User's timezone is used for display and parsing
# - Naive datetimes are assumed to be in the user's timezone
# =============================================================================

# Import the necessary libraries for timezone and datetime operations
import os
import json
from datetime import datetime, timezone

try:
    import dateutil.parser
except ImportError:  # pragma: no cover - fallback for stripped-down test environments
    class _DateutilParserFallback:
        @staticmethod
        def isoparse(value):
            if isinstance(value, datetime):
                return value
            if isinstance(value, str):
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            raise TypeError(f"Unsupported datetime value: {type(value)!r}")

    dateutil = type("dateutil", (), {"parser": _DateutilParserFallback()})()

import pytz


def normalize_timezone_name(value):
    """Convert add-on selector labels into an IANA timezone name."""
    if value is None:
        return "UTC"
    value = str(value).strip()
    if not value:
        return "UTC"
    if value.upper().startswith("UTC") and " - " in value:
        value = value.rsplit(" - ", 1)[-1].strip()
    return value or "UTC"


def parse_iso_datetime(value):
    """Parse an ISO datetime string into a datetime, or return None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return dateutil.parser.isoparse(value)
    except (ValueError, TypeError, OverflowError):
        return None


def format_backend_datetime(value):
    """Format stored backend datetimes as UTC ISO strings, or return None.

    SQLite drops timezone metadata from ``DateTime`` values even though KeepUp
    stores those values in UTC. Treating a returned naive value as local time
    shifts it by the host's UTC offset when ``astimezone()`` runs. Restore UTC
    metadata first so Home Assistant receives the instant that was stored.
    """
    value = parse_iso_datetime(value)
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')

def get_user_configured_timezone():
    """
    Get the user's configured default timezone from Home Assistant add-on settings.
    
    This function reads the timezone setting from the add-on's configuration file.
    If no timezone is configured or the file can't be read, it defaults to UTC.
    
    Returns:
        str: The timezone name (e.g., 'America/New_York', 'Europe/London', 'UTC')
        
    Note:
        The timezone setting is stored in /data/options.json which is managed
        by Home Assistant's add-on configuration system.
    """
    try:
        # Read the add-on configuration file
        with open('/data/options.json') as f:
            config = json.load(f)
            tz = config.get('default_timezone')
            if tz:
                return normalize_timezone_name(tz)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        # If there's any error reading the config, fall back to UTC
        pass
    return 'UTC'

def ensure_utc_datetime(dt):
    """
    Convert any datetime input to a timezone-aware UTC datetime.
    
    This function handles various input types and ensures they are properly
    converted to UTC for consistent storage in the database.
    
    Args:
        dt: The datetime to convert. Can be:
            - None: Returns None
            - str: ISO8601 datetime string (e.g., "2024-01-01T12:00:00")
            - datetime: Python datetime object (naive or timezone-aware)
    
    Returns:
        datetime: Timezone-aware datetime in UTC, or None if input is None
        
    Examples:
        >>> ensure_utc_datetime("2024-01-01T12:00:00")
        datetime.datetime(2024, 1, 1, 17, 0, tzinfo=timezone.utc)  # If user is in EST
        
        >>> ensure_utc_datetime(datetime(2024, 1, 1, 12, 0))
        datetime.datetime(2024, 1, 1, 17, 0, tzinfo=timezone.utc)  # Naive datetime localized to user timezone
    """
    # Handle None input
    if dt is None:
        return None
    
    # If input is a string, parse it as an ISO8601 datetime
    if isinstance(dt, str):
        dt = dateutil.parser.isoparse(dt)
    
    # If the datetime is naive (no timezone info), assume it's in the user's timezone
    if dt.tzinfo is None:
        # Get the user's configured timezone
        tz = pytz.timezone(get_user_configured_timezone())
        # Localize the naive datetime to the user's timezone
        dt = tz.localize(dt)
    
    # Convert to UTC for consistent storage
    return dt.astimezone(timezone.utc)

def format_datetime_iso(dt):
    """
    Format a datetime as an ISO8601 string with timezone information.
    
    This function converts any datetime input to a standardized ISO8601 string
    format that can be safely transmitted in API responses and stored in JSON.
    
    Args:
        dt: The datetime to format. Can be:
            - None: Returns None
            - str: ISO8601 datetime string
            - datetime: Python datetime object (naive or timezone-aware)
    
    Returns:
        str: ISO8601 formatted datetime string with timezone info, or None if input is None
        
    Examples:
        >>> format_datetime_iso("2024-01-01T12:00:00")
        "2024-01-01T17:00:00+00:00"  # Converted to UTC
        
        >>> format_datetime_iso(datetime(2024, 1, 1, 12, 0))
        "2024-01-01T17:00:00+00:00"  # Naive datetime converted to UTC
    """
    # Handle None input
    if dt is None:
        return None
    
    # Convert to UTC datetime using the utility function
    dt = ensure_utc_datetime(dt)
    
    # If conversion failed, return None
    if dt is None:
        return None
    
    # Format as ISO8601 string with timezone information
    return dt.isoformat() 
