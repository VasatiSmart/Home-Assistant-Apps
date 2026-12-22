// modal-logic.js - Modal-specific logic, lazy-loaded only when modal is opened
(function() {
  // Use existing page functions instead of duplicating
  function apiUrl(path) {
    if (typeof window.apiUrl === 'function') return window.apiUrl(path);
    if (path.charAt(0) === '/') path = path.slice(1);
    return (window.BASE_URL ? window.BASE_URL + '/' : '') + path;
  }

  function getBrowserTimezone() {
    try { return Intl.DateTimeFormat().resolvedOptions().timeZone; } catch (e) { return null; }
  }

  function fromDatetimeLocalValue(localValue) {
    if (!localValue) return null;
    var local = new Date(localValue);
    return local.toISOString();
  }

  function formatLocalDate(date) {
    function pad(value) { return String(value).padStart(2, '0'); }
    return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate());
  }

  function formatLocalDateTime(date) {
    function pad(value) { return String(value).padStart(2, '0'); }
    return formatLocalDate(date) + 'T' + pad(date.getHours()) + ':' + pad(date.getMinutes());
  }

  function buildDueDateFromInputs(dateValue, timeValue) {
    if (!dateValue && !timeValue) return null;

    var now = new Date();
    var due;

    if (dateValue) {
      var parts = dateValue.split('-').map(Number);
      due = new Date(parts[0], parts[1] - 1, parts[2]);
      if (timeValue) {
        var t = timeValue.split(':');
        due.setHours(parseInt(t[0], 10), parseInt(t[1], 10), 0, 0);
      } else {
        due.setHours(0, 0, 0, 0);
      }
      return due.toISOString();
    }

    var tOnly = timeValue.split(':');
    due = new Date(now.getFullYear(), now.getMonth(), now.getDate(), parseInt(tOnly[0], 10), parseInt(tOnly[1], 10), 0, 0);
    if (due <= now) {
      due.setDate(due.getDate() + 1);
    }
    return due.toISOString();
  }

  function setCheckedValues(container, values) {
    if (!container) return;
    Array.prototype.forEach.call(container.querySelectorAll('input[type="checkbox"]'), function(cb) {
      cb.checked = values.indexOf(Number(cb.value)) !== -1;
    });
  }

  function getCheckedValues(container) {
    if (!container) return [];
    var out = [];
    Array.prototype.forEach.call(container.querySelectorAll('input[type="checkbox"]:checked'), function(cb) {
      out.push(Number(cb.value));
    });
    return out;
  }

  function getRecentIds(key) {
    var raw = storageGet(rememberKeyPrefix + key);
    if (!raw) return [];
    try { return JSON.parse(raw) || []; } catch (e) { return []; }
  }

  function setRecentIds(key, ids) {
    var unique = [];
    var seen = {};
    (ids || []).forEach(function(id) {
      var str = String(id);
      if (seen[str]) return;
      seen[str] = true;
      unique.push(str);
    });
    storageSet(rememberKeyPrefix + key, JSON.stringify(unique.slice(0, 8)));
  }

  function rememberRecentSelections(key, values) {
    if (!values || !values.length) return;
    var current = getRecentIds(key);
    var merged = values.map(String).concat(current.filter(function(id) { return values.map(String).indexOf(id) === -1; }));
    setRecentIds(key, merged);
  }

  function sortByRecentFirst(items, recentIds, selectedIds) {
    var selectedSet = {};
    var recentSet = {};
    (selectedIds || []).forEach(function(id){ selectedSet[String(id)] = true; });
    (recentIds || []).forEach(function(id){ recentSet[String(id)] = true; });
    return (items || []).slice().sort(function(a, b) {
      var aId = String(a.id);
      var bId = String(b.id);
      var aScore = selectedSet[aId] ? 0 : (recentSet[aId] ? 1 : 2);
      var bScore = selectedSet[bId] ? 0 : (recentSet[bId] ? 1 : 2);
      if (aScore !== bScore) return aScore - bScore;
      var aName = (a.name || '').toLowerCase();
      var bName = (b.name || '').toLowerCase();
      return aName < bName ? -1 : (aName > bName ? 1 : 0);
    });
  }

  var builtInReminderTemplates = {
      'quick-task': {
        priority: 'normal',
        difficulty: '',
        points: '1',
        estimated_hours: '1',
        recurring: false,
        rrule: '',
        follow_up_interval_minutes: '',
        follow_up_duration_minutes: ''
      },
      'follow-up': {
        priority: 'high',
        difficulty: 'medium',
        points: '3',
        estimated_hours: '1',
        recurring: false,
        rrule: '',
        follow_up_interval_minutes: '60',
        follow_up_duration_minutes: '1440'
      },
      'deep-work': {
        priority: 'high',
        difficulty: 'hard',
        points: '5',
        estimated_hours: '4',
        recurring: false,
        rrule: '',
        follow_up_interval_minutes: '',
        follow_up_duration_minutes: ''
      },
      'recurring-check-in': {
        priority: 'normal',
        difficulty: 'medium',
        points: '2',
        estimated_hours: '1',
        recurring: true,
        rrule: 'FREQ=WEEKLY;BYDAY=MO',
        follow_up_interval_minutes: '60',
        follow_up_duration_minutes: '1440'
      }
    };

  var reminderTemplateCache = [];
  var modalSubtasks = [];
  var initialSubtaskIds = [];

  function renderModalSubtasks() {
    var list = document.getElementById('reminder-subtasks-list');
    if (!list) return;
    if (!modalSubtasks.length) {
      list.innerHTML = '<div class="subtasks-empty">No subtasks</div>';
      return;
    }
    list.innerHTML = modalSubtasks.map(function(item, index) {
      return '<div class="modal-subtask-row" data-subtask-index="' + index + '"><label><input type="checkbox" class="modal-subtask-completed" ' + (item.completed ? 'checked' : '') + '><input type="text" class="modal-subtask-title" value="' + escapeHtml(item.title || '').replace(/"/g, '&quot;') + '" aria-label="Subtask title"></label><button type="button" class="modal-subtask-remove" aria-label="Remove subtask">×</button></div>';
    }).join('');
    list.querySelectorAll('.modal-subtask-title').forEach(function(input, index) { input.addEventListener('input', function() { modalSubtasks[index].title = input.value; }); });
    list.querySelectorAll('.modal-subtask-completed').forEach(function(input, index) { input.addEventListener('change', function() { modalSubtasks[index].completed = input.checked; }); });
    list.querySelectorAll('.modal-subtask-remove').forEach(function(button, index) { button.addEventListener('click', function() { modalSubtasks.splice(index, 1); renderModalSubtasks(); }); });
  }

  function loadModalSubtasks(reminderId) {
    modalSubtasks = [];
    initialSubtaskIds = [];
    if (!reminderId) { renderModalSubtasks(); return Promise.resolve(); }
    return fetch(apiUrl('reminders/' + reminderId + '/subtasks'))
      .then(function(res) { if (!res.ok) throw new Error('Could not load subtasks'); return res.json(); })
      .then(function(items) { modalSubtasks = (items || []).map(function(item) { return { id: item.id, title: item.title, completed: !!item.completed }; }); initialSubtaskIds = modalSubtasks.map(function(item) { return item.id; }); renderModalSubtasks(); })
      .catch(function(error) { showFormFeedback('error', error.message); throw error; });
  }

  function saveModalSubtasks(reminderId) {
    var requests = [];
    var currentIds = modalSubtasks.filter(function(item) { return item.id != null; }).map(function(item) { return item.id; });
    initialSubtaskIds.filter(function(id) { return currentIds.indexOf(id) === -1; }).forEach(function(id) {
      requests.push(fetch(apiUrl('subtasks/' + id), { method: 'DELETE' }).then(function(res) { if (!res.ok) throw new Error('Could not remove subtask'); }));
    });
    modalSubtasks.forEach(function(item) {
      var payload = { title: (item.title || '').trim(), completed: !!item.completed };
      if (!payload.title) return;
      var url = item.id ? 'subtasks/' + item.id : 'subtasks';
      requests.push(fetch(apiUrl(url), { method: item.id ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item.id ? payload : Object.assign({ reminder_id: reminderId }, payload)) }).then(function(res) { if (!res.ok) throw new Error('Could not save subtask'); return res.json().catch(function() {}); }).then(function(saved) { if (!item.id && saved && saved.id != null) item.id = saved.id; return saved; }));
    });
    return Promise.all(requests);
  }

  function setVal(id, value) {
      var el = document.getElementById(id);
      if (!el) return;
      el.value = value == null ? '' : value;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function templateHasAdvancedValues(template) {
    var data = template || {};
    return !!(
      data.difficulty ||
      data.points != null ||
      data.estimated_hours != null ||
      data.assigned_by_id != null ||
      (data.tag_ids && data.tag_ids.length) ||
      (data.person_ids && data.person_ids.length) ||
      data.is_recurring ||
      data.rrule ||
      data.follow_up_interval_minutes != null ||
      data.follow_up_duration_minutes != null ||
      data.color
    );
  }

  function collectTemplateData() {
    return {
      title: (document.getElementById('reminder-title').value || '').trim(),
      description: document.getElementById('reminder-description').value || '',
      color: document.getElementById('reminder-color').value || '#000000',
      priority: document.getElementById('reminder-priority').value || 'normal',
      difficulty: document.getElementById('reminder-difficulty').value || null,
      points: document.getElementById('reminder-points').value ? Number(document.getElementById('reminder-points').value) : null,
      estimated_hours: document.getElementById('reminder-estimated-hours').value ? Number(document.getElementById('reminder-estimated-hours').value) : null,
      assigned_by_id: document.getElementById('reminder-assigned-by').value ? Number(document.getElementById('reminder-assigned-by').value) : null,
      tag_ids: getCheckedValues(document.getElementById('reminder-tags-checkboxes')),
      person_ids: getCheckedValues(document.getElementById('reminder-people-checkboxes')),
      is_recurring: !!(document.getElementById('reminder-rrule').value || '').trim(),
      follow_up_interval_minutes: document.getElementById('reminder-followup-interval').value ? Number(document.getElementById('reminder-followup-interval').value) : null,
      follow_up_duration_minutes: document.getElementById('reminder-followup-duration').value ? Number(document.getElementById('reminder-followup-duration').value) : null
    };
  }

  function applyTemplateSelections(template) {
    setCheckedValues(document.getElementById('reminder-tags-checkboxes'), template.tag_ids || []);
    setCheckedValues(document.getElementById('reminder-people-checkboxes'), template.person_ids || []);
    syncSelectionSummaries();
    rememberRecentSelections('recent_people_ids', template.person_ids || []);
    rememberRecentSelections('recent_tag_ids', template.tag_ids || []);
  }

  function applyTemplateData(template) {
    if (!template) return;
    setVal('reminder-title', template.title || '');
    setVal('reminder-description', template.description || '');
    setVal('reminder-color', template.color || '#000000');
    setVal('reminder-priority', template.priority || 'normal');
    setVal('reminder-difficulty', template.difficulty || '');
    setVal('reminder-points', template.points != null ? String(template.points) : '');
    setVal('reminder-estimated-hours', template.estimated_hours != null ? String(template.estimated_hours) : '');
    setVal('reminder-followup-interval', template.follow_up_interval_minutes != null ? String(template.follow_up_interval_minutes) : '');
    setVal('reminder-followup-duration', template.follow_up_duration_minutes != null ? String(template.follow_up_duration_minutes) : '');
    setVal('reminder-rrule', template.rrule || '');
    var etaInput = document.getElementById('reminder-eta');
    if (etaInput) etaInput.value = template.eta ? formatLocalDateTime(new Date(template.eta)) : '';
    var followupToggle = document.getElementById('reminder-followup-enabled');
    if (followupToggle) followupToggle.checked = template.follow_up_interval_minutes != null || template.follow_up_duration_minutes != null;
    applyTemplateSelections(template);
    setAdvancedDetailsOpen(templateHasAdvancedValues(template));
    clearFormFeedback();
  }

  function applyTemplatePreset(name) {
    var preset = builtInReminderTemplates[name];
    if (!preset) return;
    applyTemplateData(preset);
  }

  function renderTemplateButtons() {
    var row = document.getElementById('reminder-template-row');
    if (!row) return;
    var html = [];
    html.push('<button type="button" class="template-btn" data-reminder-template="quick-task">Quick Task</button>');
    html.push('<button type="button" class="template-btn" data-reminder-template="follow-up">Follow-up</button>');
    html.push('<button type="button" class="template-btn" data-reminder-template="deep-work">Deep Work</button>');
    html.push('<button type="button" class="template-btn" data-reminder-template="recurring-check-in">Recurring Check-in</button>');
    if (reminderTemplateCache.length) {
      html.push('<span style="flex-basis:100%;height:0;"></span>');
      reminderTemplateCache.forEach(function(template) {
        html.push('<span class="template-chip"><button type="button" class="template-btn" data-template-id="' + template.id + '" title="Apply template">' + escapeHtml(template.name) + '</button><button type="button" class="template-delete-btn" data-template-delete="' + template.id + '" title="Delete template">×</button></span>');
      });
    } else {
      html.push('<span class="template-empty">No saved templates yet.</span>');
    }
    row.innerHTML = html.join('');
  }

  function loadReminderTemplates() {
    return fetch(apiUrl('reminder-templates'))
      .then(function(res){ if (!res.ok) throw new Error('Failed to fetch templates'); return res.json(); })
      .then(function(templates){
        reminderTemplateCache = templates || [];
        renderTemplateButtons();
      })
      .catch(function(err){
        console.error('Error loading templates:', err);
        reminderTemplateCache = [];
        renderTemplateButtons();
      });
  }

  function applyTemplateById(templateId) {
    var template = reminderTemplateCache.find(function(item) { return String(item.id) === String(templateId); });
    if (template) applyTemplateData(template.data || {});
  }

  function saveCurrentAsTemplate() {
    var name = window.prompt('Template name');
    if (!name) return;
    name = name.trim();
    if (!name) return;
    var payload = { name: name, data: collectTemplateData() };
    var existing = reminderTemplateCache.find(function(item) { return item.name.toLowerCase() === name.toLowerCase(); });
    var url = existing ? ('reminder-templates/' + existing.id) : 'reminder-templates';
    var method = existing ? 'PUT' : 'POST';
    var body = existing ? payload : payload;
    fetch(apiUrl(url), { method: method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      .then(function(res){
        if (!res.ok) throw new Error(existing && res.status === 409 ? 'Template name already exists' : 'Failed to save template');
        return res.json();
      })
      .then(function(){
        return loadReminderTemplates();
      })
      .catch(function(err){
        showFormFeedback('error', 'Template save failed: ' + err.message);
      });
  }

  function deleteTemplateById(templateId) {
    if (!window.confirm('Delete this template?')) return;
    fetch(apiUrl('reminder-templates/' + templateId), { method: 'DELETE' })
      .then(function(res){ if (!res.ok) throw new Error('Failed to delete template'); return res.json(); })
      .then(function(){ return loadReminderTemplates(); })
      .catch(function(err){ showFormFeedback('error', 'Template delete failed: ' + err.message); });
  }

  function escapeHtml(text) {
    var div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
  }

  function getContrastColor(hexColor) {
    var hex = (hexColor || '#000000').replace('#','');
    var r = parseInt(hex.substr(0,2),16), g = parseInt(hex.substr(2,2),16), b = parseInt(hex.substr(4,2),16);
    var lum = (0.299*r + 0.587*g + 0.114*b) / 255;
    return lum > 0.5 ? '#000000' : '#ffffff';
  }

  var rememberKeyPrefix = 'keepup-reminder-modal:';
  var rememberableFields = {
    priority: 'reminder-priority',
    difficulty: 'reminder-difficulty',
    points: 'reminder-points',
    estimated_hours: 'reminder-estimated-hours',
    color: 'reminder-color',
    follow_up_interval_minutes: 'reminder-followup-interval',
    follow_up_duration_minutes: 'reminder-followup-duration'
  };

  function storageGet(key) {
    try { return window.localStorage ? window.localStorage.getItem(key) : null; } catch (e) { return null; }
  }

  function storageSet(key, value) {
    try { if (window.localStorage) window.localStorage.setItem(key, value); } catch (e) {}
  }

  function storageRemove(key) {
    try { if (window.localStorage) window.localStorage.removeItem(key); } catch (e) {}
  }

  function rememberField(name, value) {
    if (value === null || value === undefined || value === '') {
      storageRemove(rememberKeyPrefix + name);
      return;
    }
    storageSet(rememberKeyPrefix + name, String(value));
  }

  function loadRememberedField(name) {
    var value = storageGet(rememberKeyPrefix + name);
    return value === null ? null : value;
  }

  function optionContainerFor(listId) {
    var root = document.getElementById(listId);
    return root ? root.querySelector('.dropdown-options') || root : null;
  }

  function updateSelectionCount(listId) {
    var root = document.getElementById(listId);
    var countNode = document.querySelector('[data-count-for="' + listId + '"]');
    if (!root || !countNode) return;
    var count = root.querySelectorAll('input[type="checkbox"]:checked').length;
    countNode.textContent = String(count);
    countNode.classList.toggle('has-selection', count > 0);
    var toggle = root.closest('.dropdown-group') && root.closest('.dropdown-group').querySelector('.dropdown-toggle');
    var label = toggle && toggle.querySelector('.dropdown-button-label');
    if (toggle && label) {
      if (!label.dataset.defaultLabel) label.dataset.defaultLabel = label.textContent.trim();
      label.textContent = count > 0 ? (label.dataset.defaultLabel + ' (' + count + ')') : label.dataset.defaultLabel;
    }
  }

  function setDropdownFilter(listId, query) {
    var root = document.getElementById(listId);
    if (!root) return;
    var needle = (query || '').trim().toLowerCase();
    root.querySelectorAll('.checkbox-item').forEach(function(item) {
      var text = (item.textContent || '').toLowerCase();
      item.style.display = !needle || text.indexOf(needle) !== -1 ? '' : 'none';
    });
  }

  function getFeedbackNode() {
    return document.getElementById('modal-form-feedback');
  }

  function showFormFeedback(kind, message) {
    var node = getFeedbackNode();
    if (!node) return;
    node.className = 'modal-form-feedback ' + (kind || 'info');
    node.textContent = message || '';
    node.style.display = message ? 'block' : 'none';
  }

  function clearFormFeedback() {
    showFormFeedback('', '');
  }

  function setFieldInvalid(id, message) {
    var field = document.getElementById(id);
    if (!field) return;
    field.setAttribute('aria-invalid', 'true');
    field.classList.add('field-invalid');
    var hint = field.closest('.modal-form-cell') && field.closest('.modal-form-cell').querySelector('.field-hint');
    if (hint && message) hint.textContent = message;
  }

  function clearFieldInvalid(id) {
    var field = document.getElementById(id);
    if (!field) return;
    field.removeAttribute('aria-invalid');
    field.classList.remove('field-invalid');
  }

  function isNonNegativeInteger(value) {
    return value === '' || (/^\d+$/.test(String(value).trim()) && Number(value) >= 0);
  }

  function validateModalForm() {
    var ok = true;
    clearFormFeedback();
    ['reminder-title','reminder-rrule','reminder-points','reminder-estimated-hours','reminder-followup-interval','reminder-followup-duration'].forEach(clearFieldInvalid);

    var title = (document.getElementById('reminder-title').value || '').trim();
    if (!title) {
      setFieldInvalid('reminder-title', 'Title is required');
      ok = false;
    }

    ['reminder-points','reminder-estimated-hours','reminder-followup-interval','reminder-followup-duration'].forEach(function(id) {
      var el = document.getElementById(id);
      if (!el) return;
      if (!isNonNegativeInteger(el.value)) {
        setFieldInvalid(id, 'Use a whole number');
        ok = false;
      }
    });

    var interval = document.getElementById('reminder-followup-interval');
    var duration = document.getElementById('reminder-followup-duration');
    if (interval && interval.value && Number(interval.value) <= 0) {
      setFieldInvalid('reminder-followup-interval', 'Must be greater than 0');
      ok = false;
    }
    if (duration && duration.value && Number(duration.value) <= 0) {
      setFieldInvalid('reminder-followup-duration', 'Must be greater than 0');
      ok = false;
    }

    var rrule = (document.getElementById('reminder-rrule').value || '').trim();
    if (rrule && rrule.indexOf('FREQ=') === -1) {
      setFieldInvalid('reminder-rrule', 'RRULE should include FREQ=...');
      ok = false;
    }

    if (!ok) {
      showFormFeedback('error', 'Please fix the highlighted fields.');
    }
    return ok;
  }

  function syncSelectionSummaries() {
    updateSelectionCount('reminder-people-checkboxes');
    updateSelectionCount('reminder-tags-checkboxes');
  }

  // Load tags/people for modal checkboxes
  function loadTags(containerId, selectedIds) {
    var container = document.getElementById(containerId);
    if (!container) return Promise.resolve();
    return fetch(apiUrl('tags'))
      .then(function(res){ if(!res.ok) throw new Error('Failed to fetch tags'); return res.json(); })
      .then(function(tags){
        var target = optionContainerFor(containerId);
        if (!target) return;
        var ordered = sortByRecentFirst(tags, getRecentIds('recent_tag_ids'), selectedIds || getCheckedValues(document.getElementById(containerId)));
        target.innerHTML = ordered.map(function(tag){
          return '<label class="checkbox-item"><input type="checkbox" value="'+ tag.id +'"><span>'+ escapeHtml(tag.name) +'</span></label>';
        }).join('');
        updateSelectionCount(containerId);
      })
      .catch(function(err){ console.error('Error loading tags:', err); container.innerHTML = '<div class="error">Failed to load tags</div>'; });
  }

  function loadPeople(containerId, selectedIds) {
    var container = document.getElementById(containerId);
    if (!container) return Promise.resolve();
    return fetch(apiUrl('people'))
      .then(function(res){ if(!res.ok) throw new Error('Failed to fetch people'); return res.json(); })
      .then(function(people){
        var target = optionContainerFor(containerId);
        if (!target) return;
        var ordered = sortByRecentFirst(people, getRecentIds('recent_people_ids'), selectedIds || getCheckedValues(document.getElementById(containerId)));
        target.innerHTML = ordered.map(function(person){
          return '<label class="checkbox-item"><input type="checkbox" value="'+ person.id +'"><span>'+ escapeHtml(person.name) +'</span></label>';
        }).join('');
        updateSelectionCount(containerId);
      })
      .catch(function(err){ console.error('Error loading people:', err); container.innerHTML = '<div class="error">Failed to load people</div>'; });
  }

  function loadPeopleSelect(selectId) {
    var select = document.getElementById(selectId);
    if (!select) return Promise.resolve();
    var currentValue = select.value;
    return fetch(apiUrl('people'))
      .then(function(res){ if(!res.ok) throw new Error('Failed to fetch people'); return res.json(); })
      .then(function(people){
        var options = ['<option value="">Unassigned</option>'];
        for (var i = 0; i < people.length; i++) {
          options.push('<option value="' + people[i].id + '">' + escapeHtml(people[i].name) + '</option>');
        }
        select.innerHTML = options.join('');
        select.value = currentValue || '';
      })
      .catch(function(err){ console.error('Error loading people select:', err); select.innerHTML = '<option value="">Failed to load people</option>'; });
  }

  function attachNumberPresets() {
    var groups = document.querySelectorAll('.field-pills[data-number-target]');
    Array.prototype.forEach.call(groups, function(group) {
      if (group.__handlerAttached) return;
      var targetId = group.getAttribute('data-number-target');
      var target = document.getElementById(targetId);
      if (!target) return;

      Array.prototype.forEach.call(group.querySelectorAll('.pill-btn'), function(btn) {
        if (btn.__handlerAttached) return;
        btn.addEventListener('click', function() {
          if (btn.getAttribute('data-number-clear') === 'true') {
            target.value = '';
          } else {
            target.value = btn.getAttribute('data-number-value') || '';
          }
          target.dispatchEvent(new Event('input', { bubbles: true }));
          target.dispatchEvent(new Event('change', { bubbles: true }));
        });
        btn.__handlerAttached = true;
      });

      group.__handlerAttached = true;
    });
  }

  function setAdvancedDetailsOpen(open) {
    var details = document.getElementById('modal-followup-details');
    var enabled = document.getElementById('reminder-followup-enabled');
    if (details && enabled) details.open = !!open && enabled.checked;
  }

  function setTemplateManagerVisible(visible) {
    var header = document.getElementById('template-manager-header');
    var row = document.getElementById('reminder-template-row');
    if (header) header.style.display = 'flex';
    if (row) row.style.display = 'flex';
  }

  function reminderHasAdvancedValues(reminder) {
    return !!(
      (reminder && reminder.difficulty) ||
      (reminder && reminder.points != null) ||
      (reminder && reminder.estimated_hours != null) ||
      (reminder && reminder.assigned_by_id != null) ||
      (reminder && reminder.tag_ids && reminder.tag_ids.length) ||
      (reminder && reminder.person_ids && reminder.person_ids.length) ||
      (reminder && reminder.follow_up_interval_minutes != null) ||
      (reminder && reminder.follow_up_duration_minutes != null)
    );
  }

  var ReminderModalLogic = {
    editingReminderId: null,
    onEditSaved: null,
    mode: 'add',
    dateTimeInitialized: false
  };

  var completionModalContext = null;
  function closeCompletionModal(cancelled) {
    if (cancelled && completionModalContext && completionModalContext.pending) return;
    var modal = document.getElementById('complete-reminder-modal');
    if (modal) modal.style.display = 'none';
    if (completionModalContext && completionModalContext.escapeHandler) {
      document.removeEventListener('keydown', completionModalContext.escapeHandler);
    }
    var context = completionModalContext;
    completionModalContext = null;
    if (cancelled && context && typeof context.onCancel === 'function') context.onCancel();
  }

  ReminderModalLogic.openCompletion = function(reminderId, parentTitle, onConfirm, onCancel) {
    var modal = document.getElementById('complete-reminder-modal');
    var select = document.getElementById('completion-person-select');
    var confirmButton = document.getElementById('confirm-reminder-completion');
    var cancelButton = document.getElementById('cancel-reminder-completion');
    var feedback = document.getElementById('completion-modal-feedback');
    var subtaskSection = document.getElementById('completion-subtasks-section');
    var parentCheckbox = document.getElementById('completion-parent-checkbox');
    var parentLabel = document.getElementById('completion-parent-toggle-label');
    var subtaskList = document.getElementById('completion-subtasks-list');
    if (!modal || !select || !confirmButton || !cancelButton || !feedback || !subtaskSection || !parentCheckbox || !parentLabel || !subtaskList) {
      return Promise.reject(new Error('Completion modal markup is incomplete'));
    }

    if (completionModalContext) closeCompletionModal(true);
    feedback.textContent = '';
    feedback.className = 'modal-form-feedback';
    feedback.style.display = 'none';
    select.innerHTML = '<option value="">Choose a person...</option><option value="0">No person — complete without points</option>';
    subtaskList.innerHTML = '';
    subtaskSection.style.display = 'none';
    parentCheckbox.checked = false;
    parentCheckbox.indeterminate = false;
    parentLabel.textContent = parentTitle ? String(parentTitle) + ' (all subtasks)' : 'Complete parent reminder and all subtasks';
    confirmButton.disabled = true;
    cancelButton.disabled = false;
    modal.style.display = 'flex';

    var context = {
      onConfirm: onConfirm,
      onCancel: onCancel,
      escapeHandler: null,
      pending: false,
      subtasks: [],
      subtasksLoaded: false
    };
    completionModalContext = context;

    function syncSubtaskSelection() {
      var checkboxes = Array.prototype.slice.call(subtaskList.querySelectorAll('.completion-subtask-checkbox'));
      parentCheckbox.checked = checkboxes.length > 0 && checkboxes.every(function(checkbox) { return checkbox.checked; });
      parentCheckbox.indeterminate = false;
      confirmButton.disabled = select.value === '' || !context.subtasksLoaded;
    }

    select.onchange = syncSubtaskSelection;
    parentCheckbox.onchange = function() {
      var selected = parentCheckbox.checked;
      subtaskList.querySelectorAll('.completion-subtask-checkbox').forEach(function(checkbox) {
        checkbox.checked = selected;
      });
      syncSubtaskSelection();
    };

    confirmButton.onclick = async function() {
      if (completionModalContext !== context || select.value === '' || !context.subtasksLoaded) return;
      var completedById = Number(select.value) || 0;
      var selectedSubtaskIds = Array.prototype.slice.call(subtaskList.querySelectorAll('.completion-subtask-checkbox:checked'))
        .map(function(checkbox) { return Number(checkbox.value); });
      confirmButton.disabled = true;
      cancelButton.disabled = true;
      context.pending = true;
      feedback.className = 'modal-form-feedback info';
      feedback.textContent = 'Completing reminder...';
      feedback.style.display = 'block';
      try {
        if (typeof context.onConfirm === 'function') {
          await context.onConfirm(completedById, selectedSubtaskIds, context.subtasks.length > 0);
        }
        if (completionModalContext === context) closeCompletionModal(false);
      } catch (error) {
        if (completionModalContext !== context) return;
        context.pending = false;
        feedback.className = 'modal-form-feedback error';
        feedback.textContent = error && error.message ? error.message : 'Could not complete reminder.';
        feedback.style.display = 'block';
        syncSubtaskSelection();
        cancelButton.disabled = false;
      }
    };
    cancelButton.onclick = function() { closeCompletionModal(true); };
    modal.onclick = function(event) { if (event.target === modal) closeCompletionModal(true); };
    context.escapeHandler = function(event) {
      if (event.key === 'Escape' && completionModalContext === context) closeCompletionModal(true);
    };
    document.addEventListener('keydown', context.escapeHandler);

    var peoplePromise = fetch(apiUrl('people'))
      .then(function(response) {
        if (!response.ok) throw new Error('Could not load people. You can still complete without awarding points.');
        return response.json();
      })
      .then(function(people) {
        if (completionModalContext !== context) return;
        (people || []).forEach(function(person) {
          var option = document.createElement('option');
          option.value = String(person.id);
          option.textContent = person.name;
          select.appendChild(option);
        });
        syncSubtaskSelection();
      })
      .catch(function(error) {
        if (completionModalContext !== context) return;
        feedback.className = 'modal-form-feedback error';
        feedback.textContent = error.message || 'Could not load people.';
        feedback.style.display = 'block';
      });

    var subtasksPromise = fetch(apiUrl('reminders/' + encodeURIComponent(reminderId) + '/subtasks'))
      .then(function(response) {
        if (!response.ok) throw new Error('Could not load reminder subtasks.');
        return response.json();
      })
      .then(function(subtasks) {
        if (completionModalContext !== context) return;
        context.subtasks = Array.isArray(subtasks) ? subtasks : [];
        context.subtasks.forEach(function(subtask) {
          var label = document.createElement('label');
          label.className = 'completion-subtask-item';
          var checkbox = document.createElement('input');
          checkbox.type = 'checkbox';
          checkbox.className = 'completion-subtask-checkbox';
          checkbox.value = String(subtask.id);
          checkbox.checked = Boolean(subtask.completed);
          checkbox.addEventListener('change', syncSubtaskSelection);
          var title = document.createElement('span');
          title.textContent = subtask.title;
          label.appendChild(checkbox);
          label.appendChild(title);
          subtaskList.appendChild(label);
        });
        subtaskSection.style.display = context.subtasks.length ? 'block' : 'none';
        context.subtasksLoaded = true;
        syncSubtaskSelection();
      })
      .catch(function(error) {
        if (completionModalContext !== context) return;
        context.subtasksLoaded = false;
        confirmButton.disabled = true;
        feedback.className = 'modal-form-feedback error';
        feedback.textContent = error.message || 'Could not load reminder subtasks.';
        feedback.style.display = 'block';
      });

    return Promise.all([peoplePromise, subtasksPromise]);
  };

  // Comprehensive datetime menu setup (moved from page scripts)
  var mainModalDateTimeInitialized = false;
  var eventListeners = {};

  function setupDateTimeMenu() {
    if (mainModalDateTimeInitialized) return;
    mainModalDateTimeInitialized = true;
    
    var dateTimeBtn = document.getElementById('date-time-btn-main');
    var dateTimeDropdown = document.getElementById('date-time-dropdown-main');
    var dateInput = document.getElementById('quick-add-date-main');
    var timeInput = document.getElementById('quick-add-time-main');
    var clearBtn = document.getElementById('clear-date-time-btn-main');
    
    if (!dateTimeBtn || !dateTimeDropdown || !dateInput || !timeInput || !clearBtn) return;

    function updateMainModalDateTimeButtonAppearance() {
      if (dateInput.value || timeInput.value) {
        dateTimeBtn.style.background = 'var(--accent-color)';
        dateTimeBtn.style.color = getContrastColor(getComputedStyle(document.documentElement).getPropertyValue('--accent-color'));
        var displayText = '';
        if (dateInput.value) {
          var parts = dateInput.value.split('-').map(Number);
          var d = new Date(parts[0], parts[1]-1, parts[2]);
          displayText = d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
        }
        if (timeInput.value) {
          var t = timeInput.value.split(':');
          var date = dateInput.value ? new Date(dateInput.value.split('-').map(Number)[0], dateInput.value.split('-').map(Number)[1]-1, dateInput.value.split('-').map(Number)[2]) : new Date();
          date.setHours(parseInt(t[0],10), parseInt(t[1],10));
          var timeDisplay = date.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit', hour12: true });
          displayText = displayText ? (displayText + ' ' + timeDisplay) : timeDisplay;
        }
        dateTimeBtn.textContent = displayText || '📅';
      } else {
        dateTimeBtn.style.background = 'var(--panel-bg)';
        dateTimeBtn.style.color = 'var(--panel-fg)';
        dateTimeBtn.textContent = '📅';
      }
    }

    // Toggle dropdown
    eventListeners.btnClick = function(e) {
      e.stopPropagation();
      var isOpen = dateTimeDropdown.style.display === 'block';
      dateTimeDropdown.style.display = isOpen ? 'none' : 'block';
      dateTimeBtn.classList.toggle('active', !isOpen);
    };
    dateTimeBtn.addEventListener('click', eventListeners.btnClick);

    // Close dropdown when clicking outside
    eventListeners.documentClick = function(e) {
      if (!dateTimeBtn.contains(e.target) && !dateTimeDropdown.contains(e.target)) {
        dateTimeDropdown.style.display = 'none';
        dateTimeBtn.classList.remove('active');
      }
    };
    document.addEventListener('click', eventListeners.documentClick);

    // Clear button
    eventListeners.clearBtnClick = function() {
      dateInput.value = '';
      timeInput.value = '';
      dateTimeDropdown.querySelectorAll('.quick-date-btn, .quick-time-btn').forEach(function(b){ b.classList.remove('selected'); });
      updateMainModalDateTimeButtonAppearance();
    };
    clearBtn.addEventListener('click', eventListeners.clearBtnClick);

    // Quick date buttons
    dateTimeDropdown.querySelectorAll('.quick-date-btn').forEach(function(btn) {
      var listener = function() {
        if (btn.hasAttribute('data-days')) {
          var days = parseInt(btn.getAttribute('data-days'),10);
          var d = new Date(); d.setDate(d.getDate() + days);
          dateInput.value = formatLocalDate(d);
        } else if (btn.hasAttribute('data-weekday')) {
          var weekday = parseInt(btn.getAttribute('data-weekday'),10);
          var d2 = new Date(); d2.setDate(d2.getDate() + ((7 + weekday - d2.getDay()) % 7));
          dateInput.value = formatLocalDate(d2);
        }
        dateTimeDropdown.querySelectorAll('.quick-date-btn').forEach(function(b){ b.classList.remove('selected'); });
        btn.classList.add('selected');
        handleDueDateChange();
        updateMainModalDateTimeButtonAppearance();
      };
      btn.addEventListener('click', listener);
      eventListeners.quickDateBtns = eventListeners.quickDateBtns || [];
      eventListeners.quickDateBtns.push({ element: btn, listener: listener });
    });

    // Quick time buttons (relative time)
    dateTimeDropdown.querySelectorAll('.quick-time-btn[data-minutes]').forEach(function(btn) {
      var listener = function() {
        var mins = parseInt(btn.getAttribute('data-minutes'),10);
        var now = new Date(); now.setMinutes(now.getMinutes() + mins);
        timeInput.value = now.toTimeString().slice(0,5);
        dateTimeDropdown.querySelectorAll('.quick-time-btn').forEach(function(b){ b.classList.remove('selected'); });
        btn.classList.add('selected');
        handleDueDateChange();
        updateMainModalDateTimeButtonAppearance();
      };
      btn.addEventListener('click', listener);
      eventListeners.quickTimeBtns = eventListeners.quickTimeBtns || [];
      eventListeners.quickTimeBtns.push({ element: btn, listener: listener });
    });

    // Common time buttons (absolute time)
    dateTimeDropdown.querySelectorAll('.quick-time-btn[data-time]').forEach(function(btn) {
      var listener = function() {
        timeInput.value = btn.getAttribute('data-time');
        dateTimeDropdown.querySelectorAll('.quick-time-btn').forEach(function(b){ b.classList.remove('selected'); });
        btn.classList.add('selected');
        handleDueDateChange();
        updateMainModalDateTimeButtonAppearance();
      };
      btn.addEventListener('click', listener);
      eventListeners.quickTimeBtns = eventListeners.quickTimeBtns || [];
      eventListeners.quickTimeBtns.push({ element: btn, listener: listener });
    });

    // Date/time input change listeners
    eventListeners.dateInputChange = function() {
      handleDueDateChange();
      updateMainModalDateTimeButtonAppearance();
    };
    eventListeners.timeInputChange = function() {
      handleDueDateChange();
      updateMainModalDateTimeButtonAppearance();
    };
    
    dateInput.addEventListener('change', eventListeners.dateInputChange);
    timeInput.addEventListener('change', eventListeners.timeInputChange);

    // Store event listeners for cleanup
    window.mainModalDateTimeEventListeners = eventListeners;
    
    updateMainModalDateTimeButtonAppearance();
  }

  function cleanupMainModalDateTimeMenu() {
    if (!window.mainModalDateTimeEventListeners) return;
    
    var listeners = window.mainModalDateTimeEventListeners;
    var dateTimeBtn = document.getElementById('date-time-btn-main');
    var clearBtn = document.getElementById('clear-date-time-btn-main');
    var dateInput = document.getElementById('quick-add-date-main');
    var timeInput = document.getElementById('quick-add-time-main');
    
    if (dateTimeBtn && listeners.btnClick) {
      dateTimeBtn.removeEventListener('click', listeners.btnClick);
    }
    if (listeners.documentClick) {
      document.removeEventListener('click', listeners.documentClick);
    }
    if (clearBtn && listeners.clearBtnClick) {
      clearBtn.removeEventListener('click', listeners.clearBtnClick);
    }
    if (dateInput && listeners.dateInputChange) {
      dateInput.removeEventListener('change', listeners.dateInputChange);
    }
    if (timeInput && listeners.timeInputChange) {
      timeInput.removeEventListener('change', listeners.timeInputChange);
    }
    
    // Clean up quick button listeners
    (listeners.quickDateBtns || []).forEach(function(o){ if (o.element) o.element.removeEventListener('click', o.listener); });
    (listeners.quickTimeBtns || []).forEach(function(o){ if (o.element) o.element.removeEventListener('click', o.listener); });
    
    window.mainModalDateTimeEventListeners = null;
    mainModalDateTimeInitialized = false;
  }

  // Apply configured defaults only while creating a new reminder.
  var isLoadingFollowupSettings = false;
  async function loadDefaultFollowupSettings() {
    if (isLoadingFollowupSettings) return;
    var intervalInput = document.getElementById('reminder-followup-interval');
    var durationInput = document.getElementById('reminder-followup-duration');
    if (!intervalInput || !durationInput) return;
    isLoadingFollowupSettings = true;
    try {
      var res = await fetch(apiUrl('settings'));
      if (!res.ok) throw new Error('Failed to fetch settings');
      var settings = await res.json();
      var settingsMap = {};
      for (var i = 0; i < settings.length; i++) settingsMap[settings[i].key] = settings[i];
      var defaultEnabled = settingsMap['default_followup_enabled'] && settingsMap['default_followup_enabled'].value === 'true';
      var defaultInterval = settingsMap['default_followup_interval_minutes'] && settingsMap['default_followup_interval_minutes'].value;
      var defaultDuration = settingsMap['default_followup_duration_minutes'] && settingsMap['default_followup_duration_minutes'].value;
      if (!defaultEnabled || (!defaultInterval && !defaultDuration)) return;
      var toggle = document.getElementById('reminder-followup-enabled');
      if ((toggle && toggle.checked) || intervalInput.value || durationInput.value) return;
      intervalInput.value = defaultInterval || '';
      durationInput.value = defaultDuration || '';
      if (toggle) toggle.checked = true;
      setAdvancedDetailsOpen(true);
    } catch (err) {
      console.error('Error loading default followup settings:', err);
    } finally {
      isLoadingFollowupSettings = false;
    }
  }

  function showReminderMeta(createdAt, parsedText) {
    var metaRow = document.querySelector('#add-reminder-modal .reminder-meta-row');
    var createdCell = document.getElementById('reminder-created-date') && document.getElementById('reminder-created-date').closest('.reminder-meta-cell');
    var parserCell = document.getElementById('reminder-parser-input') && document.getElementById('reminder-parser-input').closest('.reminder-meta-cell');
    var show = false;
    if (createdAt) { document.getElementById('reminder-created-date').value = createdAt; if (createdCell) createdCell.style.display = ''; show = true; } else if (createdCell) { createdCell.style.display = 'none'; }
    if (parsedText) { document.getElementById('reminder-parser-input').value = parsedText; if (parserCell) parserCell.style.display = ''; show = true; } else if (parserCell) { parserCell.style.display = 'none'; }
    if (metaRow) metaRow.style.display = show ? 'grid' : 'none';
  }

  function syncModalFooterMode() {
    var submit = document.getElementById('modal-submit-btn');
    if (submit) submit.textContent = ReminderModalLogic.mode === 'edit' ? 'Save Changes' : 'Add Reminder';
    var titleEl = document.getElementById('modal-title');
    if (titleEl) titleEl.textContent = ReminderModalLogic.mode === 'edit' ? 'Edit Reminder' : 'Add Reminder';
  }

  function applyReminderFormValues(reminder) {
    document.getElementById('reminder-title').value = reminder.title || '';
    document.getElementById('reminder-description').value = reminder.description || '';
    document.getElementById('reminder-parsed-text').value = reminder.parsed_text || '';
    document.getElementById('reminder-color').value = reminder.color || '#000000';
    document.getElementById('reminder-priority').value = reminder.priority || 'normal';
    document.getElementById('reminder-difficulty').value = reminder.difficulty || '';
    document.getElementById('reminder-points').value = reminder.points != null ? reminder.points : '';
    document.getElementById('reminder-estimated-hours').value = reminder.estimated_hours != null ? reminder.estimated_hours : '';
    document.getElementById('reminder-assigned-by').value = reminder.assigned_by_id != null ? String(reminder.assigned_by_id) : '';
    document.getElementById('reminder-rrule').value = reminder.rrule || '';
    var etaInput = document.getElementById('reminder-eta');
    if (etaInput) etaInput.value = reminder.eta ? formatLocalDateTime(new Date(reminder.eta)) : '';
    document.getElementById('reminder-followup-interval').value = reminder.follow_up_interval_minutes || '';
    document.getElementById('reminder-followup-duration').value = reminder.follow_up_duration_minutes || '';
    var followupToggle = document.getElementById('reminder-followup-enabled');
    if (followupToggle) followupToggle.checked = reminder.follow_up_interval_minutes != null || reminder.follow_up_duration_minutes != null;
  }

  function updateDropdownCounts() {
    updateSelectionCount('reminder-people-checkboxes');
    updateSelectionCount('reminder-tags-checkboxes');
  }

  function applyRememberedDefaults() {
    Object.keys(rememberableFields).forEach(function(field) {
      var input = document.getElementById(rememberableFields[field]);
      var saved = loadRememberedField(field);
      if (input && saved !== null && saved !== undefined && input.value === '') {
        input.value = saved;
      }
    });
  }

  function rememberCurrentValues() {
    Object.keys(rememberableFields).forEach(function(field) {
      var input = document.getElementById(rememberableFields[field]);
      if (input) rememberField(field, input.value);
    });
  }

  function wireDropdownSearches() {
    document.querySelectorAll('.dropdown-filter').forEach(function(input) {
      if (input.__handlerAttached) return;
      input.addEventListener('input', function() {
        var targetId = input.getAttribute('data-filter-target');
        setDropdownFilter(targetId, input.value);
      });
      input.addEventListener('click', function(e) { e.stopPropagation(); });
      input.__handlerAttached = true;
    });
  }

  ReminderModalLogic.openAdd = function(options) {
    ReminderModalLogic.mode = 'add';
    ReminderModalLogic.onEditSaved = (options && typeof options.onSaved === 'function') ? options.onSaved : null;
    
    syncModalFooterMode();
    clearFormFeedback();
    
    // Reset form
    var form = document.getElementById('add-reminder-form');
    if (form) form.reset();
    applyRememberedDefaults();
    
    // Clear meta
    showReminderMeta(null, null);
    
    // Clear date/time
    var dateInput = document.getElementById('quick-add-date-main');
    var timeInput = document.getElementById('quick-add-time-main');
    if (dateInput) dateInput.value = '';
    if (timeInput) timeInput.value = '';
    
    // Clear followup fields
    var intervalInput = document.getElementById('reminder-followup-interval');
    var durationInput = document.getElementById('reminder-followup-duration');
    if (intervalInput) intervalInput.value = '';
    if (durationInput) durationInput.value = '';
    modalSubtasks = [];
    initialSubtaskIds = [];
    renderModalSubtasks();
    setAdvancedDetailsOpen(false);
    setTemplateManagerVisible(false);
    
    // Load tags/people and show modal
    Promise.all([
      loadTags('reminder-tags-checkboxes'),
      loadPeople('reminder-people-checkboxes'),
      loadPeopleSelect('reminder-assigned-by'),
      loadReminderTemplates(),
      loadDefaultFollowupSettings()
    ]).then(function() {
      var modal = document.getElementById('add-reminder-modal');
      if (modal) {
        modal.style.display = 'flex';
        console.log('Modal opened for add mode');
      } else {
        console.error('Modal element not found!');
      }
      
      // Attach form handlers (if not already attached)
      attachModalHandlers();
      
      // Clean up existing event listeners before re-initializing
      cleanupMainModalDateTimeMenu();
      setupDateTimeMenu();
      
      attachNumberPresets();
      wireDropdownSearches();
      updateDropdownCounts();
      if (form && typeof form.querySelector === 'function') {
        var titleField = form.querySelector('#reminder-title');
        if (titleField) setTimeout(function(){ titleField.focus(); }, 0);
      }
    });
  };

  // Pre-fill the add reminder modal with parsed data (moved from script.js)
  ReminderModalLogic.prefillAddReminderModal = function(reminder) {
    applyReminderFormValues(reminder);
    setAdvancedDetailsOpen(reminderHasAdvancedValues(reminder));
    
    // Set new date/time fields
    var dateInput = document.getElementById('quick-add-date-main');
    var timeInput = document.getElementById('quick-add-time-main');
    if (reminder.due_date && dateInput && timeInput) {
      var dt = new Date(reminder.due_date);
      dateInput.value = formatLocalDate(dt);
      timeInput.value = dt.toTimeString().slice(0,5);
    } else if (dateInput && timeInput) {
      dateInput.value = '';
      timeInput.value = '';
    }
    
    // Reload checkboxes and set checked for tags/people
        loadTags('reminder-tags-checkboxes', reminder.tag_ids || []).then(function() {
      setCheckedValues(document.getElementById('reminder-tags-checkboxes'), reminder.tag_ids || []);
      updateDropdownCounts();
    });
    loadPeople('reminder-people-checkboxes', reminder.person_ids || []).then(function() {
      setCheckedValues(document.getElementById('reminder-people-checkboxes'), reminder.person_ids || []);
      updateDropdownCounts();
    });
    loadPeopleSelect('reminder-assigned-by');
    loadReminderTemplates();
    updateDropdownCounts();
    
    // Show meta fields
    showReminderMeta(reminder.created_at, reminder.parsed_text);
  };


  ReminderModalLogic.openEdit = function(id, options) {
    ReminderModalLogic.mode = 'edit';
    ReminderModalLogic.onEditSaved = (options && typeof options.onSaved === 'function') ? options.onSaved : null;
    
    syncModalFooterMode();
    clearFormFeedback();
    
    fetch(apiUrl('reminders/' + id))
      .then(function(res){ return res.json(); })
      .then(function(reminder){
        ReminderModalLogic.editingReminderId = id;
        
        // Populate form fields
        applyReminderFormValues(reminder);
        setAdvancedDetailsOpen(reminderHasAdvancedValues(reminder));
        setTemplateManagerVisible(true);
        
        var dateInput = document.getElementById('quick-add-date-main');
        var timeInput = document.getElementById('quick-add-time-main');
        if (reminder.due_date && dateInput && timeInput) {
          var dt = new Date(reminder.due_date);
          dateInput.value = formatLocalDate(dt);
          timeInput.value = dt.toTimeString().slice(0,5);
        } else if (dateInput && timeInput) {
          dateInput.value = '';
          timeInput.value = '';
        }
        
        return Promise.all([
          loadTags('reminder-tags-checkboxes').then(function(){ 
            setCheckedValues(document.getElementById('reminder-tags-checkboxes'), (reminder.tags || []).map(function(t){return t.id;})); 
            updateDropdownCounts();
          }),
          loadPeople('reminder-people-checkboxes').then(function(){ 
            setCheckedValues(document.getElementById('reminder-people-checkboxes'), (reminder.people || []).map(function(p){return p.id;})); 
            updateDropdownCounts();
          }),
          loadPeopleSelect('reminder-assigned-by').then(function(){
            var assignedBy = document.getElementById('reminder-assigned-by');
            if (assignedBy) assignedBy.value = reminder.assigned_by_id != null ? String(reminder.assigned_by_id) : '';
          }),
          loadModalSubtasks(id),
          loadReminderTemplates()
        ]).then(function(){ return reminder; });
      })
      .then(function(reminder){
        var modal = document.getElementById('add-reminder-modal');
        if (modal) {
          modal.style.display = 'flex';
          console.log('Modal opened for edit mode');
        } else {
          console.error('Modal element not found for edit!');
        }
        
        // Attach form handlers (if not already attached)
        attachModalHandlers();
        
        // Clean up existing event listeners and reinitialize for edit modal
        cleanupMainModalDateTimeMenu();
        setupDateTimeMenu();
        
        // Update datetime button appearance after menu is initialized
        setTimeout(function() {
          var dateTimeBtn = document.getElementById('date-time-btn-main');
          var dateInput = document.getElementById('quick-add-date-main');
          var timeInput = document.getElementById('quick-add-time-main');
          if (dateTimeBtn && (dateInput.value || timeInput.value)) {
            dateTimeBtn.style.background = 'var(--accent-color)';
            dateTimeBtn.style.color = getContrastColor(getComputedStyle(document.documentElement).getPropertyValue('--accent-color'));
          } else if (dateTimeBtn) {
            dateTimeBtn.style.background = 'var(--panel-bg)';
            dateTimeBtn.style.color = 'var(--panel-fg)';
            dateTimeBtn.textContent = '📅';
          }
        }, 100);
        
        showReminderMeta(reminder.created_at, reminder.parsed_text);

        attachNumberPresets();
        wireDropdownSearches();
        updateDropdownCounts();
        var titleField = document.getElementById('reminder-title');
        if (titleField) setTimeout(function(){ titleField.focus(); }, 0);
      })
      .catch(function(err){ console.error('Error loading reminder for edit:', err); alert('Error loading reminder: ' + err.message); });
  };

  ReminderModalLogic.closeEdit = function() {
    var modal = document.getElementById('add-reminder-modal');
    if (modal) modal.style.display = 'none';
    ReminderModalLogic.editingReminderId = null;
    var form = document.getElementById('add-reminder-form');
    if (form) form.reset();
    var tags = document.getElementById('reminder-tags-checkboxes'); if (tags) tags.innerHTML='';
    var ppl = document.getElementById('reminder-people-checkboxes'); if (ppl) ppl.innerHTML='';
    var parsed = document.getElementById('reminder-parsed-text'); if (parsed) parsed.value='';
    var rrule = document.getElementById('reminder-rrule'); if (rrule) rrule.value='';
    var eta = document.getElementById('reminder-eta'); if (eta) eta.value='';
    var fui = document.getElementById('reminder-followup-interval'); if (fui) fui.value='';
    var fud = document.getElementById('reminder-followup-duration'); if (fud) fud.value='';
    setAdvancedDetailsOpen(false);
    setTemplateManagerVisible(true);
    clearFormFeedback();
    ['reminder-title','reminder-rrule','reminder-points','reminder-estimated-hours','reminder-followup-interval','reminder-followup-duration'].forEach(clearFieldInvalid);
    
    // Clean up datetime event listeners
    cleanupMainModalDateTimeMenu();
  };

  function onModalSubmit(e) {
    e.preventDefault();
    if (!validateModalForm()) return;
    console.log('Form submitted, mode:', ReminderModalLogic.mode);
    var dateInput = document.getElementById('quick-add-date-main');
    var timeInput = document.getElementById('quick-add-time-main');
    var dueDate = null;
    if (dateInput || timeInput) {
      dueDate = buildDueDateFromInputs(dateInput && dateInput.value, timeInput && timeInput.value);
    }
    
    var followupsEnabled = document.getElementById('reminder-followup-enabled').checked;
    var data = {
      title: document.getElementById('reminder-title').value,
      description: document.getElementById('reminder-description').value,
      parsed_text: document.getElementById('reminder-parsed-text').value || null,
      due_date: dueDate,
      eta: (document.getElementById('reminder-eta').value ? new Date(document.getElementById('reminder-eta').value).toISOString() : null),
      color: document.getElementById('reminder-color').value,
      priority: document.getElementById('reminder-priority').value,
      difficulty: document.getElementById('reminder-difficulty').value || null,
      points: document.getElementById('reminder-points').value ? Number(document.getElementById('reminder-points').value) : null,
      estimated_hours: document.getElementById('reminder-estimated-hours').value ? Number(document.getElementById('reminder-estimated-hours').value) : null,
      assigned_by_id: document.getElementById('reminder-assigned-by').value ? Number(document.getElementById('reminder-assigned-by').value) : null,
      tag_ids: getCheckedValues(document.getElementById('reminder-tags-checkboxes')),
      person_ids: getCheckedValues(document.getElementById('reminder-people-checkboxes')),
      is_recurring: !!(document.getElementById('reminder-rrule').value || '').trim(),
      rrule: document.getElementById('reminder-rrule').value,
      follow_up_interval_minutes: followupsEnabled && document.getElementById('reminder-followup-interval').value ? Number(document.getElementById('reminder-followup-interval').value) : null,
      follow_up_duration_minutes: followupsEnabled && document.getElementById('reminder-followup-duration').value ? Number(document.getElementById('reminder-followup-duration').value) : null,
      timezone: getBrowserTimezone()
    };
    
    if (!data.parsed_text || data.parsed_text.trim() === '') data.parsed_text = null;
    if (data.follow_up_interval_minutes === 0) data.follow_up_interval_minutes = null;
    if (data.follow_up_duration_minutes === 0) data.follow_up_duration_minutes = null;
    rememberRecentSelections('recent_people_ids', data.person_ids || []);
    rememberRecentSelections('recent_tag_ids', data.tag_ids || []);
    
    var url = ReminderModalLogic.mode === 'edit' ? ('reminders/' + ReminderModalLogic.editingReminderId) : 'reminders';
    var method = ReminderModalLogic.mode === 'edit' ? 'PUT' : 'POST';
    
    fetch(apiUrl(url), { method: method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })
      .then(function(res){ if (!res.ok) throw new Error('Failed to save reminder'); return res.json(); })
      .then(function(savedReminder){
        var reminderId = ReminderModalLogic.editingReminderId || (savedReminder && savedReminder.id);
        if (!reminderId) throw new Error('Reminder saved, but its ID was not returned; subtasks were not saved.');
        ReminderModalLogic.editingReminderId = reminderId;
        return saveModalSubtasks(reminderId).then(function() { return savedReminder; });
      })
      .then(function(){
        rememberCurrentValues();
        ReminderModalLogic.closeEdit();
        try { document.dispatchEvent(new CustomEvent('reminder-edited')); } catch (e) {}
        if (typeof ReminderModalLogic.onEditSaved === 'function') ReminderModalLogic.onEditSaved();
      })
      .catch(function(err){ showFormFeedback('error', 'Save failed: ' + err.message); });
  }

  function attachModalHandlers() {
    // Form submit
    var form = document.getElementById('add-reminder-form');
    if (form && !form.__handlerAttached) {
      form.addEventListener('submit', onModalSubmit);
      form.__handlerAttached = true;
      console.log('Form submit handler attached');
    } else if (form) {
      console.log('Form submit handler already attached');
    } else {
      console.error('Form element not found!');
    }
    
    // Close button
    var closeBtn = document.getElementById('close-add-reminder');
    if (closeBtn && !closeBtn.__handlerAttached) {
      closeBtn.addEventListener('click', function(){ ReminderModalLogic.closeEdit(); });
      closeBtn.__handlerAttached = true;
    }

    var cancelBtn = document.getElementById('cancel-add-reminder');
    if (cancelBtn && !cancelBtn.__handlerAttached) {
      cancelBtn.addEventListener('click', function(){ ReminderModalLogic.closeEdit(); });
      cancelBtn.__handlerAttached = true;
    }

    var addSubtaskBtn = document.getElementById('add-reminder-subtask');
    var subtaskInput = document.getElementById('reminder-subtask-input');
    if (addSubtaskBtn && !addSubtaskBtn.__handlerAttached) {
      var addSubtask = function() {
        var title = (subtaskInput.value || '').trim();
        if (!title) return;
        modalSubtasks.push({ id: null, title: title, completed: false });
        subtaskInput.value = '';
        renderModalSubtasks();
        subtaskInput.focus();
      };
      addSubtaskBtn.addEventListener('click', addSubtask);
      subtaskInput.addEventListener('keydown', function(event) { if (event.key === 'Enter') { event.preventDefault(); addSubtask(); } });
      addSubtaskBtn.__handlerAttached = true;
    }

    var followupToggle = document.getElementById('reminder-followup-enabled');
    var followupDetails = document.getElementById('modal-followup-details');
    if (followupToggle && followupDetails && !followupToggle.__handlerAttached) {
      var followupSummary = followupDetails.querySelector('summary');
      if (followupSummary) followupSummary.addEventListener('click', function(event) { event.preventDefault(); });
      var followupLabel = followupDetails.querySelector('.followup-enabled-label');
      if (followupLabel) followupLabel.addEventListener('click', function(event) { event.stopPropagation(); });
      followupToggle.addEventListener('change', function() { followupDetails.open = followupToggle.checked; });
      followupToggle.__handlerAttached = true;
    }

    var modal = document.getElementById('add-reminder-modal');
    if (modal && !modal.__handlerAttached) {
      modal.addEventListener('click', function(e) {
        if (e.target === modal) ReminderModalLogic.closeEdit();
      });
      modal.__handlerAttached = true;
    }
    
    // Dropdown toggles
    document.querySelectorAll('#add-reminder-form .dropdown-toggle').forEach(function(btn){
      if (btn.__handlerAttached) return;
      btn.addEventListener('click', function(e){
        e.stopPropagation();
        var targetId = btn.getAttribute('data-target');
        var dropdown = document.getElementById(targetId);
        if (!dropdown) return;
        document.querySelectorAll('#add-reminder-form .dropdown-content').forEach(function(dc){ if (dc !== dropdown) dc.style.display = 'none'; });
        dropdown.style.display = (dropdown.style.display === 'block') ? 'none' : 'block';
      });
      btn.__handlerAttached = true;
    });
    
    if (!window.__reminderModalDocumentClickHandler) {
      window.__reminderModalDocumentClickHandler = function(e) {
        if (e.target && e.target.closest && e.target.closest('#add-reminder-form .dropdown-group')) return;
        document.querySelectorAll('#add-reminder-form .dropdown-content').forEach(function(dc){ dc.style.display = 'none'; });
      };
      document.addEventListener('click', window.__reminderModalDocumentClickHandler);
    }

    var modalForm = document.getElementById('add-reminder-form');
    if (modalForm && !modalForm.__selectionHandlerAttached) {
      modalForm.addEventListener('change', function(e) {
        if (e.target && e.target.matches && e.target.matches('input, select, textarea')) {
          rememberCurrentValues();
        }
        if (e.target && e.target.matches && e.target.matches('input[type="checkbox"]')) {
          syncSelectionSummaries();
          if (e.target.closest && e.target.closest('#reminder-people-checkboxes')) {
            rememberRecentSelections('recent_people_ids', getCheckedValues(document.getElementById('reminder-people-checkboxes')));
          }
          if (e.target.closest && e.target.closest('#reminder-tags-checkboxes')) {
            rememberRecentSelections('recent_tag_ids', getCheckedValues(document.getElementById('reminder-tags-checkboxes')));
          }
        }
        clearFormFeedback();
      });
      modalForm.addEventListener('input', function(e) {
        if (e.target && e.target.matches && e.target.matches('#reminder-points, #reminder-estimated-hours, #reminder-followup-interval, #reminder-followup-duration, #reminder-color')) {
          rememberCurrentValues();
        }
        if (e.target && e.target.matches && e.target.matches('#reminder-title, #reminder-rrule')) {
          clearFormFeedback();
          clearFieldInvalid(e.target.id);
        }
      });
      modalForm.addEventListener('keydown', function(e) {
        if (e.key === 'Escape') {
          e.preventDefault();
          ReminderModalLogic.closeEdit();
          return;
        }
        if (e.key === 'Enter' && !e.shiftKey && e.target && e.target.tagName !== 'TEXTAREA' && !e.target.classList.contains('dropdown-filter')) {
          var group = e.target.closest && e.target.closest('.dropdown-group');
          if (group) return;
          e.preventDefault();
          if (validateModalForm()) onModalSubmit(e);
        }
      });

    modalForm.addEventListener('click', function(e) {
        if (!e.target || !e.target.closest) return;
        var saveBtn = e.target.closest('#save-template-btn');
        if (saveBtn) {
          saveCurrentAsTemplate();
          return;
        }
        var templateBtn = e.target.closest('[data-reminder-template]');
        if (templateBtn) {
          applyTemplatePreset(templateBtn.getAttribute('data-reminder-template'));
          return;
        }
        var userTemplateBtn = e.target.closest('[data-template-id]');
        if (userTemplateBtn) {
          applyTemplateById(userTemplateBtn.getAttribute('data-template-id'));
          return;
        }
        var deleteTemplateBtn = e.target.closest('[data-template-delete]');
        if (deleteTemplateBtn) {
          deleteTemplateById(deleteTemplateBtn.getAttribute('data-template-delete'));
        }
      });
      modalForm.__selectionHandlerAttached = true;
    }

    if (!window.__reminderModalEscapeHandler) {
      window.__reminderModalEscapeHandler = function(e) {
        if (e.key === 'Escape') ReminderModalLogic.closeEdit();
      };
      document.addEventListener('keydown', window.__reminderModalEscapeHandler);
    }
  }

  // Attach handlers when modals are ready
  document.addEventListener('reminder-modals-ready', attachModalHandlers);

  // Expose namespace and prefill function
  window.ReminderModalLogic = ReminderModalLogic;
  window.prefillAddReminderModal = ReminderModalLogic.prefillAddReminderModal;
})();
