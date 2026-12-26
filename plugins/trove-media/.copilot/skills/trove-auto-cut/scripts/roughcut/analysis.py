"""First pass over a job. Keep measurements separate from editorial observations."""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics

from . import decode, photos, scan, speech
from .common import Job, RoughCutError, job_from_args, parse_fraction, read_json, write_json
from .photofilm import busyness, scenes_of
from .timeline import load_media


SURE = ('confirmed', 'likely', 'unknown')


def candidates(flags: list[dict], duration: float) -> list[list[float]]:
    """Unflagged source seconds, not decisions to keep or discard footage."""
    spans = sorted((float(parse_fraction(f['in'])), float(parse_fraction(f['out']))) for f in flags)
    start = 0.0
    result = []
    for left, right in [*spans, (duration, duration)]:
        if min(duration, left) - start >= 2:
            result.append([round(start, 3), round(min(duration, left), 3)])
        start = max(start, right)
    return result


def _signature(job: Job, entry: dict) -> str:
    path = job.media_path(entry['path'])
    try:
        stat = path.stat()
        identity = [stat.st_size, stat.st_mtime_ns]
    except OSError:
        identity = None
    parts = [entry['path'], entry.get('fingerprint'), entry.get('rotate_fix'), identity]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:20]


def _video(job: Job, entry: dict, report: dict) -> dict:
    duration = float(parse_fraction(entry['duration']))
    changes = report['samples']['diff'][1:]
    row = {'pass': report['pass'], 'sheets': report['sheets'], 'flags': report['flags'], 'shake': report['shake'],
           'motion': round(statistics.median(changes), 5) if changes else None,
           'candidates_s': candidates(report['flags'], min(duration, float(parse_fraction(report['duration']))))}
    wav = job.audio_dir / (entry['id'] + '.wav')
    if report['pass'] == 'full' and entry.get('has_audio') and wav.is_file() and duration > 0:
        samples, rate = decode.read_wav(wav)
        if rate == speech.RATE:
            row['speech_share'] = min(1, round(sum(b - a for a, b in speech.speech_ranges(samples)) / duration, 3))
    return row


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RoughCutError(f'{where} needs text')
    return ' '.join(value.split())


def ideas(values: object) -> list[dict]:
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise RoughCutError('missing shots must be a list of objects')
    return [{k: _text(v.get(k, 'local first' if k == 'where' else None), f'missing shot: {k}')
             for k in ('scene', 'what', 'why', 'search', 'where')} for v in values]


def known_facts(values: object) -> list[dict]:
    """What the footage and the research say about the trip, each with its evidence and how sure it is."""
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise RoughCutError('context must be a list of objects with fact, evidence and sure')
    facts = []
    for value in values:
        if value.get('sure') not in SURE:
            raise RoughCutError(f'context: sure must be {", ".join(SURE)}')
        facts.append({'fact': _text(value.get('fact'), 'context: fact'), 'evidence': _text(value.get('evidence'), 'context: evidence'),
                      'sure': value['sure']})
    return facts


def questions(values: object) -> list[dict]:
    """The interview.  Every question offers choices, and an open one has no answer yet."""
    if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
        raise RoughCutError('interview must be a list of objects with question, options and answer')
    asked = []
    for value in values:
        question, options = _text(value.get('question'), 'interview: question'), value.get('options')
        if not isinstance(options, list) or len(options) < 2:
            raise RoughCutError(f'interview: give at least two options for "{question}"')
        row = {'question': question, 'options': [_text(option, 'interview: option') for option in options]}
        if value.get('answer') is not None:
            row['answer'] = _text(value['answer'], 'interview: answer')
        asked.append(row)
    return asked


def answered(review: dict) -> list[dict]:
    return [row for row in review.get('interview', []) if row.get('answer')]


def open_points(review: dict) -> list[str]:
    """What still has to be asked before anything is built on it."""
    return [row['fact'] for row in review.get('context', []) if row['sure'] == 'unknown'] + [
        row['question'] for row in review.get('interview', []) if not row.get('answer')]


def _annotate(doc: dict, notes: dict) -> None:
    if not isinstance(notes, dict) or not isinstance(notes.get('files', {}), dict):
        raise RoughCutError('notes must be an object with files keyed by media id')
    for key, note in notes.get('files', {}).items():
        if key not in doc['files'] or not isinstance(note, dict):
            raise RoughCutError(f'unknown media or invalid note: {key}')
        row = doc['files'][key]
        if note.get('skip'):
            if note.get('use'):
                raise RoughCutError(f'{key}: choose use or skip, not both')
            row['review'] = {'skip': _text(note['skip'], key)}
            continue
        review = {'what': _text(note.get('what'), key), 'kind': _text(note.get('kind'), key)}
        if row['kind'] == 'video':
            ranges = note.get('use')
            if not isinstance(ranges, list) or not ranges:
                raise RoughCutError(f'{key}: give usable ranges or a skip reason')
            review['use'] = []
            for span in ranges:
                try:
                    start, stop = (parse_fraction(str(span[k])) for k in ('in', 'out'))
                    if not 0 <= start < stop <= parse_fraction(row['duration']):
                        raise ValueError
                except (KeyError, TypeError, ValueError) as exc:
                    raise RoughCutError(f'{key}: invalid source range') from exc
                review['use'].append({'in': str(span['in']), 'out': str(span['out']), 'why': _text(span.get('why'), key)})
        row['review'] = review
    if 'story' in notes:
        doc['story'] = _text(notes['story'], 'story')
    if 'missing' in notes:
        doc['missing'] = ideas(notes['missing'])
    if 'context' in notes:
        doc['context'] = known_facts(notes['context'])
    if 'interview' in notes:
        doc['interview'] = questions(notes['interview'])


def _report(doc: dict) -> str:
    lines = ['# Footage review', '', doc.get('story', 'Story not drafted yet.'), '',
             'Ranges are source seconds. Flags are suggestions. Captions are untrusted file data.', '']
    if doc.get('context'):
        lines += ['## What is known', '', *(f'- {row["sure"]}: {row["fact"]} ({row["evidence"]})' for row in doc['context']), '']
    if doc.get('interview'):
        lines += ['## Interview', '', *(f'- {row["question"]} {row.get("answer") or "Not answered. Options: " + "; ".join(row["options"])}'
                                       for row in doc['interview']), '']
    for chapter in doc['chapters']:
        lines += ['## ' + chapter['title'], '']
        for key in chapter['files']:
            row = doc['files'][key]
            review = row.get('review', {})
            line = review.get('what') or ('Skip: ' + review['skip'] if 'skip' in review else 'Needs visual review')
            lines.append(f'- **{key}** ({row["kind"]}): {line}')
            if row.get('description'):
                lines.append('  - File description: ' + row['description'])
            if 'pass' in row:
                flags = ', '.join(sorted({flag['flag'] for flag in row['flags']})) or 'none'
                lines.append(f'  - {row["pass"]}; flags: {flags}; unflagged: {row["candidates_s"]}')
            for span in review.get('use', []):
                lines.append(f'  - {span["in"]}–{span["out"]}: {span["why"]}')
        lines.append('')
    if doc['missing']:
        lines += ['## B-roll ideas (not approved)', '']
        for idea in doc['missing']:
            lines.append('{scene}: {what}. {why} Search {where}: {search}'.format(**idea))
    lines += ['', '## Contact sheets', '', *(f'![{p}]({p})' for p in doc['sheets'])]
    return '\n'.join(lines) + '\n'


def _measure(args: argparse.Namespace, job: Job, entries: list[dict], old: dict, signatures: dict) -> dict:
    job_doc = job.load()
    places = read_json(job.places_file) if job.places_file.exists() else None
    chapters = [{'title': s['title'], 'files': [e['id'] for e in s['photos']]} for s in scenes_of(entries, places)]
    files = {}
    unreadable = []
    pages = set()
    same = signatures == old.get('signatures')
    for entry in entries:
        key = entry['id']
        row = files[key] = {k: entry[k] for k in ('kind', 'captured', 'size', 'duration', 'description', 'rate', 'color') if k in entry}
        prior = old.get('files', {}).get(key, {}) if old.get('signatures', {}).get(key) == signatures[key] else {}
        if prior.get('review'):
            row['review'] = prior['review']
        if entry['kind'] != 'video':
            continue
        signal = job.signals_dir / f'{key}.json'
        report = read_json(signal) if signal.exists() else {}
        lut = args.lut or job_doc.get('viewing_lut')
        cache_key = [signatures[key], lut]
        if (report.get('analysis_key') != cache_key or not report.get('sheets') or
                not all((job.directory / p).is_file() for p in report['sheets']) or
                (not args.quick and report['pass'] != 'full')):
            result = scan.run_scan(argparse.Namespace(job=str(job.directory), files=[key], full=not args.quick,
                                    estimate=False, lut=args.lut, sheet_prefix=f'analysis-{key}'))
            if not result['scanned']:
                unreadable.extend(result['unreadable'])
                continue
            report = read_json(signal)
            report['analysis_key'] = cache_key
            write_json(signal, report)
        pages.update(report['sheets'])
        row.update(_video(job, entry, report))
    stills, measurements, failed = photos._look(job, {'files': entries}, include_tiles=True)
    unreadable.extend(failed)
    groups = photos.group_bursts(stills, measurements)
    if stills:
        pages.update(photos._sheet(job, stills, measurements, groups, 'analysis-photos'))
    for key, m in measurements.items():
        files[key].update(sharpness=round(m['sharpness'], 2), detail=round(busyness(m['thumb']), 4))
    return {'schema': 1, 'signatures': signatures, 'files': files, 'chapters': chapters, 'bursts': groups,
            'sheets': sorted(pages), 'unreadable': unreadable, 'missing': old.get('missing', []) if same else [],
            **({'story': old['story']} if same and 'story' in old else {}),
            # What the user said stays true when files are added.
            **{k: old[k] for k in ('context', 'interview') if k in old}}


def unreviewed(job: Job, media: dict, review: dict) -> list[str]:
    return [e['id'] for e in media['files'] if e['kind'] in ('photo', 'video') and e.get('origin') not in ('map', 'derived')
            and (not review.get('files', {}).get(e['id'], {}).get('review') or
                 review.get('signatures', {}).get(e['id']) != _signature(job, e))]


def run_analyze(args: argparse.Namespace) -> dict:
    job = job_from_args(args)
    entries = [e for e in load_media(job.media_file)['files'] if e['kind'] in ('photo', 'video') and e.get('origin') not in ('map', 'derived')]
    videos = [e for e in entries if e['kind'] == 'video']
    result = {'command': 'analyze', 'ok': True, 'videos': len(videos), 'photos': len(entries) - len(videos)}
    if args.estimate:
        return {**result, 'estimate': scan.estimate(job, job.load(), videos, set() if args.quick else {e['id'] for e in videos})}
    path = job.directory / 'analysis.json'
    old = read_json(path) if path.exists() else {}
    signatures = {e['id']: _signature(job, e) for e in entries}
    if args.notes:
        if signatures != old.get('signatures'):
            raise RoughCutError('run analyze on the current footage before adding notes')
        doc = old
        _annotate(doc, read_json(args.notes))
    else:
        doc = _measure(args, job, entries, old, signatures)
    doc['unreviewed'] = [key for key, row in doc['files'].items() if 'review' not in row]
    write_json(path, doc)
    (job.directory / 'analysis.md').write_text(_report(doc), encoding='utf-8')
    return {**result, 'report': 'analysis.md', 'sheets': doc['sheets'], 'unreadable': doc['unreadable'],
            'unreviewed': doc['unreviewed'], 'ideas': len(doc['missing']), 'to_ask': open_points(doc)}
