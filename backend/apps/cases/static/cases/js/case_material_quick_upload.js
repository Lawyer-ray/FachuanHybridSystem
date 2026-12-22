/**
 * case_material_quick_upload.js
 * 案件详情页「当事人材料 / 非当事人材料」拖拽直传：
 * - 拖本地文件到具体分组（.material-group）→ 绑定到该分组（材料类型）
 * - 拖到列内空白/投放区 → 绑定到该列（我方/对方/主管机关）并落入默认分组「其他材料」
 * - 点投放区 → 选文件，走同一条直传接口
 * 上传附件与绑定在后端同一事务完成，成功后刷新页面。
 */
(function () {
  'use strict';

  var ALLOWED_EXTENSIONS = ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.jpg', '.jpeg', '.png'];
  var ALLOWED_EXT_TEXT = 'pdf / docx / xlsx / pptx / jpg / png';
  var uploading = false;

  function getCsrfToken() {
    if (window.FachuanCSRF && window.FachuanCSRF.getToken) return window.FachuanCSRF.getToken() || '';
    var tokenElement = document.querySelector('[name=csrfmiddlewaretoken]');
    if (tokenElement && tokenElement.value) return tokenElement.value;
    var cookies = document.cookie ? document.cookie.split(';') : [];
    for (var i = 0; i < cookies.length; i++) {
      var cookie = cookies[i].trim();
      if (cookie.indexOf('csrftoken=') === 0) return decodeURIComponent(cookie.substring('csrftoken='.length));
    }
    return '';
  }

  function toast(message, type) {
    window.dispatchEvent(new CustomEvent('case-detail-toast', { detail: { message: message, type: type } }));
  }

  function getExtension(name) {
    var raw = String(name || '');
    var idx = raw.lastIndexOf('.');
    if (idx <= 0) return '';
    return raw.slice(idx).toLowerCase();
  }

  function isFileDrag(event) {
    if (!event || !event.dataTransfer) return false;
    var types = event.dataTransfer.types;
    if (!types) return false;
    for (var i = 0; i < types.length; i++) {
      if (types[i] === 'Files') return true;
    }
    return false;
  }

  function validateFiles(files) {
    var valid = [];
    for (var i = 0; i < files.length; i++) {
      var file = files[i];
      var ext = getExtension(file.name);
      if (ALLOWED_EXTENSIONS.indexOf(ext) === -1) {
        toast('不支持的文件类型：' + file.name + '（支持 ' + ALLOWED_EXT_TEXT + '）', 'error');
        continue;
      }
      valid.push(file);
    }
    return valid;
  }

  function resolveListEl(zone) {
    if (!zone) return null;
    if (zone.hasAttribute('data-material-group-list')) return zone;
    if (zone.classList && zone.classList.contains('materials-column')) {
      return zone.querySelector('[data-material-group-list]');
    }
    return zone.closest('[data-material-group-list]');
  }

  function buildTarget(zone) {
    if (!zone) return null;
    var listEl = resolveListEl(zone);
    if (!listEl) return null;
    var category = listEl.getAttribute('data-category');
    if (category !== 'party' && category !== 'non_party') return null;
    var target = { category: category, side: '', authorityId: '', typeId: '', typeName: '' };
    if (category === 'party') {
      target.side = listEl.getAttribute('data-side') || '';
      if (!target.side) return null;
    } else {
      target.authorityId = listEl.getAttribute('data-supervising-authority-id') || '';
      if (!target.authorityId) return null;
    }
    var group = zone.closest('.material-group');
    if (group) {
      var rawTypeId = group.getAttribute('data-type-id') || '';
      target.typeId = /^\d+$/.test(rawTypeId) ? rawTypeId : '';
      var titleEl = group.querySelector('.material-group-title');
      var rawTypeName = titleEl ? (titleEl.getAttribute('data-group-type-name') || titleEl.textContent || '').trim() : '';
      target.typeName = rawTypeName === 'None' ? '' : rawTypeName;
      if (!target.typeId && !target.typeName) return null;
    }
    return target;
  }

  function setUploadingState(on) {
    uploading = on;
    document.querySelectorAll('.case-materials .material-quick-upload').forEach(function (el) {
      el.classList.toggle('is-uploading', on);
      if (on) {
        el.setAttribute('aria-busy', 'true');
      } else {
        el.removeAttribute('aria-busy');
      }
    });
  }

  function uploadToTarget(caseId, target, files) {
    if (uploading) {
      toast('正在上传，请稍候...', 'success');
      return;
    }
    var validFiles = validateFiles(files);
    if (!validFiles.length) return;
    var fd = new FormData();
    validFiles.forEach(function (file) {
      fd.append('files', file);
    });
    fd.append('category', target.category);
    if (target.category === 'party') {
      fd.append('side', target.side);
    } else {
      fd.append('supervising_authority_id', target.authorityId);
    }
    if (target.typeId) fd.append('type_id', target.typeId);
    if (target.typeName) fd.append('type_name', target.typeName);

    var label = target.typeName || (target.category === 'party'
      ? (target.side === 'our' ? '我方当事人材料' : '对方当事人材料')
      : '非当事人材料');
    toast('正在上传到「' + label + '」...', 'success');
    setUploadingState(true);

    fetch('/api/v1/cases/' + caseId + '/materials/direct-upload', {
      method: 'POST',
      headers: { 'X-CSRFToken': getCsrfToken() },
      body: fd,
    })
      .then(function (resp) {
        if (!resp.ok) {
          return resp.json().catch(function () { return {}; }).then(function (data) {
            throw new Error((data && (data.message || data.detail)) || '上传失败');
          });
        }
        return resp.json();
      })
      .then(function (data) {
        var count = (data && data.saved_count) || 0;
        toast('已上传并绑定 ' + count + ' 份材料，正在刷新...', 'success');
        setTimeout(function () { window.location.reload(); }, 700);
      })
      .catch(function (err) {
        setUploadingState(false);
        toast((err && err.message) || '上传失败，请重试', 'error');
      });
  }

  // ========== 投放区（列首 + 空列占位） ==========

  function buildDropZone(listEl) {
    if (!listEl) return;
    var column = listEl.closest('.materials-column');
    if (!column) return;
    if (column.querySelector(':scope > .material-quick-upload')) return;
    var target = buildTarget(listEl);
    if (!target) return;

    var box = document.createElement('div');
    box.className = 'material-quick-upload';
    box.setAttribute('role', 'button');
    box.setAttribute('tabindex', '0');
    box.title = '拖拽文件到这里，或点击选择文件';

    var text = document.createElement('span');
    text.className = 'material-quick-upload-text';
    var columnTitle = column.querySelector('.materials-column-title');
    var columnLabel = target.category === 'party'
      ? (target.side === 'our' ? '我方当事人材料' : '对方当事人材料')
      : ((columnTitle && columnTitle.textContent.trim()) || '非当事人材料');
    if (target.typeName) {
      text.textContent = '拖拽文件到此处，上传到「' + target.typeName + '」';
    } else {
      text.textContent = '拖拽文件到此处，上传到「' + columnLabel + '」（默认归入「其他材料」）';
    }
    box.appendChild(text);

    var input = document.createElement('input');
    input.type = 'file';
    input.multiple = true;
    input.className = 'material-quick-upload-input';
    input.accept = ALLOWED_EXTENSIONS.join(',');
    input.tabIndex = -1;
    input.setAttribute('aria-hidden', 'true');
    box.appendChild(input);

    box.addEventListener('click', function (event) {
      event.preventDefault();
      event.stopPropagation();
      if (uploading) return;
      input.click();
    });
    box.addEventListener('keydown', function (event) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        input.click();
      }
    });
    input.addEventListener('click', function (event) {
      event.stopPropagation();
    });
    input.addEventListener('change', function () {
      var files = input.files ? Array.prototype.slice.call(input.files) : [];
      input.value = '';
      if (!files.length) return;
      uploadToTarget(window.CASE_ID, target, files);
    });

    column.insertBefore(box, listEl);
  }

  function hasGroup(listEl) {
    return Boolean(listEl.querySelector('.material-group'));
  }

  function ensureEmptyPlaceholder(listEl) {
    if (hasGroup(listEl)) return;
    var empty = listEl.querySelector('.empty-state');
    if (!empty) {
      empty = document.createElement('div');
      empty.className = 'empty-state';
      empty.innerHTML = '<p>暂无材料</p>';
      listEl.appendChild(empty);
    }
    empty.classList.add('material-quick-upload-empty');
  }

  function initQuickUpload() {
    var caseId = window.CASE_ID;
    if (!caseId) return;

    document.querySelectorAll('.case-materials [data-material-group-list]').forEach(function (listEl) {
      if (!listEl.getAttribute('data-category')) return;
      listEl.classList.add('material-quick-dropzone');
      ensureEmptyPlaceholder(listEl);
      buildDropZone(listEl);
    });

    document.querySelectorAll('.case-materials .material-group').forEach(function (group) {
      group.classList.add('material-quick-drop-group');
    });
    document.querySelectorAll('.case-materials .materials-column').forEach(function (column) {
      if (column.querySelector('[data-material-group-list]')) {
        column.classList.add('material-quick-drop-column');
      }
    });

    var findZone = function (event) {
      return event.target && event.target.closest
        ? event.target.closest('.material-quick-drop-group, .material-quick-dropzone, .material-quick-drop-column')
        : null;
    };

    var clearHighlight = function () {
      document.querySelectorAll('.is-quick-drag-over').forEach(function (el) {
        el.classList.remove('is-quick-drag-over');
      });
    };

    document.addEventListener('dragenter', function (event) {
      if (!isFileDrag(event)) return;
      var zone = findZone(event);
      if (!zone) return;
      event.preventDefault();
      clearHighlight();
      zone.classList.add('is-quick-drag-over');
    });

    document.addEventListener('dragover', function (event) {
      if (!isFileDrag(event)) return;
      var zone = findZone(event);
      if (!zone) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
      if (!zone.classList.contains('is-quick-drag-over')) {
        clearHighlight();
        zone.classList.add('is-quick-drag-over');
      }
    });

    document.addEventListener('dragleave', function (event) {
      if (!isFileDrag(event)) return;
      var zone = findZone(event);
      if (!zone) return;
      if (event.relatedTarget && zone.contains(event.relatedTarget)) return;
      zone.classList.remove('is-quick-drag-over');
    });

    document.addEventListener('drop', function (event) {
      if (!isFileDrag(event)) return;
      var targetEl = findZone(event);
      if (!targetEl) return;
      event.preventDefault();
      event.stopPropagation();
      clearHighlight();

      var target = buildTarget(targetEl);
      if (!target) return;
      var files = event.dataTransfer && event.dataTransfer.files ? Array.prototype.slice.call(event.dataTransfer.files) : [];
      if (!files.length) return;
      uploadToTarget(caseId, target, files);
    });

    // 防止拖到页面其他区域时浏览器直接打开文件
    var isInsideDropArea = function (event) {
      return Boolean(
        event.target && event.target.closest &&
        event.target.closest('.material-quick-dropzone, .material-quick-drop-group, .material-quick-drop-column')
      );
    };
    window.addEventListener('dragover', function (event) {
      if (!isFileDrag(event)) return;
      if (isInsideDropArea(event)) return;
      event.preventDefault();
    });
    window.addEventListener('drop', function (event) {
      if (!isFileDrag(event)) return;
      if (isInsideDropArea(event)) return;
      event.preventDefault();
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initQuickUpload);
  } else {
    initQuickUpload();
  }

  window.CaseMaterialQuickUpload = {
    buildTarget: buildTarget,
    validateFiles: validateFiles,
    init: initQuickUpload,
  };
})();
