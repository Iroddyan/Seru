"""Viewing progress across all story units, separate from the current file clock."""
from dataclasses import dataclass

from ..metadata.episode_coverage import Policy, episode_coverage


@dataclass(frozen=True)
class SeriesProgress:
    watched: int
    total: int
    verified: bool
    final: bool | None
    uncertain: bool

    @property
    def fraction(self):
        return self.watched / self.total if self.total else 0.0

    @property
    def status(self):
        if self.verified and self.final is not None and self.total and self.watched == self.total:
            return "Finished" if self.final else "Caught Up"
        return None

    @property
    def caption(self):
        if not self.total:
            return "Episode total unknown"
        scope = "Episodes" if self.verified else "Local episodes"
        text = f"{scope} watched · {self.watched}/{self.total}"
        if self.verified:
            return f"{text} · {100 * self.watched // self.total}%"
        if self.uncertain:
            return text + " · Check numbering"
        return text


def series_progress(library, key, files, completed_ids, payload):
    policy = files[0].get("coverage_policy", Policy())
    report = episode_coverage(library, key, files, policy, payload, completed_ids=completed_ids)
    uncertain = bool(report.uncertain or any(row.get("title_needs_review") for row in files))
    verified = report.verified and not uncertain
    total = report.total if verified else sum(len(unit.present) for unit in report.units)
    final = None if report.release_status_unknown else report.final
    return SeriesProgress(sum(unit.watched for unit in report.units), total, verified, final, uncertain)
