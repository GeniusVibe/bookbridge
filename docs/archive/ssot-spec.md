# SSOT and kernel contract

User requests complete SSOT and a core budget of at most1000 physical lines. Count honestly: total code is not reduced merely by moving it into a plugin. Keep metrics for core, builtin feature plugins, reader addons, tests, config and vendor separately. No minification.

Canonical settings remain config.json with validated namespaced data. UI copy belongs to ui.copy or existing component labels, never parallel JS/HTML literals. Template bindings must escape untrusted configuration values. Missing bindings must fail visibly; bootstrap failure copy is a single core exception because config may be unavailable. Dynamic preview_* metadata labels ARE used by app.js and must remain validated; do not infer dead code from literal-only search.

Shared JSON requests, reader chrome, gesture policy, design tokens and plugin catalog rendering each have one implementation. Plugin discovery may normalize distinct runtime schemas; it must not duplicate persisted settings. Engines and third-party runtime allowlists are technical capabilities, not freely configurable executable input.

Kernel owns HTTP security, config validation/storage, extension loading and shared primitives. Feature code belongs to explicit trusted builtin plugins with manifest entry points, dependencies and namespaces; extracted code remains counted as own code. Workspace UI may be a permanently enabled host plugin, with reader addons independently enabled. User/community native code is not sandboxed by this change and must not be advertised as such.

Tests must verify configuration changes propagate to all consumers, missing copy is caught, template injection stays escaped, same-origin/Host protections, enabled/disabled addon behavior, original SHA-256 preservation, reader modes and rollback, library/annotation persistence. Run complete suite and real API checks; real browser access remains denied and must not be bypassed.
