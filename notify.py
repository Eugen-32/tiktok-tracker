"""Telegram alerts for the cloud tracker.

Needs two repository secrets: TELEGRAM_TOKEN (from @BotFather) and TELEGRAM_CHAT (your chat id, e.g. from
@userinfobot). Without them nothing is sent. Every alert is sent once; what was sent is remembered in
video_tracks.json under "notified".
"""
import json
import math
import os
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

MILESTONES = (100_000, 500_000, 1_000_000)
FAST_FACTOR = 3          # "taking off": at least this many times the usual views at the same age
FAST_MIN_PEERS = 8       # other videos needed to know what "usual" is
FAST_AGES = (timedelta(hours=1), timedelta(hours=12))


def send(text):
    token, chat = os.environ.get('TELEGRAM_TOKEN', '').strip(), os.environ.get('TELEGRAM_CHAT', '').strip()
    if not token or not chat:
        return False
    body = urllib.parse.urlencode({'chat_id': chat, 'text': text, 'parse_mode': 'HTML',
                                   'disable_web_page_preview': 'true'}).encode()
    urllib.request.urlopen(f'https://api.telegram.org/bot{token}/sendMessage', body, timeout=20).read()
    return True


def _parse(value):
    return datetime.fromisoformat(value) if value else None


def value_at(track, age):
    published = _parse(track['published_at'])
    points = [(_parse(s['t']) - published, s['views']) for s in track['snapshots']]
    points = [p for p in points if p[0] > timedelta(0)]
    before = [p for p in points if p[0] <= age]
    after = [p for p in points if p[0] >= age]
    if not before or not after:
        return None
    (ta, va), (tb, vb) = max(before), min(after)
    if tb - ta > max(timedelta(minutes=60), age * 0.5):
        return None
    if tb == ta or va == vb:
        return va
    k = math.log(age / ta) / math.log(tb / ta)
    return round(math.expm1(math.log1p(va) + (math.log1p(vb) - math.log1p(va)) * k))


def fmt(n):
    if n >= 1_000_000:
        return f'{n / 1e6:.2f}'.rstrip('0').rstrip('.').replace('.', ',') + ' млн'
    if n >= 10_000:
        return f'{n / 1e3:.1f}'.rstrip('0').rstrip('.').replace('.', ',') + ' тыс'
    return f'{n:,}'.replace(',', ' ')


def _age(delta):
    hours = delta.total_seconds() / 3600
    return f'{hours:.0f} ч' if hours < 48 else f'{hours / 24:.0f} д'


def mark_reached(data, key, views):
    """Remember the goals a video had already passed, so no alert is sent for them."""
    data['notified'][key] = [f'goal{goal}' for goal in MILESTONES if views >= goal]


def _channel(track):
    name = track['url'].partition('/@')[2].partition('/')[0]
    return f'@{name}\n' if name else ''


def alerts(data, now):
    """Messages that are due now; marks them as sent in data['notified']."""
    first_run = 'notified' not in data
    notified = data.setdefault('notified', {})
    tracks = [t for t in data['videos'].values() if t.get('published_at') and t['snapshots']]
    messages = []
    for key, track in data['videos'].items():
        if not track.get('published_at') or not track['snapshots']:
            continue
        done = notified.setdefault(key, [])
        last = track['snapshots'][-1]
        views = last['views']
        age = _parse(last['t']) - _parse(track['published_at'])
        link = f"<a href=\"{track['url']}\">{track['title'][:80]}</a>"
        for goal in MILESTONES:
            tag = f'goal{goal}'
            if views >= goal and tag not in done:
                done.append(tag)
                messages.append(f'🎯 {fmt(goal)}! {link}\n{_channel(track)}{fmt(views)} просмотров за {_age(age)}')
        if 'fast' not in done and FAST_AGES[0] <= age <= FAST_AGES[1]:
            peers = [v for t in tracks if t is not track and t['account_id'] == track['account_id']
                     for v in [value_at(t, age)] if v is not None]
            if len(peers) >= FAST_MIN_PEERS:
                usual = statistics.median(peers)
                if usual and views >= FAST_FACTOR * usual and views >= 1000:
                    done.append('fast')
                    times = f'{views / usual:.1f}'.replace('.', ',')
                    messages.append(f'🚀 Ролик разгоняется: {link}\n{_channel(track)}{fmt(views)} просмотров за {_age(age)} — '
                                    f'в {times} раза больше обычного ({fmt(round(usual))})')
    if first_run:
        return []        # first time: just remember the current state, don't flood with old news
    return messages


def notify(data, now):
    for message in alerts(data, now):
        try:
            if not send(message):
                return
        except Exception as error:
            print('telegram failed:', error)
            return
