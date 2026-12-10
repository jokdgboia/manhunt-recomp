#!/usr/bin/env python3
"""Upscale one of the game's movies (PSS) to watch on a big screen.

  python3 tools/movie_upscale.py MOVIE [--model M] [--batch N] [--frames N] [--no-compare]
  python3 tools/movie_upscale.py --all       every movie not done yet (skips finished ones)

MOVIE is a path under recomp/game/ (e.g. LEVELS/MALL/MALL_N.PSS) or a file.
Writes recomp/movies_hd/NAME_hd.mp4 (4x with Upscayl, HEVC, the movie's sound)
and NAME_compare.mp4 (left half the original scaled plainly, right half the
upscaled picture, a thin line between them). recomp/movies_hd/ holds game
content: it stays out of git. Upscaling takes the GPU: it pauses between
batches while the player's game (recomp/play/) runs.

Disk and memory: frames are decoded by ffmpeg, upscaled by Upscayl in batches
and piped raw into the encoders, then deleted; while one batch is encoded the
next is upscaled, so at most two batches of pictures are on disk (~0.6 GB at
48 frames of 2560x1920). Model: upscayl-lite-4x by default: on these movies
(MPEG-2 with heavy blocking and a scanline overlay) it removes the blocking and
keeps the look, 10x faster than the big models (0.6 s vs 6-7 s a frame on an
M4), which look no better here; remacri turns the blocking into patterns.

Sound: the movies' sound is 16-bit PCM inside Sony's PSS container, which
ffmpeg does not read: private stream 1 packets, each payload behind a 4-byte
prefix (ff a0 00 00); an 'SShd' header (type 1 = PCM16LE, rate, channels,
interleave) and 'SSbd' (body size); the channels take turns in blocks of
`interleave` bytes. It is pulled out here and started at its PTS relative to
the video's.
"""
import argparse
import array
import glob
import os
import struct
import subprocess
import sys
import tempfile
import time
import wave

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = os.path.join(ROOT, 'recomp', 'game')
OUT = os.path.join(ROOT, 'recomp', 'movies_hd')
UPSCAYL = '/Applications/Upscayl.app/Contents/Resources/bin/upscayl-bin'
MODELS = '/Applications/Upscayl.app/Contents/Resources/models'


def read_pts(d, j):
    """PTS (90 kHz) of the PES packet at j, or None."""
    if d[j + 7] & 0x80:
        p = d[j + 9:j + 14]
        return (((p[0] >> 1) & 7) << 30) | (p[1] << 22) | ((p[2] >> 1) << 15) | (p[3] << 7) | (p[4] >> 1)
    return None


def pss_audio(path):
    """(rate, channels, interleaved PCM16LE bytes, audio start minus video start in s)."""
    d = open(path, 'rb').read()
    payload = bytearray()
    first_video = first_audio = None
    i = 0
    while True:
        j = d.find(b'\x00\x00\x01', i)
        if j < 0 or j + 6 > len(d):
            break
        sid = d[j + 3]
        if sid == 0xBA:  # pack header (MPEG-2): 14 bytes plus stuffing
            i = j + 14 + (d[j + 13] & 7)
            continue
        if sid < 0xBB:
            i = j + 4
            continue
        length = struct.unpack('>H', d[j + 4:j + 6])[0]
        if sid == 0xE0 and first_video is None:
            first_video = read_pts(d, j)
        elif sid == 0xBD:
            if first_audio is None:
                first_audio = read_pts(d, j)
            header = d[j + 8]
            body = d[j + 9 + header:j + 6 + length]
            if body[:2] != b'\xff\xa0':
                raise SystemExit(f'{path}: unexpected audio packet prefix {body[:4].hex()}')
            payload += body[4:]
        i = j + 6 + length
    k = payload.find(b'SShd')
    if k < 0:
        raise SystemExit(f'{path}: no sound header (SShd)')
    size, kind, rate, channels, interleave = struct.unpack('<5I', payload[k + 4:k + 24])
    if kind != 1:
        raise SystemExit(f'{path}: sound type {kind} (only 16-bit PCM, type 1, is handled)')
    b = payload.find(b'SSbd', k)
    body_size = struct.unpack('<I', payload[b + 4:b + 8])[0]
    body = bytes(payload[b + 8:b + 8 + body_size])
    # Channels take turns in blocks of `interleave` bytes: gather each channel,
    # then interleave sample by sample.
    stride = interleave * channels
    whole = len(body) // stride * stride
    per = [array.array('h') for _ in range(channels)]
    for o in range(0, whole, stride):
        for c in range(channels):
            per[c].frombytes(body[o + c * interleave:o + (c + 1) * interleave])
    if sys.byteorder != 'little':
        for a in per:
            a.byteswap()
    mixed = array.array('h', bytes(2 * len(per[0]) * channels))
    for c in range(channels):
        mixed[c::channels] = per[c]
    offset = 0.0
    if first_video is not None and first_audio is not None:
        offset = (first_audio - first_video) / 90000.0
    return rate, channels, mixed.tobytes(), offset


def probe(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_packets', '-show_entries',
                          'stream=width,height,r_frame_rate,nb_read_packets', '-of', 'csv=p=0', path],
                         capture_output=True, text=True, check=True).stdout.strip().split(',')
    width, height, rate, count = out[0], out[1], out[2], out[3]
    return int(width), int(height), rate, int(count)


def encoder(path, size, rate, bitrate):
    """ffmpeg taking raw RGB frames on stdin: HEVC (hardware), BT.709."""
    return subprocess.Popen(
        ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{size[0]}x{size[1]}',
         '-framerate', rate, '-i', '-', '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p',
         '-c:v', 'hevc_videotoolbox', '-b:v', bitrate, '-tag:v', 'hvc1', '-colorspace', 'bt709',
         '-color_primaries', 'bt709', '-color_trc', 'bt709', path],
        stdin=subprocess.PIPE)


def upscale(src, dst, model, log):
    return subprocess.Popen([UPSCAYL, '-i', src, '-o', dst, '-s', '4', '-f', 'png', '-m', MODELS, '-n', model],
                            stdout=log, stderr=subprocess.STDOUT)


PLAYER = os.path.join(ROOT, 'recomp', 'play', 'ps2EntryRunner')


def wait_while_playing():
    """Upscaling takes the GPU: wait while the player's game runs (checked per batch)."""
    def playing():
        out = subprocess.run(['ps', '-axo', 'command'], capture_output=True, text=True).stdout
        return any(line.startswith(PLAYER) for line in out.splitlines())
    if not playing():
        return
    print('  paused: the game is running', flush=True)
    while playing():
        time.sleep(30)
    print('  resumed', flush=True)


def output_name(movie):
    name = os.path.splitext(os.path.basename(movie))[0]
    if name.upper() == 'OUTRO_N':
        name = f'{os.path.basename(os.path.dirname(movie))}_{name}'  # OUTRO_N.PSS exists in many levels
    return name


def process(movie, args):
    """Upscale one movie; the files written."""
    name = output_name(movie)
    width, height, rate, total = probe(movie)
    if args.frames:
        total = min(total, args.frames)
    os.makedirs(OUT, exist_ok=True)
    final_hd = os.path.join(OUT, f'{name}_hd.mp4')
    final_cmp = os.path.join(OUT, f'{name}_compare.mp4')

    sample_rate, channels, pcm, offset = pss_audio(movie)
    print(f'{name}: {total} frames {width}x{height} at {rate} fps, sound {sample_rate} Hz x{channels} '
          f'({len(pcm) / 2 / channels / sample_rate:.1f} s, starts {offset * 1000:+.0f} ms), model {args.model}',
          flush=True)

    with tempfile.TemporaryDirectory(dir=OUT, prefix='.work_') as work:
        wav = os.path.join(work, 'sound.wav')
        with wave.open(wav, 'wb') as w:
            w.setnchannels(channels)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(pcm)
        del pcm
        size = (width * 4, height * 4)
        video_hd = os.path.join(work, 'hd.mp4')
        video_cmp = os.path.join(work, 'compare.mp4')
        enc_hd = encoder(video_hd, size, rate, args.bitrate)
        enc_cmp = None if args.no_compare else encoder(video_cmp, size, rate, args.bitrate)
        decoder = subprocess.Popen(['ffmpeg', '-v', 'error', '-i', movie, '-map', '0:v:0', '-fps_mode', 'passthrough',
                                    '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], stdout=subprocess.PIPE)
        frame_bytes = width * height * 3
        log = open(os.path.join(work, 'upscayl.log'), 'wb')
        dirs = [(os.path.join(work, f'in{k}'), os.path.join(work, f'out{k}')) for k in (0, 1)]
        for a, b in dirs:
            os.makedirs(a)
            os.makedirs(b)

        def read_batch(first, slot):
            """Decode up to a batch of frames into slot's input folder; their raw bytes."""
            raws = []
            while len(raws) < args.batch and first + len(raws) < total:
                raw = decoder.stdout.read(frame_bytes)
                if len(raw) < frame_bytes:
                    break
                Image.frombytes('RGB', (width, height), raw).save(
                    os.path.join(dirs[slot][0], f'{first + len(raws):06d}.png'), compress_level=1)
                raws.append(raw)
            return raws

        def start_upscale(slot):
            wait_while_playing()
            return upscale(dirs[slot][0], dirs[slot][1], args.model, log)

        start = time.time()
        done = 0
        slot = 0
        raws = read_batch(0, slot)
        job = start_upscale(slot) if raws else None
        while raws:
            if job.wait() != 0:
                raise RuntimeError(f'Upscayl failed; see {log.name}')
            # Start the next batch on the GPU while this one is encoded.
            nxt = 1 - slot
            next_raws = read_batch(done + len(raws), nxt)
            next_job = start_upscale(nxt) if next_raws else None
            for k, raw in enumerate(raws):
                n = done + k
                src = os.path.join(dirs[slot][0], f'{n:06d}.png')
                dst = os.path.join(dirs[slot][1], f'{n:06d}.png')
                up = Image.open(dst).convert('RGB')
                if up.size != size:
                    up = up.resize(size, Image.LANCZOS)
                enc_hd.stdin.write(up.tobytes())
                if enc_cmp:
                    half = size[0] // 2
                    both = Image.frombytes('RGB', (width, height), raw).resize(size, Image.LANCZOS)
                    both.paste(up.crop((half, 0, size[0], size[1])), (half, 0))
                    ImageDraw.Draw(both).rectangle((half - 2, 0, half + 1, size[1]), fill=(255, 255, 255))
                    enc_cmp.stdin.write(both.tobytes())
                os.remove(src)
                os.remove(dst)
            done += len(raws)
            spent = time.time() - start
            print(f'  {done}/{total} frames, {spent:.0f} s, about {spent / done * (total - done):.0f} s left', flush=True)
            raws, job, slot = next_raws, next_job, nxt
        if args.frames:
            decoder.kill()  # stopped early on purpose: no broken-pipe errors
        decoder.stdout.close()
        decoder.wait()
        for enc in (enc_hd, enc_cmp):
            if enc:
                enc.stdin.close()
                if enc.wait() != 0:
                    raise RuntimeError('the encoder failed')
        # Sound: started at its PTS relative to the video's. Muxed inside the work
        # folder and moved into place, so a stopped run leaves no half file
        # that --all would take as done.
        written = []
        for video, final in ((video_hd, final_hd), (video_cmp, final_cmp)):
            if video == video_cmp and not enc_cmp:
                continue
            delay = ['-itsoffset', f'{offset:.4f}'] if abs(offset) > 0.001 else []
            muxed = os.path.join(work, 'muxed.mp4')
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', video] + delay +
                           ['-i', wav, '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k',
                            '-movflags', '+faststart'] + (['-shortest'] if args.frames else []) + [muxed], check=True)
            os.replace(muxed, final)
            written.append(final)
    for final in written:
        print(f'{final} ({os.path.getsize(final) / 1048576:.0f} MB)', flush=True)
    return written


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('movie', nargs='?')
    ap.add_argument('--all', action='store_true', help="every movie in recomp/game not done yet")
    ap.add_argument('--model', default='upscayl-lite-4x')
    ap.add_argument('--batch', type=int, default=48)
    ap.add_argument('--frames', type=int, default=0, help='only the first N frames (a quick test)')
    ap.add_argument('--bitrate', default='16M')
    ap.add_argument('--no-compare', action='store_true')
    args = ap.parse_args()

    if not args.all:
        if not args.movie:
            ap.error('name a movie or use --all')
        movie = args.movie if os.path.isfile(args.movie) else os.path.join(GAME, args.movie)
        if not os.path.isfile(movie):
            raise SystemExit(f'no such movie: {args.movie}')
        try:
            process(movie, args)
        except RuntimeError as e:
            raise SystemExit(f'{movie}: {e}')
        return

    movies = sorted(glob.glob(os.path.join(GAME, '**', '*.PSS'), recursive=True))
    done, failed, skipped = [], [], []
    start = time.time()
    for movie in movies:
        name = output_name(movie)
        wanted = [f'{name}_hd.mp4'] + ([] if args.no_compare else [f'{name}_compare.mp4'])
        if all(os.path.exists(os.path.join(OUT, w)) for w in wanted):
            skipped.append(name)
            continue
        try:
            process(movie, args)
            done.append(name)
        except (RuntimeError, subprocess.CalledProcessError, SystemExit) as e:
            print(f'{name}: FAILED ({e})', flush=True)
            failed.append(name)
    total = sum(os.path.getsize(os.path.join(OUT, f)) for f in os.listdir(OUT) if f.endswith('.mp4'))
    print(f'all movies: {len(done)} made, {len(skipped)} already there, {len(failed)} failed '
          f'{failed if failed else ""} in {(time.time() - start) / 60:.0f} min; '
          f'{OUT} holds {total / 1073741824:.1f} GB', flush=True)


if __name__ == '__main__':
    main()
