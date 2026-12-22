# models.py
# =============================================================================
# DATABASE MODELS AND SETUP
# =============================================================================
# This file defines the database structure for the KeepUp Reminders application.
# It uses SQLAlchemy ORM (Object-Relational Mapping) to interact with a SQLite database.
#
# WHAT THIS FILE DOES:
# - Defines all database tables and their relationships
# - Sets up the database connection and session management
# - Handles database migrations for schema changes
# - Provides the foundation for all data storage in the application
#
# KEY CONCEPTS:
# - SQLAlchemy ORM: Maps Python classes to database tables
# - Relationships: Defines how tables are connected (one-to-many, many-to-many)
# - Migrations: Handles database schema changes when the app is updated
# - Timezone handling: All dates are stored in UTC for consistency
# =============================================================================

# Import the necessary SQLAlchemy components for database operations
from sqlalchemy import create_engine, Column, Integer, String, DateTime, Table, ForeignKey, Enum as SqlEnum, Boolean, Text, UniqueConstraint, text
from sqlalchemy.orm import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
import logging
import os
import enum
from datetime import datetime, timezone

_LOGGER = logging.getLogger(__name__)

# =============================================================================
# DATABASE CONNECTION SETUP
# =============================================================================
# Configure the database connection and create the SQLAlchemy engine

# KEEPUP_DATA_DIR can override storage for native runs; otherwise use the add-on's
# persistent volume. In the container, /app/../data resolves to /data.
data_dir = os.environ.get('KEEPUP_DATA_DIR') or os.path.join(os.path.dirname(__file__), '..', 'data')
os.makedirs(data_dir, exist_ok=True)
db_path = os.path.join(data_dir, 'reminders.db')
db_url = f'sqlite:///{db_path}'

# Create the SQLAlchemy engine that manages database connections
# check_same_thread=False allows multiple threads to use the same connection
engine = create_engine(db_url, connect_args={"check_same_thread": False})

# Create a base class that all our database models will inherit from
# This provides common functionality for all database tables
Base = declarative_base()

# =============================================================================
# ENUMERATIONS
# =============================================================================
# Define fixed sets of values that can be used in the database

# Priority levels for reminders
# This enum ensures that only valid priority values can be stored
class PriorityEnum(enum.Enum):
    low = "low"        # Low priority reminders
    normal = "normal"  # Normal priority reminders (default)
    high = "high"      # High priority reminders

# Difficulty levels for reminders
class DifficultyEnum(enum.Enum):
    easy = "easy"
    medium = "medium"
    hard = "hard"

# =============================================================================
# ASSOCIATION TABLES (MANY-TO-MANY RELATIONSHIPS)
# =============================================================================
# These tables connect reminders to tags and people in many-to-many relationships
# A reminder can have multiple tags, and a tag can be used by multiple reminders
# A reminder can be assigned to multiple people, and a person can have multiple reminders

# Association table connecting reminders to tags
# This allows each reminder to have multiple tags and each tag to be used by multiple reminders
reminder_tags = Table(
    'reminder_tags', Base.metadata,
    Column('reminder_id', Integer, ForeignKey('reminders.id'), index=True),  # Reference to reminder
    Column('tag_id', Integer, ForeignKey('tags.id'), index=True)             # Reference to tag
)

# Association table connecting reminders to people
# This allows each reminder to be assigned to multiple people and each person to have multiple reminders
reminder_people = Table(
    'reminder_people', Base.metadata,
    Column('reminder_id', Integer, ForeignKey('reminders.id'), index=True),  # Reference to reminder
    Column('person_id', Integer, ForeignKey('people.id'), index=True)        # Reference to person
)

# =============================================================================
# PERSON AND PERSON ALIAS MODELS
# =============================================================================
# These models handle people who can be assigned to reminders and their alternative names

class PersonAlias(Base):
    """
    PersonAlias model represents an alternative name for a person.
    
    This allows users to refer to the same person using different names.
    For example, "John" might also be called "Johnny" or "Dad".
    Multiple people can share the same alias name (e.g., multiple people named "John").
    
    Relationships:
    - Belongs to one Person (many-to-one)
    """
    __tablename__ = 'person_aliases'
    id = Column(Integer, primary_key=True, index=True)           # Unique identifier
    name = Column(String, nullable=False)                        # The alias name (e.g., "Johnny")
    person_id = Column(Integer, ForeignKey('people.id'), nullable=False)  # Which person this alias belongs to
    person = relationship('Person', back_populates='aliases')     # Link back to the person

class Person(Base):
    """
    Person model represents someone who can be assigned to reminders.
    
    People can be assigned to multiple reminders, and reminders can be assigned
    to multiple people. Each person can have multiple aliases for flexible naming.
    
    Relationships:
    - Has many PersonAlias (one-to-many)
    - Connected to reminders through reminder_people table (many-to-many)
    """
    __tablename__ = 'people'
    id = Column(Integer, primary_key=True, index=True)           # Unique identifier
    name = Column(String, nullable=False)                        # The person's main name
    color = Column(String, nullable=True)                        # Hex color for visual identification (e.g., "#FF0000")
    score = Column(Integer, nullable=True, index=True)           # Score for this person (for prioritization/ranking)
    reminders = relationship('Reminder', secondary=reminder_people, back_populates='people')  # Connected reminders
    aliases = relationship('PersonAlias', back_populates='person', cascade='all, delete-orphan')  # Alternative names

# =============================================================================
# REMINDER MODEL (CORE ENTITY)
# =============================================================================
# The Reminder model is the central entity in the application.
# It represents a task or reminder that users can create, manage, and track.

class Reminder(Base):
    """
    Reminder model represents a task or reminder with comprehensive functionality.
    
    This is the main entity in the application. Each reminder can have:
    - Basic information (title, description, due date)
    - Visual properties (color, priority)
    - Relationships (tags, people assigned)
    - Recurrence settings (for repeating tasks)
    - Followup settings (for persistent reminders)
    - Completion tracking
    
    All datetime fields are stored in UTC timezone for consistency across time zones.
    
    Relationships:
    - Connected to tags through reminder_tags table (many-to-many)
    - Connected to people through reminder_people table (many-to-many)
    - Has many ReminderCompletion records (one-to-many, for recurring reminders)
    """
    __tablename__ = 'reminders'
    __table_args__ = (
        UniqueConstraint('external_source', 'external_id', name='uq_reminders_external_event'),
    )
    
    # =============================================================================
    # BASIC FIELDS
    # =============================================================================
    id = Column(Integer, primary_key=True, index=True)           # Unique identifier
    title = Column(String, nullable=False)                       # The reminder title/task name
    description = Column(String, nullable=True)                  # Detailed description of the task
    parsed_text = Column(String, nullable=True)                  # Original natural language input before parsing
    # Calendar imports use these fields as an idempotency key. Repeated scans update
    # the existing reminder instead of creating another copy of the same event.
    external_source = Column(String, nullable=True)
    external_id = Column(String, nullable=True)
    
    # =============================================================================
    # TIMING AND SCHEDULING
    # =============================================================================
    due_date = Column(DateTime(timezone=True), nullable=True, index=True)    # When the reminder is due (timezone-aware)
    eta = Column(DateTime(timezone=True), nullable=True)         # Estimated time of arrival/target milestone (timezone-aware)
    
    # =============================================================================
    # VISUAL AND ORGANIZATIONAL PROPERTIES
    # =============================================================================
    color = Column(String, nullable=True)                        # Visual color (hex code or color name)
    priority = Column(SqlEnum(PriorityEnum), default=PriorityEnum.normal, nullable=False, index=True)  # Priority level
    difficulty = Column(SqlEnum(DifficultyEnum), nullable=True, index=True)  # Difficulty level (easy, medium, hard)
    points = Column(Integer, nullable=True, index=True)          # Effort points for the reminder
    estimated_hours = Column(Integer, nullable=True)             # Estimated hours needed to complete
    
    # =============================================================================
    # RECURRENCE SETTINGS
    # =============================================================================
    is_recurring = Column(Boolean, default=False, nullable=False)  # Whether this reminder repeats
    rrule = Column(String, nullable=True)                        # RFC 5545 RRULE string defining recurrence pattern
    
    # =============================================================================
    # COMPLETION TRACKING
    # =============================================================================
    completed = Column(Boolean, default=False, nullable=False, index=True)   # Whether the reminder is marked as done
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)  # When created
    completed_at = Column(DateTime(timezone=True), nullable=True)  # When it was completed (timezone-aware)
    assigned_by_id = Column(Integer, ForeignKey('people.id'), nullable=True, index=True)  # Person who assigned
    completed_by_id = Column(Integer, ForeignKey('people.id'), nullable=True, index=True) # Person who completed
    
    # =============================================================================
    # FOLLOWUP SETTINGS
    # =============================================================================
    follow_up_interval_minutes = Column(Integer, nullable=True)  # How often to send followup notifications (minutes)
    follow_up_duration_minutes = Column(Integer, nullable=True)  # How long to keep sending followups (minutes)
    last_follow_up = Column(DateTime(timezone=True), nullable=True)  # When the last followup was sent (timezone-aware)
    followup_start_time = Column(DateTime(timezone=True), nullable=True)  # When followups started (timezone-aware)
    
    # =============================================================================
    # RELATIONSHIPS
    # =============================================================================
    tags = relationship('Tag', secondary=reminder_tags, back_populates='reminders')  # Associated tags
    people = relationship('Person', secondary=reminder_people, back_populates='reminders')  # Assigned people
    completions = relationship('ReminderCompletion', back_populates='reminder', cascade='all, delete-orphan')  # Completion history
    assigned_by = relationship('Person', foreign_keys=[assigned_by_id])
    completed_by = relationship('Person', foreign_keys=[completed_by_id])

class Subtask(Base):
    """
    Subtask model represents a small task that belongs to a parent reminder.
    This keeps subtasks independent entities rather than linking other reminders.
    """
    __tablename__ = 'subtasks'
    id = Column(Integer, primary_key=True, index=True)
    reminder_id = Column(Integer, ForeignKey('reminders.id'), nullable=False)
    title = Column(String, nullable=False)
    completed = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    reminder = relationship('Reminder', backref='subtasks')

# =============================================================================
# TAG AND TAG ALIAS MODELS
# =============================================================================
# These models handle tags that can be assigned to reminders and their alternative names

class TagAlias(Base):
    """
    TagAlias model represents an alternative name for a tag.
    
    This allows users to refer to the same tag using different names.
    For example, "work" might also be called "job" or "office".
    Multiple tags can share the same alias name (e.g., multiple tags with similar names).
    
    Relationships:
    - Belongs to one Tag (many-to-one)
    """
    __tablename__ = 'tag_aliases'
    id = Column(Integer, primary_key=True, index=True)           # Unique identifier
    name = Column(String, nullable=False)                        # The alias name (e.g., "job")
    tag_id = Column(Integer, ForeignKey('tags.id'), nullable=False)  # Which tag this alias belongs to
    tag = relationship('Tag', back_populates='aliases')           # Link back to the tag

class Tag(Base):
    """
    Tag model represents a category or label that can be assigned to reminders.
    
    Tags help organize and categorize reminders. Each tag can be assigned to
    multiple reminders, and reminders can have multiple tags. Each tag can
    have multiple aliases for flexible naming.
    
    Relationships:
    - Has many TagAlias (one-to-many)
    - Connected to reminders through reminder_tags table (many-to-many)
    """
    __tablename__ = 'tags'
    id = Column(Integer, primary_key=True, index=True)           # Unique identifier
    name = Column(String, unique=True, nullable=False)           # The tag's main name (must be unique)
    color = Column(String, nullable=True)                        # Hex color for visual identification (e.g., "#00FF00")
    reminders = relationship('Reminder', secondary=reminder_tags, back_populates='tags')  # Connected reminders
    aliases = relationship('TagAlias', back_populates='tag', cascade='all, delete-orphan')  # Alternative names

# =============================================================================
# COMPLETION TRACKING AND SETTINGS MODELS
# =============================================================================
# These models handle completion history for recurring reminders and application settings

class ReminderCompletion(Base):
    """
    Tracks each completion of a recurring reminder.
    
    For recurring reminders, we need to keep track of each time the reminder
    was completed. This allows the system to know when the next occurrence
    should be due and prevents duplicate completions.
    
    All datetime fields are stored in UTC timezone for consistency.
    
    Relationships:
    - Belongs to one Reminder (many-to-one)
    """
    __tablename__ = 'reminder_completions'
    id = Column(Integer, primary_key=True, index=True)           # Unique identifier
    reminder_id = Column(Integer, ForeignKey('reminders.id'), nullable=False)  # Which reminder this completion belongs to
    completed_at = Column(DateTime(timezone=True), nullable=False)  # When this completion occurred (timezone-aware)
    due_date = Column(DateTime(timezone=True), nullable=True)    # The due date for this specific occurrence (timezone-aware)
    completed_by_id = Column(Integer, ForeignKey('people.id'), nullable=True)
    points_earned = Column(Integer, nullable=False, default=0)
    reminder = relationship('Reminder', back_populates='completions')  # Link back to the reminder
    completed_by = relationship('Person')

class Settings(Base):
    """
    Global application settings stored in the database.
    
    This model stores configuration settings that can be changed by users
    or the application. Examples include timezone settings, cleanup preferences,
    and other user-configurable options.
    
    All datetime fields are stored in UTC timezone for consistency.
    """
    __tablename__ = 'settings'
    id = Column(Integer, primary_key=True, index=True)           # Unique identifier
    key = Column(String, unique=True, nullable=False, index=True)  # Setting name (e.g., "default_timezone")
    value = Column(String, nullable=False)                       # Setting value (e.g., "America/New_York")
    description = Column(String, nullable=True)                  # Human-readable description of the setting
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)  # When created
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)  # When last updated

class ReminderTemplate(Base):
    """Shared reminder template stored in the backend."""
    __tablename__ = 'reminder_templates'
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False, index=True)
    data_json = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    @property
    def data(self):
        try:
            import json
            return json.loads(self.data_json or '{}')
        except Exception:
            return {}

    @data.setter
    def data(self, value):
        import json
        self.data_json = json.dumps(value or {}, ensure_ascii=False)


class QueuedEvent(Base):
    """Durable outbox row for an event awaiting Home Assistant acknowledgment."""
    __tablename__ = "queued_events"
    id = Column(String, primary_key=True)
    event_json = Column(Text, nullable=False)
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    @property
    def event(self):
        import json
        return json.loads(self.event_json)

    @event.setter
    def event(self, value):
        import json
        self.event_json = json.dumps(value, ensure_ascii=False)

# =============================================================================
# DATABASE INITIALIZATION AND MIGRATIONS
# =============================================================================
# Set up the database tables and handle schema changes

# Create all tables in the database based on the models defined above
# This will create any missing tables but won't modify existing ones
Base.metadata.create_all(bind=engine)

def migrate_database():
    """
    Handle database migrations for schema changes.
    
    This function checks for missing columns and adds them to existing tables.
    This allows the application to be updated without losing existing data.
    """
    from sqlalchemy import text
    
    with engine.connect() as conn:
        # Ensure subtasks table exists
        Base.metadata.create_all(bind=engine)

        # --- Reminders table migrations ---
        result = conn.execute(text("PRAGMA table_info(reminders)"))
        columns = [row[1] for row in result.fetchall()]

        def add_column_if_missing(col_name: str, ddl: str):
            if col_name not in columns:
                _LOGGER.info("[MIGRATION] Adding %s column to reminders table", col_name)
                conn.execute(text(f"ALTER TABLE reminders ADD COLUMN {ddl}"))
                conn.commit()
                _LOGGER.info("[MIGRATION] Successfully added %s column", col_name)

        add_column_if_missing('followup_start_time', 'followup_start_time DATETIME')
        add_column_if_missing('eta', 'eta DATETIME')
        add_column_if_missing('difficulty', 'difficulty VARCHAR(16)')
        add_column_if_missing('points', 'points INTEGER')
        add_column_if_missing('estimated_hours', 'estimated_hours INTEGER')
        add_column_if_missing('assigned_by_id', 'assigned_by_id INTEGER')
        add_column_if_missing('completed_by_id', 'completed_by_id INTEGER')
        add_column_if_missing('external_source', 'external_source VARCHAR')
        add_column_if_missing('external_id', 'external_id VARCHAR')

        # --- People table migrations ---
        result_people = conn.execute(text("PRAGMA table_info(people)"))
        people_columns = [row[1] for row in result_people.fetchall()]
        if 'score' not in people_columns:
            _LOGGER.info("[MIGRATION] Adding score column to people table")
            conn.execute(text("ALTER TABLE people ADD COLUMN score INTEGER"))
            conn.commit()
            _LOGGER.info("[MIGRATION] Successfully added score column")

        # --- Completion scoring migrations ---
        result_completions = conn.execute(text("PRAGMA table_info(reminder_completions)"))
        completion_columns = [row[1] for row in result_completions.fetchall()]
        if 'completed_by_id' not in completion_columns:
            conn.execute(text("ALTER TABLE reminder_completions ADD COLUMN completed_by_id INTEGER"))
            conn.commit()
        if 'points_earned' not in completion_columns:
            conn.execute(text("ALTER TABLE reminder_completions ADD COLUMN points_earned INTEGER NOT NULL DEFAULT 0"))
            conn.commit()

        # Existing completed one-time reminders have enough attribution data to
        # seed lifetime scores exactly once. Recurring history cannot be safely
        # attributed because older completion rows did not store their completer.
        legacy_completions = conn.execute(text("""
            SELECT r.id, r.completed_at, r.due_date, r.completed_by_id, r.points
            FROM reminders AS r
            WHERE r.completed = 1
              AND COALESCE(r.is_recurring, 0) = 0
              AND r.completed_by_id IS NOT NULL
              AND COALESCE(r.points, 0) > 0
              AND NOT EXISTS (
                  SELECT 1 FROM reminder_completions AS c
                  WHERE c.reminder_id = r.id
              )
        """)).fetchall()
        for reminder_id, completed_at, due_date, person_id, points in legacy_completions:
            conn.execute(text("""
                INSERT INTO reminder_completions
                    (reminder_id, completed_at, due_date, completed_by_id, points_earned)
                VALUES (:reminder_id, COALESCE(:completed_at, CURRENT_TIMESTAMP),
                        :due_date, :person_id, :points)
            """), {
                "reminder_id": reminder_id,
                "completed_at": completed_at,
                "due_date": due_date,
                "person_id": person_id,
                "points": points,
            })
            conn.execute(text("""
                UPDATE people SET score = COALESCE(score, 0) + :points
                WHERE id = :person_id
            """), {"points": points, "person_id": person_id})
        if legacy_completions:
            conn.commit()

        # --- Reminder templates table migrations ---
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS reminder_templates (
                id INTEGER NOT NULL PRIMARY KEY,
                name VARCHAR NOT NULL UNIQUE,
                data_json TEXT NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
        """))
        conn.commit()

        # --- Indexes (create if not exist) ---
        _LOGGER.info("[MIGRATION] Ensuring indexes exist")
        index_statements = [
            "CREATE INDEX IF NOT EXISTS idx_reminders_due_date ON reminders(due_date)",
            "CREATE INDEX IF NOT EXISTS idx_reminders_priority ON reminders(priority)",
            "CREATE INDEX IF NOT EXISTS idx_reminders_points ON reminders(points)",
            "CREATE INDEX IF NOT EXISTS idx_reminders_completed ON reminders(completed)",
            "CREATE INDEX IF NOT EXISTS idx_reminders_assigned_by ON reminders(assigned_by_id)",
            "CREATE INDEX IF NOT EXISTS idx_reminders_completed_by ON reminders(completed_by_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_reminders_external_event ON reminders(external_source, external_id) WHERE external_source IS NOT NULL AND external_id IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_people_score ON people(score)",
            "CREATE INDEX IF NOT EXISTS idx_reminder_people_reminder ON reminder_people(reminder_id)",
            "CREATE INDEX IF NOT EXISTS idx_reminder_people_person ON reminder_people(person_id)",
            "CREATE INDEX IF NOT EXISTS idx_reminder_tags_reminder ON reminder_tags(reminder_id)",
            "CREATE INDEX IF NOT EXISTS idx_reminder_tags_tag ON reminder_tags(tag_id)",
            "CREATE INDEX IF NOT EXISTS idx_reminder_templates_name ON reminder_templates(name)"
        ]
        for stmt in index_statements:
            try:
                conn.execute(text(stmt))
            except Exception as e:
                _LOGGER.debug("[MIGRATION] Index creation skipped/failed: %s", e, exc_info=True)
        conn.commit()

# Run any necessary database migrations
migrate_database()

# =============================================================================
# SESSION MANAGEMENT
# =============================================================================
# Create a session factory for database operations

# SessionLocal is a factory that creates database sessions
# Each session represents a connection to the database for a specific operation
# autocommit=False: Changes must be explicitly committed
# autoflush=False: Changes are not automatically flushed to the database
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine) 
