from __future__ import annotations

from fractions import Fraction
from typing import Any

from .safety import ValidationError
from .longform_tools import allowed_media, import_media_item
from .resolve_connection import safe_call


def _range(raw: object, label: str, maximum: int) -> tuple[int, int]:
    if not isinstance(raw, dict):
        raise ValidationError(f"range {label} mancante")
    start, end = raw.get("start_frame"), raw.get("end_frame")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= maximum:
        raise ValidationError(f"range {label} non valido")
    return start, end


def validate_provided_broll(action: dict[str, Any], total_frames: int) -> dict[str, Any]:
    if action.get("type") != "B_ROLL_PROVIDED" or action.get("state") != "APPROVED":
        raise ValidationError("B-roll fornito non approvato")
    if not isinstance(total_frames, int) or total_frames <= 0:
        raise ValidationError("durata timeline non valida")
    asset = str(action.get("asset_path", "")).strip()
    if not asset:
        raise ValidationError("asset B-roll fornito mancante")
    if not str(action.get("reason", "")).strip():
        raise ValidationError("reason B-roll mancante")
    timeline_range = _range(action.get("timeline_range"), "timeline B-roll", total_frames)
    source_range = _range(action.get("source_range"), "sorgente B-roll", 10**9)
    expected_duration = source_range[1] - source_range[0]
    plan = {"asset_path": asset, "timeline_range": timeline_range, "source_range": source_range}
    if "archive_candidate_id" in action:
        numerator = action.get("source_fps_num")
        denominator = action.get("source_fps_den")
        if (type(numerator) is not int or type(denominator) is not int
                or numerator <= 0 or denominator <= 0):
            raise ValidationError("Frequenza sorgente del candidato B-roll non valida")
        source_fps = Fraction(numerator, denominator)
        plan["source_fps"] = source_fps
        expected_duration = round(expected_duration * 30 / source_fps)
    if timeline_range[1] - timeline_range[0] != expected_duration:
        raise ValidationError("durata B-roll sorgente/timeline diversa")
    return plan


def validate_generated_broll(action: dict[str, Any]) -> None:
    del action
    raise ValidationError("B-roll generato bloccato: provider e approvazione locale richiesti")


def apply_provided_broll(resolve: object, project: object, timeline: object, config: Any,
                         action: dict[str, Any], total_frames: int) -> dict[str, Any]:
    """Insert an approved, allowlisted B-roll clip only on the selected provisional timeline."""
    plan = validate_provided_broll(action, total_frames)
    name = str(safe_call(timeline, "GetName") or "")
    if not name.startswith("__ARPHE_VERTICAL_"):
        raise ValidationError("B-roll consentito solo sulla timeline provvisoria Vertical Social")
    asset = allowed_media(plan["asset_path"], config)
    start, end = plan["timeline_range"]
    record_frame = start
    if "archive_candidate_id" in action:
        from .broll_search import get_broll_source
        source, source_fps = get_broll_source(config, action["archive_candidate_id"], *plan["source_range"])
        if source != asset or source_fps != plan["source_fps"]:
            raise ValidationError("Il candidato B-roll non corrisponde al file o alla frequenza approvata")
        target_rate = safe_call(timeline, "GetSetting", "timelineFrameRate")
        if target_rate in (None, ""):
            target_rate = safe_call(project, "GetSetting", "timelineFrameRate")
        try:
            fps = Fraction(str(target_rate))
        except (ValueError, ZeroDivisionError):
            fps = None
        if fps != 30:
            raise ValidationError("Il candidato B-roll richiede una timeline a 30 fps")
        timeline_start = safe_call(timeline, "GetStartFrame")
        if type(timeline_start) is not int:
            raise ValidationError("Inizio della timeline B-roll non verificabile")
        record_frame += timeline_start
    pool = safe_call(project, "GetMediaPool")
    media = import_media_item(resolve, pool, asset) if pool else None
    if media is None:
        raise ValidationError("Import B-roll fornito fallito")
    source_start, source_end = plan["source_range"]
    previous_tracks = safe_call(timeline, "GetTrackCount", "video")
    if type(previous_tracks) is not int or previous_tracks < 0:
        raise ValidationError("Numero tracce video B-roll non verificabile")
    if not safe_call(timeline, "AddTrack", "video"):
        raise ValidationError("Creazione traccia B-roll fallita")
    track = previous_tracks + 1
    if safe_call(timeline, "GetTrackCount", "video") != track:
        raise ValidationError("Impossibile identificare la nuova traccia B-roll")
    appended = safe_call(pool, "AppendToTimeline", [{"mediaPoolItem": media, "startFrame": source_start,
                                                     "endFrame": source_end, "recordFrame": record_frame,
                                                     "mediaType": 1, "trackIndex": track}]) or []
    valid = (isinstance(appended, (list, tuple)) and len(appended) == 1
             and safe_call(appended[0], "GetDuration") == end - start)
    if valid and "archive_candidate_id" in action:
        valid = safe_call(appended[0], "GetStart") == record_frame
    if not valid:
        if (not safe_call(timeline, "DeleteTrack", "video", track)
                or safe_call(timeline, "GetTrackCount", "video") != previous_tracks):
            raise ValidationError("Inserimento B-roll fallito: ripristino della nuova traccia fallito")
        raise ValidationError("Read-back B-roll non corrisponde al piano; nuova traccia rimossa")
    return {"ok": True, "timeline": name, "track_index": track,
            "timeline_range": [start, end], "source_range": [source_start, source_end]}
