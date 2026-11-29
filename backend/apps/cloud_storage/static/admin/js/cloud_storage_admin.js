/**
 * CloudStorageAccount admin — show/hide fieldsets + help sections based on storage_type,
 * toggle Google Drive OAuth2 vs Service Account subfields, and move auth sections into fieldsets.
 */
document.addEventListener('DOMContentLoaded', function () {
  var typeSelect = document.getElementById('id_storage_type');
  var metaEl = document.getElementById('cloud-storage-meta');
  var currentType = typeSelect ? typeSelect.value : metaEl ? metaEl.dataset.storageType || '' : '';
  if (!currentType && !typeSelect) return;

  var sectionMap = {
    local: { fieldset: 'local-section' },
    webdav: { fieldset: 'webdav-section' },
    onedrive: { fieldset: 'onedrive-section' },
    s3: { fieldset: 's3-section' },
    google_drive: { fieldset: 'gdrive-section' },
    dropbox: { fieldset: 'dropbox-section' },
  };

  function resolveWrapper(el) {
    return el.closest('.grp-group') || el.closest('fieldset') || el;
  }

  function ensureExpanded(wrapper) {
    if (!wrapper) return;
    wrapper.classList.remove('collapsed');
    var details = wrapper.querySelector('details');
    if (details) details.open = true;
  }

  function toggleGDriveSubfields() {
    var modeSelect = document.getElementById('id_gdrive_auth_mode');
    if (!modeSelect) return;
    var isOAuth = modeSelect.value === 'oauth';
    var oauthFields = ['gdrive_oauth_scope', 'gdrive_client_id', 'gdrive_client_secret'];
    var saFields = ['gdrive_service_account_json'];

    oauthFields.forEach(function (name) {
      var row = document.querySelector('.form-row.field-' + name);
      if (row) row.style.display = isOAuth ? '' : 'none';
    });
    saFields.forEach(function (name) {
      var row = document.querySelector('.form-row.field-' + name);
      if (row) row.style.display = isOAuth ? 'none' : '';
    });
  }

  function toggle() {
    var val = typeSelect ? typeSelect.value : currentType;
    Object.entries(sectionMap).forEach(function (entry) {
      var key = entry[0];
      var cfg = entry[1];
      var el = document.querySelector('.' + cfg.fieldset);
      if (el) {
        var wrapper = resolveWrapper(el);
        var visible = key === val;
        wrapper.style.display = visible ? '' : 'none';
        if (visible) ensureExpanded(wrapper);
      }
    });

    // Keep backup-section visible and expanded for ALL storage types (including local / Google Drive desktop sync folder)
    var backupEl = document.querySelector('.backup-section');
    if (backupEl) {
      var backupWrapper = resolveWrapper(backupEl);
      backupWrapper.style.display = '';
      ensureExpanded(backupWrapper);
    }

    var helpSections = [
      { id: 'local-help-section', type: 'local' },
      { id: 'nutstore-help-section', type: 'webdav' },
      { id: '123pan-help-section', type: 'webdav' },
      { id: 'onedrive-help-section', type: 'onedrive' },
      { id: 's3-help-section', type: 's3' },
      { id: 'gdrive-help-section', type: 'google_drive' },
      { id: 'dropbox-help-section', type: 'dropbox' },
    ];
    helpSections.forEach(function (section) {
      var el = document.getElementById(section.id);
      if (el) el.style.display = val === section.type ? '' : 'none';
    });

    if (val === 'google_drive') {
      toggleGDriveSubfields();
    }
  }

  if (typeSelect) {
    typeSelect.addEventListener('change', toggle);
  }
  var modeSelect = document.getElementById('id_gdrive_auth_mode');
  if (modeSelect) {
    modeSelect.addEventListener('change', toggleGDriveSubfields);
  }
  toggle();

  // Move auth sections into their respective fieldsets
  var authSections = [
    { id: 'onedrive-auth-section', headingContains: 'OneDrive' },
    { id: 'gdrive-auth-section', headingContains: 'Google Drive' },
    { id: 'dropbox-auth-section', headingContains: 'Dropbox' },
  ];

  authSections.forEach(function (cfg) {
    var authSection = document.getElementById(cfg.id);
    if (!authSection) return;

    var fieldsets = document.querySelectorAll('fieldset');
    for (var i = 0; i < fieldsets.length; i++) {
      var heading = fieldsets[i].querySelector('h2');
      if (heading && heading.textContent.indexOf(cfg.headingContains) !== -1) {
        authSection.style.margin = '12px 0 0 0';
        authSection.style.padding = '12px';
        authSection.style.borderTop = '1px solid var(--fc-border)';
        fieldsets[i].appendChild(authSection);
        break;
      }
    }
  });
});
