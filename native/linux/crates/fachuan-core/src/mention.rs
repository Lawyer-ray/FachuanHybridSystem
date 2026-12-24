//! `@` / `/` 引用 token 的识别、替换与出站引用块构建（纯函数）。
//!
//! 1:1 移植自 Swift `Mention.swift`（对齐 `frontend/src/features/copilot/domain/mention.ts`）。
//! 所有偏移量都是 UTF-16 code unit 偏移，与 Swift `NSString` / `NSRange` 一致。

use serde::{Deserialize, Serialize};

use crate::models::{ScopeKind, SessionScope};

/// 输入去抖窗口（毫秒）。替换候选、移动光标或切换草稿都会取消旧请求。
pub const QUERY_DEBOUNCE_MILLIS: u64 = 150;

/// 引用候选。
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
pub struct MentionCandidate {
    /// `"case"` / `"contract"` / `"document"` / `"folder"`
    pub kind: String,
    pub ref_id: Option<i64>,
    pub label: String,
    pub sublabel: Option<String>,
    pub subpath: Option<String>,
    /// `"case"` / `"contract"`：决定出站块里的 id 键名
    pub owner_kind: String,
    pub owner_id: i64,
}

/// 光标前识别出的触发 token（`start`/`end` 是 UTF-16 offset，`end` 恒等于 caret）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MentionToken {
    pub trigger: String,
    pub query: String,
    pub start: usize,
    pub end: usize,
}

/// `@` 菜单的展示态；空结果、无权限、离线分别给不同提示。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MentionMenuStatus {
    Idle,
    Loading { query: String },
    Results(Vec<MentionCandidate>),
    Empty { query: String },
    Forbidden { query: String },
    Offline { query: String },
}

impl MentionMenuStatus {
    /// 菜单底部的单行提示；无结果类状态给出不同文案。
    pub fn notice(&self) -> Option<&'static str> {
        match self {
            MentionMenuStatus::Idle | MentionMenuStatus::Results(_) => None,
            MentionMenuStatus::Loading { .. } => Some("正在搜索案件、合同与本案材料…"),
            MentionMenuStatus::Empty { .. } => Some("没有匹配的引用对象 · 试试案件名或文件名"),
            MentionMenuStatus::Forbidden { .. } => Some("没有权限查看这些材料，请确认登录状态与业务范围"),
            MentionMenuStatus::Offline { .. } => Some("当前离线，无法搜索案件/合同；已选材料仍可发送"),
        }
    }
}

pub struct Mention;

/// `@`/`/` 只在词首开火：草稿开头、空白后、标点后。
fn is_boundary_before(ch: u32) -> bool {
    matches!(
        ch,
        0x20 // 空格
            | 0x09 // tab
            | 0x0A // 换行
            | 0xFF0C // ，
            | 0x3002 // 。
            | 0x3001 // 、
            | 0xFF1B // ；
            | 0xFF1A // ：
            | 0xFF08 // （
            | 0x0028 // (
            | 0x0022 // "
            | 0x0027 // '
            | 0x002F // /
    )
}

const AT_SIGN: u32 = 0x40;
const SLASH_SIGN: u32 = 0x2F;
const COLON_SIGN: u32 = 0x3A;

fn utf16_units(text: &str) -> Vec<u16> {
    text.encode_utf16().collect()
}

fn utf16_slice(units: &[u16], start: usize, end: usize) -> String {
    let slice = &units[start..end];
    String::from_utf16_lossy(slice)
}

impl Mention {
    /// 上下键移动 `@` 候选高亮的下一位置：在 `len` 个候选间按 `delta` 循环回绕（UX-110c）。
    pub fn next_highlight(current: usize, len: usize, delta: isize) -> usize {
        if len == 0 {
            return 0;
        }
        (current as isize + delta).rem_euclid(len as isize) as usize
    }

    /// 把查询结果归类为菜单状态；离线/无权限优先于「空结果」。
    pub fn menu_status(
        candidates: &[MentionCandidate],
        is_offline: bool,
        error_text: Option<&str>,
        query: &str,
    ) -> MentionMenuStatus {
        if !candidates.is_empty() {
            return MentionMenuStatus::Results(candidates.to_vec());
        }
        let error = error_text.unwrap_or("").to_lowercase();
        let forbidden_hints = [
            "401",
            "403",
            "unauthorized",
            "forbidden",
            "登录已过期",
            "无权",
            "权限",
        ];
        if forbidden_hints.iter().any(|hint| error.contains(hint)) {
            return MentionMenuStatus::Forbidden {
                query: query.to_string(),
            };
        }
        let offline_hints = ["离线", "网络错误", "network", "offline", "timed out", "超时"];
        if is_offline || offline_hints.iter().any(|hint| error.contains(hint)) {
            return MentionMenuStatus::Offline {
                query: query.to_string(),
            };
        }
        MentionMenuStatus::Empty {
            query: query.to_string(),
        }
    }

    /// 识别光标前的触发 token；遇空白放弃，`//` 与 `:/` 不算触发。
    pub fn detect_token(text: &str, caret_utf16: usize) -> Option<MentionToken> {
        let units = utf16_units(text);
        if caret_utf16 > units.len() {
            return None;
        }
        let mut index = caret_utf16 as isize - 1;
        while index >= 0 {
            let ch = units[index as usize] as u32;
            if ch == 0x20 || ch == 0x09 || ch == 0x0A {
                return None;
            }
            if ch != AT_SIGN && ch != SLASH_SIGN {
                index -= 1;
                continue;
            }
            let before: Option<u32> = if index == 0 {
                None
            } else {
                Some(units[(index - 1) as usize] as u32)
            };
            if let Some(before) = before {
                if !is_boundary_before(before) {
                    return None;
                }
            }
            if ch == SLASH_SIGN && (before == Some(SLASH_SIGN) || before == Some(COLON_SIGN)) {
                return None;
            }
            let start = index as usize;
            let query = utf16_slice(&units, start + 1, caret_utf16);
            return Some(MentionToken {
                trigger: if ch == AT_SIGN { "@" } else { "/" }.to_string(),
                query,
                start,
                end: caret_utf16,
            });
        }
        None
    }

    /// 把 token 替换成插入文本，并给出新光标位置。
    pub fn insert(text: &str, token: &MentionToken, insert_text: &str) -> (String, usize) {
        let units = utf16_units(text);
        if token.start > token.end || token.end > units.len() {
            return (text.to_string(), token.end);
        }
        let mut next = utf16_slice(&units, 0, token.start);
        next.push_str(insert_text);
        next.push_str(&utf16_slice(&units, token.end, units.len()));
        (next, token.start + insert_text.encode_utf16().count())
    }

    /// 出站引用块里的归属检查（仅供界面提前标出失效引用，最终仍以 `OutgoingBuilder` 校验为准）。
    pub fn validation_issue(candidate: &MentionCandidate, scope: Option<&SessionScope>) -> Option<String> {
        let Some(scope) = scope else {
            return None;
        };
        if scope.kind == ScopeKind::Chat {
            return Some("通用对话不能引用业务材料，请移除".to_string());
        }
        let owner_kind = if scope.kind == ScopeKind::Case {
            "case"
        } else {
            "contract"
        };
        if candidate.owner_kind != owner_kind || Some(candidate.owner_id) != scope.ref_id {
            return Some("来自其他案件或合同的引用，请移除后重新选择".to_string());
        }
        let root = candidate.kind == "case" || candidate.kind == "contract";
        if root {
            if candidate.kind != candidate.owner_kind || candidate.ref_id != Some(candidate.owner_id) {
                return Some("引用缺少有效来源，请重新选择".to_string());
            }
            return None;
        }
        let valid_path = matches!(candidate.kind.as_str(), "document" | "folder")
            && candidate
                .subpath
                .as_ref()
                .map(|path| {
                    !path.trim().is_empty() && !path.starts_with('/') && !path.split('/').any(|s| s == "..")
                })
                .unwrap_or(false);
        if !valid_path {
            return Some("引用缺少有效路径，请重新选择".to_string());
        }
        None
    }

    /// 当前案件/合同的材料排在候选最前；其余保持输入顺序。
    pub fn prioritize(candidates: Vec<MentionCandidate>, scope: Option<&SessionScope>) -> Vec<MentionCandidate> {
        let Some(scope) = scope else {
            return candidates;
        };
        if scope.kind == ScopeKind::Chat {
            return candidates;
        }
        let Some(ref_id) = scope.ref_id else {
            return candidates;
        };
        let owner_kind = if scope.kind == ScopeKind::Case {
            "case"
        } else {
            "contract"
        };
        let mut materials = Vec::new();
        let mut roots = Vec::new();
        let mut others = Vec::new();
        for candidate in candidates {
            let same_owner = candidate.owner_kind == owner_kind && candidate.owner_id == ref_id;
            if same_owner {
                if candidate.kind == "document" || candidate.kind == "folder" {
                    materials.push(candidate);
                } else {
                    roots.push(candidate);
                }
            } else {
                others.push(candidate);
            }
        }
        materials.into_iter().chain(roots).chain(others).collect()
    }

    /// 出站引用块的唯一构造点：与 `Transcript::split_ref_blocks` 严格互逆。
    pub fn ref_block(candidate: &MentionCandidate, attachment_id: Option<&str>) -> String {
        let name = collapse_whitespace(&sanitize_brackets(&candidate.label));
        if name.is_empty() {
            return String::new();
        }
        let subpath = sanitize_brackets(candidate.subpath.as_deref().unwrap_or("")).replace('"', "'");
        let id_key = if candidate.owner_kind == "case" {
            "case_id"
        } else {
            "contract_id"
        };
        let head = match attachment_id {
            Some(id) => format!("attachment_id={id}, "),
            None => String::new(),
        };
        let unit = match candidate.kind.as_str() {
            "case" | "contract" | "folder" => "已引用目录",
            _ => "已引用文件",
        };
        format!(
            "[{unit}：{name} ({head}{id_key}={}, subpath=\"{subpath}\")]",
            candidate.owner_id
        )
    }
}

/// 把 `[\r\n\[\]]+` 折叠成单个空格（Swift 正则 `[\r\n\[\]]+` → " "）。
fn sanitize_brackets(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut in_run = false;
    for ch in text.chars() {
        if ch == '\r' || ch == '\n' || ch == '[' || ch == ']' {
            if !in_run {
                out.push(' ');
                in_run = true;
            }
        } else {
            in_run = false;
            out.push(ch);
        }
    }
    out
}

/// 把 `\s+` 折叠成单个空格并去掉首尾空白（Swift 正则 `\s+` → " " + trim）。
fn collapse_whitespace(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut in_run = false;
    for ch in text.chars() {
        if ch.is_whitespace() {
            if !in_run {
                out.push(' ');
                in_run = true;
            }
        } else {
            in_run = false;
            out.push(ch);
        }
    }
    out.trim().to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scope(kind: ScopeKind, ref_id: Option<i64>) -> SessionScope {
        SessionScope {
            kind,
            ref_id,
            title: String::new(),
        }
    }

    fn candidate(kind: &str, owner_kind: &str, owner_id: i64) -> MentionCandidate {
        MentionCandidate {
            kind: kind.to_string(),
            ref_id: Some(owner_id),
            label: "示例材料".to_string(),
            sublabel: None,
            subpath: Some("1-示例/示例.pdf".to_string()),
            owner_kind: owner_kind.to_string(),
            owner_id,
        }
    }

    #[test]
    fn detect_token_at_start_and_after_space() {
        let start = Mention::detect_token("@示例", 3).expect("token at start");
        assert_eq!(
            start,
            MentionToken {
                trigger: "@".to_string(),
                query: "示例".to_string(),
                start: 0,
                end: 3,
            }
        );

        let after_space = Mention::detect_token("看 @案件", 5).expect("token after space");
        assert_eq!(after_space.trigger, "@");
        assert_eq!(after_space.query, "案件");
        assert_eq!(after_space.start, 2);
    }

    #[test]
    fn detect_token_rejects_email_whitespace_and_url() {
        assert!(Mention::detect_token("foo@bar", 7).is_none());
        assert!(Mention::detect_token("@示 例", 4).is_none());
        assert!(Mention::detect_token("http://x", 8).is_none());
        assert!(Mention::detect_token("https:/", 7).is_none());
        assert_eq!(Mention::detect_token("/skill", 6).map(|t| t.trigger), Some("/".to_string()));
    }

    #[test]
    fn insert_replaces_token_and_moves_caret() {
        let token = MentionToken {
            trigger: "@".to_string(),
            query: "示例".to_string(),
            start: 0,
            end: 3,
        };
        let (text, caret) = Mention::insert("@示例 第3段", &token, "@示例案卷 ");
        assert_eq!(text, "@示例案卷  第3段");
        assert_eq!(caret, 6);
    }

    #[test]
    fn ref_block_cleans_and_formats() {
        let document = MentionCandidate {
            kind: "document".to_string(),
            ref_id: None,
            label: "起诉状\n[草稿].pdf".to_string(),
            sublabel: None,
            subpath: Some("1-一审/起诉状\"草稿\".pdf".to_string()),
            owner_kind: "contract".to_string(),
            owner_id: 5,
        };
        assert_eq!(
            Mention::ref_block(&document, None),
            "[已引用文件：起诉状 草稿 .pdf (contract_id=5, subpath=\"1-一审/起诉状'草稿'.pdf\")]"
        );

        let case_candidate = MentionCandidate {
            kind: "case".to_string(),
            ref_id: None,
            label: "示例案卷".to_string(),
            sublabel: None,
            subpath: Some(String::new()),
            owner_kind: "case".to_string(),
            owner_id: 12,
        };
        assert_eq!(
            Mention::ref_block(&case_candidate, None),
            "[已引用目录：示例案卷 (case_id=12, subpath=\"\")]"
        );

        let with_attachment = MentionCandidate {
            kind: "document".to_string(),
            ref_id: None,
            label: "示例.pdf".to_string(),
            sublabel: None,
            subpath: Some("示例.pdf".to_string()),
            owner_kind: "contract".to_string(),
            owner_id: 5,
        };
        assert_eq!(
            Mention::ref_block(&with_attachment, Some("abc-1")),
            "[已引用文件：示例.pdf (attachment_id=abc-1, contract_id=5, subpath=\"示例.pdf\")]"
        );

        let blank = MentionCandidate {
            kind: "document".to_string(),
            ref_id: None,
            label: " \n ".to_string(),
            sublabel: None,
            subpath: None,
            owner_kind: "case".to_string(),
            owner_id: 1,
        };
        assert_eq!(Mention::ref_block(&blank, None), "");
    }

    #[test]
    fn ref_block_round_trips_through_transcript_split() {
        let folder = MentionCandidate {
            kind: "folder".to_string(),
            ref_id: None,
            label: "证据目录".to_string(),
            sublabel: None,
            subpath: Some("1-示例/证据".to_string()),
            owner_kind: "case".to_string(),
            owner_id: 12,
        };
        let block = Mention::ref_block(&folder, None);
        let content = format!("{block}\n正文");
        let (refs, body) = crate::transcript::Transcript::split_ref_blocks(&content);
        assert_eq!(refs.len(), 1);
        assert_eq!(refs[0].kind, "case");
        assert_eq!(refs[0].owner_id, 12);
        assert_eq!(refs[0].name, "证据目录");
        assert_eq!(refs[0].subpath, "1-示例/证据");
        assert!(refs[0].is_folder);
        assert_eq!(body, "正文");
    }

    #[test]
    fn menu_status_prefers_offline_and_forbidden() {
        let empty = Mention::menu_status(&[], false, None, "示例");
        assert_eq!(empty.notice(), Some("没有匹配的引用对象 · 试试案件名或文件名"));
        let forbidden = Mention::menu_status(&[], false, Some("HTTP 403 Forbidden"), "示例");
        assert!(matches!(forbidden, MentionMenuStatus::Forbidden { .. }));
        assert_eq!(forbidden.notice(), Some("没有权限查看这些材料，请确认登录状态与业务范围"));
        let offline = Mention::menu_status(&[], true, None, "示例");
        assert!(matches!(offline, MentionMenuStatus::Offline { .. }));
        let results = Mention::menu_status(&[candidate("document", "case", 3)], true, None, "示例");
        assert!(matches!(results, MentionMenuStatus::Results(_)));
        assert_eq!(results.notice(), None);
    }

    #[test]
    fn validation_issue_and_prioritize_follow_scope() {
        let case_scope = scope(ScopeKind::Case, Some(7));
        let ok = candidate("document", "case", 7);
        assert_eq!(Mention::validation_issue(&ok, Some(&case_scope)), None);
        let chat_scope = scope(ScopeKind::Chat, None);
        assert_eq!(
            Mention::validation_issue(&ok, Some(&chat_scope)),
            Some("通用对话不能引用业务材料，请移除".to_string())
        );
        let other_owner = candidate("document", "case", 8);
        assert_eq!(
            Mention::validation_issue(&other_owner, Some(&case_scope)),
            Some("来自其他案件或合同的引用，请移除后重新选择".to_string())
        );
        let bad_path = MentionCandidate {
            subpath: Some("../越界.pdf".to_string()),
            ..candidate("document", "case", 7)
        };
        assert_eq!(
            Mention::validation_issue(&bad_path, Some(&case_scope)),
            Some("引用缺少有效路径，请重新选择".to_string())
        );

        let items = vec![
            candidate("contract", "contract", 9),
            candidate("document", "case", 7),
            candidate("case", "case", 7),
        ];
        let ordered = Mention::prioritize(items, Some(&case_scope));
        assert_eq!(
            ordered.iter().map(|c| c.kind.clone()).collect::<Vec<_>>(),
            vec!["document".to_string(), "case".to_string(), "contract".to_string()]
        );
    }

    #[test]
    fn next_highlight_wraps_within_bounds() {
        assert_eq!(Mention::next_highlight(0, 3, 1), 1);
        assert_eq!(Mention::next_highlight(2, 3, 1), 0);
        assert_eq!(Mention::next_highlight(0, 3, -1), 2);
        assert_eq!(Mention::next_highlight(5, 0, 1), 0);
    }
}
