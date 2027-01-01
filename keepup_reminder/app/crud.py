# =============================================================================
# CRUD OPERATIONS FOR REMINDER MANAGEMENT
# =============================================================================
# 
# WHAT THIS FILE DOES:
# - Provides all Create, Read, Update, Delete operations for reminders
# - Manages database queries for tags, people, and their aliases
# - Handles reminder filtering, sorting, and complex queries
# - Implements reminder-specific operations:
#   * Marking reminders complete
#   * Processing followup reminders
#   * Cleaning up old completed reminders
#   * Handling recurring reminder completion
# - Provides fuzzy matching for finding closest person/tag by name
# - All datetime operations are timezone-aware and stored in UTC
#
# KEY FUNCTIONS:
# - get_reminders: Fetch reminders with advanced filtering and sorting
# - create_reminder: Create new reminder with all properties
# - patch_reminder_complete: Mark reminder complete (handles recurring)
# - process_followups: Find reminders needing followup notifications
# - cleanup_completed_reminders: Delete old completed reminders
# - find_closest_person/tag: Fuzzy matching for entity names
#
# DATABASE OPERATIONS:
# - Optimized queries using eager loading to prevent N+1 queries
# - Transaction-safe operations with proper rollback handling
# - Recursive deletion of dependent objects (completions, etc.)
# - Bulk operations where possible for efficiency
#
# =============================================================================

# CRUD (Create, Read, Update, Delete) utility functions for reminders and tags
# Used by FastAPI endpoints to interact with the database
# All datetime operations are timezone-aware and stored as UTC

from sqlalchemy.orm import Session, joinedload
from . import models, schemas
from typing import Callable, List, Optional
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from dateutil.rrule import rrulestr
from sqlalchemy import and_, case, or_
from sqlalchemy.sql import func
import difflib
import logging
import pytz
import tzlocal
import os
import json
from .utils import ensure_utc_datetime, get_user_configured_timezone, format_datetime_iso

_LOGGER = logging.getLogger(__name__)

# =============================================================================
# ALIAS MANAGEMENT HELPER
# =============================================================================

def _manage_aliases(db: Session, entity_id: int, aliases: list[str], 
                   alias_model, entity_id_field: str, entity_model):
    """
    Generic function to manage aliases for any entity (tags or people).
    
    This function updates the list of aliases for a given entity. It removes
    old aliases and adds new ones in a single operation.
    
    Args:
        db (Session): Database session
        entity_id (int): ID of the entity (tag or person)
        aliases (list[str]): List of alias names to set (replaces existing)
        alias_model: The alias model class (TagAlias or PersonAlias)
        entity_id_field (str): The foreign key field name ('tag_id' or 'person_id')
        entity_model: The entity model class (Tag or Person)
    
    Returns:
        The updated entity with new aliases, or None if entity not found
    """
    entity = db.query(entity_model).filter(entity_model.id == entity_id).first()
    if not entity:
        return None
    
    # Remove old aliases
    db.query(alias_model).filter(getattr(alias_model, entity_id_field) == entity_id).delete()
    
    # Add new aliases
    for alias_name in aliases:
        if alias_name.strip():  # Only add non-empty aliases
            db.add(alias_model(name=alias_name.strip(), **{entity_id_field: entity_id}))
    
    db.commit()
    db.refresh(entity)
    return entity

# ------------------- TAGS -------------------
# Tag management functions: create, read, update, delete tags
# Tags are categories that can be assigned to reminders for organization

def get_tag(db: Session, tag_id: int) -> Optional[models.Tag]:
    """
    Get a single tag by its ID.
    
    Args:
        db (Session): Database session
        tag_id (int): The tag's unique identifier
        
    Returns:
        The Tag object, or None if not found
    """
    return db.query(models.Tag).filter(models.Tag.id == tag_id).first()

def get_tag_by_name(db: Session, name: str) -> Optional[models.Tag]:
    """
    Get a tag by its name (exact match, case-sensitive).
    
    Args:
        db (Session): Database session
        name (str): The tag name to search for
        
    Returns:
        The Tag object with that name, or None if not found
    """
    return db.query(models.Tag).filter(models.Tag.name == name).first()

def get_tags(db: Session, skip: int = 0, limit: int = 100) -> List[models.Tag]:
    """
    Get a paginated list of all tags.
    
    Args:
        db (Session): Database session
        skip (int): Number of results to skip (for pagination)
        limit (int): Maximum number of results to return
        
    Returns:
        List of Tag objects
    """
    return db.query(models.Tag).offset(skip).limit(limit).all()

def create_tag(db: Session, tag: schemas.TagCreate) -> models.Tag:
    """
    Create a new tag in the database.
    
    Args:
        db (Session): Database session
        tag (schemas.TagCreate): Tag creation data (name, color)
        
    Returns:
        The newly created Tag object
    """
    db_tag = models.Tag(name=tag.name, color=tag.color)
    db.add(db_tag)
    db.commit()
    db.refresh(db_tag)
    return db_tag

def _clear_template_references(db: Session, entity_id: int, scalar_fields, list_fields):
    for template in db.query(models.ReminderTemplate).all():
        data = template.data
        if not isinstance(data, dict):
            continue
        changed = False
        for field in scalar_fields:
            if data.get(field) == entity_id:
                data[field] = None
                changed = True
        for field in list_fields:
            values = data.get(field)
            if isinstance(values, list) and entity_id in values:
                data[field] = [value for value in values if value != entity_id]
                changed = True
        if changed:
            template.data = data


def delete_tag(db: Session, tag_id: int):
    """Delete a tag and remove references to it from saved templates."""
    tag = get_tag(db, tag_id)
    if tag:
        _clear_template_references(db, tag_id, scalar_fields=(), list_fields=("tag_ids",))
        db.delete(tag)
        db.commit()

def update_tag(db: Session, tag_id: int, tag: schemas.TagBase) -> Optional[models.Tag]:
    """
    Update a tag's properties (name and color).
    
    Args:
        db (Session): Database session
        tag_id (int): The ID of the tag to update
        tag (schemas.TagBase): Updated tag data
        
    Returns:
        The updated Tag object, or None if not found
    """
    db_tag = get_tag(db, tag_id)
    if not db_tag:
        return None
    db_tag.name = tag.name
    db_tag.color = tag.color
    db.commit()
    db.refresh(db_tag)
    return db_tag

# ------------------- TAG ALIASES -------------------
# Alias management for tags: allows multiple names for the same tag
# Example: "work" tag might have aliases "job", "employment", "business"

def get_tag_alias(db: Session, alias_id: int):
    """
    Get a single tag alias by its ID.
    
    Args:
        db (Session): Database session
        alias_id (int): The alias's unique identifier
        
    Returns:
        The TagAlias object, or None if not found
    """
    return db.query(models.TagAlias).filter(models.TagAlias.id == alias_id).first()

def get_tag_aliases_for_tag(db: Session, tag_id: int):
    """
    Get all aliases associated with a specific tag.
    
    Args:
        db (Session): Database session
        tag_id (int): The ID of the tag
        
    Returns:
        List of TagAlias objects for that tag
    """
    return db.query(models.TagAlias).filter(models.TagAlias.tag_id == tag_id).all()

def create_tag_alias(db: Session, alias: schemas.TagAliasCreate):
    """
    Create a new alias for a tag.
    
    Args:
        db (Session): Database session
        alias (schemas.TagAliasCreate): Alias data (name and tag_id)
        
    Returns:
        The newly created TagAlias object
    """
    db_alias = models.TagAlias(name=alias.name, tag_id=alias.tag_id)
    db.add(db_alias)
    db.commit()
    db.refresh(db_alias)
    return db_alias

def delete_tag_alias(db: Session, alias_id: int):
    """
    Delete a tag alias from the database.
    
    Args:
        db (Session): Database session
        alias_id (int): The ID of the alias to delete
    """
    alias = get_tag_alias(db, alias_id)
    if alias:
        db.delete(alias)
        db.commit()

# --- UPDATE TAG ALIASES (replace all aliases for a tag) ---
def update_tag_aliases(db: Session, tag_id: int, aliases: list[str]) -> Optional[models.Tag]:
    """Update all aliases for a tag using the generic helper function."""
    return _manage_aliases(db, tag_id, aliases, models.TagAlias, 'tag_id', models.Tag)

# ------------------- PEOPLE -------------------
def get_person(db: Session, person_id: int) -> Optional[models.Person]:
    """Get a person by their ID."""
    return db.query(models.Person).filter(models.Person.id == person_id).first()

def get_people(db: Session, skip: int = 0, limit: int = 100) -> List[models.Person]:
    """Get a list of people."""
    return db.query(models.Person).offset(skip).limit(limit).all()

def create_person(db: Session, person: schemas.PersonCreate) -> models.Person:
    """Create a new person."""
    db_person = models.Person(name=person.name, color=person.color, score=person.score)
    db.add(db_person)
    db.commit()
    db.refresh(db_person)
    return db_person

def delete_person(db: Session, person_id: int):
    """Delete a person and clear all reminder foreign-key references atomically."""
    person = get_person(db, person_id)
    if person:
        _clear_template_references(
            db,
            person_id,
            scalar_fields=("assigned_by_id", "completed_by_id"),
            list_fields=("person_ids",),
        )
        db.query(models.Reminder).filter(
            models.Reminder.assigned_by_id == person_id
        ).update(
            {models.Reminder.assigned_by_id: None}, synchronize_session=False
        )
        db.query(models.Reminder).filter(
            models.Reminder.completed_by_id == person_id
        ).update(
            {models.Reminder.completed_by_id: None}, synchronize_session=False
        )
        db.query(models.ReminderCompletion).filter(
            models.ReminderCompletion.completed_by_id == person_id
        ).update(
            {models.ReminderCompletion.completed_by_id: None}, synchronize_session=False
        )
        db.delete(person)
        db.commit()

# --- UPDATE PERSON ---
def update_person(db: Session, person_id: int, person: schemas.PersonBase) -> Optional[models.Person]:
    db_person = get_person(db, person_id)
    if not db_person:
        return None
    db_person.name = person.name
    db_person.color = person.color
    db_person.score = person.score
    db.commit()
    db.refresh(db_person)
    return db_person

# ------------------- PERSON ALIASES -------------------
def get_person_alias(db: Session, alias_id: int):
    """Get a person alias by its ID."""
    return db.query(models.PersonAlias).filter(models.PersonAlias.id == alias_id).first()

def get_person_aliases_for_person(db: Session, person_id: int):
    """Get all aliases for a given person."""
    return db.query(models.PersonAlias).filter(models.PersonAlias.person_id == person_id).all()

def create_person_alias(db: Session, alias: schemas.PersonAliasCreate):
    """Create a new person alias for a person."""
    db_alias = models.PersonAlias(name=alias.name, person_id=alias.person_id)
    db.add(db_alias)
    db.commit()
    db.refresh(db_alias)
    return db_alias

def delete_person_alias(db: Session, alias_id: int):
    """Delete a person alias by its ID."""
    alias = get_person_alias(db, alias_id)
    if alias:
        db.delete(alias)
        db.commit()

# --- UPDATE PERSON ALIASES (replace all aliases for a person) ---
def update_person_aliases(db: Session, person_id: int, aliases: list[str]) -> Optional[models.Person]:
    """Update all aliases for a person using the generic helper function."""
    return _manage_aliases(db, person_id, aliases, models.PersonAlias, 'person_id', models.Person)

# ------------------- REMINDER TEMPLATES -------------------
def get_reminder_template(db: Session, template_id: int) -> Optional[models.ReminderTemplate]:
    return db.query(models.ReminderTemplate).filter(models.ReminderTemplate.id == template_id).first()

def get_reminder_template_by_name(db: Session, name: str) -> Optional[models.ReminderTemplate]:
    return db.query(models.ReminderTemplate).filter(models.ReminderTemplate.name == name).first()

def get_reminder_templates(db: Session) -> List[models.ReminderTemplate]:
    return db.query(models.ReminderTemplate).order_by(models.ReminderTemplate.created_at.desc()).all()

def create_reminder_template(db: Session, template: schemas.ReminderTemplateCreate) -> models.ReminderTemplate:
    db_template = models.ReminderTemplate(name=template.name.strip(), data=template.data)
    db.add(db_template)
    db.commit()
    db.refresh(db_template)
    return db_template

def update_reminder_template(db: Session, template_id: int, template: schemas.ReminderTemplateUpdate) -> Optional[models.ReminderTemplate]:
    db_template = get_reminder_template(db, template_id)
    if not db_template:
        return None
    if template.name is not None:
        db_template.name = template.name.strip()
    if template.data is not None:
        db_template.data = template.data
    db.commit()
    db.refresh(db_template)
    return db_template

def delete_reminder_template(db: Session, template_id: int):
    db_template = get_reminder_template(db, template_id)
    if db_template:
        db.delete(db_template)
        db.commit()

# ------------------- REMINDERS -------------------
def get_reminder(db: Session, reminder_id: int) -> Optional[models.Reminder]:
    """Get a reminder by its ID."""
    reminder = db.query(models.Reminder).filter(models.Reminder.id == reminder_id).first()
    if reminder:
        set_overdue(reminder)
    return reminder


def _build_due_date_filter(no_due_date: bool, date_start: Optional[datetime], date_end: Optional[datetime]):
    """Build date filtering with inclusive undated behavior when both filters are active."""
    range_conditions = []
    if date_start:
        range_conditions.append(models.Reminder.due_date >= ensure_utc_datetime(date_start))
    if date_end:
        range_conditions.append(models.Reminder.due_date <= ensure_utc_datetime(date_end))

    range_filter = and_(*range_conditions) if range_conditions else None
    undated_filter = models.Reminder.due_date.is_(None) if no_due_date else None

    if undated_filter is not None and range_filter is not None:
        # Combined mode is a union: reminders in the range OR reminders with no due date.
        return or_(undated_filter, range_filter)
    return undated_filter if undated_filter is not None else range_filter

def get_reminders(db: Session, skip: int = 0, limit: int = 100, tag_ids: list[int] = None, person_ids: list[int] = None, priority: str = None, order_by: str = None, no_tags: bool = False, no_people: bool = False, no_due_date: bool = False, is_recurring: bool = None, has_followup: bool = None, color: str = None, search: str = None, date_start: 'datetime' = None, date_end: 'datetime' = None, hide_completed: bool = False, tag_match: str = "any", person_match: str = "any", exclude_tag_ids: list[int] = None, exclude_person_ids: list[int] = None, exclude_tag_match: str = "any", exclude_person_match: str = "any", completed: Optional[bool] = None, due_bucket: str = None, difficulty: str = None, estimated_hours_min: int = None, estimated_hours_max: int = None, points_min: int = None, points_max: int = None) -> List[models.Reminder]:
    """
    Get a list of reminders, optionally filtered by tag IDs, person IDs, priority, and ordered by a field.
    Now supports filtering by recurrence, follow-up, color, search, and date range.
    All datetime operations are timezone-aware.
    
    Performance optimizations:
    - Uses eager loading for related entities to avoid N+1 queries
    - Optimized query building with conditional joins
    - Efficient filtering and ordering
    """
    tag_ids = tag_ids or []
    person_ids = person_ids or []
    exclude_tag_ids = exclude_tag_ids or []
    exclude_person_ids = exclude_person_ids or []
    
    # Start with base query and eager load related entities
    query = db.query(models.Reminder).options(
        joinedload(models.Reminder.tags),
        joinedload(models.Reminder.people)
    )
    
    # Apply filters efficiently
    # Apply include/exclude selections. “All” means every selected entity must be
    # associated; for exclusion, only reminders matching every excluded entity are removed.
    def apply_entity_filter(query, relationship, entity, ids, match, exclude=False):
        if not ids:
            return query
        if match == "all":
            condition = and_(*(relationship.any(entity.id == entity_id) for entity_id in ids))
            return query.filter(~condition if exclude else condition)
        condition = relationship.any(entity.id.in_(ids))
        return query.filter(~condition if exclude else condition)

    query = apply_entity_filter(query, models.Reminder.tags, models.Tag, tag_ids, tag_match)
    query = apply_entity_filter(query, models.Reminder.people, models.Person, person_ids, person_match)
    query = apply_entity_filter(query, models.Reminder.tags, models.Tag, exclude_tag_ids, exclude_tag_match, exclude=True)
    query = apply_entity_filter(query, models.Reminder.people, models.Person, exclude_person_ids, exclude_person_match, exclude=True)
    if priority:
        query = query.filter(models.Reminder.priority == priority)
    if no_tags:
        query = query.filter(~models.Reminder.tags.any())
    if no_people:
        query = query.filter(~models.Reminder.people.any())
    if completed is not None:
        query = query.filter(models.Reminder.completed == completed)
    elif hide_completed:
        query = query.filter(models.Reminder.completed == False)
    
    # --- New filters ---
    if is_recurring is not None:
        query = query.filter(models.Reminder.is_recurring == is_recurring)
    if has_followup is not None:
        if has_followup:
            query = query.filter((models.Reminder.follow_up_interval_minutes != None) | (models.Reminder.follow_up_duration_minutes != None))
        else:
            query = query.filter((models.Reminder.follow_up_interval_minutes == None) & (models.Reminder.follow_up_duration_minutes == None))
    if color:
        query = query.filter(models.Reminder.color == color)
    if difficulty:
        query = query.filter(models.Reminder.difficulty == difficulty.strip().lower())
    if estimated_hours_min is not None:
        query = query.filter(models.Reminder.estimated_hours >= estimated_hours_min)
    if estimated_hours_max is not None:
        query = query.filter(models.Reminder.estimated_hours <= estimated_hours_max)
    if points_min is not None:
        query = query.filter(models.Reminder.points >= points_min)
    if points_max is not None:
        query = query.filter(models.Reminder.points <= points_max)
    if search:
        search_term = f"%{search}%"
        query = query.filter(
            models.Reminder.title.ilike(search_term) |
            models.Reminder.description.ilike(search_term) |
            models.Reminder.parsed_text.ilike(search_term)
        )
    due_date_filter = _build_due_date_filter(no_due_date, date_start, date_end)
    if due_date_filter is not None:
        query = query.filter(due_date_filter)
    if due_bucket:
        now_utc = datetime.now(timezone.utc)
        if due_bucket == "overdue":
            query = query.filter(models.Reminder.completed.is_(False), models.Reminder.due_date < now_utc)
        elif due_bucket == "today":
            timezone_name = get_user_configured_timezone()
            try:
                local_zone = ZoneInfo(timezone_name)
            except (ZoneInfoNotFoundError, ValueError):
                local_zone = ZoneInfo("UTC")
            local_start = now_utc.astimezone(local_zone).replace(hour=0, minute=0, second=0, microsecond=0)
            local_end = local_start + timedelta(days=1)
            query = query.filter(
                models.Reminder.due_date >= local_start.astimezone(timezone.utc),
                models.Reminder.due_date < local_end.astimezone(timezone.utc),
            )
        elif due_bucket == "next_7_days":
            query = query.filter(
                models.Reminder.completed.is_(False),
                models.Reminder.due_date >= now_utc,
                models.Reminder.due_date <= now_utc + timedelta(days=7),
            )
    
    # --- Ordering ---
    if order_by:
        if order_by == 'due_soonest':
            query = query.order_by(models.Reminder.due_date.asc().nullslast())
        elif order_by == 'due_latest':
            query = query.order_by(models.Reminder.due_date.desc().nullslast())
        elif order_by == 'priority_high':
            query = query.order_by(
                case(
                    (models.Reminder.priority == 'high', 1),
                    (models.Reminder.priority == 'normal', 2),
                    (models.Reminder.priority == 'low', 3)
                ).asc()
            )
        elif order_by == 'priority_low':
            query = query.order_by(
                case(
                    (models.Reminder.priority == 'low', 1),
                    (models.Reminder.priority == 'normal', 2),
                    (models.Reminder.priority == 'high', 3)
                ).asc()
            )
        elif order_by == 'created_at_asc':
            query = query.order_by(models.Reminder.created_at.asc())
        elif order_by in {'created_at', 'created_at_desc'}:
            query = query.order_by(models.Reminder.created_at.desc())
        elif order_by == 'completed_at':
            query = query.order_by(models.Reminder.completed_at.desc().nullslast())
        elif order_by == 'title_asc':
            query = query.order_by(func.lower(models.Reminder.title).asc())
        elif order_by == 'title_desc':
            query = query.order_by(func.lower(models.Reminder.title).desc())
        elif order_by == 'effort_asc':
            query = query.order_by(models.Reminder.estimated_hours.asc().nullslast())
        elif order_by == 'effort_desc':
            query = query.order_by(models.Reminder.estimated_hours.desc().nullslast())
        elif order_by == 'points_asc':
            query = query.order_by(models.Reminder.points.asc().nullslast())
        elif order_by == 'points_desc':
            query = query.order_by(models.Reminder.points.desc().nullslast())
        elif order_by == 'tag':
            first_tag_name = db.query(func.min(models.Tag.name)).join(
                models.reminder_tags, models.reminder_tags.c.tag_id == models.Tag.id
            ).filter(models.reminder_tags.c.reminder_id == models.Reminder.id).correlate(models.Reminder).scalar_subquery()
            query = query.order_by(func.lower(first_tag_name).asc().nullslast())
        elif order_by == 'person':
            first_person_name = db.query(func.min(models.Person.name)).join(
                models.reminder_people, models.reminder_people.c.person_id == models.Person.id
            ).filter(models.reminder_people.c.reminder_id == models.Reminder.id).correlate(models.Reminder).scalar_subquery()
            query = query.order_by(func.lower(first_person_name).asc().nullslast())
        elif order_by == 'random':
            query = query.order_by(func.random())
        else:
            # Default ordering: due soonest, then created_at
            query = query.order_by(models.Reminder.due_date.asc().nullslast(), models.Reminder.created_at.desc())
    else:
        # Default ordering: due soonest, then created_at
        query = query.order_by(models.Reminder.due_date.asc().nullslast(), models.Reminder.created_at.desc())

    # Stable tie-breaker so offset/limit pages don't reshuffle equal-valued rows.
    query = query.order_by(models.Reminder.id.asc())
    
    # Execute query with pagination
    reminders = query.offset(skip).limit(limit).all()
    
    # Set overdue status efficiently (batch processing)
    now = datetime.now(timezone.utc)
    for reminder in reminders:
        if not reminder.completed and reminder.due_date:
            if reminder.due_date.tzinfo is None:
                reminder.due_date = reminder.due_date.replace(tzinfo=timezone.utc)
            reminder.overdue = reminder.due_date < now
        else:
            reminder.overdue = False
    
    return reminders

def create_reminder(
    db: Session,
    reminder: schemas.ReminderCreate,
    *,
    commit: bool = True,
) -> models.Reminder:
    """Create a new reminder with proper timezone handling."""
    # Ensure due_date is timezone-aware and converted to UTC
    due_date = ensure_utc_datetime(reminder.due_date)
    
    # Apply default follow-up settings to any due reminder unless the caller
    # supplied an explicit interval. This also covers API/HA-created reminders.
    if due_date and not reminder.follow_up_interval_minutes:
        default_followup_enabled = get_setting(db, 'default_followup_enabled')
        if default_followup_enabled == 'true':
            default_interval = get_setting(db, 'default_followup_interval_minutes')
            default_duration = get_setting(db, 'default_followup_duration_minutes')
            
            if default_interval:
                reminder.follow_up_interval_minutes = int(default_interval)
            if default_duration and not reminder.follow_up_duration_minutes:
                reminder.follow_up_duration_minutes = int(default_duration)

    db_reminder = models.Reminder(
        title=reminder.title,
        description=reminder.description,
        parsed_text=reminder.parsed_text,
        external_source=reminder.external_source,
        external_id=reminder.external_id,
        due_date=due_date,
        eta=ensure_utc_datetime(reminder.eta),
        color=reminder.color,
        priority=reminder.priority,
        difficulty=reminder.difficulty,
        points=reminder.points,
        estimated_hours=reminder.estimated_hours,
        is_recurring=reminder.is_recurring,
        rrule=reminder.rrule,
        completed=reminder.completed,
        assigned_by_id=reminder.assigned_by_id,
        completed_by_id=reminder.completed_by_id,
        follow_up_interval_minutes=reminder.follow_up_interval_minutes,
        follow_up_duration_minutes=reminder.follow_up_duration_minutes,
        last_follow_up=ensure_utc_datetime(reminder.last_follow_up),
        followup_start_time=ensure_utc_datetime(reminder.followup_start_time),
        created_at=datetime.now(timezone.utc),
        completed_at=ensure_utc_datetime(reminder.completed_at)
    )
    db.add(db_reminder)
    db.flush()
    # Add tags and people before the caller commits, so callers can atomically
    # persist related outbox events with the new reminder.
    if reminder.tag_ids:
        tags = db.query(models.Tag).filter(models.Tag.id.in_(reminder.tag_ids)).all()
        db_reminder.tags = tags
    if reminder.person_ids:
        people = db.query(models.Person).filter(models.Person.id.in_(reminder.person_ids)).all()
        db_reminder.people = people
    db.flush()
    if commit:
        db.commit()
        db.refresh(db_reminder)
    return db_reminder

def update_reminder(db: Session, reminder_id: int, reminder: schemas.ReminderCreate, *, commit: bool = True) -> Optional[models.Reminder]:
    """Update a reminder with proper timezone handling."""
    db_reminder = get_reminder(db, reminder_id)
    if not db_reminder:
        return None
    # Ensure due_date is timezone-aware and converted to UTC
    due_date = ensure_utc_datetime(reminder.due_date)
    # Preserve or explicitly update the external import identity supplied by the
    # merged API payload. Normal UI edits retain these fields automatically.
    db_reminder.title = reminder.title
    db_reminder.description = reminder.description
    db_reminder.parsed_text = reminder.parsed_text
    db_reminder.external_source = reminder.external_source
    db_reminder.external_id = reminder.external_id
    db_reminder.due_date = due_date
    db_reminder.eta = ensure_utc_datetime(reminder.eta)
    db_reminder.color = reminder.color
    db_reminder.priority = reminder.priority
    db_reminder.difficulty = reminder.difficulty
    db_reminder.points = reminder.points
    db_reminder.estimated_hours = reminder.estimated_hours
    db_reminder.is_recurring = reminder.is_recurring
    db_reminder.rrule = reminder.rrule
    db_reminder.completed = reminder.completed
    db_reminder.assigned_by_id = reminder.assigned_by_id
    db_reminder.completed_by_id = reminder.completed_by_id
    db_reminder.follow_up_interval_minutes = reminder.follow_up_interval_minutes
    db_reminder.follow_up_duration_minutes = reminder.follow_up_duration_minutes
    db_reminder.last_follow_up = ensure_utc_datetime(reminder.last_follow_up)
    db_reminder.followup_start_time = ensure_utc_datetime(reminder.followup_start_time)
    db_reminder.completed_at = ensure_utc_datetime(reminder.completed_at)
    # Update tags and people
    if reminder.tag_ids is not None:
        tags = db.query(models.Tag).filter(models.Tag.id.in_(reminder.tag_ids)).all()
        db_reminder.tags = tags
    if reminder.person_ids is not None:
        people = db.query(models.Person).filter(models.Person.id.in_(reminder.person_ids)).all()
        db_reminder.people = people
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(db_reminder)
    return db_reminder

def _delete_reminder_with_children(db: Session, reminder: models.Reminder) -> None:
    """Delete reminder-owned subtasks before removing their non-null parent FK."""
    for subtask in list(reminder.subtasks):
        db.delete(subtask)
    db.delete(reminder)


def delete_reminder(db: Session, reminder_id: int):
    """Delete a reminder and its owned subtasks in one transaction."""
    reminder = get_reminder(db, reminder_id)
    if reminder:
        try:
            _delete_reminder_with_children(db, reminder)
            db.commit()
        except Exception:
            db.rollback()
            raise

def set_overdue(reminder):
    """Set the overdue flag based on current time (timezone-aware)."""
    if not reminder.completed and reminder.due_date:
        # Ensure both are timezone-aware
        now = datetime.now(timezone.utc)
        if reminder.due_date.tzinfo is None:
            reminder.due_date = reminder.due_date.replace(tzinfo=timezone.utc)
        reminder.overdue = reminder.due_date < now
    else:
        reminder.overdue = False

def validate_rrule(rrule_str: str):
    """Validate an RRULE string."""
    try:
        rrulestr(rrule_str)
        return True
    except (ValueError, TypeError):
        return False

def _record_completion_score(
    db: Session,
    reminder: models.Reminder,
    completed_at: datetime,
) -> None:
    """Persist one completion and award its points to its recorded completer."""
    if reminder.is_recurring:
        existing = db.query(models.ReminderCompletion).filter(
            models.ReminderCompletion.reminder_id == reminder.id,
            models.ReminderCompletion.due_date == reminder.due_date,
        ).first()
    else:
        existing = db.query(models.ReminderCompletion).filter(
            models.ReminderCompletion.reminder_id == reminder.id,
        ).first()
    if existing:
        return

    person = None
    if reminder.completed_by_id is not None:
        person = db.query(models.Person).filter(models.Person.id == reminder.completed_by_id).first()
    points_earned = max(0, int(reminder.points or 0)) if person else 0
    db.add(models.ReminderCompletion(
        reminder_id=reminder.id,
        completed_at=completed_at,
        due_date=reminder.due_date,
        completed_by_id=person.id if person else None,
        points_earned=points_earned,
    ))
    if person and points_earned:
        person.score = (person.score or 0) + points_earned


def patch_reminder_complete(
    db: Session,
    reminder_id: int,
    completed: bool,
    *,
    commit: bool = True,
) -> Optional[models.Reminder]:
    """Mark a reminder complete/incomplete and advance recurring occurrences."""
    reminder = get_reminder(db, reminder_id)
    if not reminder:
        return None

    was_completed = bool(reminder.completed)
    reminder.completed = completed

    if completed:
        completed_at = datetime.now(timezone.utc)
        reminder.completed_at = completed_at

        if not was_completed:
            _record_completion_score(db, reminder, completed_at)

        if not was_completed and reminder.is_recurring and reminder.rrule and reminder.due_date:
            try:
                from zoneinfo import ZoneInfo

                timezone_name = get_user_configured_timezone()
                local_tz = ZoneInfo(timezone_name)
                def stored_utc(value):
                    if value is None:
                        return None
                    if value.tzinfo is None:
                        return value.replace(tzinfo=timezone.utc)
                    return value.astimezone(timezone.utc)

                current_due_utc = stored_utc(reminder.due_date)
                if current_due_utc is None:
                    raise ValueError("Recurring reminder has an invalid due date")
                prior_occurrences = (
                    db.query(models.ReminderCompletion)
                    .filter(models.ReminderCompletion.reminder_id == reminder.id)
                    .all()
                )
                occurrence_starts = []
                for item in prior_occurrences:
                    stored_start = stored_utc(item.due_date)
                    if stored_start is not None:
                        occurrence_starts.append(stored_start)
                original_start_utc = min([current_due_utc, *occurrence_starts])
                original_start_local = original_start_utc.astimezone(local_tz)
                current_due_local = current_due_utc.astimezone(local_tz)
                now_local = completed_at.astimezone(local_tz)

                rule = rrulestr(reminder.rrule, dtstart=original_start_local)
                next_occurrence = rule.after(max(now_local, current_due_local), inc=False)

                if next_occurrence is not None and next_occurrence > current_due_local:
                    reminder.due_date = next_occurrence.astimezone(timezone.utc)
                    reminder.completed = False
                    reminder.completed_at = None
                    for subtask in getattr(reminder, "subtasks", ()):
                        subtask.completed = False
                    reminder.last_follow_up = None
                    reminder.followup_start_time = None
            except Exception as e:
                db.rollback()
                _LOGGER.error("Error processing recurring reminder completion: %s", e, exc_info=True)
                raise
    else:
        reminder.completed_at = None

    if commit:
        db.commit()
        db.refresh(reminder)
    else:
        db.flush()
    return reminder

# ------------------- SETTINGS -------------------
def get_setting(db: Session, key: str, default: str = None) -> str:
    """Get a setting value."""
    setting = db.query(models.Settings).filter(models.Settings.key == key).first()
    return setting.value if setting else default

def set_setting(db: Session, key: str, value: str, description: str = None):
    """Set a setting value with proper timezone handling."""
    setting = db.query(models.Settings).filter(models.Settings.key == key).first()
    if setting:
        setting.value = value
        setting.description = description
        setting.updated_at = datetime.now(timezone.utc)
    else:
        setting = models.Settings(
            key=key,
            value=value,
            description=description,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc)
        )
        db.add(setting)
    db.commit()
    db.refresh(setting)
    return setting

def get_all_settings(db: Session) -> list:
    """Get all settings."""
    return db.query(models.Settings).all()

def normalize_followup_settings_for_import(settings: list[dict]) -> list[dict]:
    """Map legacy follow-up keys to canonical keys, preferring canonical input."""
    legacy_to_canonical = {
        "followup_enabled": "default_followup_enabled",
        "followup_interval_minutes": "default_followup_interval_minutes",
    }
    incoming_keys = {item.get("key") for item in settings}
    normalized = []
    for item in settings:
        key = item.get("key")
        canonical_key = legacy_to_canonical.get(key)
        if canonical_key and canonical_key in incoming_keys:
            continue
        if canonical_key:
            item = {**item, "key": canonical_key}
        normalized.append(item)
    return normalized

def initialize_default_settings(db: Session):
    """Initialize default settings with proper timezone handling."""
    # Migrate values from the earlier, unused setting names. Do not override
    # canonical values already present in a database or imported backup.
    legacy_followup_enabled = get_setting(db, "followup_enabled")
    legacy_followup_interval = get_setting(db, "followup_interval_minutes")
    defaults = [
        ("default_timezone", get_user_configured_timezone(), "Default timezone for the application"),
        ("default_followup_enabled", legacy_followup_enabled or "true", "Whether new reminders use default follow-up settings"),
        ("default_followup_interval_minutes", legacy_followup_interval or "60", "Default follow-up interval in minutes"),
        ("default_followup_duration_minutes", "1440", "Default follow-up duration in minutes"),
        ("completed_reminder_cleanup_days", "0", "Days after completion to automatically remove reminders (0 = never)"),
        ("parser_mode", "built_in", "Natural language parsing mode: built_in or llm"),
        ("parser_provider", "ollama", "LLM provider preset used when parser_mode is llm"),
        ("parser_base_url", "http://localhost:11434", "LLM API base URL"),
        ("parser_api_key", "", "LLM API key or token"),
        ("parser_model", "", "LLM model name"),
        ("parser_temperature", "0.1", "LLM sampling temperature"),
        ("parser_top_p", "0.95", "LLM nucleus sampling top_p value"),
        ("parser_top_k", "", "LLM top_k setting for local models"),
        ("parser_repeat_penalty", "", "LLM repeat penalty for local models"),
        ("parser_max_tokens", "800", "LLM max output tokens"),
        ("parser_timeout_seconds", "30", "LLM request timeout in seconds"),
        ("parser_fallback_to_builtin", "true", "Fall back to the built-in parser if the LLM fails"),
        ("parser_json_mode", "true", "Ask the LLM to return strict JSON"),
    ]
    for key, value, description in defaults:
        if not get_setting(db, key):
            set_setting(db, key, value, description)

# ------------------- COMPLETED REMINDER CLEANUP -------------------
def cleanup_completed_reminders(db: Session) -> int:
    """
    Clean up completed reminders based on the configured cleanup days setting.
    
    Args:
        db: Database session
        
    Returns:
        int: Number of reminders that were deleted
    """
    # Get the cleanup setting from the database
    cleanup_days_str = get_setting(db, "completed_reminder_cleanup_days", "0")
    
    try:
        cleanup_days = int(cleanup_days_str)
    except (ValueError, TypeError):
        _LOGGER.warning("[CLEANUP] Invalid cleanup_days setting: %s, defaulting to 0 (never)", cleanup_days_str)
        cleanup_days = 0
    
    # If cleanup_days is 0, no cleanup should be performed
    if cleanup_days == 0:
        _LOGGER.debug("[CLEANUP] Cleanup disabled (cleanup_days = 0)")
        return 0
    
    # Calculate the cutoff date for cleanup
    # Reminders completed before this date will be deleted
    cutoff_date = datetime.now(timezone.utc) - timedelta(days=cleanup_days)
    
    _LOGGER.info("[CLEANUP] Cleaning up reminders completed before %s (cleanup_days = %s)", cutoff_date, cleanup_days)
    
    # Find completed reminders that are older than the cutoff date
    # Only include non-recurring reminders or recurring reminders that have been completed
    # and have a completed_at timestamp before the cutoff
    reminders_to_delete = db.query(models.Reminder).filter(
        models.Reminder.completed == True,
        models.Reminder.completed_at.isnot(None),
        models.Reminder.completed_at < cutoff_date
    ).all()
    
    deleted_count = 0
    try:
        for reminder in reminders_to_delete:
            _LOGGER.debug(
                "[CLEANUP] Deleting completed reminder: %s - %s (completed at %s)",
                reminder.id,
                reminder.title,
                reminder.completed_at,
            )
            _delete_reminder_with_children(db, reminder)
            deleted_count += 1
        if deleted_count:
            db.commit()
            _LOGGER.info("[CLEANUP] Successfully deleted %s completed reminders", deleted_count)
    except Exception:
        db.rollback()
        _LOGGER.exception("[CLEANUP] Batch failed; rolled back all reminder deletions")
        raise

    if not deleted_count:
        _LOGGER.debug("[CLEANUP] No reminders found for cleanup")

    return deleted_count

# ------------------- UTILITY FUNCTIONS -------------------
def find_closest_person(name, db):
    """Find the closest matching person by name."""
    people = get_people(db)
    if not people:
        return None
    
    # Exact match first
    for person in people:
        if person.name.lower() == name.lower():
            return person
    
    # Fuzzy match
    best_match = None
    best_ratio = 0
    for person in people:
        ratio = difflib.SequenceMatcher(None, name.lower(), person.name.lower()).ratio()
        if ratio > best_ratio and ratio > 0.6:
            best_ratio = ratio
            best_match = person
    
    return best_match

def find_closest_tag(name, db):
    """Find the closest matching tag by name."""
    tags = get_tags(db)
    if not tags:
        return None

    # Exact match first
    for tag in tags:
        if tag.name.lower() == name.lower():
            return tag
    
    # Fuzzy match
    best_match = None
    best_ratio = 0
    for tag in tags:
        ratio = difflib.SequenceMatcher(None, name.lower(), tag.name.lower()).ratio()
        if ratio > best_ratio and ratio > 0.6:
            best_ratio = ratio
            best_match = tag
    
    return best_match

# ------------------- FOLLOW-UP PROCESSING -------------------
def get_reminders_needing_followup(db: Session) -> List[models.Reminder]:
    """Get reminders that need follow-up processing (timezone-aware)."""
    now = datetime.now(timezone.utc)
    
    # Get reminders with follow-up settings.
    # Include reminders where either the due date is past or a prior follow-up exists
    # (a prior follow-up can make the next follow-up due even if due_date is in the future).
    reminders = db.query(models.Reminder).filter(
        models.Reminder.completed == False,
        models.Reminder.follow_up_interval_minutes.isnot(None),
        models.Reminder.due_date.isnot(None),
        ((models.Reminder.due_date <= now) | (models.Reminder.last_follow_up.isnot(None)))
    ).all()
    
    reminders_needing_followup = []
    
    for reminder in reminders:
        # Clearing a due date disables due-based follow-ups. Keep this guard even
        # though the query excludes nulls so stale/in-memory objects cannot abort
        # processing for every other reminder in the batch.
        if reminder.due_date is None:
            continue
        # Ensure timezone awareness
        if reminder.due_date.tzinfo is None:
            reminder.due_date = reminder.due_date.replace(tzinfo=timezone.utc)
        
        # Check if followup duration has expired
        if reminder.follow_up_duration_minutes:
            # Calculate when followups should stop
            # Use followup_start_time if available, otherwise use the original due date
            if reminder.followup_start_time:
                followup_start = reminder.followup_start_time
                # Ensure timezone awareness
                if followup_start.tzinfo is None:
                    followup_start = followup_start.replace(tzinfo=timezone.utc)
            else:
                # If no followup_start_time is set, use the original due date
                followup_start = reminder.due_date
            
            followup_end_time = followup_start + timedelta(minutes=reminder.follow_up_duration_minutes)
            if now >= followup_end_time:
                # Duration has expired, skip this reminder
                _LOGGER.debug("[FOLLOWUP] Reminder %s (%s) duration expired at %s, stopping followups", reminder.id, reminder.title, followup_end_time)
                continue
        
        # Check if it's time for follow-up
        if should_push_due_date_forward(reminder, now, None):
            reminders_needing_followup.append(reminder)
    
    return reminders_needing_followup

def should_push_due_date_forward(reminder: models.Reminder, current_time_utc: datetime, local_tz) -> bool:
    """Determine if a reminder's due date should be pushed forward (timezone-aware)."""
    if not reminder.follow_up_interval_minutes:
        return False

    # Check if followup duration has expired
    if reminder.follow_up_duration_minutes:
        # Calculate when followups should stop
        # Use followup_start_time if available, otherwise use the original due date
        if reminder.followup_start_time:
            followup_start = reminder.followup_start_time
            # Ensure timezone awareness
            if followup_start.tzinfo is None:
                followup_start = followup_start.replace(tzinfo=timezone.utc)
        else:
            # If no followup_start_time is set, use the original due date
            followup_start = reminder.due_date
        
        followup_end_time = followup_start + timedelta(minutes=reminder.follow_up_duration_minutes)
        if current_time_utc >= followup_end_time:
            # Duration has expired, don't push forward
            _LOGGER.debug("[FOLLOWUP] Reminder %s (%s) duration expired at %s, not pushing forward", reminder.id, reminder.title, followup_end_time)
            return False

    # Ensure timezone awareness
    if reminder.due_date.tzinfo is None:
        reminder.due_date = reminder.due_date.replace(tzinfo=timezone.utc)
    
    # Calculate when the next follow-up should be
    if reminder.last_follow_up:
        if reminder.last_follow_up.tzinfo is None:
            reminder.last_follow_up = reminder.last_follow_up.replace(tzinfo=timezone.utc)
        next_followup = reminder.last_follow_up + timedelta(minutes=reminder.follow_up_interval_minutes)
    else:
        next_followup = reminder.due_date + timedelta(minutes=reminder.follow_up_interval_minutes)
    
    return current_time_utc >= next_followup

def process_followups(
    db: Session,
    enqueue_event: Optional[Callable[[Session, models.Reminder], None]] = None,
) -> List[models.Reminder]:
    """Process due follow-ups independently so one failure cannot block the batch."""
    reminders_needing_followup = get_reminders_needing_followup(db)
    processed = []

    for reminder in reminders_needing_followup:
        try:
            now = datetime.now(timezone.utc)
            if not reminder.followup_start_time:
                reminder.followup_start_time = now
            reminder.last_follow_up = now
            if enqueue_event is not None:
                enqueue_event(db, reminder)
            db.commit()
            db.refresh(reminder)
            processed.append(reminder)
        except Exception:
            db.rollback()
            _LOGGER.exception(
                "Failed to process follow-up for reminder %s; it will be retried",
                reminder.id,
            )

    return processed

def get_reminder_for_event(db: Session, reminder_id: int) -> Optional[dict]:
    """
    Get reminder data optimized for event triggering.
    Returns a dictionary with only the necessary fields to minimize memory usage.
    """
    reminder = db.query(models.Reminder).options(
        joinedload(models.Reminder.people),
        joinedload(models.Reminder.tags)
    ).filter(models.Reminder.id == reminder_id).first()
    
    if not reminder:
        return None
    
    # Format due date efficiently
    formatted_due_date = None
    if reminder.due_date:
        try:
            from dateutil import tz
            local_due = reminder.due_date.astimezone(tz=tz.tzlocal())
            formatted_due_date = local_due.strftime('%a, %b %-d, %Y — %-I:%M %p')
        except Exception:
            formatted_due_date = str(reminder.due_date)
    
    # Return minimal data structure
    return {
        "id": reminder.id,
        "title": reminder.title,
        "description": reminder.description or "",
        "priority": reminder.priority.value if hasattr(reminder.priority, "value") else (reminder.priority or "normal"),
        "due_date": format_datetime_iso(reminder.due_date) if reminder.due_date else None,
        "due_date_display": formatted_due_date,
        "color": reminder.color or "",
        "person_ids": [p.id for p in reminder.people] if reminder.people else [],
        "tag_ids": [t.id for t in reminder.tags] if reminder.tags else [],
        "is_recurring": bool(reminder.is_recurring),
        "has_followup": bool(reminder.follow_up_interval_minutes or reminder.follow_up_duration_minutes)
    }

# ------------------- SUBTASKS -------------------
def get_subtask(db: Session, subtask_id: int) -> Optional[models.Subtask]:
    """Get a subtask by its ID."""
    return db.query(models.Subtask).filter(models.Subtask.id == subtask_id).first()

def get_subtasks_for_reminder(db: Session, reminder_id: int) -> List[models.Subtask]:
    """List all subtasks for a given reminder."""
    return db.query(models.Subtask).filter(models.Subtask.reminder_id == reminder_id).order_by(models.Subtask.id.asc()).all()

def create_subtask(db: Session, subtask: 'schemas.SubtaskCreate') -> models.Subtask:
    """Create a new subtask for a reminder."""
    db_subtask = models.Subtask(
        reminder_id=subtask.reminder_id,
        title=subtask.title,
        completed=subtask.completed,
        created_at=datetime.now(timezone.utc)
    )
    db.add(db_subtask)
    db.commit()
    db.refresh(db_subtask)
    return db_subtask

def update_subtask(db: Session, subtask_id: int, subtask: 'schemas.SubtaskBase') -> Optional[models.Subtask]:
    """Update a subtask's fields."""
    db_subtask = get_subtask(db, subtask_id)
    if not db_subtask:
        return None
    db_subtask.title = subtask.title
    db_subtask.completed = subtask.completed
    db.commit()
    db.refresh(db_subtask)
    return db_subtask

def delete_subtask(db: Session, subtask_id: int) -> bool:
    """Delete a subtask by ID."""
    subtask = get_subtask(db, subtask_id)
    if not subtask:
        return False
    db.delete(subtask)
    db.commit()
    return True
