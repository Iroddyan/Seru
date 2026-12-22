"""Home Continue actions follow the file on the card, including an unplayed next episode."""
from __future__ import annotations


def target_file(action):
    if not action:
        return None
    return action.next_file if action.kind == "finished_next" else action.current_file


def is_episode(file):
    return bool(file and file.get("item_kind") != "movie" and not file.get("is_movie"))


def state_label(action):
    if not action:
        return ""
    if action.kind == "finished":
        if not is_episode(action.current_file):
            return "Finished"
        if action.series_status == "Caught Up":
            return "Caught up"
        return action.series_status or "Episode finished"
    return {"finished_next": "Up next", "continue": "Resume", "playing": "Playing",
            "paused": "Paused", "unplayed": "Play"}.get(action.kind, "")


def continue_choices(action):
    """Only expose applicable commands. Active players still own their saved position."""
    choices = []
    file = target_file(action)
    if file:
        if action.primary and action.kind != "finished":
            label = "Resume" if action.kind in {"continue", "paused"} else action.primary.label
            choices.append(("play", label))
        if action.kind in {"continue", "playing", "paused", "finished"}:
            choices.append(("restart", "Start over"))
        if action.kind in {"continue", "finished_next"}:
            label = "Mark episode as finished" if is_episode(file) else "Mark movie as finished"
            choices.append(("finish", label))
        if is_episode(file):
            choices.append(("choose", "Choose episode"))
    choices.append(("hide", "Hide from Continue"))
    if file:
        choices.append(("folder", "Show in Folder"))
    return tuple(choices)


def gap_question(action):
    if not action or action.kind != "finished_next" or not action.primary or not action.primary.warning:
        return ""
    warning = action.primary.warning.rstrip(".").replace(" is unavailable", " unavailable")
    warning = warning.replace(" are unavailable", " unavailable")
    return f"{warning} · {action.primary.label}?"
