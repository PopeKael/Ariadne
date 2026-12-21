"""Shared Studio presets. Dimensions are aligned to each workflow's latent grid."""
from pathlib import Path

RATIOS = {'16:9': (16, 9), '3:2': (3, 2), '4:3': (4, 3), '1:1': (1, 1),
          '9:16': (9, 16), '2:3': (2, 3), '3:4': (3, 4)}
IMAGE_SIZES = {
    '16:9': [(1280, 720), (1920, 1080)], '3:2': [(1152, 768), (1536, 1024)],
    '4:3': [(1024, 768), (1536, 1152)], '1:1': [(768, 768), (1024, 1024)],
    '9:16': [(720, 1280), (1080, 1920)], '2:3': [(768, 1152), (1024, 1536)],
    '3:4': [(768, 1024), (1152, 1536)],
}
# The accepted 16:9 production path retains its 640x384 source and centre crop.
VIDEO_SIZES = {'16:9': (512, 288), '3:2': (576, 384), '4:3': (512, 384),
               '1:1': (384, 384), '9:16': (288, 512), '2:3': (384, 576), '3:4': (384, 512)}
LOW_SIZES = {'3:2': (384, 256), '4:3': (256, 192), '1:1': (256, 256),
             '2:3': (256, 384), '3:4': (192, 256)}

# Opt-in Wan sizes. The existing production catalogue remains unchanged.
WAN_NATIVE_SIZES = {
    '16:9': [(512, 288), (640, 384), (768, 432), (1024, 576)],
    '3:2': [(576, 384), (768, 512), (960, 640)],
    '4:3': [(512, 384), (640, 480), (768, 576)],
    '1:1': [(384, 384), (512, 512), (640, 640), (768, 768)],
    '9:16': [(288, 512), (384, 640), (432, 768), (448, 800), (576, 1024)],
    '2:3': [(384, 576), (512, 768), (640, 960)],
    '3:4': [(384, 512), (480, 640), (576, 768)],
}

# Indices into the fixed native catalogue, ordered Rough Draft, Balanced, Quality.
WAN_TIER_INDICES = {
    '16:9': (0, 1, 2), '9:16': (0, 1, 3), '2:3': (0, 1, 2),
    '3:2': (0, 1, 2), '4:3': (0, 1, 2), '3:4': (0, 1, 2), '1:1': (0, 1, 2),
}
WAN_TIERS = (('rough', 'Rough Draft'), ('balanced', 'Balanced'), ('quality', 'Quality'))


def aspect_crop(width, height, ratio):
    """Largest centred, even-sized crop with the requested exact ratio."""
    a, b = RATIOS[ratio]
    factor = min(width // a, height // b) // 2 * 2
    if not factor:
        raise ValueError('Image is too small for the requested aspect ratio.')
    w, h = a * factor, b * factor
    return dict(width=w, height=h, x=(width-w)//4*2, y=(height-h)//4*2)


def wan_native_options():
    result = {}
    for ratio, sizes in WAN_NATIVE_SIZES.items():
        result[ratio] = []
        for w, h in sizes:
            evidence = ('RX 7800 XT lab-tested at 49 frames' if (w, h) == (576, 384)
                        else 'Existing production preset · hardware acceptance unverified' if (ratio, w, h) == ('16:9', 640, 384)
                        else 'Experimental')
            result[ratio].append(dict(width=w, height=h, evidence=evidence,
                                      crop=aspect_crop(w, h, ratio)))
    return result


def wan_tier_options():
    native = wan_native_options()
    return {ratio: [dict(native[ratio][index], tier=key, label=label)
                    for (key, label), index in zip(WAN_TIERS, indices)]
            for ratio, indices in WAN_TIER_INDICES.items()}


def wan_tier_plan(ratio, tier, output):
    try:
        tier_position = [key for key, _ in WAN_TIERS].index(tier)
        index = WAN_TIER_INDICES[ratio][tier_position]
    except (KeyError, ValueError, IndexError) as exc:
        raise ValueError('Unsupported Wan quality tier or aspect ratio.') from exc
    return wan_native_plan(ratio, index, output)


def wan_native_plan(ratio, index, output):
    try:
        if index < 0: raise IndexError
        size = wan_native_options()[ratio][index]
    except (KeyError, IndexError) as exc:
        raise ValueError('Unsupported native video size.') from exc
    w, h = size['width'], size['height']
    crop = size['crop']
    if output == 'native':
        crop, ow, oh = None, w, h
    elif output == 'crop':
        ow, oh = crop['width'], crop['height']
    elif output == 'standard':
        a, b = RATIOS[ratio]
        ow, oh = (720*a//b, 720) if a >= b else (720, 720*b//a)
    else:
        raise ValueError('Unsupported video output size.')
    base = (crop['width'], crop['height']) if crop else (w, h)
    if base == (w, h):
        crop = None
    return dict(width=w, height=h, output_width=ow, output_height=oh, crop=crop,
                scale=(ow, oh) != base)


def image_options(model='sdxl-base-1.0'):
    if model not in ('sdxl-base-1.0', 'pony-v6-xl'):
        return {}
    return {ratio: [{'width': w, 'height': h} for w, h in sizes] for ratio, sizes in IMAGE_SIZES.items()}


def video_options(mode):
    result = {}
    for ratio, (w, h) in VIDEO_SIZES.items():
        a, b = RATIOS[ratio]
        if mode == 'production':
            w, h = (640, 384) if ratio == '16:9' else (w, h)
            out_w, out_h = (720*a//b, 720) if a >= b else (720, 720*b//a)
        else:
            out_w, out_h = w, h
        sizes = [(w, h)]
        if mode != 'production' and ratio in LOW_SIZES:
            low = LOW_SIZES[ratio]
            sizes = [low, (w, h)] if mode == 'quick' else [(w, h), low]
        result[ratio] = [{'width': x, 'height': y,
                          'output_width': out_w if mode == 'production' else x,
                          'output_height': out_h if mode == 'production' else y} for x, y in sizes]
    return result


def video_preset(mode, ratio, index=0):
    try:
        if index < 0: raise IndexError
        return video_options(mode)[ratio][index]
    except (KeyError, IndexError) as exc:
        raise ValueError('Unsupported video aspect ratio.') from exc


def ltx_assets(root=None):
    root = Path(root) if root else Path(__file__).resolve().parent / 'runtime/video-lab/comparison-models'
    return (root / 'checkpoints/ltx-video-2b-v0.9.5.safetensors',
            root / 'text_encoders/t5xxl_fp16.safetensors')


def ltx_available(root=None):
    return all(path.is_file() for path in ltx_assets(root))


def catalogue():
    return {'video_controls_version': 2, 'ratios': list(RATIOS), 'images': {m: image_options(m) for m in ('sdxl-base-1.0', 'pony-v6-xl')},
            'video': {m: video_options(m) for m in ('production', 'draft', 'quick')},
            'wan_native': wan_native_options(),
            'wan_tiers': wan_tier_options(),
            'quick_available': ltx_available(), 'quick_fps': 24, 'quick_frames': [9, 17, 25, 33, 49]}
