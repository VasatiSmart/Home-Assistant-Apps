# KeepUp Reminders ADDON - Complete Documentation

## Table of Contents
1. [Overview](#overview)
2. [Architecture](#architecture)
3. [File Structure](#file-structure)
4. [Database Models](#database-models)
5. [API Endpoints](#api-endpoints)
6. [Background Tasks](#background-tasks)
7. [Natural Language Parser](#natural-language-parser)
8. [Frontend GUI](#frontend-gui)
9. [Configuration](#configuration)
10. [Deployment](#deployment)
11. [Development Guide](#development-guide)
12. [Troubleshooting](#troubleshooting)

---

## Overview

The KeepUp Reminders ADDON is a comprehensive reminder management system designed for Home Assistant. It provides:

- **Natural language parsing** for creating reminders
- **Tag and person management** with aliases
- **Recurring reminders** with RRULE support
- **Follow-up notifications** with configurable intervals
- **Priority levels** and color coding
- **Web-based GUI** for easy management
- **Home Assistant integration** via events and API
- **Automatic cleanup** of completed reminders

### Key Features
- **Smart Parsing**: Understands natural language like "Remind John to get groceries tomorrow at 3pm"
- **Flexible Filtering**: Filter by tags, people, priority, dates, and more
- **Background Processing**: Automatic follow-ups and cleanup tasks
- **Timezone Support**: Full timezone awareness with user-configurable defaults
- **Home Assistant Events**: Fires events for integration with automations

---

## Architecture

### High-Level Architecture
```
┌─────────────────┐    ┌─────────────────┐    ┌─────────────────┐
│   Frontend GUI  │    │   FastAPI App   │    │   SQLite DB     │
│   (HTML/CSS/JS) │◄──►│   (main.py)     │◄──►│   (reminders.db)│
└─────────────────┘    └─────────────────┘    └─────────────────┘
                              │
                              ▼
                       ┌─────────────────┐
                       │ Home Assistant  │
                       │   Events/API    │
                       └─────────────────┘
```

### Component Breakdown

1. **FastAPI Backend** (`main.py`): REST API server handling all requests
2. **Database Layer** (`models.py`, `crud.py`): SQLAlchemy ORM for data persistence
3. **Parser Engine** (`parser.py`): Natural language processing for reminder creation
4. **Frontend GUI** (`gui/`): Web interface for user interaction
5. **Background Tasks**: Automated follow-ups and cleanup processes

### Data Flow
1. User creates reminder via GUI or API
2. Parser extracts structured data from natural language
3. Data is validated and stored in SQLite database
4. Background tasks monitor for due dates and follow-ups
5. Events are fired to Home Assistant for integration

---

## File Structure

```
ADDON/
├── app/                          # Main application code
│   ├── __init__.py              # Package initialization
│   ├── main.py                  # FastAPI application and endpoints
│   ├── models.py                # SQLAlchemy database models
│   ├── schemas.py               # Pydantic validation schemas
│   ├── crud.py                  # Database CRUD operations
│   ├── parser.py                # Natural language parser
│   ├── utils.py                 # Utility functions
│   └── gui/                     # Frontend web interface
│       ├── index.html           # Main page
│       ├── filtered.html        # Filtered view page
│       ├── script.js            # Main JavaScript
│       ├── filtered.js          # Filtered view JavaScript
│       ├── style.css            # Styling
│       └── *.svg                # Logo and icons
├── config.yaml                  # Addon configuration
├── Dockerfile                   # Container definition
├── requirements.txt             # Python dependencies
└── data/                        # Persistent data storage
    └── reminders.db             # SQLite database
```

---

## Database Models

### Core Models

#### Reminder
The central model representing a reminder task.

```python
class Reminder(Base):
    id = Column(Integer, primary_key=True)
    title = Column(String, nullable=False)                    # Reminder title
    description = Column(String, nullable=True)               # Optional description
    parsed_text = Column(String, nullable=True)               # Original input text
    due_date = Column(DateTime(timezone=True), nullable=True) # Due date (UTC)
    color = Column(String, nullable=True)                     # Color coding
    priority = Column(SqlEnum(PriorityEnum), default="normal") # Priority level
    is_recurring = Column(Boolean, default=False)             # Recurring flag
    rrule = Column(String, nullable=True)                     # RRULE string
    completed = Column(Boolean, default=False)                # Completion status
    follow_up_interval_minutes = Column(Integer, nullable=True) # Follow-up interval
    follow_up_duration_minutes = Column(Integer, nullable=True) # Follow-up duration
    last_follow_up = Column(DateTime(timezone=True), nullable=True) # Last follow-up
    followup_start_time = Column(DateTime(timezone=True), nullable=True) # Start time
    created_at = Column(DateTime(timezone=True), default=now) # Creation time
    completed_at = Column(DateTime(timezone=True), nullable=True) # Completion time
```

**Key Features:**
- All datetime fields are timezone-aware and stored as UTC
- Supports recurring reminders via RRULE (RFC 5545)
- Follow-up system with configurable intervals
- Priority levels: low, normal, high

#### Tag
Represents categories or labels for reminders.

```python
class Tag(Base):
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)                     # Tag name
    color = Column(String, nullable=True)                     # Color coding
    aliases = relationship('TagAlias', cascade='all, delete-orphan') # Alternative names
```

#### Person
Represents people who can be assigned to reminders.

```python
class Person(Base):
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)                     # Person name
    color = Column(String, nullable=True)                     # Color coding
    aliases = relationship('PersonAlias', cascade='all, delete-orphan') # Alternative names
```

#### Alias Models
Both tags and people support aliases for flexible matching:

```python
class TagAlias(Base):
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)                     # Alias name
    tag_id = Column(Integer, ForeignKey('tags.id'))           # Parent tag

class PersonAlias(Base):
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)                     # Alias name
    person_id = Column(Integer, ForeignKey('people.id'))      # Parent person
```

#### ReminderCompletion
Tracks completion history for recurring reminders.

```python
class ReminderCompletion(Base):
    id = Column(Integer, primary_key=True)
    reminder_id = Column(Integer, ForeignKey('reminders.id')) # Parent reminder
    completed_at = Column(DateTime(timezone=True))            # Completion time
    due_date = Column(DateTime(timezone=True), nullable=True) # Due date at completion
```

### Relationships
- **Reminder ↔ Tag**: Many-to-many via `reminder_tags` table
- **Reminder ↔ Person**: Many-to-many via `reminder_people` table
- **Tag ↔ TagAlias**: One-to-many
- **Person ↔ PersonAlias**: One-to-many
- **Reminder ↔ ReminderCompletion**: One-to-many

---

## API Endpoints

### Reminder Endpoints

#### GET `/reminders`
List all reminders with optional filtering.

**Query Parameters:**
- `skip`: Number of records to skip (pagination)
- `limit`: Maximum number of records to return
- `tag_ids`: Comma-separated tag IDs or names
- `person_ids`: Comma-separated person IDs or names
- `priority`: Priority filter (high, normal, low)
- `order_by`: Sort order (due_soonest, due_latest, priority_high, etc.)
- `no_tags`: Filter reminders with no tags
- `no_people`: Filter reminders with no people assigned
- `no_due_date`: Filter reminders with no due date
- `is_recurring`: Filter by recurrence status
- `has_followup`: Filter by follow-up status
- `color`: Filter by color
- `search`: Free-text search in title/description
- `date_start`: Filter by due date >= (ISO format)
- `date_end`: Filter by due date <= (ISO format)

**Example:**
```bash
GET /reminders?tag_ids=work,urgent&priority=high&order_by=due_soonest&limit=10
```

#### POST `/reminders`
Create a new reminder.

**Request Body:**
```json
{
  "title": "Buy groceries",
  "description": "Get milk, bread, and eggs",
  "due_date": "2024-01-15T18:00:00Z",
  "priority": "high",
  "tag_ids": [1, 2],
  "person_ids": [3],
  "parsed_text": "Remind John to buy groceries tomorrow at 6pm",
  "timezone": "America/New_York"
}
```

#### PUT `/reminders/{reminder_id}`
Update an existing reminder.

#### DELETE `/reminders/{reminder_id}`
Delete a reminder.

#### PATCH `/reminders/{reminder_id}/complete`
Mark a reminder as complete/incomplete.

#### PATCH `/reminders/{reminder_id}/postpone`
Postpone a reminder by specified hours.

### Tag Endpoints

#### GET `/tags`
List all tags.

#### POST `/tags`
Create a new tag.

#### PUT `/tags/{tag_id}`
Update a tag.

#### DELETE `/tags/{tag_id}`
Delete a tag.

#### GET `/tags/{tag_id}/aliases`
Get aliases for a tag.

#### PUT `/tags/{tag_id}/aliases`
Update all aliases for a tag.

### Person Endpoints

Similar structure to tag endpoints:
- `GET /people`
- `POST /people`
- `PUT /people/{person_id}`
- `DELETE /people/{person_id}`
- `GET /people/{person_id}/aliases`
- `PUT /people/{person_id}/aliases`

### Utility Endpoints

#### POST `/parse_reminder_string`
Parse natural language into structured reminder data.

**Example:**
```json
{
  "text": "Remind Sally to get the mail every Wednesday at 2PM",
  "timezone": "America/New_York"
}
```

#### GET `/next_reminder`
Get upcoming reminders for a person.

**Parameters:**
- `person`: Person name or ID
- `count`: Number of reminders to return

#### GET `/server_time`
Get current server time in user-friendly format.

### Background Task Endpoints

#### GET `/followups/process`
Manually trigger follow-up processing.

#### GET `/followups/pending`
Get reminders needing follow-ups.

#### POST `/followups/start`
Start background follow-up task.

#### POST `/followups/stop`
Stop background follow-up task.

#### GET `/followups/status`
Get follow-up task status.

#### POST `/cleanup/start`
Start background cleanup task.

#### POST `/cleanup/stop`
Stop background cleanup task.

#### GET `/cleanup/status`
Get cleanup task status and configuration.

**Response:**
```json
{
  "background_task_running": true,
  "cleanup_enabled": true,
  "cleanup_days": 7,
  "cutoff_date": "2024-01-08T12:00:00Z",
  "last_cleanup_time": "2024-01-15T12:00:00Z",
  "next_cleanup_time": "2024-01-16T12:00:00Z",
  "message": "Cleanup is enabled (cleanup_days = 7), background task is running"
}
```

#### GET `/cleanup/debug`
Get detailed debug information for troubleshooting.

**Response:**
```json
{
  "background_task_running": true,
  "cleanup_enabled": true,
  "cleanup_days": 7,
  "cutoff_date": "2024-01-08T12:00:00Z",
  "last_cleanup_time": "2024-01-15T12:00:00Z",
  "time_until_next_cleanup_seconds": 43200,
  "thread_info": {
    "name": "Thread-1",
    "ident": 12345,
    "is_alive": true,
    "daemon": true
  },
  "current_time": "2024-01-15T12:00:00Z",
  "message": "Cleanup is enabled (cleanup_days = 7), background task is running"
}
```

#### POST `/cleanup/completed-reminders`
Manually trigger cleanup of completed reminders.

### Settings Endpoints

#### GET `/settings`
Get all settings.

#### GET `/settings/{key}`
Get a specific setting.

#### PUT `/settings/{key}`
Update a setting.

#### POST `/settings/init`
Initialize default settings.

---

## Background Tasks

### Follow-up Processing

The system includes an automated follow-up system that sends notifications for overdue reminders.

**Configuration:**
- `follow_up_interval_minutes`: How often to send follow-ups
- `follow_up_duration_minutes`: How long to continue follow-ups

**Process:**
1. Background task runs every minute
2. Checks for reminders that need follow-ups
3. Sends notifications via Home Assistant events
4. Updates `last_follow_up` timestamp

**Event Fired:**
```json
{
  "event_type": "keepup_backend_reminder_followup",
  "event_data": {
    "id": 123,
    "title": "Buy groceries",
    "due_date": "2024-01-15T18:00:00Z",
    "overdue_hours": 24
  }
}
```

### Cleanup Processing

Automatically removes completed reminders after a configurable period with enhanced reliability and monitoring.

**Configuration:**
- `completed_reminder_cleanup_days`: Days to keep completed reminders (0 = disabled)

**Enhanced Process:**
1. **Background task runs with improved reliability**:
   - **Hourly status checks** with 24-hour cleanup intervals for better responsiveness
   - **5-minute startup delay** to allow system stabilization
   - **Last cleanup time tracking** to prevent duplicate runs
   - **Comprehensive logging** with detailed status information
   - **Thread health monitoring** for better reliability

2. **Smart cleanup logic**:
   - Finds completed reminders older than configured days
   - Only processes reminders with `completed_at` timestamp
   - Respects the configured cleanup days setting
   - Updates tracking to prevent unnecessary runs

3. **Enhanced monitoring**:
   - Detailed logging at each step of operation
   - Thread status monitoring for health checks
   - Timing information for debugging
   - Error handling with full tracebacks

**Background Task Implementation:**
```python
def cleanup_background_task():
    """
    Enhanced background task with better reliability and monitoring.
    """
    global cleanup_task_running, last_cleanup_time
    
    print("[CLEANUP] Background cleanup task started")
    
    # Wait 5 minutes before first run to allow system stabilization
    time.sleep(300)
    
    while cleanup_task_running:
        try:
            current_time = datetime.now(timezone.utc)
            
            # Check if it's time for cleanup (24 hours since last cleanup or first run)
            should_cleanup = False
            if last_cleanup_time is None:
                should_cleanup = True
                print("[CLEANUP] Background task: First run, performing cleanup")
            else:
                time_since_last_cleanup = current_time - last_cleanup_time
                if time_since_last_cleanup.total_seconds() >= 86400:  # 24 hours
                    should_cleanup = True
                    print(f"[CLEANUP] Background task: 24 hours since last cleanup, performing cleanup")
                else:
                    remaining_hours = (86400 - time_since_last_cleanup.total_seconds()) / 3600
                    print(f"[CLEANUP] Background task: Checked cleanup status. Next cleanup in {remaining_hours:.1f} hours")
            
            if should_cleanup:
                # Perform cleanup and update tracking
                deleted_count = crud.cleanup_completed_reminders(db)
                last_cleanup_time = current_time
                
        except Exception as e:
            print(f"[CLEANUP] Critical error in background cleanup task: {e}")
        
        # Sleep for 1 hour before next check
        time.sleep(3600)
```

**API Endpoints:**
- `GET /cleanup/status` - Get cleanup configuration and background task status
- `GET /cleanup/debug` - Get detailed debug information for troubleshooting
- `POST /cleanup/completed-reminders` - Manually trigger cleanup
- `POST /cleanup/start` - Start background cleanup task
- `POST /cleanup/stop` - Stop background cleanup task

**Debug Information:**
The debug endpoint provides comprehensive troubleshooting information:
- Background task running status
- Cleanup configuration (enabled/disabled, days setting)
- Last cleanup time and next scheduled cleanup
- Thread health and status
- Cutoff date for cleanup
- Current system time

**Log Messages:**
- `[CLEANUP] Background cleanup task started` - Task initialization
- `[CLEANUP] Background task: First run, performing cleanup` - Initial cleanup
- `[CLEANUP] Background task: 24 hours since last cleanup, performing cleanup` - Scheduled cleanup
- `[CLEANUP] Background task: Checked cleanup status. Next cleanup in X.X hours` - Status check
- `[CLEANUP] Background task deleted X completed reminders` - Cleanup results
- `[CLEANUP] Background task: No reminders found for cleanup` - No work needed
- `[CLEANUP] Error in background cleanup task: [error]` - Error during cleanup
- `[CLEANUP] Critical error in background cleanup task: [error]` - Critical error

### Due Event Scheduler

Monitors for reminders that just became due and fires events.

**Process:**
1. Runs every second in background thread
2. Checks for reminders due within last 2 seconds
3. Fires `keepup_backend_reminder_due` events

**Event Fired:**
```json
{
  "event_type": "keepup_backend_reminder_due",
  "event_data": {
    "id": 123,
    "title": "Meeting with client",
    "due_date": "2024-01-15T14:00:00Z",
    "person_names": ["John"],
    "tag_names": ["work"],
    "priority": "high"
  }
}
```

---

## Natural Language Parser

The parser (`parser.py`) converts natural language into structured reminder data.

### Supported Patterns

#### Basic Reminder
```
"Remind [person] to [action] [time]"
```

**Examples:**
- "Remind John to buy groceries tomorrow at 3pm"
- "Remind Sally to call mom every Sunday at 2pm"
- "Remind me to take medicine daily at 9am"

#### Time Expressions
- **Relative times**: "tomorrow", "next week", "in 2 hours"
- **Specific times**: "at 3pm", "at 14:30"
- **Days**: "Monday", "every Wednesday", "next Friday"
- **Written numbers**: "in two hours", "every three days"

#### Recurring Patterns
- **Daily**: "every day", "daily"
- **Weekly**: "every Monday", "weekly"
- **Monthly**: "every month", "monthly"
- **Custom**: "every 3 days", "every 2 weeks"

### Parser Features

#### Entity Recognition
- **People**: Matches person names and aliases
- **Tags**: Matches tag names and aliases
- **Fuzzy Matching**: Handles typos and variations

#### Timezone Handling
- Uses user-configured default timezone
- Supports browser-provided timezone
- Converts all times to UTC for storage

#### Priority Detection
- **High priority**: "urgent", "important", "asap"
- **Low priority**: "when convenient", "low priority"

#### Color Assignment
- Automatic color assignment based on tags/people
- Configurable color schemes

### Parser Output

```json
{
  "title": "Buy groceries",
  "description": null,
  "due_date": "2024-01-16T15:00:00Z",
  "priority": "normal",
  "is_recurring": false,
  "rrule": null,
  "tag_ids": [1, 2],
  "person_ids": [3],
  "follow_up_interval_minutes": 60,
  "follow_up_duration_minutes": 1440
}
```

---

## Frontend GUI

### Main Interface (`index.html`)

The main page provides a comprehensive reminder management interface.

**Features:**
- **Quick Add**: Natural language input for creating reminders
- **Filter Panel**: Advanced filtering by tags, people, priority, etc.
- **Reminder List**: Sortable list with completion controls
- **Edit Modal**: Full reminder editing interface
- **Bulk Actions**: Select multiple reminders for batch operations

### Filtered View (`filtered.html`)

A simplified interface for focused work on specific reminders.

**Features:**
- **Context-Aware**: Shows only reminders matching current filter
- **Quick Actions**: Fast completion and postponement
- **Streamlined UI**: Minimal interface for focused work

### JavaScript Architecture

#### Main Script (`script.js`)
Handles the primary interface functionality:

- **Event Handling**: User interactions and form submissions
- **API Communication**: REST API calls to backend
- **DOM Manipulation**: Dynamic UI updates
- **State Management**: Filter states and UI state
- **Error Handling**: User-friendly error messages

#### Filtered Script (`filtered.js`)
Specialized for the filtered view:

- **Context Preservation**: Maintains filter context
- **Quick Operations**: Fast reminder management
- **Real-time Updates**: Live data refresh

### CSS Styling (`style.css`)

Modern, responsive design with:

- **Flexbox Layout**: Responsive grid system
- **CSS Variables**: Consistent theming
- **Dark/Light Mode**: Theme support
- **Mobile Responsive**: Touch-friendly interface
- **Accessibility**: Screen reader support

### Key UI Components

#### Reminder Card
```html
<div class="reminder-card" data-id="123">
  <div class="reminder-header">
    <input type="checkbox" class="complete-checkbox">
    <h3 class="reminder-title">Buy groceries</h3>
    <span class="priority-badge high">High</span>
  </div>
  <div class="reminder-details">
    <span class="due-date">Due: Jan 15, 2024 3:00 PM</span>
    <div class="tags">
      <span class="tag" style="background-color: #ff6f1f">Shopping</span>
    </div>
  </div>
</div>
```

#### Filter Panel
```html
<div class="filter-panel">
  <div class="filter-group">
    <label>Tags:</label>
    <select multiple class="tag-filter">
      <option value="1">Work</option>
      <option value="2">Personal</option>
    </select>
  </div>
  <div class="filter-group">
    <label>Priority:</label>
    <select class="priority-filter">
      <option value="">All</option>
      <option value="high">High</option>
      <option value="normal">Normal</option>
      <option value="low">Low</option>
    </select>
  </div>
</div>
```

---

## Configuration

### Addon Configuration (`config.yaml`)

```yaml
name: "KeepUp Reminders"
version: "1.0"
slug: "keepup_reminder"
description: "Reminders for Home Assistant"
startup: application
boot: auto
arch:
  - amd64
  - aarch64
  - armv7
  - armhf
  - i386
options:
  default_timezone: "America/New_York"
schema:
  default_timezone: "list(UTC|UTC-12:00 - Etc/GMT+12|...)"
ports:
  # Keep direct host exposure disabled by default; Ingress uses this container port.
  11446/tcp: null
ingress: true
ingress_port: 11446
homeassistant_api: true
```

### User Configuration (`/data/options.json`)

```json
{
  "default_timezone": "America/New_York"
}
```

### Environment Variables

- `SUPERVISOR_TOKEN`: Home Assistant supervisor token for API access
- `INGRESS_ENTRY`: Ingress path for Home Assistant integration
- `KEEPUP_PARSER_API_KEY`: Generic parser key fallback
- `OPENAI_API_KEY`: OpenAI / OpenAI-compatible parser key
- `ANTHROPIC_API_KEY`: Anthropic parser key
- `GEMINI_API_KEY` / `GOOGLE_API_KEY`: Gemini parser key
- `OPENROUTER_API_KEY`: OpenRouter parser key
- `GROQ_API_KEY`: Groq parser key
- `OLLAMA_API_KEY`: Optional Ollama key if your deployment needs it

The add-on also loads `/config/keepup.env` on startup if present, so secrets can live outside the web UI and database.

### Database Settings

The system stores settings in the database:

- `completed_reminder_cleanup_days`: Days to keep completed reminders
- `default_followup_interval_minutes`: Default follow-up interval
- `default_followup_duration_minutes`: Default follow-up duration
- `parser_mode`: built_in or llm
- `parser_provider`: ollama, openai, openai_compatible, localai, lmstudio, vllm, openrouter, groq, anthropic, or gemini
- `parser_temperature`, `parser_top_p`, `parser_top_k`, `parser_repeat_penalty`: model tuning knobs
- `parser_max_tokens`, `parser_timeout_seconds`: output and request limits

---

## Deployment

### Docker Container

The addon runs in a Docker container with the following structure:

See [Dockerfile](Dockerfile) for the authoritative build. It creates `/data`, starts `/run.sh`, reads validated app options, and includes the GPL and upstream dependency notices. Direct LAN access stays disabled unless explicitly configured.

### Dependencies (`requirements.txt`)

```
fastapi          # Web framework
uvicorn          # ASGI server
sqlalchemy       # Database ORM
pydantic         # Data validation
python-dateutil  # Date utilities
dateparser       # Natural language date parsing
psutil           # System utilities
pytz             # Timezone handling
tzlocal          # Local timezone detection
requests         # HTTP client
```

### Installation Process

1. **Add Repository**: Add the addon repository to Home Assistant
2. **Install Addon**: Install from the addon store
3. **Configure**: Set default timezone in configuration
4. **Start**: Start the addon
5. **Access**: Open via Home Assistant Ingress; direct LAN access is disabled by default and unauthenticated if deliberately enabled.

### Data Persistence

- **Database**: Stored in `/data/reminders.db`
- **Configuration**: Stored in `/data/options.json`
- **Logs**: Available in Home Assistant addon logs

---

## Development Guide

### Setting Up Development Environment

For backend-only development, from the `Home-Assistant-Apps/keepup_reminder` directory:

```bash
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r requirements.txt
KEEPUP_DATA_DIR="$HOME/.local/share/keepup-dev" .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 11446
```

The backend creates missing storage directories automatically. An unset or empty `KEEPUP_DATA_DIR` uses `keepup_reminder/data` natively and `/data` in the container. Keep developer data outside a checkout. Native startup uses the process environment; it does not automatically source `/config/keepup.env`. No API key is needed for built-in parsing.

For the full regression suite, keep the approved integration and blueprint repositories next to `Home-Assistant-Apps`. From the app repository root:

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r tests/requirements.txt
env -u PYTHONPATH -u PYTHONHOME PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider
```

The test requirements pin Home Assistant 2026.12.3 and pytest 9.2.0. Conftest overrides database storage with a unique disposable scratch location before collection imports. These offline checks are not a live Supervisor or notification-delivery test. Feature-development snippets below are illustrative, not additional shipped test files.

### Code Structure Guidelines

#### File Organization
- **Models** (`models.py`): Database schema definitions
- **Schemas** (`schemas.py`): API request/response validation
- **CRUD** (`crud.py`): Database operations
- **API** (`main.py`): FastAPI endpoints
- **Parser** (`parser.py`): Natural language processing
- **Utils** (`utils.py`): Helper functions

#### Coding Standards
- **Type Hints**: Use type annotations throughout
- **Docstrings**: Document all functions and classes
- **Error Handling**: Comprehensive exception handling
- **Logging**: Use structured logging for debugging
- **Comments**: Explain complex logic with comments

### Adding New Features

#### 1. Database Changes
```python
# Add to models.py
class NewFeature(Base):
    __tablename__ = 'new_features'
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
```

#### 2. API Endpoints
```python
# Add to main.py
@app.get("/new-features")
def get_new_features(db: Session = Depends(get_db)):
    return crud.get_new_features(db)
```

#### 3. CRUD Operations
```python
# Add to crud.py
def get_new_features(db: Session):
    return db.query(models.NewFeature).all()
```

#### 4. Frontend Integration
```javascript
// Add to script.js
async function loadNewFeatures() {
    const response = await fetch('/new-features');
    const features = await response.json();
    // Update UI
}
```

### Testing

#### Manual Testing
1. **API Testing**: Use browser dev tools or Postman
2. **Frontend Testing**: Test all UI interactions
3. **Integration Testing**: Test Home Assistant integration
4. **Performance Testing**: Test with large datasets

#### Automated Testing
- **Unit Tests**: Test individual functions
- **Integration Tests**: Test API endpoints
- **Frontend Tests**: Test UI components
- **End-to-End Tests**: Test complete workflows

### Debugging

#### Logging
The system uses structured logging with prefixes:
- `[PARSER_DEBUG]`: Parser-related messages
- `[FOLLOWUP]`: Follow-up processing messages
- `[CLEANUP]`: Cleanup task messages with detailed status information
- `[EVENT]`: Home Assistant event messages

**Cleanup Log Messages:**
- `[CLEANUP] Background cleanup task started` - Task initialization
- `[CLEANUP] Background task: First run, performing cleanup` - Initial cleanup
- `[CLEANUP] Background task: 24 hours since last cleanup, performing cleanup` - Scheduled cleanup
- `[CLEANUP] Background task: Checked cleanup status. Next cleanup in X.X hours` - Status check
- `[CLEANUP] Background task deleted X completed reminders` - Cleanup results
- `[CLEANUP] Background task: No reminders found for cleanup` - No work needed
- `[CLEANUP] Error in background cleanup task: [error]` - Error during cleanup
- `[CLEANUP] Critical error in background cleanup task: [error]` - Critical error

#### Common Issues
1. **Timezone Issues**: Check timezone configuration
2. **Database Errors**: Verify database file permissions
3. **API Errors**: Check request/response format
4. **Frontend Issues**: Check browser console for errors

---

## Troubleshooting

### Common Problems

#### 1. Addon Won't Start
**Symptoms**: Addon fails to start or crashes immediately

**Solutions**:
- Check logs for error messages
- Verify Python dependencies are installed
- Check file permissions on `/data` directory
- Ensure port 11446 is available

#### 2. Database Errors
**Symptoms**: API calls fail with database errors

**Solutions**:
- Check database file permissions
- Verify SQLite database integrity
- Restore from backup if corrupted
- Reinitialize database if necessary

#### 3. Timezone Issues
**Symptoms**: Times appear incorrect or timezone errors

**Solutions**:
- Verify `default_timezone` configuration
- Check system timezone settings
- Ensure timezone names are valid
- Test with explicit timezone in requests

#### 4. Parser Not Working
**Symptoms**: Natural language parsing fails or returns unexpected results

**Solutions**:
- Check parser debug logs
- Verify entity names and aliases
- Test with simple examples first
- Check timezone configuration

#### 5. Background Tasks Not Running
**Symptoms**: Follow-ups or cleanup not working

**Solutions**:
- Check background task status endpoints (`/followups/status`, `/cleanup/status`)
- Use debug endpoint (`/cleanup/debug`) for detailed troubleshooting
- Verify task configuration settings in database
- Check system resources (CPU/memory)
- Look for `[CLEANUP]` or `[FOLLOWUP]` log messages
- Verify thread health in debug information
- Restart addon to restart tasks if needed

**Debug Information:**
The cleanup debug endpoint provides comprehensive troubleshooting:
```bash
# Get detailed cleanup status
curl http://localhost:11446/cleanup/debug

# Check background task status
curl http://localhost:11446/cleanup/status

# Manually trigger cleanup for testing
curl -X POST http://localhost:11446/cleanup/completed-reminders
```

**Common Debug Information:**
- **Background task: Stopped** - Task not running, restart addon
- **Thread alive: No** - Thread crashed, check logs for errors
- **Next cleanup in: X.X hours** - Task is running, wait for scheduled time
- **Last cleanup: Never** - Task hasn't run yet or first startup

#### 6. Frontend Issues
**Symptoms**: GUI not loading or JavaScript errors

**Solutions**:
- Check browser console for errors
- Verify static files are served correctly
- Check ingress configuration
- Clear browser cache

### Performance Optimization

#### Database Optimization
- **Indexes**: Add indexes for frequently queried fields
- **Query Optimization**: Use efficient queries with proper joins
- **Connection Pooling**: Configure SQLAlchemy connection pooling
- **Regular Cleanup**: Schedule regular database maintenance

#### Memory Management
- **Session Management**: Properly close database sessions
- **Background Tasks**: Monitor memory usage in background tasks
- **Large Datasets**: Implement pagination for large result sets
- **Resource Limits**: Set appropriate memory limits

#### Caching
- **Entity Caching**: Cache frequently accessed entities
- **Query Results**: Cache expensive query results
- **Static Assets**: Use browser caching for static files
- **API Responses**: Implement response caching where appropriate

### Backup and Recovery

#### Database Backup
```bash
# Manual backup
cp /data/reminders.db /backup/reminders_$(date +%Y%m%d_%H%M%S).db

# Automated backup (cron job)
0 2 * * * cp /data/reminders.db /backup/reminders_$(date +\%Y\%m\%d).db
```

#### Configuration Backup
```bash
# Backup configuration
cp /data/options.json /backup/options_$(date +%Y%m%d_%H%M%S).json
```

#### Recovery Process
1. Stop the addon
2. Restore database file
3. Restore configuration if needed
4. Start the addon
5. Verify data integrity

### Monitoring

#### Health Checks
- **API Health**: Monitor `/health` endpoint
- **Database Health**: Check database connectivity
- **Background Tasks**: Monitor task status
- **Resource Usage**: Monitor CPU/memory usage

#### Log Monitoring
- **Error Logs**: Monitor for error patterns
- **Performance Logs**: Track response times
- **Security Logs**: Monitor for suspicious activity
- **Application Logs**: Track application events

#### Metrics to Track
- **API Response Times**: Average and 95th percentile
- **Database Query Times**: Slow query identification
- **Memory Usage**: Peak and average memory consumption
- **Error Rates**: API error percentages
- **User Activity**: Active users and usage patterns

---

## Conclusion

This documentation provides a comprehensive overview of the KeepUp Reminders ADDON. The system is designed to be:

- **User-Friendly**: Intuitive interface with natural language parsing
- **Reliable**: Robust error handling and data persistence
- **Extensible**: Modular architecture for easy feature additions
- **Integrated**: Seamless Home Assistant integration
- **Maintainable**: Well-documented code with clear structure

For additional support or feature requests, refer to the project repository or contact the development team.

---

*Last Updated: January 2024*
*Version: 1.0*
