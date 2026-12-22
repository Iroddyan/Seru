# Seru development workflow

Read PROJECT_RULES.md and SERU_PRODUCT_PLAN.md before working on Seru.

## Verification responsibilities

- Follow the delivery and verification rules in PROJECT_RULES.md. Run targeted
  tests during development, the headless suite before code commits and the
  full isolated GTK suite for UI or behavior changes. Reuse suite coverage
  for startup, query counts and widget lifetime. Check documentation-only
  edits for accuracy and consistency.
- Keep technical testing with the agent. Scope migrations, live integrations,
  recovery tests and profiling to relevant changes or reported problems.
  Use isolated data and protect the owner's media.
- Check numbering, version, staged changes and whitespace before committing.
  Verify the remote revision and CI after pushing. For requested packages,
  validate the RPM and provide its install command.
- The owner installs releases, checks appearance and judges everyday usability.
  Suggest a short check of the changed feature and expected result. Leave
  routine visual checks, navigation and normal playback to the owner.
  Investigate reported issues and add regression tests.

## Performance guardrails

- Load only the restored page at startup. Leave unopened pages unloaded until
  navigation reaches them. Setup, theme changes, scans, filter signals and
  playback notifications must respect this rule.
- Never query once per title on a list page. Fetch data in batches, preserve
  ordering and add a statement-count test when changing retrieval. Existing
  SQL ceilings capture legacy costs. Lower them after improvements and explain
  any necessary increases in review.
- Signal handlers must allow discarded widgets to be freed. Use the emitter,
  weak references or explicit disconnection. Test native widget lifetime with
  GObject weak references after replacement while the owning page stays alive.
- Before every RPM use scripts/build-rpm.sh. Compare the last release and
  committed candidate on the same display in one session. Report every
  median over 20% slower, including launch, first visits and returns. Preserve
  the report for review. A failed comparison must stop packaging.
- Keep scripts/performance/baseline.json tied to a verified release. Refresh
  its commit and measurements after release for other checkouts. Never use
  historical timings as the denominator for a new release comparison.
