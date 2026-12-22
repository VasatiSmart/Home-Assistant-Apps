# KeepUp Reminders

A reminder management system that fully integrates with Home Assistant to help the whole family stay organized and never miss important tasks.

## Getting Started

1. Add `https://github.com/vasatismart/Home-Assistant-Apps` as a custom app repository and install KeepUp Reminders.
2. Configure your default timezone in the add-on settings
3. Add any people and tags in the settings (found in the header of the GUI). You can also customize your theme, default followup, cleaning, and parser settings.
4. Install the separate integration from `https://github.com/vasatismart/Keepup-Reminder-Home-Assistant-Integration`.
5. Import blueprints from `https://github.com/vasatismart/Keepup-Reminder-Home-Assistant-Blueprints` for mobile and voice alerts.
6. Start creating reminders through the web interface or Home Assistant

> **Security:** Leave the add-on's `expose_lan` option disabled and port `11446/tcp` unmapped unless you intentionally need direct LAN access. If enabled and mapped, the direct API has no authentication and can modify or replace reminder data. Home Assistant Ingress does not require this option.

## Key Features

**Natural Language Input** - Create reminders using everyday language with the built-in parser or an optional LLM parser. For example, "remind Sally to take medication every day at 9am" or "call mom in 2 hours"

**LLM Parser Support** - Optional parser mode for Ollama, OpenAI-compatible APIs, LocalAI, LM Studio, vLLM, OpenRouter, Groq, Anthropic, and Gemini.

**Person & Tag Organization** - Assign reminders to specific people and categorize with custom tags for better organization.

**Display Lists on Your Dashboard** - Create custom list views that are designed to be displayed on your Home Assistant Dashboard using HTML cards.

**Mobile and Voice Notifications** - Get notified on your mobile device when reminders are due, with action buttons to complete or postpone tasks. You can also be notified by compatible Assist Satellites. 

**Calendar and to-do Integration** - View your reminders in Home Assistant's calendar interface alongside other events. To-Do lists are also created for every person and tag.

**Priority Management** - Set due dates along with high, normal, or low priority levels to focus on what matters most. Keepup Reminders includes ordering and filtering tools to ensure that your reminders are always displayed how you want.

**Flexible Scheduling** - One-time reminders, recurring tasks, and intelligent postponement options

## The Keepup Reminders Ecosystem

- **Add-on**: Web interface and backend API for managing reminders
- **Integration**: Home Assistant integration for automation and calendar access
- **Blueprints**: Ready-to-use automation templates for mobile notifications and Assist interactions
