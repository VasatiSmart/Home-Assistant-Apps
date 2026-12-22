// modals.js - loads shared reminder modals into the page
(function() {
  // Lazy-load modal functionality only when needed
  var ReminderModals = {
    loaded: false,
    editingReminderId: null,
    onEditSaved: null,
    mode: 'add'
  };

  var modalMarkupPromise = null;

  // Load modal JS only when modal is opened
  function loadModalScript() {
    if (ReminderModals.loaded) return Promise.resolve();
    return new Promise(function(resolve, reject) {
      var script = document.createElement('script');
      script.src = 'gui/modal-logic.js';
      script.onload = function() { ReminderModals.loaded = true; resolve(); };
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }

  // Delegate to loaded modal logic
  ReminderModals.openAdd = function(options) {
    loadModalScript().then(function() {
      if (window.ReminderModalLogic && window.ReminderModalLogic.openAdd) {
        window.ReminderModalLogic.openAdd(options);
      }
    });
  };

  ReminderModals.openEdit = function(id, options) {
    loadModalScript().then(function() {
      if (window.ReminderModalLogic && window.ReminderModalLogic.openEdit) {
        window.ReminderModalLogic.openEdit(id, options);
      }
    });
  };

  ReminderModals.openCompletion = function(reminderId, parentTitle, onConfirm, onCancel) {
    loadModalScript().then(function() {
      var ready = document.getElementById('complete-reminder-modal')
        ? Promise.resolve()
        : loadModals();
      return ready.then(function() {
        if (window.ReminderModalLogic && window.ReminderModalLogic.openCompletion) {
          return window.ReminderModalLogic.openCompletion(reminderId, parentTitle, onConfirm, onCancel);
        }
        throw new Error('Completion modal is unavailable');
      });
    }).catch(function(error) {
      console.error('Failed to open completion modal:', error);
      if (typeof onCancel === 'function') onCancel(error);
    });
  };

  ReminderModals.closeEdit = function() {
    if (window.ReminderModalLogic && window.ReminderModalLogic.closeEdit) {
      window.ReminderModalLogic.closeEdit();
    }
  };

  // Expose prefill function
  ReminderModals.prefillAddReminderModal = function(reminder) {
    loadModalScript().then(function() {
      if (window.ReminderModalLogic && window.ReminderModalLogic.prefillAddReminderModal) {
        window.ReminderModalLogic.prefillAddReminderModal(reminder);
      }
    });
  };

  function injectModals(html) {
    // Check if modal already exists to prevent duplicates
    if (document.getElementById('add-reminder-modal')) {
      try {
        const evt = new CustomEvent('reminder-modals-ready');
        document.dispatchEvent(evt);
      } catch (e) {
        if (document.createEvent) {
          const evt = document.createEvent('Event');
          evt.initEvent('reminder-modals-ready', true, true);
          document.dispatchEvent(evt);
        }
      }
      return;
    }
    
    const container = document.createElement('div');
    container.innerHTML = html;
    document.body.appendChild(container);
    try {
      const evt = new CustomEvent('reminder-modals-ready');
      document.dispatchEvent(evt);
    } catch (e) {
      // Older browsers fallback
      if (document.createEvent) {
        const evt = document.createEvent('Event');
        evt.initEvent('reminder-modals-ready', true, true);
        document.dispatchEvent(evt);
      }
    }
  }

  function loadModals() {
    if (!modalMarkupPromise) {
      modalMarkupPromise = fetch('gui/reminder-modals.html', { cache: 'no-store' })
        .then(function(res) {
          if (!res.ok) throw new Error('Failed to load reminder modals');
          return res.text();
        })
        .then(function(html) { injectModals(html); })
        .catch(function(err) {
          modalMarkupPromise = null;
          console.error('Failed to load reminder modals:', err);
          throw err;
        });
    }
    return modalMarkupPromise;
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', loadModals);
  } else {
    loadModals();
  }

  // Expose namespace
  window.ReminderModals = ReminderModals;
})();