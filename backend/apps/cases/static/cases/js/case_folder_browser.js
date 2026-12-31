/**
 * 文件夹浏览器组件 - Finder 风格
 * 用于在合同编辑页绑定文件夹
 */

/**
 * 去掉粘贴路径的外层成对引号与首尾空白（与后端 normalize_folder_path 同一口径）。
 * 支持 ASCII 单引号 / 双引号 / 反引号与常见中文成对引号；未闭合或位于路径中间的引号原样保留。
 */
function normalizeFolderPathInput(raw) {
    let value = (raw == null ? '' : String(raw)).trim();
    const pairs = {
        "'": "'",
        '"': '"',
        '`': '`',
        '‘': '’',
        '“': '”',
        '「': '」',
        '『': '』',
        '＂': '＂',
    };
    while (value.length >= 2) {
        const closing = pairs[value.charAt(0)];
        if (!closing || value.charAt(value.length - 1) !== closing) break;
        const inner = value.slice(1, -1).trim();
        if (!inner) return '';
        value = inner;
    }
    return value;
}

document.addEventListener('alpine:init', () => {
    Alpine.data('caseFolderBrowser', (caseId) => ({
        caseId: caseId,
        contractFolderPath: '',
        showBrowser: false,
        loading: false,
        loadingColumn: null,
        columns: [],
        binding: null,
        error: null,
        manualPath: '',
        // Cloud storage state
        storageType: 'local',
        storageAccountId: '',
        cloudAccounts: [],

        async init() {
            await this.loadBinding();
            await this.loadContractFolderPath();
            await this.loadCloudAccounts();
        },

        get filteredAccounts() {
            return this.cloudAccounts.filter(a => a.storage_type === this.storageType);
        },

        storageTypeLabel(type) {
            const labels = { webdav: 'WebDAV', onedrive: 'OneDrive', s3: 'S3', google_drive: 'Google Drive', dropbox: 'Dropbox' };
            return labels[type] || type;
        },

        onStorageTypeChange() {
            this.storageAccountId = '';
        },

        async loadCloudAccounts() {
            try {
                const response = await fetch('/api/v1/cases/cloud-storage-accounts', {
                    headers: { 'X-CSRFToken': this.getCsrfToken() },
                    credentials: 'same-origin'
                });
                if (response.ok) {
                    this.cloudAccounts = await response.json();
                }
            } catch (e) {
                console.error('加载云存储账号失败:', e);
            }
        },

        async loadBinding() {
            if (!this.caseId) return;
            try {
                const response = await fetch(`/api/v1/cases/${this.caseId}/folder-binding`, {
                    headers: { 'X-CSRFToken': this.getCsrfToken() },
                    credentials: 'same-origin'
                });
                if (response.ok) {
                    const data = await response.json();
                    if (data) {
                        this.binding = data;
                        this.storageType = data.storage_type || 'local';
                        this.storageAccountId = data.storage_account_id || '';
                    }
                } else if (response.status === 404) {
                    this.binding = null;
                }
            } catch (error) {
                console.error('加载绑定失败:', error);
            }
        },

        async loadContractFolderPath() {
            if (!this.caseId) return;
            try {
                const response = await fetch(`/api/v1/cases/${this.caseId}/contract-folder-path`, {
                    headers: { 'X-CSRFToken': this.getCsrfToken() },
                    credentials: 'same-origin'
                });
                if (response.ok) {
                    const data = await response.json();
                    if (data && data.folder_path) this.contractFolderPath = data.folder_path;
                }
            } catch (e) { /* ignore */ }
        },

        async openBrowser() {
            if (this.storageType !== 'local' && !this.storageAccountId) {
                this.error = '请先选择云存储账号';
                return;
            }
            this.showBrowser = true;
            this.error = null;
            this.columns = [];
            let initialPath = '';
            if (this.binding?.folder_path) {
                initialPath = this.binding.folder_path;
            } else if (this.contractFolderPath) {
                initialPath = this.contractFolderPath;
            }
            this.manualPath = initialPath;
            if (initialPath) {
                await this.loadPathAsRoot(initialPath);
            } else {
                await this.loadRoots();
            }
        },

        closeBrowser() {
            this.showBrowser = false;
            this.columns = [];
            this.error = null;
            this.manualPath = '';
        },

        _browseUrl(path) {
            const sp = new URLSearchParams();
            if (path) sp.set('path', path);
            if (this.storageType !== 'local') {
                sp.set('storage_type', this.storageType);
                sp.set('storage_account_id', this.storageAccountId);
            }
            return `/api/v1/cases/folder-browse?${sp.toString()}`;
        },

        async loadRoots() {
            this.loading = true;
            this.error = null;
            try {
                const response = await fetch(this._browseUrl(null), {
                    headers: { 'X-CSRFToken': this.getCsrfToken() },
                    credentials: 'same-origin'
                });
                if (!response.ok) throw new Error('加载根目录失败');
                const data = await response.json();
                if (!data.browsable) {
                    this.error = data.message || '无法访问根目录';
                    return;
                }
                this.columns = [{ path: null, entries: data.entries || [], selectedIndex: -1 }];
            } catch (error) {
                console.error('加载根目录失败:', error);
                this.error = '加载根目录失败';
            } finally {
                this.loading = false;
            }
        },

        async loadPathAsRoot(path) {
            this.loading = true;
            this.error = null;
            try {
                const response = await fetch(this._browseUrl(path), {
                    headers: { 'X-CSRFToken': this.getCsrfToken() },
                    credentials: 'same-origin'
                });
                if (!response.ok) throw new Error('加载文件夹失败');
                const data = await response.json();
                if (!data.browsable) {
                    await this.loadRoots();
                    return;
                }
                this.columns = [{ path: data.path || path, entries: data.entries || [], selectedIndex: -1 }];
                if (data.parent_path) {
                    const parentResponse = await fetch(this._browseUrl(data.parent_path), {
                        headers: { 'X-CSRFToken': this.getCsrfToken() },
                        credentials: 'same-origin'
                    });
                    if (parentResponse.ok) {
                        const parentData = await parentResponse.json();
                        if (parentData.browsable && parentData.entries) {
                            const targetName = path.split('/').pop() || path.split('\\').pop() || '';
                            let selectedIdx = -1;
                            const entries = parentData.entries.map((entry, idx) => {
                                if (entry.name === targetName || entry.path === path) selectedIdx = idx;
                                return entry;
                            });
                            this.columns.unshift({ path: parentData.path || data.parent_path, entries, selectedIndex: selectedIdx });
                        }
                    }
                }
            } catch (error) {
                console.error('加载文件夹失败:', error);
                await this.loadRoots();
            } finally {
                this.loading = false;
            }
        },

        async selectFolder(columnIndex, entryIndex, entry) {
            // 防止重复点击（检查局部加载状态）
            if (this.loadingColumn) return;

            // 检查是否已经选中
            if (this.columns[columnIndex].selectedIndex === entryIndex) {
                return;
            }

            // 更新选中状态（立即响应）
            this.columns[columnIndex].selectedIndex = entryIndex;

            // 移除后续的列（使用 splice 避免创建新数组）
            const newLength = columnIndex + 1;
            if (this.columns.length > newLength) {
                this.columns.splice(newLength);
            }

            // 设置局部加载状态
            this.loadingColumn = entry.path;

            // 加载子文件夹
            await this.loadSubfolders(entry.path);

            // 滚动到最右边
            this.$nextTick(() => {
                const container = this.$el.querySelector('.finder-columns');
                if (container) {
                    container.scrollLeft = container.scrollWidth;
                }
            });
        },

        async loadSubfolders(path) {
            this.loadingColumn = path;
            this.error = null;
            try {
                const response = await fetch(this._browseUrl(path), {
                    headers: { 'X-CSRFToken': this.getCsrfToken() },
                    credentials: 'same-origin'
                });
                if (!response.ok) throw new Error('加载文件夹失败');
                const data = await response.json();
                if (!data.browsable) {
                    this.error = data.message || '无法访问此路径';
                    return;
                }
                if (data.entries && data.entries.length > 0) {
                    this.columns.push({ path, entries: data.entries, selectedIndex: -1 });
                }
                this.manualPath = path;
            } catch (error) {
                console.error('加载文件夹失败:', error);
                this.error = '加载文件夹失败';
            } finally {
                this.loadingColumn = null;
            }
        },

        async bindManualPath() {
            const cleanPath = normalizeFolderPathInput(this.manualPath);
            if (!cleanPath) {
                this.error = '请输入文件夹路径';
                return;
            }
            this.manualPath = cleanPath;
            await this.selectFolderPath(cleanPath);
        },

        async selectFolderPath(path) {
            const cleanPath = normalizeFolderPathInput(path);
            if (!cleanPath) {
                this.error = '请输入文件夹路径';
                return;
            }
            path = cleanPath;
            this.loading = true;
            this.error = null;
            try {
                const body = { folder_path: path };
                if (this.storageType !== 'local') {
                    body.storage_type = this.storageType;
                    body.storage_account_id = Number(this.storageAccountId);
                }
                const response = await fetch(`/api/v1/cases/${this.caseId}/folder-binding`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': this.getCsrfToken()
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify(body)
                });
                if (!response.ok) {
                    const errorData = await response.json();
                    throw new Error(errorData.message || '绑定失败');
                }
                this.binding = await response.json();
                this.closeBrowser();
                this.showMessage('文件夹绑定成功', 'success');
            } catch (error) {
                console.error('绑定文件夹失败:', error);
                this.error = error.message || '绑定失败';
            } finally {
                this.loading = false;
            }
        },

        getCurrentPath() {
            // 获取最后一个选中的路径
            for (let i = this.columns.length - 1; i >= 0; i--) {
                const col = this.columns[i];
                if (col.selectedIndex >= 0 && col.entries[col.selectedIndex]) {
                    return col.entries[col.selectedIndex].path;
                }
            }
            return null;
        },

        async bindCurrentPath() {
            const path = this.getCurrentPath();
            if (!path) {
                this.error = '请选择一个文件夹';
                return;
            }
            await this.selectFolderPath(path);
        },

        async unbindFolder() {
            if (!confirm('确定要解除文件夹绑定吗？')) return;
            this.loading = true;
            try {
                const response = await fetch(`/api/v1/cases/${this.caseId}/folder-binding`, {
                    method: 'DELETE',
                    headers: { 'X-CSRFToken': this.getCsrfToken() },
                    credentials: 'same-origin'
                });
                if (!response.ok) throw new Error('解除绑定失败');
                this.binding = null;
                this.showMessage('已解除文件夹绑定', 'success');
            } catch (error) {
                console.error('解除绑定失败:', error);
                this.showMessage('解除绑定失败', 'error');
            } finally {
                this.loading = false;
            }
        },

        getCsrfToken() {
            return document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';
        },

        showMessage(message, type) {
            // 使用 Django messages 框架显示消息
            const messagesDiv = document.querySelector('.messagelist');
            if (messagesDiv) {
                const messageItem = document.createElement('li');
                messageItem.className = type === 'success' ? 'success' : 'error';
                messageItem.textContent = message;
                messagesDiv.appendChild(messageItem);

                setTimeout(() => {
                    messageItem.remove();
                }, 3000);
            }
        }
    }));
});
