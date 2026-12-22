# timezone_config.py
# =============================================================================
# CENTRALIZED TIMEZONE CONFIGURATION AND UTILITIES
# =============================================================================
# This file provides comprehensive timezone handling for the KeepUp Reminder application.
# It ensures consistent timezone operations across all components and provides
# utilities for converting between UTC (database storage) and local timezones (user display).
#
# WHAT THIS FILE DOES:
# - Manages timezone configuration from Home Assistant add-on settings
# - Provides utilities for converting between UTC and local timezones
# - Handles timezone-aware and naive datetime objects
# - Offers convenience functions for common timezone operations
# - Validates timezone names and provides common timezone lists
#
# KEY CONCEPTS:
# - All datetimes are stored in UTC in the database
# - User's timezone is used for display and input parsing
# - Naive datetimes are assumed to be in the user's configured timezone
# - Timezone configuration is loaded from Home Assistant add-on settings
# =============================================================================

# Import the necessary libraries for timezone and datetime operations
import os
import json
import pytz
import tzlocal
from datetime import datetime, timezone
from typing import Optional, Union
import logging
from .utils import normalize_timezone_name

# Set up logging for this module
logger = logging.getLogger(__name__)

class TimezoneConfig:
    """
    Centralized timezone configuration and utilities class.
    
    This class manages all timezone-related operations for the application.
    It loads configuration from Home Assistant add-on settings and provides
    methods for timezone conversion, validation, and formatting.
    """
    
    def __init__(self):
        """
        Initialize the timezone configuration.
        
        Sets up the configuration file path and loads the initial timezone settings.
        """
        self._default_timezone = None  # Cached default timezone
        self._config_file = '/data/options.json'  # Home Assistant add-on config file
        self._load_config()  # Load configuration on initialization
    
    def _load_config(self) -> None:
        """
        Load timezone configuration from Home Assistant add-on settings.
        
        This method reads the timezone setting from the add-on's configuration file.
        If the file doesn't exist or can't be read, it logs a warning and continues
        with default behavior.
        """
        try:
            if os.path.exists(self._config_file):
                with open(self._config_file, 'r') as f:
                    config = json.load(f)
                    self._default_timezone = normalize_timezone_name(
                        config.get('default_timezone')
                    )
                    logger.info(f"Loaded timezone config: {self._default_timezone}")
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as e:
            logger.warning(f"Could not load timezone config: {e}")
    
    def get_default_timezone(self) -> str:
        """
        Get the configured default timezone or fall back to system default.
        
        Returns the user-configured timezone if available, otherwise tries to
        detect the system's local timezone, and finally falls back to UTC.
        
        Returns:
            str: The timezone name (e.g., 'America/New_York', 'Europe/London', 'UTC')
        """
        if self._default_timezone:
            return self._default_timezone
        
        try:
            # Try to detect the system's local timezone
            return str(tzlocal.get_localzone())
        except (LookupError, RuntimeError, ValueError):
            # Fall back to UTC if detection fails
            return 'UTC'
    
    def get_timezone_object(self, tz_name: Optional[str] = None) -> pytz.tzinfo.BaseTzInfo:
        """
        Get a timezone object for the specified timezone name.
        
        This method creates a pytz timezone object that can be used for
        timezone-aware datetime operations.
        
        Args:
            tz_name (Optional[str]): The timezone name (e.g., 'America/New_York').
                                    If None, uses the default timezone.
        
        Returns:
            pytz.tzinfo.BaseTzInfo: A timezone object for the specified timezone
            
        Note:
            If the timezone name is invalid, falls back to UTC and logs a warning.
        """
        if not tz_name:
            tz_name = self.get_default_timezone()
        
        try:
            return pytz.timezone(tz_name)
        except Exception as e:
            logger.warning(f"Invalid timezone '{tz_name}', falling back to UTC: {e}")
            return pytz.UTC
    
    def ensure_utc_datetime(self, dt: Optional[datetime]) -> Optional[datetime]:
        """
        Ensure a datetime is timezone-aware and convert to UTC.
        
        This method handles naive datetimes by assuming they are in the default
        timezone, then converts them to UTC for consistent storage.
        
        Args:
            dt (Optional[datetime]): The datetime to convert. Can be None, naive, or timezone-aware.
        
        Returns:
            Optional[datetime]: Timezone-aware datetime in UTC, or None if input is None
        """
        if dt is None:
            return None
        
        # If the datetime is naive (no timezone info), assume it's in the default timezone
        if dt.tzinfo is None:
            local_tz = self.get_timezone_object()
            dt = local_tz.localize(dt)
        
        # Convert to UTC for consistent storage
        return dt.astimezone(timezone.utc)
    
    def local_to_utc(self, local_dt: datetime, tz_name: Optional[str] = None) -> datetime:
        """
        Convert a local datetime to UTC.
        
        This method takes a datetime that represents a time in a specific timezone
        and converts it to UTC.
        
        Args:
            local_dt (datetime): The local datetime to convert
            tz_name (Optional[str]): The timezone of the local datetime.
                                    If None, uses the default timezone.
        
        Returns:
            datetime: The datetime converted to UTC
        """
        if local_dt.tzinfo is None:
            # If naive, localize it to the specified timezone
            tz_obj = self.get_timezone_object(tz_name)
            local_dt = tz_obj.localize(local_dt)
        
        # Convert to UTC
        return local_dt.astimezone(timezone.utc)
    
    def utc_to_local(self, utc_dt: datetime, tz_name: Optional[str] = None) -> datetime:
        """
        Convert a UTC datetime to local timezone.
        
        This method takes a UTC datetime and converts it to the specified local timezone
        for display purposes.
        
        Args:
            utc_dt (datetime): The UTC datetime to convert
            tz_name (Optional[str]): The target local timezone.
                                    If None, uses the default timezone.
        
        Returns:
            datetime: The datetime converted to the local timezone
        """
        if utc_dt.tzinfo is None:
            # If naive, assume it's already in UTC
            utc_dt = utc_dt.replace(tzinfo=timezone.utc)
        
        # Convert to the local timezone
        tz_obj = self.get_timezone_object(tz_name)
        return utc_dt.astimezone(tz_obj)
    
    def format_datetime_local(self, utc_dt: datetime, tz_name: Optional[str] = None, 
                            format_str: str = "%Y-%m-%d %H:%M:%S") -> str:
        """
        Format a UTC datetime in local timezone as a string.
        
        This method converts a UTC datetime to local time and formats it as a
        human-readable string.
        
        Args:
            utc_dt (datetime): The UTC datetime to format
            tz_name (Optional[str]): The local timezone to use for display.
                                    If None, uses the default timezone.
            format_str (str): The format string for strftime (default: "%Y-%m-%d %H:%M:%S")
        
        Returns:
            str: The formatted datetime string in local time
        """
        local_dt = self.utc_to_local(utc_dt, tz_name)
        return local_dt.strftime(format_str)
    
    def parse_local_datetime(self, local_str: str, tz_name: Optional[str] = None) -> datetime:
        """
        Parse a local datetime string and return UTC datetime.
        
        This method parses a datetime string that represents a time in a local timezone
        and converts it to UTC for storage.
        
        Args:
            local_str (str): The datetime string to parse (e.g., "2024-01-01 12:00:00")
            tz_name (Optional[str]): The timezone of the input string.
                                    If None, uses the default timezone.
        
        Returns:
            datetime: The parsed datetime converted to UTC
        """
        from dateutil import parser
        
        # Parse the datetime string using dateutil (handles various formats)
        dt = parser.parse(local_str)
        
        # If the parsed datetime is naive, localize it to the specified timezone
        if dt.tzinfo is None:
            tz_obj = self.get_timezone_object(tz_name)
            dt = tz_obj.localize(dt)
        
        # Convert to UTC for storage
        return dt.astimezone(timezone.utc)
    
    def get_current_time_utc(self) -> datetime:
        """
        Get the current time in UTC.
        
        Returns:
            datetime: Current time in UTC with timezone information
        """
        return datetime.now(timezone.utc)
    
    def get_current_time_local(self, tz_name: Optional[str] = None) -> datetime:
        """
        Get the current time in the specified local timezone.
        
        Args:
            tz_name (Optional[str]): The local timezone to use.
                                    If None, uses the default timezone.
        
        Returns:
            datetime: Current time in the local timezone with timezone information
        """
        tz_obj = self.get_timezone_object(tz_name)
        return datetime.now(tz_obj)
    
    def is_valid_timezone(self, tz_name: str) -> bool:
        """
        Check if a timezone name is valid.
        
        This method validates whether a timezone name can be used with pytz.
        
        Args:
            tz_name (str): The timezone name to validate
        
        Returns:
            bool: True if the timezone is valid, False otherwise
        """
        try:
            pytz.timezone(tz_name)
            return True
        except Exception:
            return False
    
    def get_common_timezones(self) -> list:
        """
        Get a list of common timezone names.
        
        This method returns a curated list of commonly used timezones
        that can be used in user interfaces for timezone selection.
        
        Returns:
            list: List of common timezone names
        """
        return [
            'UTC',                    # Universal Coordinated Time
            'America/New_York',       # Eastern Time (US & Canada)
            'America/Chicago',        # Central Time (US & Canada)
            'America/Denver',         # Mountain Time (US & Canada)
            'America/Los_Angeles',    # Pacific Time (US & Canada)
            'Europe/London',          # British Time
            'Europe/Paris',           # Central European Time
            'Europe/Berlin',          # Central European Time
            'Asia/Tokyo',             # Japan Standard Time
            'Asia/Shanghai',          # China Standard Time
            'Australia/Sydney',       # Australian Eastern Time
        ]

# =============================================================================
# GLOBAL INSTANCE AND CONVENIENCE FUNCTIONS
# =============================================================================
# Create a global instance of the timezone configuration for easy access
# throughout the application

# Global timezone configuration instance
timezone_config = TimezoneConfig()

# =============================================================================
# CONVENIENCE FUNCTIONS
# =============================================================================
# These functions provide easy access to the timezone configuration methods
# without needing to reference the global instance directly

def get_default_timezone() -> str:
    """
    Get the default timezone name.
    
    Returns:
        str: The default timezone name
    """
    return timezone_config.get_default_timezone()

def get_timezone_object(tz_name: Optional[str] = None) -> pytz.tzinfo.BaseTzInfo:
    """
    Get a timezone object.
    
    Args:
        tz_name (Optional[str]): The timezone name. If None, uses default.
    
    Returns:
        pytz.tzinfo.BaseTzInfo: A timezone object
    """
    return timezone_config.get_timezone_object(tz_name)

def ensure_utc_datetime(dt: Optional[datetime]) -> Optional[datetime]:
    """
    Ensure a datetime is timezone-aware and convert to UTC.
    
    Args:
        dt (Optional[datetime]): The datetime to convert
    
    Returns:
        Optional[datetime]: Timezone-aware datetime in UTC
    """
    return timezone_config.ensure_utc_datetime(dt)

def local_to_utc(local_dt: datetime, tz_name: Optional[str] = None) -> datetime:
    """
    Convert a local datetime to UTC.
    
    Args:
        local_dt (datetime): The local datetime to convert
        tz_name (Optional[str]): The local timezone. If None, uses default.
    
    Returns:
        datetime: The datetime converted to UTC
    """
    return timezone_config.local_to_utc(local_dt, tz_name)

def utc_to_local(utc_dt: datetime, tz_name: Optional[str] = None) -> datetime:
    """
    Convert a UTC datetime to local timezone.
    
    Args:
        utc_dt (datetime): The UTC datetime to convert
        tz_name (Optional[str]): The target local timezone. If None, uses default.
    
    Returns:
        datetime: The datetime converted to local timezone
    """
    return timezone_config.utc_to_local(utc_dt, tz_name)

def format_datetime_local(utc_dt: datetime, tz_name: Optional[str] = None, 
                        format_str: str = "%Y-%m-%d %H:%M:%S") -> str:
    """
    Format a UTC datetime in local timezone.
    
    Args:
        utc_dt (datetime): The UTC datetime to format
        tz_name (Optional[str]): The local timezone. If None, uses default.
        format_str (str): The format string for strftime
    
    Returns:
        str: The formatted datetime string
    """
    return timezone_config.format_datetime_local(utc_dt, tz_name, format_str)

def parse_local_datetime(local_str: str, tz_name: Optional[str] = None) -> datetime:
    """
    Parse a local datetime string and return UTC datetime.
    
    Args:
        local_str (str): The datetime string to parse
        tz_name (Optional[str]): The timezone of the input string. If None, uses default.
    
    Returns:
        datetime: The parsed datetime converted to UTC
    """
    return timezone_config.parse_local_datetime(local_str, tz_name)

def get_current_time_utc() -> datetime:
    """
    Get current time in UTC.
    
    Returns:
        datetime: Current time in UTC
    """
    return timezone_config.get_current_time_utc()

def get_current_time_local(tz_name: Optional[str] = None) -> datetime:
    """
    Get current time in local timezone.
    
    Args:
        tz_name (Optional[str]): The local timezone. If None, uses default.
    
    Returns:
        datetime: Current time in local timezone
    """
    return timezone_config.get_current_time_local(tz_name)

def is_valid_timezone(tz_name: str) -> bool:
    """
    Check if a timezone name is valid.
    
    Args:
        tz_name (str): The timezone name to validate
    
    Returns:
        bool: True if the timezone is valid
    """
    return timezone_config.is_valid_timezone(tz_name)

def get_common_timezones() -> list:
    """
    Get a list of common timezone names.
    
    Returns:
        list: List of common timezone names
    """
    return timezone_config.get_common_timezones() 
