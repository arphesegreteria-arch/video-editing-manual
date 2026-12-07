"""Small, silent previews of an indexed CFR source segment, independent of Resolve."""
from __future__ import annotations

from fractions import Fraction
from io import BytesIO
from pathlib import Path

from .safety import ValidationError


MAX_SAMPLES = 16
MAX_SIDE = 192
MAX_PREVIEW_BYTES = 640 * 1024


def _sample_frames(start: int, end: int, fps: Fraction) -> list[int]:
    count = end - start
    if count == 1:
        return [start]
    # About six images per second, including both ends of the interval [start, end).
    samples = min(count, MAX_SAMPLES, max(2, round(count * 6 / fps)))
    return [start + i * (count - 1) // (samples - 1) for i in range(samples)]


def _frame_image(frame, sample_aspect_ratio):
    width = frame.width * (sample_aspect_ratio or 1)
    height = frame.height
    scale = min(1, MAX_SIDE / max(width, height))
    image = frame.to_image(width=max(1, round(width * scale)), height=max(1, round(height * scale)))
    rotation = getattr(frame, 'rotation', 0)
    if rotation:
        image = image.rotate(rotation, expand=True)
        image.thumbnail((MAX_SIDE, MAX_SIDE))
    return image.quantize(colors=64)


def _decode_samples(container, stream, samples: list[int], fps: Fraction) -> list:
    time_base = stream.time_base
    if not time_base or stream.average_rate != fps:
        raise ValidationError("La frequenza della sorgente B-roll è cambiata: rigenerare l’indice")
    origin = stream.start_time or 0
    origin_seconds = origin * time_base
    images = []
    # Dense selections use one decode pass. Long selections seek to each sample's keyframe.
    sparse = (samples[-1] - samples[0]) > 12 * fps
    for group in ([[n] for n in samples] if sparse else [samples]):
        target = iter(group)
        wanted = next(target)
        container.seek(origin + int(wanted / (fps * time_base)), stream=stream, backward=True)
        for frame in container.decode(stream):
            if frame.pts is None or frame.time_base is None:
                raise ValidationError("Sorgente B-roll priva di timestamp video")
            position = round((frame.pts * frame.time_base - origin_seconds) * fps)
            if position < wanted:
                continue
            if position > wanted:
                raise ValidationError("Fotogramma di anteprima assente nella sorgente B-roll")
            images.append(_frame_image(frame, stream.sample_aspect_ratio))
            wanted = next(target, None)
            if wanted is None:
                break
        if wanted is not None:
            raise ValidationError("Il segmento B-roll supera la durata della sorgente")
    return images


def preview_gif(path: Path, start_frame: int, end_frame: int, fps: Fraction) -> bytes:
    """Return a bounded GIF for an exclusive, source-relative frame range at the indexed rate."""
    if (type(start_frame) is not int or type(end_frame) is not int
            or not 0 <= start_frame < end_frame or not isinstance(fps, Fraction) or fps <= 0):
        raise ValidationError("Intervallo o frequenza di anteprima B-roll non validi")
    try:
        import av
        from PIL import Image  # noqa: F401 - required by VideoFrame.to_image
    except ImportError as exc:
        raise ValidationError("Installare le dipendenze B-roll per generare l’anteprima") from exc

    samples = _sample_frames(start_frame, end_frame, fps)
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                raise ValidationError("Il file B-roll non contiene una traccia video")
            images = _decode_samples(container, container.streams.video[0], samples, fps)
    except (OSError, av.FFmpegError) as exc:
        raise ValidationError("Impossibile decodificare il segmento B-roll") from exc

    intervals = zip(samples, samples[1:] + [end_frame])
    # GIF stores delays as centiseconds. Use absolute boundaries to avoid accumulating drift.
    delays = [10 * max(1, round((b - start_frame) * 100 / fps)
                        - round((a - start_frame) * 100 / fps)) for a, b in intervals]
    out = BytesIO()
    images[0].save(out, format="GIF", save_all=True, append_images=images[1:],
                   duration=delays, loop=0, optimize=False)
    if out.tell() > MAX_PREVIEW_BYTES:
        raise ValidationError("Anteprima B-roll troppo grande")
    return out.getvalue()
