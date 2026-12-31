/**
 * 当事人 Admin 利冲预检弹窗（change_form 单客户 + 客户端列表批量 Action 共用）。
 *
 * 直接调用现成的 `POST /api/v1/contracts/conflicts/check`（毫秒级 HTTP，不打开浏览器），
 * 在弹窗内渲染五档结论与命中案件表；`verdict === 'unknown'` 时明确展示「没查成」的
 * 黄色警告框与 `degraded_reason`，并在原因指向 OA 登录态失效时提供网页内扫码登录
 * （`POST/GET /api/v1/contracts/conflicts/oa-login`，1.5s 轮询二维码，成功后自动重查一次）。
 *
 * 所有动态文本用 textContent 写入，不拼 innerHTML：OA 返回的案件名/客户名/失败原因
 * 都可能含特殊字符，拼 HTML 会把外部数据当标签执行。
 */
(function (global) {
    'use strict';

    var CHECK_URL = '/api/v1/contracts/conflicts/check';
    var OA_LOGIN_URL = '/api/v1/contracts/conflicts/oa-login';
    var OA_POLL_MS = 1500;

    //: 后端判定引擎的五档结论（值域固定，见 contracts/conflict/verdict.py）
    var VERDICT = {
        block: { label: '冲突', cls: 'fc-verdict-block' },
        approve: { label: '需审批', cls: 'fc-verdict-approve' },
        review: { label: '要核', cls: 'fc-verdict-review' },
        none: { label: '无冲突', cls: 'fc-verdict-none' },
        unknown: { label: '没查成', cls: 'fc-verdict-unknown' },
    };

    //: 后端 advice 为空时的兜底文案（每档一句，保证界面上永远有下一步）
    var FALLBACK_ADVICE = {
        block: '命中的未结案件与本次立项构成直接冲突面：先走 OA 立项申请里的利冲审批，未获批准不得签约。',
        approve: '命中的是对立面的已结案或失效案件，风险低：可按正常流程提交，正式结论仍以 OA 立项申请里的利冲审批为准。',
        review: '命中本所已代理的同一方（老客户 / 撞单）或同名主体：先确认是否同一主体、是否重复立项后再提交。',
        none: '按姓名精确检索未命中任何历史案件；这不等于绝对无冲突，正式结论以 OA 立项申请里的利冲审批为准。',
        unknown: '利冲没查成（原因见 degraded_reason），不代表没有冲突：请先确认该律师的 OA 登录态后重试，或人工到 OA 利冲预检页核对。',
    };

    var COUNTED_VERDICTS = { block: true, approve: true, review: true };

    function make(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined && text !== null) node.textContent = String(text);
        return node;
    }

    function clear(node) {
        if (!node) return;
        while (node.firstChild) node.removeChild(node.firstChild);
    }

    function getCsrfToken() {
        if (global.FachuanCSRF && typeof global.FachuanCSRF.getToken === 'function') {
            var shared = global.FachuanCSRF.getToken();
            if (shared) return shared;
        }
        var input = document.querySelector('[name=csrfmiddlewaretoken]');
        if (input && input.value) return input.value;
        var meta = document.querySelector('meta[name="csrf-token"]');
        if (meta && meta.content) return meta.content;
        var cookies = document.cookie ? document.cookie.split(';') : [];
        for (var i = 0; i < cookies.length; i++) {
            var trimmed = cookies[i].trim();
            if (trimmed.indexOf('csrftoken=') === 0) {
                return decodeURIComponent(trimmed.substring('csrftoken='.length));
            }
        }
        return '';
    }

    function errorDetail(data, status) {
        if (data && typeof data === 'object') {
            var candidates = [data.message, data.detail, data.error];
            for (var i = 0; i < candidates.length; i++) {
                if (candidates[i]) return String(candidates[i]);
            }
        }
        return '请求失败（HTTP ' + status + '）';
    }

    /**
     * 同源 JSON 请求：始终带 credentials:'same-origin'，写操作自动带 X-CSRFToken。
     * 非 2xx 或返回体不是 JSON 都抛错，调用方统一降级成 unknown，绝不当作「无冲突」。
     */
    function requestJson(url, options) {
        var opts = options || {};
        var method = String(opts.method || 'GET').toUpperCase();
        var headers = {};
        if (opts.headers) {
            for (var key in opts.headers) {
                if (Object.prototype.hasOwnProperty.call(opts.headers, key)) headers[key] = opts.headers[key];
            }
        }
        if (method !== 'GET' && method !== 'HEAD') {
            headers['X-CSRFToken'] = getCsrfToken();
        }
        var fetchOptions = {
            method: method,
            credentials: 'same-origin',
            headers: headers,
        };
        if (opts.body !== undefined) {
            headers['Content-Type'] = 'application/json';
            fetchOptions.body = JSON.stringify(opts.body);
        }
        return fetch(url, fetchOptions).then(function (response) {
            return response.text().then(function (text) {
                var data = null;
                if (text) {
                    try {
                        data = JSON.parse(text);
                    } catch (e) {
                        data = null;
                    }
                }
                if (!response.ok) {
                    throw new Error(errorDetail(data, response.status));
                }
                if (!data || typeof data !== 'object') {
                    throw new Error('接口返回的不是有效 JSON');
                }
                return data;
            });
        });
    }

    function verdictKey(verdict) {
        return Object.prototype.hasOwnProperty.call(VERDICT, verdict) ? verdict : 'unknown';
    }

    function badgeText(verdict, total) {
        var meta = VERDICT[verdictKey(verdict)];
        if (COUNTED_VERDICTS[verdictKey(verdict)] && total > 0) {
            return meta.label + ' ' + total;
        }
        return meta.label;
    }

    function makeBadge(verdict, total) {
        var meta = VERDICT[verdictKey(verdict)];
        return make('span', 'fc-verdict-badge ' + meta.cls, badgeText(verdict, total));
    }

    /** 失败原因/建议里出现 OA 登录态或账号相关字样 → 提供网页内扫码登录入口 */
    function looksLikeOaLoginIssue(reason, advice) {
        var text = String(reason || '') + ' ' + String(advice || '');
        return /登录|会话|扫码|账号密码|OA\s*账号|cookie/i.test(text);
    }

    function hitCellText(hit, field) {
        var value = hit && hit[field] !== undefined && hit[field] !== null ? hit[field] : '';
        return String(value).trim();
    }

    function renderHitsTable(hits) {
        var wrap = make('div', 'fc-conflict-table-wrap');
        var table = make('table', 'fc-conflict-hits');
        var thead = make('thead');
        var headRow = make('tr');
        var columns = ['身份', 'OA 标注', '案件名称', '案号', '客户名称', '状态', '负责人', '关系', '类型', '冲突卡号'];
        columns.forEach(function (label) {
            headRow.appendChild(make('th', '', label));
        });
        thead.appendChild(headRow);
        table.appendChild(thead);

        var tbody = make('tbody');
        (hits || []).forEach(function (hit) {
            var row = make('tr');
            var roleText = hitCellText(hit, 'role') || '—';
            var roleClass = roleText === '案中他方' ? 'fc-hit-role-adverse' : 'fc-hit-role-client';
            var roleCell = make('td');
            roleCell.appendChild(make('span', 'fc-hit-role ' + roleClass, roleText));
            row.appendChild(roleCell);

            row.appendChild(make('td', '', hitCellText(hit, 'party_type') || '—'));
            row.appendChild(make('td', '', hitCellText(hit, 'project_name') || '—'));
            row.appendChild(make('td', '', hitCellText(hit, 'project_no') || '—'));
            row.appendChild(make('td', '', hitCellText(hit, 'customer_name') || '—'));

            var statusText = hitCellText(hit, 'status') || '—';
            if (hit && hit.status_open === true) statusText += '（未结）';
            else if (hit && hit.status_open === false) statusText += '（已结）';
            row.appendChild(make('td', hit && hit.status_open ? 'fc-hit-open' : '', statusText));

            var managerText = hitCellText(hit, 'manager_name') || '—';
            if (hit && hit.manager_is_me === true) managerText += '（你负责）';
            else if (hit && hit.manager_is_teammate === true) managerText += '（同团队）';
            row.appendChild(make('td', '', managerText));

            row.appendChild(make('td', '', hitCellText(hit, 'relation') || '—'));
            row.appendChild(make('td', '', hitCellText(hit, 'apptype') || '—'));
            row.appendChild(make('td', '', hitCellText(hit, 'card_no') || '—'));
            tbody.appendChild(row);
        });
        table.appendChild(tbody);
        wrap.appendChild(table);
        return wrap;
    }

    /**
     * 渲染结论摘要（徽标 + advice + unknown 黄色警告框）。
     * 返回规范化后的 {verdict, hits, total}，供调用方继续渲染表格/分组。
     */
    function appendResultSummary(container, result, opts) {
        var verdict = verdictKey(result && result.verdict);
        var hits = result && Array.isArray(result.hits) ? result.hits : [];
        var total = result && typeof result.total === 'number' ? result.total : hits.length;
        var summary = make('div', 'fc-conflict-summary');

        var head = make('div', 'fc-conflict-summary-head');
        head.appendChild(makeBadge(verdict, total));
        head.appendChild(make('span', 'fc-conflict-total', '命中 ' + total + ' 条'));
        summary.appendChild(head);

        var adviceText = result && result.advice && String(result.advice).trim()
            ? String(result.advice).trim()
            : FALLBACK_ADVICE[verdict];
        summary.appendChild(make('p', 'fc-conflict-advice', adviceText));

        if (verdict === 'unknown') {
            var warning = make('div', 'fc-conflict-warning');
            warning.appendChild(make('div', 'fc-conflict-warning-title', '⚠ 利冲没查成（不代表没有冲突）'));
            var reason = result && result.degraded_reason
                ? String(result.degraded_reason)
                : '未返回具体原因';
            warning.appendChild(make('div', 'fc-conflict-warning-reason', '原因：' + reason));
            if (opts && typeof opts.onStartOaLogin === 'function' && looksLikeOaLoginIssue(reason, adviceText)) {
                var loginBtn = make('button', 'button fc-conflict-oa-login-btn', '立即扫码登录 OA');
                loginBtn.type = 'button';
                loginBtn.addEventListener('click', function () {
                    opts.onStartOaLogin();
                });
                warning.appendChild(loginBtn);
            }
            summary.appendChild(warning);
        }

        container.appendChild(summary);
        return { verdict: verdict, hits: hits, total: total };
    }

    /** 单客户结果：摘要 + 命中表 */
    function renderSingleResult(container, result, opts) {
        clear(container);
        var summary = appendResultSummary(container, result, opts);
        if (summary.hits.length > 0) {
            container.appendChild(renderHitsTable(summary.hits));
        }
    }

    /** 批量结果：整体摘要 + 每个当事人一行（明确标注「整体结论」，点击展开同一份命中表） */
    function renderBatchResult(container, result, names, opts) {
        clear(container);
        var summary = appendResultSummary(container, result, opts);
        var group = make('div', 'fc-conflict-batch-group');
        group.appendChild(
            make(
                'div',
                'fc-conflict-batch-title',
                '按当事人展示（' + names.length + ' 名当事人共享同一次检索的整体结论）'
            )
        );

        var hitsTable = summary.hits.length > 0 ? renderHitsTable(summary.hits) : null;
        if (hitsTable) hitsTable.hidden = true;

        var rows = [];
        names.forEach(function (name) {
            var row = make('button', 'fc-conflict-batch-row');
            row.type = 'button';
            row.appendChild(make('span', 'fc-conflict-batch-name', name));
            row.appendChild(
                make('span', 'fc-conflict-batch-verdict', '整体结论：' + badgeText(summary.verdict, summary.total))
            );
            row.appendChild(make('span', 'fc-conflict-batch-count', '命中 ' + summary.total + ' 条'));
            if (hitsTable) {
                row.setAttribute('aria-expanded', 'false');
                row.appendChild(make('span', 'fc-conflict-batch-toggle', '查看命中 ▾'));
                row.addEventListener('click', function () {
                    toggleSharedHits(row, hitsTable, rows);
                });
            } else {
                row.classList.add('is-static');
                row.disabled = true;
            }
            rows.push(row);
            group.appendChild(row);
        });

        if (hitsTable) group.appendChild(hitsTable);
        container.appendChild(group);
    }

    /** 同一份命中表只保留一个 DOM 节点：点哪一行就把它移到哪一行下面展开 */
    function toggleSharedHits(row, table, rows) {
        var expanded = table.parentNode === row.parentNode && !table.hidden && table.previousElementSibling === row;
        if (expanded) {
            table.hidden = true;
            rows.forEach(function (item) {
                item.setAttribute('aria-expanded', 'false');
            });
            return;
        }
        row.parentNode.insertBefore(table, row.nextSibling);
        table.hidden = false;
        rows.forEach(function (item) {
            item.setAttribute('aria-expanded', item === row ? 'true' : 'false');
        });
    }

    // ==================================================================
    // OA 扫码登录（网页内展示二维码，成功后自动重查一次）
    // ==================================================================

    function createOaLoginController(config) {
        var container = config.container;
        var stopped = true;
        var timer = null;
        var successHandled = false;

        function clearTimer() {
            if (timer !== null) {
                global.clearTimeout(timer);
                timer = null;
            }
        }

        function hide() {
            stopped = true;
            clearTimer();
            if (container) {
                container.hidden = true;
                clear(container);
            }
        }

        function schedulePoll() {
            if (stopped) return;
            clearTimer();
            timer = global.setTimeout(poll, OA_POLL_MS);
        }

        function requestStatus(restart, refresh) {
            var query = '';
            if (restart) query = '?restart=true';
            else if (refresh) query = '?refresh=true';
            return requestJson(OA_LOGIN_URL + query, { method: 'POST' });
        }

        function renderStatus(status) {
            if (!container) return;
            var state = status && status.state ? status.state : 'running';
            var message = status && status.message ? String(status.message) : '正在等待 OA 扫码登录…';
            container.hidden = false;
            clear(container);

            var box = make('div', 'fc-oa-login-box');
            box.appendChild(make('div', 'fc-oa-login-title', '扫码登录律所 OA'));
            box.appendChild(make('div', 'fc-oa-login-message', message));

            if (status && status.qr_png) {
                var qrWrap = make('div', 'fc-oa-login-qr-wrap');
                var img = make('img', 'fc-oa-login-qr');
                img.alt = 'OA 登录二维码';
                img.src = 'data:image/png;base64,' + status.qr_png;
                qrWrap.appendChild(img);
                qrWrap.appendChild(make('div', 'fc-oa-login-hint', '请用企业微信扫码；二维码不会自动刷新，看不清可点「刷新二维码」'));
                box.appendChild(qrWrap);
            } else if (state === 'running') {
                box.appendChild(make('div', 'fc-oa-login-waiting', '正在等待二维码截帧…'));
            }

            var actions = make('div', 'fc-oa-login-actions');
            if (state !== 'success') {
                var restartBtn = make('button', 'button', '重新打开登录窗口');
                restartBtn.type = 'button';
                restartBtn.addEventListener('click', function () {
                    start({ restart: true });
                });
                actions.appendChild(restartBtn);
            }
            if (state === 'running') {
                var refreshBtn = make('button', 'button', '刷新二维码');
                refreshBtn.type = 'button';
                refreshBtn.addEventListener('click', function () {
                    start({ refresh: true });
                });
                actions.appendChild(refreshBtn);
            }
            var collapseBtn = make('button', 'button', '收起');
            collapseBtn.type = 'button';
            collapseBtn.addEventListener('click', hide);
            actions.appendChild(collapseBtn);
            box.appendChild(actions);

            container.appendChild(box);
        }

        function handleStatus(status) {
            if (stopped) return;
            var state = status && status.state ? status.state : 'running';
            renderStatus(status);
            if (state === 'success') {
                clearTimer();
                stopped = true;
                if (!successHandled) {
                    successHandled = true;
                    if (typeof config.onLoginSuccess === 'function') config.onLoginSuccess();
                }
                return;
            }
            if (state === 'failed') {
                clearTimer();
                return;
            }
            schedulePoll();
        }

        function poll() {
            if (stopped) return;
            timer = null;
            requestJson(OA_LOGIN_URL, { method: 'GET' }).then(function (status) {
                handleStatus(status);
            }).catch(function (err) {
                if (stopped) return;
                var message = err && err.message ? err.message : '网络错误';
                renderStatus({ state: 'running', message: '查询登录状态失败：' + message + '，正在重试…' });
                schedulePoll();
            });
        }

        function start(opts) {
            var options = opts || {};
            clearTimer();
            stopped = false;
            successHandled = false;
            if (container) container.hidden = false;
            renderStatus({ state: 'running', message: '正在拉起 OA 登录窗口…' });
            requestStatus(Boolean(options.restart), Boolean(options.refresh)).then(function (status) {
                handleStatus(status);
            }).catch(function (err) {
                if (stopped) return;
                stopped = true;
                clearTimer();
                var message = err && err.message ? err.message : '网络错误';
                renderStatus({ state: 'failed', message: '拉起 OA 扫码登录失败：' + message });
            });
        }

        return {
            start: start,
            hide: hide,
            isActive: function () {
                return !stopped;
            },
        };
    }

    // ==================================================================
    // 通用查询器（一次 POST，失败降级为 unknown）
    // ==================================================================

    function createChecker(config) {
        var sequence = 0;
        var oaController = createOaLoginController({
            container: config.oaContainer,
            onLoginSuccess: function () {
                oaController.hide();
                runCheck();
            },
        });

        function currentSide() {
            return config.sideSelect && config.sideSelect.value ? config.sideSelect.value : 'PRINCIPAL';
        }

        function currentNames() {
            var raw = typeof config.getNames === 'function' ? config.getNames() : config.names;
            return (raw || []).filter(function (name) {
                return typeof name === 'string' && name.trim() !== '';
            });
        }

        function renderDegraded(names, reason) {
            var degraded = {
                verdict: 'unknown',
                advice: '没查成：' + reason + '。这不等于没有冲突，请到 OA「案件预检」手动检索一次。',
                total: 0,
                hits: [],
                degraded_reason: '没查成：' + reason,
            };
            var opts = { onStartOaLogin: function () { oaController.start({}); } };
            if (config.batch) renderBatchResult(config.resultContainer, degraded, names, opts);
            else renderSingleResult(config.resultContainer, degraded, opts);
        }

        function runCheck() {
            var names = currentNames();
            sequence += 1;
            var mySequence = sequence;
            oaController.hide();
            clear(config.resultContainer);
            if (config.requeryButton) config.requeryButton.disabled = true;
            if (names.length === 0) {
                config.resultContainer.appendChild(make('div', 'fc-conflict-warning', '没有可查询的当事人名称。'));
                if (config.requeryButton) config.requeryButton.disabled = false;
                return Promise.resolve();
            }
            config.resultContainer.appendChild(make('div', 'fc-conflict-loading', '正在查询 OA 利冲，请稍候…'));

            return requestJson(CHECK_URL, {
                method: 'POST',
                body: { names: names, side: currentSide() },
            }).then(function (result) {
                if (mySequence !== sequence) return;
                var opts = { onStartOaLogin: function () { oaController.start({}); } };
                if (config.batch) renderBatchResult(config.resultContainer, result, names, opts);
                else renderSingleResult(config.resultContainer, result, opts);
            }).catch(function (err) {
                if (mySequence !== sequence) return;
                renderDegraded(names, err && err.message ? err.message : '网络或服务异常');
            }).then(function () {
                if (mySequence === sequence && config.requeryButton) config.requeryButton.disabled = false;
            });
        }

        return {
            runCheck: runCheck,
            stop: function () {
                sequence += 1;
                oaController.hide();
                if (config.requeryButton) config.requeryButton.disabled = false;
            },
        };
    }

    // ==================================================================
    // 单客户 change_form 弹窗
    // ==================================================================

    function mountSingle(options) {
        var modal = options.modal;
        var clientName = options.clientName || '';
        var checker = createChecker({
            getNames: function () {
                return [clientName];
            },
            sideSelect: options.sideSelect,
            resultContainer: options.resultContainer,
            oaContainer: options.oaContainer,
            requeryButton: options.requeryButton,
            batch: false,
        });

        function close() {
            if (!modal || modal.hidden) return;
            modal.hidden = true;
            checker.stop();
            if (typeof options.onClose === 'function') options.onClose();
        }

        function open() {
            if (!modal) return;
            modal.hidden = false;
            if (options.sideSelect) options.sideSelect.value = 'PRINCIPAL';
            checker.runCheck();
        }

        if (options.requeryButton) {
            options.requeryButton.addEventListener('click', function () {
                checker.runCheck();
            });
        }
        if (options.sideSelect) {
            options.sideSelect.addEventListener('change', function () {
                checker.runCheck();
            });
        }
        (options.closeButtons || []).forEach(function (button) {
            button.addEventListener('click', close);
        });
        if (modal) {
            modal.addEventListener('click', function (event) {
                if (event.target === modal) close();
            });
        }
        global.document.addEventListener('keydown', function (event) {
            if (event.key === 'Escape' && modal && !modal.hidden) {
                event.preventDefault();
                close();
            }
        });
        if (options.fallbackButton) {
            options.fallbackButton.addEventListener('click', function () {
                var form = global.document.getElementById('conflict-check-form');
                if (form) form.submit();
            });
        }
        if (options.trigger) {
            options.trigger.addEventListener('click', function (event) {
                event.preventDefault();
                open();
            });
        }

        return { open: open, close: close };
    }

    function initChangeForm() {
        var modal = global.document.getElementById('client-conflict-modal');
        var trigger = global.document.getElementById('client-conflict-check-trigger');
        if (!modal || !trigger) return null;
        return mountSingle({
            modal: modal,
            trigger: trigger,
            clientName: modal.getAttribute('data-client-name') || '',
            sideSelect: global.document.getElementById('client-conflict-side'),
            resultContainer: global.document.getElementById('client-conflict-result'),
            oaContainer: global.document.getElementById('client-conflict-oa-login'),
            requeryButton: global.document.getElementById('client-conflict-requery'),
            closeButtons: [
                global.document.getElementById('client-conflict-close'),
                global.document.getElementById('client-conflict-close-btn'),
            ].filter(Boolean),
            fallbackButton: global.document.getElementById('client-conflict-fallback'),
        });
    }

    // ==================================================================
    // 批量 Action 内联页
    // ==================================================================

    function mountBatch(options) {
        var names = Array.isArray(options.names) ? options.names : [];
        var checker = createChecker({
            names: names,
            sideSelect: options.sideSelect,
            resultContainer: options.resultContainer,
            oaContainer: options.oaContainer,
            requeryButton: options.requeryButton,
            batch: true,
        });
        if (options.requeryButton) {
            options.requeryButton.addEventListener('click', function () {
                checker.runCheck();
            });
        }
        if (options.sideSelect) {
            options.sideSelect.addEventListener('change', function () {
                checker.runCheck();
            });
        }
        checker.runCheck();
        return checker;
    }

    function mountBatchFromPage() {
        var namesNode = global.document.getElementById('batch-conflict-names');
        var resultContainer = global.document.getElementById('batch-conflict-result');
        if (!namesNode || !resultContainer) return null;
        var names = [];
        try {
            names = JSON.parse(namesNode.textContent || '[]');
        } catch (e) {
            names = [];
        }
        return mountBatch({
            names: names,
            sideSelect: global.document.getElementById('batch-conflict-side'),
            resultContainer: resultContainer,
            oaContainer: global.document.getElementById('batch-conflict-oa-login'),
            requeryButton: global.document.getElementById('batch-conflict-requery'),
        });
    }

    global.FachuanConflictModal = {
        mountSingle: mountSingle,
        mountBatch: mountBatch,
        mountBatchFromPage: mountBatchFromPage,
        initChangeForm: initChangeForm,
        renderSingleResult: renderSingleResult,
        renderBatchResult: renderBatchResult,
    };

    function domReady() {
        if (global.document.getElementById('client-conflict-modal') &&
            global.document.getElementById('client-conflict-check-trigger')) {
            initChangeForm();
        }
    }

    if (global.document.readyState === 'loading') {
        global.document.addEventListener('DOMContentLoaded', domReady);
    } else {
        domReady();
    }
})(window);
