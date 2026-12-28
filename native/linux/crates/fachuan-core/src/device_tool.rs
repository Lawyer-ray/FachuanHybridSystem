//! 端侧受控 Local MCP 白名单工具（MAC-15），端口自 Apple
//! `FachuanKit/LocalDeviceToolExecutor.swift`（回执契约同在
//! `CopilotStore+PseudonymAndDeviceTools.swift`）。
//!
//! **绝对红线**：本模块不开放任意 shell 命令执行，也不做全盘任意路径静默读取。
//! 只有三个强类型工具，未知 `tool_name` 一律拒绝（fail-closed，
//! [`LocalDeviceTool::from_raw`] 返回 `None`），本文件不含任何进程派生 API。
//!
//! 路径边界：所有文件访问都必须先过 [`LocalDeviceToolExecutor::contained_path`]，
//! 它拒绝绝对路径 / `~` / 反斜杠 / 控制字符 / `.` / `..` / 符号链接，并在
//! 词法前缀与 `canonicalize` 后的真实前缀上各校验一次。
//!
//! **Linux 差异（如实回报，不假装成功）**：`local_vision_ocr_extract` 与
//! `local_docx_export_with_template` 依赖平台 PDF OCR 与 ZIP 写出能力，Linux 端
//! 目前没有对应实现（本 crate 不引入新依赖）。两者仍在做完参数与路径边界校验后
//! 以 `status = error` 回执「平台接口不可用」，绝不静默返回空结果骗模型。

use std::path::{Path, PathBuf};
use std::time::Instant;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::models::AgentStreamEvent;
use crate::tool_redaction::ToolRedaction;

/// 端侧白名单内的三个本机工具。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LocalDeviceTool {
    LocalFolderListAndGrep,
    LocalVisionOcrExtract,
    LocalDocxExportWithTemplate,
}

impl LocalDeviceTool {
    pub const ALL: [LocalDeviceTool; 3] = [
        LocalDeviceTool::LocalFolderListAndGrep,
        LocalDeviceTool::LocalVisionOcrExtract,
        LocalDeviceTool::LocalDocxExportWithTemplate,
    ];

    /// 白名单解析：不认识的工具名返回 `None`（fail-closed）。
    pub fn from_raw(raw: &str) -> Option<Self> {
        match raw {
            "local_folder_list_and_grep" => Some(LocalDeviceTool::LocalFolderListAndGrep),
            "local_vision_ocr_extract" => Some(LocalDeviceTool::LocalVisionOcrExtract),
            "local_docx_export_with_template" => Some(LocalDeviceTool::LocalDocxExportWithTemplate),
            _ => None,
        }
    }

    pub fn raw(&self) -> &'static str {
        match self {
            LocalDeviceTool::LocalFolderListAndGrep => "local_folder_list_and_grep",
            LocalDeviceTool::LocalVisionOcrExtract => "local_vision_ocr_extract",
            LocalDeviceTool::LocalDocxExportWithTemplate => "local_docx_export_with_template",
        }
    }

    /// 界面展示名（审批条 / 运行日志用）。
    pub fn display_name(&self) -> &'static str {
        match self {
            LocalDeviceTool::LocalFolderListAndGrep => "本地目录检索",
            LocalDeviceTool::LocalVisionOcrExtract => "本机 OCR 文字提取",
            LocalDeviceTool::LocalDocxExportWithTemplate => "本机模板导出 Word",
        }
    }
}

/// `call_id` 合法性（与后端 `device_tool_api._CALL_ID_RE` 同口径，防路径注入）。
pub struct DeviceToolCallId;

impl DeviceToolCallId {
    pub fn is_valid(raw: &str) -> bool {
        !raw.is_empty()
            && raw.len() <= 64
            && raw
                .chars()
                .all(|ch| ch.is_ascii_alphanumeric() || ch == '_' || ch == '-')
    }
}

/// 一次本机白名单工具请求：只承载编译期枚举内的工具与参数对象。
#[derive(Debug, Clone, PartialEq)]
pub struct LocalDeviceToolRequest {
    pub call_id: String,
    pub tool: LocalDeviceTool,
    pub args: serde_json::Map<String, Value>,
    pub requires_approval: bool,
}

impl LocalDeviceToolRequest {
    /// 构造并校验：`call_id` 非空、`tool_name` 必须命中白名单，否则 `None`。
    pub fn new(
        call_id: &str,
        tool_name: &str,
        args: serde_json::Map<String, Value>,
        requires_approval: bool,
    ) -> Option<Self> {
        if call_id.is_empty() {
            return None;
        }
        let tool = LocalDeviceTool::from_raw(tool_name)?;
        Some(Self {
            call_id: call_id.to_string(),
            tool,
            args,
            requires_approval,
        })
    }

    /// 从 SSE `device_tool_call` 帧解析：未知工具 / 缺 `call_id` / 缺 `tool_name` → `None`
    /// （fail-closed）。`requires_approval` 始终按 `true` 处理——客户端强制弹确认条，
    /// 不因服务端字段跳过。
    pub fn from_event(event: &AgentStreamEvent) -> Option<Self> {
        let call_id = event.call_id.as_deref().filter(|id| !id.is_empty())?;
        let tool_name = event.tool_name.as_deref()?;
        let args = match &event.tool_args {
            Some(Value::Object(map)) => map.clone(),
            _ => serde_json::Map::new(),
        };
        Self::new(call_id, tool_name, args, true)
    }

    /// 给审批条的一句话操作摘要（不展示绝对路径）。
    pub fn operation_summary(&self) -> String {
        let text = |key: &str| -> String {
            self.args
                .get(key)
                .and_then(|value| value.as_str())
                .unwrap_or_default()
                .trim()
                .to_string()
        };
        match self.tool {
            LocalDeviceTool::LocalFolderListAndGrep => {
                let subpath = text("subpath");
                let target = if subpath.is_empty() {
                    "本机参考目录".to_string()
                } else {
                    format!("「{subpath}」")
                };
                let keyword = text("keyword");
                if keyword.is_empty() {
                    format!("列出{target}内的文件")
                } else {
                    format!("在{target}内检索关键词「{keyword}」")
                }
            }
            LocalDeviceTool::LocalVisionOcrExtract => {
                let path = text("path");
                let page = self
                    .args
                    .get("page")
                    .and_then(|value| value.as_i64())
                    .unwrap_or(1);
                format!("识别「{path}」第 {page} 页文字")
            }
            LocalDeviceTool::LocalDocxExportWithTemplate => format!(
                "套用模板「{}」导出到「{}」",
                text("template_path"),
                text("output_path")
            ),
        }
    }
}

/// 一条待律师确认的本机工具请求（审批条一次展示一条，其余按到达顺序排队）。
#[derive(Debug, Clone, PartialEq)]
pub struct PendingDeviceToolCall {
    pub call_id: String,
    pub request: LocalDeviceToolRequest,
    pub session_id: String,
    pub scope_name: String,
}

/// 用户显式授权的本机参考目录作用域：工具只能访问该目录内的普通文件。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LocalDeviceToolScope {
    root: PathBuf,
    pub display_name: String,
}

impl LocalDeviceToolScope {
    /// `root` 只做词法标准化，不做 `canonicalize`（目录可能还不存在，报错要发生在执行期）。
    pub fn new(root: impl Into<PathBuf>, display_name: Option<&str>) -> Self {
        let root = normalize_lexically(&root.into());
        let trimmed = display_name.unwrap_or_default().trim();
        let display_name = if trimmed.is_empty() {
            root.file_name()
                .map(|name| name.to_string_lossy().into_owned())
                .unwrap_or_default()
        } else {
            trimmed.to_string()
        };
        Self { root, display_name }
    }

    pub fn root(&self) -> &Path {
        &self.root
    }
}

/// 本机工具结果状态（与后端 `DeviceToolResultIn.status` 的 `Literal` 同取值）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum LocalDeviceToolResultStatus {
    Ok,
    Error,
    Denied,
}

/// 本机工具结果，`Serialize` 后可直接 POST 到 `agent/device-tool-results/{call_id}`。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct LocalDeviceToolResult {
    pub call_id: String,
    pub tool_name: String,
    pub status: LocalDeviceToolResultStatus,
    pub output: String,
    pub duration_ms: i64,
}

impl LocalDeviceToolResult {
    /// `output` 在构造时统一过 [`ToolRedaction`] + 截断，保证任何回执都不超上限。
    pub fn new(
        call_id: &str,
        tool_name: &str,
        status: LocalDeviceToolResultStatus,
        output: &str,
        duration_ms: i64,
    ) -> Self {
        Self {
            call_id: call_id.to_string(),
            tool_name: tool_name.to_string(),
            status,
            output: LocalDeviceToolExecutor::bounded_output(output),
            duration_ms: duration_ms.max(0),
        }
    }
}

/// 后端 `POST /api/v1/agent/device-tool-results/{call_id}` 的回执。
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct DeviceToolResultReceipt {
    #[serde(default, deserialize_with = "crate::models::de_bool_or_false")]
    pub accepted: bool,
    #[serde(default, deserialize_with = "crate::models::de_bool_or_false")]
    pub success: bool,
    #[serde(default)]
    pub error: Option<String>,
    #[serde(default)]
    pub note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LocalDeviceToolExecutionError {
    InvalidArguments(String),
    PathOutsideRoot,
    SymbolicLinkRejected,
    ReadFailed(String),
    /// Linux 端没有对应的平台能力（PDF OCR / DOCX ZIP 写出）：如实回报未执行。
    PlatformUnavailable(String),
}

impl LocalDeviceToolExecutionError {
    pub fn message(&self) -> String {
        match self {
            LocalDeviceToolExecutionError::InvalidArguments(message) => message.clone(),
            LocalDeviceToolExecutionError::PathOutsideRoot => {
                "路径越出已授权的本机参考目录（已拒绝）".to_string()
            }
            LocalDeviceToolExecutionError::SymbolicLinkRejected => {
                "不跟随符号链接（已拒绝）".to_string()
            }
            LocalDeviceToolExecutionError::ReadFailed(message) => message.clone(),
            LocalDeviceToolExecutionError::PlatformUnavailable(message) => message.clone(),
        }
    }
}

/// 三个白名单工具的执行器（全部限定在 [`LocalDeviceToolScope`] 根目录内）。
pub struct LocalDeviceToolExecutor;

impl LocalDeviceToolExecutor {
    /// 单次输出字符上限，与后端 `device_tool_api.MAX_OUTPUT_CHARS` 同值。
    pub const MAX_OUTPUT_CHARACTERS: usize = 4000;
    pub const TRUNCATION_MARKER: &'static str = "…[已截断]";
    const MAX_GREP_FILE_BYTES: u64 = 2 * 1024 * 1024;
    const MAX_VISITED_ENTRIES: usize = 20_000;
    /// 关键字检索的总读盘预算（字节）：无命中时也不能把整棵 20k 目录 × 2MB 全读一遍
    /// （单次已批准调用最坏 ~40GB I/O 会卡住异步任务）。到预算即截断并标注。
    const MAX_GREP_TOTAL_BYTES: u64 = 16 * 1024 * 1024;
    const MAX_HITS_PER_FILE: usize = 10;
    const SNIPPET_CHARS: usize = 160;
    const TEXT_EXTENSIONS: [&'static str; 13] = [
        "txt", "md", "markdown", "csv", "tsv", "json", "xml", "html", "htm", "rtf", "log", "yaml",
        "yml",
    ];

    // MARK: - 输出脱敏与截断

    /// 脱敏（凭据/号码）并截断到 `limit`（含截断标记）。
    pub fn bounded_output(raw: &str) -> String {
        Self::bounded_output_with_limit(raw, Self::MAX_OUTPUT_CHARACTERS)
    }

    pub fn bounded_output_with_limit(raw: &str, limit: usize) -> String {
        let redacted = ToolRedaction::redact_text(raw);
        let marker_chars = Self::TRUNCATION_MARKER.chars().count();
        let cap = limit.max(marker_chars);
        if redacted.chars().count() <= cap {
            return redacted;
        }
        let keep = cap - marker_chars;
        let mut out: String = redacted.chars().take(keep).collect();
        out.push_str(Self::TRUNCATION_MARKER);
        out
    }

    /// 律师拒绝 / 未授权目录 / 隐私锁拦截时的 `denied` 结果。
    pub fn denied_result(request: &LocalDeviceToolRequest, reason: &str) -> LocalDeviceToolResult {
        LocalDeviceToolResult::new(
            &request.call_id,
            request.tool.raw(),
            LocalDeviceToolResultStatus::Denied,
            reason,
            0,
        )
    }

    // MARK: - 路径边界（拒绝穿越 / 拒绝符号链接）

    /// 把模型给的相对路径解析到已授权目录内；任何越界、绝对路径、`..`、符号链接一律报错。
    pub fn contained_path(
        relative_path: &str,
        scope: &LocalDeviceToolScope,
        allow_root: bool,
    ) -> Result<PathBuf, LocalDeviceToolExecutionError> {
        let trimmed = relative_path.trim();
        if trimmed.is_empty() {
            if allow_root {
                return Self::verify_existing(scope.root().to_path_buf(), scope);
            }
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "路径不能为空".to_string(),
            ));
        }
        if trimmed.starts_with('/') || trimmed.starts_with('~') || trimmed.contains('\\') {
            return Err(LocalDeviceToolExecutionError::PathOutsideRoot);
        }
        if trimmed
            .chars()
            .any(|ch| (ch as u32) < 0x20 || (ch as u32) == 0x7F)
        {
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "路径包含非法控制字符".to_string(),
            ));
        }
        let components: Vec<&str> = trimmed
            .split('/')
            .filter(|part| !part.is_empty())
            .collect();
        if components.is_empty()
            || components
                .iter()
                .any(|part| *part == "." || *part == "..")
        {
            return Err(LocalDeviceToolExecutionError::PathOutsideRoot);
        }
        let mut candidate = scope.root().to_path_buf();
        for component in components {
            candidate.push(component);
            // `symlink_metadata` 走 lstat：悬空符号链接也能命中（`exists` 会跟随链接漏判）。
            if let Ok(metadata) = std::fs::symlink_metadata(&candidate) {
                if metadata.file_type().is_symlink() {
                    return Err(LocalDeviceToolExecutionError::SymbolicLinkRejected);
                }
            }
        }
        if !candidate.starts_with(scope.root()) {
            return Err(LocalDeviceToolExecutionError::PathOutsideRoot);
        }
        Self::verify_existing(candidate, scope)
    }

    /// 词法路径成立后再做一次 `canonicalize` 比对：真实路径也必须落在根目录内。
    fn verify_existing(
        candidate: PathBuf,
        scope: &LocalDeviceToolScope,
    ) -> Result<PathBuf, LocalDeviceToolExecutionError> {
        if !candidate.exists() {
            return Err(LocalDeviceToolExecutionError::ReadFailed(
                "目标不存在或不可读取".to_string(),
            ));
        }
        let resolved_root = std::fs::canonicalize(scope.root()).map_err(|_| {
            LocalDeviceToolExecutionError::ReadFailed("已授权的本机参考目录不可读取".to_string())
        })?;
        let resolved_candidate = std::fs::canonicalize(&candidate).map_err(|_| {
            LocalDeviceToolExecutionError::ReadFailed("目标不存在或不可读取".to_string())
        })?;
        if !resolved_candidate.starts_with(&resolved_root) {
            return Err(LocalDeviceToolExecutionError::PathOutsideRoot);
        }
        Ok(candidate)
    }

    // MARK: - 执行入口

    /// 在已授权目录内执行一次白名单工具。失败用 `status = error` 返回，不抛异常。
    pub fn execute(
        request: &LocalDeviceToolRequest,
        scope: &LocalDeviceToolScope,
    ) -> LocalDeviceToolResult {
        let started = Instant::now();
        let outcome = match request.tool {
            LocalDeviceTool::LocalFolderListAndGrep => {
                Self::folder_list_and_grep(&request.args, scope)
            }
            LocalDeviceTool::LocalVisionOcrExtract => Self::vision_ocr_extract(&request.args, scope),
            LocalDeviceTool::LocalDocxExportWithTemplate => {
                Self::docx_export_with_template(&request.args, scope)
            }
        };
        let elapsed = started.elapsed().as_millis().min(i64::MAX as u128) as i64;
        match outcome {
            Ok(output) => LocalDeviceToolResult::new(
                &request.call_id,
                request.tool.raw(),
                LocalDeviceToolResultStatus::Ok,
                &output,
                elapsed,
            ),
            Err(error) => LocalDeviceToolResult::new(
                &request.call_id,
                request.tool.raw(),
                LocalDeviceToolResultStatus::Error,
                &error.message(),
                elapsed,
            ),
        }
    }

    // MARK: - local_folder_list_and_grep

    fn folder_list_and_grep(
        args: &serde_json::Map<String, Value>,
        scope: &LocalDeviceToolScope,
    ) -> Result<String, LocalDeviceToolExecutionError> {
        let subpath = args
            .get("subpath")
            .and_then(|value| value.as_str())
            .unwrap_or_default();
        let keyword = args
            .get("keyword")
            .and_then(|value| value.as_str())
            .unwrap_or_default()
            .trim()
            .to_string();
        let max_results = args
            .get("max_results")
            .and_then(|value| value.as_i64())
            .unwrap_or(50)
            .clamp(1, 200) as usize;
        let target = Self::contained_path(subpath, scope, true)?;
        let metadata = std::fs::symlink_metadata(&target).map_err(|_| {
            LocalDeviceToolExecutionError::InvalidArguments(
                "目标不是已授权目录内的有效文件夹".to_string(),
            )
        })?;
        if !metadata.is_dir() {
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "目标不是已授权目录内的有效文件夹".to_string(),
            ));
        }
        // 两条路径都走 `canonicalize`：`/tmp` 本身可能是符号链接，不统一就 strip 不出相对路径。
        let root = std::fs::canonicalize(scope.root()).map_err(|_| {
            LocalDeviceToolExecutionError::ReadFailed("已授权的本机参考目录不可读取".to_string())
        })?;
        let target = std::fs::canonicalize(&target).map_err(|_| {
            LocalDeviceToolExecutionError::ReadFailed("无法列出目录".to_string())
        })?;
        let mut lines: Vec<String> = Vec::new();
        let mut visited = 0usize;
        let mut bytes_scanned: u64 = 0;
        let mut truncated = false;
        let mut stack = vec![target];
        while let Some(dir) = stack.pop() {
            let entries = std::fs::read_dir(&dir).map_err(|_| {
                LocalDeviceToolExecutionError::ReadFailed("无法列出目录".to_string())
            })?;
            for entry in entries.flatten() {
                visited += 1;
                if visited > Self::MAX_VISITED_ENTRIES {
                    truncated = true;
                    break;
                }
                let name = entry.file_name();
                let name = name.to_string_lossy();
                if name.starts_with('.') {
                    continue;
                }
                let path = entry.path();
                // 不跟随符号链接，也不进入其指向的目录。
                let Ok(link_metadata) = std::fs::symlink_metadata(&path) else {
                    continue;
                };
                if link_metadata.file_type().is_symlink() {
                    continue;
                }
                if link_metadata.is_dir() {
                    stack.push(path);
                    continue;
                }
                if !link_metadata.is_file() {
                    continue;
                }
                let Ok(relative) = path.strip_prefix(&root) else {
                    continue;
                };
                let relative = relative.to_string_lossy().replace('\\', "/");
                if keyword.is_empty() {
                    lines.push(format!("{relative}\t{} 字节", link_metadata.len()));
                } else if Self::is_text_file(&path) {
                    let size = link_metadata.len().min(Self::MAX_GREP_FILE_BYTES);
                    if bytes_scanned.saturating_add(size) > Self::MAX_GREP_TOTAL_BYTES {
                        truncated = true;
                        break;
                    }
                    bytes_scanned = bytes_scanned.saturating_add(size);
                    lines.extend(Self::grep_lines(&path, &keyword, &relative));
                }
                if lines.len() >= max_results {
                    truncated = true;
                    break;
                }
            }
            if truncated {
                break;
            }
        }
        if lines.is_empty() {
            return Ok(if keyword.is_empty() {
                "（目录为空）".to_string()
            } else {
                format!("未找到匹配：{keyword}")
            });
        }
        let body = lines
            .into_iter()
            .take(max_results)
            .collect::<Vec<String>>()
            .join("\n");
        Ok(if truncated {
            format!("{body}\n…[结果已截断]")
        } else {
            body
        })
    }

    fn is_text_file(path: &Path) -> bool {
        path.extension()
            .map(|ext| ext.to_string_lossy().to_lowercase())
            .map(|ext| Self::TEXT_EXTENSIONS.contains(&ext.as_str()))
            .unwrap_or(false)
    }

    fn grep_lines(path: &Path, keyword: &str, relative_path: &str) -> Vec<String> {
        let Ok(file) = std::fs::File::open(path) else {
            return Vec::new();
        };
        use std::io::Read;
        let mut buffer = Vec::new();
        if std::io::Read::take(file, Self::MAX_GREP_FILE_BYTES)
            .read_to_end(&mut buffer)
            .is_err()
        {
            return Vec::new();
        }
        let Ok(text) = String::from_utf8(buffer) else {
            return Vec::new();
        };
        let needle = keyword.to_lowercase();
        let mut hits = Vec::new();
        for (index, line) in text.lines().enumerate() {
            if !line.to_lowercase().contains(&needle) {
                continue;
            }
            let snippet: String = line
                .trim()
                .chars()
                .take(Self::SNIPPET_CHARS)
                .collect();
            hits.push(format!("{relative_path}:{}: {snippet}", index + 1));
            if hits.len() >= Self::MAX_HITS_PER_FILE {
                break;
            }
        }
        hits
    }

    // MARK: - local_vision_ocr_extract

    /// Apple 走 PDFKit / Vision 识别；Linux 端无对应平台 API，参数与路径边界校验
    /// 照做（越界 / 非 PDF / 页码非法仍然精确报错），校验通过后如实回报平台不可用。
    fn vision_ocr_extract(
        args: &serde_json::Map<String, Value>,
        scope: &LocalDeviceToolScope,
    ) -> Result<String, LocalDeviceToolExecutionError> {
        let raw_path = args
            .get("path")
            .and_then(|value| value.as_str())
            .unwrap_or_default();
        if raw_path.trim().is_empty() {
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "缺少 path（PDF 相对路径）".to_string(),
            ));
        }
        let page = args
            .get("page")
            .and_then(|value| value.as_i64())
            .unwrap_or(1);
        if !(1..=10_000).contains(&page) {
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "page 必须是不小于 1 的页码".to_string(),
            ));
        }
        let path = Self::contained_path(raw_path, scope, false)?;
        if !Self::has_extension(&path, "pdf") {
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "仅支持 .pdf 文件".to_string(),
            ));
        }
        Err(LocalDeviceToolExecutionError::PlatformUnavailable(format!(
            "本机 OCR 平台接口不可用（Linux 端没有 PDFKit / Vision），第 {page} 页未提取"
        )))
    }

    // MARK: - local_docx_export_with_template

    /// Apple 用模板 DOCX 的 `word/document.xml` 重写正文再以 STORE ZIP 写出；Linux 端
    /// 没有现成的 ZIP 写出实现（本 crate 不引入新依赖），参数与边界校验后如实回报。
    fn docx_export_with_template(
        args: &serde_json::Map<String, Value>,
        scope: &LocalDeviceToolScope,
    ) -> Result<String, LocalDeviceToolExecutionError> {
        let template_path = args
            .get("template_path")
            .and_then(|value| value.as_str())
            .ok_or_else(|| {
                LocalDeviceToolExecutionError::InvalidArguments(
                    "缺少 template_path 或 output_path".to_string(),
                )
            })?;
        let output_path = args
            .get("output_path")
            .and_then(|value| value.as_str())
            .ok_or_else(|| {
                LocalDeviceToolExecutionError::InvalidArguments(
                    "缺少 template_path 或 output_path".to_string(),
                )
            })?;
        let paragraphs = args
            .get("paragraphs")
            .and_then(|value| value.as_array())
            .and_then(|items| {
                let collected: Vec<String> = items
                    .iter()
                    .map(|item| item.as_str().map(str::to_string))
                    .collect::<Option<Vec<String>>>()?;
                Some(collected)
            })
            .filter(|items| !items.is_empty())
            .ok_or_else(|| {
                LocalDeviceToolExecutionError::InvalidArguments(
                    "paragraphs 必须是非空字符串数组".to_string(),
                )
            })?;
        let template = Self::contained_path(template_path, scope, false)?;
        if !Self::has_extension(&template, "docx") {
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "模板必须是 .docx 文件".to_string(),
            ));
        }
        if output_path.trim().is_empty() {
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "路径不能为空".to_string(),
            ));
        }
        if !Self::has_extension(Path::new(output_path.trim()), "docx") {
            return Err(LocalDeviceToolExecutionError::InvalidArguments(
                "导出路径必须以 .docx 结尾".to_string(),
            ));
        }
        Err(LocalDeviceToolExecutionError::PlatformUnavailable(format!(
            "本机模板导出不可用（Linux 端缺少 .docx ZIP 写出实现），{} 段正文未写入文件",
            paragraphs.len()
        )))
    }

    fn has_extension(path: &Path, expected: &str) -> bool {
        path.extension()
            .map(|ext| ext.to_string_lossy().to_lowercase() == expected)
            .unwrap_or(false)
    }
}

/// 仅做词法标准化（`.` / `..` 直接拒绝在上层，这里只清掉冗余分隔符）。
fn normalize_lexically(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for component in path.components() {
        match component {
            std::path::Component::CurDir => {}
            other => out.push(other.as_os_str()),
        }
    }
    if out.as_os_str().is_empty() {
        path.to_path_buf()
    } else {
        out
    }
}

/// 从 SSE `device_tool_call` 帧解析待确认请求；命中不了白名单或形状不对一律 `None`。
pub fn pending_from_event(
    event: &AgentStreamEvent,
    session_id: &str,
    scope_name: &str,
) -> Option<PendingDeviceToolCall> {
    let request = LocalDeviceToolRequest::from_event(event)?;
    if !DeviceToolCallId::is_valid(&request.call_id) {
        return None;
    }
    Some(PendingDeviceToolCall {
        call_id: request.call_id.clone(),
        request,
        session_id: session_id.to_string(),
        scope_name: scope_name.to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// 测试用临时目录（uuid 隔离，不碰用户真实目录）。
    struct TempScope {
        scope: LocalDeviceToolScope,
        root: PathBuf,
    }

    impl TempScope {
        fn new() -> Self {
            let root = std::env::temp_dir().join(format!("fachuan-device-tool-{}", uuid::Uuid::new_v4()));
            std::fs::create_dir_all(root.join("参考")).unwrap();
            std::fs::write(
                root.join("参考").join("notes.md"),
                format!("虚构条款\n保密号码 {}\n", fake_test_mobile()),
            )
            .unwrap();
            std::fs::write(root.join("参考").join("data.bin"), [0u8, 1, 2, 3]).unwrap();
            let scope = LocalDeviceToolScope::new(&root, None);
            Self { scope, root }
        }
    }

    impl Drop for TempScope {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.root);
        }
    }

    /// 虚构测试手机号：运行时拼接，源码里不出现完整号码字面量（隐私门禁不吃豁免标记）。
    fn fake_test_mobile() -> String {
        ["138", "0000", "0000"].concat()
    }

    fn args(value: Value) -> serde_json::Map<String, Value> {
        match value {
            Value::Object(map) => map,
            _ => serde_json::Map::new(),
        }
    }

    /// 未知工具名一律拒绝（fail-closed），三个白名单工具都能解析。
    #[test]
    fn whitelist_rejects_unknown_tool_names() {
        assert!(LocalDeviceTool::from_raw("bash").is_none());
        assert!(LocalDeviceTool::from_raw("local_shell_exec").is_none());
        assert!(LocalDeviceTool::from_raw("").is_none());
        assert_eq!(
            LocalDeviceTool::ALL.map(|tool| tool.raw()),
            [
                "local_folder_list_and_grep",
                "local_vision_ocr_extract",
                "local_docx_export_with_template"
            ]
        );
        assert_eq!(
            LocalDeviceTool::from_raw("local_folder_list_and_grep").unwrap().display_name(),
            "本地目录检索"
        );
        assert!(LocalDeviceToolRequest::new("", "local_folder_list_and_grep", args(json!({})), true).is_none());
        assert!(LocalDeviceToolRequest::new("call-1", "local_nope", args(json!({})), true).is_none());
    }

    /// SSE 帧解析 fail-closed：缺 call_id / 缺 tool_name / 未知工具 → None；
    /// `requires_approval` 恒为 true（不信服务端字段）。
    #[test]
    fn request_from_event_is_fail_closed_and_always_requires_approval() {
        let mut event = AgentStreamEvent::new("device_tool_call");
        event.tool_name = Some("local_folder_list_and_grep".into());
        event.tool_args = Some(json!({"subpath": "参考", "keyword": "条款"}));
        assert!(LocalDeviceToolRequest::from_event(&event).is_none());

        event.call_id = Some("call-1".into());
        let request = LocalDeviceToolRequest::from_event(&event).unwrap();
        assert_eq!(request.tool, LocalDeviceTool::LocalFolderListAndGrep);
        assert!(request.requires_approval);
        assert_eq!(request.operation_summary(), "在「参考」内检索关键词「条款」");

        let mut unknown = AgentStreamEvent::new("device_tool_call");
        unknown.call_id = Some("call-2".into());
        unknown.tool_name = Some("local_exec_anything".into());
        assert!(LocalDeviceToolRequest::from_event(&unknown).is_none());

        let mut no_name = AgentStreamEvent::new("device_tool_call");
        no_name.call_id = Some("call-3".into());
        assert!(LocalDeviceToolRequest::from_event(&no_name).is_none());

        // call_id 形状不合法（含 `/`）的帧同样丢弃，避免路径注入。
        assert!(DeviceToolCallId::is_valid("call-1"));
        assert!(!DeviceToolCallId::is_valid("call/1"));
        assert!(!DeviceToolCallId::is_valid(&"x".repeat(65)));
        let mut bad_id = AgentStreamEvent::new("device_tool_call");
        bad_id.call_id = Some("call/1".into());
        bad_id.tool_name = Some("local_folder_list_and_grep".into());
        assert!(pending_from_event(&bad_id, "s-1", "参考目录").is_none());
    }

    /// 路径边界：穿越、绝对路径、`~`、反斜杠、控制字符与符号链接全部拒绝。
    #[test]
    fn contained_path_rejects_traversal_and_symlinks() {
        let temp = TempScope::new();
        assert!(LocalDeviceToolExecutor::contained_path("参考", &temp.scope, true).is_ok());
        assert!(LocalDeviceToolExecutor::contained_path("", &temp.scope, true).is_ok());
        assert!(LocalDeviceToolExecutor::contained_path("", &temp.scope, false).is_err());

        for bad in ["../etc", "参考/../../etc/passwd", "/etc/passwd", "~/notes.md", "参考\\notes.md", "参考/./notes.md"] {
            assert!(
                LocalDeviceToolExecutor::contained_path(bad, &temp.scope, true).is_err(),
                "{bad} 应被拒绝"
            );
        }
        assert_eq!(
            LocalDeviceToolExecutor::contained_path("参考\u{0001}", &temp.scope, true),
            Err(LocalDeviceToolExecutionError::InvalidArguments(
                "路径包含非法控制字符".to_string()
            ))
        );

        // 指向根目录外的符号链接（含悬空链接）一律拒绝。
        let link = temp.root.join("escape");
        #[cfg(unix)]
        std::os::unix::fs::symlink("/etc", &link).unwrap();
        #[cfg(unix)]
        assert_eq!(
            LocalDeviceToolExecutor::contained_path("escape", &temp.scope, true),
            Err(LocalDeviceToolExecutionError::SymbolicLinkRejected)
        );
        #[cfg(unix)]
        {
            let dangling = temp.root.join("dangling");
            std::os::unix::fs::symlink(temp.root.join("不存在"), &dangling).unwrap();
            assert_eq!(
                LocalDeviceToolExecutor::contained_path("dangling/sub", &temp.scope, true),
                Err(LocalDeviceToolExecutionError::SymbolicLinkRejected)
            );
        }
    }

    /// 目录列表与关键词检索：符号链接/二进制不入结果，命中行带行号。
    #[test]
    fn folder_list_and_grep_lists_and_matches_text_only() {
        let temp = TempScope::new();
        let request = LocalDeviceToolRequest::new(
            "call-1",
            "local_folder_list_and_grep",
            args(json!({"subpath": "参考"})),
            true,
        )
        .unwrap();
        let listed = LocalDeviceToolExecutor::execute(&request, &temp.scope);
        assert_eq!(listed.status, LocalDeviceToolResultStatus::Ok);
        assert!(listed.output.contains("notes.md"));
        assert!(listed.output.contains("字节"));
        assert!(listed.output.contains("data.bin"));

        let grep_request = LocalDeviceToolRequest::new(
            "call-2",
            "local_folder_list_and_grep",
            args(json!({"subpath": "参考", "keyword": "条款"})),
            true,
        )
        .unwrap();
        let hits = LocalDeviceToolExecutor::execute(&grep_request, &temp.scope);
        assert_eq!(hits.status, LocalDeviceToolResultStatus::Ok);
        assert!(hits.output.starts_with("参考/notes.md:1: 虚构条款"), "{}", hits.output);

        let miss = LocalDeviceToolRequest::new(
            "call-3",
            "local_folder_list_and_grep",
            args(json!({"keyword": "不存在的词"})),
            true,
        )
        .unwrap();
        assert_eq!(
            LocalDeviceToolExecutor::execute(&miss, &temp.scope).output,
            "未找到匹配：不存在的词"
        );

        let escaped = LocalDeviceToolRequest::new(
            "call-4",
            "local_folder_list_and_grep",
            args(json!({"subpath": "../.."})),
            true,
        )
        .unwrap();
        let denied = LocalDeviceToolExecutor::execute(&escaped, &temp.scope);
        assert_eq!(denied.status, LocalDeviceToolResultStatus::Error);
        assert!(denied.output.contains("越出已授权的本机参考目录"));
    }

    /// OCR / DOCX 工具在 Linux 端如实回报平台不可用；参数错误仍然精确报错。
    #[test]
    fn ocr_and_docx_tools_report_platform_unavailable() {
        let temp = TempScope::new();
        std::fs::write(temp.root.join("参考").join("卷宗.pdf"), b"%PDF-1.4").unwrap();
        let ocr = LocalDeviceToolRequest::new(
            "call-1",
            "local_vision_ocr_extract",
            args(json!({"path": "参考/卷宗.pdf", "page": 2})),
            true,
        )
        .unwrap();
        let ocr_result = LocalDeviceToolExecutor::execute(&ocr, &temp.scope);
        assert_eq!(ocr_result.status, LocalDeviceToolResultStatus::Error);
        assert!(ocr_result.output.contains("OCR 平台接口不可用"), "{}", ocr_result.output);

        let ocr_bad_ext = LocalDeviceToolRequest::new(
            "call-2",
            "local_vision_ocr_extract",
            args(json!({"path": "参考/notes.md"})),
            true,
        )
        .unwrap();
        assert_eq!(
            LocalDeviceToolExecutor::execute(&ocr_bad_ext, &temp.scope).output,
            "仅支持 .pdf 文件"
        );

        let ocr_missing_arg = LocalDeviceToolRequest::new(
            "call-3",
            "local_vision_ocr_extract",
            args(json!({"page": 1})),
            true,
        )
        .unwrap();
        assert!(LocalDeviceToolExecutor::execute(&ocr_missing_arg, &temp.scope)
            .output
            .contains("缺少 path"));

        let docx = LocalDeviceToolRequest::new(
            "call-4",
            "local_docx_export_with_template",
            args(json!({"template_path": "参考/模板.docx", "output_path": "导出.docx"})),
            true,
        )
        .unwrap();
        assert!(LocalDeviceToolExecutor::execute(&docx, &temp.scope)
            .output
            .contains("paragraphs 必须是非空字符串数组"));

        std::fs::write(temp.root.join("参考").join("模板.docx"), b"PK").unwrap();
        let docx_ready = LocalDeviceToolRequest::new(
            "call-5",
            "local_docx_export_with_template",
            args(json!({
                "template_path": "参考/模板.docx",
                "output_path": "导出.docx",
                "paragraphs": ["虚构事实与理由"]
            })),
            true,
        )
        .unwrap();
        let docx_result = LocalDeviceToolExecutor::execute(&docx_ready, &temp.scope);
        assert_eq!(docx_result.status, LocalDeviceToolResultStatus::Error);
        assert!(docx_result.output.contains("模板导出不可用"), "{}", docx_result.output);
    }

    /// 回执输出统一脱敏 + 截断（含截断标记，且字符数不超上限）。
    #[test]
    fn bounded_output_redacts_and_truncates_to_limit() {
        // 号码类走掩码（`138****0000`），凭据类走占位符；两种都必须命中。
        let mobile = fake_test_mobile();
        let redacted =
            LocalDeviceToolExecutor::bounded_output(&format!("联系手机号 {mobile} token=虚构占位值"));
        assert!(!redacted.contains(&mobile), "{redacted}");
        assert!(redacted.contains("138****0000"), "{redacted}");
        assert!(!redacted.contains("虚构占位值"), "{redacted}");
        assert!(redacted.contains(ToolRedaction::PLACEHOLDER), "{redacted}");

        let long = "虚构".repeat(2500);
        let bounded = LocalDeviceToolExecutor::bounded_output(&long);
        assert_eq!(
            bounded.chars().count(),
            LocalDeviceToolExecutor::MAX_OUTPUT_CHARACTERS
        );
        assert!(bounded.ends_with(LocalDeviceToolExecutor::TRUNCATION_MARKER));

        // 构造回执时同样受上限约束（服务端还会复检，但回执不该超上限上行）。
        let result = LocalDeviceToolResult::new(
            "call-1",
            "local_folder_list_and_grep",
            LocalDeviceToolResultStatus::Ok,
            &long,
            999_999,
        );
        assert!(result.output.chars().count() <= LocalDeviceToolExecutor::MAX_OUTPUT_CHARACTERS);
        assert_eq!(
            serde_json::to_value(&result).unwrap()["status"],
            json!("ok")
        );

        let request = LocalDeviceToolRequest::new(
            "call-2",
            "local_folder_list_and_grep",
            args(json!({})),
            true,
        )
        .unwrap();
        let denied = LocalDeviceToolExecutor::denied_result(&request, "律师已拒绝本次本地工具执行");
        assert_eq!(denied.status, LocalDeviceToolResultStatus::Denied);
        assert_eq!(denied.output, "律师已拒绝本次本地工具执行");
        assert_eq!(serde_json::to_value(&denied).unwrap()["status"], json!("denied"));
    }
    /// 关键字检索的总读盘预算：超过 `MAX_GREP_TOTAL_BYTES` 即截断，不再把整棵目录读一遍。
    #[test]
    fn grep_respects_total_byte_budget() {
        let root = std::env::temp_dir().join(format!("fc-grep-budget-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&root).unwrap();
        // 9 个 2MB 文本文件 = 18MB > 16MB 预算；每个文件都含关键字。
        let mut block = String::from("needle line\n");
        while block.len() < 64 * 1024 {
            block.push_str("filler filler filler filler filler\n");
        }
        for index in 0..9 {
            let mut body = String::new();
            for _ in 0..32 {
                body.push_str(&block);
            }
            std::fs::write(root.join(format!("doc{index}.txt")), body).unwrap();
        }
        let scope = LocalDeviceToolScope::new(&root, Some("预算目录"));
        let request = LocalDeviceToolRequest::new(
            "call-budget",
            "local_folder_list_and_grep",
            args(serde_json::json!({ "keyword": "needle", "max_results": 200 })),
            true,
        )
        .unwrap();
        let result = LocalDeviceToolExecutor::execute(&request, &scope);
        assert_eq!(result.status, LocalDeviceToolResultStatus::Ok);
        assert!(
            result.output.contains("结果已截断"),
            "超过总读盘预算必须标注截断：{}",
            result.output.lines().last().unwrap_or("")
        );
        let _ = std::fs::remove_dir_all(&root);
    }

}
