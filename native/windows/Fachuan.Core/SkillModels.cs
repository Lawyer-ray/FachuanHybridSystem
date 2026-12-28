using System.Text.Json.Serialization;

namespace Fachuan.Core;

// MARK: - Skill list entries vs. detail receipts

/// <summary>
/// Who shadows whom inside a scope chain (element of <c>shadowed</c> and the shape of
/// <c>shadowed_by</c>).
/// </summary>
public sealed class SkillShadowRef
{
    [JsonPropertyName("key")] public string Key { get; set; } = "";
    [JsonPropertyName("scope")] public string Scope { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
}

/// <summary>
/// List row of <c>GET /agent/skills</c> (backend <c>SkillOut</c>).
///
/// <see cref="Effective"/>, <see cref="Shadowed"/> and <see cref="ShadowedBy"/> exist only in the
/// list outlet: they are computed from the whole visible candidate set, which the single-row
/// detail outlet cannot see. Hence <see cref="SkillDetailOut"/> is a separate type rather than a
/// subclass — filling those three with defaults would turn "the server did not compute it" into a
/// silent <c>false</c>. Kept split on purpose: <c>POST /agent/skills</c> answers a
/// <see cref="SkillDetailOut"/> (no <c>effective</c>), so decoding it as <c>SkillOut</c> fails.
/// </summary>
public sealed class SkillOut
{
    [JsonPropertyName("key")] public string Key { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("scope")] public string Scope { get; set; } = "";
    [JsonPropertyName("scope_weight")] public int ScopeWeight { get; set; }
    [JsonPropertyName("source")] public string Source { get; set; } = "";
    [JsonPropertyName("enabled")] public bool Enabled { get; set; }
    [JsonPropertyName("editable")] public bool Editable { get; set; }
    [JsonPropertyName("version")] public int Version { get; set; }
    [JsonPropertyName("status")] public string Status { get; set; } = "";
    [JsonPropertyName("review_status")] public string ReviewStatus { get; set; } = "";
    [JsonPropertyName("review_note")] public string ReviewNote { get; set; } = "";
    [JsonPropertyName("published_version")] public int PublishedVersion { get; set; }
    [JsonPropertyName("has_unpublished_changes")] public bool HasUnpublishedChanges { get; set; }
    [JsonPropertyName("shadowed")] public List<SkillShadowRef> Shadowed { get; set; } = new();
    [JsonPropertyName("effective")] public bool Effective { get; set; }
    [JsonPropertyName("shadowed_by")] public SkillShadowRef? ShadowedBy { get; set; }
    [JsonPropertyName("can_edit")] public bool CanEdit { get; set; }
    [JsonPropertyName("can_submit")] public bool CanSubmit { get; set; }
    [JsonPropertyName("can_review")] public bool CanReview { get; set; }
    [JsonPropertyName("can_archive")] public bool CanArchive { get; set; }
    [JsonPropertyName("can_restore")] public bool CanRestore { get; set; }
    [JsonPropertyName("can_promote")] public bool CanPromote { get; set; }
}

/// <summary>
/// Detail outlet and write receipt of the skills surface (backend <c>SkillDetailOut</c>):
/// <c>GET/POST/PUT/PATCH /agent/skills/{key}</c>, duplicate, submit, review, archive, restore and
/// discard-draft all answer this shape — workspace <see cref="Body"/> plus the same action
/// permissions the list carries, and no <c>effective</c>/<c>shadowed_by</c>.
/// </summary>
public sealed class SkillDetailOut
{
    [JsonPropertyName("key")] public string Key { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("scope")] public string Scope { get; set; } = "";
    [JsonPropertyName("scope_weight")] public int ScopeWeight { get; set; }
    [JsonPropertyName("source")] public string Source { get; set; } = "";
    [JsonPropertyName("enabled")] public bool Enabled { get; set; }
    [JsonPropertyName("editable")] public bool Editable { get; set; }
    [JsonPropertyName("version")] public int Version { get; set; }
    [JsonPropertyName("status")] public string Status { get; set; } = "";
    [JsonPropertyName("review_status")] public string ReviewStatus { get; set; } = "";
    [JsonPropertyName("review_note")] public string ReviewNote { get; set; } = "";
    [JsonPropertyName("published_version")] public int PublishedVersion { get; set; }
    [JsonPropertyName("has_unpublished_changes")] public bool HasUnpublishedChanges { get; set; }
    [JsonPropertyName("shadowed")] public List<SkillShadowRef> Shadowed { get; set; } = new();
    [JsonPropertyName("body")] public string Body { get; set; } = "";
    [JsonPropertyName("can_edit")] public bool CanEdit { get; set; }
    [JsonPropertyName("can_submit")] public bool CanSubmit { get; set; }
    [JsonPropertyName("can_review")] public bool CanReview { get; set; }
    [JsonPropertyName("can_archive")] public bool CanArchive { get; set; }
    [JsonPropertyName("can_restore")] public bool CanRestore { get; set; }
    [JsonPropertyName("can_promote")] public bool CanPromote { get; set; }
}

public sealed class SkillListOut
{
    [JsonPropertyName("skills")] public List<SkillOut> Skills { get; set; } = new();
}

// MARK: - Quota

/// <summary>Per-scope skill counts; <c>by_scope</c> and <c>max_by_scope</c> share this shape.</summary>
public sealed class SkillScopeCounts
{
    [JsonPropertyName("lawyer")] public int Lawyer { get; set; }
    [JsonPropertyName("team")] public int Team { get; set; }
    [JsonPropertyName("law_firm")] public int LawFirm { get; set; }
}

public sealed class SkillQuotaOut
{
    [JsonPropertyName("max_skills")] public int MaxSkills { get; set; }
    [JsonPropertyName("used")] public int Used { get; set; }
    [JsonPropertyName("by_scope")] public SkillScopeCounts ByScope { get; set; } = new();
    [JsonPropertyName("max_by_scope")] public SkillScopeCounts MaxByScope { get; set; } = new();
    [JsonPropertyName("can_create_firm")] public bool CanCreateFirm { get; set; }
    [JsonPropertyName("promotable_scopes")] public List<string> PromotableScopes { get; set; } = new();
}

/// <summary>Today's trial-run allowance (<c>GET /agent/skills/trial-quota</c>).</summary>
public sealed class SkillTrialQuotaOut
{
    [JsonPropertyName("limit")] public int Limit { get; set; }
    [JsonPropertyName("used")] public int Used { get; set; }
    [JsonPropertyName("remaining")] public int Remaining { get; set; }
    [JsonPropertyName("reset_at")] public string ResetAt { get; set; } = "";
}

// MARK: - Runtime content paging

/// <summary>
/// Byte-paged rendered content (<c>GET /agent/skills/resolve/{name}/content</c>).
/// <see cref="TotalBytes"/> and <see cref="NextStart"/> page by bytes, not characters, so a long
/// Chinese skill is not split on a character boundary guess.
/// </summary>
public sealed class SkillContentOut
{
    [JsonPropertyName("key")] public string Key { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("scope")] public string Scope { get; set; } = "";
    [JsonPropertyName("version")] public int Version { get; set; }
    [JsonPropertyName("content")] public string Content { get; set; } = "";
    [JsonPropertyName("start")] public int Start { get; set; }
    [JsonPropertyName("total_bytes")] public int TotalBytes { get; set; }
    [JsonPropertyName("truncated")] public bool Truncated { get; set; }
    [JsonPropertyName("next_start")] public int? NextStart { get; set; }
}

// MARK: - Validation (dry run, nothing persisted)

public sealed class SkillValidateRequest
{
    [JsonPropertyName("name")] public string? Name { get; set; }
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("body")] public string Body { get; set; } = "";
}

public sealed class SkillFieldError
{
    [JsonPropertyName("field")] public string Field { get; set; } = "";
    [JsonPropertyName("message")] public string Message { get; set; } = "";
}

/// <summary>One safety-gate hit; <see cref="Level"/> is <c>hard</c> (blocks publishing) or <c>soft</c>.</summary>
public sealed class SkillSafetyFinding
{
    [JsonPropertyName("code")] public string Code { get; set; } = "";
    [JsonPropertyName("level")] public string Level { get; set; } = "";
    [JsonPropertyName("field")] public string Field { get; set; } = "";
    [JsonPropertyName("message")] public string Message { get; set; } = "";
    [JsonPropertyName("excerpt")] public string Excerpt { get; set; } = "";
}

public sealed class SkillValidateOut
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("errors")] public List<SkillFieldError> Errors { get; set; } = new();
    [JsonPropertyName("preview")] public string Preview { get; set; } = "";
    [JsonPropertyName("safety")] public List<SkillSafetyFinding> Safety { get; set; } = new();
}

// MARK: - Write requests / receipts

/// <summary>
/// <c>POST /agent/skills</c> body (backend <c>SkillCreateIn</c>): defaults to a personal skill.
/// <see cref="TeamId"/> is only meaningful with <c>scope=team</c>.
/// </summary>
public sealed class SkillCreateRequest
{
    [JsonPropertyName("name")] public string? Name { get; set; }
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("body")] public string Body { get; set; } = "";
    [JsonPropertyName("scope")] public string Scope { get; set; } = "lawyer";
    [JsonPropertyName("team_id")] public long? TeamId { get; set; }
}

/// <summary>
/// <c>PUT /agent/skills/{key}</c> body. <see cref="Version"/> is the optimistic lock: a mismatch
/// answers 409 and the caller must reload instead of overwriting. (<c>name</c> is immutable after
/// creation, so it is not part of the update.)
/// </summary>
public sealed class SkillUpdateRequest
{
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("body")] public string Body { get; set; } = "";
    [JsonPropertyName("version")] public int Version { get; set; }
}

/// <summary>Enable/disable body of <c>PATCH /agent/skills/{key}</c> (not a POST).</summary>
public sealed class SkillToggleRequest
{
    [JsonPropertyName("enabled")] public bool Enabled { get; set; }
}

public sealed class SkillToggleReceipt
{
    [JsonPropertyName("key")] public string Key { get; set; } = "";
    [JsonPropertyName("enabled")] public bool Enabled { get; set; }
}

/// <summary>
/// <c>POST /agent/skills/{key}/submit</c> body. A personal skill must name a
/// <see cref="TargetScope"/> to be promoted; <see cref="Name"/> renames while moving because the
/// target layer may already hold the same command name.
/// </summary>
public sealed class SkillSubmitRequest
{
    [JsonPropertyName("target_scope")] public string TargetScope { get; set; } = "";
    [JsonPropertyName("note")] public string Note { get; set; } = "";
    [JsonPropertyName("acknowledged_firm_wide")] public bool AcknowledgedFirmWide { get; set; }
    [JsonPropertyName("name")] public string? Name { get; set; }
    [JsonPropertyName("team_id")] public long? TeamId { get; set; }
}

/// <summary><c>POST /agent/skills/{key}/review</c> body: <see cref="Decision"/> is approve|reject.</summary>
public sealed class SkillReviewRequest
{
    [JsonPropertyName("decision")] public string Decision { get; set; } = "";
    [JsonPropertyName("note")] public string Note { get; set; } = "";
    [JsonPropertyName("acknowledged_firm_wide")] public bool AcknowledgedFirmWide { get; set; }
}

// MARK: - Version diff

public sealed class SkillDiffHunk
{
    [JsonPropertyName("op")] public string Op { get; set; } = "";
    [JsonPropertyName("lines")] public List<string> Lines { get; set; } = new();
}

public sealed class SkillDiffOut
{
    [JsonPropertyName("v1")] public int V1 { get; set; }
    [JsonPropertyName("v2")] public int V2 { get; set; }
    [JsonPropertyName("hunks")] public List<SkillDiffHunk> Hunks { get; set; } = new();
}

// MARK: - Trial run (slow endpoint: a failure still answers 200 with ok=false)

public sealed class SkillTrialRequest
{
    [JsonPropertyName("question")] public string Question { get; set; } = "";
    [JsonPropertyName("backend")] public string Backend { get; set; } = "";
    [JsonPropertyName("mode")] public string Mode { get; set; } = "auto";
}

/// <summary>A tool call that failed during the trial run (message is the first 200 chars only).</summary>
public sealed class SkillToolError
{
    [JsonPropertyName("tool")] public string Tool { get; set; } = "";
    [JsonPropertyName("message")] public string Message { get; set; } = "";
}

public sealed class SkillTrialOut
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("text")] public string Text { get; set; } = "";
    [JsonPropertyName("backend")] public string Backend { get; set; } = "";
    [JsonPropertyName("mode")] public string Mode { get; set; } = "";
    [JsonPropertyName("model")] public string? Model { get; set; }
    [JsonPropertyName("duration_ms")] public long DurationMs { get; set; }
    [JsonPropertyName("skill_key")] public string SkillKey { get; set; } = "";
    [JsonPropertyName("skill_name")] public string SkillName { get; set; } = "";
    [JsonPropertyName("skill_scope")] public string SkillScope { get; set; } = "";
    [JsonPropertyName("skill_version")] public int SkillVersion { get; set; }
    [JsonPropertyName("injected")] public string Injected { get; set; } = "";
    [JsonPropertyName("tool_calls")] public List<string> ToolCalls { get; set; } = new();
    [JsonPropertyName("tool_errors")] public List<SkillToolError> ToolErrors { get; set; } = new();
    [JsonPropertyName("trial_id")] public string TrialId { get; set; } = "";
    [JsonPropertyName("error")] public string Error { get; set; } = "";
}
