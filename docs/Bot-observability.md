# Optional observability for a future Maintainer Bot

This design is deferred. The Workbench CLI has no Langfuse client or telemetry requirement.

Give the bot a provider-neutral event interface with a disabled default and a local implementation. An explicitly enabled exporter could send an allowlisted record to [Langfuse](https://langfuse.com/docs). Use an opaque trace ID per task, a run ID per agent and parent IDs for delegations or retries. Reference an approved public repository and issue ID. Record provider, model, prompt template version, duration, token counts when available and a bounded failure code.

Compare model or prompt versions on synthetic fixtures using expected outcomes, reviewer scores and latency. Missing usage stays unknown. Reject free text at the export boundary. Exclude source, diffs, tool payloads, credentials, private repository information and raw contributor conversations. Redact before serialization. Test the exporter with synthetic secret markers.

An operator must opt in for each project and destination. Disable SDK content capture and keep local processing available if the exporter fails. Drop failed exports with a local counter. Never delay a decision, retry a model call or change an approval because telemetry is unavailable.
