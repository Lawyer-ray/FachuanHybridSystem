//! 拼音首字母 / 全拼检索引擎（对齐 Apple `FachuanKit/PinyinMatcher.swift`）。
//!
//! 档位与打分语义与 Apple 版一致：`exact`(0) > `prefix`(1) > `initials`(2) >
//! `substring`(3) > `subsequence`(4)，打包分 `(score << 3) | (4 - tier)`，同分按索引原序稳定排列；
//! 次级字段（关键词 / 副标题）按 80% 权重计分，中文查询走原文子串匹配。
//!
//! **与 Apple 的唯一实现差异（诚实声明）**：macOS 用 `CFStringTransform` 把任意汉字转成
//! 拉丁串，Linux 没有该 API，因此这里改为**内嵌的常用汉字→拼音表**（法律/日常/高频姓氏字符，
//! 见 `HAN_PINYIN_TABLE`），并保留 Apple 的多音字策略（词组覆写 + 单字备选读音）。
//! - 表内字符：与 Apple 行为一致（全拼、首字母、子序列均可命中）。
//! - 表外生僻字：静默丢弃该字符的音节（其余字符照常成串），不会报错也不会误匹配。
//! - `ü` 音（律 / 履 / 女）在主表中写作 `lv`；Apple 的 `CFStringTransform` + 去组合符得到 `lu`。
//! - 未移植 Apple 的 128 位 bigram Bloom 预筛与 Top-K 插入优化（纯性能手段，不影响命中集合）。
//! 单测只断言表内字符。

use std::collections::{HashMap, HashSet};
use std::sync::OnceLock;

/// 查询长度上限（按字符截断）：超长粘贴直接截断，避免匹配退化为无界扫描。
pub const MAX_QUERY_LENGTH: usize = 64;
/// 默认返回条数（对齐 Apple `search(_:limit:)` 的默认 `limit`）。
pub const DEFAULT_LIMIT: usize = 12;
/// 关键词 / 副标题权重 80%：次级最高 900 × 80% = 720；标题已有 > 720 的连续/前缀匹配时跳过次级。
const SECONDARY_WEIGHT: i64 = 80;
const SKIP_SECONDARY_THRESHOLD: i64 = 720;
/// `subsequence` 的 rawValue，用于把打包分还原成档位。
const TIER_MAX_RAW: i64 = 4;
const MAX_VARIANTS: usize = 6;

// MARK: - 公共模型

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PinyinMatchCandidate {
    pub id: String,
    pub title: String,
    pub subtitle: String,
    pub keywords: Vec<String>,
}

impl PinyinMatchCandidate {
    pub fn new(id: &str, title: &str) -> Self {
        Self {
            id: id.to_string(),
            title: title.to_string(),
            subtitle: String::new(),
            keywords: Vec::new(),
        }
    }

    pub fn with_subtitle(mut self, subtitle: &str) -> Self {
        self.subtitle = subtitle.to_string();
        self
    }

    pub fn with_keywords(mut self, keywords: &[&str]) -> Self {
        self.keywords = keywords.iter().map(|k| k.to_string()).collect();
        self
    }
}

/// 匹配档位（rawValue 越小越强；同分时强档位靠前）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum PinyinMatchTier {
    Exact = 0,
    Prefix = 1,
    Initials = 2,
    Substring = 3,
    Subsequence = 4,
}

impl PinyinMatchTier {
    pub fn raw_value(&self) -> i64 {
        *self as i64
    }

    fn from_raw(raw: i64) -> PinyinMatchTier {
        match raw {
            0 => PinyinMatchTier::Exact,
            1 => PinyinMatchTier::Prefix,
            2 => PinyinMatchTier::Initials,
            3 => PinyinMatchTier::Substring,
            _ => PinyinMatchTier::Subsequence,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PinyinMatchResult {
    pub candidate: PinyinMatchCandidate,
    pub score: i64,
    pub tier: PinyinMatchTier,
}

impl PinyinMatchResult {
    pub fn id(&self) -> &str {
        &self.candidate.id
    }
}

// MARK: - 内嵌字表

/// 常用汉字 → 拼音（全拼，`ü` 写作 `v`）。按「字 + 拼音」用空白分隔。
/// 覆盖法律/会话/日常高频字与高频姓氏；表外生僻字按模块文档的回落规则处理。
const HAN_PINYIN_TABLE: &str = "
案an 件jian 合he 同tong 证zheng 据ju 期qi 限xian 立li 通tong 知zhi 书shu 起qi 诉su 判pan 决jue
裁cai 定ding 调diao 解jie 庭ting 审shen 律lv 师shi 委wei 托tuo 代dai 理li 法fa 院yuan 客ke 户hu
材cai 料liao 文wen 档dang 撰zhuan 写xie 检jian 索suo 会hui 话hua 新xin 建jian 任ren 务wu 中zhong
心xin 设she 置zhi 搜sou 号hao 金jin 额e 违wei 约yue 赔pei 偿chang 借jie 款kuan 担dan 保bao 抵di
押ya 股gu 权quan 转zhuan 让rang 识shi 产chan 侵qin 劳lao 动dong 仲zhong 税shui 刑xing 事shi 民min
行xing 政zheng 复fu 议yi 强qiang 制zhi 执zhi 破po 清qing 算suan 债zhai 东dong 公gong 司si 并bing
购gou 尽jin 职zhi 查cha 取qu 全quan 协xie 条tiao 满man 除chu 变bian 更geng 终zhong 止zhi 生sheng
效xiao 履lv 提ti 醒xing 采cai 短duan 信xin 工gong 作zuo 台tai 页ye 签qian 跳tiao 模mo 型xing 思si
考kao 技ji 能neng 卷juan 当dang 前qian 活huo 跃yue 切qie 换huan 直zhi 开kai 夹jia 项xiang 目mu 子zi
记ji 录lu 添tian 加jia 删shan 改gai 存cun 导dao 出chu 上shang 下xia 一yi 二er 三san 四si 五wu
六liu 七qi 八ba 九jiu 十shi 百bai 千qian 万wan 亿yi 显xian 示shi 交jiao 确que 认ren 消xiao 关guan
闭bi 打da 印yin 享xiang 粘zhan 贴tie 拖tuo 滚gun 载zai 完wan 成cheng 失shi 败bai 试shi 断duan
庆qing 重zhong 申shen 整zheng 婚hun 启qi 组zu 构gou 修xiu 来lai 做zuo 银yin 业ye 分fen 支zhi
总zong 内nei 外wai 家jia 规gui 排pai 城cheng 春chun 度du 征zheng 董dong 市shi 门men 节jie 停ting
岗gang 归gui 返fan 退tui 朝chao 迟chi 孙sun 长chang 张zhang 王wang 李li 赵zhao 刘liu 陈chen 杨yang
黄huang 周zhou 吴wu 徐xu 胡hu 朱zhu 高gao 林lin 何he 郭guo 马ma 罗luo 曾zeng 单dan 区qu 仇chou
朴pu 乐le 厦sha 翟zhai 尉wei 召zhao 折zhe 柏bai 薄bao 茜qian 秘mi 盖gai 缪miao 车che 员yuan 还hai
叠die 阳yang
";

/// 词组覆写：`词 音节 音节;...`；只作为变体追加，不覆盖默认读音，两种读法都可命中。
/// 与 Apple `PinyinLexicon.phraseTable` 同一份高频姓氏 / 法律与日常词组。
const PHRASE_TABLE: &str = "重庆 chong qing;重新 chong xin;重审 chong shen;重申 chong shen;重整 chong zheng;重婚 chong hun;重启 chong qi;重建 chong jian;重组 chong zu;重构 chong gou;重修 chong xiu;重来 chong lai;重做 chong zuo;重叠 chong die;银行 yin hang;行长 hang zhang;行业 hang ye;分行 fen hang;支行 zhi hang;总行 zong hang;同行 tong hang;内行 nei hang;外行 wai hang;行家 hang jia;行号 hang hao;行规 hang gui;排行 pai hang;长城 chang cheng;长春 chang chun;长期 chang qi;长度 chang du;长征 chang zheng;董事长 dong shi zhang;院长 yuan zhang;庭长 ting zhang;市长 shi zhang;成长 cheng zhang;厦门 xia men;调解 tiao jie;调整 tiao zheng;调节 tiao jie;协调 xie tiao;调停 tiao ting;调岗 tiao gang;调查 diao cha;调取 diao qu;还款 huan kuan;归还 gui huan;偿还 chang huan;返还 fan huan;退还 tui huan;朝阳 chao yang;尉迟 yu chi;长孙 zhang sun";

/// 单字备选读音：常见姓氏（曾 / 单 / 解 / 查 / 区 / 仇 / 朴 / 乐…）与法律高频多音字。
const ALTERNATE_TABLE: &str = "重chong 行hang 长zhang 曾ceng 单shan 解xie 查zha 区ou 仇qiu 朴piao 乐yue 厦xia 调tiao 还huan 翟di 尉yu 召shao 折she 柏bo 薄bo 茜xi 秘bi 盖ge 缪miu 车ju 员yun";

fn is_han(character: char) -> bool {
    let code = character as u32;
    (0x3400..=0x4DBF).contains(&code)
        || (0x4E00..=0x9FFF).contains(&code)
        || (0xF900..=0xFAFF).contains(&code)
}

fn syllable_for(character: char) -> Option<&'static str> {
    static TABLE: OnceLock<HashMap<char, &'static str>> = OnceLock::new();
    let table = TABLE.get_or_init(|| {
        let mut map: HashMap<char, &'static str> = HashMap::new();
        for entry in HAN_PINYIN_TABLE.split_whitespace() {
            let Some(han) = entry.chars().next() else { continue };
            let pinyin = &entry[han.len_utf8()..];
            if pinyin.is_empty() {
                continue;
            }
            map.insert(han, pinyin);
        }
        map
    });
    table.get(&character).copied()
}

fn alternate_readings() -> &'static HashMap<char, Vec<&'static str>> {
    static TABLE: OnceLock<HashMap<char, Vec<&'static str>>> = OnceLock::new();
    TABLE.get_or_init(|| {
        let mut map: HashMap<char, Vec<&'static str>> = HashMap::new();
        for entry in ALTERNATE_TABLE.split_whitespace() {
            let Some(han) = entry.chars().next() else { continue };
            let reading = &entry[han.len_utf8()..];
            if reading.is_empty() {
                continue;
            }
            map.entry(han).or_default().push(reading);
        }
        map
    })
}

struct PhraseRule {
    phrase: &'static str,
    syllables: Vec<&'static str>,
}

/// 按首字分桶并按词组长度降序：每字只查同首字规则，避免 O(字数 × 全表)。
fn phrase_rules() -> &'static HashMap<char, Vec<PhraseRule>> {
    static TABLE: OnceLock<HashMap<char, Vec<PhraseRule>>> = OnceLock::new();
    TABLE.get_or_init(|| {
        let mut map: HashMap<char, Vec<PhraseRule>> = HashMap::new();
        for entry in PHRASE_TABLE.split(';') {
            let mut parts = entry.split_whitespace();
            let Some(phrase) = parts.next() else {
                continue;
            };
            let Some(first) = phrase.chars().next() else {
                continue;
            };
            let syllables: Vec<&'static str> = parts.collect();
            if syllables.is_empty() {
                continue;
            }
            map.entry(first).or_default().push(PhraseRule { phrase, syllables });
        }
        for rules in map.values_mut() {
            rules.sort_by(|lhs, rhs| rhs.phrase.chars().count().cmp(&lhs.phrase.chars().count()));
        }
        map
    })
}

// MARK: - 文本形式（全拼 / 首字母变体）

#[derive(Debug, Clone)]
struct Segment {
    character: Option<char>,
    full: String,
    initial: String,
    alternates: Vec<String>,
}

#[derive(Debug, Clone)]
struct PinyinVariant {
    full: Vec<u8>,
    initials: Vec<u8>,
    full_mask: u64,
    initials_mask: u64,
}

impl PinyinVariant {
    fn new(full: &[u8], initials: &[u8]) -> Self {
        Self {
            full: full.to_vec(),
            initials: initials.to_vec(),
            full_mask: symbol_mask(full),
            initials_mask: symbol_mask(initials),
        }
    }
}

fn segments_for(text: &str, use_phrase_overrides: bool) -> Vec<Segment> {
    let characters: Vec<char> = text.chars().collect();
    let mut result: Vec<Segment> = Vec::new();
    let mut latin_run = String::new();
    let mut cursor = 0usize;

    macro_rules! flush_latin_run {
        () => {
            if !latin_run.is_empty() {
                let lower = latin_run.to_lowercase();
                let initial = lower.chars().next().map(|c| c.to_string()).unwrap_or_default();
                result.push(Segment {
                    character: None,
                    full: lower,
                    initial,
                    alternates: Vec::new(),
                });
                latin_run.clear();
            }
        };
    }

    while cursor < characters.len() {
        let character = characters[cursor];
        if use_phrase_overrides {
            if let Some(rules) = phrase_rules().get(&character) {
                let matched = rules
                    .iter()
                    .find(|rule| matches_phrase(rule.phrase, &characters, cursor));
                if let Some(rule) = matched {
                    flush_latin_run!();
                    for syllable in &rule.syllables {
                        let initial = syllable.chars().next().map(|c| c.to_string()).unwrap_or_default();
                        result.push(Segment {
                            character: None,
                            full: syllable.to_string(),
                            initial,
                            alternates: Vec::new(),
                        });
                    }
                    cursor += rule.phrase.chars().count();
                    continue;
                }
            }
        }
        if is_han(character) {
            flush_latin_run!();
            if let Some(syllable) = syllable_for(character) {
                let initial = syllable.chars().next().map(|c| c.to_string()).unwrap_or_default();
                let alternates = if use_phrase_overrides {
                    Vec::new()
                } else {
                    alternate_readings()
                        .get(&character)
                        .map(|alts| alts.iter().map(|a| a.to_string()).collect())
                        .unwrap_or_default()
                };
                result.push(Segment {
                    character: Some(character),
                    full: syllable.to_string(),
                    initial,
                    alternates,
                });
            }
            // 表外生僻字：丢弃该字符的音节（其余字符照常成串）。
        } else if character.is_ascii_alphanumeric() {
            latin_run.push(character);
        } else {
            flush_latin_run!();
        }
        cursor += 1;
    }
    flush_latin_run!();
    result
}

fn matches_phrase(phrase: &str, characters: &[char], at: usize) -> bool {
    let phrase_chars: Vec<char> = phrase.chars().collect();
    if at + phrase_chars.len() > characters.len() {
        return false;
    }
    phrase_chars
        .iter()
        .enumerate()
        .all(|(offset, c)| characters[at + offset] == *c)
}

fn push_variant(
    segments: &[Segment],
    variants: &mut Vec<(String, String)>,
    seen: &mut HashSet<String>,
) {
    if variants.len() >= MAX_VARIANTS {
        return;
    }
    let mut full = String::new();
    let mut initials = String::new();
    for segment in segments {
        full.push_str(&segment.full);
        initials.push_str(&segment.initial);
    }
    if full.is_empty() || !seen.insert(full.clone()) {
        return;
    }
    variants.push((full, initials));
}

fn build_variants(text: &str) -> Vec<PinyinVariant> {
    let base = segments_for(text, false);
    let mut variants: Vec<(String, String)> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    push_variant(&base, &mut variants, &mut seen);

    // 单字备选读音：每个多音字只替换自身（不做笛卡尔积，避免长标题组合爆炸）。
    for (index, segment) in base.iter().enumerate() {
        if segment.character.is_none() || segment.alternates.is_empty() {
            continue;
        }
        for alternate in &segment.alternates {
            if variants.len() >= MAX_VARIANTS {
                break;
            }
            let mut mutated = base.clone();
            mutated[index].full = alternate.clone();
            mutated[index].initial = alternate.chars().next().map(|c| c.to_string()).unwrap_or_default();
            push_variant(&mutated, &mut variants, &mut seen);
        }
    }
    push_variant(&segments_for(text, true), &mut variants, &mut seen);
    variants
        .into_iter()
        .map(|(full, initials)| PinyinVariant::new(full.as_bytes(), initials.as_bytes()))
        .collect()
}

// MARK: - 索引与查询

struct PinyinIndexEntry {
    order: usize,
    candidate: PinyinMatchCandidate,
    /// 标题小写原文（中文查询直接匹配）。
    title_text: String,
    /// 关键词 + 副标题的小写原文。
    secondary_texts: Vec<String>,
    title_variants: Vec<PinyinVariant>,
    /// 关键词 + 副标题的全部 full/initials 变体，段间用 0x00 分隔。
    secondary_blob: Vec<u8>,
    blob_mask: u64,
}

struct QueryToken {
    text: String,
    bytes: Vec<u8>,
    mask: u64,
    is_ascii_path: bool,
}

pub struct PinyinMatcher {
    entries: Vec<PinyinIndexEntry>,
}

impl PinyinMatcher {
    pub fn new(index: &[PinyinMatchCandidate]) -> Self {
        let mut entries: Vec<PinyinIndexEntry> = Vec::with_capacity(index.len());
        for candidate in index {
            let title_trimmed = candidate.title.trim();
            if title_trimmed.is_empty() {
                continue;
            }
            let title_variants = build_variants(title_trimmed);
            if title_variants.is_empty() {
                continue;
            }
            let mut secondary_texts: Vec<String> = Vec::new();
            let mut blob: Vec<u8> = Vec::new();
            for keyword in &candidate.keywords {
                append_secondary(keyword, &mut secondary_texts, &mut blob);
            }
            append_secondary(&candidate.subtitle, &mut secondary_texts, &mut blob);
            let blob_mask = symbol_mask(&blob);
            entries.push(PinyinIndexEntry {
                order: entries.len(),
                candidate: candidate.clone(),
                title_text: title_trimmed.to_lowercase(),
                secondary_texts,
                title_variants,
                secondary_blob: blob,
                blob_mask,
            });
        }
        Self { entries }
    }

    /// 搜索候选；空 query 返回空，`limit == 0` 返回空；同分按索引原序稳定排列。
    pub fn search(&self, query: &str, limit: usize) -> Vec<PinyinMatchResult> {
        if limit == 0 {
            return Vec::new();
        }
        let normalized = normalized_query(query);
        if normalized.is_empty() {
            return Vec::new();
        }
        let tokens: Vec<QueryToken> = normalized
            .split_whitespace()
            .map(prepared_token)
            .filter(|token| !token.bytes.is_empty())
            .collect();
        if tokens.is_empty() {
            return Vec::new();
        }
        let mut ranked: Vec<(i64, usize)> = Vec::new();
        for entry in &self.entries {
            let Some(packed) = score(entry, &tokens) else {
                continue;
            };
            ranked.push((packed, entry.order));
        }
        ranked.sort_by(|lhs, rhs| {
            if lhs.0 != rhs.0 {
                rhs.0.cmp(&lhs.0)
            } else {
                lhs.1.cmp(&rhs.1)
            }
        });
        ranked
            .into_iter()
            .take(limit)
            .map(|(packed, order)| {
                let entry = &self.entries[order];
                let tier_raw = TIER_MAX_RAW - (packed & 7);
                PinyinMatchResult {
                    candidate: entry.candidate.clone(),
                    score: packed >> 3,
                    tier: PinyinMatchTier::from_raw(tier_raw),
                }
            })
            .collect()
    }

    /// 用默认条数（`DEFAULT_LIMIT`）搜索。
    pub fn search_default(&self, query: &str) -> Vec<PinyinMatchResult> {
        self.search(query, DEFAULT_LIMIT)
    }
}

fn append_secondary(source: &str, texts: &mut Vec<String>, blob: &mut Vec<u8>) {
    let trimmed = source.trim();
    if trimmed.is_empty() {
        return;
    }
    texts.push(trimmed.to_lowercase());
    for variant in build_variants(trimmed) {
        blob.extend_from_slice(&variant.full);
        blob.push(0);
        blob.extend_from_slice(&variant.initials);
        blob.push(0);
    }
}

fn normalized_query(query: &str) -> String {
    let trimmed = query.trim().to_lowercase();
    if trimmed.is_empty() {
        return String::new();
    }
    if trimmed.chars().count() <= MAX_QUERY_LENGTH { trimmed } else { trimmed.chars().take(MAX_QUERY_LENGTH).collect() }
}

fn prepared_token(raw: &str) -> QueryToken {
    let lower = raw.to_lowercase();
    let is_ascii_path = !lower.is_empty()
        && lower.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit());
    let bytes = lower.as_bytes().to_vec();
    let mask = symbol_mask(&bytes);
    QueryToken { text: lower, bytes, mask, is_ascii_path }
}

/// 36 位字符掩码：a-z → 0...25，0-9 → 26...35（仅 ASCII）。
fn symbol_mask(bytes: &[u8]) -> u64 {
    let mut mask: u64 = 0;
    for &byte in bytes {
        if (97..=122).contains(&byte) {
            mask |= 1u64 << (byte - 97);
        } else if (48..=57).contains(&byte) {
            mask |= 1u64 << (26 + byte - 48);
        }
    }
    mask
}

// MARK: - 打分

/// 打包格式：`(score << 3) | (4 - tier.rawValue)`；更大者更优（同分时强档位低 3 位更大）。
fn score(entry: &PinyinIndexEntry, tokens: &[QueryToken]) -> Option<i64> {
    let mut total_score = 0i64;
    let mut worst_tier_raw = 0i64;
    for token in tokens {
        let packed = best_match(token, entry);
        if packed <= 0 {
            return None;
        }
        total_score += packed >> 3;
        let tier_raw = TIER_MAX_RAW - (packed & 7);
        if tier_raw > worst_tier_raw {
            worst_tier_raw = tier_raw;
        }
    }
    let average = total_score / tokens.len() as i64;
    Some((average << 3) | (TIER_MAX_RAW - worst_tier_raw))
}

fn best_match(token: &QueryToken, entry: &PinyinIndexEntry) -> i64 {
    if token.is_ascii_path {
        let mut best = match_title_variants(token, &entry.title_variants);
        if (best >> 3) <= SKIP_SECONDARY_THRESHOLD
            && !entry.secondary_blob.is_empty()
            && (entry.blob_mask & token.mask) == token.mask
        {
            let secondary = apply_weight(
                match_secondary_blob(&token.bytes, &entry.secondary_blob),
                SECONDARY_WEIGHT,
            );
            if secondary > best {
                best = secondary;
            }
        }
        return best;
    }
    let mut best = match_text(&token.text, &entry.title_text);
    if (best >> 3) <= SKIP_SECONDARY_THRESHOLD {
        for text in &entry.secondary_texts {
            let secondary = apply_weight(match_text(&token.text, text), SECONDARY_WEIGHT);
            if secondary > best {
                best = secondary;
            }
        }
    }
    best
}

fn apply_weight(packed: i64, weight: i64) -> i64 {
    if packed <= 0 {
        return 0;
    }
    let scaled = ((packed >> 3) * weight / 100).max(1);
    (scaled << 3) | (packed & 7)
}

fn match_title_variants(token: &QueryToken, variants: &[PinyinVariant]) -> i64 {
    let mut best = 0i64;
    for variant in variants {
        let mut variant_best = 0i64;
        if (variant.initials_mask & token.mask) == token.mask {
            variant_best = match_variant(&token.bytes, &variant.initials, true, false);
        }
        if (variant.full_mask & token.mask) == token.mask {
            // 首字母已拿到 > 760（前缀/靠前首字母）：全拼只有 exact/prefix 能反超，跳过长串扫描。
            let packed = match_variant(
                &token.bytes,
                &variant.full,
                false,
                (variant_best >> 3) > 760,
            );
            if packed > variant_best {
                variant_best = packed;
            }
        }
        if variant_best > best {
            best = variant_best;
        }
    }
    best
}

fn match_variant(token: &[u8], haystack: &[u8], is_initials: bool, prefix_only: bool) -> i64 {
    let needle_count = token.len();
    let haystack_count = haystack.len();
    if needle_count == 0 || needle_count > haystack_count {
        return 0;
    }
    if haystack_count == needle_count {
        return if haystack == token {
            ((if is_initials { 980 } else { 1000 }) << 3) | 4
        } else {
            0
        };
    }
    if haystack.starts_with(token) {
        let diff = (haystack_count - needle_count).min(60) as i64;
        return ((900 - diff) << 3) | 3;
    }
    if prefix_only {
        return 0;
    }
    if let Some(index) = first_index_bytes(token, haystack) {
        if is_initials {
            let penalty = (index as i64 * 4).min(120);
            return ((820 - penalty) << 3) | 2;
        }
        let penalty = (index as i64 * 3).min(100);
        return ((760 - penalty) << 3) | 1;
    }
    match subsequence_score_bytes(token, haystack, is_initials) {
        Some(score) => score << 3,
        None => 0,
    }
}

/// 次级字段（关键词 / 副标题）只做连续匹配（标题负责子序列）；blob 用 0x00 分隔变体。
fn match_secondary_blob(token: &[u8], blob: &[u8]) -> i64 {
    if token.is_empty() || token.len() > blob.len() {
        return 0;
    }
    let Some(index) = first_index_bytes(token, blob) else {
        return 0;
    };
    if index == 0 {
        return (900 << 3) | 3;
    }
    let penalty = (index as i64 * 3).min(100);
    ((760 - penalty) << 3) | 1
}

fn match_text(token: &str, text: &str) -> i64 {
    if token.is_empty() {
        return 0;
    }
    if text == token {
        return (1000 << 3) | 4;
    }
    if text.starts_with(token) {
        let diff = (text.chars().count() - token.chars().count()).min(60) as i64;
        return ((900 - diff) << 3) | 3;
    }
    if let Some(byte_index) = text.find(token) {
        let penalty = (text[..byte_index].chars().count() as i64 * 3).min(100);
        return ((780 - penalty) << 3) | 1;
    }
    0
}

fn first_index_bytes(needle: &[u8], haystack: &[u8]) -> Option<usize> {
    let needle_count = needle.len();
    let haystack_count = haystack.len();
    if needle_count == 0 || needle_count > haystack_count {
        return None;
    }
    let last = haystack_count - needle_count;
    let first_byte = needle[0];
    let mut index = 0usize;
    while index <= last {
        if haystack[index] == first_byte {
            let mut offset = 1usize;
            while offset < needle_count && haystack[index + offset] == needle[offset] {
                offset += 1;
            }
            if offset == needle_count {
                return Some(index);
            }
        }
        index += 1;
    }
    None
}

fn subsequence_score_bytes(needle: &[u8], haystack: &[u8], is_initials: bool) -> Option<i64> {
    let needle_count = needle.len();
    let haystack_count = haystack.len();
    if needle_count == 0 || needle_count > haystack_count {
        return None;
    }
    let mut matched = 0usize;
    let mut first: i64 = -1;
    let mut last: i64 = -1;
    let mut index = 0usize;
    while index < haystack_count {
        if haystack[index] == needle[matched] {
            if first < 0 {
                first = index as i64;
            }
            last = index as i64;
            matched += 1;
            if matched == needle_count {
                break;
            }
        }
        index += 1;
    }
    if matched != needle_count {
        return None;
    }
    let gaps = (last - first + 1) - needle_count as i64;
    let first_penalty = (first * if is_initials { 3 } else { 2 }).min(80);
    let gap_penalty = (gaps * if is_initials { 8 } else { 6 }).min(200);
    let score = (if is_initials { 640 } else { 580 }) - first_penalty - gap_penalty;
    Some(if score > 1 { score } else { 1 })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn index() -> Vec<PinyinMatchCandidate> {
        vec![
            PinyinMatchCandidate::new("contract", "采购合同"),
            PinyinMatchCandidate::new("case", "案件材料"),
            PinyinMatchCandidate::new("chongqing", "重庆项目"),
            PinyinMatchCandidate::new("zeng", "曾案备忘"),
            PinyinMatchCandidate::new("pdf", "PDF 合同"),
            PinyinMatchCandidate::new("session", "会话列表")
                .with_subtitle("搜索动作与案件")
                .with_keywords(&["claude"]),
        ]
    }

    fn tier_of(query: &str, expect_id: &str) -> PinyinMatchTier {
        let matcher = PinyinMatcher::new(&index());
        let results = matcher.search_default(query);
        results
            .iter()
            .find(|r| r.id() == expect_id)
            .unwrap_or_else(|| panic!("query {query} 未命中 {expect_id}"))
            .tier
    }

    #[test]
    fn exact_and_prefix_tiers_on_full_pinyin() {
        let matcher = PinyinMatcher::new(&index());
        let exact = matcher.search_default("采购合同");
        assert_eq!(exact[0].id(), "contract");
        assert_eq!(exact[0].tier, PinyinMatchTier::Exact);
        assert_eq!(exact[0].score, 1000);

        let full_exact = matcher.search_default("caigouhetong");
        assert_eq!(full_exact[0].id(), "contract");
        assert_eq!(full_exact[0].tier, PinyinMatchTier::Exact);
        assert_eq!(full_exact[0].score, 1000);

        // 全拼前缀：长度差 6 字 → 900 - 6 = 894。
        let prefix = matcher.search_default("caigou");
        assert_eq!(prefix[0].id(), "contract");
        assert_eq!(prefix[0].tier, PinyinMatchTier::Prefix);
        assert_eq!(prefix[0].score, 894);
    }

    #[test]
    fn initials_exact_prefix_and_substring_ranking() {
        let matcher = PinyinMatcher::new(&index());
        let initials = matcher.search_default("cght");
        assert_eq!(initials[0].id(), "contract");
        assert_eq!(initials[0].tier, PinyinMatchTier::Exact);
        // 首字母整串相等按 980 计（低于全拼 exact 的 1000）。
        assert_eq!(initials[0].score, 980);

        // 首字母前缀 "cg"：inians 900 - (4-2) = 898。
        let initials_prefix = matcher.search_default("cg");
        assert_eq!(initials_prefix[0].id(), "contract");
        assert_eq!(initials_prefix[0].tier, PinyinMatchTier::Prefix);
        assert_eq!(initials_prefix[0].score, 898);

        // 全拼中段 "gou" 在第 3 字节起 → 760 - 9 = 751，档位 substring。
        assert_eq!(tier_of("gou", "contract"), PinyinMatchTier::Substring);
        // 首字母中段 "ht"（initials "cght" 里 index 2）→ 820 - 8 = 812，档位 initials。
        assert_eq!(tier_of("ht", "contract"), PinyinMatchTier::Initials);
    }

    #[test]
    fn subsequence_is_the_weakest_tier() {
        let matcher = PinyinMatcher::new(&index());
        // "cht" 不连续：首字母子序列 → 640 - 0 - 8 = 632。
        let results = matcher.search_default("cht");
        let hit = results.iter().find(|r| r.id() == "contract").unwrap();
        assert_eq!(hit.tier, PinyinMatchTier::Subsequence);
        assert_eq!(hit.score, 632);
        // 强档位永远排在弱档位之前。
        let ordered = matcher.search_default("cg");
        assert_eq!(ordered[0].tier, PinyinMatchTier::Prefix);
    }

    #[test]
    fn alternate_readings_and_phrase_overrides_both_match() {
        let matcher = PinyinMatcher::new(&index());
        // 重庆：base 读音 zhongqing，备选/词组覆写读音 chongqing，两条都可命中。
        assert_eq!(matcher.search_default("zhongqing")[0].id(), "chongqing");
        assert_eq!(matcher.search_default("chongqing")[0].id(), "chongqing");
        assert_eq!(matcher.search_default("cq")[0].id(), "chongqing");
        assert_eq!(matcher.search_default("zq")[0].id(), "chongqing");

        // 曾：主读音 zeng，备选姓氏读音 ceng。
        assert_eq!(matcher.search_default("zengan")[0].id(), "zeng");
        assert_eq!(matcher.search_default("cengan")[0].id(), "zeng");
        assert_eq!(matcher.search_default("ca")[0].id(), "zeng");
    }

    #[test]
    fn latin_runs_join_han_syllables() {
        let matcher = PinyinMatcher::new(&index());
        let results = matcher.search_default("pdf");
        assert_eq!(results[0].id(), "pdf");
        // "pdf 合同" → full "pdfhetong"、initials "ph"。
        assert_eq!(matcher.search_default("pdfhetong")[0].id(), "pdf");
        assert_eq!(matcher.search_default("ph")[0].id(), "pdf");
        // 全拼 "hetong" 前缀命中 "pdfhetong" 的 Han 段（index 3 → substring）。
        assert_eq!(tier_of("hetong", "pdf"), PinyinMatchTier::Substring);
    }

    #[test]
    fn secondary_fields_are_weighted_at_eighty_percent() {
        let matcher = PinyinMatcher::new(&index());
        // 关键词 "claude"：标题里没有，只能命中级次字段 → 900 * 80% = 720。
        let results = matcher.search_default("claude");
        let hit = results.iter().find(|r| r.id() == "session").unwrap();
        assert_eq!(hit.score, 720);
        assert_eq!(hit.tier, PinyinMatchTier::Prefix);

        // 中文查询走次级原文子串匹配（"案件" 在副标题里）。
        let cn = matcher.search_default("案件");
        assert!(cn.iter().any(|r| r.id() == "session"));
        // 标题自身的更高分命中仍排在前面。
        assert_eq!(cn[0].id(), "case");
    }

    #[test]
    fn empty_query_zero_limit_and_unknown_characters() {
        let matcher = PinyinMatcher::new(&index());
        assert!(matcher.search_default("   ").is_empty());
        assert!(matcher.search("采购合同", 0).is_empty());
        assert!(matcher.search("不存在的词", 12).is_empty());

        // limit 截断。
        let all = matcher.search_default("ht");
        assert!(matcher.search("ht", 1).len() <= 1);
        assert!(all.len() <= DEFAULT_LIMIT);

        // 表外生僻字（龘）丢弃音节，其余字符照常成串。
        let rare = vec![PinyinMatchCandidate::new("rare", "龘合同")];
        let rare_matcher = PinyinMatcher::new(&rare);
        let hit = rare_matcher.search_default("hetong");
        assert_eq!(hit[0].id(), "rare");
        assert_eq!(hit[0].tier, PinyinMatchTier::Exact);
    }

    #[test]
    fn equal_scores_keep_index_order_and_empty_titles_are_skipped() {
        let candidates = vec![
            PinyinMatchCandidate::new("first", "合同"),
            PinyinMatchCandidate::new("second", "合同"),
            PinyinMatchCandidate::new("blank", "   "),
        ];
        let matcher = PinyinMatcher::new(&candidates);
        let results = matcher.search_default("合同");
        assert_eq!(results.len(), 2);
        assert_eq!(results[0].id(), "first");
        assert_eq!(results[1].id(), "second");
        assert_eq!(results[0].score, results[1].score);

        // 多词查询：每个词都必须命中，分数取平均。
        let multi = matcher.search_default("合同 同");
        assert_eq!(multi.len(), 2);
        assert!(multi[0].score <= 1000);
    }
}
