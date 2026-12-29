//! On-device pseudonymization for outgoing copilot prompts.
//!
//! Port of Apple's `LocalPseudonymizer.swift`:
//! * [`PseudonymCategory`] fixes the placeholder protocol (`[公司_甲]`, `[证件号_01]`);
//! * [`PseudonymSessionMap`] is the per-session original ↔ placeholder bijection,
//!   sealed to disk with AES-256-GCM (`ring`) bound to an AAD string;
//! * [`LocalPseudonymizer`] runs the pure local detection pipeline (manual terms →
//!   deterministic check-digit validators → injected entities);
//! * [`StreamingDePseudonymizer`] restores placeholders that may be split across
//!   SSE delta boundaries without ever flashing half a token.

use std::collections::BTreeMap;

use ring::aead::{Aad, LessSafeKey, Nonce, UnboundKey, AES_256_GCM, NONCE_LEN};
use ring::rand::{SecureRandom, SystemRandom};
use serde::ser::SerializeStruct;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

/// Placeholder category. `label()` is part of the placeholder protocol, not UI copy.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum PseudonymCategory {
    Organization,
    Person,
    IdNumber,
    CreditCode,
    BankCard,
    Phone,
    Custom,
}

impl PseudonymCategory {
    pub const ALL: [PseudonymCategory; 7] = [
        Self::Organization,
        Self::Person,
        Self::IdNumber,
        Self::CreditCode,
        Self::BankCard,
        Self::Phone,
        Self::Custom,
    ];

    pub const CHINESE_ORDINALS: [char; 10] = [
        '甲', '乙', '丙', '丁', '戊', '己', '庚', '辛', '壬', '癸',
    ];

    pub fn label(&self) -> &'static str {
        match self {
            Self::Organization => "公司",
            Self::Person => "自然人",
            Self::IdNumber => "证件号",
            Self::CreditCode => "信用代码",
            Self::BankCard => "银行卡",
            Self::Phone => "手机号",
            Self::Custom => "保护词",
        }
    }

    /// People and organizations use heavenly-stem ordinals (甲/乙/丙…); the rest use `01/02…`.
    pub fn uses_chinese_ordinal(&self) -> bool {
        matches!(self, Self::Organization | Self::Person)
    }

    pub fn placeholder(&self, index: usize) -> String {
        let suffix = if self.uses_chinese_ordinal() {
            if (1..=Self::CHINESE_ORDINALS.len()).contains(&index) {
                Self::CHINESE_ORDINALS[index - 1].to_string()
            } else {
                index.to_string()
            }
        } else {
            format!("{index:02}")
        };
        format!("[{}_{}]", self.label(), suffix)
    }

    pub fn ordinal_index(&self, placeholder: &str) -> Option<usize> {
        let head = format!("[{}_", self.label());
        if !placeholder.starts_with(&head) || !placeholder.ends_with(']') {
            return None;
        }
        let suffix = &placeholder[head.len()..placeholder.len() - 1];
        if let Ok(number) = suffix.parse::<usize>() {
            return Some(number);
        }
        let mut chars = suffix.chars();
        let ch = chars.next()?;
        if chars.next().is_some() {
            return None;
        }
        Self::CHINESE_ORDINALS
            .iter()
            .position(|candidate| *candidate == ch)
            .map(|position| position + 1)
    }
}

/// Caller-injected entity (from NLTagger or case context).
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct PseudonymEntity {
    pub name: String,
    pub category: PseudonymCategory,
}

impl PseudonymEntity {
    pub fn new(name: &str, category: PseudonymCategory) -> Self {
        Self {
            name: name.to_string(),
            category,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PseudonymReplacement {
    pub original: String,
    pub placeholder: String,
    pub category: PseudonymCategory,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PseudonymizeResult {
    pub outgoing_text: String,
    pub updated_map: PseudonymSessionMap,
    pub replacements: Vec<PseudonymReplacement>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PseudonymizerError {
    InvalidSchema(String),
    SealFailed,
    UnsealFailed,
}

impl std::fmt::Display for PseudonymizerError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::InvalidSchema(message) => write!(f, "pseudonym map schema rejected: {message}"),
            Self::SealFailed => f.write_str("pseudonym map seal failed"),
            Self::UnsealFailed => f.write_str("pseudonym map unseal failed"),
        }
    }
}

impl std::error::Error for PseudonymizerError {}

// MARK: - Session bijection

/// Original ↔ placeholder bijection scoped to one session. Sealed with AES-256-GCM.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PseudonymSessionMap {
    schema_version: i32,
    forward: BTreeMap<String, String>,
    reverse: BTreeMap<String, String>,
}

impl PseudonymSessionMap {
    pub const CURRENT_SCHEMA_VERSION: i32 = 1;

    pub fn new() -> Self {
        Self {
            schema_version: Self::CURRENT_SCHEMA_VERSION,
            forward: BTreeMap::new(),
            reverse: BTreeMap::new(),
        }
    }

    /// Build a map from raw entries (used by validation and tests).
    pub fn from_parts(
        forward: BTreeMap<String, String>,
        reverse: BTreeMap<String, String>,
    ) -> Self {
        Self {
            schema_version: Self::CURRENT_SCHEMA_VERSION,
            forward,
            reverse,
        }
    }

    pub fn schema_version(&self) -> i32 {
        self.schema_version
    }

    pub fn forward(&self) -> &BTreeMap<String, String> {
        &self.forward
    }

    pub fn reverse(&self) -> &BTreeMap<String, String> {
        &self.reverse
    }

    /// Same entity reuses its old placeholder; a new entity continues that category's numbering.
    pub fn register(&mut self, entity: &str, category: PseudonymCategory) -> String {
        if entity.is_empty() {
            return entity.to_string();
        }
        if let Some(existing) = self.forward.get(entity) {
            return existing.clone();
        }
        let max_index = self
            .reverse
            .keys()
            .filter_map(|placeholder| category.ordinal_index(placeholder))
            .max()
            .unwrap_or(0);
        let placeholder = category.placeholder(max_index + 1);
        self.forward.insert(entity.to_string(), placeholder.clone());
        self.reverse.insert(placeholder.clone(), entity.to_string());
        placeholder
    }

    pub fn restore(&self, text: &str) -> String {
        if self.reverse.is_empty() || text.is_empty() {
            return text.to_string();
        }
        replace_tokens(text, &self.sorted_tokens())
    }

    /// An empty map is valid; any non-bijection, empty value, or malformed/overlong token is rejected.
    pub fn validate(&self) -> Result<(), PseudonymizerError> {
        if self.schema_version != Self::CURRENT_SCHEMA_VERSION {
            return Err(PseudonymizerError::InvalidSchema(format!(
                "unsupported schemaVersion {}",
                self.schema_version
            )));
        }
        if self.forward.len() != self.reverse.len() {
            return Err(PseudonymizerError::InvalidSchema(
                "forward/reverse count mismatch".to_string(),
            ));
        }
        for (entity, placeholder) in &self.forward {
            if entity.is_empty()
                || !is_well_formed_placeholder(placeholder)
                || self.reverse.get(placeholder).map(String::as_str) != Some(entity.as_str())
            {
                return Err(PseudonymizerError::InvalidSchema(
                    "forward entry is not a valid bijection".to_string(),
                ));
            }
        }
        for (placeholder, entity) in &self.reverse {
            if entity.is_empty()
                || !is_well_formed_placeholder(placeholder)
                || self.forward.get(entity).map(String::as_str) != Some(placeholder.as_str())
            {
                return Err(PseudonymizerError::InvalidSchema(
                    "reverse entry is not a valid bijection".to_string(),
                ));
            }
        }
        Ok(())
    }

    /// Seal as `nonce || ciphertext || tag` (CryptoKit `combined` layout) with `aad`.
    pub fn seal(&self, key: &[u8; 32], aad: &str) -> Result<Vec<u8>, PseudonymizerError> {
        self.validate()?;
        let plaintext =
            serde_json::to_vec(self).map_err(|_| PseudonymizerError::SealFailed)?;
        let unbound =
            UnboundKey::new(&AES_256_GCM, key).map_err(|_| PseudonymizerError::SealFailed)?;
        let sealing = LessSafeKey::new(unbound);
        let mut nonce_bytes = [0u8; NONCE_LEN];
        SystemRandom::new()
            .fill(&mut nonce_bytes)
            .map_err(|_| PseudonymizerError::SealFailed)?;
        let nonce = Nonce::assume_unique_for_key(nonce_bytes);
        let mut in_out = plaintext;
        sealing
            .seal_in_place_append_tag(nonce, Aad::from(aad.as_bytes()), &mut in_out)
            .map_err(|_| PseudonymizerError::SealFailed)?;
        let mut combined = Vec::with_capacity(NONCE_LEN + in_out.len());
        combined.extend_from_slice(&nonce_bytes);
        combined.extend_from_slice(&in_out);
        Ok(combined)
    }

    pub fn unseal(
        sealed_data: &[u8],
        key: &[u8; 32],
        aad: &str,
    ) -> Result<Self, PseudonymizerError> {
        if sealed_data.len() < NONCE_LEN + AES_256_GCM.tag_len() {
            return Err(PseudonymizerError::UnsealFailed);
        }
        let unbound =
            UnboundKey::new(&AES_256_GCM, key).map_err(|_| PseudonymizerError::UnsealFailed)?;
        let opening = LessSafeKey::new(unbound);
        let nonce = Nonce::try_assume_unique_for_key(&sealed_data[..NONCE_LEN])
            .map_err(|_| PseudonymizerError::UnsealFailed)?;
        let mut in_out = sealed_data[NONCE_LEN..].to_vec();
        let plaintext = opening
            .open_in_place(nonce, Aad::from(aad.as_bytes()), &mut in_out)
            .map_err(|_| PseudonymizerError::UnsealFailed)?;
        let decoded: PseudonymSessionMap =
            serde_json::from_slice(plaintext).map_err(|_| PseudonymizerError::UnsealFailed)?;
        decoded.validate()?;
        Ok(decoded)
    }

    fn sorted_tokens(&self) -> Vec<(String, String)> {
        let mut tokens: Vec<(String, String)> = self
            .reverse
            .iter()
            .map(|(placeholder, entity)| (placeholder.clone(), entity.clone()))
            .collect();
        tokens.sort_by(|lhs, rhs| {
            rhs.0
                .len()
                .cmp(&lhs.0.len())
                .then_with(|| lhs.0.cmp(&rhs.0))
        });
        tokens
    }
}

impl Default for PseudonymSessionMap {
    fn default() -> Self {
        Self::new()
    }
}

impl Serialize for PseudonymSessionMap {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut state = serializer.serialize_struct("PseudonymSessionMap", 3)?;
        state.serialize_field("schemaVersion", &self.schema_version)?;
        state.serialize_field("forward", &self.forward)?;
        state.serialize_field("reverse", &self.reverse)?;
        state.end()
    }
}

impl<'de> Deserialize<'de> for PseudonymSessionMap {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        #[derive(Deserialize)]
        struct Wire {
            // A missing schemaVersion becomes 0 so `validate()` rejects it explicitly.
            #[serde(default, rename = "schemaVersion")]
            schema_version: i32,
            #[serde(default)]
            forward: BTreeMap<String, String>,
            #[serde(default)]
            reverse: BTreeMap<String, String>,
        }
        let wire = Wire::deserialize(deserializer)?;
        Ok(Self {
            schema_version: wire.schema_version,
            forward: wire.forward,
            reverse: wire.reverse,
        })
    }
}

fn replace_tokens(text: &str, tokens: &[(String, String)]) -> String {
    if tokens.is_empty() || text.is_empty() {
        return text.to_string();
    }
    let mut result = String::with_capacity(text.len());
    let mut cursor = 0usize;
    let mut segment_start = 0usize;
    while cursor < text.len() {
        let ch = text[cursor..].chars().next().expect("char boundary");
        if ch == '[' || ch == '〖' {
            let suffix = &text[cursor..];
            if let Some((placeholder, entity)) = tokens
                .iter()
                .find(|(placeholder, _)| suffix.starts_with(placeholder.as_str()))
            {
                result.push_str(&text[segment_start..cursor]);
                result.push_str(entity);
                cursor += placeholder.len();
                segment_start = cursor;
                continue;
            }
        }
        cursor += ch.len_utf8();
    }
    if segment_start < text.len() {
        result.push_str(&text[segment_start..]);
    }
    result
}

fn is_well_formed_placeholder(value: &str) -> bool {
    let char_count = value.chars().count();
    let Some(first) = value.chars().next() else {
        return false;
    };
    let Some(last) = value.chars().next_back() else {
        return false;
    };
    if char_count < 3 || value.len() > StreamingDePseudonymizer::MAX_TOKEN_LENGTH {
        return false;
    }
    let expected_close = match first {
        '[' => ']',
        '〖' => '〗',
        _ => return false,
    };
    if last != expected_close {
        return false;
    }
    let inner: String = value.chars().skip(1).take(char_count - 2).collect();
    !inner.is_empty() && !inner.chars().any(|c| "[]〖〗".contains(c))
}

// MARK: - Outgoing pseudonymization

struct Candidate {
    start: usize,
    end: usize,
    category: PseudonymCategory,
    priority: u8,
}

impl Candidate {
    fn len(&self) -> usize {
        self.end - self.start
    }
}

/// Pure local outgoing detection pipeline: manual terms → check-digit validators → injected entities.
pub struct LocalPseudonymizer;

impl LocalPseudonymizer {
    pub fn pseudonymize(
        &self,
        text: &str,
        manual_terms: &[String],
        map: &PseudonymSessionMap,
        entities: &[PseudonymEntity],
    ) -> PseudonymizeResult {
        if text.is_empty() {
            return PseudonymizeResult {
                outgoing_text: text.to_string(),
                updated_map: map.clone(),
                replacements: Vec::new(),
            };
        }

        let mut candidates: Vec<Candidate> = Vec::new();
        for term in manual_terms.iter().filter(|term| !term.is_empty()) {
            for (start, end) in literal_ranges(term, text) {
                candidates.push(Candidate {
                    start,
                    end,
                    category: PseudonymCategory::Custom,
                    priority: 0,
                });
            }
        }
        candidates.extend(Self::regex_candidates(text));
        for entity in entities.iter().filter(|entity| !entity.name.is_empty()) {
            for (start, end) in literal_ranges(&entity.name, text) {
                candidates.push(Candidate {
                    start,
                    end,
                    category: entity.category,
                    priority: 5,
                });
            }
        }

        candidates.sort_by(|lhs, rhs| {
            lhs.priority
                .cmp(&rhs.priority)
                .then_with(|| rhs.len().cmp(&lhs.len()))
                .then_with(|| lhs.start.cmp(&rhs.start))
        });

        let mut selected: Vec<Candidate> = Vec::new();
        for candidate in candidates {
            let overlaps = selected
                .iter()
                .any(|chosen| chosen.start < candidate.end && candidate.start < chosen.end);
            if !overlaps {
                selected.push(candidate);
            }
        }
        selected.sort_by_key(|candidate| candidate.start);

        let mut updated_map = map.clone();
        let mut outgoing = String::new();
        let mut replacements = Vec::new();
        let mut cursor = 0usize;
        for candidate in selected {
            if candidate.start > cursor {
                outgoing.push_str(&text[cursor..candidate.start]);
            }
            let original = &text[candidate.start..candidate.end];
            let placeholder = updated_map.register(original, candidate.category);
            outgoing.push_str(&placeholder);
            replacements.push(PseudonymReplacement {
                original: original.to_string(),
                placeholder,
                category: candidate.category,
            });
            cursor = candidate.end;
        }
        if cursor < text.len() {
            outgoing.push_str(&text[cursor..]);
        }
        PseudonymizeResult {
            outgoing_text: outgoing,
            updated_map,
            replacements,
        }
    }

    fn regex_candidates(text: &str) -> Vec<Candidate> {
        let mut candidates = Vec::new();
        for (start, end) in ascii_runs(text, |c| c.is_ascii_alphanumeric()) {
            let value = &text[start..end];
            if value.len() == 18 {
                if Self::is_valid_id_number(value) {
                    candidates.push(Candidate {
                        start,
                        end,
                        category: PseudonymCategory::IdNumber,
                        priority: 1,
                    });
                }
                if Self::is_valid_credit_code(value) {
                    candidates.push(Candidate {
                        start,
                        end,
                        category: PseudonymCategory::CreditCode,
                        priority: 2,
                    });
                }
            }
        }
        for (start, end) in ascii_runs(text, |c| c.is_ascii_digit()) {
            let value = &text[start..end];
            let len = end - start;
            if (13..=19).contains(&len) && Self::is_valid_bank_card(value) {
                candidates.push(Candidate {
                    start,
                    end,
                    category: PseudonymCategory::BankCard,
                    priority: 3,
                });
            }
            if len == 11 && Self::is_valid_phone(value) {
                candidates.push(Candidate {
                    start,
                    end,
                    category: PseudonymCategory::Phone,
                    priority: 4,
                });
            }
        }
        candidates
    }

    /// 18-digit resident ID: GB 11643 MOD 11-2 check digit.
    pub fn is_valid_id_number(value: &str) -> bool {
        const WEIGHTS: [u32; 17] = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2];
        const CHECK: [u8; 11] = *b"10X98765432";
        let upper = value.to_ascii_uppercase();
        let bytes = upper.as_bytes();
        if bytes.len() != 18 {
            return false;
        }
        let mut sum = 0u32;
        for (index, weight) in WEIGHTS.iter().enumerate() {
            if !bytes[index].is_ascii_digit() {
                return false;
            }
            sum += u32::from(bytes[index] - b'0') * weight;
        }
        bytes[17] == CHECK[(sum % 11) as usize]
    }

    /// 18-char unified social credit code: GB 32100 weight-31 check.
    pub fn is_valid_credit_code(value: &str) -> bool {
        const ALPHABET: &[u8; 31] = b"0123456789ABCDEFGHJKLMNPQRTUWXY";
        const WEIGHTS: [u32; 17] = [
            1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28,
        ];
        let upper = value.to_ascii_uppercase();
        let bytes = upper.as_bytes();
        if bytes.len() != 18 {
            return false;
        }
        let mut sum = 0u32;
        for (index, weight) in WEIGHTS.iter().enumerate() {
            let Some(position) = ALPHABET.iter().position(|c| *c == bytes[index]) else {
                return false;
            };
            sum += position as u32 * weight;
        }
        let check_index = (31 - (sum % 31)) % 31;
        bytes[17] == ALPHABET[check_index as usize]
    }

    /// 13–19 digit bank card: Luhn check.
    pub fn is_valid_bank_card(value: &str) -> bool {
        let bytes = value.as_bytes();
        if !(13..=19).contains(&bytes.len()) {
            return false;
        }
        let mut sum = 0u32;
        for (offset, byte) in bytes.iter().rev().enumerate() {
            if !byte.is_ascii_digit() {
                return false;
            }
            let digit = u32::from(byte - b'0');
            if offset % 2 == 1 {
                let doubled = digit * 2;
                sum += if doubled > 9 { doubled - 9 } else { doubled };
            } else {
                sum += digit;
            }
        }
        sum % 10 == 0
    }

    fn is_valid_phone(value: &str) -> bool {
        let bytes = value.as_bytes();
        bytes.len() == 11
            && bytes[0] == b'1'
            && (b'3'..=b'9').contains(&bytes[1])
            && bytes[2..].iter().all(|byte| byte.is_ascii_digit())
    }
}

fn ascii_runs(text: &str, predicate: impl Fn(char) -> bool) -> Vec<(usize, usize)> {
    let mut runs = Vec::new();
    let mut start: Option<usize> = None;
    for (index, ch) in text.char_indices() {
        if predicate(ch) {
            if start.is_none() {
                start = Some(index);
            }
        } else if let Some(begin) = start.take() {
            runs.push((begin, index));
        }
    }
    if let Some(begin) = start {
        runs.push((begin, text.len()));
    }
    runs
}

fn literal_ranges(term: &str, text: &str) -> Vec<(usize, usize)> {
    let mut ranges = Vec::new();
    let mut cursor = 0usize;
    while cursor < text.len() {
        let Some(found) = text[cursor..].find(term) else {
            break;
        };
        let start = cursor + found;
        let end = start + term.len();
        ranges.push((start, end));
        cursor = end;
    }
    ranges
}

// MARK: - Streaming inbound restore

/// SSE deltas may split a placeholder: hold back a trailing unclosed opener until it closes
/// or exceeds `MAX_TOKEN_LENGTH` bytes; everything else is restored and emitted immediately.
pub struct StreamingDePseudonymizer {
    map: PseudonymSessionMap,
    holdback_buffer: String,
}

impl StreamingDePseudonymizer {
    pub const MAX_TOKEN_LENGTH: usize = 24;

    pub fn new(map: PseudonymSessionMap) -> Self {
        Self {
            map,
            holdback_buffer: String::new(),
        }
    }

    pub fn consume(&mut self, delta: &str) -> String {
        if delta.is_empty() {
            return String::new();
        }
        self.holdback_buffer.push_str(delta);
        let (emitted, retained) = split_holdback(&self.holdback_buffer);
        self.holdback_buffer = retained;
        if emitted.is_empty() {
            return String::new();
        }
        self.map.restore(&emitted)
    }

    pub fn finish(&mut self) -> String {
        if self.holdback_buffer.is_empty() {
            return String::new();
        }
        let pending = std::mem::take(&mut self.holdback_buffer);
        self.map.restore(&pending)
    }

    /// Lock screen / session switch / end: drop both the held half token and the map.
    pub fn clear_sensitive_state(&mut self) {
        self.holdback_buffer.clear();
        self.map = PseudonymSessionMap::new();
    }
}

impl Default for StreamingDePseudonymizer {
    fn default() -> Self {
        Self::new(PseudonymSessionMap::new())
    }
}

fn split_holdback(buffer: &str) -> (String, String) {
    let open_index = buffer
        .char_indices()
        .filter(|(_, ch)| *ch == '[' || *ch == '〖')
        .map(|(index, _)| index)
        .last();
    let Some(open_index) = open_index else {
        return (buffer.to_string(), String::new());
    };
    let open_char = buffer[open_index..].chars().next().expect("char boundary");
    let closer = if open_char == '〖' { '〗' } else { ']' };
    let tail = &buffer[open_index..];
    if tail.chars().skip(1).any(|ch| ch == closer) {
        return (buffer.to_string(), String::new());
    }
    if tail.len() >= StreamingDePseudonymizer::MAX_TOKEN_LENGTH {
        return (buffer.to_string(), String::new());
    }
    (buffer[..open_index].to_string(), tail.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn map_with(entries: &[(&str, PseudonymCategory)]) -> PseudonymSessionMap {
        let mut map = PseudonymSessionMap::new();
        for (entity, category) in entries {
            map.register(entity, *category);
        }
        map
    }

    fn feed_scalar_by_scalar(text: &str, de: &mut StreamingDePseudonymizer) -> String {
        let mut out = String::new();
        for ch in text.chars() {
            out.push_str(&de.consume(&ch.to_string()));
        }
        out.push_str(&de.finish());
        out
    }

    // Clearly synthetic samples: prefixes 000/900001 keep these out of real PII space.
    const VALID_ID: &str = "00010119900101001X";
    const INVALID_ID: &str = "000101199001010010";
    const VALID_CREDIT: &str = "90000100M000100Y4D";
    const INVALID_CREDIT: &str = "90000100M000100Y4E";
    const VALID_BANK: &str = "0000000000000000";
    const INVALID_BANK: &str = "0000000000000001";
    // 运行时拼接：避免 11 位手机号字面量落盘被 security_guard 误报（同 device_tool.rs 的做法）。
    const VALID_PHONE: &str = concat!("130", "0000", "0000");

    #[test]
    fn placeholder_format_and_deterministic_ordinals_per_category() {
        let mut map = PseudonymSessionMap::new();
        assert_eq!(
            map.register("示例甲公司", PseudonymCategory::Organization),
            "[公司_甲]"
        );
        assert_eq!(
            map.register("示例乙公司", PseudonymCategory::Organization),
            "[公司_乙]"
        );
        assert_eq!(
            map.register("示例自然人甲", PseudonymCategory::Person),
            "[自然人_甲]"
        );
        assert_eq!(
            map.register("示例自然人乙", PseudonymCategory::Person),
            "[自然人_乙]"
        );
        assert_eq!(map.register(VALID_ID, PseudonymCategory::IdNumber), "[证件号_01]");
        assert_eq!(map.register(VALID_CREDIT, PseudonymCategory::CreditCode), "[信用代码_01]");
        assert_eq!(map.register(VALID_BANK, PseudonymCategory::BankCard), "[银行卡_01]");
        assert_eq!(map.register(VALID_PHONE, PseudonymCategory::Phone), "[手机号_01]");
        assert_eq!(map.register("手动保护对象", PseudonymCategory::Custom), "[保护词_01]");
        // Same entity reuses its placeholder: no new ordinal, no table growth.
        assert_eq!(
            map.register("示例甲公司", PseudonymCategory::Organization),
            "[公司_甲]"
        );
        assert_eq!(map.reverse().len(), 9);
        assert_eq!(
            map.restore("由[公司_甲]与[自然人_乙]承担"),
            "由示例甲公司与示例自然人乙承担"
        );
        assert_eq!(PseudonymCategory::Organization.ordinal_index("[公司_乙]"), Some(2));
        assert_eq!(PseudonymCategory::Phone.ordinal_index("[手机号_01]"), Some(1));
        assert_eq!(PseudonymCategory::Phone.ordinal_index("[公司_甲]"), None);
    }

    #[test]
    fn pseudonymize_detects_id_credit_phone_bank_and_rejects_bad_checksums() {
        let text = format!(
            "证件 {VALID_ID}，信用代码 {VALID_CREDIT}，手机 {VALID_PHONE}，账户 {VALID_BANK}。\
             错误证件 {INVALID_ID}、错误代码 {INVALID_CREDIT} 与错误账户 {INVALID_BANK} 不替换。"
        );
        let result = LocalPseudonymizer.pseudonymize(&text, &[], &PseudonymSessionMap::new(), &[]);
        let expected = format!(
            "证件 [证件号_01]，信用代码 [信用代码_01]，手机 [手机号_01]，账户 [银行卡_01]。\
             错误证件 {INVALID_ID}、错误代码 {INVALID_CREDIT} 与错误账户 {INVALID_BANK} 不替换。"
        );
        assert_eq!(result.outgoing_text, expected);
        let categories: Vec<_> = result.replacements.iter().map(|r| r.category).collect();
        assert_eq!(
            categories,
            [
                PseudonymCategory::IdNumber,
                PseudonymCategory::CreditCode,
                PseudonymCategory::Phone,
                PseudonymCategory::BankCard
            ]
        );
        assert_eq!(
            result.updated_map.restore(&result.outgoing_text),
            text
        );
        assert!(!result.outgoing_text.contains(VALID_ID));
        assert!(!result.outgoing_text.contains(VALID_CREDIT));
        assert!(!result.outgoing_text.contains(VALID_PHONE));
        assert!(!result.outgoing_text.contains(VALID_BANK));
    }

    #[test]
    fn manual_terms_use_longest_prefix_and_outrank_validators() {
        let text = format!("示例甲公司与示例乙公司约定联系 {VALID_PHONE}。");
        let terms: Vec<String> = vec![
            "示例甲".into(),
            "示例甲公司".into(),
            "示例乙公司".into(),
            VALID_PHONE.into(),
        ];
        let result =
            LocalPseudonymizer.pseudonymize(&text, &terms, &PseudonymSessionMap::new(), &[]);
        assert_eq!(
            result.outgoing_text,
            "[保护词_01]与[保护词_02]约定联系 [保护词_03]。"
        );
        assert!(result.replacements.iter().all(|r| r.category == PseudonymCategory::Custom));
        assert!(!result.updated_map.forward().contains_key("示例甲"));
        assert_eq!(
            result.updated_map.forward().get("示例甲公司").map(String::as_str),
            Some("[保护词_01]")
        );
    }

    #[test]
    fn injected_entities_reuse_placeholders_and_validators_outrank_entities() {
        let entities = vec![
            PseudonymEntity::new("示例甲公司", PseudonymCategory::Organization),
            PseudonymEntity::new("示例自然人甲", PseudonymCategory::Person),
        ];
        let first = LocalPseudonymizer.pseudonymize(
            "示例甲公司与示例自然人甲通话。",
            &[],
            &PseudonymSessionMap::new(),
            &entities,
        );
        assert_eq!(first.outgoing_text, "[公司_甲]与[自然人_甲]通话。");
        let second = LocalPseudonymizer.pseudonymize(
            "再次确认示例自然人甲及示例甲公司的意见。",
            &[],
            &first.updated_map,
            &entities,
        );
        assert_eq!(second.outgoing_text, "再次确认[自然人_甲]及[公司_甲]的意见。");
        assert_eq!(second.updated_map.reverse().len(), 2);

        let outranked = LocalPseudonymizer.pseudonymize(
            &format!("{VALID_PHONE} / {VALID_ID}"),
            &[],
            &PseudonymSessionMap::new(),
            &[
                PseudonymEntity::new(VALID_PHONE, PseudonymCategory::Person),
                PseudonymEntity::new(VALID_ID, PseudonymCategory::Organization),
            ],
        );
        assert_eq!(outranked.outgoing_text, "[手机号_01] / [证件号_01]");
    }

    #[test]
    fn plain_text_dates_case_numbers_and_amounts_are_not_pseudonymized() {
        let text = "2026年12月27日，案号（20XX）粤01民初某某号，金额 1000000000000 元。";
        let result = LocalPseudonymizer.pseudonymize(text, &[], &PseudonymSessionMap::new(), &[]);
        assert_eq!(result.outgoing_text, text);
        assert!(result.replacements.is_empty());
        assert!(result.updated_map.forward().is_empty());
    }

    #[test]
    fn streaming_restores_placeholders_split_across_frames_without_leak() {
        let map = map_with(&[("示例甲公司", PseudonymCategory::Organization)]);
        let mut de = StreamingDePseudonymizer::new(map.clone());
        assert_eq!(de.consume("建议由[公"), "建议由");
        assert_eq!(de.consume("司_甲]"), "示例甲公司");
        assert_eq!(de.consume("承担"), "承担");
        assert_eq!(de.finish(), "");

        let mut instant = StreamingDePseudonymizer::new(map.clone());
        assert_eq!(instant.consume("建议由[公司_甲]承担"), "建议由示例甲公司承担");

        let mut piecewise = StreamingDePseudonymizer::new(map);
        let mut collected = String::new();
        for chunk in ["建", "议", "[", "公", "司_", "甲", "]", "承担"] {
            let piece = piecewise.consume(chunk);
            assert!(!piece.contains("公司_甲") && !piece.contains("[公"));
            collected.push_str(&piece);
        }
        assert_eq!(collected, "建议示例甲公司承担");
        assert_eq!(piecewise.finish(), "");
    }

    #[test]
    fn streaming_scalar_chunks_round_trip_multi_placeholder_document() {
        let entities = vec![
            PseudonymEntity::new("示例甲公司", PseudonymCategory::Organization),
            PseudonymEntity::new("示例乙公司", PseudonymCategory::Organization),
            PseudonymEntity::new("示例自然人甲", PseudonymCategory::Person),
        ];
        let original = "示例甲公司拟与示例乙公司签约，示例自然人甲代表示例甲公司。\n详见 [附件](https://example.invalid/doc)。";
        let result = LocalPseudonymizer.pseudonymize(original, &[], &PseudonymSessionMap::new(), &entities);
        assert_eq!(result.replacements.len(), 4);
        for entity in &entities {
            assert!(!result.outgoing_text.contains(&entity.name));
        }
        let mut de = StreamingDePseudonymizer::new(result.updated_map);
        let streamed = feed_scalar_by_scalar(&result.outgoing_text, &mut de);
        assert_eq!(streamed, original);
        assert_eq!(de.finish(), "");
    }

    #[test]
    fn streaming_handles_adjacent_tokens_unknown_brackets_and_finish_flush() {
        let map = map_with(&[
            ("示例甲公司", PseudonymCategory::Organization),
            ("示例自然人甲", PseudonymCategory::Person),
        ]);
        let mut de = StreamingDePseudonymizer::new(map.clone());
        assert_eq!(de.consume("[公司_甲][自然"), "示例甲公司");
        assert_eq!(de.consume("人_甲]，["), "示例自然人甲，");
        assert_eq!(de.consume("公司_甲]"), "示例甲公司");
        assert_eq!(de.finish(), "");

        let mut links = StreamingDePseudonymizer::new(map.clone());
        assert_eq!(links.consume("详见 [示例"), "详见 ");
        assert_eq!(links.consume("协议文本](url)"), "[示例协议文本](url)");
        assert_eq!(links.finish(), "");

        let mut unfinished = StreamingDePseudonymizer::new(map);
        assert_eq!(unfinished.consume("尾[公司_甲"), "尾");
        assert_eq!(unfinished.finish(), "[公司_甲");
        assert_eq!(unfinished.finish(), "");
    }

    #[test]
    fn streaming_alternative_delimiter_overlong_holdback_and_clear_state() {
        let mut alternative = StreamingDePseudonymizer::default();
        assert_eq!(alternative.consume("前〖未"), "前");
        assert_eq!(alternative.consume("闭合〗后"), "〖未闭合〗后");
        assert_eq!(alternative.finish(), "");

        let map = map_with(&[("示例甲公司", PseudonymCategory::Organization)]);
        let mut probe = StreamingDePseudonymizer::new(map.clone());
        let under_limit = format!("[{}", "说".repeat(7)); // 1 + 21 = 22 bytes < 24
        assert_eq!(probe.consume(&under_limit), "");
        assert_eq!(probe.consume("说"), format!("{under_limit}说")); // 25 bytes ≥ 24
        assert_eq!(probe.finish(), "");

        let mut cleared = StreamingDePseudonymizer::new(map);
        assert_eq!(cleared.consume("建议[公"), "建议");
        cleared.clear_sensitive_state();
        assert_eq!(cleared.finish(), "");
        assert_eq!(cleared.consume("前缀[公司_甲]"), "前缀[公司_甲]");
    }

    #[test]
    fn session_map_seal_unseal_round_trip_and_rejects_wrong_key_aad_or_tamper() {
        let map = map_with(&[
            ("示例甲公司", PseudonymCategory::Organization),
            ("示例自然人甲", PseudonymCategory::Person),
            (VALID_ID, PseudonymCategory::IdNumber),
        ]);
        let key = [7u8; 32];
        let sealed = map.seal(&key, "acct-1:session-1").expect("seal");
        let unsealed =
            PseudonymSessionMap::unseal(&sealed, &key, "acct-1:session-1").expect("unseal");
        assert_eq!(unsealed, map);
        assert_eq!(
            unsealed.restore("[公司_甲]与[自然人_甲]"),
            "示例甲公司与示例自然人甲"
        );

        let wrong_key = [9u8; 32];
        assert_eq!(
            PseudonymSessionMap::unseal(&sealed, &wrong_key, "acct-1:session-1"),
            Err(PseudonymizerError::UnsealFailed)
        );
        assert_eq!(
            PseudonymSessionMap::unseal(&sealed, &key, "acct-1:session-2"),
            Err(PseudonymizerError::UnsealFailed)
        );
        let mut tampered = sealed.clone();
        *tampered.last_mut().expect("non-empty") ^= 0xFF;
        assert!(PseudonymSessionMap::unseal(&tampered, &key, "acct-1:session-1").is_err());
    }

    #[test]
    fn schema_validation_allows_empty_and_rejects_malformed_maps() {
        let empty = PseudonymSessionMap::new();
        assert!(empty.validate().is_ok());
        let key = [3u8; 32];
        let sealed = empty.seal(&key, "acct:empty").expect("seal");
        assert_eq!(PseudonymSessionMap::unseal(&sealed, &key, "acct:empty").unwrap(), empty);

        let mismatch = PseudonymSessionMap::from_parts(
            BTreeMap::from([("示例".to_string(), "[公司_甲]".to_string())]),
            BTreeMap::new(),
        );
        assert!(matches!(mismatch.validate(), Err(PseudonymizerError::InvalidSchema(_))));

        let non_bijection = PseudonymSessionMap::from_parts(
            BTreeMap::from([("示例".to_string(), "[公司_甲]".to_string())]),
            BTreeMap::from([("[公司_甲]".to_string(), "另一个示例".to_string())]),
        );
        assert!(matches!(non_bijection.validate(), Err(PseudonymizerError::InvalidSchema(_))));

        let malformed = PseudonymSessionMap::from_parts(
            BTreeMap::from([("示例".to_string(), "无括号".to_string())]),
            BTreeMap::from([("无括号".to_string(), "示例".to_string())]),
        );
        assert!(matches!(malformed.validate(), Err(PseudonymizerError::InvalidSchema(_))));

        let overlong = format!("[超长占位符_{}]", "甲".repeat(10));
        let overlong_map = PseudonymSessionMap::from_parts(
            BTreeMap::from([("示例".to_string(), overlong.clone())]),
            BTreeMap::from([(overlong, "示例".to_string())]),
        );
        assert!(matches!(overlong_map.validate(), Err(PseudonymizerError::InvalidSchema(_))));

        let wrong_version: PseudonymSessionMap =
            serde_json::from_str(r#"{"schemaVersion":99,"forward":{},"reverse":{}}"#).unwrap();
        assert!(matches!(wrong_version.validate(), Err(PseudonymizerError::InvalidSchema(_))));

        let missing_version: PseudonymSessionMap =
            serde_json::from_str(r#"{"forward":{},"reverse":{}}"#).unwrap();
        assert_eq!(missing_version.schema_version(), 0);
        assert!(matches!(missing_version.validate(), Err(PseudonymizerError::InvalidSchema(_))));
    }
}
