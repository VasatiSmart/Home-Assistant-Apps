// script.js
// Fetch and display reminders in the list

// --- PERIODIC UPDATE STATE ---
let mainPeriodicUpdateInterval = null;
let mainLastUpdateTime = null;
const MAIN_UPDATE_INTERVAL_MS = 30000; // Update every 30 seconds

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

// Optimized filter change handler
const debouncedFilterChange = debounce(() => {
    const currentFilters = getCurrentFilters();
    const wasRandom = remindersFilters.orderByValue === 'random';
    const isNowRandom = currentFilters.orderByValue === 'random';
    
    // Clear random order if switching away from random, or if filters changed significantly
    if (wasRandom && !isNowRandom) {
        randomOrderIds = null; // Switching away from random - clear stored order
    } else if (!wasRandom && isNowRandom) {
        randomOrderIds = null; // Switching to random - will be set on first load
    } else if (wasRandom && isNowRandom) {
        // Still random, but check if other filters changed (which would require reshuffling)
        const filtersChanged = 
            remindersFilters.tagIds?.join(',') !== currentFilters.tagIds?.join(',') ||
            remindersFilters.personIds?.join(',') !== currentFilters.personIds?.join(',') ||
            remindersFilters.priority !== currentFilters.priority ||
            remindersFilters.color !== currentFilters.color ||
            remindersFilters.dateStart !== currentFilters.dateStart ||
            remindersFilters.dateEnd !== currentFilters.dateEnd ||
            remindersFilters.search !== currentFilters.search ||
            remindersFilters.status !== currentFilters.status ||
            remindersFilters.dueBucket !== currentFilters.dueBucket ||
            remindersFilters.isRecurring !== currentFilters.isRecurring ||
            remindersFilters.hasFollowup !== currentFilters.hasFollowup ||
            remindersFilters.difficulty !== currentFilters.difficulty ||
            remindersFilters.estimatedHoursMin !== currentFilters.estimatedHoursMin ||
            remindersFilters.estimatedHoursMax !== currentFilters.estimatedHoursMax ||
            remindersFilters.pointsMin !== currentFilters.pointsMin ||
            remindersFilters.pointsMax !== currentFilters.pointsMax ||
            remindersFilters.noDueDate !== currentFilters.noDueDate ||
            remindersFilters.noTags !== currentFilters.noTags ||
            remindersFilters.noPeople !== currentFilters.noPeople;
        
        if (filtersChanged) {
            randomOrderIds = null; // Filters changed - need to reshuffle
        }
    }
    
    isFilterChange = true; // Mark as filter change
    resetRemindersLazyLoad();
    loadRemindersLazy();
}, 300);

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

document.addEventListener('DOMContentLoaded', () => {
    // Ensure filter date fields exist before any other code tries to access them
    ensureFilterDateFields();
    
    // Add Reminder Modal logic
    loadTags();
    loadPeople();
    const addReminderBtn = document.getElementById('add-reminder-btn');
    const closeAddReminder = document.getElementById('close-add-reminder');
    const addReminderForm = document.getElementById('add-reminder-form');
    
    // Add event handlers for modal buttons
    if (addReminderBtn) {
        addReminderBtn.addEventListener('click', async function() {
            const input = document.getElementById('quick-add-input');
            const text = input ? input.value.trim() : '';
            if (text) {
                // Parse and prefill modal, do not add directly
                if (input) input.disabled = true;
                try {
                    const res = await apiCallWithRetry(apiUrl('parse_reminder_string'), {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ text })
                    });
                    const data = await res.json();
                    if (window.ReminderModals && window.ReminderModals.prefillAddReminderModal) {
                        window.ReminderModals.prefillAddReminderModal(data.reminder);
                    }
                    openAddReminderModal();
                } catch (err) {
                    alert('Parse error: ' + err.message);
                } finally {
                    if (input) input.disabled = false;
                }
            } else {
                openAddReminderModal();
            }
        });
    }
    if (closeAddReminder) {
        closeAddReminder.addEventListener('click', closeAddReminderModal);
    }
    // Submit handlers are attached in modals.js
    // Settings Modal logic
    const settingsBtn = document.getElementById('settings-btn');
    const closeSettings = document.getElementById('close-settings');
    const settingsTabs = document.querySelectorAll('.settings-tab');
    
    if (settingsBtn) settingsBtn.addEventListener('click', openSettingsModal);
    if (closeSettings) closeSettings.addEventListener('click', closeSettingsModal);
    settingsTabs.forEach(tab => {
        tab.addEventListener('click', switchSettingsTab);
    });
    // Sidebar filter checkboxes (tags/people)
    loadTags('filter-tags-checkboxes').then(() => {
        const filterTagsCheckboxes = document.getElementById('filter-tags-checkboxes');
        if (filterTagsCheckboxes) filterTagsCheckboxes.addEventListener('change', () => {
            debouncedFilterChange();
        });
    });
    loadPeople('filter-people-checkboxes').then(() => {
        const filterPeopleCheckboxes = document.getElementById('filter-people-checkboxes');
        if (filterPeopleCheckboxes) filterPeopleCheckboxes.addEventListener('change', () => {
            debouncedFilterChange();
        });
    });
    const filterPriority = document.getElementById('filter-priority');
    if (filterPriority) filterPriority.addEventListener('change', () => {
        debouncedFilterChange();
    });
    const filterColor = document.getElementById('filter-color');
    if (filterColor) {
        filterColor.addEventListener('input', () => {
            filterColor.dataset.colorFilter = 'active';
            debouncedFilterChange();
        });
    }
    const filterDateStart = document.getElementById('filter-date-start');
    const filterDateEnd = document.getElementById('filter-date-end');
    if (filterDateStart) filterDateStart.addEventListener('change', () => {
        debouncedFilterChange();
    });
    if (filterDateEnd) filterDateEnd.addEventListener('change', () => {
        debouncedFilterChange();
    });
    const searchBox = document.getElementById('search-box');
    const clearFiltersBtn = document.getElementById('clear-filters');
    if (searchBox) searchBox.addEventListener('input', () => {
        debouncedFilterChange();
    });
    if (clearFiltersBtn) clearFiltersBtn.addEventListener('click', clearFilters);
    
    // Share filtered view buttons
    const shareBtn = document.getElementById('share-filters-btn');
    const shareBtnMobile = document.getElementById('share-filters-btn-mobile');
    if (shareBtn) shareBtn.addEventListener('click', shareFilteredView);
    if (shareBtnMobile) shareBtnMobile.addEventListener('click', shareFilteredView);
    
    document.querySelectorAll('.enhanced-filter-control').forEach(control => {
        control.addEventListener('change', () => {
            if (control.id === 'filter-due-bucket' && control.value) document.getElementById('filter-no-due-date').checked = false;
            if (control.id === 'filter-due-bucket-mobile' && control.value) document.getElementById('filter-no-due-date-mobile').checked = false;
            debouncedFilterChange();
        });
        if (control.type === 'number') control.addEventListener('input', debouncedFilterChange);
    });
    // Populate modal selects
    loadTags('reminder-tags-checkboxes');
    loadPeople('reminder-people-checkboxes');
    // Settings modal add forms
    const addTagForm = document.getElementById('add-tag-form');
    const addPersonForm = document.getElementById('add-person-form');
    if (addTagForm) addTagForm.addEventListener('submit', submitAddTagForm);
    if (addPersonForm) addPersonForm.addEventListener('submit', submitAddPersonForm);
    loadTagsSettings();
    loadPeopleSettings();
    
    // Export/Import database handlers
    const exportBtn = document.getElementById('export-database-btn');
    const importInput = document.getElementById('import-database-input');
    if (exportBtn) exportBtn.addEventListener('click', exportDatabase);
    if (importInput) importInput.addEventListener('change', importDatabase);
    
    // Person action buttons
    document.addEventListener('click', function(e) {
        if (e.target.classList.contains('edit-person-btn')) {
            editPersonPrompt(e);
        } else if (e.target.classList.contains('edit-person-aliases-btn')) {
            editPersonAliasesPrompt(e);
        } else if (e.target.classList.contains('delete-person-btn')) {
            deletePerson(e);
        }
    });
    // --- FILTER PANEL TOGGLE ---
    // --- ORDERING LOGIC ---
    const orderBySelect = document.getElementById('order-by');
    if (orderBySelect) {
        let lastOrderBy = orderBySelect.value;
        orderBySelect.addEventListener('change', () => {
            const newOrderBy = orderBySelect.value;
            // Clear random order if switching away from random, or set up for new random order
            if (lastOrderBy === 'random' && newOrderBy !== 'random') {
                randomOrderIds = null; // Switching away from random
            } else if (lastOrderBy !== 'random' && newOrderBy === 'random') {
                randomOrderIds = null; // Switching to random - will be set on first load
            }
            isFilterChange = true; // Order change is like a filter change
            resetRemindersLazyLoad();
            loadRemindersLazy();
            lastOrderBy = newOrderBy;
        });
        // Always refresh on click if random is selected
        orderBySelect.addEventListener('click', () => {
            if (orderBySelect.value === 'random') {
                resetRemindersLazyLoad();
                loadRemindersLazy();
            }
        });
    }
    // Dropdown toggles for modal and sidebar checkboxes
    document.addEventListener('click', function(e) {
        if (e.target.classList.contains('dropdown-toggle') || e.target.closest('.dropdown-toggle')) {
            e.stopPropagation();
            const btn = e.target.classList.contains('dropdown-toggle') ? e.target : e.target.closest('.dropdown-toggle');
            const targetId = btn.getAttribute('data-target');
            const content = document.getElementById(targetId);
            if (content) {
                const isOpen = content.style.display === '' || content.style.display === 'block';
                if (!isOpen) {
                    // Position dropdown intelligently before showing
                    positionDropdown(btn, content);
                    content.style.display = 'block';
                } else {
                    content.style.display = 'none';
                }
                btn.classList.toggle('open', !isOpen);
            }
        }
    });
    // Quick Add Bar logic
    const quickAddBtn = document.getElementById('quick-add-btn');
    const quickAddInput = document.getElementById('quick-add-input');
    if (quickAddBtn) quickAddBtn.addEventListener('click', quickAddHandler);
    if (quickAddInput) {
        quickAddInput.addEventListener('keydown', function(e) {
            if (e.key === 'Enter') quickAddHandler();
        });
        // Disable Quick Add button if input is empty
        quickAddInput.addEventListener('input', updateQuickAddState);
        updateQuickAddState();
    }
    // Add event listeners for new filters
    const filterNoTags = document.getElementById('filter-no-tags');
    const filterNoPeople = document.getElementById('filter-no-people');
    const filterNoDueDate = document.getElementById('filter-no-due-date');
    
    if (filterNoTags) {
        filterNoTags.addEventListener('change', function() {
            if (this.checked) {
                // Uncheck all tag checkboxes
                document.querySelectorAll('#filter-tags-checkboxes input[type="checkbox"]').forEach(cb => {
                    if (cb !== this) cb.checked = false;
                });
            }
            debouncedFilterChange();
        });
    }
    if (filterNoPeople) {
        filterNoPeople.addEventListener('change', function() {
            if (this.checked) {
                // Uncheck all people checkboxes
                document.querySelectorAll('#filter-people-checkboxes input[type="checkbox"]').forEach(cb => {
                    if (cb !== this) cb.checked = false;
                });
            }
            debouncedFilterChange();
        });
    }
    if (filterNoDueDate) filterNoDueDate.addEventListener('change', () => {
        if (filterNoDueDate.checked) document.getElementById('filter-due-bucket').value = '';
        debouncedFilterChange();
    });
    
    // Relative date filter event listeners (desktop)
    const relativeDateStartValue = document.getElementById('relative-date-start-value');
    const relativeDateStartUnit = document.getElementById('relative-date-start-unit');
    const relativeDateEndValue = document.getElementById('relative-date-end-value');
    const relativeDateEndUnit = document.getElementById('relative-date-end-unit');
    if (relativeDateStartValue) relativeDateStartValue.addEventListener('input', debouncedFilterChange);
    if (relativeDateStartUnit) relativeDateStartUnit.addEventListener('change', debouncedFilterChange);
    if (relativeDateEndValue) relativeDateEndValue.addEventListener('input', debouncedFilterChange);
    if (relativeDateEndUnit) relativeDateEndUnit.addEventListener('change', debouncedFilterChange);
    
    // Uncheck 'no tags' if any tag is checked
    const filterTagsCheckboxes = document.getElementById('filter-tags-checkboxes');
    if (filterTagsCheckboxes) {
        filterTagsCheckboxes.addEventListener('change', function(e) {
            const filterNoTags = document.getElementById('filter-no-tags');
            if (e.target !== filterNoTags) {
                if (e.target.checked && filterNoTags) filterNoTags.checked = false;
                debouncedFilterChange();
            }
        });
    }
    // Uncheck 'no people' if any person is checked
    const filterPeopleCheckboxes = document.getElementById('filter-people-checkboxes');
    if (filterPeopleCheckboxes) {
        filterPeopleCheckboxes.addEventListener('change', function(e) {
            const filterNoPeople = document.getElementById('filter-no-people');
            if (e.target !== filterNoPeople) {
                if (e.target.checked && filterNoPeople) filterNoPeople.checked = false;
                debouncedFilterChange();
            }
        });
    }
    
    // Mobile filter event listeners
    loadTags('filter-tags-checkboxes-mobile').then(() => {
        const filterTagsCheckboxesMobile = document.getElementById('filter-tags-checkboxes-mobile');
        if (filterTagsCheckboxesMobile) filterTagsCheckboxesMobile.addEventListener('change', () => {
            debouncedFilterChange();
        });
    });
    loadPeople('filter-people-checkboxes-mobile').then(() => {
        const filterPeopleCheckboxesMobile = document.getElementById('filter-people-checkboxes-mobile');
        if (filterPeopleCheckboxesMobile) filterPeopleCheckboxesMobile.addEventListener('change', () => {
            debouncedFilterChange();
        });
    });
    const filterPriorityMobile = document.getElementById('filter-priority-mobile');
    if (filterPriorityMobile) filterPriorityMobile.addEventListener('change', () => {
        debouncedFilterChange();
    });
    const filterColorMobile = document.getElementById('filter-color-mobile');
    if (filterColorMobile) {
        filterColorMobile.addEventListener('input', () => {
            filterColorMobile.dataset.colorFilter = 'active';
            debouncedFilterChange();
        });
    }
    const filterDateStartMobile = document.getElementById('filter-date-start-mobile');
    const filterDateEndMobile = document.getElementById('filter-date-end-mobile');
    if (filterDateStartMobile) filterDateStartMobile.addEventListener('change', () => {
        debouncedFilterChange();
    });
    if (filterDateEndMobile) filterDateEndMobile.addEventListener('change', () => {
        debouncedFilterChange();
    });
    const searchBoxMobile = document.getElementById('search-box-mobile');
    const clearFiltersBtnMobile = document.getElementById('clear-filters-mobile');
    const orderByMobile = document.getElementById('order-by-mobile');
    const hideCompletedCheckboxMobile = document.getElementById('hide-completed-checkbox-mobile');
    const noDueDateElementMobile = document.getElementById('filter-no-due-date-mobile');
    
    if (searchBoxMobile) searchBoxMobile.addEventListener('input', debouncedFilterChange);
    if (clearFiltersBtnMobile) clearFiltersBtnMobile.addEventListener('click', clearFilters);
    if (orderByMobile) {
        let lastOrderByMobile = orderByMobile.value;
        orderByMobile.addEventListener('change', () => {
            const newOrderBy = orderByMobile.value;
            // Clear random order if switching away from random, or set up for new random order
            if (lastOrderByMobile === 'random' && newOrderBy !== 'random') {
                randomOrderIds = null; // Switching away from random
            } else if (lastOrderByMobile !== 'random' && newOrderBy === 'random') {
                randomOrderIds = null; // Switching to random - will be set on first load
            }
            isFilterChange = true; // Order change is like a filter change
            resetRemindersLazyLoad();
            loadRemindersLazy();
            lastOrderByMobile = newOrderBy;
        });
    }
    if (hideCompletedCheckboxMobile) hideCompletedCheckboxMobile.addEventListener('change', debouncedFilterChange);
    if (noDueDateElementMobile) noDueDateElementMobile.addEventListener('change', () => {
        if (noDueDateElementMobile.checked) document.getElementById('filter-due-bucket-mobile').value = '';
        debouncedFilterChange();
    });
    
    // Mobile "no tags" and "no people" event listeners
    const noTagsElementMobile = document.getElementById('filter-no-tags-mobile');
    const noPeopleElementMobile = document.getElementById('filter-no-people-mobile');
    if (noTagsElementMobile) noTagsElementMobile.addEventListener('change', debouncedFilterChange);
    if (noPeopleElementMobile) noPeopleElementMobile.addEventListener('change', debouncedFilterChange);
    
    // Relative date filter event listeners (mobile)
    const relativeDateStartValueMobile = document.getElementById('relative-date-start-value-mobile');
    const relativeDateStartUnitMobile = document.getElementById('relative-date-start-unit-mobile');
    const relativeDateEndValueMobile = document.getElementById('relative-date-end-value-mobile');
    const relativeDateEndUnitMobile = document.getElementById('relative-date-end-unit-mobile');
    if (relativeDateStartValueMobile) relativeDateStartValueMobile.addEventListener('input', debouncedFilterChange);
    if (relativeDateStartUnitMobile) relativeDateStartUnitMobile.addEventListener('change', debouncedFilterChange);
    if (relativeDateEndValueMobile) relativeDateEndValueMobile.addEventListener('input', debouncedFilterChange);
    if (relativeDateEndUnitMobile) relativeDateEndUnitMobile.addEventListener('change', debouncedFilterChange);
    
    // Mobile filter checkbox logic
    const filterTagsCheckboxesMobile = document.getElementById('filter-tags-checkboxes-mobile');
    if (filterTagsCheckboxesMobile) {
        filterTagsCheckboxesMobile.addEventListener('change', function(e) {
            const filterNoTagsMobile = document.getElementById('filter-no-tags-mobile');
            if (e.target !== filterNoTagsMobile) {
                if (e.target.checked && filterNoTagsMobile) filterNoTagsMobile.checked = false;
                debouncedFilterChange();
            }
        });
    }
    const filterPeopleCheckboxesMobile = document.getElementById('filter-people-checkboxes-mobile');
    if (filterPeopleCheckboxesMobile) {
        filterPeopleCheckboxesMobile.addEventListener('change', function(e) {
            const filterNoPeopleMobile = document.getElementById('filter-no-people-mobile');
            if (e.target !== filterNoPeopleMobile) {
                if (e.target.checked && filterNoPeopleMobile) filterNoPeopleMobile.checked = false;
                debouncedFilterChange();
            }
        });
    }
    setupFilterDateTimeMenus();
    // Align desktop vs mobile filter fields once so hidden dates on one layout do not diverge before the first resize.
    synchronizeFilterStates();
    loadRemindersLazy();
    
    // Start periodic updates
    startPeriodicUpdates();
    
    // Listen for reminder edits to refresh immediately
    document.addEventListener('reminder-edited', function() {
        console.log('[EVENT] reminder-edited event received, refreshing list');
        isFilterChange = false; // This is an edit, not a filter change - preserve scroll position
        resetRemindersLazyLoad();
        loadRemindersLazy();
    });
    
    // Set up scroll listener for lazy loading
    window.addEventListener('scroll', onRemindersScroll);
});

// --- PERIODIC UPDATE FUNCTIONS ---
function startPeriodicUpdates() {
    if (mainPeriodicUpdateInterval) {
        clearInterval(mainPeriodicUpdateInterval);
    }
    console.log('[PERIODIC] Starting periodic updates every', MAIN_UPDATE_INTERVAL_MS / 1000, 'seconds');
    mainPeriodicUpdateInterval = setInterval(() => {
        updateRemindersPeriodically();
    }, MAIN_UPDATE_INTERVAL_MS);
}

function stopPeriodicUpdates() {
    if (mainPeriodicUpdateInterval) {
        clearInterval(mainPeriodicUpdateInterval);
        mainPeriodicUpdateInterval = null;
    }
}

async function updateRemindersPeriodically() {
    // Only update if we're not currently loading and the page is visible
    if (remindersLoading || document.hidden) {
        if (remindersLoading) console.log('[PERIODIC] Skipping update - currently loading');
        if (document.hidden) console.log('[PERIODIC] Skipping update - page hidden');
        return;
    }
    
    console.log('[PERIODIC] Running periodic update check');
    try {
        // Get current filters to maintain state
        const currentFilters = getCurrentFilters();
        
        // Skip periodic updates when random ordering is active, as it causes false change detection
        if (currentFilters.orderByValue === 'random') {
            console.log('[PERIODIC] Skipping update - random ordering active');
            return;
        }
        
        // Fetch latest data with current filters - get more reminders to check for changes
        const url = buildRemindersUrl(currentFilters, 0, 20); // Check first 20 reminders for better change detection
        
        const res = await fetch(url);
        if (!res.ok) {
            return;
        }
        
        const latestReminders = await res.json();
        
        // If we have reminders, check for any meaningful changes
        // Only compare the first 20 reminders (same as what we fetched) to avoid false positives
        if (latestReminders.length > 0 && remindersList.length > 0) {
            let hasChanges = false;
            
            // Get the first 20 reminders from the current list for comparison
            const currentFirst20 = remindersList.slice(0, 20);
            
            // Check if the number of reminders in the first 20 has changed
            if (latestReminders.length !== currentFirst20.length) {
                hasChanges = true;
            } else {
                // Compare each reminder for changes (only first 20)
                for (let i = 0; i < latestReminders.length; i++) {
                    const latest = latestReminders[i];
                    const current = currentFirst20[i];
                    
                    // Check for meaningful changes (excluding frequently-updated fields)
                    // Only trigger refresh if title, due date, or completion status changed
                    if (latest.id !== current.id || 
                        latest.title !== current.title ||
                        latest.due_date !== current.due_date ||
                        latest.completed !== current.completed) {
                        hasChanges = true;
                        break;
                    }
                }
            }
            
            if (hasChanges) {
                console.log('[PERIODIC] Detected changes, refreshing reminder list');
                isFilterChange = false; // This is a periodic update, not a filter change
                resetRemindersLazyLoad();
                loadRemindersLazy();
                mainLastUpdateTime = new Date();
            } else {
                // No changes detected - don't refresh
                console.log('[PERIODIC] No changes detected, skipping refresh');
            }
        } else if (latestReminders.length === 0 && remindersList.length > 0) {
            // All reminders were removed
            console.log('[PERIODIC] All reminders removed, refreshing list');
            isFilterChange = false; // This is a periodic update, not a filter change
            resetRemindersLazyLoad();
            loadRemindersLazy();
            mainLastUpdateTime = new Date();
        } else if (latestReminders.length > 0 && remindersList.length === 0) {
            // New reminders were added to empty list
            console.log('[PERIODIC] New reminders added to empty list, refreshing');
            isFilterChange = false; // This is a periodic update, not a filter change
            resetRemindersLazyLoad();
            loadRemindersLazy();
            mainLastUpdateTime = new Date();
        } else {
            // Both lists are empty or both have same state - no changes
            console.log('[PERIODIC] No changes detected (both lists in same state), skipping refresh');
        }
    } catch (err) {
        // Silent fail - don't spam console with periodic update errors
        console.warn('[PERIODIC] Update failed:', err.message);
    }
}

// Function to synchronize filter states between desktop and mobile
function synchronizeFilterStates() {
    const isMobile = window.innerWidth <= 900;
    
    // Get current filter values
    const currentFilters = getCurrentFilters();
    
    if (isMobile) {
        // Sync desktop values to mobile
        const desktopSearch = document.getElementById('search-box');
        const mobileSearch = document.getElementById('search-box-mobile');
        if (desktopSearch && mobileSearch) mobileSearch.value = desktopSearch.value;
        
        const desktopOrderBy = document.getElementById('order-by');
        const mobileOrderBy = document.getElementById('order-by-mobile');
        if (desktopOrderBy && mobileOrderBy) mobileOrderBy.value = desktopOrderBy.value;
        
        const desktopPriority = document.getElementById('filter-priority');
        const mobilePriority = document.getElementById('filter-priority-mobile');
        if (desktopPriority && mobilePriority) mobilePriority.value = desktopPriority.value;
        
        const desktopColor = document.getElementById('filter-color');
        const mobileColor = document.getElementById('filter-color-mobile');
        if (desktopColor && mobileColor) {
            mobileColor.value = desktopColor.value;
            mobileColor.dataset.colorFilter = desktopColor.dataset.colorFilter || 'inactive';
        }
        
        const desktopHideCompleted = document.getElementById('hide-completed-checkbox');
        const mobileHideCompleted = document.getElementById('hide-completed-checkbox-mobile');
        if (desktopHideCompleted && mobileHideCompleted) mobileHideCompleted.checked = desktopHideCompleted.checked;
        
        const desktopNoDueDate = document.getElementById('filter-no-due-date');
        const mobileNoDueDate = document.getElementById('filter-no-due-date-mobile');
        if (desktopNoDueDate && mobileNoDueDate) mobileNoDueDate.checked = desktopNoDueDate.checked;
        
        const desktopNoTags = document.getElementById('filter-no-tags');
        const mobileNoTags = document.getElementById('filter-no-tags-mobile');
        if (desktopNoTags && mobileNoTags) mobileNoTags.checked = desktopNoTags.checked;
        
        const desktopNoPeople = document.getElementById('filter-no-people');
        const mobileNoPeople = document.getElementById('filter-no-people-mobile');
        if (desktopNoPeople && mobileNoPeople) mobileNoPeople.checked = desktopNoPeople.checked;
        
        // Sync date filters
        const desktopDateStart = document.getElementById('filter-date-start');
        const mobileDateStart = document.getElementById('filter-date-start-mobile');
        if (desktopDateStart && mobileDateStart) mobileDateStart.value = desktopDateStart.value;
        
        const desktopDateEnd = document.getElementById('filter-date-end');
        const mobileDateEnd = document.getElementById('filter-date-end-mobile');
        if (desktopDateEnd && mobileDateEnd) mobileDateEnd.value = desktopDateEnd.value;
        
    } else {
        // Sync mobile values to desktop
        const mobileSearch = document.getElementById('search-box-mobile');
        const desktopSearch = document.getElementById('search-box');
        if (mobileSearch && desktopSearch) desktopSearch.value = mobileSearch.value;
        
        const mobileOrderBy = document.getElementById('order-by-mobile');
        const desktopOrderBy = document.getElementById('order-by');
        if (mobileOrderBy && desktopOrderBy) desktopOrderBy.value = mobileOrderBy.value;
        
        const mobilePriority = document.getElementById('filter-priority-mobile');
        const desktopPriority = document.getElementById('filter-priority');
        if (mobilePriority && desktopPriority) desktopPriority.value = mobilePriority.value;
        
        const mobileColor = document.getElementById('filter-color-mobile');
        const desktopColor = document.getElementById('filter-color');
        if (mobileColor && desktopColor) {
            desktopColor.value = mobileColor.value;
            desktopColor.dataset.colorFilter = mobileColor.dataset.colorFilter || 'inactive';
        }
        
        const mobileHideCompleted = document.getElementById('hide-completed-checkbox-mobile');
        const desktopHideCompleted = document.getElementById('hide-completed-checkbox');
        if (mobileHideCompleted && desktopHideCompleted) desktopHideCompleted.checked = mobileHideCompleted.checked;
        
        const mobileNoDueDate = document.getElementById('filter-no-due-date-mobile');
        const desktopNoDueDate = document.getElementById('filter-no-due-date');
        if (mobileNoDueDate && desktopNoDueDate) desktopNoDueDate.checked = mobileNoDueDate.checked;
        
        const mobileNoTags = document.getElementById('filter-no-tags-mobile');
        const desktopNoTags = document.getElementById('filter-no-tags');
        if (mobileNoTags && desktopNoTags) desktopNoTags.checked = mobileNoTags.checked;
        
        const mobileNoPeople = document.getElementById('filter-no-people-mobile');
        const desktopNoPeople = document.getElementById('filter-no-people');
        if (mobileNoPeople && desktopNoPeople) desktopNoPeople.checked = mobileNoPeople.checked;
        
        // Sync date filters
        const mobileDateStart = document.getElementById('filter-date-start-mobile');
        const desktopDateStart = document.getElementById('filter-date-start');
        if (mobileDateStart && desktopDateStart) desktopDateStart.value = mobileDateStart.value;
        
        const mobileDateEnd = document.getElementById('filter-date-end-mobile');
        const desktopDateEnd = document.getElementById('filter-date-end');
        if (mobileDateEnd && desktopDateEnd) desktopDateEnd.value = mobileDateEnd.value;
    }

    // Keep the duplicated desktop/mobile entity selectors in sync across resizes.
    const sourceSuffix = isMobile ? '' : '-mobile';
    const targetSuffix = isMobile ? '-mobile' : '';
    [
        'filter-status', 'filter-due-bucket', 'filter-recurring', 'filter-followup',
        'filter-difficulty', 'filter-hours-min', 'filter-hours-max', 'filter-points-min', 'filter-points-max'
    ].forEach(baseId => {
        const source = document.getElementById(baseId + sourceSuffix);
        const target = document.getElementById(baseId + targetSuffix);
        if (source && target) {
            if (source.type === 'checkbox') target.checked = source.checked;
            else target.value = source.value;
        }
    });
    ['tag', 'person'].forEach(entity => {
        const source = document.getElementById(`filter-${entity === 'tag' ? 'tags' : 'people'}-checkboxes${sourceSuffix}`);
        const target = document.getElementById(`filter-${entity === 'tag' ? 'tags' : 'people'}-checkboxes${targetSuffix}`);
        if (!source || !target) return;
        ['include', 'exclude'].forEach(kind => {
            const selected = new Set(Array.from(source.querySelectorAll(`.filter-${kind}-option:checked`)).map(cb => cb.value));
            target.querySelectorAll(`.filter-${kind}-option`).forEach(cb => { cb.checked = selected.has(cb.value); });
            const mode = source.querySelector(`[data-filter-match="${entity}_${kind}"]`);
            const targetMode = target.querySelector(`[data-filter-match="${entity}_${kind}"]`);
            if (mode && targetMode) targetMode.value = mode.value;
        });
    });
}
// Calculate relative date based on value and unit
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

/** Parsed bounds for client-side due-date range filter; null if unset or invalid. */
function getActiveDueDateRangeBounds(filters) {
    const rawStart = filters.dateStart && String(filters.dateStart).trim();
    const rawEnd = filters.dateEnd && String(filters.dateEnd).trim();
    if (!rawStart && !rawEnd) return null;
    let start = null;
    let end = null;
    if (rawStart) {
        const t = new Date(rawStart).getTime();
        if (!Number.isNaN(t)) start = new Date(t);
    }
    if (rawEnd) {
        const t = new Date(rawEnd).getTime();
        if (!Number.isNaN(t)) end = new Date(t);
    }
    if (start === null && end === null) return null;
    return { start, end };
}

// Get relative date filter values
function getRelativeDateFilters() {
    const isMobile = window.innerWidth <= 900;
    let relativeStartValue, relativeStartUnit, relativeEndValue, relativeEndUnit;
    
    if (isMobile) {
        relativeStartValue = document.getElementById('relative-date-start-value-mobile')?.value;
        relativeStartUnit = document.getElementById('relative-date-start-unit-mobile')?.value;
        relativeEndValue = document.getElementById('relative-date-end-value-mobile')?.value;
        relativeEndUnit = document.getElementById('relative-date-end-unit-mobile')?.value;
    } else {
        relativeStartValue = document.getElementById('relative-date-start-value')?.value;
        relativeStartUnit = document.getElementById('relative-date-start-unit')?.value;
        relativeEndValue = document.getElementById('relative-date-end-value')?.value;
        relativeEndUnit = document.getElementById('relative-date-end-unit')?.value;
    }
    
    return {
        startValue: relativeStartValue,
        startUnit: relativeStartUnit,
        endValue: relativeEndValue,
        endUnit: relativeEndUnit
    };
}

function getCurrentFilters() {
    // Check for both desktop and mobile filter elements
    // Mobile elements take precedence when visible (on small screens)
    const isMobile = window.innerWidth <= 900;
    
    // Get filter elements - use mobile versions if on mobile, otherwise use desktop versions
    let noTagsElement, noPeopleElement, filterTagsCheckboxes, filterPeopleCheckboxes;
    let filterPriority, filterColor, searchBox, orderBy, noDueDateElement;
    let statusElement, dueBucketElement, recurringElement, followupElement, difficultyElement;
    let hoursMinElement, hoursMaxElement, pointsMinElement, pointsMaxElement;
    
    if (isMobile) {
        // On mobile, use mobile-specific elements
        noTagsElement = document.getElementById('filter-no-tags-mobile');
        noPeopleElement = document.getElementById('filter-no-people-mobile');
        filterTagsCheckboxes = document.getElementById('filter-tags-checkboxes-mobile');
        filterPeopleCheckboxes = document.getElementById('filter-people-checkboxes-mobile');
        filterPriority = document.getElementById('filter-priority-mobile');
        filterColor = document.getElementById('filter-color-mobile');
        searchBox = document.getElementById('search-box-mobile');
        orderBy = document.getElementById('order-by-mobile');
        noDueDateElement = document.getElementById('filter-no-due-date-mobile');
        statusElement = document.getElementById('filter-status-mobile');
        dueBucketElement = document.getElementById('filter-due-bucket-mobile');
        recurringElement = document.getElementById('filter-recurring-mobile');
        followupElement = document.getElementById('filter-followup-mobile');
        difficultyElement = document.getElementById('filter-difficulty-mobile');
        hoursMinElement = document.getElementById('filter-hours-min-mobile');
        hoursMaxElement = document.getElementById('filter-hours-max-mobile');
        pointsMinElement = document.getElementById('filter-points-min-mobile');
        pointsMaxElement = document.getElementById('filter-points-max-mobile');
    } else {
        // On desktop, use desktop elements
        noTagsElement = document.getElementById('filter-no-tags');
        noPeopleElement = document.getElementById('filter-no-people');
        filterTagsCheckboxes = document.getElementById('filter-tags-checkboxes');
        filterPeopleCheckboxes = document.getElementById('filter-people-checkboxes');
        filterPriority = document.getElementById('filter-priority');
        filterColor = document.getElementById('filter-color');
        searchBox = document.getElementById('search-box');
        orderBy = document.getElementById('order-by');
        noDueDateElement = document.getElementById('filter-no-due-date');
        statusElement = document.getElementById('filter-status');
        dueBucketElement = document.getElementById('filter-due-bucket');
        recurringElement = document.getElementById('filter-recurring');
        followupElement = document.getElementById('filter-followup');
        difficultyElement = document.getElementById('filter-difficulty');
        hoursMinElement = document.getElementById('filter-hours-min');
        hoursMaxElement = document.getElementById('filter-hours-max');
        pointsMinElement = document.getElementById('filter-points-min');
        pointsMaxElement = document.getElementById('filter-points-max');
    }
    
    // Due-date range: use only the controls for the active layout. Do not fall back to the other
    // layout's hidden fields — that hid desktop-only dates from the UI while still filtering (dropping no-due-date rows).
    let filterDateStart, filterDateEnd;
    if (isMobile) {
        filterDateStart = document.getElementById('filter-date-start-mobile');
        filterDateEnd = document.getElementById('filter-date-end-mobile');
    } else {
        filterDateStart = document.getElementById('filter-date-start');
        filterDateEnd = document.getElementById('filter-date-end');
    }
    
    // Get relative date filters
    const relativeDates = getRelativeDateFilters();
    let finalDateStart = filterDateStart?.value || '';
    let finalDateEnd = filterDateEnd?.value || '';
    
    // Calculate relative dates and use them if set (relative takes precedence)
    if (relativeDates.startValue && relativeDates.startUnit) {
        const relativeStart = calculateRelativeDate(parseInt(relativeDates.startValue), relativeDates.startUnit, true);
        if (relativeStart) {
            finalDateStart = relativeStart;
        }
    }
    
    if (relativeDates.endValue && relativeDates.endUnit) {
        const relativeEnd = calculateRelativeDate(parseInt(relativeDates.endValue), relativeDates.endUnit, false);
        if (relativeEnd) {
            finalDateEnd = relativeEnd;
        }
    }
    
    const selectedValues = (root, selector) => root ? Array.from(root.querySelectorAll(`${selector}:checked`)).map(cb => Number(cb.value)).filter(Number.isFinite) : [];
    const matchValue = (root, selector) => root?.querySelector(`[data-filter-match="${selector}"]`)?.value || 'any';
    const colorFilterOn = filterColor && filterColor.dataset.colorFilter === 'active';
    return {
        noTags: noTagsElement ? noTagsElement.checked : false,
        noPeople: noPeopleElement ? noPeopleElement.checked : false,
        tagIds: noTagsElement && noTagsElement.checked ? [] : selectedValues(filterTagsCheckboxes, '.filter-include-option'),
        personIds: noPeopleElement && noPeopleElement.checked ? [] : selectedValues(filterPeopleCheckboxes, '.filter-include-option'),
        excludeTagIds: selectedValues(filterTagsCheckboxes, '.filter-exclude-option'),
        excludePersonIds: selectedValues(filterPeopleCheckboxes, '.filter-exclude-option'),
        tagMatch: matchValue(filterTagsCheckboxes, 'tag_include'),
        personMatch: matchValue(filterPeopleCheckboxes, 'person_include'),
        excludeTagMatch: matchValue(filterTagsCheckboxes, 'tag_exclude'),
        excludePersonMatch: matchValue(filterPeopleCheckboxes, 'person_exclude'),
        priority: filterPriority ? filterPriority.value : '',
        color: colorFilterOn && filterColor ? filterColor.value : '',
        dateStart: finalDateStart,
        dateEnd: finalDateEnd,
        search: searchBox ? searchBox.value.trim().toLowerCase() : '',
        orderByValue: orderBy ? orderBy.value : '',
        status: statusElement ? statusElement.value : 'open',
        dueBucket: dueBucketElement ? dueBucketElement.value : '',
        isRecurring: recurringElement?.value === 'recurring' ? 'true' : recurringElement?.value === 'not_recurring' ? 'false' : '',
        hasFollowup: followupElement?.value === 'has_followup' ? 'true' : followupElement?.value === 'no_followup' ? 'false' : '',
        difficulty: difficultyElement ? difficultyElement.value : '',
        estimatedHoursMin: hoursMinElement ? hoursMinElement.value : '',
        estimatedHoursMax: hoursMaxElement ? hoursMaxElement.value : '',
        pointsMin: pointsMinElement ? pointsMinElement.value : '',
        pointsMax: pointsMaxElement ? pointsMaxElement.value : '',
        noDueDate: noDueDateElement ? noDueDateElement.checked : false,
        relativeDateStart: relativeDates.startValue && relativeDates.startUnit ? `${relativeDates.startValue}:${relativeDates.startUnit}` : '',
        relativeDateEnd: relativeDates.endValue && relativeDates.endUnit ? `${relativeDates.endValue}:${relativeDates.endUnit}` : ''
    };
}

function buildRemindersUrl(filters, skip = 0, limit = REMINDERS_PAGE_SIZE) {
    let url = apiUrl('reminders');
    const params = [];
    
    if (filters.tagIds.length) params.push('tag_ids=' + filters.tagIds.join(','));
    if (filters.personIds.length) params.push('person_ids=' + filters.personIds.join(','));
    if (filters.tagIds.length && filters.tagMatch !== 'any') params.push('tag_match=' + filters.tagMatch);
    if (filters.personIds.length && filters.personMatch !== 'any') params.push('person_match=' + filters.personMatch);
    if (filters.excludeTagIds.length) params.push('exclude_tag_ids=' + filters.excludeTagIds.join(','));
    if (filters.excludePersonIds.length) params.push('exclude_person_ids=' + filters.excludePersonIds.join(','));
    if (filters.excludeTagIds.length && filters.excludeTagMatch !== 'any') params.push('exclude_tag_match=' + filters.excludeTagMatch);
    if (filters.excludePersonIds.length && filters.excludePersonMatch !== 'any') params.push('exclude_person_match=' + filters.excludePersonMatch);
    if (filters.priority) params.push('priority=' + encodeURIComponent(filters.priority));
    if (filters.orderByValue) params.push('order_by=' + encodeURIComponent(filters.orderByValue));
    if (filters.noTags) params.push('no_tags=1');
    if (filters.noPeople) params.push('no_people=1');
    if (filters.noDueDate) params.push('no_due_date=1');
    if (filters.status && filters.status !== 'all') params.push('completed=' + (filters.status === 'completed' ? 'true' : 'false'));
    if (filters.dueBucket) params.push('due_bucket=' + encodeURIComponent(filters.dueBucket));
    if (filters.isRecurring) params.push('is_recurring=' + filters.isRecurring);
    if (filters.hasFollowup) params.push('has_followup=' + filters.hasFollowup);
    if (filters.difficulty) params.push('difficulty=' + encodeURIComponent(filters.difficulty));
    if (filters.estimatedHoursMin !== '') params.push('estimated_hours_min=' + encodeURIComponent(filters.estimatedHoursMin));
    if (filters.estimatedHoursMax !== '') params.push('estimated_hours_max=' + encodeURIComponent(filters.estimatedHoursMax));
    if (filters.pointsMin !== '') params.push('points_min=' + encodeURIComponent(filters.pointsMin));
    if (filters.pointsMax !== '') params.push('points_max=' + encodeURIComponent(filters.pointsMax));
    if (filters.search) params.push('search=' + encodeURIComponent(filters.search));
    if (filters.color) params.push('color=' + encodeURIComponent(filters.color));
    const dueRange = getActiveDueDateRangeBounds(filters);
    if (dueRange) {
        if (dueRange.start && filters.dateStart && String(filters.dateStart).trim()) {
            params.push('date_start=' + encodeURIComponent(String(filters.dateStart).trim()));
        }
        if (dueRange.end && filters.dateEnd && String(filters.dateEnd).trim()) {
            params.push('date_end=' + encodeURIComponent(String(filters.dateEnd).trim()));
        }
    }
    params.push('skip=' + skip);
    params.push('limit=' + limit);
    params.push('_ts=' + Date.now());
    
    if (params.length) url += '?' + params.join('&');
    return url;
}

// --- LAZY LOADING STATE ---
let remindersPage = 0;
const REMINDERS_PAGE_SIZE = 20;
let remindersLoading = false;
let remindersDone = false;
let remindersFilters = {};
let remindersList = [];
let isFilterChange = false; // Track if we're doing a filter change vs periodic update
let randomOrderIds = null; // Store the order of reminder IDs when random ordering is active

const MAX_REMINDERS = 200;

function addReminders(newReminders, isNextPage = false) {
  const listEl = document.getElementById('reminder-list') || document.getElementById('filtered-reminder-list') || document.getElementById('reminder-list-section');
  const prevScroll = listEl ? listEl.scrollTop : null;

  if (!isNextPage && !relevantRemindersChanged(remindersList, newReminders)) {
    console.log('[MAIN] No relevant changes; skipping refresh');
    return;
  }

  // For pagination: append new reminders. For first load: replace entire list.
  if (isNextPage) {
    remindersList = remindersList.concat(Array.isArray(newReminders) ? newReminders : []);
  } else {
    remindersList = Array.isArray(newReminders) ? newReminders.slice() : [];
  }

  // --- keep your existing rendering logic here ---
  // e.g., clear container and render `remindersList` into DOM

  if (listEl && prevScroll != null) listEl.scrollTop = prevScroll;
}

function resetRemindersLazyLoad() {
    remindersPage = 0;
    remindersDone = false;
    remindersList = [];
    // Don't clear the DOM here - let loadRemindersLazy handle it to preserve scroll position
    const errorDiv = document.getElementById('reminder-error');
    if (errorDiv) errorDiv.style.display = 'none';
    // Note: randomOrderIds is preserved unless filters change (handled in debouncedFilterChange)
}

async function loadRemindersLazy(nextPage = false) {
    if (remindersLoading || remindersDone) return;
    remindersLoading = true;
    const list = document.getElementById('reminder-list');
    const errorDiv = document.getElementById('reminder-error');
    const loadingDiv = document.getElementById('reminder-loading');
    
    // Save the first visible card so refreshes can restore the same viewport location.
    let savedScrollAnchor = null;
    if (!nextPage && !isFilterChange && list && list.children.length > 0) {
        savedScrollAnchor = captureVisibleReminderAnchor('#reminder-list');
        if (savedScrollAnchor) {
            savedScrollAnchor.scrollY = window.scrollY || window.pageYOffset || 0;
        }
    }
    
    if (loadingDiv) loadingDiv.style.display = 'block';
    if (!nextPage) {
        if (list) list.innerHTML = '';
        if (errorDiv) errorDiv.style.display = 'none';
    }
    
    // Get current filters
    const filters = getCurrentFilters();
    
    // Save filters for scroll loading
    remindersFilters = filters;
    
    // Build URL with filters
    const url = buildRemindersUrl(filters, remindersPage * REMINDERS_PAGE_SIZE, REMINDERS_PAGE_SIZE);
    
    try {
        const res = await fetch(url);
        if (!res.ok) throw new Error('Could not load reminders from the server.');
        let reminders = await res.json();
        // Date range, search, color, and hide-completed are applied in GET /reminders (get_reminders)
        // so pagination matches the active filters.
        
        if (reminders.length === 0 && remindersPage === 0) {
            if (list) list.innerHTML = '<div class="empty">No reminders found.</div>';
            remindersDone = true;
            if (loadingDiv) loadingDiv.style.display = 'none';
            return;
        }
        
        // Handle random order preservation
        const isRandomOrder = filters.orderByValue === 'random';
        if (isRandomOrder) {
            if (nextPage) {
                // Loading next page - maintain order of existing reminders, append new ones
                const existingIds = remindersList.map(r => r.id);
                const newReminders = reminders.filter(r => !existingIds.includes(r.id));
                // Append new reminders in the order they come from server
                // The existing reminders will maintain their order from remindersList
                if (randomOrderIds) {
                    // Update stored order to include new reminders at the end
                    randomOrderIds = randomOrderIds.concat(newReminders.map(r => r.id));
                } else {
                    // First time loading - store order
                    randomOrderIds = remindersList.map(r => r.id).concat(newReminders.map(r => r.id));
                }
            } else {
                // First page or refresh - preserve order across refreshes
                if (randomOrderIds && !isFilterChange) {
                    // We have a stored order and this is not a filter change - preserve it
                    const fetchedIds = reminders.map(r => r.id);
                    const storedIds = randomOrderIds;
                    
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
                        randomOrderIds = reminders.map(r => r.id);
                    }
                } else {
                    // First load with random order or filter change - store the new order
                    randomOrderIds = reminders.map(r => r.id);
                }
            }
        } else {
            // Not random order - clear stored order
            randomOrderIds = null;
        }
        
        if (reminders.length < REMINDERS_PAGE_SIZE) remindersDone = true;
        addReminders(reminders, nextPage);
        
        if (list) {
            list.innerHTML = remindersList.map(reminder => renderReminder(reminder)).join('');
            
            // Restore the same visible item after content is set
            if (!nextPage && !isFilterChange && savedScrollAnchor) {
                restoreVisibleReminderAnchor('#reminder-list', savedScrollAnchor);
            } else if (!nextPage && isFilterChange) {
                window.scrollTo({ top: 0, behavior: 'auto' });
            }
        }
        attachReminderCardListeners();
        remindersPage++;
        if (loadingDiv) loadingDiv.style.display = 'none';
        
        // Reset filter change flag after update
        isFilterChange = false;
        
        // Update last update time
        lastUpdateTime = new Date();
        
    } catch (err) {
        if (errorDiv) {
            errorDiv.innerHTML = `Could not load reminders. <button id='reminder-retry-btn'>Retry</button><br><span style='font-size:0.95em;'>${err.message}</span>`;
            errorDiv.style.display = 'block';
            if (loadingDiv) loadingDiv.style.display = 'none';
            document.getElementById('reminder-retry-btn').onclick = () => {
                errorDiv.style.display = 'none';
                loadRemindersLazy(nextPage);
            };
        }
    } finally {
        remindersLoading = false;
    }
}

// --- INFINITE SCROLL HANDLER ---
function onRemindersScroll() {
    const list = document.getElementById('reminder-list');
    if (!list || remindersLoading || remindersDone) return;
    const rect = list.getBoundingClientRect();
    if (rect.bottom - window.innerHeight < 300) {
        loadRemindersLazy(true);
    }
}

window.addEventListener('DOMContentLoaded', function() {
    // Settings Edit Modal event listeners
    const closeEditBtn = document.getElementById('close-settings-edit');
    if (closeEditBtn) closeEditBtn.addEventListener('click', closeSettingsEditModal);

    const cancelEditBtn = document.getElementById('settings-edit-cancel');
    if (cancelEditBtn) cancelEditBtn.addEventListener('click', closeSettingsEditModal);

    const editForm = document.getElementById('settings-edit-form');
    if (editForm) editForm.addEventListener('submit', function(e) {
        e.preventDefault();
        if (settingsEditContext && typeof settingsEditContext.onSave === 'function') {
            const value = document.getElementById('settings-edit-input').value;
            settingsEditContext.onSave(value);
        }
        closeSettingsEditModal();
    });

    // Responsive filter toggle for small screens
    const toggleBtn = document.getElementById('toggle-filters-btn');
    const filtersPanel = document.getElementById('filters-panel');
    function isSmallScreen() {
        return window.innerWidth <= 900;
    }
    function updateFilterToggleVisibility() {
        if (isSmallScreen()) {
            toggleBtn.style.display = 'block';
        } else {
            toggleBtn.style.display = 'none';
            filtersPanel.style.display = 'none';
        }
    }
    if (toggleBtn && filtersPanel) {
        toggleBtn.addEventListener('click', function() {
            if (filtersPanel.style.display === 'block') {
                filtersPanel.style.display = 'none';
                toggleBtn.textContent = 'Show Filters';
            } else {
                filtersPanel.style.display = 'block';
                toggleBtn.textContent = 'Hide Filters';
            }
        });
        // Hide panel by default on load
        filtersPanel.style.display = 'none';
        toggleBtn.textContent = 'Show Filters';
        // Update on resize
        window.addEventListener('resize', updateFilterToggleVisibility);
        updateFilterToggleVisibility();
        
        // Synchronize filter states when switching between desktop and mobile
        window.addEventListener('resize', synchronizeFilterStates);
    }

    // Display tab logic
    const themeRadios = document.querySelectorAll('input[name="theme-mode"]');
    const accentPicker = document.getElementById('accent-color-picker');
    const { theme, accent } = loadDisplaySettings();
    // Set initial values
    if (themeRadios.length) {
        themeRadios.forEach(r => { r.checked = (r.value === theme); });
    }
    if (accentPicker) accentPicker.value = accent;
    applyTheme(theme);
    applyAccentColor(accent);
    updateDisplaySettingsInfo(theme);
    // Listen for changes
    if (themeRadios.length) {
        themeRadios.forEach(radio => {
            radio.addEventListener('change', function() {
                if (this.checked) {
                    applyTheme(this.value);
                    saveDisplaySettings(this.value, accentPicker ? accentPicker.value : '#FF6F1F');
                    updateDisplaySettingsInfo(this.value);
                }
            });
        });
    }
    if (accentPicker) {
        accentPicker.addEventListener('input', function() {
            applyAccentColor(this.value);
            const selectedTheme = document.querySelector('input[name="theme-mode"]:checked');
            saveDisplaySettings(selectedTheme ? selectedTheme.value : 'auto', this.value);
        });
    }
    // Listen for system theme changes if in auto mode
    if (window.matchMedia) {
        window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function() {
            const { theme } = loadDisplaySettings();
            if (theme === 'auto') applyTheme('auto');
        });
    }
    // Tab switching for Display tab
    document.querySelectorAll('.settings-tab').forEach(tab => {
        tab.addEventListener('click', function() {
            document.querySelectorAll('.settings-tab').forEach(t => t.classList.remove('active'));
            this.classList.add('active');
            document.querySelectorAll('.settings-tab-content').forEach(content => content.style.display = 'none');
            const tabName = this.getAttribute('data-tab');
            document.getElementById('settings-' + tabName).style.display = '';
        });
    });
});

function openAddReminderModal() {
    console.log('openAddReminderModal called');
    if (window.ReminderModals && typeof window.ReminderModals.openAdd === 'function') {
        console.log('Using ReminderModals.openAdd');
        window.ReminderModals.openAdd();
    } else {
        console.log('ReminderModals not available, using fallback');
    document.getElementById('add-reminder-modal').style.display = 'flex';
    }
}

// Modal-specific functions moved to modal-logic.js

function closeAddReminderModal() {
    if (window.ReminderModals && typeof window.ReminderModals.closeEdit === 'function') window.ReminderModals.closeEdit();
}

function openSettingsModal() {
    document.getElementById('settings-modal').style.display = 'flex';
}
function closeSettingsModal() {
    document.getElementById('settings-modal').style.display = 'none';
}
function switchSettingsTab(e) {
    document.querySelectorAll('.settings-tab').forEach(tab => tab.classList.remove('active'));
    e.target.classList.add('active');
    document.querySelectorAll('.settings-tab-content').forEach(content => content.style.display = 'none');
    const tab = e.target.getAttribute('data-tab');
    document.getElementById('settings-' + tab).style.display = '';
}

// Export/Import Database Functions
async function exportDatabase() {
    const statusDiv = document.getElementById('export-import-status');
    if (statusDiv) {
        statusDiv.textContent = 'Exporting database...';
        statusDiv.style.color = '#888';
    }
    
    try {
        const response = await apiCallWithRetry(apiUrl('export'), {
            method: 'GET'
        });
        
        if (!response.ok) {
            throw new Error(`Export failed: ${response.statusText}`);
        }
        
        // Get the filename from Content-Disposition header or use default
        const contentDisposition = response.headers.get('Content-Disposition');
        let filename = 'keepup_backup.json';
        if (contentDisposition) {
            const filenameMatch = contentDisposition.match(/filename="?(.+)"?/);
            if (filenameMatch) {
                filename = filenameMatch[1];
            }
        }
        
        // Download the file
        const blob = await response.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);
        
        if (statusDiv) {
            statusDiv.textContent = '✓ Database exported successfully!';
            statusDiv.style.color = '#4caf50';
        }
        
        // Clear status after 5 seconds
        setTimeout(() => {
            if (statusDiv) {
                statusDiv.textContent = '';
            }
        }, 5000);
    } catch (error) {
        console.error('Export error:', error);
        if (statusDiv) {
            statusDiv.textContent = `✗ Export failed: ${error.message}`;
            statusDiv.style.color = '#ff4d4f';
        }
    }
}

async function importDatabase(event) {
    const file = event.target.files[0];
    if (!file) {
        return;
    }
    
    const statusDiv = document.getElementById('export-import-status');
    const modeSelect = document.getElementById('import-mode-select');
    const mode = modeSelect ? modeSelect.value : 'merge';
    if (!['replace', 'append', 'merge'].includes(mode)) {
        if (statusDiv) {
            statusDiv.textContent = '✗ Select a valid import mode.';
            statusDiv.style.color = '#ff4d4f';
        }
        event.target.value = '';
        return;
    }
    if (mode === 'replace' && !confirm(
        'Replace will permanently remove all current reminders, tags, people, history, settings, and templates before restoring the backup. Continue?'
    )) {
        event.target.value = '';
        return;
    }
    
    if (statusDiv) {
        statusDiv.textContent = 'Reading backup file...';
        statusDiv.style.color = '#888';
    }
    
    try {
        // Read file as text
        const fileText = await file.text();
        const backupData = JSON.parse(fileText);
        
        if (!backupData.version || !backupData.reminders || !backupData.tags || !backupData.people) {
            throw new Error('Invalid backup file format');
        }
        
        if (statusDiv) {
            statusDiv.textContent = 'Importing database...';
            statusDiv.style.color = '#888';
        }
        
        // Send to import endpoint
        const response = await apiCallWithRetry(apiUrl(`import?mode=${encodeURIComponent(mode)}`), {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: fileText
        });
        
        if (!response.ok) {
            const errorData = await response.json().catch(() => ({ detail: response.statusText }));
            throw new Error(errorData.detail || `Import failed: ${response.statusText}`);
        }
        
        const result = await response.json();
        const summary = result.summary || {};
        
        // Build success message
        let message = '✓ Import completed successfully!\n\n';
        message += `Imported:\n`;
        message += `  • ${summary.reminders || 0} reminders\n`;
        message += `  • ${summary.tags || 0} tags\n`;
        message += `  • ${summary.people || 0} people\n`;
        message += `  • ${summary.settings || 0} settings\n`;
        if (summary.completions > 0) {
            message += `  • ${summary.completions} completion records\n`;
        }
        if (summary.subtasks > 0) {
            message += `  • ${summary.subtasks} subtasks\n`;
        }
        if (summary.errors && summary.errors.length > 0) {
            message += `\n⚠ ${summary.errors.length} error(s) occurred during import.`;
            console.warn('Import errors:', summary.errors);
        }
        
        alert(message);
        
        if (statusDiv) {
            statusDiv.textContent = '✓ Import completed successfully!';
            statusDiv.style.color = '#4caf50';
        }
        
        // Reload the page to show imported data
        setTimeout(() => {
            window.location.reload();
        }, 2000);
        
    } catch (error) {
        console.error('Import error:', error);
        if (statusDiv) {
            statusDiv.textContent = `✗ Import failed: ${error.message}`;
            statusDiv.style.color = '#ff4d4f';
        }
        alert(`Import failed: ${error.message}`);
    } finally {
        // Reset file input
        event.target.value = '';
    }
}

// Helper: Build API URLs relative to BASE_URL for Ingress compatibility
function apiUrl(path) {
    if (path.startsWith('/')) path = path.slice(1);
    
    // Handle Home Assistant ingress paths properly
    let baseUrl = window.BASE_URL || '';
    
    // If we're running through ingress, we need to use the ingress path
    // The BASE_URL should be something like "/local_keepup_reminder/ingress"
    // But API calls should go to the root of the addon, not the ingress path
    if (baseUrl && baseUrl.includes('/ingress')) {
        // Remove the /ingress part for API calls
        baseUrl = baseUrl.replace('/ingress', '');
    }
    
    const url = baseUrl + '/' + path;
    return url;
}

function buildFilterSelectionPanel(container, entityKind, noneId, items, pluralLabel) {
    const noneLabel = entityKind === 'tag' ? 'No tags' : 'No people';
    const selectId = (kind) => `${container.id}-${kind}-match`;
    const optionsMarkup = (kind) => items.map(item =>
        `<label class="checkbox-label"><input type="checkbox" class="filter-${kind}-option" value="${item.id}"> ${escapeHtml(item.name)}</label>`
    ).join('');
    container.innerHTML = `
        <div class="filter-selection-block">
            <strong>Include</strong>
            <label class="filter-match-label">Match
                <select id="${selectId('include')}" data-filter-match="${entityKind}_include">
                    <option value="any">At least one</option><option value="all">All selected</option>
                </select>
            </label>
            <div class="filter-bulk-actions"><button type="button" data-filter-select="include">Select all ${pluralLabel}</button><button type="button" data-filter-clear="include">Clear</button></div>
            <div class="filter-option-list">${optionsMarkup('include')}</div>
            <label class="filter-none-option"><input type="checkbox" id="${noneId}"> <b>${noneLabel}</b></label>
        </div>
        <div class="filter-selection-block">
            <strong>Exclude</strong>
            <label class="filter-match-label">Match
                <select id="${selectId('exclude')}" data-filter-match="${entityKind}_exclude">
                    <option value="any">At least one</option><option value="all">All selected</option>
                </select>
            </label>
            <div class="filter-bulk-actions"><button type="button" data-filter-select="exclude">Select all ${pluralLabel}</button><button type="button" data-filter-clear="exclude">Clear</button></div>
            <div class="filter-option-list">${optionsMarkup('exclude')}</div>
        </div>`;
    container.querySelectorAll('[data-filter-select], [data-filter-clear]').forEach(button => {
        button.addEventListener('click', () => {
            const group = button.closest('.filter-selection-block');
            const selector = `.filter-${button.dataset.filterSelect || button.dataset.filterClear}-option`;
            group.querySelectorAll(selector).forEach(checkbox => {
                checkbox.checked = Boolean(button.dataset.filterSelect);
            });
            if (button.dataset.filterSelect || button.dataset.filterClear === 'include') {
                const none = container.querySelector(`#${CSS.escape(noneId)}`);
                if (none) none.checked = false;
            }
            debouncedFilterChange();
        });
    });
    container.querySelectorAll('[data-filter-match]').forEach(select => {
        select.addEventListener('change', debouncedFilterChange);
    });
}

// --- Replace sidebar tag and people <select> logic with checkboxes ---
async function loadTags(selectId = 'filter-tags') {
    const isCheckboxGroup = selectId === 'reminder-tags-checkboxes' || selectId === 'filter-tags-checkboxes' || selectId === 'filter-tags-checkboxes-mobile';
    const container = document.getElementById(selectId);
    if (!container) return;
    container.innerHTML = '';
    try {
        const res = await fetch(apiUrl('tags'));
        if (!res.ok) throw new Error('Failed to fetch tags');
        const tags = await res.json();
        if (selectId === 'filter-tags-checkboxes' || selectId === 'filter-tags-checkboxes-mobile') {
            const suffix = selectId.endsWith('-mobile') ? '-mobile' : '';
            buildFilterSelectionPanel(container, 'tag', `filter-no-tags${suffix}`, tags, 'tags');
        } else if (isCheckboxGroup) {
            tags.forEach(tag => {
                const id = `${selectId}-checkbox-${tag.id}`;
                const label = document.createElement('label');
                label.className = 'checkbox-label';
                label.innerHTML = `<input type="checkbox" value="${tag.id}" id="${id}"> ${escapeHtml(tag.name)}`;
                container.appendChild(label);
            });
        } else {
            tags.forEach(tag => {
                const opt = document.createElement('option');
                opt.value = tag.id;
                opt.textContent = tag.name;
                container.appendChild(opt);
            });
        }
    } catch (err) {
        container.innerHTML = isCheckboxGroup ? '<div class="error">Error loading tags</div>' : '<option disabled>Error loading tags</option>';
    }
}

async function loadPeople(selectId = 'filter-people') {
    const isCheckboxGroup = selectId === 'reminder-people-checkboxes' || selectId === 'filter-people-checkboxes' || selectId === 'filter-people-checkboxes-mobile';
    const container = document.getElementById(selectId);
    if (!container) return;
    container.innerHTML = '';
    try {
        const res = await fetch(apiUrl('people'));
        if (!res.ok) throw new Error('Failed to fetch people');
        const people = await res.json();
        if (selectId === 'filter-people-checkboxes' || selectId === 'filter-people-checkboxes-mobile') {
            const suffix = selectId.endsWith('-mobile') ? '-mobile' : '';
            buildFilterSelectionPanel(container, 'person', `filter-no-people${suffix}`, people, 'people');
        } else if (isCheckboxGroup) {
            people.forEach(person => {
                const id = `${selectId}-checkbox-${person.id}`;
                const label = document.createElement('label');
                label.className = 'checkbox-label';
                label.innerHTML = `<input type="checkbox" value="${person.id}" id="${id}"> ${escapeHtml(person.name)}`;
                container.appendChild(label);
            });
        } else {
            people.forEach(person => {
                const opt = document.createElement('option');
                opt.value = person.id;
                opt.textContent = person.name;
                container.appendChild(opt);
            });
        }
    } catch (err) {
        container.innerHTML = isCheckboxGroup ? '<div class="error">Error loading people</div>' : '<option disabled>Error loading people</option>';
    }
}

const FILTER_NONE_CHECKBOX_IDS = new Set([
    'filter-no-tags', 'filter-no-tags-mobile', 'filter-no-people', 'filter-no-people-mobile'
]);

function getCheckedValues(container) {
    return Array.from(container.querySelectorAll('input[type="checkbox"]:checked'))
        .filter(cb => !FILTER_NONE_CHECKBOX_IDS.has(cb.id))
        .map(cb => Number(cb.value))
        .filter(n => Number.isFinite(n));
}

// --- Update sidebar filter logic to use checkboxes ---
function clearFilters() {
    // Sidebar tag/people checkboxes
    const filterTagsCheckboxes = document.getElementById('filter-tags-checkboxes');
    const filterPeopleCheckboxes = document.getElementById('filter-people-checkboxes');
    const filterPriority = document.getElementById('filter-priority');
    const filterColor = document.getElementById('filter-color');
    const filterDateStart = document.getElementById('filter-date-start');
    const filterDateEnd = document.getElementById('filter-date-end');
    const searchBox = document.getElementById('search-box');
    const orderBy = document.getElementById('order-by');
    const orderByMobile = document.getElementById('order-by-mobile');
    const hideCompletedCheckbox = document.getElementById('hide-completed-checkbox');
    const noDueDateDesktop = document.getElementById('filter-no-due-date');
    
    // Clear relative date filters
    const relativeDateStartValue = document.getElementById('relative-date-start-value');
    const relativeDateStartUnit = document.getElementById('relative-date-start-unit');
    const relativeDateEndValue = document.getElementById('relative-date-end-value');
    const relativeDateEndUnit = document.getElementById('relative-date-end-unit');
    if (relativeDateStartValue) relativeDateStartValue.value = '';
    if (relativeDateStartUnit) relativeDateStartUnit.value = '';
    if (relativeDateEndValue) relativeDateEndValue.value = '';
    if (relativeDateEndUnit) relativeDateEndUnit.value = '';
    
    // Clear mobile relative date filters
    const relativeDateStartValueMobile = document.getElementById('relative-date-start-value-mobile');
    const relativeDateStartUnitMobile = document.getElementById('relative-date-start-unit-mobile');
    const relativeDateEndValueMobile = document.getElementById('relative-date-end-value-mobile');
    const relativeDateEndUnitMobile = document.getElementById('relative-date-end-unit-mobile');
    if (relativeDateStartValueMobile) relativeDateStartValueMobile.value = '';
    if (relativeDateStartUnitMobile) relativeDateStartUnitMobile.value = '';
    if (relativeDateEndValueMobile) relativeDateEndValueMobile.value = '';
    if (relativeDateEndUnitMobile) relativeDateEndUnitMobile.value = '';
    
    // Clear new date/time fields
    const filterDateStartInput = document.getElementById('quick-add-date-filter-start');
    const filterTimeStartInput = document.getElementById('quick-add-time-filter-start');
    const filterDateEndInput = document.getElementById('quick-add-date-filter-end');
    const filterTimeEndInput = document.getElementById('quick-add-time-filter-end');
    const filterDateStartInputMobile = document.getElementById('quick-add-date-filter-start-mobile');
    const filterTimeStartInputMobile = document.getElementById('quick-add-time-filter-start-mobile');
    const filterDateEndInputMobile = document.getElementById('quick-add-date-filter-end-mobile');
    const filterTimeEndInputMobile = document.getElementById('quick-add-time-filter-end-mobile');
    
    if (filterTagsCheckboxes) {
        Array.from(filterTagsCheckboxes.querySelectorAll('input[type="checkbox"]')).forEach(cb => cb.checked = false);
    }
    if (filterPeopleCheckboxes) {
        Array.from(filterPeopleCheckboxes.querySelectorAll('input[type="checkbox"]')).forEach(cb => cb.checked = false);
    }
    document.querySelectorAll('[data-filter-match]').forEach(select => { select.value = 'any'; });
    if (filterPriority) filterPriority.value = '';
    if (filterColor) {
        filterColor.value = '#000000';
        filterColor.dataset.colorFilter = 'inactive';
    }
    if (filterDateStart) filterDateStart.value = '';
    if (filterDateEnd) filterDateEnd.value = '';
    if (searchBox) searchBox.value = '';
    if (orderBy) orderBy.value = 'due_soonest';
    if (orderByMobile) orderByMobile.value = 'due_soonest';
    if (hideCompletedCheckbox) hideCompletedCheckbox.checked = true;
    if (noDueDateDesktop) noDueDateDesktop.checked = false;
    
    // Clear new date/time fields
    if (filterDateStartInput) filterDateStartInput.value = '';
    if (filterTimeStartInput) filterTimeStartInput.value = '';
    if (filterDateEndInput) filterDateEndInput.value = '';
    if (filterTimeEndInput) filterTimeEndInput.value = '';
    if (filterDateStartInputMobile) filterDateStartInputMobile.value = '';
    if (filterTimeStartInputMobile) filterTimeStartInputMobile.value = '';
    if (filterDateEndInputMobile) filterDateEndInputMobile.value = '';
    if (filterTimeEndInputMobile) filterTimeEndInputMobile.value = '';
    
    // Clear datetime button text and appearance for filter fields
    const filterStartBtn = document.getElementById('date-time-btn-filter-start');
    const filterEndBtn = document.getElementById('date-time-btn-filter-end');
    const filterStartBtnMobile = document.getElementById('date-time-btn-filter-start-mobile');
    const filterEndBtnMobile = document.getElementById('date-time-btn-filter-end-mobile');
    
    if (filterStartBtn) {
        filterStartBtn.style.background = 'var(--panel-bg)';
        filterStartBtn.style.color = 'var(--panel-fg)';
        filterStartBtn.textContent = '📅';
    }
    if (filterEndBtn) {
        filterEndBtn.style.background = 'var(--panel-bg)';
        filterEndBtn.style.color = 'var(--panel-fg)';
        filterEndBtn.textContent = '📅';
    }
    if (filterStartBtnMobile) {
        filterStartBtnMobile.style.background = 'var(--panel-bg)';
        filterStartBtnMobile.style.color = 'var(--panel-fg)';
        filterStartBtnMobile.textContent = '📅';
    }
    if (filterEndBtnMobile) {
        filterEndBtnMobile.style.background = 'var(--panel-bg)';
        filterEndBtnMobile.style.color = 'var(--panel-fg)';
        filterEndBtnMobile.textContent = '📅';
    }
    
    // Clear mobile filter elements
    const mobileDateStart = document.getElementById('filter-date-start-mobile');
    const mobileDateEnd = document.getElementById('filter-date-end-mobile');
    if (mobileDateStart) mobileDateStart.value = '';
    if (mobileDateEnd) mobileDateEnd.value = '';
    
    // Clear mobile filter form elements
    const searchBoxMobile = document.getElementById('search-box-mobile');
    const filterPriorityMobile = document.getElementById('filter-priority-mobile');
    const filterColorMobile = document.getElementById('filter-color-mobile');
    const hideCompletedCheckboxMobile = document.getElementById('hide-completed-checkbox-mobile');
    const noDueDateElementMobile = document.getElementById('filter-no-due-date-mobile');
    const noTagsElementMobile = document.getElementById('filter-no-tags-mobile');
    const noPeopleElementMobile = document.getElementById('filter-no-people-mobile');
    
    if (searchBoxMobile) searchBoxMobile.value = '';
    if (filterPriorityMobile) filterPriorityMobile.value = '';
    if (filterColorMobile) {
        filterColorMobile.value = '#000000';
        filterColorMobile.dataset.colorFilter = 'inactive';
    }
    if (hideCompletedCheckboxMobile) hideCompletedCheckboxMobile.checked = true;
    if (noDueDateElementMobile) noDueDateElementMobile.checked = false;
    if (noTagsElementMobile) noTagsElementMobile.checked = false;
    if (noPeopleElementMobile) noPeopleElementMobile.checked = false;
    
    // Clear mobile tag/people checkboxes
    const filterTagsCheckboxesMobile = document.getElementById('filter-tags-checkboxes-mobile');
    const filterPeopleCheckboxesMobile = document.getElementById('filter-people-checkboxes-mobile');
    if (filterTagsCheckboxesMobile) {
        filterTagsCheckboxesMobile.querySelectorAll('input[type="checkbox"]').forEach(cb => { cb.checked = false; });
    }
    if (filterPeopleCheckboxesMobile) {
        filterPeopleCheckboxesMobile.querySelectorAll('input[type="checkbox"]').forEach(cb => { cb.checked = false; });
    }
    
    // Clear selected states from quick buttons
    document.querySelectorAll('.quick-date-btn, .quick-time-btn').forEach(btn => {
        btn.classList.remove('selected');
    });
    document.querySelectorAll('.enhanced-filter-control').forEach(control => {
        if (control.type === 'checkbox') control.checked = false;
        else if (control.id === 'filter-status' || control.id === 'filter-status-mobile') control.value = 'open';
        else control.value = '';
    });
    
    randomOrderIds = null;
    isFilterChange = true;
    loadReminders();
}

// Legacy loadReminders function - now replaced by loadRemindersLazy
// This function is kept for backward compatibility but should not be used
async function loadReminders() {
    resetRemindersLazyLoad();
    loadRemindersLazy();
}

// --- Date/Time Helpers ---
function toDatetimeLocalValue(utcIsoString) {
    if (!utcIsoString) return '';
    const utcDate = new Date(utcIsoString);
    // Get local time in YYYY-MM-DDTHH:MM format
    const year = utcDate.getFullYear();
    const month = String(utcDate.getMonth() + 1).padStart(2, '0');
    const day = String(utcDate.getDate()).padStart(2, '0');
    const hour = String(utcDate.getHours()).padStart(2, '0');
    const min = String(utcDate.getMinutes()).padStart(2, '0');
    return `${year}-${month}-${day}T${hour}:${min}`;
}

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

function isOverdue(utcIsoString) {
    if (!utcIsoString) return false;
    const due = new Date(utcIsoString);
    const now = new Date();
    return due < now;
}

function isDueSoon(utcIsoString, hours = 24) {
    if (!utcIsoString) return false;
    const due = new Date(utcIsoString);
    const now = new Date();
    const soonMs = hours * 60 * 60 * 1000;
    return due > now && (due - now) < soonMs;
}

function safeColor(value, fallback = '#232526') {
    const candidate = typeof value === 'string' ? value.trim() : '';
    const hexColor = /^#(?:[0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;
    if (hexColor.test(candidate)) return candidate;
    // Preserve safe legacy CSS colors, while rejecting values that can escape
    // the HTML style attribute or inject additional CSS declarations.
    if (candidate && candidate.length <= 64 && typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && CSS.supports('color', candidate)) {
        return candidate;
    }
    return hexColor.test(fallback) ? fallback : '#232526';
}

function renderReminder(reminder) {
    const color = safeColor(reminder.color, '#232526');
    const completed = reminder.completed;
    // Highlight high priority and due soon
    let extraClass = '';
    let borderClass = '';
    if (reminder.priority === 'high') extraClass += ' high-priority';
    if (!reminder.completed && reminder.due_date) {
        const due = new Date(reminder.due_date);
        const now = new Date();
        const soonMs = 1000 * 60 * 60 * 2; // 2 days
        const within3h = due > now && (due - now) < 1000 * 60 * 60 * 3; // 3 hours
        if (due > now && due - now < soonMs) extraClass += ' due-soon';
        if (due < now) extraClass += ' overdue';
        // Border color logic - red for within 3 hours (thinner), red for overdue (thicker)
        if (within3h) borderClass = ' due-soon-border';
        if (due < now) borderClass = ' overdue-border';
    }
    // Generate tag flags (use tag.color if set)
    const tagFlags = (reminder.tags || []).map(tag => {
        const tagColor = safeColor(tag.color, stringToColor(tag.name + tag.id));
        return `<span class="reminder-flag tag-flag" style="background:${tagColor};border:1.5px solid ${tagColor};" title="Tag: ${escapeHtml(tag.name)}">🏷️ ${escapeHtml(tag.name)}</span>`;
    }).join(' ');
    // Generate people flags (use person.color if set)
    const peopleFlags = (reminder.people || []).map(person => {
        const personColor = safeColor(person.color, stringToColor(person.name + person.id + 'person'));
        return `<span class="reminder-flag person-flag" style="background:${personColor};border:2px solid ${personColor};" title="Person: ${escapeHtml(person.name)}">👤 ${escapeHtml(person.name)}</span>`;
    }).join(' ');
    // Format due date using timezone-aware helper
    const dueDateStr = formatDateTimeForDisplay(reminder.due_date);
    return `
        <div class="reminder-card${completed ? ' completed' : ''}${extraClass}${borderClass}" style="background: linear-gradient(90deg, ${color} 0 8px, #232526 8px 100%);" data-id="${reminder.id}">
            <input type="checkbox" class="reminder-complete-checkbox" data-id="${reminder.id}" data-due-date="${reminder.due_date || ''}" ${completed ? 'checked' : ''} title="Mark as complete">
            <div class="reminder-title">${escapeHtml(reminder.title)}</div>
            <div class="reminder-flags-row">${tagFlags} ${peopleFlags}</div>
            <div class="reminder-meta">
                <span class="reminder-date">${dueDateStr}</span>
                <span class="reminder-priority">${reminder.priority ? reminder.priority.charAt(0).toUpperCase() + reminder.priority.slice(1) : ''}</span>
            </div>
            <div class="reminder-desc">${escapeHtml(reminder.description || '')}</div>
        </div>
    `;
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// Add this helper at the top (after other functions or imports)
function getBrowserTimezone() {
    try {
        return Intl.DateTimeFormat().resolvedOptions().timeZone;
    } catch (e) {
        return null;
    }
}

// Modal submit handler moved to modal-logic.js

// Modal edit function moved to modal-logic.js
function setCheckedValues(container, values) {
    Array.from(container.querySelectorAll('input[type="checkbox"]')).forEach(cb => {
        cb.checked = values.includes(Number(cb.value));
    });
}

// --- TAGS (was LABELS) ---
async function loadTagsSettings() {
    const list = document.getElementById('tags-list');
    if (!list) return; // Skip if element doesn't exist (e.g., on filtered page)
    list.innerHTML = '<div class="loading">Loading tags...</div>';
    try {
        const res = await fetch(apiUrl('tags'));
        if (!res.ok) throw new Error('Failed to fetch tags');
        const tags = await res.json();
        if (tags.length === 0) {
            list.innerHTML = '<div class="empty">No tags yet.</div>';
            return;
        }
        list.innerHTML = tags.map(tag => renderTagItem(tag)).join('');
        document.querySelectorAll('.edit-tag-btn').forEach(btn => btn.addEventListener('click', editTagPrompt));
        document.querySelectorAll('.delete-tag-btn').forEach(btn => btn.addEventListener('click', deleteTag));
        document.querySelectorAll('.edit-aliases-btn').forEach(btn => btn.addEventListener('click', editTagAliasesPrompt));
        // Color input listeners
        document.querySelectorAll('.tag-color-input').forEach(input => {
            input.addEventListener('input', async (e) => {
                const id = e.target.getAttribute('data-id');
                const color = e.target.value;
                await fetch(apiUrl('tags/' + id), {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: tags.find(t => t.id == id).name, color })
                });
                loadTagsSettings();
                loadTags('reminder-tags-checkboxes');
                loadReminders();
            });
        });
    } catch (err) {
        list.innerHTML = `<div class="error">${err.message}</div>`;
    }
}
function renderTagItem(tag) {
    const color = tag.color || stringToColor(tag.name + tag.id);
    const aliases = tag.aliases && tag.aliases.length
        ? `<span class="tag-aliases-cell">Aliases: ${tag.aliases.map(a => escapeHtml(a.name)).join(', ')}</span>`
        : `<span class="tag-aliases-cell"></span>`;
    return `<div class="tag-item">
        <span>${escapeHtml(tag.name)}</span>
        <input type="color" class="color-input tag-color-input" value="${color}" data-id="${tag.id}" title="Change tag color">
        ${aliases}
        <span class="tag-actions">
            <button class="edit-tag-btn" data-id="${tag.id}">Edit</button>
            <button class="edit-aliases-btn" data-id="${tag.id}" data-aliases="${tag.aliases ? tag.aliases.map(a => escapeHtml(a.name)).join(',') : ''}">Edit Aliases</button>
            <button class="delete-tag-btn" data-id="${tag.id}">Delete</button>
        </span>
    </div>`;
}
async function submitAddTagForm(e) {
    e.preventDefault();
    const name = document.getElementById('new-tag-name').value.trim();
    if (!name) return;
    try {
        const res = await fetch(apiUrl('tags'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name })
        });
        if (!res.ok) throw new Error('Failed to add tag');
        document.getElementById('add-tag-form').reset();
        loadTagsSettings();
        loadTags('reminder-tags-checkboxes');
        loadTags('reminder-tags');
    } catch (err) {
        alert('Error: ' + err.message);
    }
}
async function deleteTag(e) {
    const id = e.target.getAttribute('data-id');
    if (!confirm('Delete this tag?')) return;
    try {
        const res = await fetch(apiUrl('tags/' + id), { method: 'DELETE' });
        if (!res.ok) throw new Error('Failed to delete tag');
        loadTagsSettings();
        loadTags('reminder-tags-checkboxes');
        loadTags('reminder-tags');
    } catch (err) {
        alert('Error: ' + err.message);
    }
}
// --- Edit tag aliases ---
function editTagPrompt(e) {
    const id = e.target.getAttribute('data-id');
    const currentName = e.target.parentElement.parentElement.querySelector('span').textContent;
    openSettingsEditModal({
        title: 'Edit Tag',
        label: 'Tag Name',
        value: currentName,
        onSave: (name) => {
            if (name && name.trim()) updateTag(id, name.trim());
        }
    });
}
async function updateTag(id, name) {
    try {
        const currentRes = await fetch(apiUrl('tags/' + id));
        if (!currentRes.ok) throw new Error('Failed to load current tag');
        const current = await currentRes.json();
        const res = await fetch(apiUrl('tags/' + id), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name, color: current.color })
        });
        if (!res.ok) throw new Error('Failed to update tag');
        loadTagsSettings();
        loadTags('reminder-tags-checkboxes');
        loadTags('reminder-tags');
    } catch (err) {
        alert('Error: ' + err.message);
    }
}
// --- Edit Tag Aliases ---
function editTagAliasesPrompt(e) {
    const id = e.target.getAttribute('data-id');
    const currentAliases = e.target.getAttribute('data-aliases') || '';
    openSettingsEditModal({
        title: 'Edit Tag Aliases',
        label: 'Aliases (comma-separated)',
        value: currentAliases,
        help: 'Enter one or more aliases, separated by commas.',
        onSave: (aliasInput) => {
            const aliases = aliasInput.split(',').map(a => a.trim()).filter(a => a);
            updateTagAliases(id, aliases);
        }
    });
}
async function updateTagAliases(id, aliases) {
    try {
        const res = await fetch(apiUrl('tags/' + id + '/aliases'), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ aliases })
        });
        if (!res.ok) throw new Error('Failed to update aliases');
        loadTagsSettings();
        loadTags('reminder-tags-checkboxes');
        loadTags('reminder-tags');
    } catch (err) {
        alert('Error: ' + err.message);
    }
}
// --- SETTINGS: PEOPLE MANAGEMENT ---
async function loadPeopleSettings() {
    const list = document.getElementById('people-list');
    if (!list) return; // Skip if element doesn't exist (e.g., on filtered page)
    list.innerHTML = '<div class="loading">Loading people...</div>';
    try {
        const res = await fetch(apiUrl('people'));
        if (!res.ok) throw new Error('Failed to fetch people');
        const people = await res.json();
        if (people.length === 0) {
            list.innerHTML = '<div class="empty">No people yet.</div>';
            return;
        }
        list.innerHTML = people.map(person => renderPersonItem(person)).join('');
        document.querySelectorAll('.edit-person-btn').forEach(btn => btn.addEventListener('click', editPersonPrompt));
        document.querySelectorAll('.delete-person-btn').forEach(btn => btn.addEventListener('click', deletePerson));
        document.querySelectorAll('.person-score-history-btn').forEach(btn => btn.addEventListener('click', togglePersonScoreHistory));
        // Color input listeners
        document.querySelectorAll('.person-color-input').forEach(input => {
            input.addEventListener('input', async (e) => {
                const id = e.target.getAttribute('data-id');
                const color = e.target.value;
                await fetch(apiUrl('people/' + id), {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        name: people.find(p => p.id == id).name,
                        color,
                        score: people.find(p => p.id == id).score
                    })
                });
                loadPeopleSettings();
                loadPeople('reminder-people-checkboxes');
                loadReminders();
            });
        });
    } catch (err) {
        list.innerHTML = `<div class="error">${err.message}</div>`;
    }
}
function renderPersonItem(person) {
    const color = person.color || stringToColor(person.name + person.id + 'person');
    const score = Number.isFinite(Number(person.score)) ? Number(person.score) : 0;
    const aliases = person.aliases && person.aliases.length
        ? `<span class="person-aliases-cell">Aliases: ${person.aliases.map(a => escapeHtml(a.name)).join(', ')}</span>`
        : `<span class="person-aliases-cell"></span>`;
    return `<div class="person-item">
        <span>${escapeHtml(person.name)}</span>
        <span class="person-score">Score: ${score}</span>
        <input type="color" class="color-input person-color-input" value="${color}" data-id="${person.id}" title="Change person color">
        ${aliases}
        <span class="person-actions">
            <button class="person-score-history-btn" data-id="${person.id}">History</button>
            <button class="edit-person-btn" data-id="${person.id}">Edit</button>
            <button class="edit-person-aliases-btn" data-id="${person.id}" data-aliases="${person.aliases ? person.aliases.map(a => escapeHtml(a.name)).join(',') : ''}">Edit Aliases</button>
            <button class="delete-person-btn" data-id="${person.id}">Delete</button>
        </span>
    </div>
    <div class="person-score-history-panel" data-person-id="${person.id}" style="display:none;"></div>`;
}
async function togglePersonScoreHistory(event) {
    const button = event.currentTarget;
    const personId = button.getAttribute('data-id');
    const row = button.closest('.person-item');
    const panel = row && row.nextElementSibling;
    if (!panel || !panel.classList.contains('person-score-history-panel')) return;
    if (panel.style.display !== 'none') {
        panel.style.display = 'none';
        button.textContent = 'History';
        return;
    }
    panel.style.display = 'block';
    button.textContent = 'Hide History';
    if (panel.dataset.loaded === 'true') return;
    panel.innerHTML = '<div class="loading">Loading score history...</div>';
    try {
        const response = await fetch(apiUrl(`people/${personId}/score-history`));
        if (!response.ok) throw new Error('Failed to load score history');
        const entries = await response.json();
        panel.dataset.loaded = 'true';
        if (!entries.length) {
            panel.innerHTML = '<div class="empty">No completed reminders recorded for this person yet.</div>';
            return;
        }
        panel.innerHTML = `<div class="person-score-history-title">Completed reminders</div>${entries.map(entry => {
            const completedAt = new Date(entry.completed_at);
            const dateLabel = Number.isNaN(completedAt.getTime()) ? '' : completedAt.toLocaleString();
            return `<div class="person-score-history-entry">
                <span class="person-score-history-reminder">${escapeHtml(entry.reminder_title)}</span>
                <span class="person-score-history-date">${escapeHtml(dateLabel)}</span>
                <span class="person-score-history-points">+${Number(entry.points_earned) || 0} pts</span>
            </div>`;
        }).join('')}`;
    } catch (error) {
        panel.innerHTML = `<div class="error">${escapeHtml(error.message)}</div>`;
    }
}
async function submitAddPersonForm(e) {
    e.preventDefault();
    const name = document.getElementById('new-person-name').value.trim();
    if (!name) return;
    try {
        const res = await fetch(apiUrl('people'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name })
        });
        if (!res.ok) throw new Error('Failed to add person');
        document.getElementById('add-person-form').reset();
        loadPeopleSettings();
        loadPeople('reminder-people-checkboxes');
        loadPeople('reminder-people');
    } catch (err) {
        alert('Error: ' + err.message);
    }
}
async function deletePerson(e) {
    const id = e.target.getAttribute('data-id');
    if (!confirm('Delete this person?')) return;
    try {
        const res = await fetch(apiUrl('people/' + id), { method: 'DELETE' });
        if (!res.ok) throw new Error('Failed to delete person');
        loadPeopleSettings();
        loadPeople('reminder-people-checkboxes');
        loadPeople('reminder-people');
    } catch (err) {
        alert('Error: ' + err.message);
    }
}
function editPersonPrompt(e) {
    const id = e.target.getAttribute('data-id');
    const currentName = e.target.parentElement.parentElement.querySelector('span').textContent;
    openSettingsEditModal({
        title: 'Edit Person',
        label: 'Name',
        value: currentName,
        help: 'Enter the new name for this person',
        onSave: (input) => {
            if (input) updatePerson(id, input.trim());
        }
    });
}
async function updatePerson(id, name) {
    try {
        const currentRes = await fetch(apiUrl('people/' + id));
        if (!currentRes.ok) throw new Error('Failed to load current person');
        const current = await currentRes.json();
        const res = await fetch(apiUrl('people/' + id), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name,
                color: current.color,
                score: current.score
            })
        });
        if (!res.ok) throw new Error('Failed to update person');
        loadPeopleSettings();
        loadPeople('reminder-people-checkboxes');
        loadPeople('reminder-people');
    } catch (err) {
        alert('Error: ' + err.message);
    }
}

function editPersonAliasesPrompt(e) {
    const id = e.target.getAttribute('data-id');
    const personItem = e.target.parentElement.parentElement;
    const aliasesMatch = personItem.querySelector('.person-aliases-cell');
    const currentAliases = aliasesMatch
        ? aliasesMatch.textContent.replace(/^Aliases:\s*/, '').trim()
        : '';
    openSettingsEditModal({
        title: 'Edit Person Aliases',
        label: 'Aliases (comma separated)',
        value: currentAliases,
        help: 'Enter alternative names for this person, separated by commas',
        onSave: (input) => {
            const aliases = input.split(',').map(s => s.trim()).filter(s => s);
            updatePersonAliases(id, aliases);
        }
    });
}

async function updatePersonAliases(id, aliases) {
    try {
        const res = await fetch(apiUrl('people/' + id + '/aliases'), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ aliases })
        });
        if (!res.ok) throw new Error('Failed to update person aliases');
        loadPeopleSettings();
        loadPeople('reminder-people-checkboxes');
        loadPeople('reminder-people');
    } catch (err) {
        alert('Error: ' + err.message);
    }
}

// Attach event listeners for completion and editing
function attachReminderCardListeners() {
    document.querySelectorAll('.reminder-complete-checkbox').forEach(cb => {
        cb.addEventListener('change', function(e) {
            const checkbox = e.target;
            const id = checkbox.getAttribute('data-id');
            const completed = checkbox.checked;
            const expectedDueDate = completed ? checkbox.getAttribute('data-due-date') : '';
            const occurrenceQuery = expectedDueDate
                ? '?expected_due_date=' + encodeURIComponent(expectedDueDate)
                : '';

            if (completed) {
                checkbox.checked = false;
                if (!window.ReminderModals || typeof window.ReminderModals.openCompletion !== 'function') {
                    alert('The completion dialog is unavailable. The reminder was not completed.');
                    return;
                }
                const parentTitle = checkbox.closest('.reminder-card')?.querySelector('.reminder-title')?.textContent || '';
                window.ReminderModals.openCompletion(id, parentTitle, async function(completedById, selectedSubtaskIds, hasSubtasks) {
                    const personQuery = 'completed_by_id=' + encodeURIComponent(completedById);
                    const separator = occurrenceQuery ? '&' : '?';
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
                    loadReminders();
                }, function() {
                    checkbox.checked = false;
                });
                return;
            }

            fetch(apiUrl('reminders/' + id + '/complete'), {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(false)
            }).then(response => {
                if (!response.ok) throw new Error('Could not undo reminder completion.');
                return loadReminders();
            }).catch(error => {
                checkbox.checked = true;
                alert(error.message);
            });
        });
    });
    document.querySelectorAll('.reminder-card').forEach(card => {
        card.addEventListener('click', function(e) {
            // Prevent opening edit modal when clicking the checkbox
            if (e.target.classList.contains('reminder-complete-checkbox')) return;
            const id = card.getAttribute('data-id');
            if (window.ReminderModals && typeof window.ReminderModals.openEdit === 'function') {
                console.log('Opening edit modal for ID:', id);
                window.ReminderModals.openEdit(id);
            } else {
                console.error('ReminderModals.openEdit not available');
            }
        });
    });
}

// Helper: Get sort function based on order option
function getReminderSortFn(orderBy) {
    switch (orderBy) {
        case 'due_soonest':
            return (a, b) => (a.due_date || '') > (b.due_date || '') ? 1 : -1;
        case 'due_latest':
            return (a, b) => (a.due_date || '') < (b.due_date || '') ? 1 : -1;
        case 'priority_high':
            return (a, b) => priorityValue(b.priority) - priorityValue(a.priority);
        case 'priority_low':
            return (a, b) => priorityValue(a.priority) - priorityValue(b.priority);
        case 'tag':
            return (a, b) => {
                const aTag = (a.tags[0]?.name || '').toLowerCase();
                const bTag = (b.tags[0]?.name || '').toLowerCase();
                return aTag.localeCompare(bTag);
            };
        case 'person':
            return (a, b) => {
                const aPerson = (a.people[0]?.name || '').toLowerCase();
                const bPerson = (b.people[0]?.name || '').toLowerCase();
                return aPerson.localeCompare(bPerson);
            };
        case 'random':
            return () => Math.random() - 0.5;
        default:
            return () => 0;
    }
}
// Helper: Priority to numeric value
function priorityValue(priority) {
    if (priority === 'high') return 3;
    if (priority === 'normal') return 2;
    if (priority === 'low') return 1;
    return 0;
}

// --- Settings Edit Modal Logic ---
let settingsEditContext = null;
function openSettingsEditModal({title, label, value, help, onSave}) {
    settingsEditContext = { onSave };
    document.getElementById('settings-edit-title').textContent = title;
    document.getElementById('settings-edit-label').textContent = label;
    document.getElementById('settings-edit-input').value = value || '';
    document.getElementById('settings-edit-help').textContent = help || '';
    document.getElementById('settings-edit-modal').style.display = 'flex';
    document.getElementById('settings-edit-input').focus();
}
function closeSettingsEditModal() {
    document.getElementById('settings-edit-modal').style.display = 'none';
    settingsEditContext = null;
}

// Quick Add Handler: Parse string, add reminder, show summary at top (no dialog)
async function quickAddHandler() {
    const input = document.getElementById('quick-add-input');
    const text = input.value.trim();
    if (!text) return;
    input.disabled = true;
    try {
        const res = await fetch(apiUrl('parse_reminder_string'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ text })
        });
        if (!res.ok) throw new Error('Failed to parse reminder');
        const data = await res.json();
        // Add reminder directly (no dialog)
        const reminderData = {
            ...data.reminder,
            timezone: getBrowserTimezone()
        };
        const createRes = await fetch(apiUrl('reminders'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(reminderData)
        });
        if (!createRes.ok) throw new Error('Failed to create reminder');
        const createdReminder = await createRes.json();
        
        loadReminders();
        
        // Show enhanced summary with entity info
        let enhancedSummary = data.summary;
        if (createdReminder.tags && createdReminder.tags.length > 0) {
            const tagNames = createdReminder.tags.map(t => t.name).join(', ');
            enhancedSummary += ` Tags: ${tagNames}`;
        }
        if (createdReminder.people && createdReminder.people.length > 0) {
            const peopleNames = createdReminder.people.map(p => p.name).join(', ');
            enhancedSummary += ` People: ${peopleNames}`;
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
            enhancedSummary += ` Due: ${formattedDate}`;
        }
        showQuickAddSummaryTop(enhancedSummary);
        input.value = '';
        updateQuickAddState();
    } catch (err) {
        alert('Quick Add error: ' + err.message);
    } finally {
        input.disabled = false;
    }
}

// Show a summary of the parsed reminder at the top of the page
function showQuickAddSummaryTop(summary) {
    let summaryBox = document.getElementById('quick-add-summary-top');
    if (!summaryBox) {
        summaryBox = document.createElement('div');
        summaryBox.id = 'quick-add-summary-top';
        summaryBox.className = 'quick-add-summary-top';
        document.body.prepend(summaryBox);
    }
    summaryBox.textContent = summary;
    summaryBox.style.display = 'block';
    setTimeout(() => { summaryBox.style.display = 'none'; }, 5000);
}

// Make updateQuickAddState globally available
function updateQuickAddState() {
    const quickAddInput = document.getElementById('quick-add-input');
    const quickAddBtn = document.getElementById('quick-add-btn');
    if (quickAddInput && quickAddBtn) {
        if (quickAddInput.value.trim()) {
            quickAddBtn.disabled = false;
        } else {
            quickAddBtn.disabled = true;
        }
    }
}

// Modal prefill function moved to modal-logic.js

// Utility: generate a consistent color from a string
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

// --- HEADER DATETIME ---
let serverTime = null;
let serverTimeFetchedAt = null;
let serverTimeAvailable = false;
let serverTimeError = false;

function formatHumanReadable(dt) {
    const weekday = dt.toLocaleString(undefined, { weekday: 'long' });
    const month = dt.toLocaleString(undefined, { month: 'long' });
    const day = dt.getDate();
    const year = dt.getFullYear();
    let hour = dt.getHours();
    const minute = String(dt.getMinutes()).padStart(2, '0');
    const second = String(dt.getSeconds()).padStart(2, '0');
    const ampm = hour >= 12 ? 'PM' : 'AM';
    hour = hour % 12;
    if (hour === 0) hour = 12;
    const timeStr = `${hour}:${minute}:${second} ${ampm}`;
    return `${weekday}, ${month} ${day}, ${year} — ${timeStr}`;
}

function updateHeaderDatetimeLive() {
    const el = document.getElementById('header-datetime');
    if (!el) return;
    if (serverTimeAvailable && serverTime && serverTimeFetchedAt) {
        const elapsed = Date.now() - serverTimeFetchedAt;
        const now = new Date(serverTime.getTime() + elapsed);
        el.textContent = formatHumanReadable(now);
        el.style.color = '';
    } else if (serverTimeError) {
        el.textContent = 'Could not reach server for time';
        el.style.color = 'orange';
    } else {
        el.textContent = 'Loading server time...';
        el.style.color = '';
    }
}

function fetchServerTime() {
    fetch(apiUrl('server_time')).then(async res => {
        if (res.ok) {
            const data = await res.json();
            let parsed = null;
            try {
                const parts = data.time.split('—');
                if (parts.length === 2) {
                    const datePart = parts[0].replace(/^[^,]+, /, '').trim();
                    const timePart = parts[1].trim();
                    parsed = new Date(`${datePart} ${timePart}`);
                } else {
                    parsed = new Date(data.time);
                }
            } catch (e) {
                parsed = new Date();
            }
            if (isNaN(parsed.getTime())) parsed = new Date();
            serverTime = parsed;
            serverTimeFetchedAt = Date.now();
            serverTimeAvailable = true;
            serverTimeError = false;
        } else {
            serverTimeAvailable = false;
            serverTimeError = true;
        }
        updateHeaderDatetimeLive();
    }).catch(() => {
        serverTimeAvailable = false;
        serverTimeError = true;
        updateHeaderDatetimeLive();
    });
}

function initHeaderDatetime() {
    fetchServerTime();
    setInterval(updateHeaderDatetimeLive, 1000); // Smooth ticking
    setInterval(fetchServerTime, 30000); // Refresh from server every 30 seconds
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initHeaderDatetime);
} else {
    initHeaderDatetime();
}

// --- Display Settings Logic ---
function applyTheme(theme) {
    const body = document.body;
    body.classList.remove('theme-light', 'theme-dark');
    if (theme === 'light') {
        body.classList.add('theme-light');
    } else if (theme === 'dark') {
        body.classList.add('theme-dark');
    } else {
        // auto: use system
        if (window.matchMedia('(prefers-color-scheme: dark)').matches) {
            body.classList.add('theme-dark');
        } else {
            body.classList.add('theme-light');
        }
    }
}
function applyAccentColor(color) {
    document.documentElement.style.setProperty('--accent-color', color);
}
function saveDisplaySettings(theme, accent) {
    localStorage.setItem('display-theme', theme);
    localStorage.setItem('display-accent', accent);
}
function loadDisplaySettings() {
    let theme = localStorage.getItem('display-theme') || 'auto';
    let accent = localStorage.getItem('display-accent') || '#FF6F1F';
    return { theme, accent };
}
function updateDisplaySettingsInfo(theme) {
    const info = document.getElementById('display-settings-info');
    if (!info) return;
    if (theme === 'auto') {
        info.textContent = 'Theme will follow your system preference.';
    } else {
        info.textContent = '';
    }
}

// --- THEME RADIO BUTTON LOGIC (settings modal) ---
function getTheme() {
    return localStorage.getItem('theme-mode') || 'auto';
}
function setTheme(theme) {
    localStorage.setItem('theme-mode', theme);
    applyTheme(theme);
    updateThemeRadios(theme);
}
function updateThemeRadios(theme) {
    document.querySelectorAll('input[name="theme-mode"]').forEach(radio => {
        radio.checked = (radio.value === theme);
    });
}
function cycleTheme(theme) {
    if (theme === 'auto') return 'light';
    if (theme === 'light') return 'dark';
    return 'auto';
}
document.addEventListener('DOMContentLoaded', function() {
    let theme = getTheme();
    applyTheme(theme);
    updateThemeRadios(theme);
    document.querySelectorAll('input[name="theme-mode"]').forEach(radio => {
        radio.addEventListener('change', function() {
            if (this.checked) {
                setTheme(this.value);
            }
        });
    });
    // Optionally, listen for system theme changes if in auto mode
    if (window.matchMedia) {
        window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function() {
            if (getTheme() === 'auto') applyTheme('auto');
        });
    }
});

// --- HELPER: Get current ingress/base URL ---
// This function gets the current base URL for building persistent links
function getCurrentBaseUrl() {
    // If BASE_URL is set (injected by server for ingress), use it
    if (window.BASE_URL) {
        return window.BASE_URL;
    }
    // Otherwise, use the current pathname (works for relative paths)
    const currentPath = window.location.pathname;
    // Remove trailing slash and any page-specific paths
    return currentPath.replace(/\/$/, '').replace(/\/[^\/]+$/, '') || '';
}

// --- HELPER: Build persistent filtered page URL ---
// This function creates a URL to the filtered page that works with Home Assistant Ingress
// It uses the BASE_URL injected by the server, which includes the ingress path
function buildFilteredPageUrl(params) {
    // Get the base URL (includes ingress path if accessed through ingress)
    const baseUrl = getCurrentBaseUrl();
    const queryString = params.toString();
    
    // Build the URL - if baseUrl is empty, use relative path
    if (baseUrl) {
        // Use BASE_URL (includes ingress path) - this works in iframes
        return `${baseUrl}/filtered${queryString ? '?' + queryString : ''}`;
    } else {
        // Fallback to relative path (for standalone mode)
        const currentPath = window.location.pathname;
        const basePath = currentPath.replace(/\/$/, '').replace(/\/[^\/]+$/, '') || '';
        return `${basePath}/filtered${queryString ? '?' + queryString : ''}`;
    }
}

// --- SHARE FILTERED VIEW FUNCTIONALITY ---
function shareFilteredView() {
    // Prompt for a name for this filtered view (optional)
    const viewName = prompt('Enter a name for this filtered view (optional - press Cancel to skip):');
    
    const params = new URLSearchParams();
    
    // Add the view name as the first parameter (only if provided and not empty)
    if (viewName && viewName.trim() !== '') {
        params.append('name', encodeURIComponent(viewName.trim()));
    }
    
    // Get current filter values using getCurrentFilters
    const filters = getCurrentFilters();
    
    // Add non-empty parameters
    if (filters.tagIds.length > 0) params.append('tag_ids', filters.tagIds.join(','));
    if (filters.personIds.length > 0) params.append('person_ids', filters.personIds.join(','));
    if (filters.tagIds.length > 0 && filters.tagMatch !== 'any') params.append('tag_match', filters.tagMatch);
    if (filters.personIds.length > 0 && filters.personMatch !== 'any') params.append('person_match', filters.personMatch);
    if (filters.excludeTagIds.length > 0) params.append('exclude_tag_ids', filters.excludeTagIds.join(','));
    if (filters.excludePersonIds.length > 0) params.append('exclude_person_ids', filters.excludePersonIds.join(','));
    if (filters.excludeTagIds.length > 0 && filters.excludeTagMatch !== 'any') params.append('exclude_tag_match', filters.excludeTagMatch);
    if (filters.excludePersonIds.length > 0 && filters.excludePersonMatch !== 'any') params.append('exclude_person_match', filters.excludePersonMatch);
    if (filters.priority) params.append('priority', filters.priority);
    if (filters.color) params.append('color', filters.color);
    if (filters.dateStart) params.append('date_start', filters.dateStart);
    if (filters.dateEnd) params.append('date_end', filters.dateEnd);
    if (filters.relativeDateStart) params.append('relative_date_start', filters.relativeDateStart);
    if (filters.relativeDateEnd) params.append('relative_date_end', filters.relativeDateEnd);
    if (filters.search) params.append('search', filters.search);
    if (filters.orderByValue) params.append('order_by', filters.orderByValue);
    if (filters.status && filters.status !== 'all') params.append('completed', filters.status === 'completed' ? 'true' : 'false');
    if (filters.dueBucket) params.append('due_bucket', filters.dueBucket);
    if (filters.isRecurring) params.append('is_recurring', filters.isRecurring);
    if (filters.hasFollowup) params.append('has_followup', filters.hasFollowup);
    if (filters.difficulty) params.append('difficulty', filters.difficulty);
    if (filters.estimatedHoursMin !== '') params.append('estimated_hours_min', filters.estimatedHoursMin);
    if (filters.estimatedHoursMax !== '') params.append('estimated_hours_max', filters.estimatedHoursMax);
    if (filters.pointsMin !== '') params.append('points_min', filters.pointsMin);
    if (filters.pointsMax !== '') params.append('points_max', filters.pointsMax);
    if (filters.noTags) params.append('no_tags', '1');
    if (filters.noPeople) params.append('no_people', '1');
    if (filters.noDueDate) params.append('no_due_date', '1');
    // Build the share URL using the helper function
    // This creates a path-relative URL that persists across container updates
    const shareUrl = buildFilteredPageUrl(params);
    
    // Always show prompt with the URL
    // Note: This URL is path-relative and will work when used in:
    // - Home Assistant Dashboard iframe cards (as src attribute)
    // - Links on the same page (as href attribute)
    // - Any context where the page is accessed through the same ingress session
    window.prompt('Copy this link to share your filtered view:', shareUrl);
}

// --- FILTERED VIEW URL PARSING ---
function parseFilteredViewParams() {
    const urlParams = new URLSearchParams(window.location.search);
    const params = {};
    
    // Parse all parameters
    for (const [key, value] of urlParams.entries()) {
        params[key] = value;
    }
    
    return params;
}

// --- LOAD REMINDERS WITH URL PARAMETERS (legacy; filtered.html uses filtered.js + loadFilteredRemindersLazy) ---
async function loadFilteredReminders() {
    const params = parseFilteredViewParams();
    const list = document.getElementById('reminder-list');
    if (!list) return;
    list.innerHTML = '<div class="loading">Loading filtered reminders...</div>';
    
    let url = apiUrl('reminders');
    const apiParams = [];
    if (params.tag_ids) apiParams.push('tag_ids=' + params.tag_ids);
    if (params.person_ids) apiParams.push('person_ids=' + params.person_ids);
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
    if (params.search) apiParams.push('search=' + encodeURIComponent(params.search));
    if (params.color) apiParams.push('color=' + encodeURIComponent(params.color));
    let dateStart = params.date_start || '';
    let dateEnd = params.date_end || '';
    if (params.relative_date_start) {
        const [value, unit] = params.relative_date_start.split(':');
        const rel = calculateRelativeDate(parseInt(value, 10), unit, true);
        if (rel) dateStart = rel;
    }
    if (params.relative_date_end) {
        const [value, unit] = params.relative_date_end.split(':');
        const rel = calculateRelativeDate(parseInt(value, 10), unit, false);
        if (rel) dateEnd = rel;
    }
    if (dateStart) apiParams.push('date_start=' + encodeURIComponent(dateStart));
    if (dateEnd) apiParams.push('date_end=' + encodeURIComponent(dateEnd));
    apiParams.push('skip=0');
    apiParams.push('limit=100');
    apiParams.push('_ts=' + Date.now());
    if (apiParams.length) url += '?' + apiParams.join('&');
    
    try {
        const res = await fetch(url);
        if (!res.ok) throw new Error('Failed to fetch reminders');
        let reminders = await res.json();
        
        if (reminders.length === 0) {
            list.innerHTML = '<div class="empty">No reminders found for the selected filters.</div>';
            return;
        }
        
        list.innerHTML = reminders.map(reminder => renderReminder(reminder)).join('');
        attachFilteredViewCardListeners();
        
    } catch (err) {
        list.innerHTML = `<div class="error">${err.message}</div>`;
    }
}

// --- INITIALIZE FILTERED VIEW ---
if (window.location.pathname.includes('/filtered')) {
    // This is the filtered view page
    document.addEventListener('DOMContentLoaded', () => {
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
        
        loadFilteredReminders();
        
        // Set up quick add functionality for filtered view
        setupFilteredViewQuickAdd();
    });
}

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
    
    // Toggle date/time dropdown
    if (dateTimeBtn && dateTimeDropdown) {
        dateTimeBtn.addEventListener('click', () => {
            const isOpen = dateTimeDropdown.style.display === 'block';
            dateTimeDropdown.style.display = isOpen ? 'none' : 'block';
            dateTimeBtn.classList.toggle('active', !isOpen);
            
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
                console.log('setDefaultTime: Time set to', `${hours}:${mins}`, 'Date input is empty');
                const timeStr = `${hours}:${mins}`;
                const [timeHours, timeMinutes] = timeStr.split(':');
                const now = new Date();
                // Create a Date object for the selected time today using the same timezone
                const selectedTimeToday = new Date(now.getFullYear(), now.getMonth(), now.getDate(), parseInt(timeHours), parseInt(timeMinutes));
                console.log('setDefaultTime: Selected time today:', selectedTimeToday, 'Current time:', now, 'Comparison:', selectedTimeToday <= now);
                // If the selected time has already passed today, use tomorrow
                if (selectedTimeToday <= now) {
                    const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
                    const year = tomorrow.getFullYear();
                    const month = String(tomorrow.getMonth() + 1).padStart(2, '0');
                    const day = String(tomorrow.getDate()).padStart(2, '0');
                    dateInput.value = `${year}-${month}-${day}`;
                    console.log('setDefaultTime: Setting date to tomorrow:', dateInput.value);
                } else {
                    // Use today's date
                    const year = now.getFullYear();
                    const month = String(now.getMonth() + 1).padStart(2, '0');
                    const day = String(now.getDate()).padStart(2, '0');
                    dateInput.value = `${year}-${month}-${day}`;
                    console.log('setDefaultTime: Setting date to today:', dateInput.value);
                }
            }
        }
        // Don't auto-set date - let user choose or use smart logic
    }
    
    // Update main button appearance based on selections
    function updateDateTimeButtonAppearance() {
        if (dateInput.value || timeInput.value) {
            dateTimeBtn.style.background = 'var(--accent-color)';
            dateTimeBtn.style.color = 'var(--theme-bg)';
            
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
    timeInput.addEventListener('change', updateDateTimeButtonAppearance);
    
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
        const reminderData = {
            title: text,
            description: '',
            parsed_text: text,
            due_date: dueDate,
            color: '#FF6F1F',
            priority: params.priority || 'normal',
            tag_ids: params.tag_ids ? params.tag_ids.split(',').map(id => parseInt(id)) : [],
            person_ids: params.person_ids ? params.person_ids.split(',').map(id => parseInt(id)) : [],
            is_recurring: false,
            rrule: null,
            completed: false
        };
        
        // Add the reminder
        fetch(apiUrl('reminders'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(reminderData)
        }).then(res => {
            if (res.ok) {
                // Clear inputs
                input.value = '';
                dateInput.value = '';
                timeInput.value = '';
                document.querySelectorAll('.quick-date-btn').forEach(btn => btn.classList.remove('selected'));
                document.querySelectorAll('.quick-time-btn').forEach(btn => btn.classList.remove('selected'));
                updateDateTimeButtonAppearance();
                // Reload reminders to show the new one
                loadFilteredReminders();
            } else {
                alert('Failed to add reminder');
            }
        }).catch(err => {
            alert('Error adding reminder: ' + err.message);
        });
    };
    
    btn.addEventListener('click', handleQuickAdd);
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') handleQuickAdd();
    });
    
    // Update button state based on input
    input.addEventListener('input', () => {
        btn.disabled = !input.value.trim();
    });
    btn.disabled = true; // Start disabled
}

// Attach event listeners for filtered view (completion and editing)
function attachFilteredViewCardListeners() {
    document.querySelectorAll('.reminder-complete-checkbox').forEach(cb => {
        cb.addEventListener('change', function(e) {
            const id = e.target.getAttribute('data-id');
            const completed = e.target.checked;
            const expectedDueDate = completed ? e.target.getAttribute('data-due-date') : '';
            const occurrenceQuery = expectedDueDate
                ? '?expected_due_date=' + encodeURIComponent(expectedDueDate)
                : '';
            fetch(apiUrl('reminders/' + id + '/complete' + occurrenceQuery), {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(completed)
            }).then(() => loadFilteredReminders()); // Use filtered view reload
        });
    });
    document.querySelectorAll('.reminder-card').forEach(card => {
        card.addEventListener('click', function(e) {
            // Prevent opening edit modal when clicking the checkbox
            if (e.target.classList.contains('reminder-complete-checkbox')) return;
            const id = card.getAttribute('data-id');
            if (window.ReminderModals && typeof window.ReminderModals.openEdit === 'function') {
                console.log('Opening edit modal for ID:', id);
                window.ReminderModals.openEdit(id);
            } else {
                console.error('ReminderModals.openEdit not available');
            }
        });
    });
}

// --- Add Reminder Modal Date/Time Menu Integration ---
// Track if the main modal datetime menu has been initialized
// Modal datetime functions moved to modal-logic.js

// Modal form patch moved to modal-logic.js

// Modal setup moved to modal-logic.js

let filterDateTimeMenusInitialized = false;

// Utility function to position dropdowns intelligently
function positionDropdown(trigger, dropdown) {
    // Reset positioning
    dropdown.style.left = '';
    dropdown.style.right = '';
    dropdown.style.top = '';
    dropdown.style.bottom = '';
    dropdown.style.marginLeft = '';
    dropdown.style.marginRight = '';
    dropdown.style.marginTop = '';
    dropdown.style.marginBottom = '';
    
    // Get positions
    const triggerRect = trigger.getBoundingClientRect();
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const isMobile = viewportWidth <= 900;
    
    // Check if this is a date-time dropdown or regular dropdown
    const isDateTimeDropdown = dropdown.classList.contains('date-time-dropdown');
    const isInSidebar = trigger.closest('#sidebar') || trigger.closest('#filters-panel');
    
    if (isDateTimeDropdown && isInSidebar) {
        // For date-time dropdowns in sidebar
        if (isMobile) {
            // On mobile, always position below
            dropdown.style.left = '0';
            dropdown.style.right = 'auto';
            dropdown.style.top = '100%';
            dropdown.style.marginLeft = '0';
            dropdown.style.marginTop = '0.5rem';
        } else {
            // On desktop, try to position to the right first
            const spaceRight = viewportWidth - triggerRect.right;
            const spaceLeft = triggerRect.left;
            const spaceBelow = viewportHeight - triggerRect.bottom;
            const dropdownWidth = 340; // Approximate width of date-time dropdown
            
            // If there's enough space to the right
            if (spaceRight >= dropdownWidth + 20) {
                dropdown.style.left = '100%';
                dropdown.style.right = 'auto';
                dropdown.style.top = '0';
                dropdown.style.marginLeft = '0.5rem';
                dropdown.style.marginTop = '0';
            }
            // If not enough space to the right but enough to the left
            else if (spaceLeft >= dropdownWidth + 20) {
                dropdown.style.right = '100%';
                dropdown.style.left = 'auto';
                dropdown.style.top = '0';
                dropdown.style.marginRight = '0.5rem';
                dropdown.style.marginTop = '0';
            }
            // If not enough horizontal space, position below
            else if (spaceBelow >= 300) {
                dropdown.style.left = '0';
                dropdown.style.right = 'auto';
                dropdown.style.top = '100%';
                dropdown.style.marginLeft = '0';
                dropdown.style.marginTop = '0.5rem';
            }
            // Last resort: position above
            else {
                dropdown.style.left = '0';
                dropdown.style.right = 'auto';
                dropdown.style.bottom = '100%';
                dropdown.style.top = 'auto';
                dropdown.style.marginLeft = '0';
                dropdown.style.marginBottom = '0.5rem';
            }
        }
    } else if (!isDateTimeDropdown && isInSidebar) {
        // For regular dropdowns (tags/people), always position below
        dropdown.style.left = '0';
        dropdown.style.right = 'auto';
        dropdown.style.top = '100%';
        dropdown.style.marginLeft = '0';
        dropdown.style.marginTop = '0.2em';
    }
}

function setupFilterDateTimeMenus() {
    // Only initialize once to prevent duplicate event listeners
    if (filterDateTimeMenusInitialized) return;
    filterDateTimeMenusInitialized = true;
    
    const configs = [
        {
            btn: 'date-time-btn-filter-start',
            dropdown: 'date-time-dropdown-filter-start',
            date: 'quick-add-date-filter-start',
            time: 'quick-add-time-filter-start',
            clear: 'clear-date-time-btn-filter-start',
            setFilter: () => {
                const date = document.getElementById('quick-add-date-filter-start').value;
                const time = document.getElementById('quick-add-time-filter-start').value;
                document.getElementById('filter-date-start').value = date ? (date + (time ? 'T' + time : '')) : '';
                loadReminders();
            }
        },
        {
            btn: 'date-time-btn-filter-end',
            dropdown: 'date-time-dropdown-filter-end',
            date: 'quick-add-date-filter-end',
            time: 'quick-add-time-filter-end',
            clear: 'clear-date-time-btn-filter-end',
            setFilter: () => {
                const date = document.getElementById('quick-add-date-filter-end').value;
                const time = document.getElementById('quick-add-time-filter-end').value;
                document.getElementById('filter-date-end').value = date ? (date + (time ? 'T' + time : '')) : '';
                loadReminders();
            }
        },
        {
            btn: 'date-time-btn-filter-start-mobile',
            dropdown: 'date-time-dropdown-filter-start-mobile',
            date: 'quick-add-date-filter-start-mobile',
            time: 'quick-add-time-filter-start-mobile',
            clear: 'clear-date-time-btn-filter-start-mobile',
            setFilter: () => {
                const date = document.getElementById('quick-add-date-filter-start-mobile').value;
                const time = document.getElementById('quick-add-time-filter-start-mobile').value;
                document.getElementById('filter-date-start-mobile').value = date ? (date + (time ? 'T' + time : '')) : '';
                loadReminders();
            }
        },
        {
            btn: 'date-time-btn-filter-end-mobile',
            dropdown: 'date-time-dropdown-filter-end-mobile',
            date: 'quick-add-date-filter-end-mobile',
            time: 'quick-add-time-filter-end-mobile',
            clear: 'clear-date-time-btn-filter-end-mobile',
            setFilter: () => {
                const date = document.getElementById('quick-add-date-filter-end-mobile').value;
                const time = document.getElementById('quick-add-time-filter-end-mobile').value;
                document.getElementById('filter-date-end-mobile').value = date ? (date + (time ? 'T' + time : '')) : '';
                loadReminders();
            }
        }
    ];
    configs.forEach(cfg => {
        const btn = document.getElementById(cfg.btn);
        const dropdown = document.getElementById(cfg.dropdown);
        const dateInput = document.getElementById(cfg.date);
        const timeInput = document.getElementById(cfg.time);
        const clearBtn = document.getElementById(cfg.clear);
        
        if (!btn || !dropdown || !dateInput || !timeInput || !clearBtn) {
            return;
        }
        // Open/close logic
        btn.addEventListener('click', (e) => {
            e.stopPropagation();
            const isOpen = dropdown.style.display === 'block' || dropdown.style.display === '';
            if (!isOpen) {
                // Position dropdown intelligently before showing
                positionDropdown(btn, dropdown);
                dropdown.style.display = 'block';
            } else {
                dropdown.style.display = 'none';
            }
            btn.classList.toggle('active', !isOpen);
        });
        // Close when clicking outside
        document.addEventListener('click', (e) => {
            if (!btn.contains(e.target) && !dropdown.contains(e.target)) {
                dropdown.style.display = 'none';
                btn.classList.remove('active');
            }
        });
        // Quick date buttons
        dropdown.querySelectorAll('.quick-date-btn').forEach(qb => {
            qb.addEventListener('click', () => {
                const days = qb.getAttribute('data-days');
                let targetDate = new Date();
                if (days !== null) {
                    targetDate.setDate(targetDate.getDate() + parseInt(days));
                }
                const year = targetDate.getFullYear();
                const month = String(targetDate.getMonth() + 1).padStart(2, '0');
                const day = String(targetDate.getDate()).padStart(2, '0');
                dateInput.value = `${year}-${month}-${day}`;
                dropdown.querySelectorAll('.quick-date-btn').forEach(b => b.classList.remove('selected'));
                qb.classList.add('selected');
                cfg.setFilter();
                updateFilterDateTimeButtonAppearance();
            });
        });
        // Quick time buttons
        dropdown.querySelectorAll('.quick-time-btn').forEach(qb => {
            qb.addEventListener('click', () => {
                const timeStr = qb.getAttribute('data-time');
                timeInput.value = timeStr;
                dropdown.querySelectorAll('.quick-time-btn').forEach(b => b.classList.remove('selected'));
                qb.classList.add('selected');
                cfg.setFilter();
                updateFilterDateTimeButtonAppearance();
            });
        });
        // Update button appearance based on selections
        function updateFilterDateTimeButtonAppearance() {
            if (dateInput.value || timeInput.value) {
                btn.style.background = 'var(--accent-color)';
                btn.style.color = 'var(--theme-bg)';
                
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
                    const [hours, minutes] = timeStr.split(':');
                    // Use the selected date if available, otherwise use today or tomorrow based on time
                    let time;
                    if (dateInput.value) {
                        time = new Date(dateInput.value.split('-').map(Number)[0], dateInput.value.split('-').map(Number)[1] - 1, dateInput.value.split('-').map(Number)[2]);
                    } else {
                        const now = new Date();
                        const selectedTime = new Date(now.getFullYear(), now.getMonth(), now.getDate(), parseInt(hours), parseInt(minutes));
                        // If the selected time has already passed today, use tomorrow
                        if (selectedTime <= now) {
                            time = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, parseInt(hours), parseInt(minutes));
                        } else {
                            time = selectedTime;
                        }
                    }
                    time.setHours(parseInt(hours), parseInt(minutes));
                    const timeDisplay = time.toLocaleTimeString(undefined, {
                        hour: 'numeric',
                        minute: '2-digit',
                        hour12: true
                    });
                    displayText = displayText ? `${displayText} ${timeDisplay}` : timeDisplay;
                }
                btn.textContent = displayText || '📅';
            } else {
                btn.style.background = 'var(--panel-bg)';
                btn.style.color = 'var(--panel-fg)';
                btn.textContent = '📅';
            }
        }
        
        // Date/time input changes
        dateInput.addEventListener('change', () => {
            cfg.setFilter();
            updateFilterDateTimeButtonAppearance();
        });
        timeInput.addEventListener('change', () => {
            // Autofill date when time is selected (if no date is already set)
            if (timeInput.value && !dateInput.value) {
                const timeStr = timeInput.value;
                const [timeHours, timeMinutes] = timeStr.split(':');
                const now = new Date();
                const selectedTime = new Date(now.getFullYear(), now.getMonth(), now.getDate(), parseInt(timeHours), parseInt(timeMinutes));
                // If the selected time has already passed today, use tomorrow
                if (selectedTime <= now) {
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
            cfg.setFilter();
            updateFilterDateTimeButtonAppearance();
        });
        // Clear button
        clearBtn.addEventListener('click', () => {
            dateInput.value = '';
            timeInput.value = '';
            dropdown.querySelectorAll('.quick-date-btn').forEach(b => b.classList.remove('selected'));
            dropdown.querySelectorAll('.quick-time-btn').forEach(b => b.classList.remove('selected'));
            cfg.setFilter();
            updateFilterDateTimeButtonAppearance();
        });
        
        // Update button appearance on initial load
        updateFilterDateTimeButtonAppearance();
    });
}

// Add hidden filter-date-start and filter-date-end fields for compatibility
function ensureFilterDateFields() {
    if (!document.getElementById('filter-date-start')) {
        const input = document.createElement('input');
        input.type = 'hidden';
        input.id = 'filter-date-start';
        document.body.appendChild(input);
    }
    if (!document.getElementById('filter-date-end')) {
        const input = document.createElement('input');
        input.type = 'hidden';
        input.id = 'filter-date-end';
        document.body.appendChild(input);
    }
}

// Call setup on DOMContentLoaded 

// Modal meta display function moved to modal-logic.js

// Modal patches moved to modal-logic.js

// Modal patches moved to modal-logic.js

// Example usage: call this after loading a reminder into the modal
// showReminderMeta(reminder.created_at, reminder.parsed_text);



// --- LOAD DEFAULT FOLLOWUP SETTINGS ---
async function loadFollowupSettings() {
    const container = document.getElementById('followup-settings-list');
    if (!container) return;
    container.innerHTML = '<div class="loading">Loading followup settings...</div>';
    try {
        const res = await fetch(apiUrl('settings'));
        if (!res.ok) throw new Error('Failed to fetch settings');
        const settings = await res.json();
        const settingsMap = {};
        for (const s of settings) settingsMap[s.key] = s;
        
        container.innerHTML = `
            <div class="followup-setting-item">
                <label style="display:flex;align-items:center;gap:0.5em;margin-bottom:0.5em;">
                    <input type="checkbox" id="default-followup-enabled" ${settingsMap['default_followup_enabled']?.value === 'true' ? 'checked' : ''}>
                    <span><b>Enable Default Followup</b></span>
                </label>
                <div class="setting-help-small">If enabled, new reminders with a due date will get followup by default.</div>
                
                <div id="followup-details" style="${settingsMap['default_followup_enabled']?.value === 'true' ? '' : 'display:none;'}">
                    <div style="margin-top:1em;">
                        <label for="default-followup-interval">
                            <b>Default Followup Interval (minutes)</b>
                        </label>
                        <input type="number" id="default-followup-interval" min="1" value="${settingsMap['default_followup_interval_minutes']?.value || '60'}" style="width:100px;">
                        <div class="setting-help-small">How often to repeat a followup (in minutes).</div>
                    </div>
                    <div style="margin-top:1em;">
                        <label for="default-followup-duration">
                            <b>Default Followup Duration (minutes)</b>
                        </label>
                        <input type="number" id="default-followup-duration" min="1" value="${settingsMap['default_followup_duration_minutes']?.value || '1440'}" style="width:100px;">
                        <div class="setting-help-small">How long to keep repeating followups (in minutes, e.g. 1440 = 24 hours).</div>
                    </div>
                </div>
            </div>
        `;
        
        // Add event listeners for auto-save and conditional display
        document.getElementById('default-followup-enabled').addEventListener('change', function() {
            autoSaveFollowupSettings();
            toggleFollowupDetails();
        });
        document.getElementById('default-followup-interval').addEventListener('change', autoSaveFollowupSettings);
        document.getElementById('default-followup-duration').addEventListener('change', autoSaveFollowupSettings);
    } catch (err) {
        container.innerHTML = `<div class="error">${err.message}</div>`;
    }
}

function toggleFollowupDetails() {
    const enabled = document.getElementById('default-followup-enabled').checked;
    const detailsContainer = document.getElementById('followup-details');
    if (detailsContainer) {
        detailsContainer.style.display = enabled ? 'block' : 'none';
    }
}

async function autoSaveFollowupSettings() {
    try {
        const enabled = document.getElementById('default-followup-enabled').checked;
        const interval = document.getElementById('default-followup-interval').value;
        const duration = document.getElementById('default-followup-duration').value;
        
        // Save enabled setting
        await fetch(apiUrl('settings/default_followup_enabled'), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ value: enabled.toString() })
        });
        
        // Save interval setting
        await fetch(apiUrl('settings/default_followup_interval_minutes'), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ value: interval })
        });
        
        // Save duration setting
        await fetch(apiUrl('settings/default_followup_duration_minutes'), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ value: duration })
        });
        
        console.log('Followup settings auto-saved');
    } catch (err) {
        console.error('Error auto-saving followup settings:', err);
    }
}

const PARSER_PROVIDER_DEFAULTS = {
    ollama: 'http://localhost:11434',
    openai: 'https://api.openai.com/v1',
    openai_compatible: '',
    localai: 'http://localhost:8080/v1',
    lmstudio: 'http://localhost:1234/v1',
    vllm: 'http://localhost:8000/v1',
    openrouter: 'https://openrouter.ai/api/v1',
    groq: 'https://api.groq.com/openai/v1',
    anthropic: 'https://api.anthropic.com/v1',
    gemini: 'https://generativelanguage.googleapis.com/v1beta'
};

function toggleParserConnectionFields() {
    const mode = document.getElementById('parser-mode')?.value || 'built_in';
    const fields = document.getElementById('parser-connection-fields');
    if (fields) fields.style.display = mode === 'llm' ? 'block' : 'none';
}

function syncParserProviderDefaults() {
    const provider = document.getElementById('parser-provider')?.value || 'ollama';
    const baseUrl = document.getElementById('parser-base-url');
    if (!baseUrl) return;
    const preferred = PARSER_PROVIDER_DEFAULTS[provider];
    if (preferred && (!baseUrl.value || baseUrl.dataset.autofill === 'true')) {
        baseUrl.value = preferred;
        baseUrl.dataset.autofill = 'true';
    }
}

async function loadParserSettings() {
    const info = document.getElementById('parser-settings-info');
    if (info) info.textContent = 'Loading parser settings...';
    try {
        const res = await fetch(apiUrl('settings'));
        if (!res.ok) throw new Error('Failed to fetch settings');
        const settings = await res.json();
        const map = {};
        for (const s of settings) map[s.key] = s;

        const setVal = (id, value) => {
            const el = document.getElementById(id);
            if (!el) return;
            if (el.type === 'checkbox') el.checked = value === true || value === 'true';
            else el.value = value ?? '';
        };

        setVal('parser-mode', map['parser_mode']?.value || 'built_in');
        setVal('parser-provider', map['parser_provider']?.value || 'ollama');
        setVal('parser-base-url', map['parser_base_url']?.value || PARSER_PROVIDER_DEFAULTS[map['parser_provider']?.value || 'ollama'] || '');
        setVal('parser-model', map['parser_model']?.value || '');
        setVal('parser-json-mode', map['parser_json_mode']?.value !== 'false');
        setVal('parser-fallback-to-built-in', map['parser_fallback_to_builtin']?.value !== 'false');
        setVal('parser-temperature', map['parser_temperature']?.value || '0.1');
        setVal('parser-top-p', map['parser_top_p']?.value || '0.95');
        setVal('parser-top-k', map['parser_top_k']?.value || '');
        setVal('parser-repeat-penalty', map['parser_repeat_penalty']?.value || '');
        setVal('parser-max-tokens', map['parser_max_tokens']?.value || '800');
        setVal('parser-timeout-seconds', map['parser_timeout_seconds']?.value || '30');

        const baseUrl = document.getElementById('parser-base-url');
        if (baseUrl) baseUrl.dataset.autofill = baseUrl.value ? 'true' : 'false';

        toggleParserConnectionFields();
        if (info) info.textContent = 'Built-in parser stays available as a fallback unless you disable it.';

        const parserMode = document.getElementById('parser-mode');
        const parserProvider = document.getElementById('parser-provider');
        const parserBaseUrl = document.getElementById('parser-base-url');
        const parserModel = document.getElementById('parser-model');
        const parserJsonMode = document.getElementById('parser-json-mode');
        const parserFallback = document.getElementById('parser-fallback-to-built-in');
        const parserTemperature = document.getElementById('parser-temperature');
        const parserTopP = document.getElementById('parser-top-p');
        const parserTopK = document.getElementById('parser-top-k');
        const parserRepeatPenalty = document.getElementById('parser-repeat-penalty');
        const parserMaxTokens = document.getElementById('parser-max-tokens');
        const parserTimeout = document.getElementById('parser-timeout-seconds');

        if (parserMode) parserMode.onchange = async () => { toggleParserConnectionFields(); await autoSaveParserSettings(); };
        if (parserProvider) parserProvider.onchange = async () => { syncParserProviderDefaults(); await autoSaveParserSettings(); };
        if (parserBaseUrl) parserBaseUrl.onchange = async () => { parserBaseUrl.dataset.autofill = 'false'; await autoSaveParserSettings(); };
        if (parserModel) parserModel.onchange = autoSaveParserSettings;
        if (parserJsonMode) parserJsonMode.onchange = autoSaveParserSettings;
        if (parserFallback) parserFallback.onchange = autoSaveParserSettings;
        if (parserTemperature) parserTemperature.onchange = autoSaveParserSettings;
        if (parserTopP) parserTopP.onchange = autoSaveParserSettings;
        if (parserTopK) parserTopK.onchange = autoSaveParserSettings;
        if (parserRepeatPenalty) parserRepeatPenalty.onchange = autoSaveParserSettings;
        if (parserMaxTokens) parserMaxTokens.onchange = autoSaveParserSettings;
        if (parserTimeout) parserTimeout.onchange = autoSaveParserSettings;
    } catch (err) {
        if (info) info.textContent = `Error: ${err.message}`;
    }
}

async function autoSaveParserSettings() {
    try {
        const mode = document.getElementById('parser-mode')?.value || 'built_in';
        const provider = document.getElementById('parser-provider')?.value || 'ollama';
        const baseUrl = document.getElementById('parser-base-url')?.value || '';
        const model = document.getElementById('parser-model')?.value || '';
        const jsonMode = document.getElementById('parser-json-mode')?.checked ?? true;
        const fallback = document.getElementById('parser-fallback-to-built-in')?.checked ?? true;
        const temperature = document.getElementById('parser-temperature')?.value || '0.1';
        const topP = document.getElementById('parser-top-p')?.value || '0.95';
        const topK = document.getElementById('parser-top-k')?.value || '';
        const repeatPenalty = document.getElementById('parser-repeat-penalty')?.value || '';
        const maxTokens = document.getElementById('parser-max-tokens')?.value || '800';
        const timeoutSeconds = document.getElementById('parser-timeout-seconds')?.value || '30';

        const updates = {
            parser_mode: mode,
            parser_provider: provider,
            parser_base_url: baseUrl,
            parser_model: model,
            parser_json_mode: String(jsonMode),
            parser_fallback_to_builtin: String(fallback),
            parser_temperature: temperature,
            parser_top_p: topP,
            parser_top_k: topK,
            parser_repeat_penalty: repeatPenalty,
            parser_max_tokens: maxTokens,
            parser_timeout_seconds: timeoutSeconds
        };

        for (const [key, value] of Object.entries(updates)) {
            await fetch(apiUrl('settings/' + key), {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ value })
            });
        }
        const info = document.getElementById('parser-settings-info');
        if (info) info.textContent = mode === 'llm' ? 'LLM parsing enabled. KeepUp will use the LLM first, then fall back if needed.' : 'Built-in parser enabled.';
    } catch (err) {
        console.error('Error auto-saving parser settings:', err);
    }
}

// --- LOAD CLEANUP SETTINGS ---
async function loadCleanupSettings() {
    const container = document.getElementById('cleanup-settings-list');
    if (!container) return;
    container.innerHTML = '<div class="loading">Loading cleanup settings...</div>';
    try {
        const res = await fetch(apiUrl('settings'));
        if (!res.ok) throw new Error('Failed to fetch settings');
        const settings = await res.json();
        const settingsMap = {};
        for (const s of settings) settingsMap[s.key] = s;
        
        const cleanupDays = settingsMap['completed_reminder_cleanup_days']?.value || '0';
        
        container.innerHTML = `
            <div class="cleanup-setting-item">
                <label for="completed-reminder-cleanup-days">
                    <b>Days After Completion to Remove Reminders</b>
                </label>
                <input type="number" id="completed-reminder-cleanup-days" min="0" max="365" value="${cleanupDays}" style="width:100px;">
                <div class="setting-help-small">Set to 0 to never automatically remove completed reminders. Maximum 365 days.</div>
                
                <div style="margin-top:1em;">
                    <button type="button" id="manual-cleanup-btn" class="accent" style="margin-right:1em;">Run Cleanup Now</button>
                    <button type="button" id="cleanup-debug-btn">Debug Info</button>
                    <div id="cleanup-status-info" style="font-size:0.9em;color:#888;margin-top:0.5em;"></div>
                </div>
            </div>
        `;
        
        // Add event listeners for auto-save and manual actions
        document.getElementById('completed-reminder-cleanup-days').addEventListener('change', autoSaveCleanupSettings);
        document.getElementById('manual-cleanup-btn').addEventListener('click', runManualCleanup);
        document.getElementById('cleanup-debug-btn').addEventListener('click', checkCleanupDebug);
    } catch (err) {
        container.innerHTML = `<div class="error">${err.message}</div>`;
    }
}

async function autoSaveCleanupSettings() {
    try {
        const cleanupDays = document.getElementById('completed-reminder-cleanup-days').value;
        
        // Validate input
        const days = parseInt(cleanupDays);
        if (isNaN(days) || days < 0 || days > 365) {
            console.error('Invalid cleanup days value:', cleanupDays);
            return;
        }
        
        // Save cleanup setting
        await fetch(apiUrl('settings/completed_reminder_cleanup_days'), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ value: cleanupDays })
        });
        
        console.log('Cleanup settings auto-saved');
    } catch (err) {
        console.error('Error auto-saving cleanup settings:', err);
    }
}

async function runManualCleanup() {
    const statusInfo = document.getElementById('cleanup-status-info');
    const cleanupBtn = document.getElementById('manual-cleanup-btn');
    
    try {
        // Disable button and show loading
        cleanupBtn.disabled = true;
        cleanupBtn.textContent = 'Running...';
        statusInfo.textContent = 'Running cleanup...';
        
        const res = await fetch(apiUrl('cleanup/completed-reminders'), {
            method: 'POST'
        });
        
        if (!res.ok) throw new Error('Failed to run cleanup');
        
        const result = await res.json();
        statusInfo.textContent = result.message;
        statusInfo.style.color = '#4CAF50'; // Green for success
        
        console.log('Manual cleanup completed:', result);
    } catch (err) {
        statusInfo.textContent = `Error: ${err.message}`;
        statusInfo.style.color = '#f44336'; // Red for error
        console.error('Error running manual cleanup:', err);
    } finally {
        // Re-enable button
        cleanupBtn.disabled = false;
        cleanupBtn.textContent = 'Run Cleanup Now';
    }
}

async function checkCleanupStatus() {
    const statusInfo = document.getElementById('cleanup-status-info');
    
    try {
        statusInfo.textContent = 'Checking status...';
        
        const res = await fetch(apiUrl('cleanup/status'));
        if (!res.ok) throw new Error('Failed to get cleanup status');
        
        const status = await res.json();
        statusInfo.textContent = status.message;
        statusInfo.style.color = status.cleanup_enabled ? '#4CAF50' : '#888';
        
        console.log('Cleanup status:', status);
    } catch (err) {
        statusInfo.textContent = `Error: ${err.message}`;
        statusInfo.style.color = '#f44336';
        console.error('Error checking cleanup status:', err);
    }
}

async function checkCleanupDebug() {
    const statusInfo = document.getElementById('cleanup-status-info');
    statusInfo.textContent = 'Getting debug info...';
    statusInfo.style.color = '#888';
    
    try {
        const res = await fetch(apiUrl('cleanup/debug'));
        if (!res.ok) throw new Error('Failed to get cleanup debug info');
        const debugInfo = await res.json();
        
        // Format detailed debug information
        let debugText = `Debug Info:\n`;
        debugText += `• Background task: ${debugInfo.background_task_running ? 'Running' : 'Stopped'}\n`;
        debugText += `• Cleanup enabled: ${debugInfo.cleanup_enabled ? 'Yes' : 'No'}\n`;
        debugText += `• Cleanup days: ${debugInfo.cleanup_days}\n`;
        
        if (debugInfo.last_cleanup_time) {
            const lastCleanup = new Date(debugInfo.last_cleanup_time);
            debugText += `• Last cleanup: ${lastCleanup.toLocaleString()}\n`;
        } else {
            debugText += `• Last cleanup: Never\n`;
        }
        
        if (debugInfo.time_until_next_cleanup_seconds !== null) {
            const hours = Math.floor(debugInfo.time_until_next_cleanup_seconds / 3600);
            const minutes = Math.floor((debugInfo.time_until_next_cleanup_seconds % 3600) / 60);
            debugText += `• Next cleanup in: ${hours}h ${minutes}m\n`;
        } else {
            debugText += `• Next cleanup: Not scheduled\n`;
        }
        
        if (debugInfo.thread_info) {
            debugText += `• Thread alive: ${debugInfo.thread_info.is_alive ? 'Yes' : 'No'}\n`;
        }
        
        if (debugInfo.cutoff_date) {
            const cutoff = new Date(debugInfo.cutoff_date);
            debugText += `• Cutoff date: ${cutoff.toLocaleString()}\n`;
        }
        
        statusInfo.textContent = debugText;
        statusInfo.style.color = '#2196F3'; // Blue for debug info
        statusInfo.style.whiteSpace = 'pre-line'; // Preserve line breaks
        
        console.log('Cleanup debug info:', debugInfo);
    } catch (err) {
        statusInfo.textContent = `Error: ${err.message}`;
        statusInfo.style.color = '#f44336';
        console.error('Error checking cleanup debug:', err);
    }
}

// --- Patch settings modal to load followup settings and auto-save on close ---
const origOpenSettingsModal = window.openSettingsModal;
window.openSettingsModal = function() {
    origOpenSettingsModal();
    loadParserSettings();
    loadFollowupSettings();
    loadCleanupSettings();
};

const origCloseSettingsModal = window.closeSettingsModal;
window.closeSettingsModal = function() {
    // Auto-save any pending changes before closing
    const followupContainer = document.getElementById('followup-settings-list');
    if (followupContainer && followupContainer.innerHTML && !followupContainer.innerHTML.includes('loading') && !followupContainer.innerHTML.includes('error')) {
        autoSaveFollowupSettings();
    }

    const parserContainer = document.getElementById('parser-settings-info');
    if (parserContainer && parserContainer.textContent) {
        autoSaveParserSettings();
    }
    
    const cleanupContainer = document.getElementById('cleanup-settings-list');
    if (cleanupContainer && cleanupContainer.innerHTML && !cleanupContainer.innerHTML.includes('loading') && !cleanupContainer.innerHTML.includes('error')) {
        autoSaveCleanupSettings();
    }
    
    origCloseSettingsModal();
};

// --- INITIALIZATION ---
document.addEventListener('DOMContentLoaded', () => {
    // Set up filter date/time menus
    setupFilterDateTimeMenus();
    
    // Ensure filter date fields exist
    ensureFilterDateFields();
    
    // Modal date/time menu setup is now handled by modal-logic.js when modal opens
});
