# main.py
# =============================================================================
# MAIN APPLICATION ENTRY POINT
# =============================================================================
# This is the main entry point for the KeepUp Reminders FastAPI backend application.
# It serves as a Home Assistant add-on that provides a complete reminder management system.
# 
# WHAT THIS FILE DOES:
# - Sets up the FastAPI web server
# - Defines all API endpoints (REST API routes)
# - Handles web page serving (HTML, CSS, JavaScript)
# - Manages background tasks (followup processing, cleanup, due notifications)
# - Integrates with Home Assistant via events and API calls
# - Provides database operations through CRUD functions
#
# KEY COMPONENTS:
# - FastAPI app with REST API endpoints
# - Static file serving for the web interface
# - Background task management
# - Home Assistant integration
# - Database session management
# =============================================================================

# Import all the necessary libraries and modules
from fastapi import FastAPI, Depends, HTTPException, status, Request, Body, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy.orm import Session, joinedload
from . import models, schemas, crud
import os
import ipaddress
from typing import Optional
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from .parser import parse_reminder_text, parse_reminder_text_async
import re
import unicodedata
import logging
from contextlib import asynccontextmanager
from datetime import datetime
import tzlocal
from .crud import patch_reminder_complete, find_closest_person, find_closest_tag, initialize_default_settings
from dateutil import tz
import asyncio
import threading
from datetime import datetime as _dt
import time
import json
import html as html_module
import requests
import uuid
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

# Database datetimes are stored as UTC; imports below use these for local display.
from .utils import get_user_configured_timezone

# Database session management - this creates a connection to our SQLite database
from .models import SessionLocal
from .utils import parse_iso_datetime, format_backend_datetime, ensure_utc_datetime

_LOGGER = logging.getLogger(__name__)

# =============================================================================
# HOME ASSISTANT INTEGRATION CONFIGURATION
# =============================================================================
# These settings allow the add-on to communicate with Home Assistant
# The add-on runs inside Home Assistant's supervisor environment

# Path to the add-on's configuration file (set by user in Home Assistant UI)
OPTIONS_PATH = "/data/options.json"

# URL for Home Assistant's internal API (accessible from add-ons)
HA_URL = None
HA_TOKEN = None

# Events are stored in the database outbox until Home Assistant acknowledges them.

def _enqueue_ha_event(db, event_type, event_data):
    ev = {
        "id": uuid.uuid4().hex,
        "type": event_type,
        "data": event_data,
        "ts": _dt.now(timezone.utc).isoformat(),
    }
    queued = models.QueuedEvent(id=ev["id"])
    queued.event = ev
    db.add(queued)
    return ev


def _due_event_data(reminder):
    return {
        "id": reminder.id,
        "title": reminder.title,
        "description": reminder.description,
        "due_date": format_backend_datetime(reminder.due_date),
        "person_ids": [person.id for person in reminder.people],
        "person_names": [person.name for person in reminder.people],
        "tag_ids": [tag.id for tag in reminder.tags],
        "tag_names": [tag.name for tag in reminder.tags],
        "priority": reminder.priority.value if reminder.priority is not None else None,
        "status": "due",
    }


def _enqueue_due_if_scan_would_miss(db, reminder, now=None):
    """Queue an overdue write when its due instant is already behind scan_start."""
    due_date = ensure_utc_datetime(reminder.due_date)
    if reminder.completed or due_date is None:
        return False

    now = now or datetime.now(timezone.utc)
    cursor = db.query(models.Settings).filter(
        models.Settings.key == "due_event_last_scan"
    ).first()
    last_scan = parse_iso_datetime(cursor.value) if cursor else None
    last_scan = ensure_utc_datetime(last_scan)
    catchup_floor = now - timedelta(seconds=DUE_EVENT_CATCHUP_WINDOW_SECONDS)
    scan_start = max(last_scan, catchup_floor) if last_scan else catchup_floor
    if due_date > scan_start:
        return False

    _enqueue_ha_event(db, "keepup_backend_reminder_due", _due_event_data(reminder))
    return True


def fire_ha_event(event_type, event_data, db=None):
    """Persist an event for Home Assistant; delivery is acknowledged separately.

    When a request session is supplied, append to that transaction so the
    reminder mutation and its outbox event either commit or roll back together.
    """
    if db is not None:
        return _enqueue_ha_event(db, event_type, event_data)

    db = SessionLocal()
    try:
        ev = _enqueue_ha_event(db, event_type, event_data)
        db.commit()
    except Exception:
        db.rollback()
        _LOGGER.exception("[EVENT] Failed to persist %s", event_type)
        raise
    finally:
        db.close()
    _LOGGER.debug("[EVENT] Persisted %s as %s", event_type, ev["id"])
    return ev

# =============================================================================
# DUE EVENT SCHEDULER (Background Task)
# =============================================================================
# This background task constantly monitors for reminders that have just become due
# and sends events to Home Assistant so users can be notified immediately.

due_event_running = False
due_event_thread = None
due_event_lock = threading.Lock()
recent_due_events = {}
RECENT_DUE_EVENT_TTL_SECONDS = 60
DUE_EVENT_CATCHUP_WINDOW_SECONDS = 60


def due_event_scheduler():
    """
    Background thread that checks for reminders due within a bounded catch-up window.

    The one-minute window tolerates short scheduling pauses and process restarts;
    reminders older than that are deliberately not replayed as due alerts.
    """
    from time import sleep
    
    global due_event_running

    # This loop runs until the application shuts down
    while due_event_running:
        db = None
        try:
            # Get a fresh database connection for this check
            db = SessionLocal()
            
            # Get the current time in UTC
            now = datetime.now(timezone.utc)
            
            # Recover from restarts using the last successful scan saved in the
            # same transaction as the queued events. Never replay beyond the
            # configured catch-up horizon.
            cursor_key = "due_event_last_scan"
            cursor_setting = db.query(models.Settings).filter(
                models.Settings.key == cursor_key
            ).first()
            last_scan = parse_iso_datetime(cursor_setting.value) if cursor_setting else None
            if last_scan is not None and last_scan.tzinfo is None:
                last_scan = last_scan.replace(tzinfo=timezone.utc)
            catchup_floor = now - timedelta(seconds=DUE_EVENT_CATCHUP_WINDOW_SECONDS)
            scan_start = max(last_scan, catchup_floor) if last_scan else catchup_floor

            reminders = db.query(models.Reminder).filter(
                models.Reminder.due_date != None,  # Has a due date
                models.Reminder.completed == False,  # Not completed
                models.Reminder.due_date <= now,
                models.Reminder.due_date > scan_start,
            ).all()
            
            pending_due_keys = []
            # For each reminder that just became due, queue an event in the
            # transaction, but don't mark the in-memory dedupe cache until the
            # database commit succeeds.
            for reminder in reminders:
                due_key = (reminder.id, format_backend_datetime(reminder.due_date))
                if due_key in recent_due_events:
                    continue

                # Prepare the event data with all reminder details
                # We need to format the due date properly for Home Assistant
                due_date_str = format_backend_datetime(reminder.due_date)
                
                # Build the event data that will be sent to Home Assistant
                event_data = {
                    "id": reminder.id,
                    "title": reminder.title,
                    "description": reminder.description,
                    "due_date": due_date_str,
                    "person_ids": [p.id for p in reminder.people],      # List of person IDs
                    "person_names": [p.name for p in reminder.people],  # List of person names
                    "tag_ids": [t.id for t in reminder.tags],           # List of tag IDs
                    "tag_names": [t.name for t in reminder.tags],       # List of tag names
                    "priority": reminder.priority.value if reminder.priority is not None else None,
                    "status": "due"
                }
                
                # Persist the event in this session so it commits atomically with
                # the scan cursor below.
                _enqueue_ha_event(db, "keepup_backend_reminder_due", event_data)
                pending_due_keys.append(due_key)
            
            cutoff = now.timestamp() - RECENT_DUE_EVENT_TTL_SECONDS
            for key, sent_at in list(recent_due_events.items()):
                if sent_at < cutoff:
                    recent_due_events.pop(key, None)

            if cursor_setting is None:
                cursor_setting = models.Settings(
                    key=cursor_key,
                    value=now.isoformat(),
                    description="Last successful due-event scheduler scan",
                    created_at=now,
                    updated_at=now,
                )
                db.add(cursor_setting)
            else:
                cursor_setting.value = now.isoformat()
                cursor_setting.updated_at = now
            db.commit()
            for due_key in pending_due_keys:
                recent_due_events[due_key] = now.timestamp()
            
        except Exception as e:
            if db is not None:
                db.rollback()
            _LOGGER.error("[DUE SCHEDULER] Error: %s", e, exc_info=True)
        finally:
            if db is not None:
                db.close()
        
        # Wait 1 second before checking again
        if not due_event_running:
            break
        sleep(1)

def start_due_event_scheduler():
    """
    Start the background thread that monitors for due reminders.
    
    This function creates a new thread that runs the due_event_scheduler function.
    The thread is marked as "daemon" which means it will automatically stop when
    the main application shuts down.
    """
    global due_event_running, due_event_thread
    with due_event_lock:
        if due_event_running:
            _LOGGER.debug("[DUE SCHEDULER] Due event scheduler already running")
            return
        due_event_running = True
        due_event_thread = threading.Thread(target=due_event_scheduler, daemon=True)
        due_event_thread.start()
        _LOGGER.info("[DUE SCHEDULER] Started due event scheduler thread")

def stop_due_event_scheduler():
    """Stop the due reminder monitoring thread."""
    global due_event_running
    with due_event_lock:
        due_event_running = False
        _LOGGER.info("[DUE SCHEDULER] Stopped due event scheduler thread")

# =============================================================================
# FASTAPI APPLICATION SETUP
# =============================================================================
# Create the main FastAPI application that will handle all web requests

# Create the FastAPI app with a title and support for Home Assistant ingress
# The root_path is set by Home Assistant when the add-on is accessed through ingress
@asynccontextmanager
async def app_lifespan(_app: FastAPI):
    await startup_event()
    try:
        yield
    finally:
        await shutdown_event()


app = FastAPI(
    title="KeepUp Reminder Backend",
    root_path=os.getenv("INGRESS_ENTRY", ""),
    lifespan=app_lifespan,
)

# Home Assistant Ingress proxies requests from the Supervisor gateway. Keep
# direct network requests blocked unless the add-on option explicitly enables
# LAN access; loopback remains available for local health checks.
KEEPUP_EXPOSE_LAN = os.getenv("KEEPUP_EXPOSE_LAN", "false").strip().lower() == "true"
INGRESS_GATEWAY_IP = "172.30.32.2"

@app.middleware("http")
async def enforce_ingress_or_lan_access(request: Request, call_next):
    client_host = request.client.host if request.client else ""
    try:
        is_loopback = ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        is_loopback = False

    if client_host != INGRESS_GATEWAY_IP and not is_loopback and not KEEPUP_EXPOSE_LAN:
        return JSONResponse(status_code=403, content={"detail": "LAN access is disabled; use Home Assistant Ingress."})
    return await call_next(request)

# =============================================================================
# STATIC FILE SERVING
# =============================================================================
# Mount the /gui directory so the web interface can access CSS, JavaScript, and images
# This allows the HTML pages to load their styling and interactive features

# Find the path to the gui folder (where our web interface files are stored)
static_dir = os.path.join(os.path.dirname(__file__), 'gui')

# Mount the gui folder at the /gui URL path
# html=False means we don't serve HTML files automatically (we handle those separately)
app.mount("/gui", StaticFiles(directory=static_dir, html=False), name="gui")

# =============================================================================
# BACKGROUND TASK MANAGEMENT
# =============================================================================
# These variables control the background tasks that run continuously
# to handle followup processing and cleanup operations

# Followup task control variables
followup_task_running = False      # Flag to track if the task is running
followup_task_thread = None        # Reference to the background thread
followup_task_lock = threading.Lock()  # Thread lock to prevent race conditions
followup_task_stop_event = threading.Event()

# Cleanup task control variables  
cleanup_task_running = False       # Flag to track if the task is running
cleanup_task_thread = None         # Reference to the background thread
cleanup_task_lock = threading.Lock()   # Thread lock to prevent race conditions
cleanup_task_stop_event = threading.Event()
last_cleanup_time = None           # Track when the last cleanup was performed

# =============================================================================
# HTML CONTENT MODIFICATION FOR INGRESS COMPATIBILITY
# =============================================================================
# This function modifies HTML content to work properly with Home Assistant's ingress system
# Ingress allows the add-on to be accessed through Home Assistant's web interface

def validate_ingress_base_url(value: str | None) -> str:
    """Accept only safe, relative Home Assistant ingress path segments."""
    value = str(value or "").strip().rstrip("/")
    if not value:
        return ""
    if not value.startswith("/") or value.startswith("//"):
        return ""
    segments = value[1:].split("/")
    if any(
        not segment
        or segment in {".", ".."}
        or not re.fullmatch(r"[A-Za-z0-9._~-]+", segment)
        for segment in segments
    ):
        return ""
    return value


def serialize_ingress_config(base_url: str, default_timezone: str) -> str:
    """Serialize inline JavaScript config without creating an HTML script break-out."""
    return json.dumps(
        {"baseUrl": base_url, "defaultTimezone": default_timezone},
        ensure_ascii=True,
    ).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def inject_base_url_into_html(html: str, request: Request) -> str:
    """
    Modify HTML content to work with Home Assistant's ingress system.
    
    When the add-on is accessed through Home Assistant's ingress (web interface),
    the URLs need to be adjusted to include the correct base path. This function
    injects the necessary JavaScript variables and fixes file paths.
    
    Args:
        html (str): The original HTML content
        request (Request): The FastAPI request object containing path information
        
    Returns:
        str: Modified HTML content with proper paths for ingress
    """
    raw_base_url = request.scope.get('root_path', '')
    if not raw_base_url:
        raw_base_url = request.headers.get('X-Ingress-Path', '')
    base_url = validate_ingress_base_url(raw_base_url)
    _LOGGER.debug("[LOG] Injecting validated BASE_URL: %s", base_url)

    # Remove older or previously injected bootstrap scripts before adding one
    # safely serialized configuration object.
    html = re.sub(r'<script>window.KEEPUP_CONFIG = .*?</script>', '', html, flags=re.DOTALL)
    html = re.sub(r'<script>window.BASE_URL = .*?</script>', '', html, flags=re.DOTALL)
    html = re.sub(r'<script>window.DEFAULT_TIMEZONE = .*?</script>', '', html, flags=re.DOTALL)

    # Get the user's configured timezone from settings
    # Import here to avoid circular import issues
    from .utils import get_user_configured_timezone
    default_timezone = get_user_configured_timezone()
    
    # Create the JavaScript code that will be injected into the HTML
    config_json = serialize_ingress_config(base_url, default_timezone)
    inject = (
        '<script>window.KEEPUP_CONFIG = ' + config_json + ';'
        'window.BASE_URL = window.KEEPUP_CONFIG.baseUrl;'
        'window.DEFAULT_TIMEZONE = window.KEEPUP_CONFIG.defaultTimezone;</script>'
    )
    
    # Insert the JavaScript code into the HTML head section
    html = html.replace('<head>', f'<head>\n    {inject}', 1)

    # Fix file paths for ingress compatibility
    # When accessed through ingress, relative paths need to be converted to absolute paths
    base_url_attr = html_module.escape(base_url, quote=True)
    if base_url_attr:
        # Keep the Ingress prefix intact while escaping it for HTML attributes.
        html = html.replace('src="gui/script.js"', f'src="{base_url_attr}/gui/script.js"')
        html = html.replace('src="gui/filtered.js"', f'src="{base_url_attr}/gui/filtered.js"')
        html = html.replace('href="gui/style.css"', f'href="{base_url_attr}/gui/style.css"')

    return html


# Dependency function for API routes that need a database session. It is
# defined before the event routes that register it with FastAPI.
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Endpoint for integrations to fetch queued events. Reads are non-destructive by
# default; explicit acknowledgment removes only events confirmed as processed.
@app.get("/events")
async def get_queued_events(consume: bool = False, db: Session = Depends(get_db)):
    try:
        queued = db.query(models.QueuedEvent).order_by(
            models.QueuedEvent.created_at, models.QueuedEvent.id
        ).all()
        events = [item.event for item in queued]
        if consume and queued:
            db.query(models.QueuedEvent).filter(
                models.QueuedEvent.id.in_([item.id for item in queued])
            ).delete(synchronize_session=False)
            db.commit()
        return {"events": events}
    except Exception:
        db.rollback()
        raise


class EventAcknowledgement(BaseModel):
    ids: list[str]


@app.post("/events/ack")
async def acknowledge_queued_events(
    acknowledgement: EventAcknowledgement, db: Session = Depends(get_db)
):
    """Remove only events Home Assistant confirms it processed."""
    if not acknowledgement.ids:
        return {"acknowledged": 0}
    try:
        removed = db.query(models.QueuedEvent).filter(
            models.QueuedEvent.id.in_(set(acknowledgement.ids))
        ).delete(synchronize_session=False)
        db.commit()
        return {"acknowledged": removed}
    except Exception:
        db.rollback()
        raise

# =============================================================================
# FOLLOWUP BACKGROUND TASK
# =============================================================================
# This background task processes reminders that need followup notifications
# It runs continuously to check for reminders that should send followup alerts

def _enqueue_followup_event(db, reminder):
    event_data = {
        "id": reminder.id,
        "title": reminder.title,
        "description": reminder.description,
        "due_date": format_backend_datetime(reminder.due_date),
        "person_ids": [person.id for person in reminder.people],
        "person_names": [person.name for person in reminder.people],
        "tag_ids": [tag.id for tag in reminder.tags],
        "tag_names": [tag.name for tag in reminder.tags],
        "priority": reminder.priority.value if reminder.priority is not None else None,
        "status": "followup",
    }
    fire_ha_event("keepup_backend_reminder_followup", event_data, db=db)


def followup_background_task():
    """Process and durably queue follow-ups, one reminder per transaction."""
    # Import timedelta explicitly in this function to ensure it's available in the thread context
    from datetime import timedelta
    
    global followup_task_running
    
    # This loop runs as long as the task is supposed to be running
    while followup_task_running:
        try:
            # Get a fresh database connection for this iteration
            # We get a new connection each time to avoid stale connections
            db = SessionLocal()
            try:
                reminders_needing_followup = crud.process_followups(
                    db, enqueue_event=_enqueue_followup_event
                )
                if reminders_needing_followup:
                    _LOGGER.info(
                        "[FOLLOWUP] Processed %s reminders needing followup",
                        len(reminders_needing_followup),
                    )
            except Exception as e:
                # If there's an error processing followups, log it but don't crash
                _LOGGER.error("[FOLLOWUP] Error processing followups: %s", e, exc_info=True)
            finally:
                # Always close the database connection when done
                db.close()
                
        except Exception as e:
            # If there's a critical error (like database connection issues), log it
            _LOGGER.error("[FOLLOWUP] Critical error in background task: %s", e, exc_info=True)
        
        # Wait 1 minute (60 seconds) before checking again, but wake early on stop
        if followup_task_stop_event.wait(60):
            break

def start_followup_background_task():
    """
    Start the background followup processing task.
    
    This function creates a new thread to run the followup processing task.
    It uses a lock to prevent multiple instances from starting simultaneously.
    """
    global followup_task_running, followup_task_thread
    
    # Use a lock to prevent race conditions when starting/stopping the task
    with followup_task_lock:
        if not followup_task_running:
            # Set the flag to indicate the task should run
            followup_task_running = True
            followup_task_stop_event.clear()
            
            # Create and start the background thread
            followup_task_thread = threading.Thread(target=followup_background_task, daemon=True)
            followup_task_thread.start()
            _LOGGER.info("[FOLLOWUP] Background followup task started")
        else:
            _LOGGER.debug("[FOLLOWUP] Background followup task already running")

def stop_followup_background_task():
    """
    Stop the background followup processing task.
    
    This function sets the flag to stop the background task.
    The task will stop at the next iteration of its main loop.
    """
    global followup_task_running
    
    with followup_task_lock:
        followup_task_running = False
        followup_task_stop_event.set()
        _LOGGER.info("[FOLLOWUP] Background followup task stopped")

# =============================================================================
# CLEANUP BACKGROUND TASK
# =============================================================================
# This background task automatically deletes old completed reminders to keep the database clean
# It runs daily to remove reminders that have been completed for a certain number of days

def cleanup_background_task():
    """
    Background task that runs cleanup of completed reminders daily.
    
    This function runs in a separate thread and automatically deletes completed
    reminders that are older than the configured cleanup period. This helps
    keep the database size manageable and removes clutter from old completed tasks.
    
    The cleanup runs once per day to avoid excessive database operations.
    """
    global cleanup_task_running, last_cleanup_time
    
    _LOGGER.info("[CLEANUP] Background cleanup task started")
    
    # Wait 5 minutes before first run to allow system to stabilize
    # This gives the application time to fully start up before doing cleanup
    if cleanup_task_stop_event.wait(300):
        _LOGGER.info("[CLEANUP] Background cleanup task stopped before first run")
        return
    
    # Main cleanup loop - runs continuously until stopped
    while cleanup_task_running:
        try:
            # Get the current time in UTC
            current_time = datetime.now(timezone.utc)
            
            # Determine if it's time to run cleanup
            # We run cleanup once per day (24 hours = 86400 seconds)
            should_cleanup = False
            
            if last_cleanup_time is None:
                # First time running - do cleanup immediately
                should_cleanup = True
                _LOGGER.info("[CLEANUP] Background task: First run, performing cleanup")
            else:
                # Check if 24 hours have passed since the last cleanup
                time_since_last_cleanup = current_time - last_cleanup_time
                if time_since_last_cleanup.total_seconds() >= 86400:  # 24 hours
                    should_cleanup = True
                    _LOGGER.info("[CLEANUP] Background task: 24 hours since last cleanup, performing cleanup")
                else:
                    # Calculate and log how much time is left until next cleanup
                    remaining_hours = (86400 - time_since_last_cleanup.total_seconds()) / 3600
                    _LOGGER.debug("[CLEANUP] Background task: Checked cleanup status. Next cleanup in %.1f hours", remaining_hours)
            
            # Perform cleanup if it's time
            if should_cleanup:
                # Get a fresh database connection for this cleanup operation
                db = SessionLocal()
                try:
                    # Run the actual cleanup operation
                    # This function deletes completed reminders older than the configured days
                    deleted_count = crud.cleanup_completed_reminders(db)
                    
                    # Log the results of the cleanup
                    if deleted_count > 0:
                        _LOGGER.info("[CLEANUP] Background task deleted %s completed reminders", deleted_count)
                    else:
                        _LOGGER.debug("[CLEANUP] Background task: No reminders found for cleanup")
                    
                    # Update the timestamp of the last cleanup
                    last_cleanup_time = current_time
                    
                except Exception as e:
                    # If there's an error during cleanup, log it but don't crash
                    _LOGGER.error("[CLEANUP] Error in background cleanup task: %s", e, exc_info=True)
                finally:
                    # Always close the database connection when done
                    db.close()
                    
        except Exception as e:
            # If there's a critical error, log it but continue running
            _LOGGER.error("[CLEANUP] Critical error in background cleanup task: %s", e, exc_info=True)
        
        # Sleep for 1 hour before checking again
        # This allows us to check status more frequently while still only cleaning up daily
        if cleanup_task_stop_event.wait(3600):
            break
    
    _LOGGER.info("[CLEANUP] Background cleanup task stopped")

def start_cleanup_background_task():
    """Start the background cleanup processing task."""
    global cleanup_task_running, cleanup_task_thread
    with cleanup_task_lock:
        if not cleanup_task_running:
            cleanup_task_running = True
            cleanup_task_stop_event.clear()
            cleanup_task_thread = threading.Thread(target=cleanup_background_task, daemon=True)
            cleanup_task_thread.start()
            _LOGGER.info("[CLEANUP] Background cleanup task started")
        else:
            _LOGGER.debug("[CLEANUP] Background cleanup task already running")

def stop_cleanup_background_task():
    """Stop the background cleanup processing task."""
    global cleanup_task_running
    with cleanup_task_lock:
        cleanup_task_running = False
        cleanup_task_stop_event.set()
        _LOGGER.info("[CLEANUP] Background cleanup task stopped")

# =============================================================================
# APPLICATION LIFECYCLE EVENTS
# =============================================================================
# These functions are called automatically when the FastAPI application starts or stops
# They ensure that background tasks are properly started and stopped

# Start all background tasks when the application starts up
async def startup_event():
    """
    Called automatically when the FastAPI application starts.
    
    This function starts all the background tasks that need to run continuously:
    - Followup processing task (checks for reminders needing followup notifications)
    - Due event scheduler (monitors for reminders that just became due)
    - Cleanup task (removes old completed reminders)
    """
    start_followup_background_task()    # Start followup processing
    start_due_event_scheduler()         # Start due event monitoring
    start_cleanup_background_task()     # Start cleanup task
    db = None
    try:
        db = SessionLocal()
        initialize_default_settings(db)
    except Exception as exc:
        _LOGGER.debug("[startup_event] Unable to initialize default settings: %s", exc, exc_info=True)
    finally:
        try:
            if db:
                db.close()
        except Exception:
            pass

# Stop all background tasks when the application shuts down
async def shutdown_event():
    """
    Called automatically when the FastAPI application shuts down.
    
    This function stops all background tasks gracefully to ensure
    they don't continue running after the application stops.
    """
    stop_followup_background_task()     # Stop followup processing
    stop_due_event_scheduler()          # Stop due event monitoring
    stop_cleanup_background_task()      # Stop cleanup task

# =============================================================================
# WEB PAGE SERVING ENDPOINTS
# =============================================================================
# These endpoints serve the HTML pages for the web interface
# They read the HTML files and inject necessary configuration for Home Assistant ingress

@app.get("/", response_class=HTMLResponse)
def serve_index(request: Request):
    """
    Serve the main index.html page.
    
    This endpoint serves the main web interface page when users visit the root URL.
    It reads the index.html file and injects the necessary configuration for
    Home Assistant ingress compatibility.
    
    Args:
        request (Request): The FastAPI request object
        
    Returns:
        HTMLResponse: The main web interface page
    """
    # Find the path to the gui directory where our HTML files are stored
    static_dir = os.path.join(os.path.dirname(__file__), 'gui')
    _LOGGER.debug("[LOG] / (root) accessed. static_dir: %s", static_dir)
    
    try:
        # Read the main HTML file
        with open(os.path.join(static_dir, 'index.html'), encoding='utf-8') as f:
            html = f.read()
    except Exception as e:
        # If we can't read the file, return an error page
        _LOGGER.error("[ERROR] Could not read index.html: %s", e, exc_info=True)
        return HTMLResponse(content=f"<pre>Could not read index.html: {e}</pre>", status_code=500)
    
    # Modify the HTML to work with Home Assistant ingress
    html = inject_base_url_into_html(html, request)
    return HTMLResponse(content=html)

@app.get("/filtered", response_class=HTMLResponse)
def serve_filtered(request: Request):
    """
    Serve the filtered reminders page.
    
    This endpoint serves a specialized page for viewing reminders with filters applied.
    It's similar to the main page but shows a filtered view of reminders.
    
    Args:
        request (Request): The FastAPI request object
        
    Returns:
        HTMLResponse: The filtered reminders page
    """
    # Find the path to the gui directory where our HTML files are stored
    static_dir = os.path.join(os.path.dirname(__file__), 'gui')
    _LOGGER.debug("[LOG] /filtered accessed. static_dir: %s", static_dir)
    
    try:
        # Read the filtered HTML file
        with open(os.path.join(static_dir, 'filtered.html'), encoding='utf-8') as f:
            html = f.read()
    except Exception as e:
        # If we can't read the file, return an error page
        _LOGGER.error("[ERROR] Could not read filtered.html: %s", e, exc_info=True)
        return HTMLResponse(content=f"<pre>Could not read filtered.html: {e}</pre>", status_code=500)
    
    # Modify the HTML to work with Home Assistant ingress
    html = inject_base_url_into_html(html, request)
    
    # Allow iframe embedding for Home Assistant Dashboard
    # Use permissive CSP to allow embedding in any iframe
    response = HTMLResponse(content=html)
    # Remove X-Frame-Options if it exists (don't set it to allow all frames)
    if "X-Frame-Options" in response.headers:
        del response.headers["X-Frame-Options"]
    # Set permissive CSP to allow iframe embedding
    response.headers["Content-Security-Policy"] = "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob: *; frame-ancestors *;"
    return response

# =============================================================================
# REMINDERS API ENDPOINTS
# =============================================================================
# These endpoints handle all operations related to reminders (create, read, update, delete)
# They provide the core functionality for managing reminder data

@app.get("/reminders", response_model=list[schemas.Reminder])
def list_reminders(
    skip: int = 0,                    # Number of reminders to skip (for pagination)
    limit: int = 100,                 # Maximum number of reminders to return
    tag_ids: str = None,              # Comma-separated tag IDs or names to include
    person_ids: str = None,           # Comma-separated person IDs or names to include
    tag_match: str = "any",           # Include match mode: any or all
    person_match: str = "any",        # Include match mode: any or all
    exclude_tag_ids: str = None,      # Comma-separated tag IDs or names to exclude
    exclude_person_ids: str = None,   # Comma-separated person IDs or names to exclude
    exclude_tag_match: str = "any",  # Exclude match mode: any or all
    exclude_person_match: str = "any", # Exclude match mode: any or all
    priority: str = None,             # Priority filter (case-insensitive, synonyms allowed)
    order_by: str = None,             # How to sort the results
    no_tags: bool = False,            # Show only reminders with no tags
    no_people: bool = False,          # Show only reminders with no people assigned
    no_due_date: bool = False,        # Undated-only, or include undated when a date range is also active
    hide_completed: bool = False,     # When true, exclude completed reminders (dashboard default)
    completed: Optional[bool] = None, # Explicit completion status; omitted means both statuses
    due_bucket: str = None,           # overdue, today, or next_7_days
    is_recurring: bool = None,        # Filter by whether reminder is recurring
    has_followup: bool = None,        # Filter by whether reminder has followup settings
    color: str = None,                # Filter by reminder color
    difficulty: str = None,           # easy, medium, or hard
    estimated_hours_min: int = None,  # Inclusive estimated-effort lower bound
    estimated_hours_max: int = None,  # Inclusive estimated-effort upper bound
    points_min: int = None,           # Inclusive points lower bound
    points_max: int = None,           # Inclusive points upper bound
    search: str = None,               # Free-text search in title and description
    date_start: str = None,           # Filter by due_date >= date_start (ISO format)
    date_end: str = None,             # Filter by due_date <= date_end (ISO format)
    db: Session = Depends(get_db)     # Database connection (automatically provided)
):
    """
    Get a list of reminders with optional filtering and sorting.
    
    This endpoint returns reminders based on various filters and sorting options.
    It's the main endpoint for displaying reminders in the web interface.
    
    Filtering Options:
    - tag_ids/person_ids: Comma-separated include selections; *_match is "any" or "all"
    - exclude_tag_ids/exclude_person_ids: Exclude selections; exclude_*_match is "any" or "all"
    - A match mode with an empty selection has no effect
    - priority: Supports synonyms (high/urgent/important, normal/medium, low/minor)
    - date range: Use ISO format dates (e.g., "2024-01-01T00:00:00Z")
    - no_due_date: Alone returns undated reminders; with a date range, also includes undated reminders
    - search: Searches in title and description fields
    - completed: Explicitly select completed or open reminders; omitted means either
    - due_bucket: overdue, today, or next_7_days
    - difficulty and numeric effort/points bounds can be combined with other filters
    
    Sorting Options:
    - due_soonest: Earliest due date first
    - due_latest: Latest due date first
    - priority_high: Highest priority first
    - priority_low: Lowest priority first
    - tag: Alphabetical by tag name
    - person: Alphabetical by person name
    - random: Random order
    - created_at_asc: Oldest reminder first
    - created_at or created_at_desc: Newest reminder first
    - completed_at: Newest completed first
    - title_asc/title_desc: Title alphabetical order
    - effort_asc/effort_desc: Estimated hours, shortest or longest first
    - points_asc/points_desc: Points, low or high first
    
    Returns:
        list[schemas.Reminder]: List of reminders matching the criteria
    """
    # =============================================================================
    # HELPER FUNCTIONS FOR FILTERING
    # =============================================================================
    
    # Helper function to convert names to IDs for filtering
    def resolve_ids_or_names(input_str, entity_cls):
        """
        Convert a comma-separated string of IDs or names into a list of IDs.
        
        This function allows users to filter by either IDs (numbers) or names (text).
        If a value looks like a number, it's treated as an ID. Otherwise, it's
        treated as a name and looked up in the database.
        
        Args:
            input_str (str): Comma-separated string of IDs or names
            entity_cls: The database model class (Tag or Person)
            
        Returns:
            list: List of entity IDs
        """
        if not input_str:
            return []
        
        result_ids = []
        for val in input_str.split(","):
            val = val.strip()
            if not val:
                continue
                
            try:
                # Try to convert to integer (treat as ID)
                result_ids.append(int(val))
            except ValueError:
                # If not a number, treat as name and look it up
                entity = db.query(entity_cls).filter(entity_cls.name.ilike(val)).first()
                if entity:
                    result_ids.append(entity.id)
                else:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Unknown {entity_cls.__name__.lower()} name '{val}' in filter",
                    )
        return result_ids

    # Convert tag and person filters from names to IDs
    tag_ids_list = resolve_ids_or_names(tag_ids, models.Tag)
    person_ids_list = resolve_ids_or_names(person_ids, models.Person)
    exclude_tag_ids_list = resolve_ids_or_names(exclude_tag_ids, models.Tag)
    exclude_person_ids_list = resolve_ids_or_names(exclude_person_ids, models.Person)

    def validate_match_mode(value, label):
        normalized = (value or "any").strip().lower()
        if normalized not in {"any", "all"}:
            raise HTTPException(status_code=422, detail=f"{label} must be 'any' or 'all'")
        return normalized

    tag_match = validate_match_mode(tag_match, "tag_match")
    person_match = validate_match_mode(person_match, "person_match")
    exclude_tag_match = validate_match_mode(exclude_tag_match, "exclude_tag_match")
    exclude_person_match = validate_match_mode(exclude_person_match, "exclude_person_match")

    # =============================================================================
    # PRIORITY NORMALIZATION
    # =============================================================================
    # Convert various priority terms to standard values
    priority_map = {
        "high": "high", "urgent": "high", "important": "high",      # High priority synonyms
        "normal": "normal", "medium": "normal",                      # Normal priority synonyms
        "low": "low", "minor": "low"                                 # Low priority synonyms
    }
    norm_priority = None
    if priority:
        # Convert the input priority to a standard value
        norm_priority = priority_map.get(priority.lower(), priority.lower())

    norm_difficulty = None
    if difficulty:
        norm_difficulty = difficulty.strip().lower()
        if norm_difficulty not in {"easy", "medium", "hard"}:
            raise HTTPException(status_code=422, detail="difficulty must be 'easy', 'medium', or 'hard'")
    if due_bucket and due_bucket not in {"overdue", "today", "next_7_days"}:
        raise HTTPException(status_code=422, detail="due_bucket must be 'overdue', 'today', or 'next_7_days'")
    if estimated_hours_min is not None and estimated_hours_max is not None and estimated_hours_min > estimated_hours_max:
        raise HTTPException(status_code=422, detail="estimated_hours_min must not exceed estimated_hours_max")
    if points_min is not None and points_max is not None and points_min > points_max:
        raise HTTPException(status_code=422, detail="points_min must not exceed points_max")

    # =============================================================================
    # DATE RANGE PARSING
    # =============================================================================
    # Convert ISO date strings to datetime objects for database filtering
    date_start_dt = None
    date_end_dt = None
    
    if date_start:
        date_start_dt = parse_iso_datetime(date_start)
        if date_start_dt is None:
            _LOGGER.warning("[WARN] Invalid date_start: %s", date_start)
            
    if date_end:
        date_end_dt = parse_iso_datetime(date_end)
        if date_end_dt is None:
            _LOGGER.warning("[WARN] Invalid date_end: %s", date_end)

    # =============================================================================
    # DATABASE QUERY EXECUTION
    # =============================================================================
    # Call the CRUD function to get the filtered and sorted reminders from the database
    
    reminders = crud.get_reminders(
        db,                                    # Database connection
        skip=skip,                             # Number of reminders to skip
        limit=limit,                           # Maximum number to return
        tag_ids=tag_ids_list,                  # Include tags
        person_ids=person_ids_list,            # Include people
        tag_match=tag_match,
        person_match=person_match,
        exclude_tag_ids=exclude_tag_ids_list,
        exclude_person_ids=exclude_person_ids_list,
        exclude_tag_match=exclude_tag_match,
        exclude_person_match=exclude_person_match,
        priority=norm_priority if norm_priority is not None else "",  # Filter by priority
        order_by=order_by if order_by is not None else "",           # How to sort results
        no_tags=no_tags,                       # Show only reminders with no tags
        no_people=no_people,                   # Show only reminders with no people
        no_due_date=no_due_date,               # Show only reminders with no due date
        hide_completed=hide_completed,        # Exclude completed when true
        completed=completed,
        due_bucket=due_bucket,
        is_recurring=is_recurring,             # Filter by recurrence status
        has_followup=has_followup,             # Filter by followup status
        color=color,                           # Filter by reminder color
        difficulty=norm_difficulty,
        estimated_hours_min=estimated_hours_min,
        estimated_hours_max=estimated_hours_max,
        points_min=points_min,
        points_max=points_max,
        search=search,                         # Text search in title/description
        date_start=date_start_dt,              # Filter by start date
        date_end=date_end_dt                   # Filter by end date
    )
    
    # Return the list of reminders to the client
    return reminders

@app.get("/reminders/{reminder_id}", response_model=schemas.Reminder)
def get_reminder_endpoint(reminder_id: int, db: Session = Depends(get_db)):
    """
    Get a single reminder by its ID.
    
    This endpoint retrieves a specific reminder from the database using its unique ID.
    It's used when the web interface needs to display details for a single reminder.
    
    Args:
        reminder_id (int): The unique ID of the reminder to retrieve
        db (Session): Database connection (automatically provided)
        
    Returns:
        schemas.Reminder: The reminder data
        
    Raises:
        HTTPException: 404 error if the reminder is not found
    """
    # Get the reminder from the database
    reminder = crud.get_reminder(db, reminder_id)
    
    # If the reminder doesn't exist, return a 404 error
    if not reminder:
        raise HTTPException(status_code=404, detail="Reminder not found")
    
    # Return the reminder data
    return reminder


def _merge_parser_entity_ids(request_data, field_name, current_ids, parser_ids):
    """Merge parser-found entity IDs with request context, preserving explicit clears."""
    if field_name in request_data:
        explicit_ids = list(request_data.get(field_name) or [])
        if not explicit_ids:
            return []
        return list(dict.fromkeys(explicit_ids + list(parser_ids or [])))
    return list(dict.fromkeys(list(current_ids or []) + list(parser_ids or [])))

@app.post("/reminders", response_model=schemas.Reminder, status_code=status.HTTP_201_CREATED)
async def create_reminder(request: Request, db: Session = Depends(get_db)):
    """
    Create a new reminder.
    
    This endpoint creates a new reminder in the database. It can handle two types of input:
    1. Natural language text that gets parsed into structured data
    2. Structured data provided directly from the web interface
    
    The endpoint supports both parser-based creation (from natural language) and
    modal-based creation (from the web interface form).
    
    Args:
        request (Request): The HTTP request containing reminder data
        db (Session): Database connection (automatically provided)
        
    Returns:
        schemas.Reminder: The newly created reminder
        
    Note:
        Returns HTTP 201 (Created) status code on success
    """
    # Get the JSON data from the request
    request_data = await request.json()
    data = dict(request_data)
    timezone = data.get("timezone")
    
    # =============================================================================
    # DATA CLEANUP AND VALIDATION
    # =============================================================================
    
    # Handle parsed_text field - convert "None" string to actual None
    # This happens when the frontend sends "None" as a string instead of null
    if "parsed_text" in data:
        if data["parsed_text"] == "None" or data["parsed_text"] is None:
            data["parsed_text"] = None
        elif not data["parsed_text"].strip():
            data["parsed_text"] = None
    
    # Handle followup fields - convert empty strings and 0 to None
    # This ensures consistent data types in the database
    if "follow_up_interval_minutes" in data:
        if data["follow_up_interval_minutes"] == "" or data["follow_up_interval_minutes"] == 0:
            data["follow_up_interval_minutes"] = None
    if "follow_up_duration_minutes" in data:
        if data["follow_up_duration_minutes"] == "" or data["follow_up_duration_minutes"] == 0:
            data["follow_up_duration_minutes"] = None
    
    # =============================================================================
    # REMINDER CREATION LOGIC
    # =============================================================================
    # Handle two different ways of creating reminders:
    # 1. From natural language text (parser-based)
    # 2. From structured form data (modal-based)
    
    # Check if this is a parser-based reminder (has natural language text)
    if data.get("parsed_text") and data["parsed_text"].strip():
        # =============================================================================
        # PARSER-BASED REMINDER CREATION
        # =============================================================================
        # This path is used when the user enters natural language text
        # The parser extracts structured data from the text
        
        # Parse the natural language text into structured reminder data
        if timezone is not None:
            reminder_data, _ = await parse_reminder_text_async(str(data["parsed_text"]), db, timezone=timezone)
        else:
            reminder_data, _ = await parse_reminder_text_async(str(data["parsed_text"]), db)
        
        # =============================================================================
        # MERGE PARSER DATA WITH EXISTING CONTEXT
        # =============================================================================
        # When creating from the filtered page, we want to combine parser-found entities
        # with any existing filter context (tags/people already selected)
        
        # Merge parser-found entities with any selected filter context.
        # Explicit empty lists are treated as a real clear, not as "keep parsing".
        reminder_data["tag_ids"] = _merge_parser_entity_ids(
            request_data,
            "tag_ids",
            data.get("tag_ids", []),
            reminder_data.get("tag_ids", []),
        )
        reminder_data["person_ids"] = _merge_parser_entity_ids(
            request_data,
            "person_ids",
            data.get("person_ids", []),
            reminder_data.get("person_ids", []),
        )
        
        # =============================================================================
        # DUE DATE HANDLING
        # =============================================================================
        # Handle the due date carefully - user selection takes precedence over parser
        
        user_selected_due_date_present = "due_date" in data
        user_selected_due_date = data.get("due_date")
        parser_found_due_date = reminder_data.get("due_date")

        if user_selected_due_date_present:
            # User manually selected a date in the UI - use that
            reminder_data["due_date"] = user_selected_due_date
        elif parser_found_due_date:
            # User didn't select a date, but parser found one - use parser's date
            reminder_data["due_date"] = parser_found_due_date
        # If neither user nor parser provided a date, due_date remains None
        
        # =============================================================================
        # OVERRIDE WITH EXPLICIT FIELDS
        # =============================================================================
        # Allow explicit fields from the request to override parser results
        # (except for entities and due_date which we just handled)
        for k, v in data.items():
            if k in reminder_data and k not in ["tag_ids", "person_ids", "due_date"]:
                reminder_data[k] = v
                
        # Create the reminder schema object
        reminder = schemas.ReminderCreate(**reminder_data)
        
    else:
        # =============================================================================
        # MODAL-BASED REMINDER CREATION
        # =============================================================================
        # This path is used when the user fills out the form manually
        # No parsing is needed - use the data as provided
        
        # Create the reminder directly from the provided data
        reminder = schemas.ReminderCreate(**data)
    
    # =============================================================================
    # SAVE TO DATABASE
    # =============================================================================
    # Add the reminder and a catch-up event, if needed, in one transaction.
    try:
        created = crud.create_reminder(db, reminder, commit=False)
        _enqueue_due_if_scan_would_miss(db, created)
        db.commit()
        db.refresh(created)
        return created
    except Exception:
        db.rollback()
        raise

@app.put("/reminders/{reminder_id}", response_model=schemas.Reminder)
async def update_reminder(reminder_id: int, request: Request, db: Session = Depends(get_db)):
    """
    Update an existing reminder.
    """
    request_data = await request.json()
    current = crud.get_reminder(db, reminder_id)
    if not current:
        raise HTTPException(status_code=404, detail="Reminder not found")

    # Normalize request-only fields before merging with the existing reminder.
    if "parsed_text" in request_data:
        if request_data["parsed_text"] == "None" or request_data["parsed_text"] is None:
            request_data["parsed_text"] = None
        elif not request_data["parsed_text"].strip():
            request_data["parsed_text"] = None

    if "follow_up_interval_minutes" in request_data:
        if request_data["follow_up_interval_minutes"] == "" or request_data["follow_up_interval_minutes"] == 0:
            request_data["follow_up_interval_minutes"] = None
    if "follow_up_duration_minutes" in request_data:
        if request_data["follow_up_duration_minutes"] == "" or request_data["follow_up_duration_minutes"] == 0:
            request_data["follow_up_duration_minutes"] = None

    # Start from the existing reminder so PUT can act as a partial update too.
    data = {
        "title": current.title,
        "description": current.description,
        "parsed_text": current.parsed_text,
        "external_source": current.external_source,
        "external_id": current.external_id,
        "due_date": format_backend_datetime(current.due_date),
        "eta": format_backend_datetime(current.eta),
        "color": current.color,
        "priority": current.priority.value if current.priority is not None else None,
        "difficulty": current.difficulty.value if current.difficulty is not None else None,
        "points": current.points,
        "estimated_hours": current.estimated_hours,
        "is_recurring": current.is_recurring,
        "rrule": current.rrule,
        "completed": current.completed,
        "completed_at": format_backend_datetime(current.completed_at),
        "assigned_by_id": current.assigned_by_id,
        "completed_by_id": current.completed_by_id,
        "follow_up_interval_minutes": current.follow_up_interval_minutes,
        "follow_up_duration_minutes": current.follow_up_duration_minutes,
        "last_follow_up": format_backend_datetime(current.last_follow_up),
        "followup_start_time": format_backend_datetime(current.followup_start_time),
        "tag_ids": [t.id for t in current.tags],
        "person_ids": [p.id for p in current.people],
        **request_data,
    }
    timezone = request_data.get("timezone")
    
    # Reparse only when the natural-language text changed or the caller
    # explicitly requested a refresh. Relative phrases are not stable metadata.
    requested_parsed_text = request_data.get("parsed_text")
    should_parse_text = bool(
        requested_parsed_text
        and requested_parsed_text.strip()
        and (
            requested_parsed_text.strip() != (current.parsed_text or "").strip()
            or request_data.get("reparse") is True
        )
    )
    if should_parse_text:
        if timezone is not None:
            parsed_data, _ = await parse_reminder_text_async(requested_parsed_text, db, timezone=timezone)
        else:
            parsed_data, _ = await parse_reminder_text_async(requested_parsed_text, db)

        # Start from persisted values, then apply only non-empty parser output.
        # Completion/actor fields are state, not parser-owned properties.
        reminder_data = data.copy()
        parser_owned_fields = {
            "title", "description", "due_date", "eta", "color", "priority",
            "difficulty", "points", "estimated_hours", "is_recurring", "rrule",
            "follow_up_interval_minutes", "follow_up_duration_minutes",
        }
        explicit_recurrence_stop = bool(re.search(
            r"\b(?:stop\s+(?:repeating|recurring)|do\s+not\s+repeat|don't\s+repeat|"
            r"no\s+longer\s+repeat|turn\s+off\s+(?:the\s+)?(?:repeat|recurrence))\b",
            requested_parsed_text,
            re.IGNORECASE,
        ))
        for field, value in parsed_data.items():
            if field not in parser_owned_fields or value is None:
                continue
            if field == "is_recurring" and value is False and not explicit_recurrence_stop:
                continue
            if field == "rrule" and not value and not explicit_recurrence_stop:
                continue
            if (
                field == "priority"
                and value == "normal"
                and not re.search(r"\b(?:normal|medium)\s+priority\b", requested_parsed_text, re.IGNORECASE)
            ):
                continue
            if (
                field == "color"
                and str(value).lower() == "#ff6f1f"
                and str(current.color or "").lower() != "#ff6f1f"
            ):
                continue
            reminder_data[field] = value
        if explicit_recurrence_stop:
            reminder_data["is_recurring"] = False
            reminder_data["rrule"] = None
        # Merge parser-found entities with any selected filter context.
        # Explicit empty lists are treated as a real clear, not as "keep parsing".
        reminder_data["tag_ids"] = _merge_parser_entity_ids(
            request_data,
            "tag_ids",
            data.get("tag_ids", []),
            parsed_data.get("tag_ids", []),
        )
        reminder_data["person_ids"] = _merge_parser_entity_ids(
            request_data,
            "person_ids",
            data.get("person_ids", []),
            parsed_data.get("person_ids", []),
        )
        # Handle due date: use parser-found date only if user didn't manually select one
        user_selected_due_date_present = "due_date" in request_data
        user_selected_due_date = request_data.get("due_date")
        parser_found_due_date = reminder_data.get("due_date")
        
        if user_selected_due_date_present:
            # User manually selected a date, use that
            reminder_data["due_date"] = user_selected_due_date
        elif parser_found_due_date:
            # User didn't select a date, but parser found one - use parser's date
            reminder_data["due_date"] = parser_found_due_date
        # If neither user nor parser provided a date, due_date remains None
        
        # Overwrite with any explicit fields from the request (except entities and due_date which we just handled)
        for k, v in request_data.items():
            if k in reminder_data and k not in ["tag_ids", "person_ids", "due_date"]:
                reminder_data[k] = v
        reminder = schemas.ReminderCreate(**reminder_data)
    else:
        reminder = schemas.ReminderCreate(**data)
    requested_completed = reminder.completed
    completion_transition = bool(requested_completed) != bool(current.completed)
    if completion_transition and requested_completed and current.is_recurring:
        if reminder.due_date is None:
            raise HTTPException(
                status_code=428,
                detail="due_date is required to complete a recurring occurrence",
            )
        try:
            expected_due = _occurrence_timestamp(reminder.due_date)
            current_due = _occurrence_timestamp(current.due_date)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="due_date must be an ISO datetime")
        if expected_due != current_due:
            raise HTTPException(status_code=409, detail="Reminder occurrence changed; refresh before completing")
    if completion_transition:
        # Save the other edits in the same transaction, then let the canonical
        # transition own completed/completed_at and recurring occurrence logic.
        reminder.completed = current.completed
        reminder.completed_at = ensure_utc_datetime(format_backend_datetime(current.completed_at))
    previous_due_date = ensure_utc_datetime(current.due_date)
    updated = crud.update_reminder(db, reminder_id, reminder, commit=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Reminder not found")
    if completion_transition:
        updated = crud.patch_reminder_complete(db, reminder_id, bool(requested_completed), commit=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Reminder not found")
    due_date_str = format_backend_datetime(updated.due_date)

    event_data = {
        "id": updated.id,
        "title": updated.title,
        "description": updated.description,
        "due_date": due_date_str,
        "person_ids": [p.id for p in updated.people],
        "person_names": [p.name for p in updated.people],
        "tag_ids": [t.id for t in updated.tags],
        "tag_names": [t.name for t in updated.tags],
        "priority": updated.priority.value if updated.priority is not None else None,
        "status": "updated" if not updated.completed else "completed",
    }
    try:
        fire_ha_event(
            "keepup_backend_reminder_updated",
            event_data,
            db=db,
        )
        updated_due_date = ensure_utc_datetime(updated.due_date)
        if updated_due_date is not None and updated_due_date != previous_due_date:
            _enqueue_due_if_scan_would_miss(db, updated)
        db.commit()
        db.refresh(updated)
    except Exception:
        db.rollback()
        raise
    return updated


class CalendarEventImport(BaseModel):
    """Structured calendar event supplied by the Home Assistant blueprint."""
    external_source: str
    external_id: str
    title: str
    due_date: datetime
    legacy_external_source: Optional[str] = None
    description: Optional[str] = None
    priority: str = "normal"
    tag_ids: list[int] = []
    person_ids: list[int] = []


class CalendarEventReconcile(BaseModel):
    """Current event IDs and due-date window from a successful calendar scan."""
    external_source: str
    external_ids: list[str]
    window_start: datetime
    window_end: datetime


@app.post("/reminders/import/reconcile")
def reconcile_calendar_event_imports(
    payload: CalendarEventReconcile,
    db: Session = Depends(get_db),
):
    """Complete missing imports from one successfully scanned calendar window."""
    source = payload.external_source.strip()
    if not source:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="external_source is required",
        )

    window_start = ensure_utc_datetime(payload.window_start)
    window_end = ensure_utc_datetime(payload.window_end)
    if window_end <= window_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="window_end must be later than window_start",
        )

    event_ids = {event_id.strip() for event_id in payload.external_ids if event_id.strip()}
    missing_reminders = db.query(models.Reminder).filter(
        models.Reminder.external_source == source,
        models.Reminder.external_id.notin_(event_ids),
        models.Reminder.completed.is_(False),
        models.Reminder.due_date >= window_start,
        models.Reminder.due_date <= window_end,
    ).all()

    completed_ids = []
    for reminder in missing_reminders:
        try:
            completed = patch_reminder_complete(db, reminder.id, True, commit=False)
            if completed is None:
                continue
            event_data = {
                "id": completed.id,
                "title": completed.title,
                "description": completed.description,
                "due_date": format_backend_datetime(completed.due_date),
                "person_ids": [person.id for person in completed.people],
                "person_names": [person.name for person in completed.people],
                "tag_ids": [tag.id for tag in completed.tags],
                "tag_names": [tag.name for tag in completed.tags],
                "priority": completed.priority.value if completed.priority is not None else None,
                "status": "completed",
            }
            fire_ha_event("keepup_backend_reminder_updated", event_data, db=db)
            db.commit()
            completed_ids.append(completed.id)
        except Exception:
            db.rollback()
            raise

    return {"completed_count": len(completed_ids), "completed_ids": completed_ids}


@app.post("/reminders/import", response_model=schemas.Reminder)
def import_calendar_event(payload: CalendarEventImport, db: Session = Depends(get_db)):
    """Create or refresh one imported calendar event without making duplicates."""
    source = payload.external_source.strip()
    external_id = payload.external_id.strip()
    title = payload.title.strip()
    if not source or not external_id or not title:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="external_source, external_id, and title are required",
        )

    existing = db.query(models.Reminder).filter(
        models.Reminder.external_source == source,
        models.Reminder.external_id == external_id,
    ).first()
    if existing is None and payload.legacy_external_source:
        legacy_source = payload.legacy_external_source.strip()
        if legacy_source and legacy_source != source:
            legacy_external_id = external_id
            legacy = db.query(models.Reminder).filter(
                models.Reminder.external_source == legacy_source,
                models.Reminder.external_id == legacy_external_id,
            ).first()
            if legacy is None and "::occ::" in external_id:
                legacy_series_id, _, occurrence_id = external_id.rpartition("::occ::")
                if legacy_series_id and occurrence_id:
                    candidate = db.query(models.Reminder).filter(
                        models.Reminder.external_source == legacy_source,
                        models.Reminder.external_id == legacy_series_id,
                    ).first()
                    if (
                        candidate is not None
                        and _occurrence_timestamp(candidate.due_date)
                        == _occurrence_timestamp(payload.due_date)
                    ):
                        legacy = candidate
                        legacy_external_id = legacy_series_id
            if legacy is not None:
                # Claim the old unscoped record for the first instance using an
                # atomic conditional update. Later instances create their own row.
                claimed = db.query(models.Reminder).filter(
                    models.Reminder.id == legacy.id,
                    models.Reminder.external_source == legacy_source,
                    models.Reminder.external_id == legacy_external_id,
                ).update(
                    {
                        models.Reminder.external_source: source,
                        models.Reminder.external_id: external_id,
                    },
                    synchronize_session=False,
                )
                if claimed:
                    db.expire(legacy)
                existing = db.query(models.Reminder).filter(
                    models.Reminder.external_source == source,
                    models.Reminder.external_id == external_id,
                ).first()
    if existing is None and "::occ::" in external_id:
        # Upgrade the legacy series-level identity in place for its first
        # occurrence instead of creating a duplicate during blueprint rollout.
        legacy_series_id, _, occurrence_id = external_id.rpartition("::occ::")
        if legacy_series_id and occurrence_id:
            legacy = db.query(models.Reminder).filter(
                models.Reminder.external_source == source,
                models.Reminder.external_id == legacy_series_id,
            ).first()
            if (
                legacy is not None
                and _occurrence_timestamp(legacy.due_date)
                == _occurrence_timestamp(payload.due_date)
            ):
                # Migrate only when the legacy row is demonstrably this exact
                # occurrence. A different due instant is another series date.
                legacy.external_id = external_id
                existing = legacy

    reminder_data = {
        "title": title,
        "description": payload.description,
        "due_date": payload.due_date,
        "priority": payload.priority,
        "tag_ids": list(dict.fromkeys(payload.tag_ids)),
        "person_ids": list(dict.fromkeys(payload.person_ids)),
        "external_source": source,
        "external_id": external_id,
    }

    if existing:
        # Keep completion and other KeepUp-only settings intact while refreshing
        # fields owned by the source calendar.
        previous_due_date = ensure_utc_datetime(existing.due_date)
        try:
            existing.title = title
            existing.description = payload.description
            existing.due_date = ensure_utc_datetime(payload.due_date)
            try:
                existing.priority = models.PriorityEnum(payload.priority)
            except ValueError:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid priority: {payload.priority}",
                )
            existing.tags = db.query(models.Tag).filter(
                models.Tag.id.in_(reminder_data["tag_ids"])
            ).all() if reminder_data["tag_ids"] else []
            existing.people = db.query(models.Person).filter(
                models.Person.id.in_(reminder_data["person_ids"])
            ).all() if reminder_data["person_ids"] else []
            if existing.due_date is not None and existing.due_date != previous_due_date:
                _enqueue_due_if_scan_would_miss(db, existing)
            db.commit()
            db.refresh(existing)
            return existing
        except Exception:
            db.rollback()
            raise

    try:
        created = crud.create_reminder(
            db, schemas.ReminderCreate(**reminder_data), commit=False
        )
        _enqueue_due_if_scan_would_miss(db, created)
        db.commit()
        db.refresh(created)
        return created
    except Exception:
        db.rollback()
        raise

@app.delete("/reminders/{reminder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reminder(reminder_id: int, db: Session = Depends(get_db)):
    """
    Delete a reminder by ID.
    """
    crud.delete_reminder(db, reminder_id)
    return None

def _occurrence_timestamp(value):
    """Normalize a stored/request timestamp as an instant without localizing SQLite-naive UTC."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@app.patch("/reminders/{reminder_id}/complete", response_model=schemas.Reminder)
def patch_reminder_complete_endpoint(
    reminder_id: int,
    completed: bool = Body(...),
    expected_due_date: Optional[str] = None,
    completed_by_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    current = crud.get_reminder(db, reminder_id)
    if not current:
        raise HTTPException(status_code=404, detail="Reminder not found")
    if completed and current.is_recurring and expected_due_date is None:
        raise HTTPException(
            status_code=428,
            detail="expected_due_date is required to complete a recurring occurrence",
        )
    if expected_due_date is not None:
        try:
            expected_due = _occurrence_timestamp(expected_due_date)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="expected_due_date must be an ISO datetime")
        if expected_due != _occurrence_timestamp(current.due_date):
            raise HTTPException(status_code=409, detail="Reminder occurrence changed; refresh before completing")

    if completed and completed_by_id is not None:
        if completed_by_id < 0:
            raise HTTPException(status_code=422, detail="completed_by_id must be zero or a person ID")
        if completed_by_id and not crud.get_person(db, completed_by_id):
            raise HTTPException(status_code=404, detail="Completing person not found")
        current.completed_by_id = completed_by_id or None

    reminder = patch_reminder_complete(db, reminder_id, completed, commit=False)
    if not reminder:
        raise HTTPException(status_code=404, detail="Reminder not found")
    try:
        due_date_str = format_backend_datetime(reminder.due_date)
        event_data = {
            "id": reminder.id,
            "title": reminder.title,
            "description": reminder.description,
            "due_date": due_date_str,
            "person_ids": [p.id for p in reminder.people],
            "person_names": [p.name for p in reminder.people],
            "tag_ids": [t.id for t in reminder.tags],
            "tag_names": [t.name for t in reminder.tags],
            "priority": reminder.priority.value if reminder.priority is not None else None,
            "status": "completed" if reminder.completed else "updated",
        }
        fire_ha_event("keepup_backend_reminder_updated", event_data, db=db)
        db.commit()
        db.refresh(reminder)
    except Exception:
        db.rollback()
        raise
    return reminder

# ------------------- SUBTASKS -------------------
@app.get("/reminders/{reminder_id}/subtasks", response_model=list[schemas.Subtask])
def list_subtasks(reminder_id: int, db: Session = Depends(get_db)):
    """List all subtasks for a reminder."""
    return crud.get_subtasks_for_reminder(db, reminder_id)

@app.post("/subtasks", response_model=schemas.Subtask, status_code=status.HTTP_201_CREATED)
def create_subtask(subtask: schemas.SubtaskCreate, db: Session = Depends(get_db)):
    """Create a new subtask."""
    if not crud.get_reminder(db, subtask.reminder_id):
        raise HTTPException(status_code=404, detail="Reminder not found")
    return crud.create_subtask(db, subtask)

@app.put("/subtasks/{subtask_id}", response_model=schemas.Subtask)
def update_subtask(subtask_id: int, subtask: schemas.SubtaskBase, db: Session = Depends(get_db)):
    """Update an existing subtask."""
    updated = crud.update_subtask(db, subtask_id, subtask)
    if not updated:
        raise HTTPException(status_code=404, detail="Subtask not found")
    return updated

@app.delete("/subtasks/{subtask_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subtask(subtask_id: int, db: Session = Depends(get_db)):
    """Delete a subtask by ID."""
    ok = crud.delete_subtask(db, subtask_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Subtask not found")
    return None


@app.patch("/reminders/{reminder_id}/complete-with-subtasks", response_model=schemas.Reminder)
def complete_reminder_with_subtasks_endpoint(
    reminder_id: int,
    completed_subtask_ids: list[int] = Body(...),
    expected_due_date: Optional[str] = None,
    completed_by_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """Complete selected subtasks and complete the parent only when all are selected."""
    reminder = crud.get_reminder(db, reminder_id)
    if not reminder:
        raise HTTPException(status_code=404, detail="Reminder not found")

    if reminder.is_recurring and expected_due_date is None:
        raise HTTPException(
            status_code=428,
            detail="expected_due_date is required to complete a recurring occurrence",
        )
    if expected_due_date is not None:
        try:
            expected_due = _occurrence_timestamp(expected_due_date)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="expected_due_date must be an ISO datetime")
        if expected_due != _occurrence_timestamp(reminder.due_date):
            raise HTTPException(status_code=409, detail="Reminder occurrence changed; refresh before completing")

    subtasks = crud.get_subtasks_for_reminder(db, reminder_id)
    selected_ids = set(completed_subtask_ids)
    known_ids = {subtask.id for subtask in subtasks}
    if selected_ids - known_ids:
        raise HTTPException(status_code=422, detail="Selected subtasks must belong to this reminder")

    try:
        for subtask in subtasks:
            if subtask.id in selected_ids:
                subtask.completed = True

        all_subtasks_selected = bool(subtasks) and known_ids.issubset(selected_ids)
        if all_subtasks_selected:
            return patch_reminder_complete_endpoint(
                reminder_id,
                True,
                expected_due_date=expected_due_date,
                completed_by_id=completed_by_id,
                db=db,
            )

        db.commit()
        db.refresh(reminder)
        return reminder
    except Exception:
        db.rollback()
        raise


@app.patch("/reminders/{reminder_id}/postpone", response_model=schemas.Reminder)
def patch_reminder_postpone_endpoint(reminder_id: int, hours: int = Body(...), db: Session = Depends(get_db)):
    """Postpone a reminder by a specified number of hours. If the reminder has no due date, set it to now + hours."""
    reminder = crud.get_reminder(db, reminder_id)
    if not reminder:
        raise HTTPException(status_code=404, detail="Reminder not found")
    from datetime import timedelta, datetime, timezone
    # Postpone is "from now", not "from the existing due_date".
    # This avoids surprising behavior where postponing an already-overdue reminder
    # only moves it forward relative to an old due_date timestamp.
    reminder.due_date = datetime.now(timezone.utc) + timedelta(hours=hours)

    # Reset follow-up timing metadata so that followups are recalculated from the
    # new due date instead of the original one. Without this, `last_follow_up`
    # and `followup_start_time` can cause followups to continue firing based on
    # the old schedule, which leads to extra / bursty notifications after a
    # postpone.
    try:
        # These attributes exist on the Reminder model; guard with getattr in
        # case of any legacy DB states.
        if hasattr(reminder, "followup_start_time"):
            reminder.followup_start_time = None
        if hasattr(reminder, "last_follow_up"):
            reminder.last_follow_up = None
    except Exception:
        # Never fail the postpone operation just because follow-up metadata
        # couldn't be adjusted; worst case, behavior stays as before.
        pass

    db.commit()
    db.refresh(reminder)
    
    # Fire reminder updated event after postponing
    due_date_str = format_backend_datetime(reminder.due_date)
    
    event_data = {
        "id": reminder.id,
        "title": reminder.title,
        "description": reminder.description,
        "due_date": due_date_str,
        "person_ids": [p.id for p in reminder.people],
        "person_names": [p.name for p in reminder.people],
        "tag_ids": [t.id for t in reminder.tags],
        "tag_names": [t.name for t in reminder.tags],
        "priority": reminder.priority.value if reminder.priority is not None else None,
        "status": "updated" if not reminder.completed else "completed"
    }
    fire_ha_event("keepup_backend_reminder_updated", event_data)
    
    return reminder

@app.post("/reminders/{reminder_id}/followup")
def post_reminder_followup(reminder_id: int, message: Optional[str] = Body(None), db: Session = Depends(get_db)):
    """
    Trigger a followup notification for a reminder without modifying its due date.
    This enqueues a `keepup_backend_reminder_followup` event which the integration
    can consume via the existing `/events` poller.
    """
    reminder = crud.get_reminder(db, reminder_id)
    if not reminder:
        raise HTTPException(status_code=404, detail="Reminder not found")

    # Ensure due_date is formatted as ISO UTC string like other events
    due_date_str = format_backend_datetime(reminder.due_date)

    event_data = {
        "id": reminder.id,
        "title": reminder.title,
        "description": reminder.description,
        "due_date": due_date_str,
        "person_ids": [p.id for p in reminder.people],
        "person_names": [p.name for p in reminder.people],
        "tag_ids": [t.id for t in reminder.tags],
        "tag_names": [t.name for t in reminder.tags],
        "priority": reminder.priority.value if reminder.priority is not None else None,
        "status": "followup",
        "message": message,
    }

    fire_ha_event("keepup_backend_reminder_followup", event_data)
    return {"result": "queued"}

# ------------------- TAGS -------------------
@app.get("/tags", response_model=list[schemas.Tag])
def list_tags(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    """
    List all tags (with aliases).
    """
    return crud.get_tags(db, skip=skip, limit=limit)

@app.get("/tags/{tag_id}", response_model=schemas.Tag)
def get_tag(tag_id: int, db: Session = Depends(get_db)):
    """
    Get a single tag by ID.
    """
    tag = crud.get_tag(db, tag_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    return tag

@app.post("/tags", response_model=schemas.Tag, status_code=status.HTTP_201_CREATED)
def create_tag(tag: schemas.TagCreate, db: Session = Depends(get_db)):
    """
    Create a new tag.
    """
    return crud.create_tag(db, tag)

@app.delete("/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tag(tag_id: int, db: Session = Depends(get_db)):
    """
    Delete a tag by ID.
    """
    crud.delete_tag(db, tag_id)
    return None

# --- UPDATE TAG ---
@app.put("/tags/{tag_id}", response_model=schemas.Tag)
def update_tag(tag_id: int, tag: schemas.TagUpdate, db: Session = Depends(get_db)):
    updated = crud.update_tag(db, tag_id, tag)
    if not updated:
        raise HTTPException(status_code=404, detail="Tag not found")
    return updated

# ------------------- TAG ALIASES -------------------
@app.get("/tags/{tag_id}/aliases", response_model=list[schemas.TagAlias])
def list_tag_aliases(tag_id: int, db: Session = Depends(get_db)):
    """
    List all aliases for a tag.
    """
    return crud.get_tag_aliases_for_tag(db, tag_id)

@app.post("/aliases", response_model=schemas.TagAlias, status_code=status.HTTP_201_CREATED)
def create_tag_alias(alias: schemas.TagAliasCreate, db: Session = Depends(get_db)):
    """
    Create a new alias for a tag.
    """
    return crud.create_tag_alias(db, alias)

@app.delete("/aliases/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tag_alias(alias_id: int, db: Session = Depends(get_db)):
    """
    Delete a tag alias by ID.
    """
    crud.delete_tag_alias(db, alias_id)
    return None

# --- UPDATE TAG ALIASES (replace all aliases for a tag) ---
class TagAliasesUpdate(BaseModel):
    aliases: list[str]

@app.put("/tags/{tag_id}/aliases", response_model=schemas.Tag)
def update_tag_aliases(tag_id: int, aliases_update: TagAliasesUpdate, db: Session = Depends(get_db)):
    updated = crud.update_tag_aliases(db, tag_id, aliases_update.aliases)
    if not updated:
        raise HTTPException(status_code=404, detail="Tag not found")
    return updated

# ------------------- PEOPLE -------------------
@app.get("/people", response_model=list[schemas.Person])
def list_people(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    """
    List all people.
    """
    return crud.get_people(db, skip=skip, limit=limit)

@app.get("/people/{person_id}", response_model=schemas.Person)
def get_person(person_id: int, db: Session = Depends(get_db)):
    """
    Get a single person by ID.
    """
    person = crud.get_person(db, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    return person

@app.get("/people/{person_id}/score-history", response_model=list[schemas.PersonScoreHistoryEntry])
def get_person_score_history(person_id: int, db: Session = Depends(get_db)):
    """List every attributed completion and its snapshotted point award."""
    person = crud.get_person(db, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")
    completions = (
        db.query(models.ReminderCompletion)
        .join(models.Reminder, models.ReminderCompletion.reminder_id == models.Reminder.id)
        .filter(models.ReminderCompletion.completed_by_id == person_id)
        .order_by(models.ReminderCompletion.completed_at.desc(), models.ReminderCompletion.id.desc())
        .all()
    )
    return [
        {
            "id": completion.id,
            "reminder_id": completion.reminder_id,
            "reminder_title": completion.reminder.title,
            "completed_by_id": completion.completed_by_id,
            "completed_at": format_backend_datetime(completion.completed_at),
            "points_earned": completion.points_earned or 0,
        }
        for completion in completions
    ]

@app.post("/people", response_model=schemas.Person, status_code=status.HTTP_201_CREATED)
def create_person(person: schemas.PersonCreate, db: Session = Depends(get_db)):
    """
    Create a new person.
    """
    return crud.create_person(db, person)

@app.delete("/people/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person(person_id: int, db: Session = Depends(get_db)):
    """
    Delete a person by ID.
    """
    crud.delete_person(db, person_id)
    return None

# --- UPDATE PERSON ---
@app.put("/people/{person_id}", response_model=schemas.Person)
def update_person(person_id: int, person: schemas.PersonUpdate, db: Session = Depends(get_db)):
    updated = crud.update_person(db, person_id, person)
    if not updated:
        raise HTTPException(status_code=404, detail="Person not found")
    return updated

# ------------------- PERSON ALIASES -------------------
@app.get("/people/{person_id}/aliases", response_model=list[schemas.PersonAlias])
def list_person_aliases(person_id: int, db: Session = Depends(get_db)):
    """
    List all aliases for a specific person.
    """
    return crud.get_person_aliases_for_person(db, person_id)

@app.post("/person_aliases", response_model=schemas.PersonAlias, status_code=status.HTTP_201_CREATED)
def create_person_alias(alias: schemas.PersonAliasCreate, db: Session = Depends(get_db)):
    """
    Create a new person alias.
    """
    return crud.create_person_alias(db, alias)

@app.delete("/person_aliases/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_person_alias(alias_id: int, db: Session = Depends(get_db)):
    """
    Delete a person alias by ID.
    """
    crud.delete_person_alias(db, alias_id)
    return None

class PersonAliasesUpdate(BaseModel):
    aliases: list[str]

@app.put("/people/{person_id}/aliases", response_model=schemas.Person)
def update_person_aliases(person_id: int, aliases_update: PersonAliasesUpdate, db: Session = Depends(get_db)):
    """
    Update all aliases for a person (replace existing ones).
    """
    updated = crud.update_person_aliases(db, person_id, aliases_update.aliases)
    if not updated:
        raise HTTPException(status_code=404, detail="Person not found")
    return updated

# --- QUICK ADD/PARSE ENDPOINTS ---
class ParseReminderRequest(BaseModel):
    text: str
    timezone: Optional[str] = None

class ParseReminderResponse(BaseModel):
    reminder: dict
    summary: str

@app.post("/parse_reminder_string", response_model=ParseReminderResponse)
def parse_reminder_string(req: ParseReminderRequest, db: Session = Depends(get_db)):
    """
    Parse a natural language reminder string into structured data.
    
    Example: "Remind Sally to get the mail every Wednesday at 2PM"
    """
    if req.timezone is not None:
        parsed, summary = parse_reminder_text(req.text, db, timezone=req.timezone)
    else:
        parsed, summary = parse_reminder_text(req.text, db)
    _LOGGER.debug("[PARSE_SUMMARY] %s", summary)
    return {"reminder": parsed, "summary": summary}

class ParseFollowupRequest(BaseModel):
    text: str
    missing_due_date: bool = False
    missing_tags: bool = False
    missing_people: bool = False
    allow_title_correction: bool = False
    timezone: Optional[str] = None

class ParseFollowupResponse(BaseModel):
    update: dict
    summary: str


def _normalize_followup_text(text: str) -> str:
    """Strip obvious transcription noise while keeping date/tag content intact."""
    if text is None:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    text = text.replace("\u00a0", " ").replace("\u200b", " ")
    text = text.strip()
    text = text.strip("\"'`“”‘’")
    text = re.sub(r"^[\-\*•]+\s*", "", text)
    text = re.sub(
        r"^(?:yeah|yep|yes|ok|okay|sure|yup|uh huh|uh-huh|mmh?m|please|pls|just|add|set|make it|maybe|probably|perhaps|kind of|kinda|sort of|sorta|like)\b[\s,;:.-]*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"^(?:for|with|to)\s+(?:tags?|tag|due date|deadline)\b[\s,:-]*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    text = text.strip("\"'`“”‘’")
    return text


def _split_followup_tag_candidates(text: str) -> list[str]:
    cleaned = _normalize_followup_text(text)
    if not cleaned:
        return []
    cleaned = cleaned.replace("\n", ",")
    candidates = [p.strip() for p in re.split(r"\s*(?:,|;|/|\\|&|\+|\band\b)\s*", cleaned, flags=re.IGNORECASE) if p.strip()]
    expanded = []
    for candidate in candidates:
        candidate = re.sub(r"^tags?\s*[:\-]?\s*", "", candidate, flags=re.IGNORECASE).strip()
        if candidate:
            expanded.append(candidate)
    return expanded


def _looks_like_explicit_tag_reply(text: str) -> bool:
    """Return True when a short follow-up is probably a tag-only reply."""
    cleaned = _normalize_followup_text(text).lower()
    if not cleaned:
        return False

    titleish_words = {
        "pay", "call", "buy", "send", "text", "email", "meet", "book", "set", "schedule",
        "review", "finish", "fix", "clean", "wash", "pick", "drop", "take", "make", "do",
        "check", "sign", "read", "write", "move", "plan", "remind", "remember", "pick up",
    }

    if re.search(r"\b(?:tag|tags|people|person|due date|deadline)\b", cleaned):
        return True
    if re.search(r"(?:,|;|/|\\|&|\+|\band\b)", cleaned):
        return True

    words = cleaned.split()
    if len(words) <= 2 and not re.search(r"\b(?:today|tomorrow|tonight|morning|afternoon|evening|next|this|monday|tuesday|wednesday|thursday|friday|saturday|sunday|at|in|noon|midnight|am|pm)\b", cleaned):
        if any(word in titleish_words for word in words) or cleaned.startswith("pick up "):
            return False
        return True

    return False


def _extract_followup_title_correction(text: str) -> Optional[str]:
    """Extract a replacement title only from an explicit correction phrase."""
    if not text:
        return None
    cleaned = unicodedata.normalize("NFKC", str(text))
    cleaned = cleaned.strip().strip("\"'`“”‘’")
    cleaned = re.sub(r"\s+", " ", cleaned)
    patterns = (
        r"^(?:change|rename|correct|fix)(?:\s+(?:it|that|the reminder|the title))?\s+(?:to|as)\s+(.+)$",
        r"^(?:i said|it should be|that should be|the reminder is|the title is)\s+(.+)$",
    )
    for pattern in patterns:
        match = re.match(pattern, cleaned, flags=re.IGNORECASE)
        if match:
            replacement = match.group(1).strip(" .?!,;:")
            return replacement or None
    return None


@app.post("/parse_followup_reply", response_model=ParseFollowupResponse)
def parse_followup_reply(req: ParseFollowupRequest, db: Session = Depends(get_db)):
    """Parse a short follow-up reply into reminder update fields."""
    cleaned_text = _normalize_followup_text(req.text)
    title_correction = _extract_followup_title_correction(req.text) if req.allow_title_correction else None
    parse_text = title_correction or cleaned_text or (req.text or "").strip()
    if req.timezone is not None:
        parsed, summary = parse_reminder_text(parse_text, db, timezone=req.timezone)
    else:
        parsed, summary = parse_reminder_text(parse_text, db)

    update: dict = {}
    if title_correction and parsed.get("title"):
        update["title"] = parsed.get("title")

    if req.missing_due_date and parsed.get("due_date"):
        update["due_date"] = parsed.get("due_date")

    if req.missing_tags:
        explicit_tag_reply = _looks_like_explicit_tag_reply(parse_text)
        tag_ids = list(dict.fromkeys(parsed.get("tag_ids", []))) if explicit_tag_reply else []
        if explicit_tag_reply and not tag_ids:
            for piece in _split_followup_tag_candidates(parse_text):
                tag = find_closest_tag(piece, db)
                if tag:
                    tag_ids.append(tag.id)
        tag_ids = list(dict.fromkeys(tag_ids))
        if tag_ids:
            update["tag_ids"] = tag_ids

    if req.missing_people:
        person_ids = list(dict.fromkeys(parsed.get("person_ids", [])))
        if person_ids:
            update["person_ids"] = person_ids

    _LOGGER.debug("[FOLLOWUP_PARSE_SUMMARY] %s", summary)
    return {"update": update, "summary": summary}

@app.get("/server_time")
def get_server_time():
    tz = tzlocal.get_localzone()
    now = datetime.now(tz)
    # Format: Monday, July 8, 2024 — 3:45:12 PM
    formatted = now.strftime("%A, %B %-d, %Y — %-I:%M:%S %p")
    # For Windows compatibility, use %#d and %#I if needed
    if '%' in formatted:
        try:
            formatted = now.strftime("%A, %B %#d, %Y — %#I:%M:%S %p")
        except Exception:
            pass
    return JSONResponse({"time": formatted})

@app.get("/next_reminder")
def get_next_reminder(person: str, count: int = 1, db: Session = Depends(get_db)):
    """
    Return up to 'count' next upcoming reminders for a person (by ID or name, case-insensitive),
    as a list of human-readable strings (title and due date/time in American 12-hour format).
    Uses fuzzy matching for names (handles typos, possessives, plurals, etc).
    If count==1, return a single string for backward compatibility.
    """
    _LOGGER.debug("[NEXT_REMINDER] Request for person='%s', count=%s", person, count)
    
    # Try to resolve person as ID or fuzzy name
    person_obj = None
    try:
        person_id = int(person)
        person_obj = db.query(models.Person).filter(models.Person.id == person_id).first()
        _LOGGER.debug("[NEXT_REMINDER] Resolved by ID: %s", person_obj.name if person_obj else 'Not found')
    except ValueError:
        person_obj = find_closest_person(person, db)
        _LOGGER.debug("[NEXT_REMINDER] Resolved by fuzzy name: %s", person_obj.name if person_obj else 'Not found')
    
    if not person_obj:
        result = {"result": f"No person found for '{person}' (even with fuzzy matching)"}
        _LOGGER.debug("[NEXT_REMINDER] Result: %s", result)
        return result
    
    # Find next upcoming reminders for this person
    now = datetime.now(timezone.utc)
    _LOGGER.debug("[NEXT_REMINDER] Current time (UTC): %s", now)
    
    reminders = db.query(models.Reminder).join(models.Reminder.people).filter(
        models.Person.id == person_obj.id,
        models.Reminder.due_date != None,
        models.Reminder.completed == False,
        models.Reminder.due_date > now
    ).order_by(models.Reminder.due_date.asc()).limit(count).all()
    
    _LOGGER.debug("[NEXT_REMINDER] Found %s upcoming reminders for %s", len(reminders), person_obj.name)
    for r in reminders:
        _LOGGER.debug("[NEXT_REMINDER] - %s (due: %s)", r.title, r.due_date)
    
    if not reminders:
        result = {"result": f"No upcoming reminders for {person_obj.name}"}
        _LOGGER.debug("[NEXT_REMINDER] Result: %s", result)
        return result
    
    # Format DB values as stored UTC instants in the configured user timezone.
    display_timezone = ZoneInfo(get_user_configured_timezone())
    results = []
    for r in reminders:
        stored_due = r.due_date
        if stored_due.tzinfo is None:
            stored_due = stored_due.replace(tzinfo=timezone.utc)
        local_due = stored_due.astimezone(display_timezone)
        due_str = local_due.strftime('%a, %b %-d, %Y — %-I:%M %p')
        formatted = f"{r.title} at {due_str}"
        results.append(formatted)
        _LOGGER.debug("[NEXT_REMINDER] Formatted: %s", formatted)
    
    if count == 1:
        result = {"result": results[0]}
    else:
        result = {"result": results}
    
    _LOGGER.debug("[NEXT_REMINDER] Final result: %s", result)
    return result

# ------------------- STATS ENDPOINTS -------------------
@app.get("/stats/recent_reminders", response_model=list[schemas.Reminder])
def get_recent_reminders(count: int = 10, db: Session = Depends(get_db)):
    """
    Get the most recent reminders, ordered by creation date (newest first).
    Optional 'count' parameter specifies how many reminders to return (default: 10).
    """
    reminders = db.query(models.Reminder).order_by(
        models.Reminder.created_at.desc()
    ).limit(count).all()
    
    # Set overdue status for each reminder
    for reminder in reminders:
        crud.set_overdue(reminder)
    
    return reminders

@app.get("/stats/upcoming_reminders", response_model=list[schemas.Reminder])
def get_upcoming_reminders(count: int = 10, db: Session = Depends(get_db)):
    """
    Get the next upcoming reminders, ordered by due date (earliest first).
    Optional 'count' parameter specifies how many reminders to return (default: 10).
    Only returns reminders with due dates in the future.
    """
    now = datetime.now(timezone.utc)
    
    reminders = db.query(models.Reminder).filter(
        models.Reminder.due_date != None,
        models.Reminder.due_date > now,
        models.Reminder.completed == False
    ).order_by(
        models.Reminder.due_date.asc()
    ).limit(count).all()
    
    # Set overdue status for each reminder
    for reminder in reminders:
        crud.set_overdue(reminder)
    
    return reminders

@app.get("/stats/random_reminders", response_model=list[schemas.Reminder])
def get_random_reminders(count: int = 10, db: Session = Depends(get_db)):
    """
    Get a random selection of reminders.
    Optional 'count' parameter specifies how many reminders to return (default: 10).
    """
    import random
    
    # Get all reminders first
    all_reminders = db.query(models.Reminder).all()
    
    if not all_reminders:
        return []
    
    # Select random subset
    selected_count = min(count, len(all_reminders))
    random_reminders = random.sample(all_reminders, selected_count)
    
    # Set overdue status for each reminder
    for reminder in random_reminders:
        crud.set_overdue(reminder)
    
    return random_reminders

# ------------------- FOLLOWUP ENDPOINTS -------------------

@app.get("/followups/process", response_model=list[schemas.Reminder])
def process_followups_endpoint(db: Session = Depends(get_db)):
    """
    Process all reminders that need followup notifications.
    Returns the list of reminders that need notifications sent.
    This endpoint should be called periodically by Home Assistant.
    """
    reminders_needing_followup = crud.process_followups(db)
    
    # Set overdue status for each reminder
    for reminder in reminders_needing_followup:
        crud.set_overdue(reminder)
    
    return reminders_needing_followup

@app.get("/followups/pending", response_model=list[schemas.Reminder])
def get_pending_followups(db: Session = Depends(get_db)):
    """
    Get all reminders that currently need followup notifications.
    This is a read-only endpoint for checking status.
    """
    reminders_needing_followup = crud.get_reminders_needing_followup(db)
    
    # Set overdue status for each reminder
    for reminder in reminders_needing_followup:
        crud.set_overdue(reminder)
    
    return reminders_needing_followup

@app.post("/followups/start")
def start_followup_processing():
    """Manually start the background followup processing task."""
    start_followup_background_task()
    return {"message": "Followup processing started"}

@app.post("/followups/stop")
def stop_followup_processing():
    """Manually stop the background followup processing task."""
    stop_followup_background_task()
    return {"message": "Followup processing stopped"}

@app.get("/followups/status")
def get_followup_status():
    """Get the current status of the background followup processing task."""
    global followup_task_running
    return {
        "running": followup_task_running,
        "message": "Followup processing is running" if followup_task_running else "Followup processing is stopped"
    } 

@app.post("/cleanup/start")
def start_cleanup_processing():
    """Manually start the background cleanup processing task."""
    start_cleanup_background_task()
    return {"message": "Cleanup processing started"}

@app.post("/cleanup/stop")
def stop_cleanup_processing():
    """Manually stop the background cleanup processing task."""
    stop_cleanup_background_task()
    return {"message": "Cleanup processing stopped"}

@app.get("/cleanup/status")
def get_cleanup_status(db: Session = Depends(get_db)):
    """
    Get the current status of the background cleanup processing task and configuration.
    """
    global cleanup_task_running, last_cleanup_time
    
    # Get configuration status
    cleanup_days = crud.get_setting(db, "completed_reminder_cleanup_days", "0")
    
    try:
        cleanup_days_int = int(cleanup_days)
        is_enabled = cleanup_days_int > 0
        if is_enabled:
            cutoff_date = datetime.now(timezone.utc) - timedelta(days=cleanup_days_int)
        else:
            cutoff_date = None
    except (ValueError, TypeError):
        cleanup_days_int = 0
        is_enabled = False
        cutoff_date = None
    
    # Calculate next cleanup time
    next_cleanup_time = None
    if last_cleanup_time and cleanup_task_running:
        next_cleanup_time = last_cleanup_time + timedelta(hours=24)
    
    return {
        "background_task_running": cleanup_task_running,
        "cleanup_enabled": is_enabled,
        "cleanup_days": cleanup_days_int,
        "cutoff_date": cutoff_date.isoformat() if cutoff_date else None,
        "last_cleanup_time": last_cleanup_time.isoformat() if last_cleanup_time else None,
        "next_cleanup_time": next_cleanup_time.isoformat() if next_cleanup_time else None,
        "message": f"Cleanup is {'enabled' if is_enabled else 'disabled'} (cleanup_days = {cleanup_days_int}), background task is {'running' if cleanup_task_running else 'stopped'}"
    }

@app.get("/cleanup/debug")
def get_cleanup_debug_info(db: Session = Depends(get_db)):
    """
    Get detailed debug information about the cleanup task and configuration.
    This endpoint helps troubleshoot cleanup issues.
    """
    global cleanup_task_running, last_cleanup_time, cleanup_task_thread
    
    # Get configuration status
    cleanup_days = crud.get_setting(db, "completed_reminder_cleanup_days", "0")
    
    try:
        cleanup_days_int = int(cleanup_days)
        is_enabled = cleanup_days_int > 0
        if is_enabled:
            cutoff_date = datetime.now(timezone.utc) - timedelta(days=cleanup_days_int)
        else:
            cutoff_date = None
    except (ValueError, TypeError):
        cleanup_days_int = 0
        is_enabled = False
        cutoff_date = None
    
    # Get thread info
    thread_info = None
    if cleanup_task_thread:
        thread_info = {
            "name": cleanup_task_thread.name,
            "ident": cleanup_task_thread.ident,
            "is_alive": cleanup_task_thread.is_alive(),
            "daemon": cleanup_task_thread.daemon
        }
    
    # Calculate time until next cleanup
    time_until_next = None
    if last_cleanup_time and cleanup_task_running:
        next_cleanup = last_cleanup_time + timedelta(hours=24)
        time_until_next = (next_cleanup - datetime.now(timezone.utc)).total_seconds()
    
    return {
        "background_task_running": cleanup_task_running,
        "cleanup_enabled": is_enabled,
        "cleanup_days": cleanup_days_int,
        "cutoff_date": cutoff_date.isoformat() if cutoff_date else None,
        "last_cleanup_time": last_cleanup_time.isoformat() if last_cleanup_time else None,
        "time_until_next_cleanup_seconds": time_until_next,
        "thread_info": thread_info,
        "current_time": datetime.now(timezone.utc).isoformat(),
        "message": f"Cleanup is {'enabled' if is_enabled else 'disabled'} (cleanup_days = {cleanup_days_int}), background task is {'running' if cleanup_task_running else 'stopped'}"
    }

# ------------------- SETTINGS ENDPOINTS -------------------

@app.get("/settings", response_model=list[schemas.Settings])
def get_settings_endpoint(db: Session = Depends(get_db)):
    """Get non-secret settings."""
    return [
        setting
        for setting in crud.get_all_settings(db)
        if setting.key != "parser_api_key"
    ]

@app.get("/settings/{key}", response_model=schemas.Settings)
def get_setting_endpoint(key: str, db: Session = Depends(get_db)):
    """Get a setting by key."""
    if key == "parser_api_key":
        raise HTTPException(status_code=404, detail="Setting not found")
    setting = db.query(models.Settings).filter(models.Settings.key == key).first()
    if not setting:
        raise HTTPException(status_code=404, detail="Setting not found")
    return setting

@app.put("/settings/{key}", response_model=schemas.Settings)
def set_setting_endpoint(key: str, db: Session = Depends(get_db), value: str = Body(..., embed=True)):
    """Set a setting by key."""
    setting = crud.set_setting(db, key, value)
    return setting

@app.post("/settings/init")
def initialize_settings_endpoint(db: Session = Depends(get_db)):
    """Initialize default settings if not present."""
    crud.initialize_default_settings(db)
    return {"message": "Default settings initialized"}

# ------------------- REMINDER TEMPLATE ENDPOINTS -------------------

@app.get("/reminder-templates", response_model=list[schemas.ReminderTemplate])
def list_reminder_templates(db: Session = Depends(get_db)):
    return crud.get_reminder_templates(db)

@app.post("/reminder-templates", response_model=schemas.ReminderTemplate)
def create_reminder_template_endpoint(template: schemas.ReminderTemplateCreate, db: Session = Depends(get_db)):
    name = template.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Template name is required")
    if crud.get_reminder_template_by_name(db, name):
        raise HTTPException(status_code=409, detail="Template name already exists")
    template.name = name
    return crud.create_reminder_template(db, template)

@app.put("/reminder-templates/{template_id}", response_model=schemas.ReminderTemplate)
def update_reminder_template_endpoint(template_id: int, template: schemas.ReminderTemplateUpdate, db: Session = Depends(get_db)):
    if template.name is not None:
        template.name = template.name.strip()
        if not template.name:
            raise HTTPException(status_code=400, detail="Template name is required")
        existing = crud.get_reminder_template_by_name(db, template.name)
        if existing and existing.id != template_id:
            raise HTTPException(status_code=409, detail="Template name already exists")
    updated = crud.update_reminder_template(db, template_id, template)
    if not updated:
        raise HTTPException(status_code=404, detail="Template not found")
    return updated

@app.delete("/reminder-templates/{template_id}")
def delete_reminder_template_endpoint(template_id: int, db: Session = Depends(get_db)):
    crud.delete_reminder_template(db, template_id)
    return {"message": "Template deleted"}

# ------------------- CLEANUP ENDPOINTS -------------------

@app.post("/cleanup/completed-reminders")
def cleanup_completed_reminders_endpoint(db: Session = Depends(get_db)):
    """
    Manually trigger cleanup of completed reminders based on the configured cleanup days setting.
    This endpoint can be called manually or scheduled by Home Assistant.
    """
    global last_cleanup_time
    
    deleted_count = crud.cleanup_completed_reminders(db)
    
    # Update last cleanup time for background task tracking
    last_cleanup_time = datetime.now(timezone.utc)
    
    return {
        "message": f"Cleanup completed. Deleted {deleted_count} completed reminders.",
        "deleted_count": deleted_count
    }

# ------------------- EVENT TRIGGERING ENDPOINTS -------------------

@app.post("/events/trigger_reminder_due")
def trigger_reminder_due_event(reminder_id: int, db: Session = Depends(get_db)):
    """
    Trigger a reminder due event for Home Assistant integration.
    This endpoint is called by the integration to fire events.
    Optimized for memory efficiency using dedicated CRUD function.
    """
    # Use optimized CRUD function to get reminder data
    event_data = crud.get_reminder_for_event(db, reminder_id)
    
    if not event_data:
        raise HTTPException(status_code=404, detail="Reminder not found")
    
    # Return minimal response structure
    return {
        "event_type": "keepup_backend_reminder_due",
        "event_data": event_data
    }

# ------------------- EXPORT/IMPORT ENDPOINTS -------------------

@app.get("/export")
def export_database(db: Session = Depends(get_db)):
    """
    Export all database data as a JSON file for backup.
    
    This endpoint exports all reminders, tags, people, settings, aliases,
    completions, and subtasks into a single JSON file that can be used as
    a full backup and restored later.
    
    Returns:
        JSONResponse: A JSON file containing all database data
    """
    from datetime import datetime, timezone
    
    # Collect all data from the database
    export_data = {
        "version": "1.0",
        "export_date": datetime.now(timezone.utc).isoformat(),
        "reminders": [],
        "tags": [],
        "people": [],
        "settings": [],
        "reminder_templates": [],
        "reminder_completions": [],
        "subtasks": []
    }
    
    # Export reminders with their relationships
    reminders = db.query(models.Reminder).options(
        joinedload(models.Reminder.tags),
        joinedload(models.Reminder.people),
        joinedload(models.Reminder.completions),
        joinedload(models.Reminder.subtasks)
    ).all()
    
    for reminder in reminders:
        reminder_dict = {
            "id": reminder.id,
            "title": reminder.title,
            "description": reminder.description,
            "parsed_text": reminder.parsed_text,
            "external_source": reminder.external_source,
            "external_id": reminder.external_id,
            "due_date": reminder.due_date.isoformat() if reminder.due_date else None,
            "eta": reminder.eta.isoformat() if reminder.eta else None,
            "color": reminder.color,
            "priority": reminder.priority.value if reminder.priority else None,
            "difficulty": reminder.difficulty.value if reminder.difficulty else None,
            "points": reminder.points,
            "estimated_hours": reminder.estimated_hours,
            "is_recurring": reminder.is_recurring,
            "rrule": reminder.rrule,
            "completed": reminder.completed,
            "created_at": reminder.created_at.isoformat() if reminder.created_at else None,
            "completed_at": reminder.completed_at.isoformat() if reminder.completed_at else None,
            "assigned_by_id": reminder.assigned_by_id,
            "completed_by_id": reminder.completed_by_id,
            "follow_up_interval_minutes": reminder.follow_up_interval_minutes,
            "follow_up_duration_minutes": reminder.follow_up_duration_minutes,
            "last_follow_up": reminder.last_follow_up.isoformat() if reminder.last_follow_up else None,
            "followup_start_time": reminder.followup_start_time.isoformat() if reminder.followup_start_time else None,
            "tag_ids": [tag.id for tag in reminder.tags],
            "person_ids": [person.id for person in reminder.people]
        }
        export_data["reminders"].append(reminder_dict)
    
    # Export reminder completions
    completions = db.query(models.ReminderCompletion).all()
    for completion in completions:
        completion_dict = {
            "id": completion.id,
            "reminder_id": completion.reminder_id,
            "completed_at": completion.completed_at.isoformat() if completion.completed_at else None,
            "due_date": completion.due_date.isoformat() if completion.due_date else None,
            "completed_by_id": completion.completed_by_id,
            "points_earned": completion.points_earned or 0
        }
        export_data["reminder_completions"].append(completion_dict)
    
    # Export subtasks
    subtasks = db.query(models.Subtask).all()
    for subtask in subtasks:
        subtask_dict = {
            "id": subtask.id,
            "reminder_id": subtask.reminder_id,
            "title": subtask.title,
            "completed": subtask.completed,
            "created_at": subtask.created_at.isoformat() if subtask.created_at else None
        }
        export_data["subtasks"].append(subtask_dict)
    
    # Export tags with aliases
    tags = db.query(models.Tag).options(joinedload(models.Tag.aliases)).all()
    for tag in tags:
        tag_dict = {
            "id": tag.id,
            "name": tag.name,
            "color": tag.color,
            "aliases": [alias.name for alias in tag.aliases]
        }
        export_data["tags"].append(tag_dict)
    
    # Export people with aliases
    people = db.query(models.Person).options(joinedload(models.Person.aliases)).all()
    for person in people:
        person_dict = {
            "id": person.id,
            "name": person.name,
            "color": person.color,
            "score": person.score,
            "aliases": [alias.name for alias in person.aliases]
        }
        export_data["people"].append(person_dict)
    
    # Export settings
    settings = db.query(models.Settings).all()
    for setting in settings:
        # Legacy parser keys may still exist in old databases. Secrets belong in
        # add-on environment/config files and must not be copied into backups.
        if setting.key == "parser_api_key":
            continue
        setting_dict = {
            "id": setting.id,
            "key": setting.key,
            "value": setting.value,
            "description": setting.description,
            "created_at": setting.created_at.isoformat() if setting.created_at else None,
            "updated_at": setting.updated_at.isoformat() if setting.updated_at else None
        }
        export_data["settings"].append(setting_dict)

    # Export reminder templates
    templates = db.query(models.ReminderTemplate).all()
    for template in templates:
        template_dict = {
            "id": template.id,
            "name": template.name,
            "data": template.data,
            "created_at": template.created_at.isoformat() if template.created_at else None,
            "updated_at": template.updated_at.isoformat() if template.updated_at else None,
        }
        export_data["reminder_templates"].append(template_dict)
    
    # Return as JSON file download
    from fastapi.responses import Response
    json_str = json.dumps(export_data, indent=2, ensure_ascii=False)
    return Response(
        content=json_str,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="keepup_backup_{datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")}.json"'
        }
    )

@app.post("/import")
async def import_database(request: Request, mode: str = "merge", db: Session = Depends(get_db)):
    """
    Import database data from a JSON backup file.
    
    This endpoint accepts a JSON file containing exported data and restores
    all reminders, tags, people, settings, aliases, completions, and subtasks.
    
    The import process:
    1. Clears existing data (optional, can be made configurable)
    2. Restores all entities in the correct order (tags/people first, then reminders)
    3. Recreates relationships and associations
    
    Args:
        request: The HTTP request containing the JSON file
        db: Database session
        
    Returns:
        dict: Summary of imported data
    """
    from datetime import datetime, timezone
    
    if mode not in {"replace", "append", "merge"}:
        raise HTTPException(status_code=400, detail="Invalid import mode. Use replace, append, or merge.")

    try:
        # Parse the JSON data from the request
        data = await request.json()
        
        if not isinstance(data, dict) or "version" not in data:
            raise HTTPException(status_code=400, detail="Invalid backup file format")
        if data["version"] != "1.0":
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported backup version: {data['version']!r}; expected '1.0'",
            )

        # Validate the complete backup envelope before Replace deletes anything.
        # A version-only or malformed export is not a usable recovery snapshot.
        backup_sections = (
            "reminders",
            "tags",
            "people",
            "settings",
            "reminder_templates",
            "reminder_completions",
            "subtasks",
        )
        for section in backup_sections:
            records = data.get(section)
            if not isinstance(records, list):
                raise HTTPException(
                    status_code=422,
                    detail=f"Invalid backup: '{section}' must be a list",
                )
            for index, record in enumerate(records):
                if not isinstance(record, dict):
                    raise HTTPException(
                        status_code=422,
                        detail=f"Invalid backup: '{section}[{index}]' must be an object",
                    )

        backup_datetime_fields = {
            "reminders": (
                "due_date", "eta", "created_at", "completed_at",
                "last_follow_up", "followup_start_time",
            ),
            "settings": ("created_at", "updated_at"),
            "reminder_templates": ("created_at", "updated_at"),
            "reminder_completions": ("completed_at", "due_date"),
            "subtasks": ("created_at",),
        }
        for section, fields in backup_datetime_fields.items():
            for index, record in enumerate(data[section]):
                for field in fields:
                    value = record.get(field)
                    if value is not None and parse_iso_datetime(value) is None:
                        raise HTTPException(
                            status_code=422,
                            detail=(
                                f"Invalid backup: '{section}[{index}].{field}' "
                                "must be an ISO datetime or null"
                            ),
                        )
        
        # Track what was imported
        import_summary = {
            "tags": 0,
            "people": 0,
            "reminders": 0,
            "settings": 0,
            "reminder_templates": 0,
            "completions": 0,
            "subtasks": 0,
            "errors": []
        }
        
        # Replace all application data inside the import transaction. If any
        # later row fails validation, the outer handler rolls the deletions back.
        if mode == "replace":
            db.query(models.QueuedEvent).delete(synchronize_session=False)
            db.execute(models.reminder_tags.delete())
            db.execute(models.reminder_people.delete())
            for model in (
                models.Subtask, models.ReminderCompletion, models.TagAlias,
                models.PersonAlias, models.Reminder, models.ReminderTemplate,
                models.Settings, models.Tag, models.Person,
            ):
                db.query(model).delete(synchronize_session=False)
            db.flush()

        # Helper function to parse ISO datetime strings
        # Import tags first (reminders depend on tags)
        tag_id_mapping = {}  # Map old tag IDs to new tag IDs
        for tag_data in data.get("tags", []):
            try:
                old_id = tag_data.get("id")
                # Check if tag with same name already exists
                existing_tag = db.query(models.Tag).filter(models.Tag.name == tag_data["name"]).first()
                if existing_tag:
                    tag_id_mapping[old_id] = existing_tag.id
                    if mode != "append":
                        existing_tag.color = tag_data.get("color")
                        db.flush()
                        db.query(models.TagAlias).filter(models.TagAlias.tag_id == existing_tag.id).delete()
                        for alias_name in tag_data.get("aliases", []):
                            if alias_name.strip():
                                db.add(models.TagAlias(name=alias_name.strip(), tag_id=existing_tag.id))
                        db.flush()
                else:
                    # Create new tag
                    new_tag = models.Tag(
                        name=tag_data["name"],
                        color=tag_data.get("color")
                    )
                    db.add(new_tag)
                    db.flush()
                    db.refresh(new_tag)
                    tag_id_mapping[old_id] = new_tag.id
                    # Add aliases
                    for alias_name in tag_data.get("aliases", []):
                        if alias_name.strip():
                            db.add(models.TagAlias(name=alias_name.strip(), tag_id=new_tag.id))
                    db.flush()
                import_summary["tags"] += 1
            except Exception as e:
                raise ValueError(
                    f"Error importing tag {tag_data.get('name', 'unknown')}: {e}"
                ) from e
        
        # Import people (reminders depend on people)
        person_id_mapping = {}  # Map old person IDs to new person IDs
        for person_data in data.get("people", []):
            try:
                old_id = person_data.get("id")
                # Check if person with same name already exists
                existing_person = db.query(models.Person).filter(models.Person.name == person_data["name"]).first()
                if existing_person:
                    person_id_mapping[old_id] = existing_person.id
                    if mode != "append":
                        existing_person.color = person_data.get("color")
                        existing_person.score = person_data.get("score")
                        db.flush()
                        db.query(models.PersonAlias).filter(models.PersonAlias.person_id == existing_person.id).delete()
                        for alias_name in person_data.get("aliases", []):
                            if alias_name.strip():
                                db.add(models.PersonAlias(name=alias_name.strip(), person_id=existing_person.id))
                        db.flush()
                else:
                    # Create new person
                    new_person = models.Person(
                        name=person_data["name"],
                        color=person_data.get("color"),
                        score=person_data.get("score")
                    )
                    db.add(new_person)
                    db.flush()
                    db.refresh(new_person)
                    person_id_mapping[old_id] = new_person.id
                    # Add aliases
                    for alias_name in person_data.get("aliases", []):
                        if alias_name.strip():
                            db.add(models.PersonAlias(name=alias_name.strip(), person_id=new_person.id))
                    db.flush()
                import_summary["people"] += 1
            except Exception as e:
                raise ValueError(
                    f"Error importing person {person_data.get('name', 'unknown')}: {e}"
                ) from e
        
        # Import reminders
        reminder_id_mapping = {}  # Map old reminder IDs to new reminder IDs
        for reminder_data in data.get("reminders", []):
            try:
                old_id = reminder_data.get("id")
                # Map tag and person IDs
                tag_ids = [tag_id_mapping.get(tid) for tid in reminder_data.get("tag_ids", []) if tag_id_mapping.get(tid)]
                person_ids = [person_id_mapping.get(pid) for pid in reminder_data.get("person_ids", []) if person_id_mapping.get(pid)]
                missing_tag_ids = [
                    tid
                    for tid in reminder_data.get("tag_ids", [])
                    if tid not in tag_id_mapping
                ]
                missing_person_ids = [
                    pid
                    for pid in reminder_data.get("person_ids", [])
                    if pid not in person_id_mapping
                ]
                if missing_tag_ids or missing_person_ids:
                    raise ValueError(
                        "Missing assignment references "
                        f"(tags={missing_tag_ids}, people={missing_person_ids})"
                    )
                
                # Map assigned_by and completed_by IDs
                assigned_by_id = person_id_mapping.get(reminder_data.get("assigned_by_id")) if reminder_data.get("assigned_by_id") else None
                completed_by_id = person_id_mapping.get(reminder_data.get("completed_by_id")) if reminder_data.get("completed_by_id") else None
                if reminder_data.get("assigned_by_id") and assigned_by_id is None:
                    raise ValueError(
                        f"Missing assigned_by person {reminder_data.get('assigned_by_id')}"
                    )
                if reminder_data.get("completed_by_id") and completed_by_id is None:
                    raise ValueError(
                        f"Missing completed_by person {reminder_data.get('completed_by_id')}"
                    )
                
                created_at = parse_iso_datetime(reminder_data.get("created_at")) or datetime.now(timezone.utc)
                reminder_values = {
                    "title": reminder_data["title"],
                    "description": reminder_data.get("description"),
                    "parsed_text": reminder_data.get("parsed_text"),
                    "external_source": reminder_data.get("external_source"),
                    "external_id": reminder_data.get("external_id"),
                    "due_date": parse_iso_datetime(reminder_data.get("due_date")),
                    "eta": parse_iso_datetime(reminder_data.get("eta")),
                    "color": reminder_data.get("color"),
                    "priority": models.PriorityEnum(reminder_data.get("priority", "normal")),
                    "difficulty": models.DifficultyEnum(reminder_data.get("difficulty")) if reminder_data.get("difficulty") else None,
                    "points": reminder_data.get("points"),
                    "estimated_hours": reminder_data.get("estimated_hours"),
                    "is_recurring": reminder_data.get("is_recurring", False),
                    "rrule": reminder_data.get("rrule"),
                    "completed": reminder_data.get("completed", False),
                    "created_at": created_at,
                    "completed_at": parse_iso_datetime(reminder_data.get("completed_at")),
                    "assigned_by_id": assigned_by_id,
                    "completed_by_id": completed_by_id,
                    "follow_up_interval_minutes": reminder_data.get("follow_up_interval_minutes"),
                    "follow_up_duration_minutes": reminder_data.get("follow_up_duration_minutes"),
                    "last_follow_up": parse_iso_datetime(reminder_data.get("last_follow_up")),
                    "followup_start_time": parse_iso_datetime(reminder_data.get("followup_start_time")),
                }
                existing_reminder = None
                external_source = reminder_values["external_source"]
                external_id = reminder_values["external_id"]
                if mode in {"merge", "append"} and external_source and external_id:
                    existing_reminder = db.query(models.Reminder).filter(
                        models.Reminder.external_source == external_source,
                        models.Reminder.external_id == external_id,
                    ).first()
                if mode == "merge" and existing_reminder is None and reminder_data.get("created_at"):
                    # The ID plus creation timestamp is stable for same-database
                    # backups; title/time is a fallback for imported copies.
                    if old_id is not None:
                        existing_reminder = db.query(models.Reminder).filter(
                            models.Reminder.id == old_id,
                            models.Reminder.created_at == created_at,
                        ).first()
                    if existing_reminder is None:
                        existing_reminder = db.query(models.Reminder).filter(
                            models.Reminder.title == reminder_values["title"],
                            models.Reminder.created_at == created_at,
                        ).first()

                if existing_reminder:
                    if mode != "append":
                        for field, value in reminder_values.items():
                            setattr(existing_reminder, field, value)
                    new_reminder = existing_reminder
                else:
                    new_reminder = models.Reminder(**reminder_values)
                    db.add(new_reminder)
                    db.flush()
                db.flush()
                db.refresh(new_reminder)
                reminder_id_mapping[old_id] = new_reminder.id

                # Append never overwrites an existing calendar reminder's
                # assignments; merge restores the backup assignments.
                if not (mode == "append" and existing_reminder):
                    new_reminder.tags = [
                        db.query(models.Tag).filter(models.Tag.id == tag_id).first()
                        for tag_id in tag_ids
                    ]
                    new_reminder.people = [
                        db.query(models.Person).filter(models.Person.id == person_id).first()
                        for person_id in person_ids
                    ]
                db.flush()
                import_summary["reminders"] += 1
            except Exception as e:
                raise ValueError(
                    f"Error importing reminder {reminder_data.get('title', 'unknown')}: {e}"
                ) from e
        
        # Import reminder completions
        for completion_data in data.get("reminder_completions", []):
            try:
                reminder_id = reminder_id_mapping.get(completion_data.get("reminder_id"))
                if not reminder_id:
                    raise ValueError(
                        f"Unknown reminder ID {completion_data.get('reminder_id')}"
                    )
                completed_at = parse_iso_datetime(completion_data.get("completed_at")) or datetime.now(timezone.utc)
                due_date = parse_iso_datetime(completion_data.get("due_date"))
                old_completed_by_id = completion_data.get("completed_by_id")
                completed_by_id = person_id_mapping.get(old_completed_by_id) if old_completed_by_id else None
                if old_completed_by_id and completed_by_id is None:
                    raise ValueError(f"Unknown completed-by person ID {old_completed_by_id}")
                completion_query = db.query(models.ReminderCompletion).filter(
                    models.ReminderCompletion.reminder_id == reminder_id,
                    models.ReminderCompletion.completed_at == completed_at,
                )
                if due_date is None:
                    completion_query = completion_query.filter(models.ReminderCompletion.due_date.is_(None))
                else:
                    completion_query = completion_query.filter(models.ReminderCompletion.due_date == due_date)
                existing_completion = completion_query.first() if mode in {"merge", "append"} else None
                if existing_completion is None:
                    db.add(models.ReminderCompletion(
                        reminder_id=reminder_id,
                        completed_at=completed_at,
                        due_date=due_date,
                        completed_by_id=completed_by_id,
                        points_earned=max(0, int(completion_data.get("points_earned") or 0)),
                    ))
                    db.flush()
                import_summary["completions"] += 1
            except Exception as e:
                raise ValueError(f"Error importing completion: {e}") from e
        
        # Import subtasks
        for subtask_data in data.get("subtasks", []):
            try:
                reminder_id = reminder_id_mapping.get(subtask_data.get("reminder_id"))
                if not reminder_id:
                    raise ValueError(
                        f"Unknown reminder ID {subtask_data.get('reminder_id')}"
                    )
                created_at = parse_iso_datetime(subtask_data.get("created_at")) or datetime.now(timezone.utc)
                existing_subtask = None
                if mode in {"merge", "append"}:
                    existing_subtask = db.query(models.Subtask).filter(
                        models.Subtask.reminder_id == reminder_id,
                        models.Subtask.title == subtask_data["title"],
                        models.Subtask.created_at == created_at,
                    ).first()
                if existing_subtask:
                    if mode != "append":
                        existing_subtask.completed = subtask_data.get("completed", False)
                else:
                    db.add(models.Subtask(
                        reminder_id=reminder_id,
                        title=subtask_data["title"],
                        completed=subtask_data.get("completed", False),
                        created_at=created_at,
                    ))
                    db.flush()
                import_summary["subtasks"] += 1
            except Exception as e:
                raise ValueError(f"Error importing subtask: {e}") from e
        
        # Import settings (update existing or create new)
        for setting_data in crud.normalize_followup_settings_for_import(
            data.get("settings", [])
        ):
            try:
                if setting_data.get("key") == "parser_api_key":
                    continue
                existing_setting = db.query(models.Settings).filter(models.Settings.key == setting_data["key"]).first()
                if existing_setting:
                    if mode == "append":
                        continue
                    existing_setting.value = setting_data["value"]
                    existing_setting.description = setting_data.get("description")
                    existing_setting.updated_at = datetime.now(timezone.utc)
                else:
                    new_setting = models.Settings(
                        key=setting_data["key"],
                        value=setting_data["value"],
                        description=setting_data.get("description"),
                        created_at=parse_iso_datetime(setting_data.get("created_at")) or datetime.now(timezone.utc),
                        updated_at=parse_iso_datetime(setting_data.get("updated_at")) or datetime.now(timezone.utc)
                    )
                    db.add(new_setting)
                db.flush()
                import_summary["settings"] += 1
            except Exception as e:
                raise ValueError(
                    f"Error importing setting {setting_data.get('key', 'unknown')}: {e}"
                ) from e

        # Import reminder templates (update existing or create new)
        for template_data in data.get("reminder_templates", []):
            try:
                template_values = template_data.get("data", {})
                if not isinstance(template_values, dict):
                    raise ValueError("Template data must be an object")
                template_values = dict(template_values)

                for field, id_mapping in (
                    ("assigned_by_id", person_id_mapping),
                    ("completed_by_id", person_id_mapping),
                ):
                    old_id = template_values.get(field)
                    if old_id is not None:
                        if old_id not in id_mapping:
                            raise ValueError(f"Missing template reference {field}={old_id}")
                        template_values[field] = id_mapping[old_id]

                for field, id_mapping in (
                    ("person_ids", person_id_mapping),
                    ("tag_ids", tag_id_mapping),
                ):
                    old_ids = template_values.get(field)
                    if old_ids is not None:
                        if not isinstance(old_ids, list):
                            raise ValueError(f"Template {field} must be a list")
                        missing_ids = [old_id for old_id in old_ids if old_id not in id_mapping]
                        if missing_ids:
                            raise ValueError(
                                f"Missing template references {field}={missing_ids}"
                            )
                        template_values[field] = [id_mapping[old_id] for old_id in old_ids]

                existing_template = db.query(models.ReminderTemplate).filter(models.ReminderTemplate.name == template_data["name"]).first()
                if existing_template:
                    if mode == "append":
                        continue
                    existing_template.data = template_values
                    existing_template.updated_at = datetime.now(timezone.utc)
                else:
                    new_template = models.ReminderTemplate(
                        name=template_data["name"],
                        data=template_values,
                        created_at=parse_iso_datetime(template_data.get("created_at")) or datetime.now(timezone.utc),
                        updated_at=parse_iso_datetime(template_data.get("updated_at")) or datetime.now(timezone.utc)
                    )
                    db.add(new_template)
                db.flush()
                import_summary["reminder_templates"] += 1
            except Exception as e:
                raise ValueError(
                    f"Error importing template {template_data.get('name', 'unknown')}: {e}"
                ) from e

        db.commit()
        if mode == "replace":
            recent_due_events.clear()
        return {
            "message": "Import completed",
            "summary": import_summary
        }
        
    except json.JSONDecodeError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid JSON format")
    except HTTPException:
        db.rollback()
        raise
    except (KeyError, TypeError, ValueError) as e:
        db.rollback()
        raise HTTPException(status_code=422, detail=f"Import failed: {str(e)}")
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Import failed: {str(e)}") 
