"""Plain-language descriptions of recorded fixture evidence only."""

ACTIONS = {
    "fixture.gate.read": "Read a file in the scratch copy",
    "fixture.gate.edit": "Edit a file in the scratch copy",
    "fixture.gate.unsupported": "Unsupported process request",
    "fixture.gate.unknown": "Unrecognized fixture action",
    "fixture.normalize_whitespace.v1": "Apply the signed whitespace fix to the fixture",
}

REASONS = {
    "unexpected_response": "The response differed from the expected script.",
    "mixed_tools": "A read and an unsupported process request arrived together. Both were withheld.",
    "policy_denied": "The policy did not permit this step.",
    "check_failed": "A required check failed.",
    "disconnected": "Review input or the controller connection closed.",
    "timeout": "The time limit elapsed.",
    "rejected": "The controller reported a rejection.",
    "invalid": "The confirmation phrase did not match.",
    "unavailable": "Review was unavailable.",
    "invalid_authorization": "The signature or controller check failed.",
    "enrollment_changed": "The reviewer enrollment changed.",
    "session_expired": "The session was outside its time window.",
}

EVENTS = {
    "gate_authorized": "The gate authorized the request.",
    "gate_delivered": "The gate delivered the request.",
    "gate_delivery_unknown": "Delivery is uncertain. Execution is unconfirmed.",
    "tool_reported_success": "The tool reported success.",
    "tool_reported_error": "The tool reported an error.",
    "effect_edit_matched": "File check confirmed the expected scratch edit and an unchanged original.",
    "effect_unchanged": "File check found the original and scratch files unchanged.",
    "effect_mismatch": "File check found a mismatch with the expected state.",
    "effect_unavailable": "The file check could not verify the outcome.",
    "requested": "The controller requested a signed review.",
    "approved": "The controller approved the signed request.",
    "applied": "The controller applied and verified the fixture edit.",
    "failed": "The edit attempt failed. The final file state is uncertain.",
    "stopped": "The controller stopped before attempting the edit.",
    "observed_before": "At the time of observation, the file matched the original content.",
    "observed_after": "At the time of observation, the file matched the proposed content.",
    "observed_conflict": "At the time of observation, the file matched neither version.",
    "observed_unavailable": "At the time of observation, the file could not be verified.",
}

REFUSALS = {
    **REASONS,
    "expired": "The approval window expired.",
    "invalid_signature": "The signature check failed.",
    "changed": "The proposal or fixture changed.",
}

INCOMPLETE = {
    "gate_authorized": "Delivery is unconfirmed.",
    "gate_delivered": "No tool result was recorded.",
    "tool_reported_success": "No independent file check was recorded.",
    "tool_reported_error": "No independent file check was recorded.",
    "requested": "No review decision was recorded.",
    "approved": "No edit outcome was recorded.",
}


def describe(rows):
    """Render a nonempty single-action lookup without echoing stored free text."""
    title = ACTIONS.get(rows[0]["action"], "Unknown fixture action")
    return "\n".join([title, *_evidence(rows)])


def _evidence(rows):
    lines = []
    for row in rows:
        event = row["event"]
        if event == "gate_blocked":
            reason = REASONS.get(row["block_reason"], "The reason is unknown.")
            lines.append("The gate blocked the request. " + reason)
        elif event in REFUSALS:
            lines.append("Review ended without approval. " + REFUSALS[event])
        else:
            lines.append(
                EVENTS.get(event, "Unrecognized event. Check the recorded evidence.")
            )
    last = rows[-1]["event"]
    if last in INCOMPLETE:
        lines.append("Incomplete history. " + INCOMPLETE[last])
    if last.startswith("observed_"):
        lines.append("The observation cannot establish who changed the file.")
    return lines


def recent_entry(row):
    """Show the latest evidence and keep prior tool failures visible."""
    title = ACTIONS.get(row["action"], "Unknown fixture action")
    evidence = " ".join(_evidence([row]))
    if row["tool_error"] and row["event"].startswith("effect_"):
        evidence = EVENTS["tool_reported_error"] + " " + evidence
    return f"{row['recorded_at']}  {row['request_id']}\n  {title} — {evidence}"
