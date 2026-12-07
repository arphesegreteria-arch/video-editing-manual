"""Read the local visual index and prepare a chosen excerpt for Vertical Social."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from fractions import Fraction
import hashlib
from pathlib import Path
import sqlite3

from .broll_visual import DB_FILENAME, SEGMENT_SECONDS
from .config import CreativeConfig
from .longform_tools import allowed_media
from .safety import ValidationError
from .vertical_social_broll import validate_provided_broll


_VERTICAL_FPS = 30
_MAX_TIMELINE_FRAMES = SEGMENT_SECONDS * _VERTICAL_FPS


def _timeline_frames(native_frames: int, source_fps: Fraction) -> int:
    return round(native_frames * _VERTICAL_FPS / source_fps)


@contextmanager
def _open_index(config: CreativeConfig):
    path = config.state_path.parent / DB_FILENAME
    if not path.is_file():
        raise ValidationError("Indice B-roll assente: indicizzare prima la cartella B-roll")
    try:
        # Keep metadata and segments on a single snapshot even during a local reindex.
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            metadata = dict(db.execute("SELECT key, value FROM metadata"))
            if metadata.get("schema_version") != "1":
                raise ValidationError("Versione indice B-roll non supportata")
            yield db, metadata
    except sqlite3.Error as exc:
        raise ValidationError(f"Indice B-roll illeggibile: {exc}") from exc


def _current_source(config: CreativeConfig, row: sqlite3.Row, archive_root: Path) -> Path:
    try:
        path = allowed_media(row["path"], config)
        stat = path.stat()
    except (OSError, RuntimeError, ValidationError) as exc:
        raise ValidationError("Filmato B-roll rimosso o fuori dalle cartelle consentite") from exc
    if not archive_root.is_absolute() or not path.is_relative_to(archive_root):
        raise ValidationError("Filmato esterno alla cartella B-roll indicizzata")
    if path != Path(row["path"]) or (stat.st_size, stat.st_mtime_ns) != (row["size"], row["mtime_ns"]):
        raise ValidationError("Filmato B-roll modificato: aggiornare l'indice e ripetere la ricerca")
    return path


@dataclass(frozen=True)
class _Match:
    candidate_id: str
    path: Path
    start: int
    end: int
    score: float
    fps: Fraction

    def overlaps(self, other: _Match) -> bool:
        return self.path == other.path and self.start < other.end and other.start < self.end


def search_broll(config: CreativeConfig, query: str, duration_frames: int, limit: int = 3) -> list[dict]:
    """Rank shots by visual similarity. Duration is in timeline frames, results are in source frames."""
    import numpy as np
    from .broll_visual import encode_query, snapshot_fingerprint

    if not isinstance(query, str) or not query.strip():
        raise ValidationError("Descrivere l'inquadratura da cercare")
    if type(duration_frames) is not int or not 1 <= duration_frames <= _MAX_TIMELINE_FRAMES:
        raise ValidationError(f"La durata B-roll deve essere compresa fra 1 e {_MAX_TIMELINE_FRAMES} fotogrammi a 30 fps")
    if type(limit) is not int or not 1 <= limit <= 3:
        raise ValidationError("Richiedere da uno a tre candidati B-roll")

    with _open_index(config) as (db, metadata):
        archive_root = Path(metadata.get("archive_root", ""))
        model = Path(metadata.get("text_model_path", ""))
        if not model.is_absolute() or not metadata.get("models_fingerprint"):
            raise ValidationError("Modello di ricerca assente nell'indice B-roll")
        rows = db.execute("""
            SELECT * FROM segments
            WHERE fps_den > 0 AND fps_num > 0 AND start_frame >= 0 AND end_frame > start_frame
        """)
        matches = []
        current_paths = {}
        query_vector = None
        for row in rows:
            fps = Fraction(row["fps_num"], row["fps_den"])
            native_frames = round(duration_frames * fps / _VERTICAL_FPS)
            if (not 1 <= native_frames <= row["end_frame"] - row["start_frame"]
                    or _timeline_frames(native_frames, fps) != duration_frames):
                continue
            identity = (row["path"], row["size"], row["mtime_ns"])
            if identity not in current_paths:
                try:
                    current_paths[identity] = _current_source(config, row, archive_root)
                except ValidationError:
                    current_paths[identity] = None
            path = current_paths[identity]
            if path is None:
                continue
            if query_vector is None:
                if metadata.get("text_model_fingerprint") != snapshot_fingerprint(model):
                    raise ValidationError("Modello B-roll cambiato: ricostruire l'indice")
                query_vector = encode_query(query.strip(), model)
            embedding = np.frombuffer(row["embedding"], dtype="<f4")
            if embedding.shape != query_vector.shape:
                raise ValidationError("Dimensione vettori B-roll incompatibile: ricostruire l'indice")
            score = float(np.dot(embedding, query_vector))
            if not np.isfinite(score):
                raise ValidationError("Vettore B-roll non valido")
            start = (row["start_frame"] + row["end_frame"] - native_frames) // 2
            matches.append(_Match(row["id"], path, start, start + native_frames, score, fps))

    # Prefer different shots when scores are close; never offer overlapping cuts of the same shot.
    matches.sort(key=lambda hit: hit.candidate_id)
    selected: list[_Match] = []
    used_paths: set[Path] = set()
    while matches and len(selected) < limit:
        best = max(matches, key=lambda hit: hit.score - (0.025 if hit.path in used_paths else 0))
        selected.append(best)
        used_paths.add(best.path)
        matches = [hit for hit in matches if not hit.overlaps(best)]
    return [{"candidate_id": hit.candidate_id, "filename": hit.path.name,
             "start_frame": hit.start, "end_frame": hit.end, "fps": str(hit.fps),
             "fps_num": hit.fps.numerator, "fps_den": hit.fps.denominator,
             "timeline_duration_frames": duration_frames,
             "similarity": round(hit.score, 5)} for hit in selected]


def get_broll_source(config: CreativeConfig, candidate_id: str, start_frame: int,
                     end_frame: int) -> tuple[Path, Fraction]:
    """Resolve a candidate again at preview/selection time; caller never supplies a filesystem path."""
    if not isinstance(candidate_id, str) or not candidate_id:
        raise ValidationError("Identificativo candidato B-roll mancante")
    if type(start_frame) is not int or type(end_frame) is not int or not 0 <= start_frame < end_frame:
        raise ValidationError("Intervallo sorgente B-roll non valido")
    with _open_index(config) as (db, metadata):
        row = db.execute("SELECT path, size, mtime_ns, fps_num, fps_den, start_frame, end_frame "
                         "FROM segments WHERE id = ?", (candidate_id,)).fetchone()
        if row is None:
            raise ValidationError("Candidato B-roll scaduto o sconosciuto: ripetere la ricerca")
        if row["fps_den"] <= 0 or row["fps_num"] <= 0:
            raise ValidationError("Frequenza della sorgente B-roll indicizzata non valida")
        if start_frame < row["start_frame"] or end_frame > row["end_frame"]:
            raise ValidationError("Intervallo esterno al segmento B-roll indicizzato")
        return _current_source(config, row, Path(metadata.get("archive_root", ""))), Fraction(
            row["fps_num"], row["fps_den"])


def prepare_broll_selection(config: CreativeConfig, candidate_id: str, start_frame: int,
                            end_frame: int, timeline_start_frame: int, reason: str) -> dict:
    """Prepare a plan item after an explicit selection. The caller still submits the normal edit plan."""
    if type(timeline_start_frame) is not int or timeline_start_frame < 0:
        raise ValidationError("Inizio timeline B-roll non valido")
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError("Indicare il motivo della scelta B-roll")
    path, fps = get_broll_source(config, candidate_id, start_frame, end_frame)
    timeline_duration = _timeline_frames(end_frame - start_frame, fps)
    if not 1 <= timeline_duration <= _MAX_TIMELINE_FRAMES:
        raise ValidationError(f"Il segmento deve durare da 1 a {_MAX_TIMELINE_FRAMES} fotogrammi in timeline")
    timeline_end = timeline_start_frame + timeline_duration
    identity = f"{candidate_id}:{start_frame}:{end_frame}:{timeline_start_frame}"
    action = {
        "action_id": "broll-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20],
        "archive_candidate_id": candidate_id,
        "type": "B_ROLL_PROVIDED",
        "phase": "PROVISIONAL_EDIT",
        "state": "APPROVED",
        "reason": reason.strip(),
        "asset_path": str(path),
        "source_fps_num": fps.numerator,
        "source_fps_den": fps.denominator,
        "source_range": {"start_frame": start_frame, "end_frame": end_frame},
        "timeline_range": {"start_frame": timeline_start_frame, "end_frame": timeline_end},
    }
    validate_provided_broll(action, timeline_end)
    return action
