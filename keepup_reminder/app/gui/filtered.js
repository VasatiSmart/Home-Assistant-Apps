// filtered.js - Lightweight script for filtered reminder views
// Only includes essential functionality for filtered pages

// Global variables
let serverTime = null;
let serverTimeFetchedAt = null;
let serverTimeAvailable = false;
let serverTimeError = false;

// --- PERIODIC UPDATE STATE ---
let filteredPeriodicUpdateInterval = null;
let filteredLastUpdateTime = null;
const FILTERED_UPDATE_INTERVAL_MS = 30000; // Update every 30 seconds

// --- LAZY LOADING STATE ---
let filteredRemindersPage = 0;
const FILTERED_REMINDERS_PAGE_SIZE = 20;
let filteredRemindersLoading = false;
let filteredRemindersDone = false;
let filteredRemindersList = [];
let filteredRemindersParams = {};
let isFilteredFilterChange = false; // Track if we're doing a filter change vs periodic update
let filteredRandomOrderIds = null; // Store the order of reminder IDs when random ordering is active
const MAX_FILTERED_REMINDERS = 200;

// --- PERFORMANCE OPTIMIZATIONS ---
const API_RETRY_ATTEMPTS = 3;
const API_RETRY_DELAY = 1000; // 1 second

// Enhanced API call with retry logic
async function apiCallWithRetry(url, options = {}, retryAttempts = API_RETRY_ATTEMPTS) {
    for (let attempt = 1; attempt <= retryAttempts; attempt++) {
        try {
            const response = await fetch(url, options);
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}: ${response.statusText}`);
            }
            return response;
        } catch (error) {
            console.warn(`API call attempt ${attempt} failed:`, error.message);
            if (attempt === retryAttempts) {
                throw error;
            }
            // Wait before retrying
            await new Promise(resolve => setTimeout(resolve, API_RETRY_DELAY * attempt));
        }
    }
}

// Debounced function for performance
function debounce(func, wait) {
    let timeout;
    return function executedFunction(...args) {
        const later = () => {
            clearTimeout(timeout);
            func(...args);
        };
        clearTimeout(timeout);
        timeout = setTimeout(later, wait);
    };
}

// Helper: Build API URLs relative to BASE_URL for Ingress compatibility
function apiUrl(path) {
    if (path.startsWith('/')) path = path.slice(1);
    return (window.BASE_URL ? window.BASE_URL + '/' : '') + path;
}

// Skip refresh if nothing relevant changed (id, title, description, due, tags, people)
function relevantRemindersChanged(oldList, newList) {
  if (!oldList) return true;
  if (!Array.isArray(newList)) return true;
  if (oldList.length !== newList.length) return true;
  const oldById = {};
  oldList.forEach(r => { if (r && r.id != null) oldById[r.id] = r; });
  for (let i = 0; i < newList.length; i++) {
    const n = newList[i];
    if (!n || n.id == null) return true;
    const o = oldById[n.id];
    if (!o) return true;
    if ((o.title || '') !== (n.title || '')) return true;
    if ((o.description || '') !== (n.description || '')) return true;
    const oDue = (o.due_date || o.due || '') + '';
    const nDue = (n.due_date || n.due || '') + '';
    if (oDue !== nDue) return true;
    const oTags = (o.tag_ids || o.tags || []).slice().map(String).sort().join(',');
    const nTags = (n.tag_ids || n.tags || []).slice().map(String).sort().join(',');
    if (oTags !== nTags) return true;
    const oPeople = (o.person_ids || o.people || []).slice().map(String).sort().join(',');
    const nPeople = (n.person_ids || n.people || []).slice().map(String).sort().join(',');
    if (oPeople !== nPeople) return true;
  }
  return false;
}

function captureVisibleReminderAnchor(listSelector) {
    const cards = Array.from(document.querySelectorAll(`${listSelector} .reminder-card[data-id]`));
    if (!cards.length) return null;

    let anchor = null;
    for (const card of cards) {
        const rect = card.getBoundingClientRect();
        if (rect.bottom < 0 || rect.top > window.innerHeight) continue;
        if (!anchor || rect.top < anchor.top) {
            anchor = { id: card.getAttribute('data-id'), top: rect.top };
        }
    }

    if (!anchor) {
        const first = cards[0];
        const rect = first.getBoundingClientRect();
        anchor = { id: first.getAttribute('data-id'), top: rect.top };
    }

    return anchor;
}

function restoreVisibleReminderAnchor(listSelector, anchor) {
    if (!anchor || !anchor.id) return;
    const safeId = (typeof CSS !== 'undefined' && typeof CSS.escape === 'function')
        ? CSS.escape(String(anchor.id))
        : String(anchor.id).replace(/"/g, '\\"');
    const card = document.querySelector(`${listSelector} .reminder-card[data-id="${safeId}"]`);
    if (!card) {
        window.scrollTo({ top: Math.max(0, anchor.scrollY || 0), behavior: 'auto' });
        return;
    }

    requestAnimationFrame(() => {
        const rect = card.getBoundingClientRect();
        const delta = rect.top - anchor.top;
        const nextTop = Math.max(0, (window.scrollY || window.pageYOffset || 0) + delta);
        window.scrollTo({ top: nextTop, behavior: 'auto' });
    });
}

// --- PERIODIC UPDATE FUNCTIONS ---
function startPeriodicUpdates() {
    if (filteredPeriodicUpdateInterval) {
        clearInterval(filteredPeriodicUpdateInterval);
    }
    console.log('[FILTERED_PERIODIC] Starting periodic updates every', FILTERED_UPDATE_INTERVAL_MS / 1000, 'seconds');
    filteredPeriodicUpdateInterval = setInterval(() => {
        updateFilteredRemindersPeriodically();
    }, FILTERED_UPDATE_INTERVAL_MS);
}

function stopPeriodicUpdates() {
    if (filteredPeriodicUpdateInterval) {
        clearInterval(filteredPeriodicUpdateInterval);
        filteredPeriodicUpdateInterval = null;
    }
}

async function updateFilteredRemindersPeriodically() {
    // Only update if we're not currently loading and the page is visible
    if (filteredRemindersLoading || document.hidden) {
        if (filteredRemindersLoading) console.log('[FILTERED_PERIODIC] Skipping update - currently loading');
        if (document.hidden) console.log('[FILTERED_PERIODIC] Skipping update - page hidden');
        return;
    }
    
    console.log('[FILTERED_PERIODIC] Running periodic update check');
    try {
        // Get current URL parameters
        const currentParams = parseFilteredViewParams();
        
        // Check if order_by changed from/to random - clear stored order if needed
        const wasRandom = filteredRemindersParams.order_by === 'random';
        const isNowRandom = currentParams.order_by === 'random';
        if (wasRandom && !isNowRandom) {
            filteredRandomOrderIds = null; // Switching away from random
        } else if (!wasRandom && isNowRandom) {
            filteredRandomOrderIds = null; // Switching to random - will be set on first load
        }
        
        // Skip periodic updates when random ordering is active, as it causes false change detection
        if (isNowRandom) {
            console.log('[FILTERED_PERIODIC] Skipping update - random ordering active');
            return;
        }
        
        // Fetch latest data with current parameters - get more reminders to check for changes
        const url = buildFilteredRemindersUrl(currentParams, 0, 20); // Check first 20 reminders for better change detection
        
        const res = await fetch(url);
        if (!res.ok) {
            return;
        }
        
        const latestReminders = await res.json();
        
        // If we have reminders, check for any meaningful changes
        // Only compare the first 20 reminders (same as what we fetched) to avoid false positives
        if (latestReminders.length > 0 && filteredRemindersList.length > 0) {
            let hasChanges = false;
            
            // Get the first 20 reminders from the current list for comparison
            const currentFirst20 = filteredRemindersList.slice(0, 20);
            
            // Check if the number of reminders in the first 20 has changed
            if (latestReminders.length !== currentFirst20.length) {
                hasChanges = true;
            } else {
                // Compare each reminder for changes (only first 20)
                for (let i = 0; i < latestReminders.length; i++) {
                    const latest = latestReminders[i];
                    const current = currentFirst20[i];
                    
                    // Check for meaningful changes
                    if (latest.id !== current.id || 
                        latest.completed !== current.completed ||
                        latest.title !== current.title ||
                        latest.due_date !== current.due_date ||
                        latest.last_follow_up !== current.last_follow_up ||
                        latest.followup_start_time !== current.followup_start_time) {
                        hasChanges = true;
                        break;
                    }
                }
            }
            
            if (hasChanges) {
                console.log('[FILTERED_PERIODIC] Detected changes, refreshing reminder list');
                isFilteredFilterChange = false; // This is a periodic update, not a filter change
                resetFilteredRemindersLazyLoad();
                loadFilteredRemindersLazy();
                filteredLastUpdateTime = new Date();
            } else {
                // No changes detected - don't refresh
                console.log('[FILTERED_PERIODIC] No changes detected, skipping refresh');
            }
        } else if (latestReminders.length === 0 && filteredRemindersList.length > 0) {
            // All reminders were removed
            console.log('[FILTERED_PERIODIC] All reminders removed, refreshing list');
            isFilteredFilterChange = false; // This is a periodic update, not a filter change
            resetFilteredRemindersLazyLoad();
            loadFilteredRemindersLazy();
            filteredLastUpdateTime = new Date();
        } else if (latestReminders.length > 0 && filteredRemindersList.length === 0) {
            // New reminders were added to empty list
            console.log('[FILTERED_PERIODIC] New reminders added to empty list, refreshing');
            isFilteredFilterChange = false; // This is a periodic update, not a filter change
            resetFilteredRemindersLazyLoad();
            loadFilteredRemindersLazy();
            filteredLastUpdateTime = new Date();
        } else {
            // Both lists are empty or both have same state - no changes
            console.log('[FILTERED_PERIODIC] No changes detected (both lists in same state), skipping refresh');
        }
    } catch (err) {
        // Silent fail - don't spam console with periodic update errors
        console.warn('[FILTERED_PERIODIC] Update failed:', err.message);
    }
}

// Calculate relative date based on value and unit (same as in script.js)
function calculateRelativeDate(value, unit, isAgo) {
    if (!value || !unit || value <= 0) return null;
    
    const now = new Date();
    let date = new Date(now);
    
    if (unit === 'hours') {
        date.setHours(date.getHours() + (isAgo ? -value : value));
    } else if (unit === 'days') {
        date.setDate(date.getDate() + (isAgo ? -value : value));
    } else if (unit === 'weeks') {
        date.setDate(date.getDate() + (isAgo ? -value * 7 : value * 7));
    }
    
    return date.toISOString();
}

function buildFilteredRemindersUrl(params, skip = 0, limit = FILTERED_REMINDERS_PAGE_SIZE) {
    let url = apiUrl('reminders');
    const apiParams = [];
    
    // Convert URL parameters to API parameters
    if (params.tag_ids) apiParams.push('tag_ids=' + params.tag_ids);
    if (params.person_ids) apiParams.push('person_ids=' + params.person_ids);
    if (params.tag_match) apiParams.push('tag_match=' + encodeURIComponent(params.tag_match));
    if (params.person_match) apiParams.push('person_match=' + encodeURIComponent(params.person_match));
    if (params.exclude_tag_ids) apiParams.push('exclude_tag_ids=' + params.exclude_tag_ids);
    if (params.exclude_person_ids) apiParams.push('exclude_person_ids=' + params.exclude_person_ids);
    if (params.exclude_tag_match) apiParams.push('exclude_tag_match=' + encodeURIComponent(params.exclude_tag_match));
    if (params.exclude_person_match) apiParams.push('exclude_person_match=' + encodeURIComponent(params.exclude_person_match));
    if (params.priority) apiParams.push('priority=' + encodeURIComponent(params.priority));
    if (params.order_by) apiParams.push('order_by=' + encodeURIComponent(params.order_by));
    if (params.completed === 'true' || params.completed === 'false') apiParams.push('completed=' + params.completed);
    if (params.due_bucket) apiParams.push('due_bucket=' + encodeURIComponent(params.due_bucket));
    if (params.is_recurring === 'true' || params.is_recurring === 'false') apiParams.push('is_recurring=' + params.is_recurring);
    if (params.has_followup === 'true' || params.has_followup === 'false') apiParams.push('has_followup=' + params.has_followup);
    if (params.difficulty) apiParams.push('difficulty=' + encodeURIComponent(params.difficulty));
    if (params.estimated_hours_min !== undefined && params.estimated_hours_min !== '') apiParams.push('estimated_hours_min=' + encodeURIComponent(params.estimated_hours_min));
    if (params.estimated_hours_max !== undefined && params.estimated_hours_max !== '') apiParams.push('estimated_hours_max=' + encodeURIComponent(params.estimated_hours_max));
    if (params.points_min !== undefined && params.points_min !== '') apiParams.push('points_min=' + encodeURIComponent(params.points_min));
    if (params.points_max !== undefined && params.points_max !== '') apiParams.push('points_max=' + encodeURIComponent(params.points_max));
    if (params.no_tags === '1') apiParams.push('no_tags=1');
    if (params.no_people === '1') apiParams.push('no_people=1');
    if (params.no_due_date === '1') apiParams.push('no_due_date=1');
    if (params.hide_completed === '1') apiParams.push('hide_completed=1');
    if (params.search) apiParams.push('search=' + encodeURIComponent(String(params.search).trim().toLowerCase()));
    if (params.color) apiParams.push('color=' + encodeURIComponent(params.color));
    
    // Handle date filters - relative dates take precedence
    let dateStart = params.date_start || '';
    let dateEnd = params.date_end || '';
    
    // Calculate relative dates if provided
    if (params.relative_date_start) {
        const [value, unit] = params.relative_date_start.split(':');
        const relativeStart = calculateRelativeDate(parseInt(value), unit, true);
        if (relativeStart) {
            dateStart = relativeStart;
        }
    }
    
    if (params.relative_date_end) {
        const [value, unit] = params.relative_date_end.split(':');
        const relativeEnd = calculateRelativeDate(parseInt(value), unit, false);
        if (relativeEnd) {
            dateEnd = relativeEnd;
        }
    }
    
    if (dateStart) apiParams.push('date_start=' + encodeURIComponent(dateStart));
    if (dateEnd) apiParams.push('date_end=' + encodeURIComponent(dateEnd));
    
    // Add pagination
    apiParams.push('skip=' + skip);
    apiParams.push('limit=' + limit);
    
    // Always add a cache-busting parameter
    apiParams.push('_ts=' + Date.now());
    
    if (apiParams.length) url += '?' + apiParams.join('&');
    return url;
}

// --- FILTERED VIEW URL PARSING ---
function parseFilteredViewParams() {
    const urlParams = new URLSearchParams(window.location.search);
    const params = {};
    
    // Parse all parameters
    for (const [key, value] of urlParams.entries()) {
        params[key] = value;
    }

    if (params.search) {
        params.search = String(params.search).trim().toLowerCase();
    }
    
    return params;
}

// --- LOAD REMINDERS WITH URL PARAMETERS (for filtered view) ---
async function loadFilteredReminders() {
    // Legacy function - now uses lazy loading for better performance
    console.warn('loadFilteredReminders() is deprecated. Use loadFilteredRemindersLazy() instead.');
    resetFilteredRemindersLazyLoad();
    loadFilteredRemindersLazy();
}

function safeColor(value, fallback = '#232526') {
    const candidate = typeof value === 'string' ? value.trim() : '';
    const hexColor = /^#(?:[0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;
    if (hexColor.test(candidate)) return candidate;
    if (candidate && candidate.length <= 64 && typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('color', candidate)) return candidate;
    return /^#(?:[0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(fallback) ? fallback : '#232526';
}

// --- RENDER REMINDER CARD ---
function renderReminder(reminder) {
    const color = safeColor(reminder.color);
    const completed = reminder.completed;
    
    // Highlight high priority and due soon
    let extraClass = '';
    let borderClass = '';
    if (reminder.priority === 'high') extraClass += ' high-priority';
    if (!reminder.completed && reminder.due_date) {
        const due = new Date(reminder.due_date);
        const now = new Date();
        const soonMs = 1000 * 60 * 60 * 24 * 2; // 2 days
        const within3h = due > now && (due - now) < 1000 * 60 * 60 * 3; // 3 hours
        if (due > now && due - now < soonMs) extraClass += ' due-soon';
        if (due < now) extraClass += ' overdue';
        // Border color logic - red for within 3 hours (thinner), red for overdue (thicker)
        if (within3h) borderClass = ' due-soon-border';
        if (due < now) borderClass = ' overdue-border';
    }
    
    // Note: People and Tags flags removed for iframe compatibility and space constraints
    // Format due date using timezone-aware helper
    const dueDateStr = formatDateTimeForDisplay(reminder.due_date);
    
    return `
        <div class="reminder-card${completed ? ' completed' : ''}${extraClass}${borderClass}" style="background: linear-gradient(90deg, ${color} 0 8px, #232526 8px 100%);" data-id="${reminder.id}">
            <input type="checkbox" class="reminder-complete-checkbox" data-id="${reminder.id}" data-due-date="${reminder.due_date || ''}" ${completed ? 'checked' : ''} title="Mark as complete">
            <div class="reminder-title">${escapeHtml(reminder.title)}</div>
            <div class="reminder-meta">
                <span class="reminder-date">${dueDateStr}</span>
                <span class="reminder-priority">${reminder.priority ? reminder.priority.charAt(0).toUpperCase() + reminder.priority.slice(1) : ''}</span>
            </div>
            <div class="reminder-desc">${escapeHtml(reminder.description || '')}</div>
        </div>
    `;
}

// --- UTILITY FUNCTIONS ---
function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

function stringToColor(str) {
    let hash = 0;
    for (let i = 0; i < str.length; i++) {
        hash = str.charCodeAt(i) + ((hash << 5) - hash);
    }
    let color = '#';
    for (let i = 0; i < 3; i++) {
        const value = (hash >> (i * 8)) & 0xFF;
        color += ('00' + value.toString(16)).substr(-2);
    }
    return color;
}

// --- ATTACH EVENT LISTENERS TO REMINDER CARDS ---
function attachFilteredViewCardListeners() {
    // Complete checkbox listeners
    document.querySelectorAll('.reminder-complete-checkbox').forEach(checkbox => {
        checkbox.addEventListener('change', async function() {
            const item = this;
            const id = item.getAttribute('data-id');
            const completed = item.checked;

            if (completed) {
                const expectedDueDate = item.getAttribute('data-due-date') || '';
                const occurrenceQuery = expectedDueDate
                    ? '?expected_due_date=' + encodeURIComponent(expectedDueDate)
                    : '';
                item.checked = false;
                if (!window.ReminderModals || typeof window.ReminderModals.openCompletion !== 'function') {
                    alert('The completion dialog is unavailable. The reminder was not completed.');
                    return;
                }
                const parentTitle = item.closest('.reminder-card')?.querySelector('.reminder-title')?.textContent || '';
                window.ReminderModals.openCompletion(id, parentTitle, async function(completedById, selectedSubtaskIds, hasSubtasks) {
                    const separator = occurrenceQuery ? '&' : '?';
                    const personQuery = 'completed_by_id=' + encodeURIComponent(completedById);
                    const action = hasSubtasks ? 'complete-with-subtasks' : 'complete';
                    const body = hasSubtasks ? JSON.stringify(selectedSubtaskIds) : JSON.stringify(true);
                    const response = await fetch(apiUrl('reminders/' + id + '/' + action + occurrenceQuery + separator + personQuery), {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: body
                    });
                    if (!response.ok) {
                        let message = 'Could not complete reminder.';
                        try { const result = await response.json(); message = result.detail || message; } catch (_) {}
                        throw new Error(message);
                    }
                    const updatedReminder = await response.json();
                    const card = item.closest('.reminder-card');
                    if (card) {
                        item.checked = Boolean(updatedReminder.completed);
                        item.setAttribute('data-due-date', updatedReminder.due_date || '');
                        card.classList.toggle('completed', Boolean(updatedReminder.completed));
                        const dateLabel = card.querySelector('.reminder-date');
                        if (dateLabel) dateLabel.textContent = formatDateTimeForDisplay(updatedReminder.due_date);
                        const completionFilterMismatch = filteredRemindersParams.completed === 'false'
                            ? updatedReminder.completed
                            : filteredRemindersParams.completed === 'true'
                                ? !updatedReminder.completed
                                : updatedReminder.completed && filteredRemindersParams.hide_completed === '1';
                        if (completionFilterMismatch) {
                            card.remove();
                            filteredRemindersList = filteredRemindersList.filter(reminder => String(reminder.id) !== String(id));
                        }
                    }
                }, function() {
                    item.checked = false;
                });
                return;
            }

            try {
                const response = await fetch(apiUrl('reminders/' + id + '/complete'), {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(false)
                });
                if (!response.ok) throw new Error('Failed to undo reminder completion');
                const updatedReminder = await response.json();
                const card = item.closest('.reminder-card');
                if (card) {
                    item.checked = Boolean(updatedReminder.completed);
                    item.setAttribute('data-due-date', updatedReminder.due_date || '');
                    card.classList.toggle('completed', Boolean(updatedReminder.completed));
                    const dateLabel = card.querySelector('.reminder-date');
                    if (dateLabel) dateLabel.textContent = formatDateTimeForDisplay(updatedReminder.due_date);
                    if (filteredRemindersParams.completed === 'true') {
                        card.remove();
                        filteredRemindersList = filteredRemindersList.filter(reminder => String(reminder.id) !== String(id));
                    }
                }
            } catch (err) {
                item.checked = true;
                console.error('Error updating reminder:', err);
            }
        });
    });
    
    // Edit reminder listeners - click on card to edit
    document.querySelectorAll('.reminder-card').forEach(card => {
        card.addEventListener('click', function(e) {
            // Prevent opening edit modal when clicking the checkbox
            if (e.target.classList.contains('reminder-complete-checkbox')) return;
            const id = card.getAttribute('data-id');
            openEditReminderModal(id);
        });
    });
}

// --- EDIT REMINDER MODAL FUNCTIONS ---
let editingReminderId = null;

function showEditReminderMeta(createdAt, parsedText) {
    const metaRow = document.querySelector('#edit-reminder-modal .reminder-meta-row');
    const createdCell = document.getElementById('edit-reminder-created-date')?.closest('.reminder-meta-cell');
    const parserCell = document.getElementById('edit-reminder-parser-input')?.closest('.reminder-meta-cell');
    let show = false;

    console.log('showEditReminderMeta', { createdAt, parsedText });

    if (createdAt) {
        document.getElementById('edit-reminder-created-date').value = createdAt;
        if (createdCell) createdCell.style.display = '';
        show = true;
    } else if (createdCell) {
        createdCell.style.display = 'none';
    }

    if (parsedText) {
        document.getElementById('edit-reminder-parser-input').value = parsedText;
        if (parserCell) parserCell.style.display = '';
        show = true;
    } else if (parserCell) {
        parserCell.style.display = 'none';
    }

    if (metaRow) metaRow.style.display = show ? 'grid' : 'none';
}

window.openEditReminderModal = function(id) {
    if (window.ReminderModals && typeof window.ReminderModals.openEdit === 'function') {
        window.ReminderModals.openEdit(id, { onSaved: () => { showQuickAddSummaryTop('Reminder updated successfully!'); } });
    }
};

function closeEditReminderModal() { if (window.ReminderModals && typeof window.ReminderModals.closeEdit === 'function') window.ReminderModals.closeEdit(); }

// Modal tag/people loading moved to modal-logic.js

// Set checked values for checkboxes
function setCheckedValues(container, values) {
    if (!container) return;
    Array.from(container.querySelectorAll('input[type="checkbox"]')).forEach(cb => {
        cb.checked = values.includes(Number(cb.value));
    });
}

// Get checked values from checkboxes
function getCheckedValues(container) {
    if (!container) return [];
    return Array.from(container.querySelectorAll('input[type="checkbox"]:checked')).map(cb => Number(cb.value));
}

// Modal submit function moved to modal-logic.js

// --- QUICK ADD FOR FILTERED VIEW ---
function setupFilteredViewQuickAdd() {
    const input = document.getElementById('quick-add-input');
    const dateInput = document.getElementById('quick-add-date');
    const timeInput = document.getElementById('quick-add-time');
    const btn = document.getElementById('quick-add-btn');
    const dateTimeBtn = document.getElementById('date-time-btn');
    const dateTimeDropdown = document.getElementById('date-time-dropdown');
    const clearBtn = document.getElementById('clear-date-time-btn');
    
    if (!input || !btn) return;
    
    // Clear datetime fields on page load
    if (dateInput) dateInput.value = '';
    if (timeInput) timeInput.value = '';
    if (dateTimeBtn) {
        dateTimeBtn.style.background = 'var(--panel-bg)';
        dateTimeBtn.style.color = 'var(--panel-fg)';
        dateTimeBtn.textContent = '📅';
    }
    
    // Toggle date/time dropdown
    if (dateTimeBtn && dateTimeDropdown) {
        dateTimeBtn.addEventListener('click', () => {
            const isOpen = dateTimeDropdown.style.display === 'block';
            dateTimeDropdown.style.display = isOpen ? 'none' : 'block';
            dateTimeBtn.classList.toggle('active', !isOpen);
            // JS fix: force dropdown to open to the left of the button
            if (!isOpen) {
                dateTimeDropdown.style.left = 'auto';
                dateTimeDropdown.style.right = '0';
            }
            // Set default time when opening
            if (!isOpen) {
                setDefaultTime();
            }
        });
        
        // Close dropdown when clicking outside
        document.addEventListener('click', (e) => {
            if (!dateTimeBtn.contains(e.target) && !dateTimeDropdown.contains(e.target)) {
                dateTimeDropdown.style.display = 'none';
                dateTimeBtn.classList.remove('active');
            }
        });
    }
    
    // Quick date buttons
    document.querySelectorAll('.quick-date-btn').forEach(quickBtn => {
        quickBtn.addEventListener('click', () => {
            const days = quickBtn.getAttribute('data-days');
            const weekday = quickBtn.getAttribute('data-weekday');
            
            let targetDate = new Date();
            
            if (days !== null) {
                // Handle days offset (Today, Tomorrow, Next Week, Next Month)
                targetDate.setDate(targetDate.getDate() + parseInt(days));
            } else if (weekday !== null) {
                // Handle weekday selection (This Week)
                const currentDay = targetDate.getDay();
                const targetDay = parseInt(weekday);
                let daysToAdd = targetDay - currentDay;
                
                // If the target day is today or has passed this week, go to next week
                if (daysToAdd <= 0) {
                    daysToAdd += 7;
                }
                
                targetDate.setDate(targetDate.getDate() + daysToAdd);
            }
            
            // Format date for input
            const year = targetDate.getFullYear();
            const month = String(targetDate.getMonth() + 1).padStart(2, '0');
            const day = String(targetDate.getDate()).padStart(2, '0');
            dateInput.value = `${year}-${month}-${day}`;
            
            // Update button states
            document.querySelectorAll('.quick-date-btn').forEach(btn => btn.classList.remove('selected'));
            quickBtn.classList.add('selected');
            
            // Update main button appearance
            updateDateTimeButtonAppearance();
        });
    });
    
    // Quick time buttons (relative time)
    document.querySelectorAll('.quick-time-btn[data-minutes]').forEach(quickTimeBtn => {
        quickTimeBtn.addEventListener('click', () => {
            const minutes = parseInt(quickTimeBtn.getAttribute('data-minutes'));
            const now = new Date();
            const targetTime = new Date(now.getTime() + minutes * 60000);
            
            // Format time as HH:MM
            const hours = String(targetTime.getHours()).padStart(2, '0');
            const mins = String(targetTime.getMinutes()).padStart(2, '0');
            const timeStr = `${hours}:${mins}`;
            
            // Set the exact calculated time
            timeInput.value = timeStr;
            
            // Update button states
            document.querySelectorAll('.quick-time-btn').forEach(btn => btn.classList.remove('selected'));
            quickTimeBtn.classList.add('selected');
            
            // Update main button appearance
            updateDateTimeButtonAppearance();
        });
    });
    
    // Common time buttons (absolute time)
    document.querySelectorAll('.quick-time-btn[data-time]').forEach(quickTimeBtn => {
        quickTimeBtn.addEventListener('click', () => {
            const timeStr = quickTimeBtn.getAttribute('data-time');
            
            // Set the exact time
            timeInput.value = timeStr;
            
            // Update button states
            document.querySelectorAll('.quick-time-btn').forEach(btn => btn.classList.remove('selected'));
            quickTimeBtn.classList.add('selected');
            
            // Update main button appearance
            updateDateTimeButtonAppearance();
        });
    });
    
    // Clear button
    if (clearBtn) {
        clearBtn.addEventListener('click', () => {
            dateInput.value = '';
            timeInput.value = '';
            document.querySelectorAll('.quick-date-btn').forEach(btn => btn.classList.remove('selected'));
            document.querySelectorAll('.quick-time-btn').forEach(btn => btn.classList.remove('selected'));
            updateDateTimeButtonAppearance();
        });
    }
    
    // Set default time when dropdown opens (don't auto-set date to allow smart time logic)
    function setDefaultTime() {
        // Only set time if not already set
        if (!timeInput.value) {
            const now = new Date();
            now.setMinutes(now.getMinutes() + 2);
            // Round to next minute
            const hours = String(now.getHours()).padStart(2, '0');
            const mins = String(now.getMinutes()).padStart(2, '0');
            const currentTime = `${hours}:${mins}`;
            timeInput.value = currentTime;
            
            // Trigger autofill logic for date when time is set
            if (!dateInput.value) {
                const timeStr = currentTime;
                const [timeHours, timeMinutes] = timeStr.split(':');
                const now = new Date();
                // Create a Date object for the selected time today using the same timezone
                const selectedTimeToday = new Date(now.getFullYear(), now.getMonth(), now.getDate(), parseInt(timeHours), parseInt(timeMinutes));
                // If the selected time has already passed today, use tomorrow
                if (selectedTimeToday <= now) {
                    const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
                    const year = tomorrow.getFullYear();
                    const month = String(tomorrow.getMonth() + 1).padStart(2, '0');
                    const day = String(tomorrow.getDate()).padStart(2, '0');
                    dateInput.value = `${year}-${month}-${day}`;
                } else {
                    // Use today's date
                    const year = now.getFullYear();
                    const month = String(now.getMonth() + 1).padStart(2, '0');
                    const day = String(now.getDate()).padStart(2, '0');
                    dateInput.value = `${year}-${month}-${day}`;
                }
            }
        }
        // Don't auto-set date - let user choose or use smart logic
    }
    
    // Update main button appearance based on selections
    function updateDateTimeButtonAppearance() {
        if (dateInput.value || timeInput.value) {
            dateTimeBtn.style.background = 'var(--accent-color)';
            dateTimeBtn.style.color = getContrastColor(getComputedStyle(document.documentElement).getPropertyValue('--accent-color'));
            
            // Display selected date/time on the button
            let displayText = '';
            if (dateInput.value) {
                // Parse date string properly to avoid timezone issues
                const [year, month, day] = dateInput.value.split('-').map(Number);
                const date = new Date(year, month - 1, day); // month is 0-indexed
                const dateStr = date.toLocaleDateString(undefined, {
                    month: 'short',
                    day: 'numeric'
                });
                displayText = dateStr;
            }
            if (timeInput.value) {
                const timeStr = timeInput.value;
                const [timeHours, timeMinutes] = timeStr.split(':');
                // Use the selected date if available, otherwise use today or tomorrow based on time
                let time;
                if (dateInput.value) {
                    time = new Date(dateInput.value.split('-').map(Number)[0], dateInput.value.split('-').map(Number)[1] - 1, dateInput.value.split('-').map(Number)[2]);
                } else {
                    const now = new Date();
                    const selectedTime = new Date(now.getFullYear(), now.getMonth(), now.getDate(), parseInt(timeHours), parseInt(timeMinutes));
                    // If the selected time has already passed today, use tomorrow
                    if (selectedTime <= now) {
                        time = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, parseInt(timeHours), parseInt(timeMinutes));
                    } else {
                        time = selectedTime;
                    }
                }
                time.setHours(parseInt(timeHours), parseInt(timeMinutes));
                const timeDisplay = time.toLocaleTimeString(undefined, {
                    hour: 'numeric',
                    minute: '2-digit',
                    hour12: true
                });
                displayText = displayText ? `${displayText} ${timeDisplay}` : timeDisplay;
            }
            dateTimeBtn.textContent = displayText || '📅';
        } else {
            dateTimeBtn.style.background = 'var(--panel-bg)';
            dateTimeBtn.style.color = 'var(--panel-fg)';
            dateTimeBtn.textContent = '📅';
        }
    }
    
    // Listen for changes to update button appearance
    dateInput.addEventListener('change', updateDateTimeButtonAppearance);
    timeInput.addEventListener('change', () => {
        // Autofill date when time is selected (if no date is already set)
        if (timeInput.value && !dateInput.value) {
            const timeStr = timeInput.value;
            const [timeHours, timeMinutes] = timeStr.split(':');
            const now = new Date();
            // Create a Date object for the selected time today using the same timezone
            const selectedTimeToday = new Date(now.getFullYear(), now.getMonth(), now.getDate(), parseInt(timeHours), parseInt(timeMinutes));
            // If the selected time has already passed today, use tomorrow
            if (selectedTimeToday <= now) {
                const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
                const year = tomorrow.getFullYear();
                const month = String(tomorrow.getMonth() + 1).padStart(2, '0');
                const day = String(tomorrow.getDate()).padStart(2, '0');
                dateInput.value = `${year}-${month}-${day}`;
            } else {
                // Use today's date
                const year = now.getFullYear();
                const month = String(now.getMonth() + 1).padStart(2, '0');
                const day = String(now.getDate()).padStart(2, '0');
                dateInput.value = `${year}-${month}-${day}`;
            }
        }
        updateDateTimeButtonAppearance();
    });
    
    // Handle Enter key and button click
    const handleQuickAdd = () => {
        const text = input.value.trim();
        if (!text) return;
        
        // Get current filter parameters
        const params = parseFilteredViewParams();
        
        // Build due date from the user's partial input:
        // - date only -> start of that day
        // - time only -> today at that time, or tomorrow if that time already passed
        let dueDate = null;
        if (dateInput.value || timeInput.value) {
            if (dateInput.value) {
                const timeStr = timeInput.value || '00:00';
                dueDate = fromDatetimeLocalValue(dateInput.value + 'T' + timeStr);
            } else {
                const now = new Date();
                const [hours, minutes] = timeInput.value.split(':').map(Number);
                const target = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hours, minutes, 0, 0);
                if (target <= now) target.setDate(target.getDate() + 1);
                dueDate = target.toISOString();
            }
        }
        
        // Build reminder data with filter inheritance
        // The backend will merge these filter context entities with any entities found by the parser
        // Due date priority: manual selection > parser-found date > no date
        const reminderData = {
            title: text,
            description: '',
            parsed_text: text,  // This triggers parser analysis and entity merging
            color: (params.color && params.color !== '#000000') ? params.color : '#9a9996',
            priority: params.priority || 'normal',
            completed: false
        };
        // Only send entity fields when the filter actually supplies IDs.
        // Empty arrays mean "clear assignments" to the backend, not "untouched".
        if (params.tag_ids) {
            reminderData.tag_ids = params.tag_ids.split(',').map(id => parseInt(id));
        }
        if (params.person_ids) {
            reminderData.person_ids = params.person_ids.split(',').map(id => parseInt(id));
        }
        // Omit an untouched date so the backend can keep a date parsed from text.
        if (dueDate) reminderData.due_date = dueDate;
        
        // If there's a due date, load default followup settings
        if (dueDate) {
            loadDefaultFollowupSettingsForQuickAdd(reminderData);
        } else {
            // No due date, add the reminder directly
            addReminderWithData(reminderData);
        }
    };
    
    async function loadDefaultFollowupSettingsForQuickAdd(reminderData) {
        try {
            const res = await fetch(apiUrl('settings'));
            if (!res.ok) throw new Error('Failed to fetch settings');
            const settings = await res.json();
            const settingsMap = {};
            for (const s of settings) settingsMap[s.key] = s;
            
            // Apply default followup settings if enabled
            const defaultEnabled = settingsMap['default_followup_enabled']?.value === 'true';
            const defaultInterval = settingsMap['default_followup_interval_minutes']?.value;
            const defaultDuration = settingsMap['default_followup_duration_minutes']?.value;
            
            if (defaultEnabled && defaultInterval) {
                reminderData.follow_up_interval_minutes = parseInt(defaultInterval);
            }
            if (defaultEnabled && defaultDuration) {
                reminderData.follow_up_duration_minutes = parseInt(defaultDuration);
            }
            
            console.log('Applied default followup settings for quick add:', { defaultEnabled, defaultInterval, defaultDuration });
        } catch (err) {
            console.error('Error loading default followup settings for quick add:', err);
        }
        
        // Add the reminder with the updated data
        addReminderWithData(reminderData);
    }
    
    function addReminderWithData(reminderData) {
        fetch(apiUrl('reminders'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(reminderData)
        })
        .then(res => {
            if (!res.ok) throw new Error('Failed to add reminder');
            return res.json();
        })
        .then((createdReminder) => {
            // Clear input and reload reminders
            input.value = '';
            dateInput.value = '';
            timeInput.value = '';
            updateDateTimeButtonAppearance();
            resetFilteredRemindersLazyLoad();
            loadFilteredRemindersLazy();
            
            // Show success message with entity info
            let message = 'Reminder added successfully!';
            if (createdReminder.tags && createdReminder.tags.length > 0) {
                const tagNames = createdReminder.tags.map(t => t.name).join(', ');
                message += ` Tags: ${tagNames}`;
            }
            if (createdReminder.people && createdReminder.people.length > 0) {
                const peopleNames = createdReminder.people.map(p => p.name).join(', ');
                message += ` People: ${peopleNames}`;
            }
            if (createdReminder.due_date) {
                const dueDate = new Date(createdReminder.due_date);
                const formattedDate = dueDate.toLocaleString(undefined, {
                    weekday: 'short',
                    month: 'short', 
                    day: 'numeric',
                    hour: 'numeric',
                    minute: '2-digit',
                    hour12: true
                });
                message += ` Due: ${formattedDate}`;
            }
            showQuickAddSummaryTop(message);
        })
        .catch(err => {
            console.error('Error adding reminder:', err);
            alert('Error adding reminder: ' + err.message);
        });
    }
    
    // Event listeners
    btn.addEventListener('click', handleQuickAdd);
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            handleQuickAdd();
        }
    });
}

// --- UTILITY FUNCTIONS ---
function fromDatetimeLocalValue(localValue) {
    if (!localValue) return null;
    // Create a timezone-aware datetime from local input
    // This properly handles timezone conversion without manual offset calculation
    const local = new Date(localValue);
    // Return ISO string in UTC - the browser handles the conversion automatically
    return local.toISOString();
}

function getBrowserTimezone() {
    try {
        return Intl.DateTimeFormat().resolvedOptions().timeZone;
    } catch (e) {
        return null;
    }
}

function getUserTimezone() {
    try {
        const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (tz && typeof tz === 'string') return tz;
    } catch (e) {}
    return window.DEFAULT_TIMEZONE || 'UTC';
}

function formatDateTimeForDisplay(utcIsoString, options = {}) {
    if (!utcIsoString) return 'No due date';
    const tz = getUserTimezone();
    const date = new Date(utcIsoString);
    const defaultOptions = {
        weekday: 'short',
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
        hour12: true,
        timeZone: tz
    };
    return date.toLocaleString(undefined, { ...defaultOptions, ...options });
}

function showQuickAddSummaryTop(message) {
    const summary = document.createElement('div');
    summary.className = 'quick-add-summary-top';
    summary.textContent = message;
    summary.style.cssText = `
        position: fixed;
        top: 20px;
        left: 50%;
        transform: translateX(-50%);
        background: var(--accent-color);
        color: var(--theme-bg);
        padding: 10px 20px;
        border-radius: 6px;
        z-index: 10000;
        font-weight: 600;
        box-shadow: 0 4px 12px rgba(0,0,0,0.3);
    `;
    
    document.body.appendChild(summary);
    
    // Remove after 3 seconds
    setTimeout(() => {
        if (summary.parentNode) {
            summary.parentNode.removeChild(summary);
        }
    }, 3000);
}



// --- THEME (match main dashboard localStorage keys) ---
function applyThemeFromSettings() {
    const theme = localStorage.getItem('display-theme') || localStorage.getItem('theme-mode') || 'auto';
    const body = document.body;
    body.classList.remove('theme-light', 'theme-dark');
    if (theme === 'light') {
        body.classList.add('theme-light');
    } else if (theme === 'dark') {
        body.classList.add('theme-dark');
    } else {
        if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) {
            body.classList.add('theme-dark');
        } else {
            body.classList.add('theme-light');
        }
    }
}

/** Keep filtered views visually consistent with the main KeepUp page. */
function resolveFilteredAccentColor() {
    return localStorage.getItem('display-accent') || '#FF6F1F';
}

// --- APPLY ACCENT COLOR ---
function applyAccentColor(color) {
    document.documentElement.style.setProperty('--accent-color', color);
    
    // Update any elements that might need the accent color
    const accentElements = document.querySelectorAll('.accent, .accent-btn, .accent-button');
    accentElements.forEach(element => {
        element.style.background = color;
        element.style.color = getContrastColor(color);
    });
    
    // Update quick add button
    const quickAddBtn = document.getElementById('quick-add-btn');
    if (quickAddBtn) {
        quickAddBtn.style.background = color;
        quickAddBtn.style.color = getContrastColor(color);
    }
}

// --- UTILITY: GET CONTRAST COLOR ---
function getContrastColor(hexColor) {
    // Convert hex to RGB
    const hex = hexColor.replace('#', '');
    const r = parseInt(hex.substr(0, 2), 16);
    const g = parseInt(hex.substr(2, 2), 16);
    const b = parseInt(hex.substr(4, 2), 16);
    
    // Calculate luminance
    const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
    
    // Return black or white based on luminance
    return luminance > 0.5 ? '#000000' : '#ffffff';
}

// Modal datetime functions moved to modal-logic.js

// Modal dropdown logic moved to modal-logic.js

// --- LAZY LOADING FUNCTIONS ---
function resetFilteredRemindersLazyLoad() {
    filteredRemindersPage = 0;
    filteredRemindersDone = false;
    filteredRemindersList = [];
    // Don't clear the DOM here - let loadFilteredRemindersLazy handle it to preserve scroll position
    const errorDiv = document.getElementById('filtered-reminder-error');
    if (errorDiv) errorDiv.style.display = 'none';
    // Note: isFilteredFilterChange should be set by the caller if this is a filter change
    // Note: filteredRandomOrderIds is preserved unless filters change
}

function addFilteredReminders(reminders, isNextPage = false) {
    const listEl = document.getElementById('filtered-reminder-list');
    const prevScroll = listEl ? listEl.scrollTop : null;

    // If nothing relevant changed, skip DOM update (only on first load, not pagination)
    if (!isNextPage && !relevantRemindersChanged(filteredRemindersList, reminders)) {
        console.log('[FILTERED] No relevant changes; skipping refresh');
        return;
    }

    // For pagination: append new reminders. For first load: replace entire list.
    if (isNextPage) {
        filteredRemindersList = filteredRemindersList.concat(Array.isArray(reminders) ? reminders : []);
    } else {
        filteredRemindersList = Array.isArray(reminders) ? reminders.slice() : [];
    }
    // --- existing rendering logic should run here ---
    // If your code previously iterated reminders and appended DOM nodes,
    // keep that implementation below (we replaced the guard only).

    if (listEl && prevScroll != null) listEl.scrollTop = prevScroll;
}

async function loadFilteredRemindersLazy(nextPage = false) {
    if (filteredRemindersLoading || filteredRemindersDone) return;
    filteredRemindersLoading = true;
    const list = document.getElementById('filtered-reminder-list');
    const errorDiv = document.getElementById('filtered-reminder-error');
    const loadingDiv = document.getElementById('filtered-reminder-loading');
    
    // Save the first visible card so refreshes can restore the same viewport location.
    let savedScrollAnchor = null;
    if (!nextPage && !isFilteredFilterChange && list && list.children.length > 0) {
        savedScrollAnchor = captureVisibleReminderAnchor('#filtered-reminder-list');
        if (savedScrollAnchor) {
            savedScrollAnchor.scrollY = window.scrollY || window.pageYOffset || 0;
        }
    }
    
    if (loadingDiv) loadingDiv.style.display = 'block';
    if (!nextPage) {
        if (list) list.innerHTML = '';
        if (errorDiv) errorDiv.style.display = 'none';
    }
    
    // Get current URL parameters
    const params = parseFilteredViewParams();
    
    // Save parameters for scroll loading
    filteredRemindersParams = params;
    
    // Build API URL with parameters
    const url = buildFilteredRemindersUrl(params, filteredRemindersPage * FILTERED_REMINDERS_PAGE_SIZE, FILTERED_REMINDERS_PAGE_SIZE);
    
    try {
        const res = await fetch(url);
        if (!res.ok) throw new Error('Failed to fetch reminders');
        let reminders = await res.json();
        // Date range, search, color, hide_completed are applied server-side (GET /reminders via buildFilteredRemindersUrl).
        
        if (reminders.length === 0 && filteredRemindersPage === 0) {
            if (list) list.innerHTML = '<div class="empty">No reminders found for the selected filters.</div>';
            filteredRemindersDone = true;
            if (loadingDiv) loadingDiv.style.display = 'none';
            return;
        }
        
        // Handle random order preservation
        const isRandomOrder = params.order_by === 'random';
        if (isRandomOrder) {
            if (nextPage) {
                // Loading next page - maintain order of existing reminders, append new ones
                const existingIds = filteredRemindersList.map(r => r.id);
                const newReminders = reminders.filter(r => !existingIds.includes(r.id));
                // Append new reminders in the order they come from server
                // The existing reminders will maintain their order from filteredRemindersList
                if (filteredRandomOrderIds) {
                    // Update stored order to include new reminders at the end
                    filteredRandomOrderIds = filteredRandomOrderIds.concat(newReminders.map(r => r.id));
                } else {
                    // First time loading - store order
                    filteredRandomOrderIds = filteredRemindersList.map(r => r.id).concat(newReminders.map(r => r.id));
                }
            } else {
                // First page or refresh - preserve order across refreshes
                if (filteredRandomOrderIds && !isFilteredFilterChange) {
                    // We have a stored order and this is not a filter change - preserve it
                    const fetchedIds = reminders.map(r => r.id);
                    const storedIds = filteredRandomOrderIds;
                    
                    // Check if the fetched reminders match the stored ones (same IDs)
                    const fetchedIdsSet = new Set(fetchedIds);
                    const storedIdsSet = new Set(storedIds);
                    const idsMatch = fetchedIdsSet.size === storedIdsSet.size && 
                                     [...fetchedIdsSet].every(id => storedIdsSet.has(id));
                    
                    if (idsMatch) {
                        // Same reminders - sort fetched reminders to match stored order
                        const reminderMap = new Map(reminders.map(r => [r.id, r]));
                        reminders = storedIds.map(id => reminderMap.get(id)).filter(r => r !== undefined);
                    } else {
                        // Reminders changed (added/removed) - try to preserve order of existing ones
                        const existingIds = new Set(storedIds);
                        const fetchedRemindersMap = new Map(reminders.map(r => [r.id, r]));
                        
                        // Keep existing reminders in stored order
                        const preservedReminders = storedIds
                            .map(id => fetchedRemindersMap.get(id))
                            .filter(r => r !== undefined);
                        
                        // Add new reminders at the end
                        const newReminders = reminders.filter(r => !existingIds.has(r.id));
                        reminders = preservedReminders.concat(newReminders);
                        
                        // Update stored order
                        filteredRandomOrderIds = reminders.map(r => r.id);
                    }
                } else {
                    // First load with random order or filter change - store the new order
                    filteredRandomOrderIds = reminders.map(r => r.id);
                }
            }
        } else {
            // Not random order - clear stored order
            filteredRandomOrderIds = null;
        }
        
        if (reminders.length < FILTERED_REMINDERS_PAGE_SIZE) filteredRemindersDone = true;
        addFilteredReminders(reminders, nextPage);
        
        if (list) {
            // Save scroll position right before DOM manipulation to prevent scroll jump
            const scrollBeforeUpdate = window.scrollY || window.pageYOffset;
            
            list.innerHTML = filteredRemindersList.map(reminder => renderReminder(reminder)).join('');
            
            // Restore the same visible item after content is set
            if (!nextPage && !isFilteredFilterChange && savedScrollAnchor) {
                restoreVisibleReminderAnchor('#filtered-reminder-list', savedScrollAnchor);
            } else if (!nextPage && isFilteredFilterChange) {
                window.scrollTo({ top: 0, behavior: 'auto' });
            }
        }
        attachFilteredViewCardListeners();
        filteredRemindersPage++;
        if (loadingDiv) loadingDiv.style.display = 'none';
        
        // Reset filter change flag after update
        isFilteredFilterChange = false;
        
        // Update last update time
        filteredLastUpdateTime = new Date();
        
    } catch (err) {
        if (errorDiv) {
            errorDiv.innerHTML = `Could not load reminders. <button id='reminder-retry-btn'>Retry</button><br><span style='font-size:0.95em;'>${err.message}</span>`;
            errorDiv.style.display = 'block';
            if (loadingDiv) loadingDiv.style.display = 'none';
            document.getElementById('reminder-retry-btn').onclick = () => {
                errorDiv.style.display = 'none';
                loadFilteredRemindersLazy(nextPage);
            };
        }
    } finally {
        filteredRemindersLoading = false;
    }
}

// --- INFINITE SCROLL HANDLER ---
function onFilteredRemindersScroll() {
    const list = document.getElementById('filtered-reminder-list');
    if (!list || filteredRemindersLoading || filteredRemindersDone) return;
    const rect = list.getBoundingClientRect();
    if (rect.bottom - window.innerHeight < 300) {
        loadFilteredRemindersLazy(true);
    }
}

// --- INITIALIZATION ---
document.addEventListener('DOMContentLoaded', () => {
    applyThemeFromSettings();
    if (window.matchMedia) {
        window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
            const t = localStorage.getItem('display-theme') || localStorage.getItem('theme-mode') || 'auto';
            if (t === 'auto') applyThemeFromSettings();
        });
    }

    // Set the title based on URL parameter
    const params = parseFilteredViewParams();
    const titleElement = document.getElementById('filtered-view-title');
    const sectionHeader = document.querySelector('.section-header');

    
    if (params.name && titleElement) {
        titleElement.textContent = decodeURIComponent(params.name);
        // Show the section header with the name
        if (sectionHeader) sectionHeader.style.display = 'flex';
    } else {
        // Hide the section header completely if no name provided
        if (sectionHeader) sectionHeader.style.display = 'none';
    }
    
    const accentColor = resolveFilteredAccentColor();
    applyAccentColor(accentColor);
    
    if (params.name) {
        document.title = `KeepUp Reminders - ${decodeURIComponent(params.name)}`;
    }
    
    // Load filtered reminders with lazy loading
    resetFilteredRemindersLazyLoad();
    loadFilteredRemindersLazy();
    
    // Set up scroll listener for lazy loading
    window.addEventListener('scroll', onFilteredRemindersScroll);
    
    // Start periodic updates
    startPeriodicUpdates();
    
    // Listen for reminder edits to refresh immediately
    document.addEventListener('reminder-edited', function() {
        console.log('[FILTERED_EVENT] reminder-edited event received, refreshing list');
        isFilteredFilterChange = false; // This is an edit, not a filter change - preserve scroll position
        resetFilteredRemindersLazyLoad();
        loadFilteredRemindersLazy();
    });
    
    // Set up quick add functionality
    setupFilteredViewQuickAdd();
    
    // Modal form handlers moved to modal-logic.js
});
