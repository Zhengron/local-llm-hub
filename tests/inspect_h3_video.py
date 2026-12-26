"""Manual media acceptance: run with the existing ComfyUI Python (PyAV/Pillow)."""
import json
import sys
from pathlib import Path

import av
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
path = (ROOT / sys.argv[1]).resolve()
if (ROOT / 'outputs') not in path.parents:
    raise ValueError('Input must be inside outputs')
with av.open(str(path)) as container:
    video = container.streams.video[0]
    audio = container.streams.audio[0]
    info = {'file': str(path.relative_to(ROOT)), 'bytes': path.stat().st_size,
            'width': video.width, 'height': video.height, 'fps': float(video.average_rate),
            'audio_rate': audio.rate, 'audio_channels': audio.channels,
            'duration_seconds': container.duration / av.time_base}
    frames = [frame.to_image() for frame in container.decode(video)]
info['decoded_frames'] = len(frames)
with av.open(str(path)) as container:
    samples = np.concatenate([frame.to_ndarray().astype(np.float64).ravel()
                              for frame in container.decode(audio=0)])
info['audio_rms'] = float(np.sqrt(np.mean(samples ** 2)))
info['first_last_mean_difference'] = float(np.abs(
    np.asarray(frames[0], dtype=np.float64) - np.asarray(frames[-1], dtype=np.float64)).mean())
assert len(frames) > 0 and info['audio_rate'] > 0 and info['audio_channels'] == 2
assert info['audio_rms'] > 0 and info['first_last_mean_difference'] > 0
sheet = Image.new('RGB', (640, 384))
for index, frame_index in enumerate([0, len(frames)//3, 2*len(frames)//3, len(frames)-1]):
    image = frames[frame_index].copy()
    image.thumbnail((320, 192))
    sheet.paste(image, ((index % 2)*320, (index//2)*192))
sheet.save(path.with_suffix('.contact.png'))
frames[0].save(path.with_suffix('.first-frame.png'))
frames[len(frames)//2].save(path.with_suffix('.middle-frame.png'))
frames[-1].save(path.with_suffix('.last-frame.png'))
path.with_suffix('.inspection.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
print(json.dumps(info, indent=2))
