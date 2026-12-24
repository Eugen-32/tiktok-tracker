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

# ids are the account ids in Schedule & Chill, the desktop app matches channels by them
ACCOUNTS = {481: 'tiltzone1337', 557: 'pullupinthepulla', 1068: 'kiliiml', 1069: '0crevenheaven', 1070: 'borispolish'}
TRACKS = Path(sys.argv[1] if len(sys.argv) > 1 else 'video_tracks.json')
SCAN_LIMIT = 50                       # 5 videos a day for 8 days, with some room
STOP_AGE = timedelta(days=8)
KEEP = timedelta(days=30)             # the desktop app keeps its own copy for 120 days
ATTEMPTS = 3


class Quiet:
    def debug(self, message): pass
    def info(self, message): pass
    def warning(self, message): pass
    def error(self, message): print(message, file=sys.stderr)


def parse(value):
    return datetime.fromisoformat(value) if value else None


def due(data, account, now):
    """Every run while the channel has a video younger than 6 h, otherwise every ~30 min (to catch new uploads early)."""
    last = parse(data['scans'].get(str(account)))
    ages = [now - parse(v['published_at']) for v in data['videos'].values()
            if v['account_id'] == account and v.get('published_at')]
    if min(ages, default=timedelta(days=99)) < timedelta(hours=6):
        return True
    return not last or now - last >= timedelta(minutes=28)


def gap(age):
    """Time between two snapshots of a video: every run for 12 h, then growing to 2 h. Keeps the file small."""
    return timedelta(0) if age < timedelta(hours=12) else min(age / 24, timedelta(hours=2)) - timedelta(minutes=3)


def scan(username):
    profile = f"https://www.tiktok.com/@{username}"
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
        raise RuntimeError('TikTok returned no videos (blocked or profile unavailable)')
    return videos


def record(data, account, videos, now):
    """Add one snapshot of a channel's videos."""
    first_scan = str(account) not in data['scans']
    for video in videos:
        key = f"tiktok:{video['id']}"
        track = data['videos'].get(key)
        if track is None:
            track = data['videos'][key] = {
                'platform': 'tiktok', 'account_id': account, 'title': video['title'], 'url': video['url'],
                'published_at': video['time'], 'published_how': 'platform' if video['time'] else None,
                'first_seen': now.isoformat(), 'snapshots': []}
            if first_scan and 'notified' in data:
                notify.mark_reached(data, key, video['views'])     # a new channel's old hits are not news
        published = parse(track['published_at'])
        track['thumb'] = video['thumb'] or track.get('thumb')
        if track['snapshots'] and (published is None or now - published > STOP_AGE):
            continue
        track['title'] = video['title']
        track['duration'] = video['duration'] or track.get('duration')
        if track['snapshots'] and now - parse(track['snapshots'][-1]['t']) < gap(now - published):
            continue
        track['snapshots'].append({'t': now.isoformat(), 'views': video['views'], 'likes': video['likes'],
                                   'comments': video['comments'], 'shares': video['shares'], 'src': 'cloud'})
    data['scans'][str(account)] = now.isoformat()


def main():
    now = datetime.now(timezone.utc)
    try:
        data = json.loads(TRACKS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    data.setdefault('videos', {})
    data.setdefault('scans', {})
    waiting = [a for a in ACCOUNTS if '--force' in sys.argv or due(data, a, now)]
    if not waiting:
        print('not due')
        return
    found = 0
    for attempt in range(ATTEMPTS):                # TikTok sometimes fails once; try those channels again
        failed = []
        for account in waiting:
            try:
                videos = scan(ACCOUNTS[account])
            except Exception as error:
                print(f'@{ACCOUNTS[account]}: attempt {attempt + 1} failed: {error}', file=sys.stderr)
                failed.append(account)
                continue
            record(data, account, videos, datetime.now(timezone.utc))
            found += 1
            print(f'@{ACCOUNTS[account]}: {len(videos)} videos')
        waiting = failed
        if not waiting:
            break
        if attempt < ATTEMPTS - 1:
            time.sleep(20)
    if not found:
        raise SystemExit(f'TikTok scan failed {ATTEMPTS} times for every channel')
    now = datetime.now(timezone.utc)
    cutoff = now - KEEP
    data['videos'] = {k: v for k, v in data['videos'].items()
                      if (parse(v['published_at']) or parse(v['first_seen'])) >= cutoff}
    notify.notify(data, now)
    TRACKS.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding='utf-8')
    fresh = sum(1 for v in data['videos'].values()
                if v['published_at'] and now - parse(v['published_at']) < timedelta(days=7))
    print(f'{found} channels read, {fresh} videos younger than 7 days')


if __name__ == '__main__':
    main()
