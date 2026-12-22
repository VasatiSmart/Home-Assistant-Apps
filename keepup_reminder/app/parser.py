# =============================================================================
# REMINDER TEXT PARSER
# =============================================================================
# 
# WHAT THIS FILE DOES:
# - Converts natural language text into structured reminder data
# - Extracts due dates, times, and recurrence patterns from text
# - Identifies people and tags mentioned in reminder text
# - Determines priority, difficulty, and other reminder properties
# - Handles timezone-aware datetime parsing
#
# PARSER FEATURES:
# - Recognizes date/time expressions: "tomorrow", "next Friday", "3 days from now"
# - Supports written numbers: "remind John to call in three hours"
# - Recurrence patterns: "daily", "every Monday", "monthly"
# - Person and tag detection: "remind John to work on project_tag"
# - Priority keywords: "urgent", "high priority", "asap"
# - Followup settings: Automatically enables followups for reminders with due dates
# - Intelligent title extraction: Removes parsed elements to create clean titles
#
# EXAMPLES:
# "Buy milk tomorrow" -> title: "Buy milk", due_date: tomorrow 9:00 AM
# "Remind John to call urgently in 3 days" -> person: John, priority: high, due_date: in 3 days
# "Review project weekly every Monday" -> tag: project, recurring: weekly on Monday
#
# TIMEZONE HANDLING:
# - Uses user-configured timezone from Home Assistant settings
# - Can override with browser-provided timezone
# - Stores all dates as UTC in the database
# - Properly converts between user's local time and UTC
#
# =============================================================================

# Parser.py - With support for written numbers and better time handling
import re
import unicodedata
import asyncio
import logging
import dateparser
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Tuple, Optional
from sqlalchemy.orm import Session
from . import models
import tzlocal
import json
import pytz
from .utils import normalize_timezone_name

_LOGGER = logging.getLogger(__name__)

def get_config_timezone() -> str:
    """
    Get system timezone with fallback to UTC.
    
    This tries to detect the system's configured timezone using tzlocal,
    which checks environment variables and system settings.
    
    Returns:
        str: Timezone name (e.g., 'America/New_York', 'UTC')
    """
    try:
        return str(tzlocal.get_localzone())
    except (OSError, ValueError, RuntimeError, LookupError):
        return 'UTC'

def get_user_configured_timezone() -> str:
    """
    Load the user-configured default timezone from Home Assistant addon settings.
    
    Reads the timezone from /data/options.json which is set by the user
    in the Home Assistant add-on configuration UI.
    
    Returns:
        str: User's configured timezone, or system timezone if not set
    """
    try:
        # Home Assistant Addon config is usually at /data/options.json
        with open('/data/options.json') as f:
            config = json.load(f)
            tz = config.get('default_timezone')
            if tz:
                return normalize_timezone_name(tz)
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        pass
    # If not set or error, fall back to system timezone
    return get_config_timezone()

class ReminderParser:
    WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
    
    # Mapping of written numbers to integers (for converting "three" to 3)
    # This allows users to say "remind in three hours" instead of "in 3 hours"
    WRITTEN_NUMBERS = {
        'zero': 0, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5,
        'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10,
        'eleven': 11, 'twelve': 12, 'thirteen': 13, 'fourteen': 14, 'fifteen': 15,
        'sixteen': 16, 'seventeen': 17, 'eighteen': 18, 'nineteen': 19, 'twenty': 20,
        'thirty': 30, 'forty': 40, 'fifty': 50, 'sixty': 60, 'seventy': 70,
        'eighty': 80, 'ninety': 90
    }
    
    def __init__(self, db: Session, timezone: Optional[str] = None, debug: bool = True):
        """
        Initialize the reminder parser.
        
        Args:
            db (Session): SQLAlchemy database session for querying people and tags
            timezone (Optional[str]): Override timezone (usually from browser).
                                    If None, uses user-configured default timezone
            debug (bool): Enable debug logging output
        """
        self.db = db
        self.debug = debug
        # Use provided timezone (browser), else user-configured default
        self.timezone = timezone if timezone is not None else get_user_configured_timezone()
        self._load_entities()
        self.log(f"Parser initialized with timezone: {self.timezone}")

    def _normalize_text(self, text: str) -> str:
        """Normalize transcript noise without destroying meaning."""
        if text is None:
            return ""
        text = unicodedata.normalize("NFKC", str(text))
        text = text.replace("\u00a0", " ").replace("\u200b", " ")
        text = text.strip().strip("\"'`“”‘’")
        text = re.sub(r"^[\-\*•]+\s*", "", text)
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"^(?:yeah|yep|yes|ok|okay|sure|yup|uh huh|uh-huh|mmh?m|please|pls|just|add|set|make it)\b[\s,;:.-]*", "", text, flags=re.IGNORECASE)
        return text.strip().strip("\"'`“”‘’")

    def _candidate_phrases(self, text: str) -> List[str]:
        """Split dirty freeform text into likely entity candidates."""
        normalized = self._normalize_text(text)
        if not normalized:
            return []
        normalized = normalized.replace("\n", ",")
        parts = [p.strip() for p in re.split(r"\s*(?:,|;|/|\\|&|\+|\band\b)\s*", normalized, flags=re.IGNORECASE) if p.strip()]
        cleaned = []
        for part in parts:
            part = re.sub(r"^(?:tags?|people?|person|due date|deadline)\s*[:\-]?\s*", "", part, flags=re.IGNORECASE).strip()
            if part:
                cleaned.append(part)
        return cleaned

    def _tag_windows(self, text: str) -> List[str]:
        """Build short word windows for comma-free tag matching."""
        normalized = self._normalize_text(text).lower()
        if not normalized:
            return []

        # Remove obvious date/time noise and helper words first.
        normalized = re.sub(
            r'\b(?:remind|me|to|for|the|a|an|and|or|add|set|tag|tags|person|people|due|date|deadline|around|about|approximately|approx\.?|ish|tomorrow|today|tonight|morning|afternoon|evening|next|this|at|in|on|by|before|after|noon|midnight|week|weeks|day|days|hour|hours|minute|minutes|am|pm|a\.m\.|p\.m\.|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b',
            ' ',
            normalized,
            flags=re.IGNORECASE,
        )
        normalized = re.sub(r'\s+', ' ', normalized).strip()
        if not normalized:
            return []

        tokens = [tok for tok in normalized.split(' ') if tok]
        if not tokens:
            return []

        windows = []
        for size in range(1, min(4, len(tokens) + 1)):
            for idx in range(0, len(tokens) - size + 1):
                windows.append(' '.join(tokens[idx:idx + size]))
        return windows

    @classmethod
    def _ampm_pattern(cls) -> str:
        """Match am/pm tokens with dots or spaces, e.g. `pm`, `p.m.`, `p m`."""
        return r'(?:a\.?\s*m\.?|p\.?\s*m\.?)'

    @staticmethod
    def _normalize_ampm_token(ampm: Optional[str]) -> Optional[str]:
        """Normalize an am/pm token to `a` or `p` so the parsers share one rule."""
        if not ampm:
            return None
        token = re.sub(r'[\s\.]+', '', str(ampm).lower())
        if token.startswith('a'):
            return 'a'
        if token.startswith('p'):
            return 'p'
        return None

    def _strip_datetime_noise(self, text: str) -> str:
        """Remove obvious time/date phrases before tag matching."""
        normalized = self._normalize_text(text)
        if not normalized:
            return ""

        ampm = self._ampm_pattern()
        weekdays = r'(?:' + '|'.join(self.WEEKDAYS) + r')'
        day_parts = r'(?:morning|afternoon|evening|tonight)'
        relative_words = r'(?:today|tomorrow|this|next|later today|soon|tonight|morning|afternoon|evening|noon|midnight|after lunch|around lunch|after work|before work)'

        noise_patterns = [
            rf'\b(?:today|tomorrow)(?:\s+at)?\s+\d{{1,2}}:\d{{2}}(?:\s*{ampm})?(?=\s|$|[^\w])',
            rf'\b(?:today|tomorrow)(?:\s+at)?\s+\d{{1,2}}(?!\d)(?!:)(?:\s*{ampm})?(?=\s|$|[^\w])',
            rf'\b(?:next|this)?\s*{weekdays}(?:\s+at)?\s+\d{{1,2}}:\d{{2}}(?:\s*{ampm})?(?=\s|$|[^\w])',
            rf'\b(?:next|this)?\s*{weekdays}(?:\s+at)?\s+\d{{1,2}}(?!\d)(?!:)(?:\s*{ampm})?(?=\s|$|[^\w])',
            rf'\b(?:next|this)?\s*{weekdays}\s+{day_parts}\b',
            rf'\b(?:this|today|tomorrow)\s+{day_parts}\b',
            rf'\b(?:in\s+\d+\s+(?:minutes?|hours?|days?|weeks?)|in an?\s+(?:minute|hour|day|week)|in an?other\s+(?:minute|hour|day|week)|in a bit|in a little while|later today)\b',
            rf'\b{relative_words}\b',
        ]

        for pattern in noise_patterns:
            normalized = re.sub(pattern, ' ', normalized, flags=re.IGNORECASE)

        normalized = re.sub(r'\s+', ' ', normalized).strip()
        return normalized

    def _find_fuzzy_entity(self, candidates: List[str], entities: List, aliases: List, kind: str):
        """Find the best fuzzy entity match from a few dirty candidates."""
        import difflib

        best_match = None
        best_ratio = 0.0

        for candidate in candidates:
            candidate_l = candidate.lower().strip()
            if not candidate_l:
                continue
            for entity in entities:
                entity_name = entity.name.lower()
                ratio = difflib.SequenceMatcher(None, candidate_l, entity_name).ratio()
                if ratio > best_ratio and ratio > 0.82:
                    best_match = entity
                    best_ratio = ratio
            for alias in aliases:
                alias_name = alias.name.lower()
                ratio = difflib.SequenceMatcher(None, candidate_l, alias_name).ratio()
                if ratio > best_ratio and ratio > 0.82:
                    best_match = alias.person if kind == "person" else alias.tag
                    best_ratio = ratio

        return best_match
        
    def log(self, msg: str) -> None:
        """
        Print debug messages if debugging is enabled.
        
        Args:
            msg (str): The message to print
        """
        if self.debug:
            _LOGGER.debug("[PARSER_DEBUG] %s", msg)
    
    def _load_entities(self) -> None:
        """
        Load people, person aliases, tags, and tag aliases from the database.
        
        This loads all the entities that the parser will recognize in reminder text.
        For example, if there's a person named "John" with alias "Johnny",
        the parser will recognize both "John" and "Johnny" as the same person.
        
        On error, initializes empty lists to allow parser to continue functioning.
        """
        try:
            # Load entities
            self.people = self.db.query(models.Person).all()
            self.person_aliases = self.db.query(models.PersonAlias).all()
            self.tags = self.db.query(models.Tag).all()
            self.tag_aliases = self.db.query(models.TagAlias).all()
            
            # Debug loaded entities
            self.log(f"Loaded {len(self.people)} people: {[p.name for p in self.people]}")
            self.log(f"Loaded {len(self.tags)} tags: {[t.name for t in self.tags]}")
        except Exception as e:
            self.log(f"Error loading entities: {str(e)}")
            self.people = []
            self.person_aliases = []
            self.tags = []
            self.tag_aliases = []
    
    def parse(self, text: str) -> Tuple[Dict, str]:
        """Parse text into structured reminder data"""
        # Handle None or empty text
        text = self._normalize_text(text)
        if text is None or text.strip() == '' or text.lower() == 'none':
            return {
                "title": "Reminder",
                "description": None,
                "parsed_text": None,
                "due_date": None,
                "color": "#FF6F1F",
                "priority": "normal",
                "is_recurring": False,
                "rrule": None,
                "completed": False,
                "tag_ids": [],
                "person_ids": [],
                "follow_up_interval_minutes": None,
                "follow_up_duration_minutes": None
            }, "Empty reminder"
        
        original_text = text
        self.log(f"Original text: '{original_text}'")
        
        # Step 1: Check if text starts with "remind [person]" pattern
        remind_person_pattern = self._check_remind_person_pattern(text)
        
        # Step 2: Clean common prefixes (but keep track of what was removed)
        cleaned_text, removed_prefix = self._remove_prefixes(text)
        cleaned_text = self._normalize_text(cleaned_text)
        self.log(f"After prefix removal: '{cleaned_text}' (Removed: '{removed_prefix}')")
        
        # Step 3: Find entities
        people = self._find_people(cleaned_text)
        tags = self._find_tags(cleaned_text)
        self.log(f"Found people: {[p.name for p in people]}")
        self.log(f"Found tags: {[t.name for t in tags]}")
        
        # Step 4: Find date/time and recurrence
        due_date, date_text = self._find_datetime(cleaned_text)
        rrule, recurrence_text = self._find_recurrence(cleaned_text)
        self.log(f"Due date: {due_date}, From: '{date_text}'")
        self.log(f"Recurrence: {rrule}, From: '{recurrence_text}'")
        
        # Step 5: Extract title following the specific rules
        title = self._extract_title_with_rules(
            cleaned_text, 
            people, 
            tags, 
            date_text, 
            recurrence_text,
            remind_person_pattern
        )
        
        self.log(f"Title after rule-based extraction: '{title}'")
        
        # Step 6: Cleanup title (fixing issues like ending with "at")
        title = self._cleanup_title(title)
        self.log(f"Final cleaned title: '{title}'")
        
        # Step 7: Get default followup settings if due date is present
        follow_up_interval_minutes = None
        follow_up_duration_minutes = None
        if due_date:
            try:
                # Get default followup settings from database
                default_followup_enabled = self.db.query(models.Settings).filter(
                    models.Settings.key == 'default_followup_enabled'
                ).first()
                
                if default_followup_enabled and default_followup_enabled.value == 'true':
                    # Get default interval
                    default_interval = self.db.query(models.Settings).filter(
                        models.Settings.key == 'default_followup_interval_minutes'
                    ).first()
                    if default_interval:
                        follow_up_interval_minutes = int(default_interval.value)
                    
                    # Get default duration
                    default_duration = self.db.query(models.Settings).filter(
                        models.Settings.key == 'default_followup_duration_minutes'
                    ).first()
                    if default_duration:
                        follow_up_duration_minutes = int(default_duration.value)
                    
                    self.log(f"Applied default followup settings: interval={follow_up_interval_minutes}, duration={follow_up_duration_minutes}")
            except Exception as e:
                self.log(f"Error getting default followup settings: {e}")
        
        # Create reminder data
        reminder_data = {
            "title": title,
            "description": None,
            "parsed_text": original_text,
            "due_date": due_date.isoformat() if due_date else None,
            "color": "#FF6F1F",
            "priority": self._extract_priority(text),
            "is_recurring": bool(rrule),
            "rrule": rrule,
            "completed": False,
            "tag_ids": [t.id for t in tags],
            "person_ids": [p.id for p in people],
            "follow_up_interval_minutes": follow_up_interval_minutes,
            "follow_up_duration_minutes": follow_up_duration_minutes
        }
        
        # Create summary
        summary = self._generate_summary(title, people, due_date, rrule, tags)
        
        return reminder_data, summary
    
    def _convert_written_number(self, text: str) -> int:
        """Convert written numbers like 'three' to integers"""
        text = text.lower().strip()
        
        # Direct lookup for simple numbers
        if text in self.WRITTEN_NUMBERS:
            return self.WRITTEN_NUMBERS[text]
            
        # Handle compound numbers like "twenty two"
        parts = text.split()
        if len(parts) == 2:
            if parts[0] in self.WRITTEN_NUMBERS and parts[1] in self.WRITTEN_NUMBERS:
                if self.WRITTEN_NUMBERS[parts[0]] % 10 == 0:  # tens place
                    return self.WRITTEN_NUMBERS[parts[0]] + self.WRITTEN_NUMBERS[parts[1]]
        
        # Return original if not recognized
        raise ValueError(f"Could not convert '{text}' to a number")
    
    def _check_remind_person_pattern(self, text: str) -> Dict:
        """Check if text starts with 'remind [person]' pattern"""
        result = {
            'found': False,
            'person': None,
            'prefix': ''
        }
        
        # Handle None or empty text
        if text is None or text == 'None' or text.strip() == '':
            return result
        
        # Check different variations of the remind pattern
        remind_patterns = [
            r'^remind\s+([A-Za-z]+)\s+(?:to|that)\s+',
            r'^remind\s+([A-Za-z]+)\s+',
            r'^please\s+remind\s+([A-Za-z]+)\s+(?:to|that)\s+',
            r'^can\s+you\s+remind\s+([A-Za-z]+)\s+(?:to|that)\s+'
        ]
        
        for pattern in remind_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                person_name = match.group(1)
                
                # Check if this matches any known person
                for person in self.people:
                    if person_name.lower() == person.name.lower() or person_name.lower() == person.name.split()[0].lower():
                        result['found'] = True
                        result['person'] = person
                        result['prefix'] = match.group(0)
                        self.log(f"Found 'remind person' pattern: {result['prefix']}")
                        return result
                        
                # Check aliases
                for alias in self.person_aliases:
                    if person_name.lower() == alias.name.lower():
                        result['found'] = True
                        result['person'] = alias.person
                        result['prefix'] = match.group(0)
                        self.log(f"Found 'remind person' pattern with alias: {result['prefix']}")
                        return result
        
        return result
    
    def _remove_prefixes(self, text: str) -> Tuple[str, str]:
        """Remove common prefixes and return both cleaned text and what was removed"""
        normalized = self._normalize_text(text)
        prefix_patterns = [
            r'^(?:please\s+)?remind(?:\s+me)?\s+(?:to\s+)?',
            r'^(?:please\s+)?could\s+you\s+remind(?:\s+me)?\s+(?:to\s+)?',
            r'^(?:please\s+)?can\s+you\s+remind(?:\s+me)?\s+(?:to\s+)?',
            r'^set\s+(?:a\s+)?reminder\s+(?:to\s+)?',
            r'^add\s+(?:a\s+)?reminder\s+(?:to\s+)?',
        ]

        for pattern in prefix_patterns:
            match = re.match(pattern, normalized, flags=re.IGNORECASE)
            if match:
                return normalized[match.end():], match.group(0)

        return normalized, ""
    
    def _find_people(self, text: str) -> List[models.Person]:
        """Find people mentioned in text"""
        found_people = []
        lower_text = self._normalize_text(text).lower()
        candidates = self._candidate_phrases(text)
        
        # Direct name matching with word boundaries
        for person in self.people:
            person_name_lower = person.name.lower()
            if re.search(r'\b' + re.escape(person_name_lower) + r'\b', lower_text):
                self.log(f"Found person by boundary match: {person.name}")
                found_people.append(person)
                continue
                
            # First name matching for multi-word names
            if ' ' in person.name:
                first_name = person.name.split()[0].lower()
                if re.search(r'\b' + re.escape(first_name) + r'\b', lower_text):
                    self.log(f"Found person by first name: {person.name}")
                    found_people.append(person)
                    continue
        
        # Alias matching
        for alias in self.person_aliases:
            # Skip if we already found this person
            if alias.person in found_people:
                continue
                
            alias_name_lower = alias.name.lower()
            if re.search(r'\b' + re.escape(alias_name_lower) + r'\b', lower_text):
                self.log(f"Found person by alias boundary match: {alias.person.name}")
                found_people.append(alias.person)

        if not found_people and candidates:
            fuzzy = self._find_fuzzy_entity(candidates, self.people, self.person_aliases, "person")
            if fuzzy:
                self.log(f"Found person by fuzzy candidate match: {fuzzy.name}")
                found_people.append(fuzzy)
        
        return found_people
    
    def _find_tags(self, text: str) -> List[models.Tag]:
        """Find tags mentioned in text"""
        found_tags = []
        tag_text = self._strip_datetime_noise(text)
        lower_text = self._normalize_text(tag_text).lower()
        candidates = self._candidate_phrases(tag_text)
        windows = self._tag_windows(tag_text)
        
        # Direct tag matching with word boundaries
        for tag in self.tags:
            tag_name_lower = tag.name.lower()
            if re.search(r'\b' + re.escape(tag_name_lower) + r'\b', lower_text):
                self.log(f"Found tag by boundary match: {tag.name}")
                found_tags.append(tag)
                continue
        
        # Alias matching with word boundaries
        for alias in self.tag_aliases:
            # Skip if we already found this tag
            if alias.tag in found_tags:
                continue
                
            alias_name_lower = alias.name.lower()
            if re.search(r'\b' + re.escape(alias_name_lower) + r'\b', lower_text):
                self.log(f"Found tag by alias boundary match: {alias.tag.name}")
                found_tags.append(alias.tag)

        if not found_tags and candidates:
            fuzzy = self._find_fuzzy_entity(candidates, self.tags, self.tag_aliases, "tag")
            if fuzzy:
                self.log(f"Found tag by fuzzy candidate match: {fuzzy.name}")
                found_tags.append(fuzzy)

        if not found_tags and windows:
            for window in windows:
                if len(window) < 2:
                    continue
                for tag in self.tags:
                    if window == tag.name.lower():
                        self.log(f"Found tag by window exact match: {tag.name}")
                        found_tags.append(tag)
                        break
                if found_tags:
                    break
                for alias in self.tag_aliases:
                    if window == alias.name.lower():
                        self.log(f"Found tag by window alias match: {alias.tag.name}")
                        found_tags.append(alias.tag)
                        break
                if found_tags:
                    break
            if not found_tags:
                fuzzy = self._find_fuzzy_entity(windows, self.tags, self.tag_aliases, "tag")
                if fuzzy:
                    self.log(f"Found tag by fuzzy window match: {fuzzy.name}")
                    found_tags.append(fuzzy)
        
        return found_tags
    
    def _find_datetime(self, text: str) -> Tuple[Optional[datetime], str]:
        """Find date/time in text with enhanced pattern recognition"""
        # Pre-process to convert written numbers to digits
        processed_text = self._preprocess_text_numbers(text)
        if processed_text != text:
            self.log(f"Preprocessed text with number conversion: '{processed_text}'")
            text = processed_text

        # Strip vague filler that often appears in speech-to-text output.
        text = re.sub(r'\b(?:around|about|approximately|approx\.?|ish|somewhere around)\b', ' ', text, flags=re.IGNORECASE)
        text = re.sub(r'\s+', ' ', text).strip()

        # Spoken shorthand such as "3ish" or "3 pm-ish".
        text = re.sub(r'\b(\d{1,2})\s*ish\b', r'\1', text, flags=re.IGNORECASE)
        ampm = self._ampm_pattern()
        text = re.sub(rf'\b(\d{{1,2}})\s*({ampm})\s*ish\b', r'\1 \2', text, flags=re.IGNORECASE)
            
        # Try to get the timezone object
        try:
            local_tz = pytz.timezone(self.timezone)
        except Exception as e:
            self.log(f"Error with timezone {self.timezone}, falling back to UTC: {e}")
            local_tz = pytz.UTC
            
        self.log(f"Using timezone for datetime parsing: {local_tz}")
        
        # First try direct time patterns
        weekdays = r'(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)'
        time_patterns = [
            # Relative day + explicit time phrases
            (rf'\b(?P<day>today|tomorrow)\s+(?:at\s+)?(?P<hour>\d{{1,2}}):(?P<minute>\d{{2}})(?:\s*(?P<ampm>{ampm}))?(?=\s|$|[^\w])',
             lambda m: self._parse_relative_day_time(m.group('day'), m.group('hour'), m.group('minute'), m.group('ampm'))),
            (rf'\b(?P<day>today|tomorrow)\s+(?:at\s+)?(?P<hour>\d{{1,2}})(?!\d)(?!:)(?:\s*(?P<ampm>{ampm}))?(?=\s|$|[^\w])',
             lambda m: self._parse_relative_day_time(m.group('day'), m.group('hour'), '0', m.group('ampm'))),
            (r'\b(later today)\b', lambda m: self._parse_later_today()),

            # Weekday + part-of-day and explicit time should win before bare weekday parsing.
            (rf'\b(?:next|this)?\s*({weekdays})\s+(morning|afternoon|evening|tonight)\b',
             lambda m: self._parse_weekday_part_of_day(m.group(1), m.group(2), 'next' if 'next' in m.group(0).lower() else 'this')),

            # Times with colon
            (rf'\b(?:next|this)?\s*(?P<day>{weekdays})\s+(?:at\s+)?(?P<hour>\d{{1,2}}):(?P<minute>\d{{2}})(?:\s*(?P<ampm>{ampm}))?(?=\s|$|[^\w])',
             lambda m: self._parse_weekday_time(m.group('day'), m.group('hour'), m.group('minute'), m.group('ampm'), 'next' if 'next' in m.group(0).lower() else 'this')),
            (rf'\b(?:next|this)?\s*(?P<day>{weekdays})\s+(?:at\s+)?(?P<hour>\d{{1,2}})(?!\d)(?!:)(?:\s*(?P<ampm>{ampm}))?(?=\s|$|[^\w])',
             lambda m: self._parse_weekday_time(m.group('day'), m.group('hour'), '0', m.group('ampm'), 'next' if 'next' in m.group(0).lower() else 'this')),

            # Bare weekday phrases (defaults to 9am local time)
            (rf'\b(?:next|this)?\s*({weekdays})\b',
             lambda m: self._parse_weekday_only(m.group(1), 'next' if 'next' in m.group(0).lower() else 'this')),

            # Day-part phrases without an explicit weekday default to today/tomorrow depending on the word.
            (r'\b(today|tomorrow|this)\s+(morning|afternoon|evening|tonight)\b',
             lambda m: self._parse_part_of_day(m.group(1), m.group(2))),
            (rf'at (?P<hour>\d{{1,2}}):(?P<minute>\d{{2}})(?:\s*(?P<ampm>{ampm}))?(?=\s|$|[^\w])', lambda m: self._parse_time(m.group('hour'), m.group('minute'), m.group('ampm'))),
            (rf'(?P<hour>\d{{1,2}}):(?P<minute>\d{{2}})(?:\s*(?P<ampm>{ampm}))?(?=\s|$|[^\w])', lambda m: self._parse_time(m.group('hour'), m.group('minute'), m.group('ampm'))),
            
            # Standalone times (like "at 5" or just "5"). Do not steal the
            # number from a relative duration such as "in 2 minutes"; those
            # phrases are handled by relative_patterns below.
            (rf'at (?P<hour>\d{{1,2}})(?!\d)(?!:)(?:\s*(?P<ampm>{ampm}))?(?!\s*(?:minutes?|hours?|days?|weeks?)\b)(?=\s|$|[^\w])', lambda m: self._parse_time(m.group('hour'), "0", m.group('ampm'))),
            (rf'\b(?P<hour>\d{{1,2}})(?!\d)(?!:)(?:\s*(?P<ampm>{ampm}))?(?!\s*(?:minutes?|hours?|days?|weeks?)\b)(?=\s|$|[^\w])', lambda m: self._parse_time(m.group('hour'), "0", m.group('ampm'))),
            
            # Times without colon (like "530am" or "1130pm")
            (rf'at (?P<digits>\d{{3,4}})(?:\s*(?P<ampm>{ampm}))(?=\s|$|[^\w])', lambda m: self._parse_time_without_colon(m.group('digits'), m.group('ampm'))),
            (rf'\b(?P<digits>\d{{3,4}})(?:\s*(?P<ampm>{ampm}))(?=\s|$|[^\w])', lambda m: self._parse_time_without_colon(m.group('digits'), m.group('ampm'))),
            
            # Special times
            (r'at (noon|midnight)', lambda m: self._parse_special_time(m.group(1))),
            (r'\b(noon|midnight)\b', lambda m: self._parse_special_time(m.group(1))),
            # Next weekday patterns
            (r'next (monday|tuesday|wednesday|thursday|friday|saturday|sunday)', 
             lambda m: self._parse_next_weekday(m.group(1))),
            (r'this (monday|tuesday|wednesday|thursday|friday|saturday|sunday)', 
             lambda m: self._parse_this_weekday(m.group(1))),
            (r'\b(after lunch|around lunch|after work|before work)\b', lambda m: self._parse_common_daypart(m.group(1))),
        ]
        
        for pattern, handler in time_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                try:
                    dt = handler(match)
                    self.log(f"Parsed time: {dt} from '{match.group(0)}'")
                    return dt, match.group(0)
                except Exception as e:
                    self.log(f"Error parsing time: {e}")
        
        # Try relative times - EXPANDED to include minutes and singular forms
        relative_patterns = [
            # Very short human follow-ups
            (r'\bin a bit\b', lambda m: self._relative_time_fixed(minutes=15)),
            (r'\bin a little while\b', lambda m: self._relative_time_fixed(minutes=30)),
            (r'\bsoon\b', lambda m: self._relative_time_fixed(minutes=30)),

            # Minutes expressions
            (r'in (\d+) minutes?', lambda m: self._relative_time_fixed(minutes=int(m.group(1)))),
            (r'in a minute', lambda m: self._relative_time_fixed(minutes=1)),
            (r'in an?other minute', lambda m: self._relative_time_fixed(minutes=1)),
            (r'(\d+) minutes?', lambda m: self._relative_time_fixed(minutes=int(m.group(1)))),
            
            # Hours expressions
            (r'in (\d+) hours?', lambda m: self._relative_time_fixed(hours=int(m.group(1)))),
            (r'in an? hour', lambda m: self._relative_time_fixed(hours=1)),
            (r'in an?other hour', lambda m: self._relative_time_fixed(hours=1)),
            (r'(\d+) hours?', lambda m: self._relative_time_fixed(hours=int(m.group(1)))),
            
            # Days expressions
            (r'in (\d+) days?', lambda m: self._relative_time_fixed(days=int(m.group(1)))),
            (r'in a day', lambda m: self._relative_time_fixed(days=1)),
            (r'in an?other day', lambda m: self._relative_time_fixed(days=1)),
            (r'(\d+) days?', lambda m: self._relative_time_fixed(days=int(m.group(1)))),
            
            # Weeks expressions
            (r'in (\d+) weeks?', lambda m: self._relative_time_fixed(weeks=int(m.group(1)))),
            (r'in a week', lambda m: self._relative_time_fixed(weeks=1)),
            (r'in an?other week', lambda m: self._relative_time_fixed(weeks=1)),
            (r'(\d+) weeks?', lambda m: self._relative_time_fixed(weeks=int(m.group(1)))),
            
            # Common words
            (r'\btomorrow\b', lambda m: self._relative_time_fixed(days=1)),
            (r'\btonight\b', lambda m: self._tonight_time_fixed()),
        ]
        
        for pattern, handler in relative_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                try:
                    dt = handler(match)
                    self.log(f"Parsed relative time: {dt} from '{match.group(0)}'")
                    return dt, match.group(0)
                except Exception as e:
                    self.log(f"Error parsing relative time: {e}")
        
        # If all else fails, try dateparser
        settings = {
            'PREFER_DATES_FROM': 'future',
            'RETURN_AS_TIMEZONE_AWARE': True,
            'TIMEZONE': self.timezone,
            'RELATIVE_BASE': datetime.now(local_tz)
        }
        
        dt = dateparser.parse(text, settings=settings)
        if dt:
            # Make sure it's UTC
            if dt.tzinfo != timezone.utc:
                dt = dt.astimezone(timezone.utc)
                
            self.log(f"Parsed date with dateparser: {dt}")
            return dt, self._fallback_date_text(text)
        
        return None, ""
    
    def _preprocess_text_numbers(self, text: str) -> str:
        """Replace written numbers with digits"""
        # Create regex pattern for all written numbers
        written_numbers = '|'.join(self.WRITTEN_NUMBERS.keys())
        pattern = r'\b(' + written_numbers + r')\b'
        
        def replace_number(match):
            number_word = match.group(1).lower()
            if number_word in self.WRITTEN_NUMBERS:
                return str(self.WRITTEN_NUMBERS[number_word])
            return match.group(0)
        
        # First pass - replace simple numbers
        result = re.sub(pattern, replace_number, text, flags=re.IGNORECASE)
        
        # Second pass - handle compound numbers like "twenty two"
        compound_pattern = r'\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\s+(one|two|three|four|five|six|seven|eight|nine)\b'
        
        def replace_compound_number(match):
            tens = match.group(1).lower()
            ones = match.group(2).lower()
            if tens in self.WRITTEN_NUMBERS and ones in self.WRITTEN_NUMBERS:
                total = self.WRITTEN_NUMBERS[tens] + self.WRITTEN_NUMBERS[ones]
                return str(total)
            return match.group(0)
            
        result = re.sub(compound_pattern, replace_compound_number, result, flags=re.IGNORECASE)
        
        return result
    
    def _get_local_timezone(self) -> pytz.tzinfo.BaseTzInfo:
        """Get the timezone object safely"""
        try:
            # Clean up the timezone string - remove any extra formatting
            tz_str = self.timezone.strip()
            
            # Handle malformed timezone strings like "UTC-06:00 - America/Chicago"
            if ' - ' in tz_str:
                # Extract the actual timezone name after the dash
                tz_str = tz_str.split(' - ')[-1]
            
            # Remove any UTC offset prefix
            if tz_str.startswith('UTC'):
                # Try to extract a standard timezone name
                if 'America/' in tz_str or 'Europe/' in tz_str or 'Asia/' in tz_str or 'Australia/' in tz_str:
                    # Extract the timezone name
                    parts = tz_str.split()
                    for part in parts:
                        if '/' in part:
                            tz_str = part
                            break
                else:
                    # Fall back to a common timezone based on the offset
                    if '-05:00' in tz_str:
                        tz_str = 'America/New_York'
                    elif '-06:00' in tz_str:
                        tz_str = 'America/Chicago'
                    elif '-08:00' in tz_str or '-07:00' in tz_str:
                        tz_str = 'America/Los_Angeles'
                    else:
                        tz_str = 'UTC'
            
            return pytz.timezone(tz_str)
        except Exception as e:
            self.log(f"Error with timezone {self.timezone}, falling back to UTC: {e}")
            return pytz.UTC

    @staticmethod
    def _time_for_part_of_day(part_of_day: str) -> Tuple[int, int]:
        """Map a loose part-of-day phrase to a concrete local time."""
        time_map = {
            'morning': (9, 0),
            'afternoon': (15, 0),
            'evening': (18, 0),
            'tonight': (20, 0),
        }
        return time_map.get(part_of_day.lower(), (9, 0))

    def _utc_datetime_from_local(self, local_tz, year: int, month: int, day: int, hour: int, minute: int, *, roll_forward_if_passed: bool = False) -> datetime:
        """Build a timezone-aware UTC datetime from local calendar components."""
        local_now = datetime.now(local_tz)
        local_time = datetime(
            year=year,
            month=month,
            day=day,
            hour=hour,
            minute=minute,
            second=0,
            microsecond=0,
        )
        local_time = local_tz.localize(local_time)
        if roll_forward_if_passed and local_time <= local_now:
            local_time = local_time + timedelta(days=1)
        return local_time.astimezone(timezone.utc)

    @staticmethod
    def _fallback_date_text(text: str) -> str:
        """Return a short date-like fragment for title cleanup after dateparser fallback."""
        match = re.search(r'\b(?:today|tomorrow|tonight|later today|next|this|on|at)\b(?:\s+\w+){0,3}', text, re.IGNORECASE)
        return match.group(0) if match else text[:20]
    
    def _parse_time_without_colon(self, time_str: str, ampm: Optional[str]) -> datetime:
        """Parse times without colons like '530am' or '1130pm'"""
        # Handle times like 530am -> 5:30am or 1130pm -> 11:30pm
        time_digits = time_str.strip()
        
        if len(time_digits) == 3:  # e.g., 530 -> 5:30
            hour = int(time_digits[0])
            minute = int(time_digits[1:])
        elif len(time_digits) == 4:  # e.g., 1130 -> 11:30
            hour = int(time_digits[0:2])
            minute = int(time_digits[2:])
        else:
            raise ValueError(f"Unexpected time format: {time_str}")
            
        # Handle am/pm
        token = self._normalize_ampm_token(ampm)
        if token == 'p' and hour < 12:
            hour += 12
        elif token == 'a' and hour == 12:
            hour = 0
            
        self.log(f"Parsed time without colon: {time_digits} {ampm} -> {hour}:{minute}")
            
        # Use the parser's timezone
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        return self._utc_datetime_from_local(
            local_tz,
            now.year,
            now.month,
            now.day,
            hour,
            minute,
            roll_forward_if_passed=True,
        )
    
    def _parse_time(self, hour_str: str, minute_str: Optional[str], ampm: Optional[str]) -> datetime:
        """Parse time components into a timezone-aware UTC datetime"""
        hour = int(hour_str)
        minute = int(minute_str) if minute_str else 0
        
        # Handle am/pm
        token = self._normalize_ampm_token(ampm)
        if token == 'p' and hour < 12:
            hour += 12
        elif token == 'a' and hour == 12:
            hour = 0
            
        # Use the parser's timezone
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        return self._utc_datetime_from_local(
            local_tz,
            now.year,
            now.month,
            now.day,
            hour,
            minute,
            roll_forward_if_passed=True,
        )
    
    def _parse_special_time(self, time_word: str) -> datetime:
        """Parse special time words like noon/midnight"""
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        if time_word.lower() == 'noon':
            hour, minute = 12, 0
        else:  # midnight
            hour, minute = 0, 0
            now += timedelta(days=1)
        return self._utc_datetime_from_local(local_tz, now.year, now.month, now.day, hour, minute)

    def _parse_part_of_day(self, day_word: str, part_of_day: str) -> datetime:
        """Parse loose day-part phrases like 'tomorrow morning' or 'this evening'."""
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)

        if day_word.lower() == 'tomorrow':
            base_day = now.date() + timedelta(days=1)
        else:
            base_day = now.date()

        hour, minute = self._time_for_part_of_day(part_of_day)
        return self._utc_datetime_from_local(local_tz, base_day.year, base_day.month, base_day.day, hour, minute)

    def _parse_weekday_part_of_day(self, day_name: str, part_of_day: str, modifier: str) -> datetime:
        """Parse phrases like 'Friday afternoon' or 'next Tuesday evening'."""
        target_day = self.WEEKDAYS.index(day_name.lower())
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        today = now.weekday()
        days_ahead = (target_day - today) % 7
        if modifier == 'next':
            days_ahead = days_ahead or 7
        else:
            if days_ahead == 0 and now.hour >= 12:
                days_ahead = 7
        base_day = now.date() + timedelta(days=days_ahead)
        return self._daypart_datetime(base_day, part_of_day, local_tz)

    def _parse_common_daypart(self, phrase: str) -> datetime:
        """Parse vague day-part phrases like 'after lunch' or 'before work'."""
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        base_day = now.date()
        phrase_l = phrase.lower()
        if phrase_l in ('after lunch', 'around lunch'):
            hour, minute = 13, 30
        elif phrase_l == 'after work':
            hour, minute = 17, 30
        else:
            hour, minute = 8, 30
        local_time = datetime(year=base_day.year, month=base_day.month, day=base_day.day, hour=hour, minute=minute, second=0, microsecond=0)
        local_time = local_tz.localize(local_time)
        if local_time <= now:
            local_time = local_time + timedelta(days=1)
        return local_time.astimezone(timezone.utc)

    def _daypart_datetime(self, base_day, part_of_day: str, local_tz) -> datetime:
        """Build a timezone-aware datetime for a date + day-part."""
        hour, minute = self._time_for_part_of_day(part_of_day)
        return self._utc_datetime_from_local(local_tz, base_day.year, base_day.month, base_day.day, hour, minute)

    def _parse_weekday_time(self, day_name: str, hour_str: str, minute_str: Optional[str], ampm: Optional[str], modifier: str) -> datetime:
        """Parse phrases like 'Thursday at 11' or 'next Thursday at 11:30 pm'."""
        target_day = self.WEEKDAYS.index(day_name.lower())
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        today = now.weekday()
        days_ahead = (target_day - today) % 7
        if modifier == 'next':
            days_ahead = days_ahead or 7
        else:
            if days_ahead == 0:
                probe_hour = int(hour_str)
                probe_minute = int(minute_str) if minute_str else 0
                token = self._normalize_ampm_token(ampm)
                if token == 'p' and probe_hour < 12:
                    probe_hour += 12
                elif token == 'a' and probe_hour == 12:
                    probe_hour = 0
                target_today = datetime(
                    year=now.year, month=now.month, day=now.day,
                    hour=probe_hour, minute=probe_minute, second=0, microsecond=0
                )
                target_today = local_tz.localize(target_today)
                if target_today <= now:
                    days_ahead = 7

        target_date = now.date() + timedelta(days=days_ahead)
        hour = int(hour_str)
        minute = int(minute_str) if minute_str else 0
        token = self._normalize_ampm_token(ampm)
        if token == 'p' and hour < 12:
            hour += 12
        elif token == 'a' and hour == 12:
            hour = 0
        local_time = datetime(
            year=target_date.year, month=target_date.month, day=target_date.day,
            hour=hour, minute=minute, second=0, microsecond=0
        )
        local_time = local_tz.localize(local_time)
        return local_time.astimezone(timezone.utc)

    def _parse_weekday_only(self, day_name: str, modifier: str) -> datetime:
        """Parse bare weekday phrases like 'Thursday' or 'next Thursday'."""
        target_day = self.WEEKDAYS.index(day_name.lower())
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        today = now.weekday()
        days_ahead = (target_day - today) % 7
        if modifier == 'next':
            days_ahead = days_ahead or 7
        else:
            if days_ahead == 0 and now.hour >= 12:
                days_ahead = 7
        target_date = now.date() + timedelta(days=days_ahead)
        return self._utc_datetime_from_local(local_tz, target_date.year, target_date.month, target_date.day, 9, 0)

    def _parse_relative_day_time(self, day_word: str, hour_str: str, minute_str: Optional[str], ampm: Optional[str]) -> datetime:
        """Parse phrases like 'tomorrow at 9' or 'today at 9:30 pm'."""
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        if day_word.lower() == 'tomorrow':
            target_date = now.date() + timedelta(days=1)
        else:
            target_date = now.date()

        hour = int(hour_str)
        minute = int(minute_str) if minute_str else 0
        token = self._normalize_ampm_token(ampm)
        if token == 'p' and hour < 12:
            hour += 12
        elif token == 'a' and hour == 12:
            hour = 0
        return self._utc_datetime_from_local(local_tz, target_date.year, target_date.month, target_date.day, hour, minute)

    def _parse_later_today(self) -> datetime:
        """Parse vague phrases like 'later today' as a late-afternoon reminder."""
        local_tz = self._get_local_timezone()
        now = datetime.now(local_tz)
        return self._utc_datetime_from_local(local_tz, now.year, now.month, now.day, 17, 0, roll_forward_if_passed=True)
        
    def _parse_next_weekday(self, day_name: str) -> datetime:
        """Parse 'next Monday' style expressions"""
        return self._parse_weekday_only(day_name, 'next')
        
    def _parse_this_weekday(self, day_name: str) -> datetime:
        """Parse 'this Monday' style expressions"""
        return self._parse_weekday_only(day_name, 'this')

    def _relative_time_fixed(self, minutes: int = 0, hours: int = 0, days: int = 0, weeks: int = 0) -> datetime:
        """Resolve a duration from the actual current instant in the configured timezone."""
        local_tz = self._get_local_timezone()

        # datetime.now() without a timezone reflects the container's timezone,
        # which may differ from KeepUp's configured timezone. Localizing that
        # naive value shifts the instant by several hours. Ask for an aware
        # datetime directly instead.
        local_now = datetime.now(local_tz)
        self.log(f"Current local time: {local_now}, Adding: {minutes}m {hours}h {days}d {weeks}w")
        
        # Add the specified delta
        future_time = local_now + timedelta(minutes=minutes, hours=hours, days=days, weeks=weeks)
        self.log(f"Future time in local TZ: {future_time}")
        
        # Round to nearest minute
        future_time = future_time.replace(second=0, microsecond=0)
        
        # Convert to UTC
        utc_time = future_time.astimezone(timezone.utc)
        self.log(f"Future time in UTC: {utc_time}")
        
        return utc_time

    def _tonight_time_fixed(self) -> datetime:
        """FIXED version of tonight time handling"""
        # Get the local timezone
        local_tz = self._get_local_timezone()
        
        # Get current naive datetime
        naive_now = datetime.now()
        
        # Create timezone-aware datetime in local timezone
        local_now = local_tz.localize(naive_now)
        
        # Set to 8pm today
        tonight = datetime(
            year=local_now.year,
            month=local_now.month,
            day=local_now.day,
            hour=20,
            minute=0,
            second=0,
            microsecond=0
        )
        
        # Apply timezone
        tonight = local_tz.localize(tonight)
        
        # If 8pm has already passed today, use tomorrow
        if tonight <= local_now:
            tomorrow = local_now + timedelta(days=1)
            tonight = datetime(
                year=tomorrow.year,
                month=tomorrow.month,
                day=tomorrow.day,
                hour=20,
                minute=0,
                second=0,
                microsecond=0
            )
            tonight = local_tz.localize(tonight)
        
        # Convert to UTC
        return tonight.astimezone(timezone.utc)
    
    def _find_recurrence(self, text: str) -> Tuple[Optional[str], str]:
        """Find recurrence pattern in text"""
        recurrence_patterns = [
            # Daily patterns
            (r'every day', 'FREQ=DAILY'),
            (r'each day', 'FREQ=DAILY'),
            (r'daily', 'FREQ=DAILY'),
            
            # Weekly patterns
            (r'every week', 'FREQ=WEEKLY'),
            (r'each week', 'FREQ=WEEKLY'),
            (r'weekly', 'FREQ=WEEKLY'),
            
            # Monthly patterns
            (r'every month', 'FREQ=MONTHLY'),
            (r'each month', 'FREQ=MONTHLY'),
            (r'monthly', 'FREQ=MONTHLY'),
            
            # Yearly patterns
            (r'every year', 'FREQ=YEARLY'),
            (r'each year', 'FREQ=YEARLY'),
            (r'yearly', 'FREQ=YEARLY'),
            (r'annually', 'FREQ=YEARLY'),
            
            # Day-of-week patterns
            (r'every monday', 'FREQ=WEEKLY;BYDAY=MO'),
            (r'each monday', 'FREQ=WEEKLY;BYDAY=MO'),
            (r'mondays', 'FREQ=WEEKLY;BYDAY=MO'),
            (r'every tuesday', 'FREQ=WEEKLY;BYDAY=TU'),
            (r'each tuesday', 'FREQ=WEEKLY;BYDAY=TU'),
            (r'tuesdays', 'FREQ=WEEKLY;BYDAY=TU'),
            (r'every wednesday', 'FREQ=WEEKLY;BYDAY=WE'),
            (r'each wednesday', 'FREQ=WEEKLY;BYDAY=WE'),
            (r'wednesdays', 'FREQ=WEEKLY;BYDAY=WE'),
            (r'every thursday', 'FREQ=WEEKLY;BYDAY=TH'),
            (r'each thursday', 'FREQ=WEEKLY;BYDAY=TH'),
            (r'thursdays', 'FREQ=WEEKLY;BYDAY=TH'),
            (r'every friday', 'FREQ=WEEKLY;BYDAY=FR'),
            (r'each friday', 'FREQ=WEEKLY;BYDAY=FR'),
            (r'fridays', 'FREQ=WEEKLY;BYDAY=FR'),
            (r'every saturday', 'FREQ=WEEKLY;BYDAY=SA'),
            (r'each saturday', 'FREQ=WEEKLY;BYDAY=SA'),
            (r'saturdays', 'FREQ=WEEKLY;BYDAY=SA'),
            (r'every sunday', 'FREQ=WEEKLY;BYDAY=SU'),
            (r'each sunday', 'FREQ=WEEKLY;BYDAY=SU'),
            (r'sundays', 'FREQ=WEEKLY;BYDAY=SU'),
            
            # Special groupings
            (r'every weekday', 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR'),
            (r'each weekday', 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR'),
            (r'weekdays', 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR'),
            (r'every weekend', 'FREQ=WEEKLY;BYDAY=SA,SU'),
            (r'each weekend', 'FREQ=WEEKLY;BYDAY=SA,SU'),
            (r'weekends', 'FREQ=WEEKLY;BYDAY=SA,SU'),
        ]
        
        lower_text = text.lower()
        for pattern, rrule in recurrence_patterns:
            if re.search(r'\b' + re.escape(pattern) + r'\b', lower_text, re.IGNORECASE):
                self.log(f"Found recurrence: '{pattern}' -> {rrule}")
                return rrule, pattern
        
        return None, ""
    
    def _extract_title_with_rules(self, text: str, people: List[models.Person], 
                                 tags: List[models.Tag], date_text: str, 
                                 recurrence_text: str, remind_person_pattern: Dict) -> str:
        """Extract title following specific rules:
        1. Never remove tags
        2. Only remove people if they are part of "remind [person]" pattern
        3. Remove date and recurrence patterns
        """
        # Start with the full text
        title = text
        
        # Remove date and recurrence text
        if date_text:
            title = title.replace(date_text, '').strip()
            
        if recurrence_text:
            title = title.replace(recurrence_text, '').strip()
            
        # Only remove person if they were part of a "remind [person]" pattern
        if remind_person_pattern['found']:
            # Remove the specific person that was part of the pattern
            person = remind_person_pattern['person']
            title = re.sub(r'\b' + re.escape(person.name) + r'\b', '', title, flags=re.IGNORECASE)
            
            # Also try first name
            if ' ' in person.name:
                first_name = person.name.split()[0]
                title = re.sub(r'\b' + re.escape(first_name) + r'\b', '', title, flags=re.IGNORECASE)
                
        # Clean up multiple spaces
        title = re.sub(r'\s+', ' ', title).strip()
        
        # Make sure we have something
        if not title:
            if tags:
                title = tags[0].name
            elif people and not remind_person_pattern['found']:
                title = f"Task for {people[0].name}"
            else:
                title = "Reminder"
        
        # Capitalize first letter
        return title[0].upper() + title[1:] if len(title) > 1 else title.upper()
    
    def _cleanup_title(self, title: str) -> str:
        """Final cleanup on title, including:
        1. Removing ending with "at"
        2. Cleaning up dangling prepositions
        3. Ensuring quality
        """
        # Remove ending with "at" or other prepositions
        trailing_words = ['at', 'on', 'in', 'by', 'for', 'to', 'with', 'around', 'about', 'approximately', 'approx', 'ish']
        for word in trailing_words:
            title = re.sub(r'\s+' + re.escape(word) + r'\s*$', '', title, flags=re.IGNORECASE)
            
        # Clean up common prepositions at start
        title = re.sub(r'^(to|that|about|for|of|the|around|approximately|approx|ish)\s+', '', title, flags=re.IGNORECASE)
        
        # Clean up multiple spaces
        title = re.sub(r'\s+', ' ', title).strip()
        
        # Ensure title isn't empty
        if not title:
            title = "Reminder"
            
        # Capitalize first letter
        return title[0].upper() + title[1:] if len(title) > 1 else title.upper()
    
    def _extract_priority(self, text: str) -> str:
        """Extract priority based on urgency words"""
        text_lower = text.lower()
        
        # High priority indicators
        high_priority = ['urgent', 'asap', 'emergency', 'immediately', 'critical', 'important']
        for word in high_priority:
            if re.search(r'\b' + re.escape(word) + r'\b', text_lower):
                return "high"
        
        # Low priority indicators
        low_priority = ['sometime', 'when you can', 'low priority', 'not urgent', 'eventually']
        for word in low_priority:
            if re.search(r'\b' + re.escape(word) + r'\b', text_lower):
                return "low"
        
        return "normal"
    
    def _generate_summary(self, title: str, people: List[models.Person], 
                         due_date: Optional[datetime], rrule: Optional[str], 
                         tags: List[models.Tag]) -> str:
        """Generate a readable summary of the reminder with fixed today/tomorrow detection"""
        parts = [title]
        
        if people:
            people_str = ', '.join(p.name for p in people)
            parts.append(f"for {people_str}")
        
        if due_date:
            # Format date based on how far in future
            # Get current time in the same timezone as the due date
            now = datetime.now(timezone.utc)  # Start with UTC
            
            # Convert both to local time for comparison
            local_tz = self._get_local_timezone()
            local_now = now.astimezone(local_tz)
            local_due = due_date.astimezone(local_tz)
            
            # Compare local dates to determine if it's today/tomorrow
            if local_due.date() == local_now.date():  # Today
                time_str = local_due.strftime("%I:%M %p").lstrip('0')
                parts.append(f"today at {time_str}")
            elif local_due.date() == (local_now + timedelta(days=1)).date():  # Tomorrow
                time_str = local_due.strftime("%I:%M %p").lstrip('0')
                parts.append(f"tomorrow at {time_str}")
            elif (local_due.date() - local_now.date()).days < 7:  # This week
                day_name = local_due.strftime("%A")
                time_str = local_due.strftime("%I:%M %p").lstrip('0')
                parts.append(f"on {day_name} at {time_str}")
            else:
                date_str = local_due.strftime("%b %d")
                time_str = local_due.strftime("%I:%M %p").lstrip('0')
                parts.append(f"on {date_str} at {time_str}")
        
        if rrule:
            # Map RRULE to friendly text
            rrule_map = {
                'FREQ=DAILY': 'daily',
                'FREQ=WEEKLY': 'weekly',
                'FREQ=MONTHLY': 'monthly',
                'FREQ=YEARLY': 'yearly',
                'FREQ=WEEKLY;BYDAY=MO': 'every Monday',
                'FREQ=WEEKLY;BYDAY=TU': 'every Tuesday',
                'FREQ=WEEKLY;BYDAY=WE': 'every Wednesday',
                'FREQ=WEEKLY;BYDAY=TH': 'every Thursday',
                'FREQ=WEEKLY;BYDAY=FR': 'every Friday',
                'FREQ=WEEKLY;BYDAY=SA': 'every Saturday',
                'FREQ=WEEKLY;BYDAY=SU': 'every Sunday',
                'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR': 'weekdays',
                'FREQ=WEEKLY;BYDAY=SA,SU': 'weekends',
                'FREQ=WEEKLY;INTERVAL=2': 'every other week',
                'FREQ=DAILY;INTERVAL=2': 'every other day'
            }
            recurrence = rrule_map.get(rrule, rrule)
            parts.append(f"recurring: {recurrence}")
        
        if tags:
            tags_str = ', '.join(t.name for t in tags)
            parts.append(f"tags: {tags_str}")
        
        return ' | '.join(parts)


def parse_reminder_text(text: str, db: Session, timezone: Optional[str] = None) -> Tuple[Dict, str]:
    """Parse reminder text using the configured built-in or LLM parser."""
    from .llm_parser import parse_reminder_with_llm

    return parse_reminder_with_llm(text, db, timezone=timezone)


async def parse_reminder_text_async(text: str, db: Session, timezone: Optional[str] = None) -> Tuple[Dict, str]:
    """Run potentially blocking parser and provider calls off the event loop."""
    return await asyncio.to_thread(parse_reminder_text, text, db, timezone)
