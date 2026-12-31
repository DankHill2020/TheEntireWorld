"""Decode local footage and measure visible color landmarks for Blender animation."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from pathlib import Path


@dataclass
class VideoMocapExtractionResult:
    video_path: str
    duration_seconds: float
    fps: float
    total_frames: int
    facial_mocap_detected: bool = False
    body_mocap_detected: bool = False
    blendshapes_extracted: list[str] = field(default_factory=list)
    skeletal_joints: list[str] = field(default_factory=list)
    export_formats_available: list[str] = field(default_factory=list)
    ue5_livelink_ready: bool = False
    # Normalized image coordinates, origin at lower left, one entry per video frame.
    marker_track: list[dict] = field(default_factory=list)
    image_size: tuple[int, int] = (0, 0)

    def to_dict(self):
        return asdict(self)


def extract_mocap_from_video(video_path: str, *, marker_rgb=None, tolerance=40) -> VideoMocapExtractionResult:
    """Decode the clip at its nominal frame rate. An optional uniquely colored marker yields a 2D track."""
    markers = {} if marker_rgb is None else {"marker":marker_rgb}
    take,tracks = measure_video_markers(video_path,markers,tolerance=tolerance)
    take.marker_track = tracks.get("marker",[])
    return take


def _marker_center(mask, name, frame):
    import numpy as np
    from PIL import Image, ImageDraw

    height, width = mask.shape
    y, x = np.nonzero(mask)
    error = f"Missing or ambiguous {name!r} marker at frame {frame}"
    if len(x) < 3 or len(x) > width * height * .15:
        raise ValueError(error)
    left, top = int(x.min()), int(y.min())
    region = mask[top:int(y.max()) + 1, left:int(x.max()) + 1]
    if len(x) < .5 * region.size:
        raise ValueError(error)
    if len(x) < region.size:
        # Two nearby same-colored objects can occupy a dense rectangle together.
        # Only accept a single connected region as one landmark.
        components = Image.fromarray(region.astype("uint8"))
        ImageDraw.floodfill(components, (int(x[0])-left, int(y[0])-top), 2)
        if 1 in np.asarray(components):
            raise ValueError(error)
    return {"frame":frame, "x":(float(x.mean()) + .5)/width, "y":1-(float(y.mean()) + .5)/height}


def measure_video_markers(video_path, markers, *, tolerance=40):
    """Decode once for all named landmarks. Return complete tracks before editing any host data."""
    source = Path(video_path)
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.lower() not in {".mp4",".mov",".avi",".webm",".mkv",".m4v"}:
        raise ValueError("Choose a local MP4, MOV, AVI, WebM, MKV or M4V video")
    if not isinstance(markers, dict) or len(markers) > 16:
        raise ValueError("Specify at most 16 distinct named markers")
    for name, color in markers.items():
        if not isinstance(name, str) or not 1 <= len(name.encode("utf8")) <= 55:
            raise ValueError("Marker names must be 1–55 UTF-8 bytes")
        if not isinstance(color, (list, tuple)) or len(color) != 3 or any(type(c) is not int or not 0 <= c <= 255 for c in color):
            raise ValueError("A marker needs three integer RGB channels in 0–255")
    if type(tolerance) is not int or not 0 <= tolerance <= 100:
        raise ValueError("Choose a color tolerance in 0–100")
    colors=list(markers.values())
    if any(max(abs(a-b) for a,b in zip(first,second))<=2*tolerance
           for i,first in enumerate(colors) for second in colors[i+1:]):
        raise ValueError("Marker color tolerances overlap")
    import imageio_ffmpeg
    import numpy as np
    reader = imageio_ffmpeg.read_frames(str(source), pix_fmt="rgb24", input_params=["-protocol_whitelist","file,pipe"],
        output_params=["-vf","scale='min(640,iw)':'min(640,ih)':force_original_aspect_ratio=decrease"])
    try:
        meta = next(reader)
        width,height = meta["size"]
        fps = float(meta["fps"])
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError("Could not determine the frame rate")
        tracks = {name:[] for name in markers}
        count = 0
        for count, frame in enumerate(reader,1):
            if not tracks: continue
            if count > 7200:
                raise ValueError("Split marker animation into takes of at most 7,200 frames")
            pixels = np.frombuffer(frame,np.uint8).reshape(height,width,3)
            # Per-channel comparisons avoid uint8 overflow and a full-frame float copy.
            for name,marker_rgb in markers.items():
                match = np.ones((height,width),bool)
                for i,value in enumerate(marker_rgb):
                    match &= pixels[:,:,i] >= max(0,value-tolerance)
                    match &= pixels[:,:,i] <= min(255,value+tolerance)
                tracks[name].append(_marker_center(match, name, count))
        if not count: raise ValueError("The clip has no decodable frames")
        return (VideoMocapExtractionResult(str(source.resolve()),count/fps,fps,count,
                                           image_size=tuple(meta.get("source_size",meta["size"]))), tracks)
    finally:
        reader.close()
