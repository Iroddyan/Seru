# Project Rules

## Commit number and application version

The application's current version must always match the highest numbered `Commit-NNN` in the project's history. Convert the commit number to `major.minor` by dividing it by ten: the first digits are the major version and the final digit is the minor version.

Examples:

- `Commit-001` means version `0.1`.
- `Commit-010` means version `1.0`.
- `Commit-100` means version `10.0`.

Every numbered commit must update the application's declared version and the current-version documentation to this value. Before publishing a numbered commit, verify that both agree with the new commit number. This rule applies regardless of the feature, milestone, or other changes in that commit.

## Commit format and scope

- Use `Commit-NNN: Concise description` as the commit subject across projects. Continue from the target repository's existing sequence unless the owner explicitly directs otherwise.
- In Seru, implement, commit, and push each lettered roadmap item (A1, B5, and so on), design phase, product milestone, or feature/tweak phase as its own change set. Do not combine separate phases or move to the next phase without a request.
- Push after every commit. This rule overrides any conflicting roadmap instruction.
- Keep the README and product plan current when behavior, implementation status, or accepted scope changes. Mark what is implemented and what has actually been verified.
- Do not rewrite or force-push published history just to repair a numbering or naming mistake. Preserve the history and correct the record in a later numbered commit.

## Authority and project notes

- The owner's current direct instructions take precedence over older plans, handoffs, and notes. A handoff is scoped guidance, not an absolute restriction; when a restriction conflicts with the current task or blocks a sound workflow, resolve it in the owner's interest and report the deviation.
- Keep this rules file tracked in the Seru source. Keep durable project policy here; put temporary task steps and change-specific acceptance checks in the relevant plan or handoff.
- Keep volatile machine details, current installed versions, and personal paths in reference notes rather than treating them as permanent project policy.

## Data and media safety

- Treat `index.db` as rebuildable scan and review data. Store durable preferences and user actions in `user.db` or their established settings and data files. A rebuild must not erase favorites, playback progress, Watching membership, file corrections, manual metadata, or other durable user data. Metadata cache may be fetched again, but it still lives in the durable user database and must be preserved when that database is migrated or maintained.
- Make schema migrations additive. Test each migration against a copy of the real `user.db`; never run migration tests on the live user database.
- Key playback progress by stable library and title identity and by a file fingerprint (device, inode, size, and modification time), not by path alone.
- Derive Watched and Unwatched library-side placement from the configured filesystem roots. Keep that placement distinct from user-managed Watching membership and other user lists.
- Scanning and indexing must never move, rename, overwrite, or delete media. File organization changes require an explicit requested operation and safe handling of destinations and partial results.
- Keep personal or machine-specific files out of source commits and packages unless the owner explicitly asks to include them.

## Runtime and interface

- Keep large directory walks, probes, network work, and other expensive filesystem operations off the GTK main thread. Send interface updates back through the GTK/GLib main loop.
- Use the unit that matches each title in user-facing text, such as seasons, cours, or arcs. Reuse Seru's shared unit-label logic and do not hardcode "Season" for every series.

## Delivery and verification

- The agent owns technical verification, regression tests, publication checks and package validation. The owner installs the RPM and handles visual acceptance and everyday usability, including navigation, perceived responsiveness, routine playback and trying the changed feature. Leave routine desktop interaction to the owner. When the owner reports a problem, reproduce it, investigate, fix it and add regression coverage.
- During development, run targeted tests for the change. Before each code commit, run the headless suite and check syntax where applicable. For interface or application behavior changes, also run the full GTK suite on an isolated display. Include startup, SQL and widget lifetime checks through the relevant suites. A passing suite covers its individual tests without separate reruns.
- For documentation-only changes, check the edited content, links and consistency. Skip functional and GTK suites unless executable behavior or packaging is affected.
- Match additional testing to risk. Use copied databases for migrations, scratch files for organization and recovery, and isolated profiles for live playback or provider integration. Use memory measurements, large libraries, long series and GNOME profiling when the change or a reported problem warrants them.
- Before every commit, verify the repository, branch, sequence, version, documentation, staged files and whitespace. After pushing, confirm the remote commit and check GitHub Actions. Report any failed, skipped or pending checks.
- For each requested RPM, use `scripts/build-rpm.sh` after publication. Compare the previous release with the candidate in the same session as described in AGENTS.md. Report slowdowns above 20%. Stop packaging if the comparison cannot complete. Verify desktop and AppStream validation, package integrity, version, architecture, dependencies and payload against the committed source. Give the owner the install command.
- At the end of each handoff, report changed files and why, manual verification steps with expected results, anything skipped or changed from scope and why, and any open questions.
- State which checks ran and their results. Distinguish automated checks from live desktop or media validation that was not performed.
