"""Cloud TikTok tracker: snapshots views/likes of the newest videos into video_tracks.json.

Runs on GitHub Actions every 15 minutes (see .github/workflows/track.yml), so data keeps coming in while the
home PC is off. The desktop app (studio_tracker.py) downloads this file and merges it with its own snapshots.
Same file format as studio_tracker.py: {"videos": {"tiktok:<id>": {...}}, "scans": {"<account id>": iso}}.
"""
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from yt_dlp import YoutubeDL

import notify

ACCOUNT = {'id': 557, 'platform': 'tiktok', 'username': 'pullupinthepulla'}
TRACKS = Path(sys.argv[1] if len(sys.argv) > 1 else 'video_tracks.json')
SCAN_LIMIT = 30
STOP_AGE = timedelta(days=8)
KEEP = timedelta(days=120)


class Quiet:
    def debug(self, message): pass
    def info(self, message): pass
    def warning(self, message): pass
    def error(self, message): print(message, file=sys.stderr)


def parse(value):
    return datetime.fromisoformat(value) if value else None


def due(data, now):
    """Every run while a video is younger than 6 h, otherwise every ~30 min (to catch new uploads early)."""
    last = parse(data['scans'].get(str(ACCOUNT['id'])))
    ages = [now - parse(v['published_at']) for v in data['videos'].values() if v.get('published_at')]
    if min(ages, default=timedelta(days=99)) < timedelta(hours=6):
        return True
    return not last or now - last >= timedelta(minutes=28)


def scan():
    profile = f"https://www.tiktok.com/@{ACCOUNT['username']}"
    options = {'quiet': True, 'no_warnings': True, 'logger': Quiet(), 'extract_flat': 'in_playlist',
               'playlistend': SCAN_LIMIT, 'skip_download': True, 'socket_timeout': 20}
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(profile, download=False) or {}
    videos = []
    for e in info.get('entries') or []:
        if not e or not e.get('id'):
            continue
        number = lambda key: int(e[key]) if isinstance(e.get(key), (int, float)) else 0
        stamp = e.get('timestamp')
        videos.append({'id': str(e['id']), 'title': (e.get('title') or e.get('description') or str(e['id'])).strip(),
                       'url': e.get('url') or f"{profile}/video/{e['id']}",
                       'time': datetime.fromtimestamp(stamp, timezone.utc).isoformat() if stamp else None,
                       'thumb': (e.get('thumbnails') or [{}])[-1].get('url') or e.get('thumbnail'), 'duration': number('duration'),
                       'views': number('view_count'), 'likes': number('like_count'),
                       'comments': number('comment_count'), 'shares': number('repost_count')})
    if not videos:
        raise SystemExit('TikTok returned no videos (blocked or profile unavailable)')
    return videos


def main():
    now = datetime.now(timezone.utc)
    try:
        data = json.loads(TRACKS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    data.setdefault('videos', {})
    data.setdefault('scans', {})
    if not due(data, now) and '--force' not in sys.argv:
        print('not due')
        return
    for attempt in range(3):                       # TikTok sometimes fails once; try again before giving up
        try:
            videos = scan()
            break
        except (Exception, SystemExit) as error:
            print(f'attempt {attempt + 1} failed: {error}', file=sys.stderr)
            if attempt == 2:
                raise SystemExit(f'TikTok scan failed 3 times: {error}')
            time.sleep(20)
    now = datetime.now(timezone.utc)
    for video in videos:
        key = f"tiktok:{video['id']}"
        track = data['videos'].get(key)
        if track is None:
            track = data['videos'][key] = {
                'platform': 'tiktok', 'account_id': ACCOUNT['id'], 'title': video['title'], 'url': video['url'],
                'published_at': video['time'], 'published_how': 'platform' if video['time'] else None,
                'first_seen': now.isoformat(), 'snapshots': []}
        published = parse(track['published_at'])
        track['thumb'] = video['thumb'] or track.get('thumb')
        if track['snapshots'] and (published is None or now - published > STOP_AGE):
            continue
        track['title'] = video['title']
        track['thumb'] = video['thumb'] or track.get('thumb')
        track['duration'] = video['duration'] or track.get('duration')
        track['snapshots'].append({'t': now.isoformat(), 'views': video['views'], 'likes': video['likes'],
                                   'comments': video['comments'], 'shares': video['shares'], 'src': 'cloud'})
    data['scans'][str(ACCOUNT['id'])] = now.isoformat()
    cutoff = now - KEEP
    data['videos'] = {k: v for k, v in data['videos'].items()
                      if (parse(v['published_at']) or parse(v['first_seen'])) >= cutoff}
    notify.notify(data, now)
    TRACKS.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding='utf-8')
    fresh = sum(1 for v in data['videos'].values()
                if v['published_at'] and now - parse(v['published_at']) < timedelta(days=7))
    print(f'scanned {len(videos)} videos, {fresh} younger than 7 days')


if __name__ == '__main__':
    main()
