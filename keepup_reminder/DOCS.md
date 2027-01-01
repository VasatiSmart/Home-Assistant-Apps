# KeepUp Reminders Documentation

Complete documentation for the KeepUp Reminders system, including installation, configuration, and usage instructions.

KeepUp Reminders is maintained by **Vasatismart** and licensed under **GPL-3.0-or-later**. The app, integration, and blueprints are distributed as separate repositories; installing one does not install the others.

## Table of Contents

- [Installation](#installation)
- [Configuration](#configuration)
- [Web Interface](#web-interface)
- [Integration Setup](#integration-setup)
- [Blueprints](#blueprints)
- [API Reference](#api-reference)
- [Local Development and Tests](#local-development-and-tests)
- [Troubleshooting](#troubleshooting)
- [License](#license)

## Installation

### Prerequisites

- Home Assistant with Supervisor for installation through **Settings → Apps** (**Add-ons** on older UI versions)
- A running KeepUp backend; the separate integration is needed for Home Assistant entities and actions
- Internet connection for initial setup

The integration's tested runtime is **Home Assistant Core 2026.12.3 with Python 3.14**. Native backend checks also passed on **Python 3.11.18**, matching the Dockerfile's Python 3.11 family. These are tested environments, not a claim of a minimum supported Core version. Docker installation and the live Home Assistant UI have not been verified in these release-preparation checks.

### Step 1: Add the App Repository and Install

1. In Home Assistant, open **Settings → Apps → App store** (on older UI versions, **Settings → Add-ons → Add-on Store**).
2. Open the store's **⋮ → Repositories** dialog and add `https://github.com/vasatismart/Home-Assistant-Apps`.
3. Refresh the store if needed, then find **KeepUp Reminders** in that repository.
4. Open the app and click **Install**; wait for installation to complete.

This is a custom app repository, not a claim that KeepUp is listed in the default store. Do not add the integration or blueprint repository to the app store.

### Step 2: Configure the App

1. Click **Configuration** tab
2. Set your **Default Timezone** (this affects how dates and times are interpreted)
3. Click **Save**
4. Keep `expose_lan: false` and leave the `11446/tcp` host-port mapping disabled.
5. Click **Start** to launch the app.

### Step 3: Access the Web Interface

1. Click **Open Web UI** or open the app's sidebar entry.
2. Home Assistant opens the web interface through **Ingress**; no host-port mapping is required.
3. You can now create and manage your reminders

## Configuration

### Add-on Configuration

Set your default timezone and choose whether to allow direct LAN access:

```yaml
default_timezone: "UTC-05:00 - America/New_York"
expose_lan: false
```

`expose_lan` is off by default, and the add-on's host-port mapping is disabled by default. Home Assistant Ingress remains available regardless of this setting.

> **SECURITY WARNING — direct LAN access is unauthenticated.** Keep `expose_lan: false` and leave the `11446/tcp` host-port mapping disabled unless you intentionally need direct access. If both are enabled, any device that can reach that port can read and change reminder data; the replace-import endpoint can delete existing data. This direct port is **not protected by the Home Assistant login**. Never forward it to the internet. If you intentionally enable it, restrict it with your host firewall to trusted devices and turn it off when no longer needed.

To enable direct access, you must both enable `expose_lan` and set the `11446/tcp` host port mapping in the add-on's Network settings. Restart the add-on after changing either setting. Disabling `expose_lan` blocks direct requests in the app; disabling the Network mapping removes the host-published port entirely.

Dashboard iframe/webpage cards that point directly to `http://<Home-Assistant-host>:11446` require both `expose_lan` and a host-port mapping. The add-on's Home Assistant Ingress page remains available; embedding an Ingress URL in a standard iframe card is not guaranteed. The integration can use the add-on Ingress path by creating its own Supervisor Ingress session. For standalone deployments, setting `KEEPUP_EXPOSE_LAN=true` also allows remote clients and has the same no-authentication risk.

### LLM Parser Secrets

Do **not** store API keys in the web UI. The app's container startup script loads `/config/keepup.env` if present; the parser also reads process environment variables. A native `uvicorn` run uses its process environment and does not automatically run that startup script.

Supported keys include:
- `KEEPUP_PARSER_API_KEY`
- `OPENAI_API_KEY`
- `ANTHROPIC_API_KEY`
- `GEMINI_API_KEY` or `GOOGLE_API_KEY`
- `OPENROUTER_API_KEY`
- `GROQ_API_KEY`
- `OLLAMA_API_KEY` (only if your Ollama setup requires it)
- `KEEPUP_OPENROUTER_REFERER` and `KEEPUP_OPENROUTER_TITLE` for OpenRouter request headers

Example `/config/keepup.env`:

```bash
OPENAI_API_KEY=your-key-here
ANTHROPIC_API_KEY=your-key-here
```

**Available Timezones:**
- UTC and all major timezone options
- Choose the timezone that matches your location
- This affects how natural language dates are interpreted

### Web Interface Settings

Access settings through the web interface:

1. Click the **Settings** button (gear icon) in the top-right corner
2. Configure the following options:

#### General Settings
- **Default Timezone**: Your local timezone for date interpretation
- **Completed Reminder Cleanup**: Automatically remove completed reminders after X days (0 = never)
- **Parser Mode**: Built-in parser or LLM parser
- **LLM Provider Preset**: Ollama, OpenAI-compatible, LocalAI, LM Studio, vLLM, OpenRouter, Groq, Anthropic, or Gemini
- **Base URL / Model / JSON Mode**: Provider connection settings
- **Temperature / Top P / Top K / Repeat Penalty**: Fine-tuning for local or hosted models

#### Display Settings
- **Date Format**: How dates are displayed in the interface
- **Time Format**: 12-hour or 24-hour time display

## Web Interface

### Creating Reminders

#### Natural Language Input
Use everyday language to create reminders:
- "remind me to take medication tomorrow at 9am"
- "call mom in 2 hours"
- "submit report by Friday 5pm"
- "change air filter next month"

You can also switch to the LLM parser in the add-on settings if you want the model to fill more reminder fields from the same text.

#### Manual Entry
1. Click **+ Add Reminder**
2. Fill in the form:
   - **Title**: Brief description of the task
   - **Description**: Additional details (optional)
   - **Due Date**: When the reminder is due
   - **Priority**: High, Normal, or Low
   - **People**: Assign to specific people (optional)
   - **Tags**: Categorize with tags (optional)

### Managing Reminders

#### Viewing Reminders
- **All**: View all reminders
- **Due**: View only due reminders
- **Completed**: View completed reminders
- **Filtered**: Use advanced filtering by people, tags, priority, and date range
- **Status**: Show open, completed, or all reminders; sort by title, creation date, completion date, estimated effort, or points
- **Quick due filters**: Limit results to overdue, due today, or the next seven days
- **More filters**: Combine recurrence and follow-up status, difficulty, estimated-hours ranges, and point ranges
- **Tag and person filters**: Include or exclude selected entries and choose whether any or all selected entries must match

#### Reminder Actions
- **Complete**: Mark as done
- **Edit**: Modify reminder details
- **Delete**: Remove the reminder
- **Postpone**: Delay the reminder by 1 hour, 4 hours, or custom time

#### Bulk Operations
- Select multiple reminders using checkboxes
- Complete, delete, or tag multiple reminders at once

### Organization Features

#### People Management
- Create and manage people profiles
- Assign reminders to specific individuals
- Filter reminders by person
- Perfect for family coordination

#### Tag System
- Create custom tags for categorization
- Examples: "work", "health", "home", "urgent"
- Filter reminders by tags
- Color-code your organization system

#### Priority Levels
- **High**: Critical tasks that need immediate attention
- **Normal**: Standard priority for most tasks
- **Low**: Non-urgent items that can wait

## Integration Setup

The KeepUp Reminder integration provides Home Assistant automation capabilities and calendar integration.

### Installing the Integration

#### Method 1: HACS Custom Repository
1. Install HACS if you have not already.
2. In HACS, open **⋮ → Custom repositories**.
3. Add `https://github.com/vasatismart/Keepup-Reminder-Home-Assistant-Integration` with category **Integration**.
4. Find **KeepUp Reminder** in HACS and download it.
5. Restart Home Assistant.

The integration is a separate custom repository, not the app repository and not a claimed default HACS listing.

#### Method 2: Manual Installation
1. Download the separate `Keepup-Reminder-Home-Assistant-Integration` repository.
2. Copy its **`custom_components/keepup_reminder`** directory into **`<HA-config>/custom_components/keepup_reminder`**. For example, `manifest.json` must end up at `/config/custom_components/keepup_reminder/manifest.json` on a typical Home Assistant installation. Do not copy the whole repository or an enclosing `INTEGRATION` directory.
3. Restart Home Assistant.

### Configuring the Integration

1. Go to **Settings** → **Devices & Services**
2. Click **+ Add Integration**
3. Search for "KeepUp Reminder"
4. The form has **URL** (`url`) and **poll_interval**, not separate Host, Port, or SSL controls:
   - **URL, app with Supervisor (recommended)**: Open the app's Ingress web UI and copy its full `/api/hassio_ingress/<token>` path, without an endpoint such as `/reminders`. Replace the literal `<token>` placeholder with the app's actual path. Under Supervisor, the form suggests an Ingress-path placeholder; it does not discover the real token for you. The integration creates its own Supervisor Ingress session.
   - **URL, standalone backend**: Use an absolute `http://` or `https://` URL reachable **from Home Assistant**, not merely from your browser. `localhost` means the Home Assistant process/container itself; it normally does not refer to the app's container or a different host.
   - **poll_interval**: Integer seconds, minimum `1`, default `2`; this controls the `/events` poller. Sensor and todo coordinators refresh separately every `30` seconds.
5. Submit the form. Setup and options updates check **`GET /server_time`** before saving; they do not consume queued events.

Use the integration's options under **Settings → Devices & Services → KeepUp Reminder** to change these values. Keep the app's LAN exposure and host-port mapping disabled when using Ingress. A direct URL to the app's host port is neither required nor protected by the Home Assistant login. See the [network warning](#add-on-configuration).

For detailed platform, action, and event information, see the integration repository's `docs/REFERENCE.md`.

### Integration Features

#### Calendar Entity
- View reminders in Home Assistant's calendar interface
- Integrate with other calendar entities
- Use in calendar automations

#### Sensors
- **Reminder Count**: Number of active reminders
- **Due Reminders**: Number of reminders due soon
- **Overdue Reminders**: Number of overdue reminders

#### Services
- `keepup_reminder.manage_reminder`: Complete, postpone, or update reminders
- `keepup_reminder.trigger_reminder_due`: Manually trigger reminder events
- `keepup_reminder.track_notification`: Track notification status

#### Events
- `keepup_backend_reminder_due`: Fired when a reminder becomes due
- `keepup_reminder_completed`: Fired when a reminder is completed

## Blueprints

The KeepUp Reminders system includes comprehensive automation blueprints for notifications and smart home integration.

### Available Blueprints

#### Notification Blueprints
1. **Mobile Due Reminder Notifications** (`keepup_mobile_due_reminder_notifications.yaml`) — due notifications with person/tag filtering and actions.
2. **Mobile Filtered Notifications** (`keepup_mobile_filtered_notifications.yaml`) — notifications for explicitly requested reminder searches.

#### Smart Home Blueprints
1. **Smart Home Reminder Actions** (`keepup_smart_home_reminder_actions.yaml`) — actions when reminders are due.
2. **Overdue Reminder Escalation** (`keepup_overdue_reminder_escalation.yaml`) — escalation for overdue reminders.
3. **Scheduled Reminder Report** (`keepup_scheduled_reminder_report.yaml`) — configurable scheduled summaries; use this instead of the deprecated daily/weekly report files.
4. **Calendar Event Import** (`keepup_calendar_event_import.yaml`) — import calendar events as reminders.

#### Assist Integration Blueprints
1. **Assist Add Reminder** (`keepup_assist_add_reminder.yaml`) — create reminders by voice.
2. **Assist Due Announcements** (`keepup_assist_due_announcements.yaml`) — announce due reminders.
3. **Assist Reminder List** (`keepup_assist_reminder_list.yaml`) — voice reminder searches and summaries.

### Installing Blueprints

1. Open the separate `https://github.com/vasatismart/Keepup-Reminder-Home-Assistant-Blueprints` repository and choose a file under **`blueprints/automation/keepup_reminder/`**.
2. In Home Assistant, open **Settings → Automations & Scenes → Blueprints** and choose **Import Blueprint**.
3. Supply the chosen blueprint file's GitHub URL, not the repository root. This URL import is separate from both the app store and HACS integration installation.
4. Create an automation from the imported blueprint and configure its inputs. Use the blueprint repository's documentation for file-specific requirements.

### Blueprint Configuration

#### Notification Blueprints
- **Person Names**: Comma-separated list of people to monitor
- **Tag Names**: Comma-separated list of tags to monitor
- **Notification Service**: Your notification service (e.g., `notify.mobile_app`)
- **Notification Title**: Custom title with placeholders
- **Include Options**: Choose what information to include in notifications
- **Enable Actions**: Include Complete/Postpone buttons
- **Postpone Hours**: Configure postpone options

#### Smart Home Blueprints
- **Trigger Actions**: What to do when reminders are due
- **Escalation Actions**: Additional actions for overdue reminders
- **Summary Settings**: Configure daily/weekly summaries

### Blueprint Features

#### Notification Features
- **Dedicated Channel and Group**: Mobile notifications keep the "Reminder" channel and use the `keepup` visual group
- **Priority Inheritance**: Notifications inherit reminder priority
- **Sticky Notifications**: Require user interaction to dismiss
- **Persistent Notifications**: High priority reminders stay until dismissed
- **Action Buttons**: Complete and postpone options directly in notifications
- **Unique IDs**: Each notification has a unique ID for tracking

#### Smart Home Features
- **Light Control**: Turn on lights when reminders are due
- **Audio Announcements**: Play sounds or music for reminders
- **Climate Control**: Adjust temperature for specific reminder types
- **Security Integration**: Arm/disarm security systems based on reminders
- **Media Control**: Play specific media for different reminder types

## API Reference

### Authentication and Network Access

The KeepUp backend does **not** implement per-request authentication. When opened through Home Assistant Ingress, access is handled by Home Assistant's ingress/login flow and the integration obtains an Ingress session. Direct access to the add-on's mapped host port is different: if `expose_lan` is enabled, requests are unauthenticated and can read or modify data, including replacing the database contents through the import endpoint. Keep direct LAN access disabled unless you deliberately need it; never publish the port to the internet. See the [LAN access security warning](#add-on-configuration).

### Base URL

Base URL is for local/direct access. Home Assistant Ingress uses its own session path.

```
http://127.0.0.1:11446
```

This example is for a native backend in the **same network namespace** as the calling client, not a universal app URL. Home Assistant's `localhost` normally is not the app container. Direct app host-port access requires deliberate LAN exposure plus a mapped `11446/tcp` port and is unauthenticated. Prefer the Ingress path for the supervised app; do not enable LAN access just to try API examples.

### Endpoints

#### Reminders
- `GET /reminders` - Get all reminders
- `POST /reminders` - Create a new reminder
- `GET /reminders/{id}` - Get a specific reminder
- `PUT /reminders/{id}` - Update a reminder
- `DELETE /reminders/{id}` - Delete a reminder
- `PATCH /reminders/{id}/complete` - Mark reminder as complete
- `PATCH /reminders/{id}/postpone` - Postpone a reminder

#### People
- `GET /people` - Get all people
- `POST /people` - Create a new person
- `PUT /people/{id}` - Update a person
- `DELETE /people/{id}` - Delete a person

#### Tags
- `GET /tags` - Get all tags
- `POST /tags` - Create a new tag
- `PUT /tags/{id}` - Update a tag
- `DELETE /tags/{id}` - Delete a tag

#### Settings
- `GET /settings` - Get all settings
- `PUT /settings/{key}` - Update a setting

#### Cleanup
- `GET /cleanup/status` - Get cleanup status
- `POST /cleanup/completed-reminders` - Manually trigger cleanup
- `GET /cleanup/debug` - Get debug information

#### Connection, Events, and Transfer
- `GET /server_time` — Read-only connection check used by the integration's setup and options forms.
- `GET /events` — Read the durable event outbox without deleting entries by default.
- `POST /events/ack` — Acknowledge processed event IDs with `{"ids": ["<event-id>"]}`. Do not use legacy `?consume=true` for a new client.
- `GET /export` — Export reminder data; treat the result as private.
- `POST /import?mode=merge` — Merge import data. `mode=replace` removes existing data as part of replacement; use only with a verified backup and deliberate intent.

### Data Models

#### Reminder
```json
{
  "id": 1,
  "title": "Take medication",
  "description": "Remember to take with food",
  "due_date": "2024-01-15T09:00:00Z",
  "priority": "high",
  "completed": false,
  "completed_at": null,
  "created_at": "2024-01-14T10:00:00Z",
  "people": [{"id": 1, "name": "John"}],
  "tags": [{"id": 1, "name": "health"}]
}
```

#### Person
```json
{
  "id": 1,
  "name": "John",
  "color": "#ff0000"
}
```

#### Tag
```json
{
  "id": 1,
  "name": "health",
  "color": "#00ff00"
}
```

## Local Development and Tests

Backend-only development can use the `Home-Assistant-Apps` checkout alone and Python 3.11. Set **`KEEPUP_DATA_DIR` to a writable directory outside the checkout before starting or importing the backend**. The backend creates that directory automatically and stores `reminders.db` inside it. If unset or empty, the native default is `keepup_reminder/data`; in the container the same default resolves to `/data`.

For copyable native startup commands and the shared test workflow, see the [technical reference](technical%20DOCUMENTATION.md#development-guide). The full test suite lives in the app repository's **`tests/`** with **`pytest.ini`** at its root and requires Python 3.14 plus sibling integration and blueprint checkouts. This shared-test arrangement is a contributor requirement, **not** a dependency for installing or running a standalone repository.

## Troubleshooting

### Common Issues

#### Add-on Won't Start
1. Check the add-on logs for error messages
2. Verify your timezone configuration is valid
3. Ensure port 11446 is not in use by another service
4. Check that you have sufficient disk space

#### Integration Connection Issues
1. Verify the add-on is running and accessible
2. Check the **URL** and **poll_interval** in the integration's options. For the default app configuration, use its Ingress path, not Home Assistant's `localhost`.
3. Ensure the integration can reach the add-on API
4. Check Home Assistant logs for connection errors

#### Notifications Not Working
1. Verify your notification service is configured
2. Check that the mobile app has notification permissions
3. Ensure the blueprints are properly configured
4. Test with the manual trigger service

#### Natural Language Parsing Issues
1. Check your timezone configuration
2. Try different date/time formats
3. Use more specific language (e.g., "tomorrow at 9am" instead of "tomorrow")
4. Check the add-on logs for parsing errors
5. If you use the LLM parser, verify the model, provider preset, and key env vars

#### LLM Parser Secrets
1. Put API keys in environment variables or `/config/keepup.env`
2. Supported keys include `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`, and `KEEPUP_PARSER_API_KEY`
3. Avoid storing keys in the add-on UI or database if you want to keep them out of the normal config flow

### Debug Information

#### Add-on Logs
Use **Settings → Apps → KeepUp Reminders → Logs** (older UI: **Add-ons**), or Home Assistant's logs for integration errors. Container names depend on the installation; do not assume a fixed `addon_local_*` name.

#### Integration Debug
Enable debug logging in your `configuration.yaml`:
```yaml
logger:
  default: info
  logs:
    custom_components.keepup_reminder: debug
```

#### API Testing
Test a direct host-port connection only if you have intentionally enabled `expose_lan` and mapped port `11446`. That connection has **no authentication**; do not run it on a port exposed beyond a trusted LAN. Home Assistant Ingress access is separate and is handled through Home Assistant.

```bash
# Direct LAN access (unauthenticated; only works when explicitly enabled)
curl "http://<home-assistant-host>:11446/server_time"
```

Replace the placeholder hostname before using this command. For a native loopback backend, `curl http://127.0.0.1:11446/server_time` is a read-only check from the same host. An Ingress-path request needs the Supervisor session; the integration handles that separately. No destructive API call is needed to test connectivity.

### Performance Issues

#### Database Size
- Use the cleanup feature to remove old completed reminders
- Monitor database size in the settings
- Consider archiving old reminders if needed

#### Memory Usage
- The add-on is designed to be lightweight
- Monitor memory usage in Home Assistant
- Restart the add-on if memory usage is high

#### Response Times
- Check network connectivity between integration and add-on
- Monitor API response times
- Consider local network issues

### Getting Help

1. **Check the Logs**: Always start by checking the relevant logs
2. **Test Basic Functionality**: Verify the add-on and integration are working
3. **Review Configuration**: Double-check all configuration settings
4. **Search Issues**: Look for similar issues in the community
5. **Create Detailed Report**: Include logs, configuration, and steps to reproduce

## License

KeepUp Reminders, by **Vasatismart**, is licensed under **GNU General Public License v3.0 or later** (**SPDX: GPL-3.0-or-later**). See the app repository's [LICENSE](../LICENSE). This is the project license, not a relicensing of third-party packages.

### Third-Party Licenses

Dependencies retain their own licenses and copyright notices. Preserve those distinct notices in distributions and consult the repository's third-party notices and the installed packages' license files:
- FastAPI — MIT License.
- SQLAlchemy — MIT License.
- Pydantic — MIT License.
- python-dateutil — the tested `4.0.0` package declares BSD-3-Clause; do not describe it as Apache-only. Check the exact installed version's notices for any additional bundled material.
- Requests — Apache License 2.0.

This short list is not a complete transitive dependency inventory; the MIT dependency notices remain applicable even though the KeepUp project itself is GPL-3.0-or-later.

### Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

### Support

For support and questions:
1. Check this documentation first
2. Search existing issues
3. Create a new issue with detailed information
4. Include logs and configuration details

---

**KeepUp Reminders** - Keeping you organized and on track with Home Assistant.
