"""Build the workstation-local visual B-roll index. No Resolve or network calls."""
from __future__ import annotations

from contextlib import closing
from fractions import Fraction
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from .longform_tools import MEDIA_EXTENSIONS
from .safety import ValidationError


DB_FILENAME = "broll_archive.sqlite3"
SEGMENT_SECONDS = 4
DIMENSION = 512
SAMPLING_REVISION = "cfr-4s-3frames-mean-v1"


class UnsupportedFootage(ValueError):
    """The source cannot supply a reliable frame-accurate picture range."""


def snapshot_fingerprint(directory: Path) -> str:
    directory = directory.expanduser().resolve(strict=True)
    if not (directory / "modules.json").is_file():
        raise ValidationError(f"Snapshot Sentence Transformers incompleto: {directory}")
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if any(part.startswith(".") for part in relative.parts) or not path.is_file():
            continue
        stat = path.stat()
        digest.update(json.dumps([relative.as_posix(), stat.st_size, stat.st_mtime_ns]).encode())
    return digest.hexdigest()


@lru_cache(maxsize=2)
def _load_encoder(directory: Path, fingerprint: str):
    # The fingerprint invalidates the process cache if the snapshot is replaced in place.
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as error:
        raise ValidationError("Installare requirements-broll.txt nell'ambiente Python del bridge") from error
    return SentenceTransformer(str(directory), local_files_only=True, trust_remote_code=False)


def _unit(vector):
    import numpy as np
    vector = np.asarray(vector, dtype="<f4")
    norm = float(np.linalg.norm(vector))
    if vector.shape != (DIMENSION,) or not np.isfinite(norm) or norm <= 0:
        raise ValidationError("Embedding CLIP non valido: verificare gli snapshot immagine e testo")
    return np.asarray(vector / norm, dtype="<f4")


def encode_query(text: str, text_model_path: Path):
    path = text_model_path.expanduser().resolve(strict=True)
    model = _load_encoder(path, snapshot_fingerprint(path))
    return _unit(model.encode([text], convert_to_numpy=True, show_progress_bar=False)[0])


def _encode_samples(model, samples):
    import numpy as np
    vectors = model.encode(samples, convert_to_numpy=True, show_progress_bar=False,
                           normalize_embeddings=True)
    return _unit(np.mean(vectors, axis=0)).tobytes()


def _segments(path: Path):
    import av
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise UnsupportedFootage("nessuna traccia video")
        stream = container.streams.video[0]
        if not stream.average_rate or stream.average_rate <= 0:
            raise UnsupportedFootage("frame rate sorgente assente")
        fps = Fraction(stream.average_rate)
        segment_frames = max(1, round(SEGMENT_SECONDS * fps))
        # One image from each third. Even a very short final segment has a sample.
        sample_offsets = {0, segment_frames // 3, 2 * segment_frames // 3}
        start = count = 0
        origin = previous = None
        samples = []
        for frame in container.decode(stream):
            if frame.pts is None or not frame.time_base:
                raise UnsupportedFootage("timecode video mancante")
            clock = frame.pts * Fraction(frame.time_base)
            if origin is None:
                origin = clock
            # Integer timestamps may round by one tick, e.g. 30 fps in Matroska.
            tolerance = min(Fraction(frame.time_base), Fraction(2, 5) / fps)
            if ((previous is not None and clock <= previous)
                    or abs(clock - origin - count / fps) > tolerance):
                raise UnsupportedFootage("sorgente a frame rate variabile o discontinuità nei timecode")
            previous = clock
            if count - start in sample_offsets:
                image = frame.to_image()
                image.thumbnail((512, 512))
                if frame.rotation:
                    image = image.rotate(frame.rotation, expand=True)
                samples.append(image)
            count += 1
            if count - start == segment_frames:
                yield start, count, fps, samples
                start = count
                samples = []
        if samples:
            yield start, count, fps, samples
        if not count:
            raise UnsupportedFootage("nessun fotogramma decodificabile")


def _raise_walk_error(error):
    raise error


def _source_paths(folder: Path):
    for directory, _, filenames in os.walk(folder, onerror=_raise_walk_error):
        for name in sorted(filenames):
            path = Path(directory) / name
            if path.suffix.casefold() not in MEDIA_EXTENSIONS or path.is_symlink():
                continue
            resolved = path.resolve(strict=True)
            if resolved.is_relative_to(folder) and resolved.is_file():
                yield resolved


def _init_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS segments (
        id TEXT PRIMARY KEY, path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
        fps_num INTEGER NOT NULL, fps_den INTEGER NOT NULL, start_frame INTEGER NOT NULL,
        end_frame INTEGER NOT NULL, embedding BLOB NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS segments_by_path ON segments(path)")


def build_index(config, folder: Path, image_model_path: Path, text_model_path: Path) -> dict:
    import av
    folder = folder.expanduser().resolve(strict=True)
    roots = [root.resolve() for root in config.media_roots]
    if not folder.is_dir() or not any(folder.is_relative_to(root) for root in roots):
        raise ValidationError("L'archivio B-roll deve essere una cartella dentro media_roots")

    image_model_path = image_model_path.expanduser().resolve(strict=True)
    text_model_path = text_model_path.expanduser().resolve(strict=True)
    image_key = snapshot_fingerprint(image_model_path)
    text_key = snapshot_fingerprint(text_model_path)
    pairing = hashlib.sha256(f"{image_key}:{text_key}:{SAMPLING_REVISION}".encode()).hexdigest()
    metadata = {"schema_version": "1", "archive_root": str(folder), "models_fingerprint": pairing,
                "text_model_path": str(text_model_path), "text_model_fingerprint": text_key}
    db_path = config.state_path.parent / DB_FILENAME
    db_path.parent.mkdir(parents=True, exist_ok=True)
    report = {"indexed": 0, "reused": 0, "skipped": [], "segments": 0}

    with closing(sqlite3.connect(db_path, timeout=5)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("BEGIN IMMEDIATE")  # Readers keep their previous snapshot until commit.
        _init_schema(db)
        previous_meta = dict(db.execute("SELECT key, value FROM metadata"))
        if previous_meta and previous_meta.get("schema_version") != "1":
            raise ValidationError("Versione indice incompatibile")
        if previous_meta != metadata:
            # Verify text and image model availability before replacing any existing catalogue.
            encode_query("inquadratura", text_model_path)
            _load_encoder(image_model_path, image_key)
            db.execute("DELETE FROM segments")
        previous_files = {path: (size, mtime) for path, size, mtime in
                          db.execute("SELECT DISTINCT path, size, mtime_ns FROM segments")}
        for source in _source_paths(folder):
            path = str(source)
            stat = source.stat()
            revision = (stat.st_size, stat.st_mtime_ns)
            if previous_files.pop(path, None) == revision:
                report["reused"] += 1
                continue
            db.execute("DELETE FROM segments WHERE path = ?", (path,))
            model = _load_encoder(image_model_path, image_key)
            db.execute("SAVEPOINT one_source")
            try:
                for start, end, fps, samples in _segments(source):
                    identity = [path, *revision, fps.numerator, fps.denominator, start, end, pairing]
                    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
                    db.execute("INSERT INTO segments VALUES (?,?,?,?,?,?,?,?,?)",
                               (key, path, *revision, fps.numerator, fps.denominator, start, end,
                                _encode_samples(model, samples)))
                after = source.stat()
                if (after.st_size, after.st_mtime_ns) != revision:
                    raise UnsupportedFootage("file modificato durante l'indicizzazione")
                report["indexed"] += 1
            except (UnsupportedFootage, av.FFmpegError) as error:
                db.execute("ROLLBACK TO one_source")
                report["skipped"].append({"file": str(source.relative_to(folder)), "reason": str(error)})
            db.execute("RELEASE one_source")
        db.executemany("DELETE FROM segments WHERE path = ?", ((path,) for path in previous_files))
        db.executemany("INSERT OR REPLACE INTO metadata VALUES (?,?)", metadata.items())
        report["segments"] = db.execute("SELECT count(*) FROM segments").fetchone()[0]
    return report
