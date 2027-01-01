# Architecture and limitations

## Implemented in the package

The [CLI](../README.md) registers a workspace and stores its owner, session identifiers and mandate revisions in local SQLite. A policy decision checks the requested operation, identity, scope and remaining budget. The broker must receive a committed decision before delivery. A missing result stays unknown.

A reviewed edit can change a disposable copy. The controller checks the original, the decision and the resulting copy, then discards that copy. A verified scratch result does not mean a workspace file changed. The separate Linux diagnostic executes two built-in cases and waits for one child per case.

See the [module map](Start-here.md#find-the-code) and [security reporting policy](../SECURITY.md).

## Experimental

The [trial matrix](Phase-0.md#adapter-coverage-decision) covers specific versions, scripted provider responses and synthetic files. A failed hook exposed a synthetic marker. The restricted broker has separate evidence. General command isolation, complete descendant tracking and universal network mediation remain unverified.

## Planned

See the [roadmap](Roadmap.md) for open design decisions. The [possible bot integration](Bot-observability.md) is separate from the CLI. CI scores, coverage reports and dependency scans describe development practices. They do not certify live protection.
