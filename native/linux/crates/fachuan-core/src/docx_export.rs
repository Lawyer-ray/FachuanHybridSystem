//! Zero-dependency standard Word track-changes (红线条) `.docx` exporter.
//!
//! Port of the pure parts of Apple's `DocxTrackChangesExporter.swift`: takes an
//! original `.docx` archive (or the built-in legal document template), matches
//! proposal paragraphs and writes `<w:del>` (`<w:delText>`) + `<w:ins>`, plus
//! `word/comments.xml` (with content-type and relationship registration) when a
//! `reason` is present, then repackages a STORE ZIP.
//!
//! Honest gap: without new crates there is no DEFLATE decoder on Linux. Reading a
//! base `.docx` handles STORE entries only; a deflated entry (ZIP method 8) is
//! rejected with [`DocxTrackChangesExporterError::UnsupportedCompressionMethod`]
//! instead of being silently corrupted. Documents exported by this module are
//! STORE-only, so a round trip through this exporter always works.

use std::collections::{BTreeMap, BTreeSet};

// MARK: - Revision proposals and errors

/// One change written directly into Word track changes. Empty `original` = pure
/// insertion at the end of the last paragraph; empty `replacement` = pure deletion.
/// The quoted original must fall completely inside one `<w:p>` paragraph.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DocxRevisionProposal {
    pub original: String,
    pub replacement: String,
    pub reason: String,
}

impl DocxRevisionProposal {
    pub fn new(original: &str, replacement: &str) -> Self {
        Self {
            original: original.to_string(),
            replacement: replacement.to_string(),
            reason: String::new(),
        }
    }

    pub fn with_reason(original: &str, replacement: &str, reason: &str) -> Self {
        Self {
            original: original.to_string(),
            replacement: replacement.to_string(),
            reason: reason.to_string(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DocxTrackChangesExporterError {
    InvalidArchive,
    UnsupportedCompressionMethod(u16),
    DecompressionFailed,
    MissingDocumentPart,
    MissingParagraph,
    RevisionNotLocatable(usize),
    OverlappingRevisions(usize),
}

impl std::fmt::Display for DocxTrackChangesExporterError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::InvalidArchive => f.write_str("不是有效的 .docx 压缩包"),
            Self::UnsupportedCompressionMethod(method) => {
                write!(f, "不支持的 ZIP 压缩方式（{method}）")
            }
            Self::DecompressionFailed => f.write_str("DOCX 压缩内容解压失败"),
            Self::MissingDocumentPart => f.write_str("DOCX 缺少 word/document.xml"),
            Self::MissingParagraph => f.write_str("DOCX 正文没有可用段落"),
            Self::RevisionNotLocatable(index) => {
                write!(f, "第 {} 条修订无法在原件段落中定位", index + 1)
            }
            Self::OverlappingRevisions(index) => {
                write!(f, "第 {} 条修订与已应用修订范围重叠", index + 1)
            }
        }
    }
}

impl std::error::Error for DocxTrackChangesExporterError {}

// MARK: - Exporter

pub struct DocxTrackChangesExporter;

impl DocxTrackChangesExporter {
    pub const DEFAULT_AUTHOR: &'static str = "法穿SI Copilot";
    const WORD_NS: &'static str =
        "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
    const OFFICE_REL_NS: &'static str =
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
    const PACKAGE_REL_NS: &'static str =
        "http://schemas.openxmlformats.org/package/2006/relationships";
    const CONTENT_TYPES_NS: &'static str =
        "http://schemas.openxmlformats.org/package/2006/content-types";
    const COMMENTS_CONTENT_TYPE: &'static str =
        "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml";
    const XML_HEADER: &'static str =
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n";

    /// Export tracked revisions and comments on top of `original_docx` (nil = built-in template).
    /// `date` is the ISO-8601 UTC timestamp written to `w:date` / `dcterms:*`.
    pub fn export(
        original_docx: Option<&[u8]>,
        proposals: &[DocxRevisionProposal],
        author: &str,
        date: &str,
    ) -> Result<Vec<u8>, DocxTrackChangesExporterError> {
        Self::export_package(original_docx, None, proposals, author, date)
    }

    /// Like [`Self::export`], using `template_body` as the template document body when no
    /// original `.docx` is supplied.
    pub fn export_with_body(
        original_docx: Option<&[u8]>,
        template_body: &str,
        proposals: &[DocxRevisionProposal],
        author: &str,
        date: &str,
    ) -> Result<Vec<u8>, DocxTrackChangesExporterError> {
        Self::export_package(original_docx, Some(template_body), proposals, author, date)
    }

    /// Unpack a `.docx` archive into `[name: data]` (CRC checked, STORE entries only),
    /// used for round-trip verification.
    pub fn archive_entries(
        data: &[u8],
    ) -> Result<BTreeMap<String, Vec<u8>>, DocxTrackChangesExporterError> {
        let mut result = BTreeMap::new();
        for entry in unzip_entries(data)? {
            result.insert(entry.name, entry.data);
        }
        Ok(result)
    }

    fn export_package(
        original_docx: Option<&[u8]>,
        template_body: Option<&str>,
        proposals: &[DocxRevisionProposal],
        author: &str,
        date: &str,
    ) -> Result<Vec<u8>, DocxTrackChangesExporterError> {
        let author_name = if author.trim().is_empty() {
            Self::DEFAULT_AUTHOR
        } else {
            author
        };
        let mut entries = match original_docx {
            Some(data) => unzip_entries(data)?,
            None => {
                let body = match template_body {
                    Some(body) => body.to_string(),
                    None => proposals
                        .iter()
                        .map(|proposal| {
                            if proposal.original.is_empty() {
                                ""
                            } else {
                                proposal.original.as_str()
                            }
                        })
                        .collect::<Vec<_>>()
                        .join("\n"),
                };
                Self::template_entries(&body, date)
            }
        };
        let document_index = entries
            .iter()
            .position(|entry| entry.name == "word/document.xml")
            .ok_or(DocxTrackChangesExporterError::MissingDocumentPart)?;
        let document_xml = String::from_utf8_lossy(&entries[document_index].data).into_owned();
        let existing_comments = entries
            .iter()
            .find(|entry| entry.name == "word/comments.xml")
            .map(|entry| String::from_utf8_lossy(&entry.data).into_owned());
        let existing_max = max_trailing_number(&document_xml, "w:id=\"")
            .unwrap_or(0)
            .max(
                max_trailing_number(existing_comments.as_deref().unwrap_or(""), "w:id=\"")
                    .unwrap_or(0),
            );
        let mut next_id = existing_max + 1;
        let applied =
            apply_proposals(&document_xml, proposals, author_name, date, &mut next_id)?;
        entries[document_index].data = applied.document_xml.into_bytes();
        if !applied.comments.is_empty() {
            let merged = merge_comments_xml(existing_comments.as_deref(), &applied.comments);
            upsert_entry(&mut entries, "word/comments.xml", merged.into_bytes());
            ensure_content_types(&mut entries);
            ensure_comments_relationship(&mut entries);
        }
        Ok(zip_entries(&entries))
    }

    // MARK: Template parts

    fn template_entries(body_text: &str, date: &str) -> Vec<ArchiveEntry> {
        let paragraphs: String = body_text
            .split('\n')
            .map(|line| {
                format!(
                    "<w:p><w:r><w:t xml:space=\"preserve\">{}</w:t></w:r></w:p>",
                    escape_xml(line)
                )
            })
            .collect();
        let document_xml = format!(
            "{}<w:document xmlns:w=\"{}\" xmlns:r=\"{}\"><w:body>{}<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/><w:pgMar w:top=\"1440\" w:right=\"1800\" w:bottom=\"1440\" w:left=\"1800\" w:header=\"851\" w:footer=\"992\" w:gutter=\"0\"/></w:sectPr></w:body></w:document>",
            Self::XML_HEADER,
            Self::WORD_NS,
            Self::OFFICE_REL_NS,
            paragraphs
        );
        vec![
            ArchiveEntry::new("[Content_Types].xml", Self::template_content_types_xml()),
            ArchiveEntry::new("_rels/.rels", Self::template_root_rels_xml()),
            ArchiveEntry::new("word/document.xml", document_xml),
            ArchiveEntry::new("word/styles.xml", Self::template_styles_xml()),
            ArchiveEntry::new(
                "word/_rels/document.xml.rels",
                Self::template_document_rels_xml(),
            ),
            ArchiveEntry::new("docProps/core.xml", Self::core_props_xml(date)),
        ]
    }

    fn template_content_types_xml() -> &'static str {
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/><Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/><Override PartName=\"/word/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml\"/><Override PartName=\"/docProps/core.xml\" ContentType=\"application/vnd.openxmlformats-package.core-properties+xml\"/></Types>"
    }

    fn template_root_rels_xml() -> &'static str {
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/><Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties\" Target=\"docProps/core.xml\"/></Relationships>"
    }

    fn template_document_rels_xml() -> &'static str {
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/></Relationships>"
    }

    fn template_styles_xml() -> &'static str {
        "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n<w:styles xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii=\"Times New Roman\" w:hAnsi=\"Times New Roman\" w:eastAsia=\"宋体\" w:cs=\"Times New Roman\"/><w:sz w:val=\"24\"/><w:szCs w:val=\"24\"/><w:lang w:val=\"en-US\" w:eastAsia=\"zh-CN\"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:line=\"360\" w:lineRule=\"auto\"/><w:jc w:val=\"both\"/></w:pPr></w:pPrDefault></w:docDefaults><w:style w:type=\"paragraph\" w:default=\"1\" w:styleId=\"Normal\"><w:name w:val=\"Normal\"/><w:qFormat/><w:pPr><w:ind w:firstLineChars=\"200\" w:firstLine=\"480\"/></w:pPr></w:style><w:style w:type=\"character\" w:styleId=\"CommentReference\"><w:name w:val=\"annotation reference\"/><w:rPr><w:sz w:val=\"16\"/></w:rPr></w:style></w:styles>"
    }

    fn core_props_xml(date: &str) -> String {
        format!(
            "{}<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\" xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\" xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\"><dc:creator>法穿SI Copilot</dc:creator><cp:lastModifiedBy>法穿SI Copilot</cp:lastModifiedBy><dcterms:created xsi:type=\"dcterms:W3CDTF\">{date}</dcterms:created><dcterms:modified xsi:type=\"dcterms:W3CDTF\">{date}</dcterms:modified></cp:coreProperties>",
            Self::XML_HEADER
        )
    }
}

// MARK: - Paragraph parsing and revision writing

struct TextRun {
    start: usize,
    end: usize,
    open_tag: String,
    run_properties: String,
    text: String,
    text_start: usize,
    text_length: usize,
    inside_revision: bool,
}

impl TextRun {
    fn text_end(&self) -> usize {
        self.text_start + self.text_length
    }
}

struct Paragraph {
    start: usize,
    end: usize,
    xml: String,
    runs: Vec<TextRun>,
    text: String,
    text_length: usize,
}

#[derive(Debug, Clone)]
struct ParagraphEdit {
    start: usize,
    end: usize,
    replacement: String,
    reason: String,
    order: usize,
}

impl ParagraphEdit {
    fn length(&self) -> usize {
        self.end - self.start
    }
}

struct RenderedComment {
    xml: String,
}

struct AppliedResult {
    document_xml: String,
    comments: Vec<RenderedComment>,
}

struct Element {
    start: usize,
    end: usize,
    open_tag: String,
    content: Option<(usize, usize)>,
}

fn is_tag_boundary(byte: u8) -> bool {
    matches!(byte, b'>' | b'/' | b' ' | b'\t' | b'\n' | b'\r')
}

/// First `<name ...>` element from `start` (the byte after the name must be `>`, space
/// or `/` so `<w:rPr>` / `<w:tab>` are excluded from `<w:r>` / `<w:t>`).
fn next_element(name: &str, haystack: &str, from: usize) -> Option<Element> {
    let needle = format!("<{name}");
    let mut cursor = from;
    while cursor < haystack.len() {
        let found = haystack[cursor..].find(&needle)? + cursor;
        let after_name = found + needle.len();
        if after_name >= haystack.len() || !is_tag_boundary(haystack.as_bytes()[after_name]) {
            cursor = after_name;
            continue;
        }
        let gt = haystack[after_name..].find('>')? + after_name;
        let open_end = gt + 1;
        let open_tag = haystack[found..open_end].to_string();
        if open_tag.ends_with("/>") {
            return Some(Element {
                start: found,
                end: open_end,
                open_tag,
                content: None,
            });
        }
        let close_needle = format!("</{name}>");
        let close = haystack[open_end..].find(&close_needle)? + open_end;
        return Some(Element {
            start: found,
            end: close + close_needle.len(),
            open_tag,
            content: Some((open_end, close)),
        });
    }
    None
}

fn parse_paragraphs(xml: &str) -> Vec<Paragraph> {
    let mut result = Vec::new();
    let mut cursor = 0usize;
    while cursor < xml.len() {
        let Some(element) = next_element("w:p", xml, cursor) else {
            break;
        };
        cursor = element.end;
        let paragraph_xml = &xml[element.start..element.end];
        let Some(_) = element.content else {
            result.push(Paragraph {
                start: element.start,
                end: element.end,
                xml: paragraph_xml.to_string(),
                runs: Vec::new(),
                text: String::new(),
                text_length: 0,
            });
            continue;
        };
        let runs = parse_runs(paragraph_xml);
        let text: String = runs.iter().map(|run| run.text.as_str()).collect();
        let text_length = text.len();
        result.push(Paragraph {
            start: element.start,
            end: element.end,
            xml: paragraph_xml.to_string(),
            runs,
            text,
            text_length,
        });
    }
    result
}

fn parse_runs(paragraph_xml: &str) -> Vec<TextRun> {
    let mut runs = Vec::new();
    let mut cursor = 0usize;
    let mut text_offset = 0usize;
    while cursor < paragraph_xml.len() {
        let Some(element) = next_element("w:r", paragraph_xml, cursor) else {
            break;
        };
        cursor = element.end;
        let Some((content_start, content_end)) = element.content else {
            continue;
        };
        let content = &paragraph_xml[content_start..content_end];
        let prefix = &paragraph_xml[..element.start];
        let inside_revision = prefix.matches("<w:ins ").count()
            > prefix.matches("</w:ins>").count()
            || prefix.matches("<w:del ").count() > prefix.matches("</w:del>").count();
        let text = run_text(content);
        let length = text.len();
        runs.push(TextRun {
            start: element.start,
            end: element.end,
            open_tag: element.open_tag,
            run_properties: run_properties_xml(content),
            text,
            text_start: text_offset,
            text_length: length,
            inside_revision,
        });
        text_offset += length;
    }
    runs
}

fn run_properties_xml(content: &str) -> String {
    match next_element("w:rPr", content, 0) {
        Some(element) => content[element.start..element.end].to_string(),
        None => String::new(),
    }
}

fn run_text(content: &str) -> String {
    let mut text = String::new();
    let mut cursor = 0usize;
    while cursor < content.len() {
        let Some(element) = next_element("w:t", content, cursor) else {
            break;
        };
        cursor = element.end;
        if let Some((content_start, content_end)) = element.content {
            text.push_str(&decode_xml(&content[content_start..content_end]));
        }
    }
    text
}

fn insertion_run_properties(position: usize, runs: &[TextRun]) -> String {
    if let Some(run) = runs
        .iter()
        .find(|run| run.text_length > 0 && position >= run.text_start && position <= run.text_end())
    {
        return run.run_properties.clone();
    }
    if let Some(run) = runs
        .iter()
        .rev()
        .find(|run| run.text_length > 0 && run.text_end() <= position)
    {
        return run.run_properties.clone();
    }
    runs.iter()
        .find(|run| run.text_length > 0)
        .map(|run| run.run_properties.clone())
        .unwrap_or_default()
}

fn run_xml(open_tag: &str, run_properties: &str, text: &str, deleted: bool) -> String {
    if text.is_empty() {
        return String::new();
    }
    let tag = if deleted { "delText" } else { "t" };
    let lines: Vec<&str> = text.split('\n').collect();
    let mut body = String::new();
    for (index, line) in lines.iter().enumerate() {
        if index > 0 {
            body.push_str("<w:br/>");
        }
        if !line.is_empty() || lines.len() == 1 {
            body.push_str(&format!(
                "<w:{tag} xml:space=\"preserve\">{}</w:{tag}>",
                escape_xml(line)
            ));
        }
    }
    format!("{open_tag}{run_properties}{body}</w:r>")
}

fn comment_xml(id: i64, author: &str, date: &str, reason: &str) -> String {
    let initials = escape_xml(&author.chars().take(2).collect::<String>());
    let body = run_xml("<w:r>", "", reason, false);
    format!(
        "<w:comment w:id=\"{id}\" w:author=\"{}\" w:date=\"{date}\" w:initials=\"{initials}\"><w:p>{body}</w:p></w:comment>",
        escape_xml(author)
    )
}

fn apply_proposals(
    document_xml: &str,
    proposals: &[DocxRevisionProposal],
    author: &str,
    date: &str,
    next_id: &mut i64,
) -> Result<AppliedResult, DocxTrackChangesExporterError> {
    if proposals.is_empty() {
        return Ok(AppliedResult {
            document_xml: document_xml.to_string(),
            comments: Vec::new(),
        });
    }
    let paragraphs = parse_paragraphs(document_xml);
    if paragraphs.is_empty() {
        return Err(DocxTrackChangesExporterError::MissingParagraph);
    }
    let mut edits_by_paragraph: BTreeMap<usize, Vec<ParagraphEdit>> = BTreeMap::new();
    for (index, proposal) in proposals.iter().enumerate() {
        if proposal.original.is_empty() {
            if proposal.replacement.is_empty() {
                continue;
            }
            let last = paragraphs.len() - 1;
            let end = paragraphs[last].text_length;
            edits_by_paragraph.entry(last).or_default().push(ParagraphEdit {
                start: end,
                end,
                replacement: proposal.replacement.clone(),
                reason: proposal.reason.clone(),
                order: index,
            });
            continue;
        }
        let Some((paragraph_index, start)) = locate(&proposal.original, &paragraphs) else {
            return Err(DocxTrackChangesExporterError::RevisionNotLocatable(index));
        };
        let end = start + proposal.original.len();
        edits_by_paragraph
            .entry(paragraph_index)
            .or_default()
            .push(ParagraphEdit {
                start,
                end,
                replacement: proposal.replacement.clone(),
                reason: proposal.reason.clone(),
                order: index,
            });
    }
    let mut comments: Vec<RenderedComment> = Vec::new();
    let mut replacements: Vec<(usize, usize, String)> = Vec::new();
    for (paragraph_index, edits) in &edits_by_paragraph {
        let rewritten = rewrite_paragraph(
            &paragraphs[*paragraph_index],
            edits,
            author,
            date,
            next_id,
            &mut comments,
        )?;
        let paragraph = &paragraphs[*paragraph_index];
        replacements.push((paragraph.start, paragraph.end, rewritten));
    }
    let mut mutable = document_xml.to_string();
    for (start, end, xml) in replacements.iter().rev() {
        mutable.replace_range(*start..*end, xml);
    }
    Ok(AppliedResult {
        document_xml: mutable,
        comments,
    })
}

fn locate(original: &str, paragraphs: &[Paragraph]) -> Option<(usize, usize)> {
    for (index, paragraph) in paragraphs.iter().enumerate() {
        if let Some(start) = paragraph.text.find(original) {
            return Some((index, start));
        }
    }
    None
}

fn overlap_index(edits: &[ParagraphEdit]) -> Option<usize> {
    if edits.len() <= 1 {
        return None;
    }
    for index in 1..edits.len() {
        let prev = &edits[index - 1];
        let cur = &edits[index];
        let overlaps = (prev.length() > 0
            && cur.length() > 0
            && cur.start < prev.end)
            || (prev.length() > 0
                && cur.length() == 0
                && prev.start < cur.start
                && cur.start < prev.end)
            || (prev.length() == 0
                && cur.length() > 0
                && cur.start < prev.start
                && prev.start < cur.end);
        if overlaps {
            return Some(index);
        }
    }
    None
}

struct RewriteState<'a> {
    edits: &'a [ParagraphEdit],
    runs: &'a [TextRun],
    author: &'a str,
    date: &'a str,
    next_id: &'a mut i64,
    comments: &'a mut Vec<RenderedComment>,
    output: Vec<String>,
    event_cursor: usize,
    comment_ids: BTreeMap<usize, i64>,
}

impl<'a> RewriteState<'a> {
    fn allocate_id(&mut self) -> i64 {
        let id = *self.next_id;
        *self.next_id += 1;
        id
    }

    fn flush(&mut self, events: &[(usize, usize, EventKind)], up_to: usize) {
        while self.event_cursor < events.len() && events[self.event_cursor].0 <= up_to {
            let (_, _, kind) = events[self.event_cursor].clone();
            self.event_cursor += 1;
            match kind {
                EventKind::CommentStart(edit_index) => {
                    let id = self.allocate_id();
                    self.comment_ids.insert(edit_index, id);
                    self.output
                        .push(format!("<w:commentRangeStart w:id=\"{id}\"/>"));
                }
                EventKind::Insertion(edit_index) => {
                    let edit = &self.edits[edit_index];
                    let id = self.allocate_id();
                    let properties = insertion_run_properties(edit.start, self.runs);
                    self.output.push(format!(
                        "<w:ins w:id=\"{id}\" w:author=\"{}\" w:date=\"{}\">{}</w:ins>",
                        escape_xml(self.author),
                        self.date,
                        run_xml("<w:r>", &properties, &edit.replacement, false)
                    ));
                }
                EventKind::CommentEnd(edit_index) => {
                    let Some(id) = self.comment_ids.get(&edit_index).copied() else {
                        continue;
                    };
                    self.output.push(format!(
                        "<w:commentRangeEnd w:id=\"{id}\"/><w:r><w:rPr><w:rStyle w:val=\"CommentReference\"/></w:rPr><w:commentReference w:id=\"{id}\"/></w:r>"
                    ));
                    let edit = &self.edits[edit_index];
                    self.comments.push(RenderedComment {
                        xml: comment_xml(id, self.author, self.date, &edit.reason),
                    });
                }
            }
        }
    }

    fn render_run(&mut self, paragraph_xml: &str, run: &TextRun, events: &[(usize, usize, EventKind)]) {
        let length = run.text_length;
        if length == 0 {
            self.output.push(paragraph_xml[run.start..run.end].to_string());
            return;
        }
        let mut cuts: BTreeSet<usize> = BTreeSet::from([0, length]);
        let mut deleted_ranges: Vec<(usize, usize)> = Vec::new();
        for edit in self.edits {
            let start = edit.start;
            let end = edit.end;
            if edit.length() == 0 {
                if start > run.text_start && start < run.text_end() {
                    cuts.insert(start - run.text_start);
                }
                continue;
            }
            if !(start < run.text_end() && end > run.text_start) {
                continue;
            }
            let lower = start.max(run.text_start) - run.text_start;
            let upper = end.min(run.text_end()) - run.text_start;
            cuts.insert(lower);
            cuts.insert(upper);
            deleted_ranges.push((lower, upper));
        }
        let ordered: Vec<usize> = cuts.into_iter().collect();
        for index in 0..ordered.len().saturating_sub(1) {
            let lower = ordered[index];
            let upper = ordered[index + 1];
            if upper <= lower {
                continue;
            }
            self.flush(events, run.text_start + lower);
            let piece = &run.text[lower..upper];
            let is_deleted = deleted_ranges
                .iter()
                .any(|(del_lower, del_upper)| *del_lower < upper && lower < *del_upper);
            if is_deleted {
                let id = self.allocate_id();
                self.output.push(format!(
                    "<w:del w:id=\"{id}\" w:author=\"{}\" w:date=\"{}\">{}</w:del>",
                    escape_xml(self.author),
                    self.date,
                    run_xml(&run.open_tag, &run.run_properties, piece, true)
                ));
            } else {
                self.output
                    .push(run_xml(&run.open_tag, &run.run_properties, piece, false));
            }
        }
    }
}

#[derive(Clone)]
enum EventKind {
    CommentStart(usize),
    Insertion(usize),
    CommentEnd(usize),
}

fn rewrite_paragraph(
    paragraph: &Paragraph,
    input: &[ParagraphEdit],
    author: &str,
    date: &str,
    next_id: &mut i64,
    comments: &mut Vec<RenderedComment>,
) -> Result<String, DocxTrackChangesExporterError> {
    let mut edits = input.to_vec();
    edits.sort_by(|lhs, rhs| {
        lhs.start
            .cmp(&rhs.start)
            .then_with(|| lhs.order.cmp(&rhs.order))
    });
    if let Some(index) = overlap_index(&edits) {
        return Err(DocxTrackChangesExporterError::OverlappingRevisions(index));
    }
    for (index, edit) in edits.iter().enumerate() {
        let conflicts = paragraph.runs.iter().any(|run| {
            if !run.inside_revision || run.text_length == 0 {
                return false;
            }
            if edit.length() == 0 {
                edit.start > run.text_start && edit.start <= run.text_end()
            } else {
                edit.start < run.text_end() && edit.end > run.text_start
            }
        });
        if conflicts {
            return Err(DocxTrackChangesExporterError::OverlappingRevisions(index));
        }
    }
    let mut events: Vec<(usize, usize, EventKind)> = Vec::new();
    for (index, edit) in edits.iter().enumerate() {
        let base = index * 10;
        if !edit.reason.is_empty() {
            events.push((edit.start, base, EventKind::CommentStart(index)));
        }
        if edit.length() == 0 && !edit.replacement.is_empty() {
            events.push((edit.start, base + 1, EventKind::Insertion(index)));
        }
        if edit.length() > 0 && !edit.replacement.is_empty() {
            events.push((edit.end, base + 1, EventKind::Insertion(index)));
        }
        if !edit.reason.is_empty() {
            events.push((edit.end, base + 2, EventKind::CommentEnd(index)));
        }
    }
    events.sort_by_key(|(position, sort_key, _)| (*position, *sort_key));

    let mut state = RewriteState {
        edits: &edits,
        runs: &paragraph.runs,
        author,
        date,
        next_id,
        comments,
        output: Vec::new(),
        event_cursor: 0,
        comment_ids: BTreeMap::new(),
    };

    if paragraph.runs.is_empty() {
        state.flush(&events, paragraph.text_length);
        let inserted = state.output.concat();
        if inserted.is_empty() {
            return Ok(paragraph.xml.clone());
        }
        if paragraph.xml.ends_with("/>") {
            let mut stripped = paragraph.xml.clone();
            stripped.truncate(stripped.len() - 2);
            return Ok(format!("{stripped}>{inserted}</w:p>"));
        }
        return match paragraph.xml.rfind("</w:p>") {
            Some(close) => Ok(format!("{}{}</w:p>", &paragraph.xml[..close], inserted)),
            None => Ok(paragraph.xml.clone()),
        };
    }

    let paragraph_xml = paragraph.xml.as_str();
    let mut cursor = 0usize;
    for run in &paragraph.runs {
        if run.start > cursor {
            state
                .output
                .push(paragraph_xml[cursor..run.start].to_string());
        }
        state.render_run(paragraph_xml, run, &events);
        state.flush(&events, run.text_end());
        cursor = run.end;
    }
    if cursor < paragraph_xml.len() {
        state.output.push(paragraph_xml[cursor..].to_string());
    }
    Ok(state.output.concat())
}

// MARK: - XML escaping and entity decoding

fn escape_xml(text: &str) -> String {
    let mut output = String::with_capacity(text.len() + 16);
    for scalar in text.chars() {
        let value = scalar as u32;
        let legal = value == 0x09
            || value == 0x0A
            || value == 0x0D
            || (0x20..=0xD7FF).contains(&value)
            || (0xE000..=0xFFFD).contains(&value)
            || value >= 0x10000;
        if !legal {
            continue;
        }
        match value {
            38 => output.push_str("&amp;"),
            60 => output.push_str("&lt;"),
            62 => output.push_str("&gt;"),
            34 => output.push_str("&quot;"),
            39 => output.push_str("&apos;"),
            _ => output.push(scalar),
        }
    }
    output
}

fn decode_xml(raw: &str) -> String {
    if !raw.contains('&') {
        return raw.to_string();
    }
    let mut output = String::new();
    let mut rest = raw;
    while let Some(amp) = rest.find('&') {
        output.push_str(&rest[..amp]);
        let tail = &rest[amp + 1..];
        match tail.find(';') {
            Some(semi) if semi <= 10 => {
                let entity = &tail[..semi];
                match decode_entity(entity) {
                    Some(decoded) => output.push_str(&decoded),
                    None => {
                        output.push('&');
                        output.push_str(entity);
                        output.push(';');
                    }
                }
                rest = &tail[semi + 1..];
            }
            _ => {
                output.push('&');
                rest = tail;
            }
        }
    }
    output.push_str(rest);
    output
}

fn decode_entity(entity: &str) -> Option<String> {
    match entity {
        "amp" => return Some("&".to_string()),
        "lt" => return Some("<".to_string()),
        "gt" => return Some(">".to_string()),
        "quot" => return Some("\"".to_string()),
        "apos" => return Some("'".to_string()),
        _ => {}
    }
    let (digits, radix) = if let Some(hex) = entity
        .strip_prefix("#x")
        .or_else(|| entity.strip_prefix("#X"))
    {
        (hex, 16)
    } else if let Some(dec) = entity.strip_prefix('#') {
        (dec, 10)
    } else {
        return None;
    };
    let value = u32::from_str_radix(digits, radix).ok()?;
    char::from_u32(value).map(|ch| ch.to_string())
}

// MARK: - Comments / relationships / content types

fn merge_comments_xml(existing: Option<&str>, new_comments: &[RenderedComment]) -> String {
    let body: String = new_comments
        .iter()
        .map(|comment| comment.xml.as_str())
        .collect();
    if let Some(existing) = existing {
        if existing.contains("</w:comments>") {
            return insert_before_closing_tag(existing, "</w:comments>", &body);
        }
    }
    format!(
        "{}<w:comments xmlns:w=\"{}\" xmlns:r=\"{}\">{body}</w:comments>",
        DocxTrackChangesExporter::XML_HEADER,
        DocxTrackChangesExporter::WORD_NS,
        DocxTrackChangesExporter::OFFICE_REL_NS
    )
}

fn ensure_content_types(entries: &mut Vec<ArchiveEntry>) {
    let override_xml = format!(
        "<Override PartName=\"/word/comments.xml\" ContentType=\"{}\"/>",
        DocxTrackChangesExporter::COMMENTS_CONTENT_TYPE
    );
    let index = entries
        .iter()
        .position(|entry| entry.name == "[Content_Types].xml");
    if let Some(index) = index {
        let existing = String::from_utf8_lossy(&entries[index].data).into_owned();
        if existing.contains("/word/comments.xml") {
            return;
        }
        entries[index].data =
            insert_before_closing_tag(&existing, "</Types>", &override_xml).into_bytes();
        return;
    }
    let xml = format!(
        "{}<Types xmlns=\"{}\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/><Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>{override_xml}</Types>",
        DocxTrackChangesExporter::XML_HEADER,
        DocxTrackChangesExporter::CONTENT_TYPES_NS
    );
    upsert_entry(entries, "[Content_Types].xml", xml.into_bytes());
}

fn ensure_comments_relationship(entries: &mut Vec<ArchiveEntry>) {
    let index = entries
        .iter()
        .position(|entry| entry.name == "word/_rels/document.xml.rels");
    let existing = index
        .map(|index| String::from_utf8_lossy(&entries[index].data).into_owned())
        .unwrap_or_default();
    let rel_type = format!(
        "{}/comments",
        DocxTrackChangesExporter::OFFICE_REL_NS
    );
    if existing.contains(&rel_type) || existing.contains("Target=\"comments.xml\"") {
        return;
    }
    let relationship = format!(
        "<Relationship Id=\"rId{}\" Type=\"{rel_type}\" Target=\"comments.xml\"/>",
        max_trailing_number(&existing, "Id=\"rId").unwrap_or(0) + 1
    );
    let updated = if index.is_none() {
        format!(
            "{}<Relationships xmlns=\"{}\">{relationship}</Relationships>",
            DocxTrackChangesExporter::XML_HEADER,
            DocxTrackChangesExporter::PACKAGE_REL_NS
        )
    } else {
        insert_before_closing_tag(&existing, "</Relationships>", &relationship)
    };
    upsert_entry(
        entries,
        "word/_rels/document.xml.rels",
        updated.into_bytes(),
    );
}

fn insert_before_closing_tag(xml: &str, closing_tag: &str, snippet: &str) -> String {
    match xml.rfind(closing_tag) {
        Some(position) => format!("{}{}{}", &xml[..position], snippet, &xml[position..]),
        None => format!("{xml}{snippet}"),
    }
}

fn upsert_entry(entries: &mut Vec<ArchiveEntry>, name: &str, data: Vec<u8>) {
    if let Some(entry) = entries.iter_mut().find(|entry| entry.name == name) {
        entry.data = data;
    } else {
        entries.push(ArchiveEntry {
            name: name.to_string(),
            data,
        });
    }
}

/// Scan decimals right after `prefix` and return the maximum (`w:id="12"` / `Id="rId3"`).
fn max_trailing_number(xml: &str, prefix: &str) -> Option<i64> {
    if xml.is_empty() {
        return None;
    }
    let mut result: Option<i64> = None;
    let mut search = 0usize;
    while let Some(found) = xml[search..].find(prefix) {
        let start = search + found;
        let mut cursor = start + prefix.len();
        let digit_start = cursor;
        while cursor < xml.len() && xml.as_bytes()[cursor].is_ascii_digit() {
            cursor += 1;
        }
        if let Ok(value) = xml[digit_start..cursor].parse::<i64>() {
            result = Some(result.map(|current| current.max(value)).unwrap_or(value));
        }
        search = if cursor > start + prefix.len() {
            cursor
        } else {
            start + prefix.len()
        };
        if search >= xml.len() {
            break;
        }
    }
    result
}

// MARK: - Minimal ZIP (STORE write; STORE read only)

struct ArchiveEntry {
    name: String,
    data: Vec<u8>,
}

impl ArchiveEntry {
    fn new(name: &str, data: impl Into<Vec<u8>>) -> Self {
        Self {
            name: name.to_string(),
            data: data.into(),
        }
    }
}

fn unzip_entries(data: &[u8]) -> Result<Vec<ArchiveEntry>, DocxTrackChangesExporterError> {
    let bytes = data;
    if bytes.len() < 22 {
        return Err(DocxTrackChangesExporterError::InvalidArchive);
    }
    let eocd = (0..=bytes.len() - 22)
        .rev()
        .find(|offset| le32(bytes, *offset) == Some(0x0605_4B50))
        .ok_or(DocxTrackChangesExporterError::InvalidArchive)?;
    let total = le16(bytes, eocd + 10)
        .ok_or(DocxTrackChangesExporterError::InvalidArchive)? as usize;
    let mut cursor = le32(bytes, eocd + 16)
        .ok_or(DocxTrackChangesExporterError::InvalidArchive)? as usize;
    if cursor >= bytes.len() {
        return Err(DocxTrackChangesExporterError::InvalidArchive);
    }
    let mut entries = Vec::with_capacity(total);
    for _ in 0..total {
        if cursor + 46 > bytes.len()
            || le32(bytes, cursor) != Some(0x0201_4B50)
        {
            return Err(DocxTrackChangesExporterError::InvalidArchive);
        }
        let method = le16(bytes, cursor + 10)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)?;
        let checksum = le32(bytes, cursor + 16)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)?;
        let compressed_size = le32(bytes, cursor + 20)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)?;
        let uncompressed_size = le32(bytes, cursor + 24)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)?;
        let name_length = le16(bytes, cursor + 28)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)? as usize;
        let extra_length = le16(bytes, cursor + 30)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)? as usize;
        let comment_length = le16(bytes, cursor + 32)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)? as usize;
        let local_offset = le32(bytes, cursor + 42)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)?;
        if compressed_size == 0xFFFF_FFFF
            || uncompressed_size == 0xFFFF_FFFF
            || local_offset == 0xFFFF_FFFF
            || cursor + 46 + name_length > bytes.len()
        {
            return Err(DocxTrackChangesExporterError::InvalidArchive);
        }
        let name = String::from_utf8_lossy(&bytes[cursor + 46..cursor + 46 + name_length])
            .into_owned();
        cursor += 46 + name_length + extra_length + comment_length;
        if name.ends_with('/') {
            entries.push(ArchiveEntry::new(&name, Vec::new()));
            continue;
        }
        let local = local_offset as usize;
        if local + 30 > bytes.len() || le32(bytes, local) != Some(0x0403_4B50) {
            return Err(DocxTrackChangesExporterError::InvalidArchive);
        }
        let local_name_length = le16(bytes, local + 26)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)? as usize;
        let local_extra_length = le16(bytes, local + 28)
            .ok_or(DocxTrackChangesExporterError::InvalidArchive)? as usize;
        let data_start = local + 30 + local_name_length + local_extra_length;
        let size = compressed_size as usize;
        if data_start + size > bytes.len() {
            return Err(DocxTrackChangesExporterError::InvalidArchive);
        }
        let compressed = &bytes[data_start..data_start + size];
        // STORE only: no DEFLATE decoder is available without new crates, so a
        // deflated entry (method 8) is a typed error, never silent corruption.
        if method != 0 {
            return Err(DocxTrackChangesExporterError::UnsupportedCompressionMethod(method));
        }
        if crc32(compressed) != checksum {
            return Err(DocxTrackChangesExporterError::InvalidArchive);
        }
        entries.push(ArchiveEntry::new(&name, compressed.to_vec()));
    }
    Ok(entries)
}

fn crc32(bytes: &[u8]) -> u32 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for byte in bytes {
        let mut value = crc ^ u32::from(*byte);
        for _ in 0..8 {
            value = if value & 1 == 1 {
                0xEDB8_8320 ^ (value >> 1)
            } else {
                value >> 1
            };
        }
        crc = value;
    }
    crc ^ 0xFFFF_FFFF
}

fn le16(bytes: &[u8], offset: usize) -> Option<u16> {
    let slice = bytes.get(offset..offset + 2)?;
    Some(u16::from_le_bytes([slice[0], slice[1]]))
}

fn le32(bytes: &[u8], offset: usize) -> Option<u32> {
    let slice = bytes.get(offset..offset + 4)?;
    Some(u32::from_le_bytes([slice[0], slice[1], slice[2], slice[3]]))
}

fn push_le16(out: &mut Vec<u8>, value: u16) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn push_le32(out: &mut Vec<u8>, value: u32) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn zip_entries(entries: &[ArchiveEntry]) -> Vec<u8> {
    // Fixed DOS timestamp 2025-01-01 00:00 keeps exported bytes reproducible.
    let dos_time: u16 = 0;
    let dos_date: u16 = 0x5A21;
    let mut output: Vec<u8> = Vec::new();
    let mut central: Vec<u8> = Vec::new();
    for entry in entries {
        let name_bytes = entry.name.as_bytes();
        let payload = &entry.data;
        let checksum = crc32(payload);
        let size = payload.len() as u32;
        let offset = output.len() as u32;

        push_le32(&mut output, 0x0403_4B50);
        push_le16(&mut output, 20);
        push_le16(&mut output, 0x0800);
        push_le16(&mut output, 0);
        push_le16(&mut output, dos_time);
        push_le16(&mut output, dos_date);
        push_le32(&mut output, checksum);
        push_le32(&mut output, size);
        push_le32(&mut output, size);
        push_le16(&mut output, name_bytes.len() as u16);
        push_le16(&mut output, 0);
        output.extend_from_slice(name_bytes);
        output.extend_from_slice(payload);

        push_le32(&mut central, 0x0201_4B50);
        push_le16(&mut central, 20);
        push_le16(&mut central, 20);
        push_le16(&mut central, 0x0800);
        push_le16(&mut central, 0);
        push_le16(&mut central, dos_time);
        push_le16(&mut central, dos_date);
        push_le32(&mut central, checksum);
        push_le32(&mut central, size);
        push_le32(&mut central, size);
        push_le16(&mut central, name_bytes.len() as u16);
        push_le16(&mut central, 0);
        push_le16(&mut central, 0);
        push_le16(&mut central, 0);
        push_le16(&mut central, 0);
        push_le32(&mut central, 0);
        push_le32(&mut central, offset);
        central.extend_from_slice(name_bytes);
    }
    let central_offset = output.len() as u32;
    output.extend_from_slice(&central);

    push_le32(&mut output, 0x0605_4B50);
    push_le16(&mut output, 0);
    push_le16(&mut output, 0);
    push_le16(&mut output, entries.len() as u16);
    push_le16(&mut output, entries.len() as u16);
    push_le32(&mut output, central.len() as u32);
    push_le32(&mut output, central_offset);
    push_le16(&mut output, 0);
    output
}

#[cfg(test)]
mod tests {
    use super::*;

    const AUTHOR: &str = "法穿SI Copilot";
    const DATE: &str = "2025-01-01T00:00:00Z";

    const SAMPLE_DOCUMENT_XML: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:pPr><w:jc w:val="both"/></w:pPr><w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">第一条：示例甲公司应于签收后十日内支付货款。</w:t></w:r></w:p>
<w:p><w:r><w:t>第二条：示例乙公司应在收货后三日内验收。</w:t></w:r></w:p>
<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>
</w:body></w:document>"#;

    fn content_types(comments_registered: bool) -> String {
        let override_xml = if comments_registered {
            "<Override PartName=\"/word/comments.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml\"/>"
        } else {
            ""
        };
        format!(
            "{}<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/><Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>{override_xml}</Types>",
            DocxTrackChangesExporter::XML_HEADER
        )
    }

    fn document_rels(comments_registered: bool) -> String {
        let comments_rel = if comments_registered {
            "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments\" Target=\"comments.xml\"/>"
        } else {
            ""
        };
        format!(
            "{}<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/>{comments_rel}</Relationships>",
            DocxTrackChangesExporter::XML_HEADER
        )
    }

    fn make_docx(document_xml: &str, existing_comments: Option<&str>, comments_registered: bool) -> Vec<u8> {
        let mut entries = vec![
            ArchiveEntry::new("[Content_Types].xml", content_types(comments_registered).into_bytes()),
            ArchiveEntry::new(
                "_rels/.rels",
                format!(
                    "{}<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/></Relationships>",
                    DocxTrackChangesExporter::XML_HEADER
                )
                .into_bytes(),
            ),
            ArchiveEntry::new("word/document.xml", document_xml.as_bytes().to_vec()),
            ArchiveEntry::new(
                "word/_rels/document.xml.rels",
                document_rels(comments_registered).into_bytes(),
            ),
        ];
        if let Some(comments) = existing_comments {
            entries.push(ArchiveEntry::new("word/comments.xml", comments.as_bytes().to_vec()));
        }
        zip_entries(&entries)
    }

    fn text_of(entries: &BTreeMap<String, Vec<u8>>, name: &str) -> String {
        String::from_utf8_lossy(entries.get(name).expect("part present")).into_owned()
    }

    fn exported_doc(data: &[u8]) -> (BTreeMap<String, Vec<u8>>, String) {
        let entries = DocxTrackChangesExporter::archive_entries(data).expect("valid zip");
        let document = text_of(&entries, "word/document.xml");
        (entries, document)
    }

    /// Patch every header's compression method to 8 (DEFLATE) after a STORE build.
    fn build_deflated_archive(name: &str, data: &[u8]) -> Vec<u8> {
        let mut bytes = zip_entries(&[ArchiveEntry::new(name, data.to_vec())]);
        let mut cursor = 0usize;
        while cursor + 30 <= bytes.len() && le32(&bytes, cursor) == Some(0x0403_4B50) {
            bytes[cursor + 8..cursor + 10].copy_from_slice(&8u16.to_le_bytes());
            let name_length = le16(&bytes, cursor + 26).unwrap() as usize;
            let data_length = le32(&bytes, cursor + 18).unwrap() as usize;
            cursor += 30 + name_length + data_length;
        }
        let eocd = (0..=bytes.len() - 22)
            .rev()
            .find(|offset| le32(&bytes, *offset) == Some(0x0605_4B50))
            .expect("EOCD");
        let mut central = le32(&bytes, eocd + 16).unwrap() as usize;
        while central + 46 <= eocd && le32(&bytes, central) == Some(0x0201_4B50) {
            bytes[central + 10..central + 12].copy_from_slice(&8u16.to_le_bytes());
            let name_length = le16(&bytes, central + 28).unwrap() as usize;
            let extra = le16(&bytes, central + 30).unwrap() as usize;
            let comment = le16(&bytes, central + 32).unwrap() as usize;
            central += 46 + name_length + extra + comment;
        }
        bytes
    }

    #[test]
    fn template_export_contains_tracked_revisions_comments_and_valid_zip() {
        let proposals = vec![
            DocxRevisionProposal::with_reason("十日内", "十五日内", "付款期限按示例口径调整"),
            DocxRevisionProposal::new("", "补充条款：示例乙公司应于验收后五日内开具发票。"),
        ];
        let data = DocxTrackChangesExporter::export(None, &proposals, AUTHOR, DATE).expect("export");
        assert_eq!(&data[..4], &[0x50, 0x4B, 0x03, 0x04], "PK local header");
        let (archive, document) = exported_doc(&data);
        for name in [
            "[Content_Types].xml",
            "_rels/.rels",
            "word/document.xml",
            "word/styles.xml",
            "word/_rels/document.xml.rels",
            "docProps/core.xml",
            "word/comments.xml",
        ] {
            assert!(archive.contains_key(name), "missing part {name}");
        }
        assert!(document.contains("<w:del w:id="));
        assert!(document.contains("<w:delText xml:space=\"preserve\">十日内</w:delText>"));
        assert!(document.contains("<w:ins w:id="));
        assert!(document.contains("<w:t xml:space=\"preserve\">十五日内</w:t>"));
        assert!(document.contains("<w:commentRangeStart w:id="));
        assert!(document.contains("<w:commentRangeEnd w:id="));
        assert!(document.contains("<w:commentReference w:id="));
        assert!(!document.contains(">十日内</w:t>"), "original moves into delText");
        assert!(document.contains("补充条款：示例乙公司应于验收后五日内开具发票。"));
        let comments = text_of(&archive, "word/comments.xml");
        assert!(comments.contains("w:author=\"法穿SI Copilot\""));
        assert!(comments.contains("w:date=\"2025-01-01T00:00:00Z\""));
        assert!(comments.contains("付款期限按示例口径调整"));
        assert!(text_of(&archive, "docProps/core.xml").contains(DATE));
    }

    #[test]
    fn original_docx_replaces_text_across_runs_and_preserves_formatting() {
        let document = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:pPr><w:jc w:val="both"/></w:pPr><w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">第一条：示例甲公司应于签收后</w:t></w:r><w:r w:rsidR="00A1"><w:t>十日内</w:t></w:r><w:r><w:t>支付货款。</w:t></w:r></w:p>
<w:p><w:r><w:t>第二条：示例乙公司应在收货后三日内验收。</w:t></w:r></w:p>
<w:sectPr/>
</w:body></w:document>"#;
        let input = make_docx(document, None, false);
        let data = DocxTrackChangesExporter::export(
            Some(&input),
            &[DocxRevisionProposal::new(
                "示例甲公司应于签收后十日内支付货款",
                "示例甲公司应于签收后十五日内支付货款",
            )],
            AUTHOR,
            DATE,
        )
        .expect("export");
        let (_, document_xml) = exported_doc(&data);
        assert!(document_xml.contains("<w:delText xml:space=\"preserve\">十日内</w:delText>"));
        assert!(document_xml.contains("<w:delText xml:space=\"preserve\">示例甲公司应于签收后</w:delText>"));
        assert!(document_xml.contains("<w:t xml:space=\"preserve\">第一条：</w:t>"));
        assert!(document_xml.contains("<w:t xml:space=\"preserve\">示例甲公司应于签收后十五日内支付货款</w:t>"));
        assert!(document_xml.contains("<w:rPr><w:b/></w:rPr><w:delText"));
        assert!(document_xml.contains("<w:r w:rsidR=\"00A1\"><w:delText"));
        assert!(document_xml.contains("<w:jc w:val=\"both\"/>"));
        assert!(document_xml.contains("第二条：示例乙公司应在收货后三日内验收。"));
        assert!(!document_xml.contains(">十日内</w:t>"));
        assert!(!document_xml.contains("w:commentRangeStart"));
        let ins = document_xml.find("<w:ins ").expect("ins present");
        let suffix = document_xml.find(">。</w:t>").expect("suffix present");
        assert!(ins < suffix, "<w:ins> must precede the trailing normal run");
    }

    #[test]
    fn reason_writes_comments_and_registers_content_types_and_relationship_once() {
        let input = make_docx(SAMPLE_DOCUMENT_XML, None, false);
        let data = DocxTrackChangesExporter::export(
            Some(&input),
            &[DocxRevisionProposal::with_reason("十日内", "十五日内", "付款期限调整为十五日")],
            AUTHOR,
            DATE,
        )
        .expect("export");
        let (archive, document) = exported_doc(&data);
        let comments = text_of(&archive, "word/comments.xml");
        let comment_id = max_trailing_number(&comments, "w:id=\"").expect("comment id");
        assert!(comments.contains("付款期限调整为十五日"));
        assert!(comments.contains("w:author=\"法穿SI Copilot\""));
        assert!(document.contains(&format!("<w:commentRangeStart w:id=\"{comment_id}\"/>")));
        assert!(document.contains(&format!("<w:commentRangeEnd w:id=\"{comment_id}\"/>")));
        assert!(document.contains(&format!("<w:commentReference w:id=\"{comment_id}\"/>")));
        let content_types_xml = text_of(&archive, "[Content_Types].xml");
        assert!(content_types_xml.contains("/word/comments.xml"));
        assert!(content_types_xml.contains("wordprocessingml.comments+xml"));
        let rels = text_of(&archive, "word/_rels/document.xml.rels");
        assert!(rels.contains("relationships/comments") && rels.contains("Target=\"comments.xml\""));
        assert!(rels.contains("relationships/styles"), "existing styles relation preserved");
        assert_eq!(rels.matches("relationships/comments").count(), 1);
    }

    #[test]
    fn merges_existing_comments_and_reuses_existing_comment_ids() {
        let existing_comments = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:comments xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:comment w:id=\"3\" w:author=\"既有作者\" w:date=\"2024-01-01T00:00:00Z\"><w:p><w:r><w:t>既有意见</w:t></w:r></w:p></w:comment></w:comments>";
        let input = make_docx(SAMPLE_DOCUMENT_XML, Some(existing_comments), true);
        let data = DocxTrackChangesExporter::export(
            Some(&input),
            &[DocxRevisionProposal::with_reason("十日内", "十五日内", "新增意见")],
            AUTHOR,
            DATE,
        )
        .expect("export");
        let (archive, _) = exported_doc(&data);
        let comments = text_of(&archive, "word/comments.xml");
        assert!(comments.contains("既有意见"));
        assert!(comments.contains("新增意见"));
        assert!(comments.contains("<w:comment w:id=\"4\""), "new comment id skips existing ids");
        let rels = text_of(&archive, "word/_rels/document.xml.rels");
        assert_eq!(rels.matches("relationships/comments").count(), 1);
        let content_types_xml = text_of(&archive, "[Content_Types].xml");
        assert_eq!(content_types_xml.matches("/word/comments.xml").count(), 1);
    }

    #[test]
    fn escapes_xml_and_matches_encoded_entities() {
        let document = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>条款A &amp; B &lt;示例&gt; &quot;引号&quot;：示例民初号</w:t></w:r></w:p><w:sectPr/></w:body></w:document>"#;
        let input = make_docx(document, None, false);
        let data = DocxTrackChangesExporter::export(
            Some(&input),
            &[DocxRevisionProposal::with_reason(
                "条款A & B <示例> \"引号\"",
                "条款A & B <示例二> “新引号” 100%",
                "含 & < > 符号的说明",
            )],
            AUTHOR,
            DATE,
        )
        .expect("export");
        let (archive, doc) = exported_doc(&data);
        assert!(doc.contains("<w:delText xml:space=\"preserve\">条款A &amp; B &lt;示例&gt; &quot;引号&quot;</w:delText>"));
        assert!(doc.contains("<w:t xml:space=\"preserve\">条款A &amp; B &lt;示例二&gt; “新引号” 100%</w:t>"));
        assert!(!doc.contains("<示例二>"));
        assert!(!doc.contains("&amp;amp;"));
        assert!(doc.contains("：示例民初号"));
        assert!(text_of(&archive, "word/comments.xml").contains("含 &amp; &lt; &gt; 符号的说明"));
    }

    #[test]
    fn empty_proposals_master_and_multiple_revisions_use_unique_increasing_ids() {
        let empty = DocxTrackChangesExporter::export(None, &[], AUTHOR, DATE).expect("export");
        let (empty_archive, empty_doc) = exported_doc(&empty);
        let mut keys: Vec<&str> = empty_archive.keys().map(String::as_str).collect();
        keys.sort_unstable();
        assert_eq!(
            keys,
            vec![
                "[Content_Types].xml",
                "_rels/.rels",
                "docProps/core.xml",
                "word/_rels/document.xml.rels",
                "word/document.xml",
                "word/styles.xml"
            ]
        );
        assert!(!empty_doc.contains("<w:ins "));
        assert!(!empty_doc.contains("<w:del "));

        let input = make_docx(SAMPLE_DOCUMENT_XML, None, false);
        let proposals = vec![
            DocxRevisionProposal::with_reason("十日内", "十五日内", "期限调整"),
            DocxRevisionProposal::new("三日内验收", ""),
            DocxRevisionProposal::new("", "补充条款：示例乙公司应开具发票。"),
        ];
        let data = DocxTrackChangesExporter::export(Some(&input), &proposals, AUTHOR, DATE).expect("export");
        let (archive, doc) = exported_doc(&data);
        let comments = text_of(&archive, "word/comments.xml");
        let mut located: Vec<(usize, i64)> = Vec::new();
        for prefix in ["<w:del w:id=\"", "<w:ins w:id=\""] {
            let mut search = 0usize;
            while let Some(found) = doc[search..].find(prefix) {
                let start = search + found + prefix.len();
                let end = doc[start..].find('"').map(|offset| start + offset).unwrap();
                located.push((search + found, doc[start..end].parse().unwrap()));
                search = end;
            }
        }
        located.sort_by_key(|(position, _)| *position);
        let revision_ids: Vec<i64> = located.iter().map(|(_, id)| *id).collect();
        assert_eq!(revision_ids.len(), 4, "1 replace (del+ins) + 1 delete + 1 insert");
        let mut sorted = revision_ids.clone();
        sorted.sort_unstable();
        assert_eq!(revision_ids, sorted, "revision ids increase in document order");
        sorted.dedup();
        assert_eq!(sorted.len(), revision_ids.len(), "revision ids are unique");
        let comment_id = max_trailing_number(&comments, "w:id=\"").unwrap();
        assert!(!revision_ids.contains(&comment_id), "comment ids never collide with revision ids");
        assert!(doc.contains(&format!("<w:commentRangeStart w:id=\"{comment_id}\"/>")));
        assert!(doc.contains("补充条款：示例乙公司应开具发票。"));
        assert_eq!(doc.matches("<w:ins ").count(), 2);
        assert_eq!(doc.matches("<w:del ").count(), 2);
        assert!(doc.contains("<w:delText xml:space=\"preserve\">三日内验收</w:delText>"));
    }

    #[test]
    fn zip_store_round_trip_and_deflated_entry_is_rejected_with_typed_error() {
        let first = DocxTrackChangesExporter::export(
            Some(&make_docx(SAMPLE_DOCUMENT_XML, None, false)),
            &[DocxRevisionProposal::with_reason("十日内", "十五日内", "期限调整")],
            AUTHOR,
            DATE,
        )
        .expect("first export");
        let second = DocxTrackChangesExporter::export(
            Some(&first),
            &[DocxRevisionProposal::new("三日内验收", "五日内验收")],
            AUTHOR,
            DATE,
        )
        .expect("second export");
        let (second_archive, second_doc) = exported_doc(&second);
        assert!(second_doc.contains("<w:delText xml:space=\"preserve\">十日内</w:delText>"));
        assert!(second_doc.contains("十五日内"), "first revision kept");
        assert!(second_doc.contains("<w:delText xml:space=\"preserve\">三日内验收</w:delText>"));
        assert!(second_doc.contains("<w:t xml:space=\"preserve\">五日内验收</w:t>"));
        assert!(text_of(&second_archive, "word/comments.xml").contains("期限调整"));

        // DEFLATE without new crates: typed error, never silent corruption.
        let deflated = build_deflated_archive("word/document.xml", SAMPLE_DOCUMENT_XML.as_bytes());
        assert_eq!(
            DocxTrackChangesExporter::export(Some(&deflated), &[], AUTHOR, DATE),
            Err(DocxTrackChangesExporterError::UnsupportedCompressionMethod(8))
        );
    }

    #[test]
    fn error_paths_cover_invalid_archive_unlocatable_overlap_and_nested_revision() {
        assert_eq!(
            DocxTrackChangesExporter::export(Some(&[1, 2, 3]), &[], AUTHOR, DATE),
            Err(DocxTrackChangesExporterError::InvalidArchive)
        );
        let input = make_docx(SAMPLE_DOCUMENT_XML, None, false);
        assert_eq!(
            DocxTrackChangesExporter::export(
                Some(&input),
                &[DocxRevisionProposal::new("不存在的条款", "示例")],
                AUTHOR,
                DATE
            ),
            Err(DocxTrackChangesExporterError::RevisionNotLocatable(0))
        );
        assert_eq!(
            DocxTrackChangesExporter::export(
                Some(&input),
                &[
                    DocxRevisionProposal::new("十日内支付货款。", "十五日内支付货款。"),
                    DocxRevisionProposal::new("支付货款。", "付清货款。"),
                ],
                AUTHOR,
                DATE
            ),
            Err(DocxTrackChangesExporterError::OverlappingRevisions(1))
        );

        let only_types = zip_entries(&[ArchiveEntry::new("[Content_Types].xml", content_types(false).into_bytes())]);
        assert_eq!(
            DocxTrackChangesExporter::export(Some(&only_types), &[], AUTHOR, DATE),
            Err(DocxTrackChangesExporterError::MissingDocumentPart)
        );

        // Nested revision: a second export must not wrap an existing <w:ins> run.
        let first = DocxTrackChangesExporter::export(
            Some(&input),
            &[DocxRevisionProposal::new("十日内", "十五日内")],
            AUTHOR,
            DATE,
        )
        .expect("first export");
        assert_eq!(
            DocxTrackChangesExporter::export(
                Some(&first),
                &[DocxRevisionProposal::new("十五日内", "二十日内")],
                AUTHOR,
                DATE
            ),
            Err(DocxTrackChangesExporterError::OverlappingRevisions(0))
        );
    }
}

